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
    EVAL_SANDBOX_IDLE   seconds before an idle persona sandbox is stopped (default 1200)

Persona lab (``evals/persona-lab/``): generate a fictional persona with a full memory
vault and test scripts, chat with it through a sandbox backend (a real ``app.main``
on 127.0.0.1 with the persona's own vault, database and config, proxied by this
console), and run its scripts as an eval. Personas live in ``<data>/personas/``.
The phone-style page is served at ``/m``.

Onboarding journey (``evals/persona-lab/journey.py``, page ``/j``): a persona that starts
with an empty vault; a simulated user (the model, playing a hidden truth profile) fills
it in a few facts per step through the sandbox, and a judge model grades every write,
then a recall stress test (long / repeated / oblique / feelings-only messages) and a
final report. The steps run inside the sandbox; state is read from
``<data>/personas/<id>/journey/``.

Local use (from apps/decision-advisor):
    EVAL_CONSOLE_AUTH=none uv run uvicorn evals.console.server:app --port 8791
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import json
import logging
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import zipfile
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from . import exporter

APP_ROOT = Path(__file__).resolve().parents[2]
EVALS_DIR = APP_ROOT / "evals"
PAGE_PATH = Path(__file__).resolve().parent / "index.html"
MOBILE_PATH = Path(__file__).resolve().parent / "mobile.html"
JOURNEY_PATH = Path(__file__).resolve().parent / "journey.html"
LAB_DIR = EVALS_DIR / "persona-lab"
logger = logging.getLogger(__name__)

KINDS = ("chatgpt_oauth", "deepseek", "openai_compatible", "claude", "gemini")
EMBEDDINGS = ("local_bge_zh", "disabled")
MODEL_RE = re.compile(r"^[A-Za-z0-9._:/@+-]{1,100}$")
URL_RE = re.compile(r"^https://[A-Za-z0-9.-]+(:\d{1,5})?(/[A-Za-z0-9._~/-]*)?$")
RUN_ID_RE = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{4}$")
PERSONA_RE = re.compile(r"^p\d{8}-\d{6}-[0-9a-f]{4}$")
SESSION_RE = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
MODES = ("chat", "decision", "reflect", "interview")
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
    if EVALS.get(eval_id, {}).get("lab"):
        return []  # persona-lab scripts belong to a persona, see /api/personas/{id}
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
    "persona-script": {
        "title": "人物剧本测试 · 记忆读写",
        "description": "用生成的测试人物跑它的剧本：每个剧本从同一份人物记忆库开始，检查对话读取了该读的记忆、敏感内容没外泄、新信息正确写入且旧信息没丢。",
        "default_trials": 1,
        "parts": None,
        "scenario_filter": True,
        "lab": True,
        "script": "persona-lab/run_eval.py",
    },
    "persona-generate": {
        "title": "生成测试人物",
        "description": "让模型生成一个虚构人物的完整记忆库和测试剧本。",
        "default_trials": 1,
        "parts": None,
        "scenario_filter": False,
        "lab": True,
        "script": "persona-lab/generate.py",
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
    stop = threading.Event()
    threading.Thread(target=_reap_sandbox, args=(stop,), daemon=True).start()
    yield
    stop.set()
    _stop_sandbox()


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
    persona: str = ""
    brief: str = Field(default="", max_length=500)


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


@app.get("/j", response_class=HTMLResponse, include_in_schema=False)
def journey_page() -> HTMLResponse:
    return HTMLResponse(
        JOURNEY_PATH.read_text(encoding="utf-8"),
        headers={
            "Cache-Control": "no-store",
            "X-Robots-Tag": "noindex, nofollow",
            "X-Frame-Options": "DENY",
            "Referrer-Policy": "no-referrer",
        },
    )


@app.get("/m", response_class=HTMLResponse, include_in_schema=False)
def mobile_page() -> HTMLResponse:
    return HTMLResponse(
        MOBILE_PATH.read_text(encoding="utf-8"),
        headers={
            "Cache-Control": "no-store",
            "X-Robots-Tag": "noindex, nofollow",
            "X-Frame-Options": "DENY",
            "Referrer-Policy": "no-referrer",
        },
    )


@app.get("/assets/{asset}", include_in_schema=False)
def image_progress_asset(asset: str) -> Response:
    media_type = {"image-progress.js": "text/javascript", "image-progress.css": "text/css"}.get(asset)
    if not media_type:
        raise HTTPException(status_code=404)
    return Response(
        MOBILE_PATH.with_name(asset).read_text(encoding="utf-8"),
        media_type=media_type,
        headers={"Cache-Control": "no-cache"},
    )


MANIFEST = {
    "name": "决策顾问 · 评测",
    "short_name": "顾问评测",
    "start_url": "/m",
    "scope": "/",
    "display": "standalone",
    "background_color": "#f2f5f3",
    "theme_color": "#257455",
    "icons": [{"src": "/m/icon.svg", "sizes": "any", "type": "image/svg+xml", "purpose": "any"}],
}
ICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512"><rect width="512" height="512" rx="112" fill="#257455"/>'
    '<path d="M150 300c-34 0-60-26-60-58s26-58 60-58c8-46 48-80 96-80 42 0 78 26 92 64 46 0 84 36 84 82s-38 82-84 82H170"'
    ' fill="none" stroke="#e6f6ee" stroke-width="30" stroke-linecap="round" stroke-linejoin="round"/>'
    '<path d="M196 386l40 40 84-96" fill="none" stroke="#5ac89d" stroke-width="30" stroke-linecap="round" stroke-linejoin="round"/></svg>'
)


@app.get("/manifest.webmanifest", include_in_schema=False)
def manifest() -> JSONResponse:
    return JSONResponse(MANIFEST, media_type="application/manifest+json")


