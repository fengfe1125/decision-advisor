from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

import app.main as main_mod
from app.db import append_message, create_session, get_conn, get_extraction_checkpoint, log_proposals
from app.main import app

from tests.test_app import temp_env  # noqa: F401  (pytest fixture re-export)
from tests.test_proposal_dedup import FakeLlm

PATH = "02-经历与感受/2026/2026-11-30-学吉他.md"


def _raw(path: str = PATH, ids: Any = None, title: str = "开始学吉他") -> dict[str, Any]:
    p = {
        "action": "create",
        "path": path,
        "title": title,
        "summary": "买了一把民谣吉他",
        "importance": 6,
        "privacy": "private",
        "evidence": "用户说买了吉他",
        "content": f"---\ntitle: {title}\nprivacy: private\n---\n\n# {title}\n\n买了一把民谣吉他。\n",
    }
    if ids is not None:
        p["source_message_ids"] = ids
    return p


def _session(*turns: tuple[str, str]) -> tuple[str, list[int]]:
    sid = create_session()["id"]
    ids = [append_message(sid, role, content)["id"] for role, content in turns]
    return sid, ids


def _body(sid: str | None, **extra: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "messages": [{"role": "user", "content": "（客户端消息，会话模式下以服务器存档为准）"}],
        "dedup": False,
        "jev_gate": False,
        **extra,
    }
    if sid:
        body["session_id"] = sid
    return body


def test_second_extraction_only_reads_new_messages(temp_env, monkeypatch: pytest.MonkeyPatch):  # noqa: F811
    sid, ids = _session(("user", "我今天买了一把民谣吉他"), ("assistant", "听起来很开心"))
    llm = FakeLlm({"proposals": [_raw(ids=[ids[0]])]})
    monkeypatch.setattr(main_mod, "call_llm", llm)
    client = TestClient(app)

    res = client.post("/api/proposals/extract", json=_body(sid)).json()
    assert [p["source_message_ids"] for p in res["proposals"]] == [[ids[0]]]
    cp = res["checkpoint"]
    assert cp["mode"] == "session"
    assert cp["from_message_id"] == 0 and cp["last_message_id"] == ids[1]
    assert cp["new_messages"] == 2 and cp["background_messages"] == 0
    assert "[#%d]【我】：我今天买了一把民谣吉他" % ids[0] in llm.calls[0]["user"]
    assert get_extraction_checkpoint(sid) == ids[1]

    # Clicking again without new messages: no LLM call, nothing proposed twice.
    res = client.post("/api/proposals/extract", json=_body(sid)).json()
    assert res["proposals"] == []
    assert res["checkpoint"]["up_to_date"] is True
    assert len(llm.calls) == 1

    # New messages arrive: old ones become background, only the new ones are extractable.
    new_user = append_message(sid, "user", "另外我决定下个月去考驾照")["id"]
    new_reply = append_message(sid, "assistant", "好的")["id"]
    llm.responses.append({"proposals": [_raw("04-决策实验室/进行中/2026-11-30-考驾照.md", ids=[new_user], title="考驾照")]})
    res = client.post("/api/proposals/extract", json=_body(sid)).json()
    prompt = llm.calls[1]["user"]
    background, new = prompt.split("【新消息】（只从这里提取）", 1)
    assert "【背景消息】" in background and "民谣吉他" in background and "民谣吉他" not in new
    assert "考驾照" in new
    assert res["checkpoint"]["from_message_id"] == ids[1]
    assert res["checkpoint"]["new_messages"] == 2 and res["checkpoint"]["background_messages"] == 2
    assert res["proposals"][0]["source_message_ids"] == [new_user]
    assert get_extraction_checkpoint(sid) == new_reply


def test_proposals_citing_only_background_are_dropped(temp_env, monkeypatch: pytest.MonkeyPatch):  # noqa: F811
    sid, ids = _session(("user", "我今天买了一把民谣吉他"), ("assistant", "不错"))
    log_proposals(sid, [], status="empty", last_message_id=ids[1])
    fresh = append_message(sid, "user", "最近每天练琴半小时")["id"]
    llm = FakeLlm({
        "proposals": [
            _raw(ids=[ids[0]]),  # repeats the background -> dropped
            _raw("05-认知演进与反思/观点演变日志.md", ids=["#%d" % fresh, ids[0]], title="练琴习惯"),
            _raw("03-重要关系/吉他老师.md", title="吉他老师"),  # no ids given -> kept
        ]
    })
    monkeypatch.setattr(main_mod, "call_llm", llm)
    res = TestClient(app).post("/api/proposals/extract", json=_body(sid)).json()

    assert res["checkpoint"]["dropped_from_background"] == 1
    assert [p["title"] for p in res["proposals"]] == ["练琴习惯", "吉他老师"]
    assert res["proposals"][0]["source_message_ids"] == [fresh]
    assert res["proposals"][1]["source_message_ids"] == []


