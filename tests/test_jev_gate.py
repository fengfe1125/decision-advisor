from __future__ import annotations

import asyncio
from typing import Any

import pytest
from fastapi.testclient import TestClient

import app.main as main_mod
from app.jev_gate import classify_core_changes, verify_quote
from app.main import app
from app.memory_store import MemoryStore
from app.providers import ProviderError

from tests.test_app import temp_env  # noqa: F401  (pytest fixture re-export)
from tests.test_proposal_dedup import PROVIDER, FakeLlm

VALUES = "00-核心自我/values.md"


def _core(pid: str, path: str = VALUES, *, exists: bool = True, content: str = "") -> dict[str, Any]:
    return {
        "id": pid,
        "action": "update",
        "path": path,
        "exists": exists,
        "level": 3,
        "title": "核心价值观",
        "summary": "价值观更新",
        "evidence": "用户说现在更看重稳定",
        "content": content or "---\ntitle: 核心价值观\nprivacy: private\n---\n\n# 核心价值观\n1. 稳定\n",
        "diff": "",
        "dedup": None,
    }


def _store(env) -> MemoryStore:
    return MemoryStore(env["vault"])


def _run(store, proposals, llm, **kw):
    return asyncio.run(classify_core_changes(store, proposals, provider=PROVIDER, llm=llm, **kw))


def test_classifies_and_folds_reinforcement(temp_env):  # noqa: F811
    store = _store(temp_env)
    llm = FakeLlm({
        "classifications": [
            {"proposal_id": "p1", "change_type": "conflict", "conflict_quote": "1. 自主权",
             "new_statement": "现在更看重稳定", "reason": "与自主权优先相矛盾"},
            {"proposal_id": "p2", "change_type": "reinforcement", "reason": "只是重复自主权"},
        ]
    })
    other = {**_core("p3", "02-经历与感受/2026/2026-11-30-x.md"), "level": 2}
    proposals, summary = _run(store, [_core("p1"), _core("p2"), other], llm)

    conflict, reinforce, unrelated = proposals
    assert conflict["jev"]["change_type"] == "conflict"
    assert conflict["jev"]["triggers_rewrite"] is True and conflict["jev"]["folded"] is False
    assert conflict["jev"]["conflict_quote"] == "自主权" and conflict["jev"]["quote_verified"] is True
    assert reinforce["jev"]["change_type"] == "reinforcement"
    assert reinforce["jev"]["triggers_rewrite"] is False and reinforce["jev"]["folded"] is True
    assert unrelated["jev"] is None
    assert summary["checked"] == 2 and summary["conflict"] == 1 and summary["reinforcement"] == 1
    assert summary["folded"] == 1 and summary["error"] is None

    # The model saw the current file without private blocks, and one batched call only.
    assert len(llm.calls) == 1
    assert "1. 自主权" in llm.calls[0]["user"] and "绝密银行卡" not in llm.calls[0]["user"]


def test_invented_quote_is_dropped(temp_env):  # noqa: F811
    llm = FakeLlm({"classifications": [
        {"proposal_id": "p1", "change_type": "boundary_change", "conflict_quote": "我永远不加班", "reason": "x"},
    ]})
    (p,), _ = _run(_store(temp_env), [_core("p1")], llm)
    assert p["jev"]["change_type"] == "boundary_change"
    assert p["jev"]["conflict_quote"] == "" and p["jev"]["quote_verified"] is False
    assert p["jev"]["triggers_rewrite"] is True


def test_private_block_text_cannot_be_quoted(temp_env):  # noqa: F811
    llm = FakeLlm({"classifications": [
        {"proposal_id": "p1", "change_type": "conflict", "conflict_quote": "绝密银行卡123456", "reason": "x"},
    ]})
    (p,), _ = _run(_store(temp_env), [_core("p1")], llm)
    assert p["jev"]["conflict_quote"] == ""


def test_new_core_file_needs_no_llm(temp_env):  # noqa: F811
    llm = FakeLlm()  # any call would fail on an empty queue
    (p,), summary = _run(_store(temp_env), [_core("p1", "00-核心自我/goals.md", exists=False)], llm)
    assert llm.calls == []
    assert p["jev"]["change_type"] == "new_rule" and p["jev"]["triggers_rewrite"] is True
    assert summary["new_rule"] == 1