@app.get("/m/icon.svg", include_in_schema=False)
def icon() -> Response:
    return Response(ICON_SVG, media_type="image/svg+xml", headers={"Cache-Control": "public, max-age=86400"})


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
            {"id": k, **{f: v[f] for f in ("title", "description", "default_trials", "parts", "scenario_filter")}, "lab": bool(v.get("lab")),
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


def _provider_args(kind: str, model: str, base_url: str, embedding: str) -> list[str]:
    if kind not in KINDS:
        raise HTTPException(status_code=400, detail="未知的模型提供商")
    if not MODEL_RE.match(model):
        raise HTTPException(status_code=400, detail="模型名只能包含字母、数字和 . _ : / @ + -")
    if embedding not in EMBEDDINGS:
        raise HTTPException(status_code=400, detail="未知的 Embedding 模式")
    args = ["--kind", kind, "--model", model, "--embedding", embedding]
    if kind == "chatgpt_oauth":
        if not _oauth_path().exists():
            raise HTTPException(status_code=400, detail="服务器上还没有 ChatGPT 登录，请先在 App 设置里用 ChatGPT 授权登录")
    else:
        if not os.environ.get("EVAL_API_KEY", "").strip():
            raise HTTPException(status_code=400, detail="服务器没有配置 EVAL_API_KEY，只能用 ChatGPT 登录跑评测")
        if not URL_RE.match(base_url):
            raise HTTPException(status_code=400, detail="接口地址需要是 https:// 开头的网址")
        args += ["--base-url", base_url]
    return args


@app.post("/api/runs", dependencies=[Depends(require_admin)])
def start_run(req: StartRequest) -> dict[str, Any]:
    spec = EVALS.get(req.eval)
    if not spec:
        raise HTTPException(status_code=400, detail="未知的评测")
    args = _provider_args(req.kind, req.model, req.base_url, req.embedding) + ["--trials", str(req.trials)]
    persona_id = ""
    if req.eval == "persona-script":
        pdir = _persona_dir(req.persona)
        persona_id = pdir.name
        known = {s["id"] for s in _persona_scripts(pdir)}
        if not known:
            raise HTTPException(status_code=400, detail="这个人物没有测试剧本，换一个人物或重新生成")
        bad = [s for s in req.only if s not in known]
        if bad:
            raise HTTPException(status_code=400, detail=f"未知剧本：{', '.join(bad[:5])}")
        args += ["--persona-dir", str(pdir)]
        if req.only:
            args += ["--only", *req.only]
    elif req.only:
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
    brief = re.sub(r"[\x00-\x1f\x7f]+", " ", req.brief).strip()

    # One heavy process at a time on a 2 GB VPS: a run replaces the chat sandbox.
    if _booting_pids() or _journey_busy():
        raise HTTPException(status_code=409, detail="建档旅程正在跑一步，等它结束或先暂停")
    _stop_sandbox()
    with _lock:
        if any(p.poll() is None for p in _procs.values()):
            raise HTTPException(status_code=409, detail="已有一个评测在运行，等它结束或先停止它")
        run_id = f"{datetime.now().strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(2)}"
        d = data_dir() / run_id
        d.mkdir(parents=True)
        if req.eval == "persona-generate":
            persona_id = f"p{run_id}"
            args += ["--persona-dir", str(personas_dir() / persona_id), "--brief", brief]
        cmd = [
            os.environ.get("EVAL_PYTHON") or sys.executable,
            str(EVALS_DIR / spec.get("script", f"{req.eval}/run_eval.py")),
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
            "params": {**req.model_dump(), "brief": brief}, "persona": persona_id or None,
            "started_at": datetime.now().isoformat(timespec="seconds"), "ended_at": None,
        }
        _write_meta(d, meta)
    threading.Thread(target=_watch, args=(run_id, proc), daemon=True).start()
    _prune()
    return {"ok": True, "run": meta}


@app.get("/api/runs/{run_id}", dependencies=[Depends(require_admin)])
def get_run(run_id: str) -> dict[str, Any]:
    d = _run_dir(run_id)
    return {**_read_meta(d), "progress": _progress(d)}


def _read_jsonl(path: Path, offset: int) -> tuple[list[dict[str, Any]], int, int]:
    """Whole lines from byte ``offset``: (events, new offset, file size)."""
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
    return events, new_offset, size


@app.get("/api/runs/{run_id}/events", dependencies=[Depends(require_admin)])
def run_events(run_id: str, offset: int = 0) -> dict[str, Any]:
    d = _run_dir(run_id)
    events, new_offset, size = _read_jsonl(d / "events.jsonl", offset)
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


@app.get("/api/runs/{run_id}/export", dependencies=[Depends(require_admin)])
def export_run(run_id: str) -> Response:
    d = _run_dir(run_id)
    content, filename = exporter.build_run_export_zip(d)
    return _export_response(content, "application/zip", f"eval-{run_id}.zip", filename, inline=False)


# ---------- persona lab: personas ----------

FM_TITLE_RE = re.compile(r"^title:\s*(.+?)\s*$", re.MULTILINE)
FM_PRIVACY_RE = re.compile(r"^privacy:\s*(\w+)", re.MULTILINE)
FM_BLOCK_RE = re.compile(r"\A---\n.*?\n---\n?", re.DOTALL)
PRIVATE_RE = re.compile(r"<private>.*?</private>", re.DOTALL | re.IGNORECASE)


def personas_dir() -> Path:
    d = data_dir() / "personas"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _persona_dir(pid: str) -> Path:
    if not PERSONA_RE.match(pid or ""):
        raise HTTPException(status_code=404, detail="没有这个人物")
    d = personas_dir() / pid
    if not (d / "persona.json").exists():
        raise HTTPException(status_code=404, detail="没有这个人物")
    return d


def _load_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _persona_scripts(d: Path) -> list[dict[str, Any]]:
    data = _load_json(d / "scripts.json", {})
    return data.get("scripts", []) if isinstance(data, dict) else []


def _snapshot(vault: Path) -> dict[str, str]:
    if not vault.exists():
        return {}
    return {p.relative_to(vault).as_posix(): p.read_text(encoding="utf-8", errors="replace") for p in sorted(vault.rglob("*.md"))}


def _diff(before: dict[str, str], after: dict[str, str]) -> list[dict[str, Any]]:
    out = []
    for p in sorted(set(before) | set(after)):
        b, a = before.get(p), after.get(p)
        if b != a:
            out.append({"path": p, "status": "created" if b is None else "removed" if a is None else "modified", "before": b, "after": a})
    return out


def _fresh_sandbox(d: Path) -> Path:
    sb = d / "sandbox"
    shutil.rmtree(sb, ignore_errors=True)
    sb.mkdir(parents=True)
    shutil.copytree(d / "seed", sb / "vault")
    return sb


def _persona_running(pid: str) -> bool:
    for rid, proc in list(_procs.items()):
        if proc.poll() is None:
            try:
                if _read_meta(data_dir() / rid).get("persona") == pid:
                    return True
            except (OSError, ValueError):
                pass
    return False


@app.get("/api/personas", dependencies=[Depends(require_admin)])
def list_personas() -> dict[str, Any]:
    items = []
    now = time.time()
    for d in sorted(personas_dir().iterdir(), key=lambda p: p.name, reverse=True):
        if not (d.is_dir() and PERSONA_RE.match(d.name)):
            continue
        meta = _load_json(d / "persona.json", None)
        if not meta:
            # A failed or abandoned generation: clean up after an hour.
            if now - d.stat().st_mtime > 3600 and not _persona_running(d.name):
                shutil.rmtree(d, ignore_errors=True)
            continue
        items.append(meta)
    return {"items": items, "sandbox": _sandbox_status()}


@app.get("/api/personas/{pid}", dependencies=[Depends(require_admin)])
def get_persona(pid: str) -> dict[str, Any]:
    d = _persona_dir(pid)
    return {**_load_json(d / "persona.json", {}), "scripts_list": _persona_scripts(d), "sandbox": _sandbox_status()}


@app.delete("/api/personas/{pid}", dependencies=[Depends(require_admin)])
def delete_persona(pid: str) -> dict[str, Any]:
    d = _persona_dir(pid)
    if pid in _booting_pids():
        raise HTTPException(status_code=409, detail="这个人物正在启动沙盒，请稍候")
    if _persona_running(pid):
        raise HTTPException(status_code=409, detail="这个人物的剧本测试还在运行，先停止它")
    if (_sb or {}).get("persona") == pid:
        _stop_sandbox()
    shutil.rmtree(d, ignore_errors=True)
    return {"ok": True}


def _snippet(text: str, limit: int = 90) -> str:
    """First words of a memory file's body, for list rows (frontmatter, headings and private blocks dropped)."""
    body = FM_BLOCK_RE.sub("", text, count=1)
    body = PRIVATE_RE.sub("", body)
    lines = [ln.strip().lstrip("#>-*").strip() for ln in body.splitlines()]
    flat = " ".join(ln for ln in lines if ln)
    return flat[:limit]


@app.get("/api/personas/{pid}/files", dependencies=[Depends(require_admin)])
def persona_files(pid: str) -> dict[str, Any]:
    d = _persona_dir(pid)
    seed, cur = _snapshot(d / "seed"), _snapshot(d / "sandbox" / "vault")
    if not (d / "sandbox" / "vault").exists():
        cur = dict(seed)
    files = []
    for p in sorted(set(seed) | set(cur)):
        text = cur.get(p) if p in cur else seed[p]
        m, pv = FM_TITLE_RE.search(text), FM_PRIVACY_RE.search(text)
        status = "same" if seed.get(p) == cur.get(p) else "created" if p not in seed else "removed" if p not in cur else "modified"
        files.append({"path": p, "title": (m.group(1).strip("'\"") if m else Path(p).stem), "privacy": pv.group(1) if pv else "private",
                      "size": len(text), "status": status, "snippet": _snippet(text)})
    return {"files": files, "changed": sum(1 for f in files if f["status"] != "same")}


@app.get("/api/personas/{pid}/file", dependencies=[Depends(require_admin)])
def persona_file(pid: str, path: str) -> dict[str, Any]:
    d = _persona_dir(pid)
    rel = path.strip().lstrip("/")
    if not rel.endswith(".md") or ".." in rel.split("/") or "\\" in rel:
        raise HTTPException(status_code=400, detail="文件路径不合法")

    def read(root: Path) -> str | None:
        target = (root / rel).resolve()
        if root.resolve() not in target.parents or not target.is_file():
            return None
        return target.read_text(encoding="utf-8", errors="replace")

    seed = read(d / "seed")
    sandbox_vault = d / "sandbox" / "vault"
    cur = read(sandbox_vault) if sandbox_vault.exists() else seed
    if seed is None and cur is None:
        raise HTTPException(status_code=404, detail="没有这个文件")
    return {"path": rel, "seed": seed, "current": cur}


def _export_response(content: bytes | str, media_type: str, ascii_name: str, utf8_name: str, *, inline: bool = False) -> Response:
    disp = "inline" if inline else "attachment"
    return Response(
        content=content,
        media_type=media_type,
        headers={
            "Content-Disposition": f'{disp}; filename="{ascii_name}"; filename*=UTF-8\'\'{quote(utf8_name)}',
            "Cache-Control": "no-store",
        },
    )


_img_busy: set[Path] = set()
_img_tasks: set[asyncio.Task[dict[str, Any] | None]] = set()


class ImageGenRequest(BaseModel):
    style: str = Field(default="infographic", pattern="^(infographic|portrait|mindmap_art)$")
    custom_prompt: str = Field(default="", max_length=500)
    kind: str | None = None
    model: str | None = None
    base_url: str | None = None


@app.get("/api/personas/{pid}/export", dependencies=[Depends(require_admin)])
def export_persona(pid: str) -> Response:
    """All of a persona's memory files as a Markdown ZIP (sandbox changes included), like the app's /api/vault/export."""
    d = _persona_dir(pid)
    root = d / "sandbox" / "vault"
    if not root.exists():
        root = d / "seed"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        if root.exists():
            for path in sorted(root.rglob("*.md")):
                rel = path.relative_to(root)
                if any(part.startswith(".") for part in rel.parts) or path.is_symlink() or not path.is_file():
                    continue
                zf.write(path, arcname=rel.as_posix())
    name = re.sub(r"[\\/:*?\"<>|\s]+", "", str(_load_json(d / "persona.json", {}).get("name") or ""))[:40] or pid
    filename = f"{name}-记忆库-{datetime.now():%Y%m%d}.zip"
    return Response(
        content=buf.getvalue(),
        media_type="application/zip",
        headers={
            "Content-Disposition": f"attachment; filename=\"{pid}.zip\"; filename*=UTF-8''{quote(filename)}",
            "Cache-Control": "no-store",
        },
    )


@app.get("/api/personas/{pid}/export/summary", dependencies=[Depends(require_admin)])
def export_summary(pid: str) -> dict[str, Any]:
    d = _persona_dir(pid)
    bundle = exporter.load_persona_bundle(d)
    return exporter.build_summary(bundle)


@app.get("/api/personas/{pid}/export/chat", dependencies=[Depends(require_admin)])
def export_chat(pid: str, format: str = "md", inline: bool = False) -> Response:
    d = _persona_dir(pid)
    bundle = exporter.load_persona_bundle(d)
    safe = exporter._safe_filename(bundle["name"], pid)
    fmt = format.lower().strip()
    if fmt == "json":
        payload = json.dumps(exporter.build_chat_history_data(bundle), ensure_ascii=False, indent=2)
        return _export_response(payload, "application/json; charset=utf-8", f"{pid}-chat.json", f"{safe}-聊天记录.json", inline=inline)
    if fmt == "md":
        payload = exporter.build_chat_history_md(bundle)
        return _export_response(payload, "text/markdown; charset=utf-8", f"{pid}-chat.md", f"{safe}-聊天记录.md", inline=inline)
    raise HTTPException(status_code=400, detail="不支持的导出格式")


@app.get("/api/personas/{pid}/export/tools", dependencies=[Depends(require_admin)])
def export_tools(pid: str, format: str = "md", inline: bool = False) -> Response:
    d = _persona_dir(pid)
    bundle = exporter.load_persona_bundle(d)
    safe = exporter._safe_filename(bundle["name"], pid)
    fmt = format.lower().strip()
    if fmt == "json":
        payload = json.dumps(exporter.build_tool_calls_data(bundle), ensure_ascii=False, indent=2)
        return _export_response(payload, "application/json; charset=utf-8", f"{pid}-tools.json", f"{safe}-工具调用记录.json", inline=inline)
    if fmt == "md":
        payload = exporter.build_tool_calls_md(bundle)
        return _export_response(payload, "text/markdown; charset=utf-8", f"{pid}-tools.md", f"{safe}-工具调用记录.md", inline=inline)
    raise HTTPException(status_code=400, detail="不支持的导出格式")


@app.get("/api/personas/{pid}/export/prompts", dependencies=[Depends(require_admin)])
def export_prompts(pid: str, format: str = "md", inline: bool = False) -> Response:
    d = _persona_dir(pid)
    bundle = exporter.load_persona_bundle(d)
    safe = exporter._safe_filename(bundle["name"], pid)
    fmt = format.lower().strip()
    if fmt == "json":
        payload = json.dumps(exporter.build_prompt_injections_data(bundle), ensure_ascii=False, indent=2)
        return _export_response(payload, "application/json; charset=utf-8", f"{pid}-prompts.json", f"{safe}-提示词注入记录.json", inline=inline)
    if fmt == "md":
        payload = exporter.build_prompt_injections_md(bundle)
        return _export_response(payload, "text/markdown; charset=utf-8", f"{pid}-prompts.md", f"{safe}-提示词注入记录.md", inline=inline)
    raise HTTPException(status_code=400, detail="不支持的导出格式")


@app.get("/api/personas/{pid}/export/mindmap", dependencies=[Depends(require_admin)])
def export_mindmap(pid: str, format: str = "html", inline: bool = False) -> Response:
    d = _persona_dir(pid)
    bundle = exporter.load_persona_bundle(d)
    safe = exporter._safe_filename(bundle["name"], pid)
    fmt = format.lower().strip()
    if fmt == "html":
        return _export_response(exporter.build_mindmap_html(bundle), "text/html; charset=utf-8", f"{pid}-mindmap.html", f"{safe}-思维导图.html", inline=inline)
    if fmt == "svg":
        return _export_response(exporter.build_mindmap_svg(bundle), "image/svg+xml; charset=utf-8", f"{pid}-mindmap.svg", f"{safe}-思维导图.svg", inline=inline)
    if fmt == "md":
        return _export_response(exporter.build_mindmap_md(bundle), "text/markdown; charset=utf-8", f"{pid}-mindmap.md", f"{safe}-思维导图.md", inline=inline)
    if fmt == "mmd":
        return _export_response(exporter.build_mindmap_mmd(bundle), "text/plain; charset=utf-8", f"{pid}-mindmap.mmd", f"{safe}-思维导图.mmd", inline=inline)
    if fmt == "json":
        payload = json.dumps(exporter.build_mindmap_tree(bundle), ensure_ascii=False, indent=2)
        return _export_response(payload, "application/json; charset=utf-8", f"{pid}-mindmap.json", f"{safe}-思维导图.json", inline=inline)
    raise HTTPException(status_code=400, detail="不支持的思维导图格式")


@app.get("/api/personas/{pid}/export/report", dependencies=[Depends(require_admin)])
def export_report(pid: str, format: str = "html", inline: bool = False) -> Response:
    d = _persona_dir(pid)
    bundle = exporter.load_persona_bundle(d)
    safe = exporter._safe_filename(bundle["name"], pid)
    fmt = format.lower().strip()
    if fmt == "html":
        return _export_response(exporter.build_report_html(bundle), "text/html; charset=utf-8", f"{pid}-report.html", f"{safe}-整体报告.html", inline=inline)
    if fmt == "md":
        return _export_response(exporter.build_report_md(bundle), "text/markdown; charset=utf-8", f"{pid}-report.md", f"{safe}-整体报告.md", inline=inline)
    raise HTTPException(status_code=400, detail="不支持的报告格式")


@app.get("/api/personas/{pid}/export/image", dependencies=[Depends(require_admin)])
def export_image_meta(pid: str) -> dict[str, Any]:
    d = _persona_dir(pid)
    meta = exporter.load_generated_image_meta(d)
    if not meta:
        return {"exists": False}
    return meta


@app.get("/api/personas/{pid}/export/image/file", dependencies=[Depends(require_admin)])
def export_image_file(pid: str, inline: bool = False) -> Response:
    d = _persona_dir(pid)
    info = exporter.get_generated_image_file(d)
    if not info:
        raise HTTPException(status_code=404, detail="还没有生成图片")
    path, media_type, fname = info
    meta = exporter.load_generated_image_meta(d) or {}
    pname = exporter._safe_filename(str(_load_json(d / "persona.json", {}).get("name") or ""), pid)
    ext = Path(fname).suffix or (".svg" if "svg" in media_type else ".png")
    utf8_name = f"{pname}-{meta.get('style_label') or 'GPT图片'}{ext}"
    return _export_response(path.read_bytes(), media_type, fname, utf8_name, inline=inline)


def _image_progress_path(persona_dir: Path) -> Path:
    return exporter.exports_dir(persona_dir) / "image_progress.json"


@app.get("/api/personas/{pid}/export/image/progress", dependencies=[Depends(require_admin)])
async def export_image_progress(pid: str) -> JSONResponse:
    d = _persona_dir(pid)
    state = _load_json(_image_progress_path(d), None)
    if not isinstance(state, dict) or not state.get("events"):
        state = {"status": "idle"}
    else:
        if state["status"] == "running" and d not in _img_busy:
            state["status"] = "interrupted"
        events = state["events"]
        end = time.time() if state["status"] == "running" else events[-1]["at"]
        state["elapsed_seconds"] = max(0, round(end - events[0]["at"]))
    return JSONResponse(state, headers={"Cache-Control": "no-store"})


@app.post("/api/personas/{pid}/export/image", dependencies=[Depends(require_admin)])
async def generate_export_image(pid: str, req: ImageGenRequest, background: bool = False) -> Any:
    d = _persona_dir(pid)
    if req.kind or req.model or req.base_url:
        eff_kind = req.kind or "chatgpt_oauth"
        eff_model = req.model or "gpt-6.2-sol"
        eff_base = req.base_url or "https://api.deepseek.com/v1"
        if eff_kind not in KINDS:
            raise HTTPException(status_code=400, detail="未知的模型提供商")
        if not MODEL_RE.match(eff_model):
            raise HTTPException(status_code=400, detail="模型名不合法")
        if eff_kind != "chatgpt_oauth" and req.base_url and not URL_RE.match(eff_base):
            raise HTTPException(status_code=400, detail="接口地址需要是 https:// 开头的网址")
    if d in _img_busy:
        raise HTTPException(status_code=409, detail="正在生成图片，请稍候")
    path = _image_progress_path(d)
    state: dict[str, Any] = {
        "id": secrets.token_hex(8),
        "style": req.style,
        "status": "running",
        "elapsed_seconds": 0,
        "events": [],
    }

    def progress(stage: str, **fields: str) -> None:
        if stage in ("done", "failed", "interrupted"):
            state["status"] = stage
        state["events"].append({"stage": stage, "at": time.time(), **fields})
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)

    path.parent.mkdir(parents=True, exist_ok=True)
    progress("preparing")
    _img_busy.add(d)
    if background:
        task = asyncio.create_task(_run_export_image(d, req, progress, background=True))
        _img_tasks.add(task)
        task.add_done_callback(_img_tasks.discard)
        return JSONResponse(state, status_code=202, headers={"Cache-Control": "no-store"})
    return await _run_export_image(d, req, progress, background=False)


