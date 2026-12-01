from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

import app.main as main_mod
from app.config import ProviderPreset
from app.main import app
from app.memory_store import MemoryStore
from app.proposal_dedup import _is_relevant, dedup_proposals
from app.providers import ChatCompletionResult, ProviderError

from tests.test_app import temp_env  # noqa: F401  (pytest fixture re-export)

TARGET = "02-经历与感受/2026/2026-06-01-放弃高压岗位.md"
PROVIDER = ProviderPreset(id="d", name="DS", kind="deepseek", base_url="https://api.deepseek.com", api_key="k", model="m")


def _proposal(pid: str, path: str, *, title: str = "放弃高压高薪岗位后的释然", event_time: str = "2026-06-03") -> dict[str, Any]:
    return {
        "id": pid,
        "action": "create",
        "path": path,
        "exists": False,
        "level": 2,
        "title": title,
        "summary": "拒绝高压高薪 offer 之后睡得很踏实，和张伟聊过",
        "importance": 8,
        "emotions": ["释然"],
        "relations": [],
        "privacy": "private",
        "evidence": "用户说拒绝 offer 后睡得很香",
        "content": (
            f"---\ntitle: {title}\nevent_time: {event_time}\nimportance: 8\nprivacy: private\n---\n\n"
            f"# {title}\n\n拒绝高压高薪岗位之后，连续一周睡得特别踏实，张伟也支持。\n"
        ),
        "diff": "",
    }


class FakeLlm:
    """Records every call and answers with the queued JSON payloads in order."""

    def __init__(self, *responses: Any):
        self.responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    async def __call__(self, provider, system_prompt, messages, **kwargs):
        self.calls.append({"system": system_prompt, "user": messages[0]["content"], **kwargs})
        resp = self.responses.pop(0)
        if isinstance(resp, Exception):
            raise resp
        text = resp if isinstance(resp, str) else json.dumps(resp, ensure_ascii=False)
        return ChatCompletionResult(content=text, model="m")


def _run(store: MemoryStore, proposals: list[dict[str, Any]], llm: FakeLlm, **kw):
    return asyncio.run(dedup_proposals(store, proposals, provider=PROVIDER, llm=llm, **kw))


def _store(temp_env) -> MemoryStore:  # noqa: F811
    return MemoryStore(temp_env["vault"])


def test_merge_redirects_proposal_to_existing_doc(temp_env):  # noqa: F811
    store = _store(temp_env)
    merged = (
        "---\nid: evt_2026\ntitle: 放弃高压高薪岗位\nevent_time: 2026-06-01\nimportance: 9\n"
        "people: [张伟]\nprivacy: private\n---\n\n# 放弃高压高薪岗位\n\n拒绝之后睡得特别踏实，连续一周如此，张伟也支持。\n"
    )
    llm = FakeLlm({"decisions": [{"proposal_id": "p1", "action": "merge", "target_path": TARGET, "merged_content": merged, "reason": "同一次拒绝 offer"}]})
    proposals, summary = _run(store, [_proposal("p1", "02-经历与感受/2026/2026-06-03-拒绝offer.md")], llm)

    p = proposals[0]
    assert len(llm.calls) == 1
    # Candidate recall reached the LLM, including the existing doc's full text.
    assert TARGET in llm.calls[0]["user"]
    assert "睡得特别踏实" in llm.calls[0]["user"]
    assert p["action"] == "update" and p["path"] == TARGET and p["exists"] is True
    assert p["content"] == merged.strip()
    assert "连续一周如此" in p["diff"]
    assert p["dedup"]["action"] == "merge"
    assert p["dedup"]["original_path"] == "02-经历与感受/2026/2026-06-03-拒绝offer.md"
    assert summary == {"checked": 1, "skipped": 0, "redirected": 1, "guarded": 0, "error": None}


def test_skip_keeps_proposal_but_flags_it(temp_env):  # noqa: F811
    store = _store(temp_env)
    llm = FakeLlm({"decisions": [{"proposal_id": "p1", "action": "skip", "target_path": TARGET, "reason": "已有记忆更完整"}]})
    proposals, summary = _run(store, [_proposal("p1", "02-经历与感受/2026/2026-06-03-拒绝offer.md")], llm)

    p = proposals[0]
    assert p["action"] == "create" and p["path"].endswith("拒绝offer.md")
    assert p["dedup"]["action"] == "skip" and p["dedup"]["target_path"] == TARGET
    assert summary["skipped"] == 1 and summary["redirected"] == 0


