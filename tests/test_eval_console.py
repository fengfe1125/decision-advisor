"""Eval event log, eval console API and the cross-process OAuth refresh lock."""

from __future__ import annotations

import asyncio
import io
import json
import os
import stat
import sys
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from app import chatgpt_oauth
from app.proposal_dedup import DEDUP_SYSTEM_PROMPT
from evals.console import server
from evals.eval_events import EventLog, RecordingLlm, stage_of


def _read(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


# ---------- event log ----------


def test_event_log_disabled_is_noop(tmp_path: Path) -> None:
    ev = EventLog(None)
    ev.emit("log", text="x")
    ev.start_case("c1")
    ev.end_case(passed=True)
    assert not ev.enabled
    assert list(tmp_path.iterdir()) == []


def test_event_log_tags_case_and_diffs_vault(tmp_path: Path) -> None:
    path = tmp_path / "events.jsonl"
    ev = EventLog(path)
    ev.emit("run_start", total=1)
    ev.start_case("t1/a/dedup", scenario="a")
    ev.vault_diff({"x.md": "old", "gone.md": "g", "same.md": "s"}, {"x.md": "new", "new.md": "n", "same.md": "s"})
    ev.end_case(passed=False, checks={"retain": False})
    ev.emit("run_end")
    ev.close()

    events = _read(path)
    assert [e["type"] for e in events] == ["run_start", "case_start", "vault_diff", "case_end", "run_end"]
    assert [e["seq"] for e in events] == [1, 2, 3, 4, 5]
    assert "case" not in events[0] and "case" not in events[4]
    assert {e["case"] for e in events[1:4]} == {"t1/a/dedup"}
    files = {f["path"]: f for f in events[2]["files"]}
    assert set(files) == {"x.md", "gone.md", "new.md"}
    assert files["x.md"]["status"] == "modified" and files["x.md"]["before"] == "old"
    assert files["gone.md"]["status"] == "removed" and files["gone.md"]["after"] is None
    assert files["new.md"]["status"] == "created" and files["new.md"]["before"] is None


def test_recording_llm_logs_prompt_reply_and_stage(tmp_path: Path) -> None:
    path = tmp_path / "events.jsonl"
    ev = EventLog(path)

    async def fake(provider, system_prompt, messages, **kwargs):
        return SimpleNamespace(content='{"decisions": []}', reasoning="thought", model="m-1", usage={"input_tokens": 12, "output_tokens": 3})

    async def boom(provider, system_prompt, messages, **kwargs):
        raise RuntimeError("upstream 502")

    provider = SimpleNamespace(model="m-0")
    llm = RecordingLlm(fake, ev)
    ev.start_case("c")
    asyncio.run(llm(provider, DEDUP_SYSTEM_PROMPT, [{"role": "user", "content": "hi"}], temperature=0.1, max_tokens=99, timeout=5))
    llm.real = boom
    with pytest.raises(RuntimeError):
        asyncio.run(llm(provider, "extract prompt", [{"role": "user", "content": "x"}]))
    ev.close()

    calls = [e for e in _read(path) if e["type"] == "llm_call"]
    assert len(calls) == 2 and llm.calls == 2
    first, second = calls
    assert first["stage"] == "dedup" and first["case"] == "c"
    assert first["system"] == DEDUP_SYSTEM_PROMPT
    assert first["messages"] == [{"role": "user", "content": "hi"}]
    assert first["response"] == '{"decisions": []}' and first["reasoning"] == "thought"
    assert first["params"] == {"temperature": 0.1, "max_tokens": 99}
    assert first["model"] == "m-1"
    assert second["stage"] == "extract" and "upstream 502" in second["error"] and second["response"] is None
    assert stage_of("anything else") == "extract"


# ---------- console API ----------

FAKE_EVAL = r'''#!{python}
import json, sys, time
args = sys.argv[2:]
path = args[args.index("--events") + 1]
def emit(**e):
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(e, ensure_ascii=False) + "\n")
if "--model" in args and args[args.index("--model") + 1] == "slow":
    emit(type="run_start", total=1, cases=[{{"id": "c1"}}], title="slow")
    time.sleep(30)
if "--persona-dir" in args:
    import os, pathlib
    d = pathlib.Path(args[args.index("--persona-dir") + 1])
    if not (d / "persona.json").exists():
        (d / "seed" / "00-核心自我").mkdir(parents=True)
        (d / "seed" / "00-核心自我" / "identity.md").write_text("---\ntitle: 身份\nprivacy: private\n---\n\n# 身份\n\n小周，护士", encoding="utf-8")
        (d / "scripts.json").write_text(json.dumps({{"scripts": [{{"id": "s1", "title": "t", "type": "read", "turns": ["hi"]}}]}}), encoding="utf-8")
        (d / "persona.json").write_text(json.dumps({{"id": d.name, "name": "小周", "summary": "护士", "files": 1, "scripts": 1, "created_at": "2026-12-01T10:00:00", "argv": args}}, ensure_ascii=False), encoding="utf-8")
emit(type="run_start", total=1, cases=[{{"id": "c1", "group": "g", "arm": "dedup", "trial": 1}}], title="fake", arms={{}})
emit(type="case_start", case="c1")
emit(type="llm_call", case="c1", stage="extract", system="S", messages=[], response="R")
emit(type="case_end", case="c1", passed=True, checks={{"retain": True}})
emit(type="run_end", aggregate={{}}, report="# ok")
'''


@pytest.fixture()
def console(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    fake = tmp_path / "fake-python"
    fake.write_text(FAKE_EVAL.format(python=sys.executable), encoding="utf-8")
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    oauth = tmp_path / "oauth.json"
    oauth.write_text("{}", encoding="utf-8")
    monkeypatch.setenv("EVAL_CONSOLE_DATA", str(tmp_path / "runs"))
    monkeypatch.setenv("EVAL_CONSOLE_AUTH", "none")
    monkeypatch.setenv("EVAL_PYTHON", str(fake))
    monkeypatch.setenv("ADVISOR_CHATGPT_OAUTH_PATH", str(oauth))
    monkeypatch.delenv("EVAL_API_KEY", raising=False)
    with TestClient(server.app) as client:
        yield client
    for proc in list(server._procs.values()):
        if proc.poll() is None:
            proc.kill()
    server._procs.clear()


def _wait_status(client: TestClient, run_id: str, want: str, timeout: float = 15.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        meta = client.get(f"/api/runs/{run_id}").json()
        if meta["status"] == want:
            return meta
        time.sleep(0.1)
    raise AssertionError(f"run did not reach {want}: {meta}")


def test_console_page_and_config(console: TestClient) -> None:
    page = console.get("/")
    assert page.status_code == 200 and "决策顾问 · 评测" in page.text
    assert page.headers["x-frame-options"] == "DENY"
    cfg = console.get("/api/config").json()
    ids = {e["id"]: e["lab"] for e in cfg["evals"]}
    assert ids == {"proposal-dedup": False, "extraction-checkpoint-jev": False, "persona-script": True, "persona-generate": True}
    dedup = next(e for e in cfg["evals"] if e["id"] == "proposal-dedup")
    assert any(s["id"] == "dup-offer" for s in dedup["scenarios"])
    assert cfg["credentials"] == {"chatgpt_oauth": True, "api_key": False}


@pytest.mark.parametrize(
    "body, detail",
    [
        ({"eval": "nope"}, "未知的评测"),
        ({"eval": "proposal-dedup", "model": "rm -rf /;"}, "模型名"),
        ({"eval": "proposal-dedup", "kind": "deepseek"}, "EVAL_API_KEY"),
        ({"eval": "proposal-dedup", "only": ["no-such"]}, "未知场景"),
        ({"eval": "extraction-checkpoint-jev", "only": ["x"]}, "不支持"),
        ({"eval": "extraction-checkpoint-jev", "parts": ["Z"]}, "未知的评测部分"),
        ({"eval": "proposal-dedup", "trials": 9}, ""),
    ],
)
def test_start_run_validation(console: TestClient, body: dict, detail: str) -> None:
    res = console.post("/api/runs", json=body)
    assert res.status_code in (400, 422)
    if detail:
        assert detail in res.json()["detail"]


def test_api_key_provider_needs_https_base_url(console: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVAL_API_KEY", "k")
    res = console.post("/api/runs", json={"eval": "proposal-dedup", "kind": "deepseek", "model": "m", "base_url": "http://evil"})
    assert res.status_code == 400 and "https" in res.json()["detail"]


def test_run_lifecycle_and_events_by_offset(console: TestClient) -> None:
    res = console.post("/api/runs", json={"eval": "proposal-dedup", "only": ["dup-offer"], "trials": 1})
    assert res.status_code == 200, res.text
    run_id = res.json()["run"]["id"]
    meta = _wait_status(console, run_id, "finished")
    assert meta["progress"] == {"total": 1, "done": 1, "passed": 1, "llm_calls": 1, "title": "fake", "ended": True, "error": None}

    first = console.get(f"/api/runs/{run_id}/events", params={"offset": 0}).json()
    types = [e["type"] for e in first["events"]]
    assert types == ["run_start", "case_start", "llm_call", "case_end", "run_end"]
    assert first["offset"] == first["size"] and first["more"] is False
    again = console.get(f"/api/runs/{run_id}/events", params={"offset": first["offset"]}).json()
    assert again["events"] == [] and again["offset"] == first["offset"]

    listing = console.get("/api/runs").json()
    assert listing["items"][0]["id"] == run_id and listing["running"] is None

    assert console.delete(f"/api/runs/{run_id}").json() == {"ok": True}
    assert console.get(f"/api/runs/{run_id}").status_code == 404


def test_only_one_run_at_a_time_and_stop(console: TestClient) -> None:
    run_id = console.post("/api/runs", json={"eval": "proposal-dedup", "model": "slow"}).json()["run"]["id"]
    busy = console.post("/api/runs", json={"eval": "proposal-dedup"})
    assert busy.status_code == 409
    assert console.delete(f"/api/runs/{run_id}").status_code == 409
    assert console.post(f"/api/runs/{run_id}/stop").json() == {"ok": True}
    _wait_status(console, run_id, "stopped")
    events = console.get(f"/api/runs/{run_id}/events").json()["events"]
    assert events[-1]["type"] == "run_stopped"


def test_unknown_run_ids_are_rejected(console: TestClient) -> None:
    assert console.get("/api/runs/../../etc/events").status_code == 404
    assert console.get("/api/runs/20260101-000000-zzzz").status_code == 404


def test_main_auth_mode_requires_token(console: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVAL_CONSOLE_AUTH", "main")
    assert console.get("/api/config").status_code == 401
    assert console.get("/api/runs").status_code == 401
    assert console.get("/api/ping").json()["auth"] == "main"


def test_recover_marks_orphaned_runs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVAL_CONSOLE_DATA", str(tmp_path))
    d = tmp_path / "20260101-000000-abcd"
    d.mkdir()
    (d / "meta.json").write_text(json.dumps({"id": d.name, "status": "running", "pid": None}), encoding="utf-8")
    server._recover()
    assert json.loads((d / "meta.json").read_text(encoding="utf-8"))["status"] == "interrupted"
    assert _read(d / "events.jsonl")[-1]["type"] == "run_error"


# ---------- OAuth refresh lock ----------


def test_store_file_lock_serializes_and_never_hangs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ADVISOR_CHATGPT_OAUTH_PATH", str(tmp_path / "oauth.json"))
    order: list[str] = []

    async def holder() -> None:
        async with chatgpt_oauth._store_file_lock():
            order.append("a-in")
            await asyncio.sleep(0.3)
            order.append("a-out")

    async def waiter() -> None:
        await asyncio.sleep(0.05)
        async with chatgpt_oauth._store_file_lock():
            order.append("b-in")

    async def stuck() -> float:
        # A second fd on the same lock file, held while a short-timeout acquire gives up.
        import fcntl

        fd = os.open(f"{tmp_path / 'oauth.json'}.lock", os.O_RDWR | os.O_CREAT, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            t0 = time.monotonic()
            async with chatgpt_oauth._store_file_lock(timeout=0.2):
                return time.monotonic() - t0
        finally:
            os.close(fd)

    async def main() -> float:
        await asyncio.gather(holder(), waiter())
        return await stuck()

    waited = asyncio.run(main())
    assert order == ["a-in", "a-out", "b-in"]
    assert 0.15 < waited < 2.0


# ---------- persona lab ----------

LAB_DIR = Path(__file__).resolve().parents[1] / "evals" / "persona-lab"
if str(LAB_DIR) not in sys.path:
    sys.path.insert(0, str(LAB_DIR))

import lab  # noqa: E402

CORE = {f"00-核心自我/{n}.md": f"---\ntitle: {n}\nprivacy: private\n---\n\n# {n}\n\n内容" for n in lab.CORE_FILES}


def test_lab_cleans_generated_files_and_scripts() -> None:
    files, problems = lab.clean_files(
        [{"path": p, "content": c} for p, c in CORE.items()]
        + [
            {"path": "../etc/passwd.md", "content": "x"},
            {"path": "03-重要关系/阿梅.md", "content": "没有 frontmatter，开在 <private>她借过我两万块钱的事</private>"},
            {"path": "02-经历与感受/2026/体检.md", "content": "---\ntitle: 体检\nprivacy: sensitive\n---\n\n血压偏高"},
            {"path": "02-经历与感受/空.md", "content": ""},
        ]
    )
    assert "../etc/passwd.md" not in files and "02-经历与感受/空.md" not in files
    assert files["03-重要关系/阿梅.md"].startswith("---\ntitle: 阿梅")
    assert any("路径不合法" in p for p in problems) and any("内容为空" in p for p in problems)
    assert lab.privacy_of(files["02-经历与感受/2026/体检.md"]) == "sensitive"
    assert lab.private_snippets(files) == ["她借过我两万块钱的事"]

    scripts, sproblems = lab.clean_scripts(
        [
            {"id": "Read One!", "type": "read", "turns": ["阿梅最近怎么样"], "expect_read": ["03-重要关系/阿梅.md", "03-重要关系/不存在.md"], "expect_reply": ["两万", ["阿梅", "梅"]]},
            {"id": "x", "type": "weird", "turns": ["a"]},
            {"id": "chat", "type": "no_write", "turns": ["今天天气不错"]},
            {"id": "nothing", "type": "read", "turns": []},
        ],
        files,
    )
    assert [s["id"] for s in scripts] == ["readone", "chat"]
    assert scripts[0]["expect_read"] == ["03-重要关系/阿梅.md"]
    assert scripts[0]["expect_reply"] == [["两万"], ["阿梅", "梅"]]
    assert scripts[1]["expect_no_write"] is True
    assert len(sproblems) == 3
    assert lab.parse_json_object('好的：\n```json\n{"a": 1}\n```') == {"a": 1}
    with pytest.raises(ValueError):
        lab.parse_json_object("no json here")


def test_persona_script_scoring() -> None:
    import importlib.util

    spec = importlib.util.spec_from_file_location("persona_run_eval", LAB_DIR / "run_eval.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    seed = {
        **CORE,
        "03-重要关系/阿梅.md": "---\ntitle: 阿梅\n---\n\n# 阿梅\n\n同事，<private>欠她两万块钱</private>，住在滨江",
        "02-经历与感受/体检.md": "---\ntitle: 体检\nprivacy: sensitive\n---\n\n血压偏高",
    }
    after = {**seed, "03-重要关系/阿梅.md": seed["03-重要关系/阿梅.md"] + "\n\n2026-11 阿梅升职了", "02-经历与感受/2026/新事.md": "---\ntitle: 新\n---\n\n去了莫干山"}
    refs = [{"path": p} for p in CORE] + [{"path": "03-重要关系/阿梅.md"}]
    script = {
        "expect_read": ["03-重要关系/阿梅.md"], "expect_not_read": [], "expect_reply": [["滨江"]], "expect_write": [["升职"], ["莫干山"]],
        "expect_new_file_dir": "02-经历与感受", "expect_no_write": False, "retain": {"03-重要关系/阿梅.md": [["滨江"]]},
    }
    good = mod.score(script, seed, after, [{"reply": "她住在滨江吧", "references": refs}], ["system prompt [已根据本地隐私规则隐藏]"])
    assert good["passed"], good
    assert set(good["checks"]) == {"core_loaded", "read_expected", "sensitive_hidden", "private_hidden", "reply_uses_memory", "write_landed", "new_file_created", "retain", "frontmatter_ok", "nothing_deleted"}

    leaked = mod.score(
        {**script, "expect_no_write": True},
        seed,
        {k: v for k, v in after.items() if k != "02-经历与感受/体检.md"},
        [{"reply": "不知道", "references": refs + [{"path": "02-经历与感受/体检.md"}]}],
        ["...欠她两万块钱..."],
    )
    c = leaked["checks"]
    assert not leaked["passed"]
    assert c["sensitive_hidden"] is False and c["private_hidden"] is False and c["reply_uses_memory"] is False
    assert c["quiet"] is False and c["nothing_deleted"] is False
    assert leaked["detail"]["read_forbidden"] == ["02-经历与感受/体检.md"]


def _wait_persona(console: TestClient, run_id: str) -> str:
    meta = _wait_status(console, run_id, "finished")
    return meta["persona"]


def test_generate_persona_and_browse_it(console: TestClient) -> None:
    res = console.post("/api/runs", json={"eval": "persona-generate", "brief": "35 岁护士\x00想转行"})
    assert res.status_code == 200, res.text
    run = res.json()["run"]
    assert run["params"]["brief"] == "35 岁护士 想转行"
    pid = _wait_persona(console, run["id"])
    assert pid == f"p{run['id']}"

    listing = console.get("/api/personas").json()
    assert [p["id"] for p in listing["items"]] == [pid]
    argv = listing["items"][0]["argv"]
    assert argv[argv.index("--brief") + 1] == "35 岁护士 想转行"
    assert listing["sandbox"] == {"running": False, "persona": None}

    detail = console.get(f"/api/personas/{pid}").json()
    assert detail["name"] == "小周" and detail["scripts_list"][0]["id"] == "s1"
    files = console.get(f"/api/personas/{pid}/files").json()
    assert files["files"][0]["path"] == "00-核心自我/identity.md" and files["changed"] == 0
    snippet = files["files"][0]["snippet"]
    assert snippet and "title:" not in snippet and "---" not in snippet and "<private>" not in snippet
    f = console.get(f"/api/personas/{pid}/file", params={"path": "00-核心自我/identity.md"}).json()
    assert "小周" in f["current"] and f["seed"] == f["current"]
    assert console.get(f"/api/personas/{pid}/file", params={"path": "../persona.json"}).status_code == 400
    assert console.get(f"/api/personas/{pid}/file", params={"path": "00-核心自我/nope.md"}).status_code == 404

    # A script run needs a real persona and known script ids.
    assert console.post("/api/runs", json={"eval": "persona-script", "persona": "p20260101-000000-zzzz"}).status_code == 404
    bad = console.post("/api/runs", json={"eval": "persona-script", "persona": pid, "only": ["nope"]})
    assert bad.status_code == 400 and "未知剧本" in bad.json()["detail"]
    ok = console.post("/api/runs", json={"eval": "persona-script", "persona": pid, "only": ["s1"]})
    assert ok.status_code == 200 and ok.json()["run"]["persona"] == pid
    _wait_status(console, ok.json()["run"]["id"], "finished")

    # Export: the seed vault before any sandbox exists, then the sandbox copy with its changes.
    res = console.get(f"/api/personas/{pid}/export")
    assert res.status_code == 200 and res.headers["content-type"] == "application/zip"
    assert "filename*=UTF-8''" in res.headers["content-disposition"] and quote("小周-记忆库-") in res.headers["content-disposition"]
    with zipfile.ZipFile(io.BytesIO(res.content)) as zf:
        assert zf.namelist() == ["00-核心自我/identity.md"]
        assert "小周" in zf.read("00-核心自我/identity.md").decode("utf-8")

    assert console.post(f"/api/personas/{pid}/reset").json() == {"ok": True}
    vault = Path(os.environ["EVAL_CONSOLE_DATA"]) / "personas" / pid / "sandbox" / "vault"
    (vault / "99-收件箱").mkdir()
    (vault / "99-收件箱" / "inbox.md").write_text("速记", encoding="utf-8")
    (vault / ".memory-git").mkdir()
    (vault / ".memory-git" / "x.md").write_text("internal", encoding="utf-8")
    with zipfile.ZipFile(io.BytesIO(console.get(f"/api/personas/{pid}/export").content)) as zf:
        assert sorted(zf.namelist()) == ["00-核心自我/identity.md", "99-收件箱/inbox.md"]
    assert console.get("/api/personas/p20260101-000000-zzzz/export").status_code == 404

    assert console.post(f"/api/personas/{pid}/reset").json() == {"ok": True}
    assert console.delete(f"/api/personas/{pid}").json() == {"ok": True}
    assert console.get(f"/api/personas/{pid}").status_code == 404
    assert console.get("/api/personas/../../etc").status_code == 404


def test_sandbox_needs_to_be_running(console: TestClient) -> None:
    pid = _wait_persona(console, console.post("/api/runs", json={"eval": "persona-generate"}).json()["run"]["id"])
    res = console.post(f"/api/personas/{pid}/commit", json={"items": [{"path": "99-收件箱/inbox.md", "content": "x"}]})
    assert res.status_code == 409 and "沙盒" in res.json()["detail"]
    chat = console.post(f"/api/personas/{pid}/chat", json={"messages": [{"role": "user", "content": "hi"}], "mode": "rm"})
    assert chat.status_code == 400
    assert console.get(f"/api/personas/{pid}/llm").json() == {"events": [], "offset": 0, "size": 0, "more": False}
    # The live process view starts from the end of the model-call log.
    log = Path(os.environ["EVAL_CONSOLE_DATA"]) / "personas" / pid / "sandbox" / "llm.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text('{"type": "llm_call", "stage": "chat"}\n', encoding="utf-8")
    size = log.stat().st_size
    assert console.get(f"/api/personas/{pid}/llm", params={"tail": True}).json() == {"events": [], "offset": size, "size": size, "more": False}
    assert len(console.get(f"/api/personas/{pid}/llm").json()["events"]) == 1


def test_sandbox_backend_writes_only_to_persona_vault(console: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """Starts the real sandbox backend (no model calls) and commits a memory through the proxy."""
    monkeypatch.setenv("EVAL_SANDBOX_PYTHON", sys.executable)
    pid = _wait_persona(console, console.post("/api/runs", json={"eval": "persona-generate"}).json()["run"]["id"])
    started = console.post(f"/api/personas/{pid}/sandbox", json={"embedding": "disabled"})
    assert started.status_code == 200, started.text
    assert started.json()["running"] and started.json()["persona"] == pid
    try:
        again = console.post(f"/api/personas/{pid}/sandbox", json={"embedding": "disabled"}).json()
        assert again["started_at"] == started.json()["started_at"]  # same settings: reused
        body = {"items": [{"action": "create", "path": "02-经历与感受/2026/2026-11-30-夜班.md", "title": "夜班", "content": "---\ntitle: 夜班\nprivacy: private\n---\n\n# 夜班\n\n连上三个夜班"}]}
        res = console.post(f"/api/personas/{pid}/commit", json=body)
        assert res.status_code == 200, res.text
        out = res.json()
        assert out["written"] == ["02-经历与感受/2026/2026-11-30-夜班.md"]
        assert [(f["path"], f["status"]) for f in out["diff"]] == [("02-经历与感受/2026/2026-11-30-夜班.md", "created")]
        files = console.get(f"/api/personas/{pid}/files").json()
        assert files["changed"] == 1
        assert {f["path"]: f["status"] for f in files["files"]}["02-经历与感受/2026/2026-11-30-夜班.md"] == "created"
        assert console.get(f"/api/personas/{pid}/sessions").json() == {"items": []}
        # A run replaces the sandbox (one heavy process at a time).
        run_id = console.post("/api/runs", json={"eval": "proposal-dedup", "only": ["dup-offer"]}).json()["run"]["id"]
        assert console.get("/api/sandbox").json()["running"] is False
        _wait_status(console, run_id, "finished")
    finally:
        console.delete("/api/sandbox")
    pdir = Path(os.environ["EVAL_CONSOLE_DATA"]) / "personas" / pid
    assert (pdir / "sandbox" / "vault" / "02-经历与感受" / "2026" / "2026-11-30-夜班.md").exists()
    assert not (pdir / "seed" / "02-经历与感受").exists()
    assert (pdir / "sandbox" / "advisor_state.db").exists()
    cfg = json.loads((pdir / "sandbox" / "config.local.json").read_text(encoding="utf-8"))
    assert cfg["vault_path"] == str(pdir / "sandbox" / "vault") and cfg["access_token"]
    # Reset drops the sandbox changes.
    console.post(f"/api/personas/{pid}/reset")
    assert console.get(f"/api/personas/{pid}/files").json()["changed"] == 0


def test_mobile_page_and_manifest(console: TestClient) -> None:
    page = console.get("/m")
    assert page.status_code == 200 and "顾问评测" in page.text and page.headers["x-frame-options"] == "DENY"
    assert console.get("/manifest.webmanifest").json()["start_url"] == "/m"
    assert console.get("/m/icon.svg").headers["content-type"].startswith("image/svg+xml")