async def _run_export_image(
    d: Path, req: ImageGenRequest, progress: Callable[..., None], *, background: bool,
) -> dict[str, Any] | None:
    try:
        meta = await exporter.generate_persona_image(
            d,
            style=req.style,
            custom_prompt=req.custom_prompt,
            kind=req.kind,
            model=req.model,
            base_url=req.base_url,
            on_progress=progress,
        )
        progress("done", method=meta["method"], revised_prompt=meta["revised_prompt"])
        return {"ok": True, **meta}
    except asyncio.CancelledError:
        progress("interrupted")
        raise
    except Exception:
        progress("failed")
        if not background:
            raise
        logger.exception("Background image generation failed for %s", d.name)
        return None
    finally:
        _img_busy.discard(d)


@app.get("/api/personas/{pid}/export/full", dependencies=[Depends(require_admin)])
def export_full(pid: str) -> Response:
    d = _persona_dir(pid)
    content, filename = exporter.build_full_export_zip(d)
    return _export_response(content, "application/zip", f"{pid}-full.zip", filename, inline=False)


@app.post("/api/personas/{pid}/reset", dependencies=[Depends(require_admin)])
def reset_persona(pid: str) -> dict[str, Any]:
    d = _persona_dir(pid)
    if pid in _booting_pids():
        raise HTTPException(status_code=409, detail="建档旅程正在启动沙盒，请稍候")
    if (_sb or {}).get("persona") == pid:
        if _journey_busy():
            raise HTTPException(status_code=409, detail="建档旅程正在跑一步，先暂停再重置")
        _stop_sandbox()
    shutil.rmtree(d / "exports", ignore_errors=True)
    _fresh_sandbox(d)
    return {"ok": True}


