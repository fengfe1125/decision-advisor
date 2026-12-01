"""Eval console: start the evals on this machine and watch every step live.

Runs as its own process (``decision-advisor-eval.service`` on the VPS, served at
``eval.<domain>``), never inside the production backend: an eval run swaps the
config, database and vault paths of the process it runs in.

Each run is a subprocess of ``evals/<eval>/run_eval.py --events ...``; the page
reads the JSONL event log by byte offset while the run is going.

Environment:
    EVAL_CONSOLE_DATA   where runs are kept (default: evals/.runs, gitignored)
    EVAL_CONSOLE_AUTH   ``main`` (default): log in with an admin account of the main
                        backend; ``none``: no login, for a console bound to 127.0.0.1
    ADVISOR_MAIN_URL    main backend used to check logins (default http://127.0.0.1:8789)
    EVAL_CONSOLE_KEEP   how many finished runs to keep (default 30)
    EVAL_API_KEY        key for API-key providers; never accepted from the page
    ADVISOR_CHATGPT_OAUTH_PATH  ChatGPT sign-in shared with the main backend

Local use (from apps/decision-advisor):
    EVAL_CONSOLE_AUTH=none uv run uvicorn evals.console.server:app --port 8791
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

APP_ROOT = Path(__file__).resolve().parents[2]
EVALS_DIR = APP_ROOT / "evals"
PAGE_PATH = Path(__file__).resolve().parent / "index.html"

KINDS = ("chatgpt_oauth", "deepseek", "openai_compatible", "claude", "gemini")
EMBEDDINGS = ("local_bge_zh", "disabled")
MODEL_RE = re.compile(r"^[A-Za-z0-9._:/@+-]{1,100}$")
URL_RE = re.compile(r"^https://[A-Za-z0-9.-]+(:\d{1,5})?(/[A-Za-z0-9._~/-]*)?$")
RUN_ID_RE = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{4}$")
MAX_CHUNK = 2_000_000
AUTH_CACHE_SEC = 300


def data_dir() -> Path:
    d = Path(os.environ.get("EVAL_CONSOLE_DATA") or EVALS_DIR / ".runs")
    d.mkdir(parents=True, exist_ok=True)
    return d


def auth_mode() -> str:
    return os.environ.get("EVAL_CONSOLE_AUTH", "main").strip().lower()


def main_url() -> str:
    return os.environ.get("ADVISOR_MAIN_URL", "http://127.0.0.1:8789").rstrip("/")


def keep_runs() -> int:
    try:
        return max(1, int(os.environ.get("EVAL_CONSOLE_KEEP", "30")))
    except ValueError:
        return 30


def _scenario_ids(eval_id: str) -> list[dict[str, Any]]:
    path = EVALS_DIR / eval_id / "scenarios.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    if eval_id == "proposal-dedup":
        return [{"id": s["id"], "kind": s["kind"], "note": s.get("note", "")} for s in data["scenarios"]]
    return [
        *({"id": s["id"], "kind": "A", "note": s.get("note", "")} for s in data["sessions"]),
        *({"id": c["id"], "kind": "B", "note": " / ".join(c["expect"])} for c in data["jev_cases"]),
        *({"id": c["id"], "kind": "C", "note": ""} for c in data["jev_conversations"]),
    ]


EVALS: dict[str, dict[str, Any]] = {
    "proposal-dedup": {
        "title": "记忆提案写入前去重 · A/B",
        "description": "同一段对话分别关闭（v0.33）和开启（v0.34）写入前去重，提交默认勾选的提案后，对照标注检查记忆库。",
        "default_trials": 3,
        "parts": None,
        "scenario_filter": True,
    },
    "extraction-checkpoint-jev": {
        "title": "增量提炼与核心自我变化分类（JEV）",
        "description": "A 多轮会话检查点、B JEV 单独分类准确率、C 端到端核心文件改写。",
        "default_trials": 2,
        "parts": ["A", "B", "C"],
        "scenario_filter": False,
    },
}


def _oauth_path() -> Path:
    env_path = os.environ.get("ADVISOR_CHATGPT_OAUTH_PATH", "").strip()
    if env_path:
        return Path(env_path).expanduser()
    env_data = os.environ.get("ADVISOR_DATA_DIR", "").strip()
    if env_data:
        return Path(env_data).expanduser() / "chatgpt_oauth.local.json"
    return APP_ROOT / "chatgpt_oauth.local.json"


def _oauth_models() -> list[str]:
    try:
        store = json.loads(_oauth_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    models = store.get("available_models") or []
    out = []
    for m in models:
        mid = (m.get("slug") or m.get("id")) if isinstance(m, dict) else m
        if isinstance(mid, str) and MODEL_RE.match(mid):
            out.append(mid)
    return out


# ---------- auth ----------

_auth_ok: dict[str, float] = {}
_auth_lock = threading.Lock()


def _token(authorization: str | None, x_access_token: str | None) -> str:
    if x_access_token:
        return x_access_token.strip()
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return ""


def _check_admin(token: str) -> None:
    if not token:
        raise HTTPException(status_code=401, detail="请先登录")
    now = time.time()
    with _auth_lock:
        if _auth_ok.get(token, 0) > now:
            return
    try:
        r = httpx.get(f"{main_url()}/api/admin/accounts", headers={"X-Access-Token": token}, timeout=10.0)
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=503, detail="暂时无法连接主服务核验登录，请稍后再试") from exc
    if r.status_code == 403:
        raise HTTPException(status_code=403, detail="需要管理员账号")
    if r.status_code != 200:
        raise HTTPException(status_code=401, detail="登录已失效，请重新登录")
    with _auth_lock:
        _auth_ok[token] = now + AUTH_CACHE_SEC


def require_admin(
    authorization: str | None = Header(default=None),
    x_access_token: str | None = Header(default=None),
) -> None:
    if auth_mode() == "none":
        return
    _check_admin(_token(authorization, x_access_token))


# ---------- runs ----------

_lock = threading.Lock()
_procs: dict[str, subprocess.Popen] = {}
_stop_requested: set[str] = set()
_progress_cache: dict[str, tuple[int, dict[str, Any]]] = {}


def _run_dir(run_id: str) -> Path:
    if not RUN_ID_RE.match(run_id):
        raise HTTPException(status_code=404, detail="没有这次运行")
    d = data_dir() / run_id
    if not (d / "meta.json").exists():
        raise HTTPException(status_code=404, detail="没有这次运行")
    return d


def _read_meta(d: Path) -> dict[str, Any]:
    return json.loads((d / "meta.json").read_text(encoding="utf-8"))


def _write_meta(d: Path, meta: dict[str, Any]) -> None:
    tmp = d / f"meta.json.tmp.{secrets.token_hex(3)}"
    tmp.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, d / "meta.json")


def _append_event(d: Path, type_: str, **data: Any) -> None:
    event = {"seq": None, "t": round(time.time(), 3), "type": type_, **data}
    with (d / "events.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(event, ensure_ascii=False) + "\n")


def _progress(d: Path) -> dict[str, Any]:
    """Counts from the event log; cached by file size."""
    path = d / "events.jsonl"
    size = path.stat().st_size if path.exists() else 0
    cached = _progress_cache.get(d.name)
    if cached and cached[0] == size:
        return cached[1]
    out: dict[str, Any] = {"total": None, "done": 0, "passed": 0, "llm_calls": 0, "title": None, "ended": False, "error": None}
    if size:
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if '"type": "llm_call"' in line:
                    out["llm_calls"] += 1
                    continue
                if not any(k in line for k in ('"type": "case_end"', '"type": "run_start"', '"type": "run_end"', '"type": "run_error"')):
                    continue
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                t = ev.get("type")
                if t == "case_end":
                    out["done"] += 1
                    out["passed"] += 1 if ev.get("passed") else 0
                elif t == "run_start":
                    out["total"] = ev.get("total")
                    out["title"] = ev.get("title")
                elif t == "run_end":
                    out["ended"] = True
                elif t == "run_error":
                    out["error"] = ev.get("message")
    _progress_cache[d.name] = (size, out)
    return out


def _watch(run_id: str, proc: subprocess.Popen) -> None:
    code = proc.wait()
    d = data_dir() / run_id
    with _lock:
        _procs.pop(run_id, None)
        stopped = run_id in _stop_requested
        _stop_requested.discard(run_id)
    meta = _read_meta(d)
    prog = _progress(d)
    if stopped:
        status = "stopped"
        _append_event(d, "run_stopped", message="已手动停止")
    elif code == 0 and prog["ended"]:
        status = "finished"
    else:
        status = "failed"
        if not prog["error"]:
            tail = ""
            try:
                tail = (d / "stdout.log").read_text(encoding="utf-8", errors="replace")[-3000:]
            except OSError:
                pass
            _append_event(d, "run_error", message=f"评测进程异常退出（退出码 {code}）", detail=tail)
    meta.update(status=status, exit_code=code, ended_at=datetime.now().isoformat(timespec="seconds"))
    _write_meta(d, meta)


def _running_id() -> str | None:
    with _lock:
        for rid, p in _procs.items():
            if p.poll() is None:
                return rid
    return None


def _prune() -> None:
    runs = sorted((p for p in data_dir().iterdir() if p.is_dir() and RUN_ID_RE.match(p.name)), key=lambda p: p.name)
    finished = [p for p in runs if p.name not in _procs]
    for p in finished[: max(0, len(finished) - keep_runs())]:
        shutil.rmtree(p, ignore_errors=True)
        _progress_cache.pop(p.name, None)


def _recover() -> None:
    """Runs left 'running' by a previous console process can no longer be followed."""
    for d in data_dir().iterdir():
        if not (d.is_dir() and RUN_ID_RE.match(d.name) and (d / "meta.json").exists()):
            continue
        try:
            meta = _read_meta(d)
        except (OSError, ValueError):
            continue
        if meta.get("status") == "running":
            pid = meta.get("pid")
            if pid:
                try:
                    os.killpg(int(pid), signal.SIGTERM)
                except (OSError, ValueError):
                    pass
            _append_event(d, "run_error", message="评测控制台重启，这次运行被中断")
            meta.update(status="interrupted", ended_at=datetime.now().isoformat(timespec="seconds"))
            _write_meta(d, meta)


# ---------- API ----------

@contextlib.asynccontextmanager
async def _lifespan(_app: FastAPI):
    _recover()
    yield


app = FastAPI(title="Decision Advisor Eval Console", docs_url=None, redoc_url=None, openapi_url=None, lifespan=_lifespan)


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class StartRequest(BaseModel):
    eval: str
    kind: str = "chatgpt_oauth"
    model: str = "gpt-6.2-sol"
    base_url: str = ""
    trials: int = Field(default=1, ge=1, le=5)
    embedding: str = "local_bge_zh"
    only: list[str] = Field(default_factory=list)
    parts: list[str] = Field(default_factory=list)


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
def page() -> HTMLResponse:
    return HTMLResponse(
        PAGE_PATH.read_text(encoding="utf-8"),
        headers={
            "Cache-Control": "no-store",
            "X-Robots-Tag": "noindex, nofollow",
            "X-Frame-Options": "DENY",
            "Referrer-Policy": "no-referrer",
        },
    )


@app.get("/api/ping")
def ping() -> dict[str, Any]:
    return {"ok": True, "auth": auth_mode(), "running": _running_id()}


@app.post("/api/login")
def login(req: LoginRequest, request: Request) -> dict[str, Any]:
    if auth_mode() == "none":
        return {"ok": True, "token": "", "username": "local"}
    fwd = request.client.host if request.client else ""
    try:
        r = httpx.post(
            f"{main_url()}/api/account/login",
            json={"username": req.username, "password": req.password, "device": "评测控制台"},
            headers={"X-Forwarded-For": fwd} if fwd else {},
            timeout=15.0,
        )
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=503, detail="暂时无法连接主服务，请稍后再试") from exc
    body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    if r.status_code != 200:
        raise HTTPException(status_code=r.status_code if r.status_code < 500 else 502, detail=body.get("detail") or "登录失败")
    token = body.get("token") or ""
    try:
        _check_admin(token)
    except HTTPException:
        try:
            httpx.post(f"{main_url()}/api/account/logout", headers={"X-Access-Token": token}, timeout=5.0)
        except httpx.HTTPError:
            pass
        raise
    return {"ok": True, "token": token, "username": (body.get("account") or {}).get("username") or req.username}


@app.post("/api/logout")
def logout(
    authorization: str | None = Header(default=None),
    x_access_token: str | None = Header(default=None),
) -> dict[str, Any]:
    token = _token(authorization, x_access_token)
    with _auth_lock:
        _auth_ok.pop(token, None)
    if token and auth_mode() != "none":
        try:
            httpx.post(f"{main_url()}/api/account/logout", headers={"X-Access-Token": token}, timeout=5.0)
        except httpx.HTTPError:
            pass
    return {"ok": True}


@app.get("/api/config", dependencies=[Depends(require_admin)])
def config() -> dict[str, Any]:
    oauth_ok = _oauth_path().exists()
    return {
        "evals": [
            {"id": k, **{f: v[f] for f in ("title", "description", "default_trials", "parts", "scenario_filter")},
             "scenarios": _scenario_ids(k)}
            for k, v in EVALS.items()
        ],
        "kinds": list(KINDS),
        "embeddings": list(EMBEDDINGS),
        "credentials": {"chatgpt_oauth": oauth_ok, "api_key": bool(os.environ.get("EVAL_API_KEY", "").strip())},
        "models": _oauth_models(),
        "defaults": {
            "kind": "chatgpt_oauth" if oauth_ok else "deepseek",
            "model": os.environ.get("EVAL_DEFAULT_MODEL", "gpt-6.2-sol" if oauth_ok else "deepseek-v4-pro"),
            "base_url": os.environ.get("EVAL_DEFAULT_BASE_URL", "https://api.deepseek.com/v1"),
        },
        "running": _running_id(),
        "host": os.uname().nodename if hasattr(os, "uname") else "",
    }


@app.get("/api/runs", dependencies=[Depends(require_admin)])
def list_runs() -> dict[str, Any]:
    items = []
    for d in sorted((p for p in data_dir().iterdir() if p.is_dir() and RUN_ID_RE.match(p.name)), key=lambda p: p.name, reverse=True):
        try:
            meta = _read_meta(d)
        except (OSError, ValueError):
            continue
        items.append({**meta, "progress": _progress(d)})
    return {"items": items, "running": _running_id()}


@app.post("/api/runs", dependencies=[Depends(require_admin)])
def start_run(req: StartRequest) -> dict[str, Any]:
    spec = EVALS.get(req.eval)
    if not spec:
        raise HTTPException(status_code=400, detail="未知的评测")
    if req.kind not in KINDS:
        raise HTTPException(status_code=400, detail="未知的模型提供商")
    if not MODEL_RE.match(req.model):
        raise HTTPException(status_code=400, detail="模型名只能包含字母、数字和 . _ : / @ + -")
    if req.embedding not in EMBEDDINGS:
        raise HTTPException(status_code=400, detail="未知的 Embedding 模式")
    args = ["--kind", req.kind, "--model", req.model, "--trials", str(req.trials), "--embedding", req.embedding]
    if req.kind == "chatgpt_oauth":
        if not _oauth_path().exists():
            raise HTTPException(status_code=400, detail="服务器上还没有 ChatGPT 登录，请先在 App 设置里用 ChatGPT 授权登录")
    else:
        if not os.environ.get("EVAL_API_KEY", "").strip():
            raise HTTPException(status_code=400, detail="服务器没有配置 EVAL_API_KEY，只能用 ChatGPT 登录跑评测")
        if not URL_RE.match(req.base_url):
            raise HTTPException(status_code=400, detail="接口地址需要是 https:// 开头的网址")
        args += ["--base-url", req.base_url]
    if req.only:
        if not spec["scenario_filter"]:
            raise HTTPException(status_code=400, detail="这个评测不支持只跑部分场景")
        known = {s["id"] for s in _scenario_ids(req.eval)}
        bad = [s for s in req.only if s not in known]
        if bad:
            raise HTTPException(status_code=400, detail=f"未知场景：{', '.join(bad[:5])}")
        args += ["--only", *req.only]
    if req.parts:
        if not spec["parts"] or any(p not in spec["parts"] for p in req.parts):
            raise HTTPException(status_code=400, detail="未知的评测部分")
        args += ["--parts", *req.parts]

    with _lock:
        if any(p.poll() is None for p in _procs.values()):
            raise HTTPException(status_code=409, detail="已有一个评测在运行，等它结束或先停止它")
        run_id = f"{datetime.now().strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(2)}"
        d = data_dir() / run_id
        d.mkdir(parents=True)
        cmd = [
            os.environ.get("EVAL_PYTHON") or sys.executable,
            str(EVALS_DIR / req.eval / "run_eval.py"),
            *args,
            "--events", str(d / "events.jsonl"),
            "--out", str(d / "results"),
        ]
        env = {**os.environ, "PYTHONUNBUFFERED": "1"}
        log = (d / "stdout.log").open("w", encoding="utf-8")
        proc = subprocess.Popen(cmd, cwd=str(APP_ROOT), stdout=log, stderr=subprocess.STDOUT, env=env, start_new_session=True)
        log.close()
        _procs[run_id] = proc
        meta = {
            "id": run_id, "eval": req.eval, "title": spec["title"], "status": "running", "pid": proc.pid,
            "params": req.model_dump(), "started_at": datetime.now().isoformat(timespec="seconds"), "ended_at": None,
        }
        _write_meta(d, meta)
    threading.Thread(target=_watch, args=(run_id, proc), daemon=True).start()
    _prune()
    return {"ok": True, "run": meta}


@app.get("/api/runs/{run_id}", dependencies=[Depends(require_admin)])
def get_run(run_id: str) -> dict[str, Any]:
    d = _run_dir(run_id)
    return {**_read_meta(d), "progress": _progress(d)}


@app.get("/api/runs/{run_id}/events", dependencies=[Depends(require_admin)])
def run_events(run_id: str, offset: int = 0) -> dict[str, Any]:
    d = _run_dir(run_id)
    path = d / "events.jsonl"
    size = path.stat().st_size if path.exists() else 0
    offset = max(0, min(offset, size))
    events: list[dict[str, Any]] = []
    new_offset = offset
    if size > offset:
        with path.open("rb") as fh:
            fh.seek(offset)
            chunk = fh.read(MAX_CHUNK)
        cut = chunk.rfind(b"\n")
        if cut >= 0:
            chunk = chunk[: cut + 1]
            new_offset = offset + len(chunk)
            for line in chunk.splitlines():
                if not line.strip():
                    continue
                try:
                    events.append(json.loads(line))
                except ValueError:
                    continue
    meta = _read_meta(d)
    return {"events": events, "offset": new_offset, "size": size, "status": meta.get("status"), "more": new_offset < size}


@app.get("/api/runs/{run_id}/log", dependencies=[Depends(require_admin)])
def run_log(run_id: str) -> dict[str, Any]:
    d = _run_dir(run_id)
    try:
        text = (d / "stdout.log").read_text(encoding="utf-8", errors="replace")
    except OSError:
        text = ""
    return {"text": text[-200_000:]}


@app.post("/api/runs/{run_id}/stop", dependencies=[Depends(require_admin)])
def stop_run(run_id: str) -> dict[str, Any]:
    _run_dir(run_id)
    with _lock:
        proc = _procs.get(run_id)
        if not proc or proc.poll() is not None:
            raise HTTPException(status_code=409, detail="这次运行已经结束")
        _stop_requested.add(run_id)
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except OSError:
        pass

    def _force() -> None:
        time.sleep(8)
        if proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass

    threading.Thread(target=_force, daemon=True).start()
    return {"ok": True}


@app.delete("/api/runs/{run_id}", dependencies=[Depends(require_admin)])
def delete_run(run_id: str) -> dict[str, Any]:
    d = _run_dir(run_id)
    with _lock:
        if run_id in _procs and _procs[run_id].poll() is None:
            raise HTTPException(status_code=409, detail="运行中的评测不能删除，请先停止")
    shutil.rmtree(d, ignore_errors=True)
    _progress_cache.pop(run_id, None)
    return {"ok": True}