def test_target_outside_candidates_falls_back_to_store(temp_env):  # noqa: F811
    store = _store(temp_env)
    llm = FakeLlm({"decisions": [{"proposal_id": "p1", "action": "update", "target_path": "00-核心自我/values.md", "merged_content": "---\ntitle: x\n---\n", "reason": "r"}]})
    proposals, summary = _run(store, [_proposal("p1", "02-经历与感受/2026/2026-06-03-拒绝offer.md")], llm)

    assert proposals[0]["action"] == "create"
    assert proposals[0]["dedup"]["action"] == "store"
    assert summary["redirected"] == 0
    assert (temp_env["vault"] / "00-核心自我" / "values.md").read_text(encoding="utf-8").count("绝密银行卡") == 1


def test_private_target_is_appended_not_rewritten(temp_env):  # noqa: F811
    store = _store(temp_env)
    target = temp_env["vault"] / TARGET
    target.write_text(target.read_text(encoding="utf-8") + "\n<private>只有我知道的薪资数字</private>\n", encoding="utf-8")
    llm = FakeLlm({"decisions": [{"proposal_id": "p1", "action": "merge", "target_path": TARGET,
                                  "merged_content": "---\ntitle: 放弃高压高薪岗位\n---\n\n[已根据本地隐私规则隐藏]\n", "reason": "同一件事"}]})
    proposals, _ = _run(store, [_proposal("p1", "02-经历与感受/2026/2026-06-03-拒绝offer.md")], llm)

    p = proposals[0]
    # The LLM never saw the private text, so its rewrite must not replace the file.
    assert "只有我知道的薪资数字" not in llm.calls[0]["user"]
    assert p["action"] == "append" and p["path"] == TARGET
    assert not p["content"].startswith("---")
    assert p["content"].startswith("## 放弃高压高薪岗位后的释然")
    assert "改为追加" in p["dedup"]["reason"]


def test_backfill_update_is_relabelled_merge(temp_env):  # noqa: F811
    store = _store(temp_env)
    merged = "---\nid: evt_2026\ntitle: 放弃高压高薪岗位\nevent_time: 2026-06-01\nprivacy: private\n---\n\n# 放弃高压高薪岗位\n\n补充：五月就开始犹豫。\n"
    llm = FakeLlm({"decisions": [{"proposal_id": "p1", "action": "update", "target_path": TARGET, "merged_content": merged, "reason": "r"}]})
    proposals, _ = _run(store, [_proposal("p1", "02-经历与感受/2026/2026-05-20-犹豫.md", event_time="2026-05-20")], llm)

    assert '"is_backfill": true' in llm.calls[0]["user"]
    assert proposals[0]["dedup"]["backfill"] is True
    assert proposals[0]["dedup"]["action"] == "merge"


def test_same_target_claimed_once_per_batch(temp_env):  # noqa: F811
    store = _store(temp_env)
    merged = "---\ntitle: 放弃高压高薪岗位\nprivacy: private\n---\n\n# 放弃高压高薪岗位\n\n合并版。\n"
    llm = FakeLlm({"decisions": [
        {"proposal_id": "p1", "action": "merge", "target_path": TARGET, "merged_content": merged, "reason": "a"},
        {"proposal_id": "p2", "action": "merge", "target_path": TARGET, "merged_content": merged, "reason": "b"},
    ]})
    proposals, summary = _run(store, [
        _proposal("p1", "02-经历与感受/2026/2026-06-03-拒绝offer.md"),
        _proposal("p2", "02-经历与感受/2026/2026-06-04-拒绝offer续.md", title="拒绝高压高薪岗位一周后"),
    ], llm)

    assert proposals[0]["path"] == TARGET
    assert proposals[1]["path"].endswith("拒绝offer续.md") and proposals[1]["dedup"]["action"] == "store"
    assert summary["redirected"] == 1


def test_llm_failure_leaves_proposals_untouched(temp_env):  # noqa: F811
    store = _store(temp_env)
    llm = FakeLlm(ProviderError("upstream 500"))
    original = _proposal("p1", "02-经历与感受/2026/2026-06-03-拒绝offer.md")
    proposals, summary = _run(store, [dict(original)], llm)

    assert proposals[0]["path"] == original["path"] and proposals[0]["content"] == original["content"]
    assert proposals[0]["dedup"] is None
    assert "去重检查未完成" in summary["error"]


def test_core_self_and_unrelated_proposals_skip_the_llm(temp_env):  # noqa: F811
    store = _store(temp_env)
    llm = FakeLlm()  # any call would fail on an empty queue
    core = _proposal("p1", "00-核心自我/goals.md")
    unrelated = _proposal("p2", "02-经历与感受/2026/2026-07-01-学吉他.md", title="开始学吉他")
    unrelated["summary"] = "买了一把民谣吉他"
    unrelated["content"] = "---\ntitle: 开始学吉他\n---\n\n# 开始学吉他\n\n买了一把民谣吉他。\n"
    proposals, summary = _run(store, [core, unrelated], llm)

    assert llm.calls == []
    assert summary["checked"] == 0
    assert all(p["dedup"] is None for p in proposals)