@app.get("/api/personas/{pid}/llm", dependencies=[Depends(require_admin)])
def persona_llm_log(pid: str, offset: int = 0, tail: bool = False) -> dict[str, Any]:
    """Model calls made by the sandbox; ``tail`` skips to the end so a live view only sees new calls."""
    d = _persona_dir(pid)
    path = d / "sandbox" / "llm.jsonl"
    if tail:
        size = path.stat().st_size if path.exists() else 0
        return {"events": [], "offset": size, "size": size, "more": False}
    events, new_offset, size = _read_jsonl(path, offset)
    return {"events": events, "offset": new_offset, "size": size, "more": new_offset < size}


# ---------- persona lab: sandbox backend ----------

_sb_lock = threading.Lock()
_sb: dict[str, Any] | None = None


def _sandbox_idle() -> int:
    try:
        return max(60, int(os.environ.get("EVAL_SANDBOX_IDLE", "1200")))
    except ValueError:
        return 1200


def _sandbox_status() -> dict[str, Any]:
    sb = _sb
    if not sb or sb["proc"].poll() is not None:
        return {"running": False, "persona": None}
    return {"running": True, "persona": sb["persona"], "params": sb["params"], "started_at": sb["started_at"], "idle_stop_sec": _sandbox_idle()}


def _stop_sandbox() -> None:
    global _sb
    with _sb_lock:
        sb, _sb = _sb, None
    if not sb:
        return
    proc = sb["proc"]
    if proc.poll() is None:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
            proc.wait(timeout=8)
        except (OSError, subprocess.TimeoutExpired):
            with contextlib.suppress(OSError):
                os.killpg(proc.pid, signal.SIGKILL)


