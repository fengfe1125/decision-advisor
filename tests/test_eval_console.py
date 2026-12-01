"""Eval event log, eval console API and the cross-process OAuth refresh lock."""

from __future__ import annotations

import asyncio
import json
import os
import stat
import sys
import time
from pathlib import Path
from types import SimpleNamespace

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
    ids = {e["id"] for e in cfg["evals"]}
    assert ids == {"proposal-dedup", "extraction-checkpoint-jev"}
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