def test_extract_endpoint_runs_dedup_and_can_disable_it(temp_env, monkeypatch: pytest.MonkeyPatch):  # noqa: F811
    extraction = {"proposals": [{k: v for k, v in _proposal("x", "02-经历与感受/2026/2026-06-03-拒绝offer.md").items()
                                 if k in {"action", "path", "title", "summary", "importance", "emotions", "privacy", "evidence", "content"}}]}
    llm = FakeLlm(extraction, {"decisions": [{"proposal_id": "prop_1", "action": "skip", "target_path": TARGET, "reason": "重复"}]}, extraction)
    monkeypatch.setattr(main_mod, "call_llm", llm)
    client = TestClient(app)
    body = {"messages": [{"role": "user", "content": "我拒绝了那个高压 offer，睡得很香"}]}

    res = client.post("/api/proposals/extract", json=body).json()
    assert res["dedup"]["skipped"] == 1
    assert res["proposals"][0]["dedup"]["action"] == "skip"
    assert len(llm.calls) == 2

    res = client.post("/api/proposals/extract", json={**body, "dedup": False}).json()
    assert res["dedup"] is None
    assert res["proposals"][0]["dedup"] is None
    assert len(llm.calls) == 3


def test_relevance_prefers_vectors_and_falls_back_to_keywords():
    keyword_only = {"semantic": 0.1, "reasons": ["关键词命中"]}
    close = {"semantic": 0.72, "reasons": []}
    assert _is_relevant(close, semantic_available=True)
    assert not _is_relevant(keyword_only, semantic_available=True)
    assert _is_relevant({"semantic": 0.0, "reasons": ["关键词命中"]}, semantic_available=False)
    assert not _is_relevant({"semantic": 0.0, "reasons": ["高显著 9/10"]}, semantic_available=False)


# ---------- Blind updates: extraction rewrites an existing file it never read ----------

BLIND_CONTENT = (
    "---\nid: 2026-06-01-拒绝高压offer\ntitle: 终面要 996，当场拒绝 offer\nevent_time: 2026-06-01\n"
    "people: []\nemotions: []\nprivacy: private\n---\n\n# 终面要 996，当场拒绝 offer\n\n对方终面直接说要 996，我当场决定不去了。\n"
)


def _blind_update(pid: str = "p1", path: str = TARGET) -> dict[str, Any]:
    p = _proposal(pid, path, title="终面要 996，当场拒绝 offer", event_time="2026-06-01")
    p.update(action="update", exists=True, content=BLIND_CONTENT)
    return p


MERGED_OFFER = (
    "---\nid: evt_offer\ntitle: 拒绝高压高薪 offer\nevent_time: 2026-06-01\nimportance: 9\npeople: [张伟]\nprivacy: private\n---\n\n"
    "# 拒绝高压高薪 offer\n\n终面时对方直接说要 996，我当场决定不去。张伟提醒我那边节奏极高。拒绝之后连续几晚睡得很踏实。\n"
)


def test_blind_update_is_merged_with_full_original(temp_env):  # noqa: F811
    store = _store(temp_env)
    llm = FakeLlm({"decisions": [{"proposal_id": "p1", "action": "merge", "target_path": TARGET, "merged_content": MERGED_OFFER, "reason": "补充 996 原因"}]})
    proposals, summary = _run(store, [_blind_update()], llm)

    sent = llm.calls[0]["user"]
    assert '"target_locked": true' in sent
    assert "睡得特别踏实，参见 [[03-重要关系/张伟]]" in sent  # the judge saw the full original
    p = proposals[0]
    assert p["action"] == "update" and p["path"] == TARGET
    assert "张伟" in p["content"] and "996" in p["content"]
    assert p["dedup"]["blind_update"] is True and p["dedup"]["action"] == "merge"
    assert summary["guarded"] == 1 and summary["checked"] == 1


@pytest.mark.parametrize(
    "response",
    [
        pytest.param({"decisions": [{"proposal_id": "p1", "action": "store", "reason": "?"}]}, id="model-says-store"),
        pytest.param({"decisions": [{"proposal_id": "p1", "action": "merge", "target_path": TARGET, "merged_content": "", "reason": "r"}]}, id="empty-merge"),
        pytest.param(ProviderError("upstream 500"), id="llm-failure"),
        pytest.param("not json at all", id="bad-json"),
    ],
)
def test_blind_update_never_overwrites_when_judgment_unusable(temp_env, response):  # noqa: F811
    store = _store(temp_env)
    proposals, _ = _run(store, [_blind_update()], FakeLlm(response))

    p = proposals[0]
    assert p["action"] == "append" and p["path"] == TARGET
    assert not p["content"].startswith("---")
    assert "996" in p["content"]
    assert p["dedup"]["blind_update"] is True
    assert "追加到末尾" in p["dedup"]["reason"]