def _journey_busy() -> bool:
    """Is the running sandbox in the middle of an onboarding-journey action?"""
    sb = _sb
    if not sb or sb["proc"].poll() is not None or not (personas_dir() / sb["persona"] / "journey").is_dir():
        return False
    try:
        r = httpx.get(f"http://127.0.0.1:{sb['port']}/lab/journey/busy", headers={"X-Access-Token": sb["token"]}, timeout=3.0)
        return bool(r.json().get("busy"))
    except (httpx.HTTPError, ValueError):
        return False


def _reap_sandbox(stop: threading.Event) -> None:
    while not stop.wait(30):
        sb = _sb
        if sb and sb["proc"].poll() is None and time.time() - sb["last_used"] > _sandbox_idle() and _journey_busy():
            sb["last_used"] = time.time()  # auto-play keeps going with the page closed
            continue
        if sb and (sb["proc"].poll() is not None or time.time() - sb["last_used"] > _sandbox_idle()):
            _stop_sandbox()


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class SandboxRequest(BaseModel):
    kind: str = "chatgpt_oauth"
    model: str = "gpt-6.2-sol"
    base_url: str = ""
    embedding: str = "local_bge_zh"


def _start_sandbox(pid: str, req: SandboxRequest, *, allow_boot_pid: str | None = None) -> dict[str, Any]:
    global _sb
    d = _persona_dir(pid)
    args = _provider_args(req.kind, req.model, req.base_url, req.embedding)
    if _running_id():
        raise HTTPException(status_code=409, detail="有评测正在运行，等它结束（或先停止）再开沙盒对话")
    if any(p != allow_boot_pid for p in _booting_pids()):
        raise HTTPException(status_code=409, detail="建档旅程正在启动沙盒，请稍候")
    params = req.model_dump()
    cur = _sb
    if cur and cur["proc"].poll() is None and cur["persona"] == pid and cur["params"] == params:
        cur["last_used"] = time.time()
        return _sandbox_status()
    if cur and cur["proc"].poll() is None and _journey_busy():
        raise HTTPException(status_code=409, detail="建档旅程正在沙盒里跑一步，等它结束或先在 /j 暂停")
    _stop_sandbox()
    sandbox = d / "sandbox"
    if not (sandbox / "vault").exists():
        _fresh_sandbox(d)
    port, token = _free_port(), secrets.token_urlsafe(24)
    cmd = [os.environ.get("EVAL_SANDBOX_PYTHON") or os.environ.get("EVAL_PYTHON") or sys.executable,
           str(LAB_DIR / "sandbox.py"), "--dir", str(sandbox), "--port", str(port), *args]
    env = {**os.environ, "SANDBOX_TOKEN": token, "ADVISOR_CHATGPT_OAUTH_PATH": str(_oauth_path()), "PYTHONUNBUFFERED": "1"}
    log = (sandbox / "server.log").open("w", encoding="utf-8")
    proc = subprocess.Popen(cmd, cwd=str(APP_ROOT), stdout=log, stderr=subprocess.STDOUT, env=env, start_new_session=True)
    log.close()
    with _sb_lock:
        _sb = {"persona": pid, "proc": proc, "port": port, "token": token, "params": params,
               "started_at": datetime.now().isoformat(timespec="seconds"), "last_used": time.time()}
    deadline = time.time() + 120
    while time.time() < deadline:
        if proc.poll() is not None:
            break
        try:
            if httpx.get(f"http://127.0.0.1:{port}/api/status/ping", timeout=2.0).status_code == 200:
                return _sandbox_status()
        except httpx.HTTPError:
            pass
        time.sleep(0.4)
    _stop_sandbox()
    tail = ""
    with contextlib.suppress(OSError):
        tail = (sandbox / "server.log").read_text(encoding="utf-8", errors="replace")[-600:]
    raise HTTPException(status_code=502, detail=f"沙盒后端没有启动成功。{tail.strip()}"[:800])