def test_sensitive_core_file_is_not_sent(temp_env):  # noqa: F811
    llm = FakeLlm()
    (p,), summary = _run(_store(temp_env), [_core("p1", "00-核心自我/secret_trauma.md")], llm)
    assert llm.calls == []
    assert p["jev"]["change_type"] == "unclassified" and p["jev"]["folded"] is False
    assert summary["unclassified"] == 1


def test_llm_failure_keeps_proposals_selected(temp_env):  # noqa: F811
    (p,), summary = _run(_store(temp_env), [_core("p1")], FakeLlm(ProviderError("timeout")))
    assert p["jev"]["change_type"] == "unclassified" and p["jev"]["triggers_rewrite"] is True
    assert "分类未完成" in summary["error"]


def test_unknown_or_missing_label_is_unclassified(temp_env):  # noqa: F811
    llm = FakeLlm({"classifications": [{"proposal_id": "p1", "change_type": "maybe"}]})
    (p1, p2), _ = _run(_store(temp_env), [_core("p1"), _core("p2")], llm)
    assert p1["jev"]["change_type"] == "unclassified"
    assert p2["jev"]["change_type"] == "unclassified"


def test_no_core_proposal_returns_none(temp_env):  # noqa: F811
    other = {**_core("p1", "03-重要关系/张伟.md"), "level": 2}
    proposals, summary = _run(_store(temp_env), [other], FakeLlm())
    assert summary is None and proposals[0]["jev"] is None


def test_verify_quote_tolerates_whitespace_and_bullets():
    current = "# 核心价值观\n- 自主权   高于  收入\n"
    assert verify_quote("- 自主权 高于 收入", current) == "自主权 高于 收入"
    assert verify_quote("「自主权高于收入」", current) == "自主权高于收入"
    assert verify_quote("收入高于自主权", current) == ""
    assert verify_quote("", current) == ""


def test_extract_endpoint_attaches_jev(temp_env, monkeypatch: pytest.MonkeyPatch):  # noqa: F811
    extraction = {"proposals": [{
        "action": "update", "path": VALUES, "title": "核心价值观", "summary": "再次强调自主权",
        "content": "---\ntitle: 核心价值观\nprivacy: private\n---\n\n# 核心价值观\n1. 自主权\n",
    }]}
    llm = FakeLlm(extraction, {"classifications": [{"proposal_id": "prop_1", "change_type": "reinforcement", "reason": "重复"}]}, extraction)
    monkeypatch.setattr(main_mod, "call_llm", llm)
    client = TestClient(app)
    body = {"messages": [{"role": "user", "content": "我还是最看重自主权"}]}

    res = client.post("/api/proposals/extract", json=body).json()
    assert res["proposals"][0]["level"] == 3
    assert res["proposals"][0]["jev"]["change_type"] == "reinforcement"
    assert res["jev"]["folded"] == 1

    res = client.post("/api/proposals/extract", json={**body, "jev_gate": False}).json()
    assert res["jev"] is None and res["proposals"][0]["jev"] is None
    assert len(llm.calls) == 3


# ---------- A folded core update must not swallow a new event ----------

GOALS = "00-核心自我/goals.md"
GOALS_NOW = "---\ntitle: 目标\nprivacy: private\n---\n\n# 目标\n- 把行动卡做到普通人一看就会用\n"
EVENT_LINE = "2026-12-02 周岑帮我试读了行动卡，一下就找到了求助电话，我挺惊喜的。"
GOALS_WITH_EVENT = GOALS_NOW + "\n## 2026-12-02 周岑试读行动卡\n" + EVENT_LINE + "\n"


def _default_selected(p: dict[str, Any]) -> bool:
    """Mirror of the apps' default tick (Models.swift): not a dedup skip, not JEV-folded."""
    return (p.get("dedup") or {}).get("action") != "skip" and not (p.get("jev") or {}).get("folded")