def test_blind_update_skip_is_unchecked_and_append_only(temp_env):  # noqa: F811
    store = _store(temp_env)
    proposals, summary = _run(store, [_blind_update()], FakeLlm({"decisions": [{"proposal_id": "p1", "action": "skip", "target_path": TARGET, "reason": "原文已有"}]}))

    p = proposals[0]
    assert p["dedup"]["action"] == "skip" and summary["skipped"] == 1
    assert p["action"] == "append"  # even if the user ticks it, the original survives


def test_blind_update_of_private_target_appends(temp_env):  # noqa: F811
    store = _store(temp_env)
    target = temp_env["vault"] / TARGET
    target.write_text(target.read_text(encoding="utf-8") + "\n<private>只有我知道的薪资数字</private>\n", encoding="utf-8")
    llm = FakeLlm({"decisions": [{"proposal_id": "p1", "action": "merge", "target_path": TARGET, "merged_content": MERGED_OFFER, "reason": "r"}]})
    proposals, _ = _run(store, [_blind_update()], llm)

    assert "只有我知道的薪资数字" not in llm.calls[0]["user"]
    assert proposals[0]["action"] == "append"


def test_blind_update_claims_target_before_new_file_redirects(temp_env):  # noqa: F811
    store = _store(temp_env)
    llm = FakeLlm({"decisions": [
        {"proposal_id": "p2", "action": "merge", "target_path": TARGET, "merged_content": MERGED_OFFER, "reason": "a"},
        {"proposal_id": "p1", "action": "merge", "target_path": TARGET, "merged_content": MERGED_OFFER, "reason": "b"},
    ]})
    new_file = _proposal("p2", "02-经历与感受/2026/2026-06-03-拒绝offer.md")
    proposals, _ = _run(store, [new_file, _blind_update("p1")], llm)

    by_id = {p["id"]: p for p in proposals}
    assert by_id["p1"]["path"] == TARGET and by_id["p1"]["dedup"]["blind_update"] is True
    assert by_id["p2"]["dedup"]["action"] == "store" and by_id["p2"]["path"].endswith("拒绝offer.md")


def test_core_self_update_is_not_treated_as_blind(temp_env):  # noqa: F811
    store = _store(temp_env)
    core = _proposal("p1", "00-核心自我/values.md")
    core.update(action="update", exists=True)
    proposals, summary = _run(store, [core], FakeLlm())

    assert summary["checked"] == 0 and proposals[0]["action"] == "update"


def test_extract_endpoint_no_longer_loses_facts_on_update(temp_env, monkeypatch: pytest.MonkeyPatch):  # noqa: F811
    """Regression for the eval finding: extraction rewrote an existing file it never read."""
    extraction = {"proposals": [{"action": "update", "path": TARGET, "title": "终面要 996", "summary": "补充拒绝原因",
                                 "importance": 8, "privacy": "private", "content": BLIND_CONTENT}]}
    judge = {"decisions": [{"proposal_id": "prop_1", "action": "merge", "target_path": TARGET, "merged_content": MERGED_OFFER, "reason": "补充"}]}
    client = TestClient(app)
    body = {"messages": [{"role": "user", "content": "那个 offer 终面说要 996，我当场就不去了"}]}
    target = temp_env["vault"] / TARGET
    original = target.read_text(encoding="utf-8")

    def commit(res: dict[str, Any]) -> str:
        items = [{k: p[k] for k in ("action", "path", "title", "content", "privacy")} for p in res["proposals"]]
        assert client.post("/api/proposals/commit", json={"items": items}).json()["ok"] is True
        return target.read_text(encoding="utf-8")

    # Old behaviour (dedup off): the blind rewrite drops facts the extractor never saw.
    monkeypatch.setattr(main_mod, "call_llm", FakeLlm(extraction))
    old = commit(client.post("/api/proposals/extract", json={**body, "dedup": False}).json())
    assert "张伟" not in old and "踏实" not in old

    # New behaviour: merged against the full original, nothing lost.
    target.write_text(original, encoding="utf-8")
    monkeypatch.setattr(main_mod, "call_llm", FakeLlm(extraction, judge))
    res = client.post("/api/proposals/extract", json=body).json()
    assert res["dedup"]["guarded"] == 1
    new = commit(res)
    assert "张伟" in new and "踏实" in new and "996" in new