@app.post("/api/personas/{pid}/sandbox", dependencies=[Depends(require_admin)])
def start_sandbox(pid: str, req: SandboxRequest) -> dict[str, Any]:
    return _start_sandbox(pid, req)


@app.get("/api/sandbox", dependencies=[Depends(require_admin)])
def sandbox_status() -> dict[str, Any]:
    return _sandbox_status()


@app.delete("/api/sandbox", dependencies=[Depends(require_admin)])
def stop_sandbox() -> dict[str, Any]:
    _stop_sandbox()
    return {"ok": True}


def _sb_target(pid: str) -> dict[str, Any]:
    sb = _sb
    if not sb or sb["proc"].poll() is not None or sb["persona"] != pid:
        raise HTTPException(status_code=409, detail="这个人物的沙盒没有运行，请重新进入对话")
    sb["last_used"] = time.time()
    return sb


def _sb_call(pid: str, method: str, path: str, body: Any = None, timeout: float = 300.0) -> Any:
    sb = _sb_target(pid)
    try:
        r = httpx.request(method, f"http://127.0.0.1:{sb['port']}{path}", json=body,
                          headers={"X-Access-Token": sb["token"]}, timeout=timeout)
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail="沙盒后端没有响应") from exc
    data = r.json() if r.headers.get("content-type", "").startswith("application/json") else {"detail": r.text[:500]}
    if r.status_code >= 400:
        detail = data.get("detail") if isinstance(data, dict) else None
        raise HTTPException(status_code=r.status_code if r.status_code < 500 else 502, detail=str(detail or f"沙盒返回 HTTP {r.status_code}"))
    return data


class SandboxMessage(BaseModel):
    role: str = Field(pattern="^(user|assistant)$")
    content: str = Field(max_length=20000)


class SandboxChatRequest(BaseModel):
    messages: list[SandboxMessage] = Field(min_length=1, max_length=60)
    session_id: str | None = None
    mode: str = "chat"


class SandboxExtractRequest(BaseModel):
    messages: list[SandboxMessage] = Field(min_length=1, max_length=60)
    session_id: str | None = None
    reprocess: bool = False


class SandboxCommitItem(BaseModel):
    action: str = "create"
    path: str = Field(max_length=300)
    title: str = ""
    content: str = Field(max_length=60000)
    privacy: str | None = None


class SandboxCommitRequest(BaseModel):
    items: list[SandboxCommitItem] = Field(min_length=1, max_length=30)
    session_id: str | None = None