def test_extract_splits_event_out_of_folded_core_update(temp_env, monkeypatch: pytest.MonkeyPatch):  # noqa: F811
    (temp_env["vault"] / GOALS).write_text(GOALS_NOW, encoding="utf-8")
    extraction = {"proposals": [{
        "action": "update", "path": GOALS, "title": "目标", "summary": "行动卡试读的正反馈",
        "evidence": "用户说周岑试读了行动卡", "source_message_ids": [1], "content": GOALS_WITH_EVENT,
    }]}
    # JEV only says "reinforcement" (no new_event): the code itself must still save the event.
    llm = FakeLlm(extraction, {"classifications": [
        {"proposal_id": "prop_1", "change_type": "reinforcement", "reason": "只是再次印证目标"},
    ]})
    monkeypatch.setattr(main_mod, "call_llm", llm)
    client = TestClient(app)
    body = {"messages": [{"role": "user", "content": EVENT_LINE + "帮我记下来"}]}

    res = client.post("/api/proposals/extract", json={**body, "dedup": False}).json()
    core, event = res["proposals"]
    assert core["path"] == GOALS and core["jev"]["folded"] is True
    assert not _default_selected(core)  # the core file is still not rewritten
    assert event["action"] == "create" and event["path"].startswith("02-经历与感受/2026/2026-12-02-")
    assert event["split_from"] == "prop_1" and core["jev"]["event_split_to"] == event["path"]
    assert _default_selected(event)
    assert EVENT_LINE in event["content"] and "event_time: 2026-12-02" in event["content"]
    assert "[[00-核心自我/goals]]" in event["content"]
    assert res["jev"]["events_split"] == 1

    # Committing exactly the default-ticked proposals writes the event to a non-core file.
    items = [{"action": p["action"], "path": p["path"], "content": p["content"]} for p in res["proposals"] if _default_selected(p)]
    written = client.post("/api/proposals/commit", json={"items": items}).json()["written"]
    assert written == [event["path"]]
    assert EVENT_LINE in (temp_env["vault"] / event["path"]).read_text(encoding="utf-8")
    assert (temp_env["vault"] / GOALS).read_text(encoding="utf-8") == GOALS_NOW


def test_model_reported_event_is_split_out(temp_env):  # noqa: F811
    store = _store(temp_env)
    llm = FakeLlm({"classifications": [{
        "proposal_id": "p1", "change_type": "none", "reason": "与价值观无关",
        "new_event": {"date": "2026-11-30", "title": "和张伟聊辞职", "text": "今天和张伟聊了辞职的事，心里踏实了。"},
    }]})
    content = "---\ntitle: 核心价值观\nprivacy: private\n---\n\n# 核心价值观\n1. 自主权\n今天和张伟聊了辞职的事。\n"
    proposals, summary = _run(store, [_core("p1", content=content)], llm)
    assert [p["path"] for p in proposals] == [VALUES, "02-经历与感受/2026/2026-11-30-和张伟聊辞职.md"]
    assert "心里踏实了" in proposals[1]["content"] and summary["events_split"] == 1


def test_plain_reinforcement_is_not_split(temp_env):  # noqa: F811
    llm = FakeLlm({"classifications": [{"proposal_id": "p1", "change_type": "reinforcement", "reason": "重复"}]})
    content = "---\ntitle: 核心价值观\nprivacy: private\n---\n\n# 核心价值观\n1. 自主权（依然最看重）\n"
    proposals, summary = _run(_store(temp_env), [_core("p1", content=content)], llm)
    assert len(proposals) == 1 and summary["events_split"] == 0


def test_no_split_when_event_file_already_proposed(temp_env):  # noqa: F811
    llm = FakeLlm({"classifications": [{"proposal_id": "p1", "change_type": "reinforcement", "reason": "重复"}]})
    content = "---\ntitle: 核心价值观\nprivacy: private\n---\n\n# 核心价值观\n1. 自主权\n2026-12-02 周岑试读了行动卡\n"
    event = {**_core("p2", "02-经历与感受/2026/2026-12-02-周岑试读.md", exists=False), "action": "create", "level": 2}
    proposals, summary = _run(_store(temp_env), [_core("p1", content=content), event], llm)
    assert [p["id"] for p in proposals] == ["p1", "p2"] and summary["events_split"] == 0


def test_rewrite_types_are_not_split(temp_env):  # noqa: F811
    llm = FakeLlm({"classifications": [{"proposal_id": "p1", "change_type": "new_rule", "reason": "新目标"}]})
    content = "---\ntitle: 核心价值观\nprivacy: private\n---\n\n# 核心价值观\n1. 自主权\n2026-12-02 定下新目标\n"
    proposals, _ = _run(_store(temp_env), [_core("p1", content=content)], llm)
    assert len(proposals) == 1 and proposals[0]["jev"]["folded"] is False