def test_empty_result_still_advances_checkpoint(temp_env, monkeypatch: pytest.MonkeyPatch):  # noqa: F811
    sid, ids = _session(("user", "今天天气不错"), ("assistant", "是的"))
    llm = FakeLlm({"proposals": []})
    monkeypatch.setattr(main_mod, "call_llm", llm)
    client = TestClient(app)
    assert client.post("/api/proposals/extract", json=_body(sid)).json()["proposals"] == []
    assert get_extraction_checkpoint(sid) == ids[1]
    assert client.post("/api/proposals/extract", json=_body(sid)).json()["checkpoint"]["up_to_date"] is True
    assert len(llm.calls) == 1


def test_failed_extraction_does_not_advance_checkpoint(temp_env, monkeypatch: pytest.MonkeyPatch):  # noqa: F811
    sid, _ = _session(("user", "我今天买了一把民谣吉他"))
    monkeypatch.setattr(main_mod, "call_llm", FakeLlm("这不是 JSON"))
    res = TestClient(app).post("/api/proposals/extract", json=_body(sid))
    assert res.status_code == 502
    assert get_extraction_checkpoint(sid) == 0


def test_long_backlog_is_processed_in_batches(temp_env, monkeypatch: pytest.MonkeyPatch):  # noqa: F811
    n = main_mod.EXTRACT_MAX_NEW + 5
    sid, ids = _session(*[("user" if i % 2 == 0 else "assistant", f"第{i}条") for i in range(n)])
    llm = FakeLlm({"proposals": []}, {"proposals": []})
    monkeypatch.setattr(main_mod, "call_llm", llm)
    client = TestClient(app)

    cp = client.post("/api/proposals/extract", json=_body(sid)).json()["checkpoint"]
    assert cp["new_messages"] == main_mod.EXTRACT_MAX_NEW and cp["remaining_messages"] == 5
    assert cp["last_message_id"] == ids[main_mod.EXTRACT_MAX_NEW - 1]

    cp = client.post("/api/proposals/extract", json=_body(sid)).json()["checkpoint"]
    assert cp["new_messages"] == 5 and cp["remaining_messages"] == 0
    assert cp["background_messages"] == main_mod.EXTRACT_BACKGROUND
    assert get_extraction_checkpoint(sid) == ids[-1]


def test_reprocess_rereads_recent_messages(temp_env, monkeypatch: pytest.MonkeyPatch):  # noqa: F811
    sid, ids = _session(("user", "我今天买了一把民谣吉他"), ("assistant", "不错"))
    log_proposals(sid, [], status="empty", last_message_id=ids[1])
    llm = FakeLlm({"proposals": [_raw(ids=[ids[0]])]})
    monkeypatch.setattr(main_mod, "call_llm", llm)
    res = TestClient(app).post("/api/proposals/extract", json=_body(sid, reprocess=True)).json()
    assert len(res["proposals"]) == 1
    assert res["checkpoint"]["new_messages"] == 2
    assert get_extraction_checkpoint(sid) == ids[1]


def test_legacy_logs_without_checkpoint_count_as_processed(temp_env, monkeypatch: pytest.MonkeyPatch):  # noqa: F811
    sid, ids = _session(("user", "旧消息"), ("assistant", "旧回复"))
    log_proposals(sid, [{"path": PATH}], status="committed")  # pre-checkpoint row: last_message_id NULL
    with get_conn() as conn:  # make the next message strictly newer than the legacy log
        conn.execute("UPDATE proposals_log SET created_at = '2000-01-01T00:00:00' WHERE session_id = ?", (sid,))
        conn.execute("UPDATE messages SET created_at = '1999-12-31T00:00:00' WHERE session_id = ?", (sid,))
    assert get_extraction_checkpoint(sid) == ids[1]
    fresh = append_message(sid, "user", "新消息")["id"]
    llm = FakeLlm({"proposals": []})
    monkeypatch.setattr(main_mod, "call_llm", llm)
    cp = TestClient(app).post("/api/proposals/extract", json=_body(sid)).json()["checkpoint"]
    assert cp["new_messages"] == 1 and cp["last_message_id"] == fresh


def test_request_without_session_keeps_legacy_window(temp_env, monkeypatch: pytest.MonkeyPatch):  # noqa: F811
    msgs = [{"role": "user", "content": f"第{i}条"} for i in range(20)]
    llm = FakeLlm({"proposals": [_raw(ids=[1])]})
    monkeypatch.setattr(main_mod, "call_llm", llm)
    res = TestClient(app).post("/api/proposals/extract", json={"messages": msgs, "dedup": False, "jev_gate": False}).json()
    assert res["checkpoint"]["mode"] == "request" and res["checkpoint"]["up_to_date"] is False
    prompt = llm.calls[0]["user"]
    assert "第3条" not in prompt and "[#1]【我】：第4条" in prompt and "[#16]【我】：第19条" in prompt
    assert "【背景消息】" not in prompt
    assert len(res["proposals"]) == 1