def _check_session(sid: str | None) -> None:
    if sid is not None and not SESSION_RE.match(sid):
        raise HTTPException(status_code=400, detail="会话 ID 不合法")


@app.post("/api/personas/{pid}/chat", dependencies=[Depends(require_admin)])
async def sandbox_chat(pid: str, req: SandboxChatRequest) -> StreamingResponse:
    _check_session(req.session_id)
    if req.mode not in MODES:
        raise HTTPException(status_code=400, detail="未知的对话模式")
    sb = _sb_target(pid)
    client = httpx.AsyncClient(timeout=httpx.Timeout(300.0, connect=10.0))
    try:
        upstream = await client.send(
            client.build_request("POST", f"http://127.0.0.1:{sb['port']}/api/chat/stream",
                                 json=req.model_dump(), headers={"X-Access-Token": sb["token"]}),
            stream=True,
        )
    except httpx.HTTPError as exc:
        await client.aclose()
        raise HTTPException(status_code=502, detail="沙盒后端没有响应") from exc
    if upstream.status_code != 200:
        text = (await upstream.aread()).decode("utf-8", "replace")
        await upstream.aclose()
        await client.aclose()
        try:
            detail = json.loads(text).get("detail")
        except (ValueError, AttributeError):
            detail = text[:300]
        raise HTTPException(status_code=upstream.status_code if upstream.status_code < 500 else 502, detail=str(detail or "沙盒对话失败"))

    async def relay():
        try:
            async for chunk in upstream.aiter_raw():
                sb["last_used"] = time.time()
                yield chunk
        finally:
            await upstream.aclose()
            await client.aclose()

    return StreamingResponse(relay(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.post("/api/personas/{pid}/extract", dependencies=[Depends(require_admin)])
def sandbox_extract(pid: str, req: SandboxExtractRequest) -> dict[str, Any]:
    _check_session(req.session_id)
    return _sb_call(pid, "POST", "/api/proposals/extract", req.model_dump())


@app.post("/api/personas/{pid}/commit", dependencies=[Depends(require_admin)])
def sandbox_commit(pid: str, req: SandboxCommitRequest) -> dict[str, Any]:
    _check_session(req.session_id)
    vault = _persona_dir(pid) / "sandbox" / "vault"
    before = _snapshot(vault)
    body = _sb_call(pid, "POST", "/api/proposals/commit", req.model_dump())
    return {**body, "diff": _diff(before, _snapshot(vault))}


@app.get("/api/personas/{pid}/sessions", dependencies=[Depends(require_admin)])
def sandbox_sessions(pid: str) -> Any:
    return _sb_call(pid, "GET", "/api/sessions", timeout=30.0)


@app.get("/api/personas/{pid}/sessions/{sid}", dependencies=[Depends(require_admin)])
def sandbox_session(pid: str, sid: str) -> Any:
    _check_session(sid)
    return _sb_call(pid, "GET", f"/api/sessions/{sid}", timeout=30.0)


# ---------- persona lab: onboarding journey ----------


JOURNEY_PROTOCOL = """---
title: 顾问人格与工作协议
privacy: normal
---

# 顾问人格与工作协议

反讨好、重证据，引用记忆时注明出处。这是一个评测用的虚构人物记忆库，从空白开始建档。
"""


class JourneyCreate(BaseModel):
    brief: str = Field(default="", max_length=500)
    kind: str = "chatgpt_oauth"
    model: str = "gpt-6.2-sol"
    base_url: str = ""
    embedding: str = "local_bge_zh"


class JourneyActionRequest(BaseModel):
    action: str = Field(pattern="^(profile|step|plan|probe|report)$")
    count: int = Field(default=1, ge=1, le=40)
    per_style: int = Field(default=2, ge=1, le=4)
    auto_run: bool = False
    message: str = Field(default="", max_length=4000)


_boot_lock = threading.Lock()
_journey_booting: dict[str, dict[str, Any]] = {}


def _booting_pids() -> set[str]:
    with _boot_lock:
        return set(_journey_booting)


def _boot_state(pid: str) -> dict[str, Any] | None:
    with _boot_lock:
        b = _journey_booting.get(pid)
        return dict(b) if b else None


def _record_journey_error(d: Path, msg: str, action: str = "profile") -> None:
    jdir = d / "journey"
    if not jdir.is_dir():
        return
    st_path = jdir / "state.json"
    st = _load_json(st_path, {})
    if not isinstance(st, dict):
        st = {}
    st["busy"] = None
    st["error"] = msg[:1200]
    st["updated_at"] = datetime.now().isoformat(timespec="seconds")
    tmp = jdir / f"state.json.tmp.{os.getpid()}.{threading.get_ident()}"
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, st_path)
    with (jdir / "events.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"t": round(time.time(), 3), "type": "error", "message": msg[:1200], "action": action}, ensure_ascii=False) + "\n")


def _journey_dir(pid: str) -> Path:
    d = _persona_dir(pid)
    if not (d / "journey").is_dir():
        raise HTTPException(status_code=404, detail="这个人物不是建档旅程")
    return d


def _journey_sandbox(pid: str, d: Path, *, allow_boot_pid: str | None = None) -> None:
    """Start (or reuse) the persona's sandbox with the model settings it was created with."""
    params = _load_json(d / "persona.json", {}).get("params") or {}
    _start_sandbox(
        pid,
        SandboxRequest(**{k: v for k, v in params.items() if k in SandboxRequest.model_fields}),
        allow_boot_pid=allow_boot_pid,
    )


def _journey_call(pid: str, d: Path, path: str, body: Any, *, allow_boot_pid: str | None = None) -> Any:
    _journey_sandbox(pid, d, allow_boot_pid=allow_boot_pid)
    return _sb_call(pid, "POST", path, body, timeout=30.0)


def _boot_journey(pid: str, d: Path, brief: str) -> None:
    try:
        _journey_call(pid, d, "/lab/journey/action", {"action": "profile", "brief": brief}, allow_boot_pid=pid)
    except HTTPException as exc:
        _record_journey_error(d, str(exc.detail or f"HTTP {exc.status_code}"))
    except Exception as exc:  # noqa: BLE001 - recorded for the UI
        _record_journey_error(d, f"{type(exc).__name__}: {exc}"[:1200])
    finally:
        with _boot_lock:
            _journey_booting.pop(pid, None)


@app.get("/api/journeys", dependencies=[Depends(require_admin)])
def list_journeys() -> dict[str, Any]:
    items = []
    for d in sorted(personas_dir().iterdir(), key=lambda p: p.name, reverse=True):
        if not (d.is_dir() and PERSONA_RE.match(d.name) and (d / "journey").is_dir()):
            continue
        meta = _load_json(d / "persona.json", None)
        if not meta:
            continue
        st = _load_json(d / "journey" / "state.json", {})
        prof = _load_json(d / "journey" / "profile.json", {})
        phase = st.get("phase") or "new"
        if phase == "new" and prof.get("facts"):
            phase = "onboard"
        items.append({**meta, "phase": phase, "step": st.get("step", 0), "facts": len(prof.get("facts") or []),
                      "disclosed": len(st.get("facts") or {}), "probes": len(st.get("probes") or []),
                      "overall": (st.get("report") or {}).get("overall")})
    return {"items": items, "sandbox": _sandbox_status(), "running": _running_id()}


@app.post("/api/journeys", dependencies=[Depends(require_admin)])
def create_journey(req: JourneyCreate) -> dict[str, Any]:
    _provider_args(req.kind, req.model, req.base_url, req.embedding)  # validates
    if _running_id():
        raise HTTPException(status_code=409, detail="有评测正在运行，等它结束（或先停止）再开始建档旅程")
    if _journey_busy():
        raise HTTPException(status_code=409, detail="建档旅程正在跑一步，等它结束或先暂停")
    pid = f"p{datetime.now().strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(2)}"
    with _boot_lock:
        if _journey_booting:
            raise HTTPException(status_code=409, detail="建档旅程正在启动沙盒，请稍候")
        d = personas_dir() / pid
        (d / "journey").mkdir(parents=True)
        # An empty vault, like a brand-new user: only the advisor's system protocol.
        proto = d / "seed" / "_系统协议" / "顾问人格与工作协议.md"
        proto.parent.mkdir(parents=True)
        proto.write_text(JOURNEY_PROTOCOL, encoding="utf-8")
        brief = re.sub(r"[\x00-\x1f\x7f]+", " ", req.brief).strip()
        meta = {
            "id": pid, "name": "生成中…", "summary": brief[:80], "brief": brief, "created_at": datetime.now().isoformat(timespec="seconds"),
            "kind": req.kind, "model": req.model, "files": 0, "scripts": 0, "sensitive": [], "lab": "journey",
            "params": {"kind": req.kind, "model": req.model, "base_url": req.base_url, "embedding": req.embedding},
        }
        (d / "persona.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        _fresh_sandbox(d)
        _journey_booting[pid] = {
            "action": "profile",
            "label": "启动沙盒，准备生成人物真相档案…",
            "since": datetime.now().isoformat(timespec="seconds"),
        }
    threading.Thread(target=_boot_journey, args=(pid, d, brief), daemon=True).start()
    return {"ok": True, "id": pid}


@app.get("/api/journeys/{pid}", dependencies=[Depends(require_admin)])
def get_journey(pid: str) -> dict[str, Any]:
    d = _journey_dir(pid)
    st = _load_json(d / "journey" / "state.json", {})
    sb = _sandbox_status()
    live = sb.get("running") and sb.get("persona") == pid
    st.pop("messages", None)
    boot = _boot_state(pid)
    if boot is not None:
        if not st.get("busy"):
            st["busy"] = boot
    elif st.get("busy") and not live:
        st["busy"] = None
        st["error"] = st.get("error") or "沙盒已停止，上一步被中断，可以继续下一步"
    return {"persona": _load_json(d / "persona.json", {}), "profile": _load_json(d / "journey" / "profile.json", {}),
            "state": st, "sandbox": sb, "live": bool(live)}


@app.get("/api/journeys/{pid}/events", dependencies=[Depends(require_admin)])
def journey_events(pid: str, offset: int = 0) -> dict[str, Any]:
    d = _journey_dir(pid)
    events, new_offset, size = _read_jsonl(d / "journey" / "events.jsonl", offset)
    sb = _sb
    if sb and sb["persona"] == pid:
        sb["last_used"] = time.time()  # the page is watching
    return {"events": events, "offset": new_offset, "size": size, "more": new_offset < size}


@app.post("/api/journeys/{pid}/action", dependencies=[Depends(require_admin)])
def journey_action(pid: str, req: JourneyActionRequest) -> dict[str, Any]:
    d = _journey_dir(pid)
    if _boot_state(pid) is not None:
        raise HTTPException(status_code=409, detail="建档旅程正在启动沙盒，请稍候")
    body = req.model_dump()
    if req.action == "profile":
        body["brief"] = _load_json(d / "persona.json", {}).get("brief") or ""
    return _journey_call(pid, d, "/lab/journey/action", body)


@app.post("/api/journeys/{pid}/stop", dependencies=[Depends(require_admin)])
def journey_stop(pid: str) -> dict[str, Any]:
    _journey_dir(pid)
    sb = _sb
    if not sb or sb["persona"] != pid or sb["proc"].poll() is not None:
        return {"ok": True, "busy": False}
    return _sb_call(pid, "POST", "/lab/journey/stop", {}, timeout=10.0)


@app.post("/api/journeys/{pid}/reset", dependencies=[Depends(require_admin)])
def journey_reset(pid: str) -> dict[str, Any]:
    """Back to an empty vault and step 0; the truth profile is kept so the run can be repeated."""
    d = _journey_dir(pid)
    if pid in _booting_pids():
        raise HTTPException(status_code=409, detail="建档旅程正在启动沙盒，请稍候")
    if (_sb or {}).get("persona") == pid:
        if _journey_busy():
            raise HTTPException(status_code=409, detail="正在跑一步，先暂停再重置")
        _stop_sandbox()
    for name in ("state.json", "events.jsonl"):
        (d / "journey" / name).unlink(missing_ok=True)
    shutil.rmtree(d / "exports", ignore_errors=True)
    _fresh_sandbox(d)
    meta = _load_json(d / "persona.json", {})
    meta["files"] = 0
    (d / "persona.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"ok": True}
