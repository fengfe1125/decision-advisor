from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

import app.main as main_mod
from app.config import EmbeddingConfig
from app.jev_gate import _merge_same_heading_section, classify_core_changes, ensure_core_self_proposals
from app.main import app
from app.memory_store import (
    MemoryStore,
    build_person_registry,
    ensure_frontmatter,
    normalize_frontmatter_people,
    normalize_person_name,
    split_person_role_and_name,
)
from app.proposal_dedup import _apply_section_patches, dedup_proposals
from app.prompts import build_chat_system_prompt
from app.search_index import EmbeddingEngine, _split_query_clauses, get_knowledge_graph, hybrid_search, sync_vault_index

from tests.test_app import FakeChineseEmbedder, temp_env  # noqa: F401
from tests.test_proposal_dedup import PROVIDER, FakeLlm

PERSONA_LAB_DIR = Path(__file__).resolve().parents[1] / "evals" / "persona-lab"


# ---------- 1. Core-self silent overwrite guard ----------


def test_jev_new_rule_preserves_dropped_sections_and_frontmatter(temp_env):  # noqa: F811
    """Reproduces the Zhou Yanqiu f28 bug: a `new_rule` update to patterns.md that omits
    the existing section and frontmatter must automatically restore both."""
    vault = temp_env["vault"]
    patterns = vault / "00-核心自我/patterns.md"
    patterns.write_text(
        "---\ntitle: 情绪与决策模式\nprivacy: private\n---\n\n"
        "## 重要事项的沟通偏好\n\n"
        "- 重要的事，我喜欢先看一页以内的文字，再约半小时当面聊。\n"
        "- 不想在五六条语音里来回找数字。\n",
        encoding="utf-8",
    )
    store = MemoryStore(vault)
    proposal = {
        "id": "p1",
        "action": "update",
        "path": "00-核心自我/patterns.md",
        "exists": True,
        "level": 3,
        "title": "每周先锁定两件最不能挪的事",
        "summary": "新增周日锁两件事的习惯",
        "evidence": "周日早上吃小馄饨翻纸质周历",
        "content": (
            "## 每周先锁定两件最不能挪的事\n\n"
            "- 周日早上，我通常在桐泾北路附近的面馆吃小馄饨时翻开纸质周历，圈出下周最不能挪的两件事。\n"
        ),
        "diff": "",
        "dedup": None,
    }
    llm = FakeLlm({
        "classifications": [{
            "proposal_id": "p1",
            "change_type": "new_rule",
            "reason": "新增每周优先留出时间的固定做法",
            "new_statement": "周日早上用纸质周历圈出下周最不能挪的两件事。",
        }]
    })
    (out,), summary = asyncio.run(classify_core_changes(store, [proposal], provider=PROVIDER, llm=llm))

    assert out["jev"]["change_type"] == "new_rule"
    assert out["jev"]["sections_preserved"] == ["重要事项的沟通偏好"]
    assert summary["sections_preserved"] == 1
    assert out["content"].startswith("---\ntitle: 情绪与决策模式")
    assert "## 重要事项的沟通偏好" in out["content"]
    assert "五六条语音" in out["content"]
    assert "## 每周先锁定两件最不能挪的事" in out["content"]


def test_jev_preserves_private_blocks_during_core_update(temp_env):  # noqa: F811
    vault = temp_env["vault"]
    store = MemoryStore(vault)
    proposal = {
        "id": "p1",
        "action": "update",
        "path": "00-核心自我/values.md",
        "exists": True,
        "level": 3,
        "title": "核心价值观",
        "summary": "补充新价值观",
        "evidence": "看重长期复利",
        "content": (
            "---\ntitle: 核心价值观\nprivacy: private\n---\n\n"
            "## 长期复利\n\n- 更看重能积累长期复利的工作。\n"
        ),
        "diff": "",
        "dedup": None,
    }
    llm = FakeLlm({
        "classifications": [{
            "proposal_id": "p1",
            "change_type": "new_rule",
            "reason": "新增长期复利价值观",
        }]
    })
    (out,), _ = asyncio.run(classify_core_changes(store, [proposal], provider=PROVIDER, llm=llm))
    # Original <private> block from temp_env's values.md must remain intact.
    assert "<private>绝密银行卡123456</private>" in out["content"]
    assert "## 长期复利" in out["content"]


# ---------- 2. Person normalization & wikilink alias graph edges ----------


def test_person_normalization_and_alias_wikilinks(temp_env):  # noqa: F811
    assert normalize_person_name("周建民（爸爸）") == "周建民"
    assert normalize_person_name("周建民｜爸爸") == "周建民"
    assert normalize_person_name("陈屿(伴侣)") == "陈屿"

    vault = temp_env["vault"]
    (vault / "03-重要关系/周建民.md").write_text(
        "---\ntitle: 周建民｜爸爸\nprivacy: private\n---\n\n住在无锡梁溪区，每月膝关节复诊。\n",
        encoding="utf-8",
    )
    (vault / "02-经历与感受/2026/2026-08-19-陪爸爸复诊.md").write_text(
        "---\ntitle: 陪爸爸复诊\nevent_time: 2026-08-19\npeople: ['周建民（爸爸）']\nprivacy: private\n---\n\n"
        "陪周建民去无锡复诊，关联 [[03-重要关系/周建民|爸爸]]。\n",
        encoding="utf-8",
    )
    (vault / "04-决策实验室/进行中/2026-12-02-是否接受杭州offer.md").write_text(
        "---\ntitle: 是否接受杭州offer\nrecorded_at: 2026-12-02\nprivacy: private\n---\n\n"
        "需要每月留半天陪周建民去无锡复诊，详见 [[02-经历与感受/2026/2026-08-19-陪爸爸复诊#发生了什么|复诊记录]]。\n",
        encoding="utf-8",
    )

    store = MemoryStore(vault)
    embedder = EmbeddingEngine(EmbeddingConfig(mode="disabled"))
    sync_vault_index(store, embedder=embedder, force_rebuild=True)
    graph = get_knowledge_graph(store)

    wiki_pairs = {
        (e["source"], e["target"]) for e in graph["edges"] if e["relation_type"] == "wikilink"
    }
    wiki_undirected = {tuple(sorted(pair)) for pair in wiki_pairs}
    assert tuple(sorted(("02-经历与感受/2026/2026-08-19-陪爸爸复诊.md", "03-重要关系/周建民.md"))) in wiki_undirected
    assert tuple(sorted(("04-决策实验室/进行中/2026-12-02-是否接受杭州offer.md", "02-经历与感受/2026/2026-08-19-陪爸爸复诊.md"))) in wiki_undirected

    person_labels = {e["label"] for e in graph["edges"] if e["relation_type"] == "shared_person"}
    assert "周建民" in person_labels
    person_pairs = {
        tuple(sorted((e["source"], e["target"])))
        for e in graph["edges"]
        if e["relation_type"] == "shared_person" and e["label"] == "周建民"
    }
    # Even though 04-决策实验室 lacks `people` frontmatter and 02-经历 had `周建民（爸爸）`,
    # all three docs are connected via normalized `周建民`.
    assert tuple(sorted(("03-重要关系/周建民.md", "02-经历与感受/2026/2026-08-19-陪爸爸复诊.md"))) in person_pairs
    assert tuple(sorted(("03-重要关系/周建民.md", "04-决策实验室/进行中/2026-12-02-是否接受杭州offer.md"))) in person_pairs


# ---------- 3. Section-level chunking, excerpt injection & disabled embedding ----------


def test_long_doc_section_chunking_excerpt_and_lexical_fallback(temp_env):  # noqa: F811
    vault = temp_env["vault"]
    filler = "日常背景铺垫与讨论细节说明。" * 120  # ~1800 chars before the financial section
    long_doc = (
        "---\n"
        "title: 是否接受杭州滨江 offer\n"
        "recorded_at: 2026-12-02\n"
        "importance: 9\n"
        "privacy: private\n"
        "---\n\n"
        "## 待决问题\n是否接受杭州滨江岗位，12月18日前回复。\n\n"
        f"## 早期背景记录\n{filler}\n\n"
        "## 财务核算\n"
        "### 试用期月结余测算\n"
        "- 当前苏州税前月薪 16,000 元，苏州合租房租承担 2,400 元。\n"
        "- 应急账户固定每月转存 3,000 元，截至 2026-12-02 余额 68,000 元。\n"
        "- 绝密备注：<private>银行卡尾号9988</private>\n"
    )
    rel = "04-决策实验室/进行中/2026-12-02-长决策文档.md"
    (vault / rel).write_text(long_doc, encoding="utf-8")

    store = MemoryStore(vault)
    disabled_embedder = EmbeddingEngine(EmbeddingConfig(mode="disabled"))
    stats = sync_vault_index(store, embedder=disabled_embedder, force_rebuild=True)
    assert stats["total_chunks"] > stats["total_docs"]

    # Query targeting the tail section (>2200 chars into the doc) under embedding: disabled
    hits = hybrid_search(
        store,
        "应急账户余额 68000 和苏州房租 2400 的月结余测算",
        top_k=5,
        embedder=disabled_embedder,
    )
    assert hits, "Lexical-only mode must not return empty on direct keyword matches"
    top = hits[0]
    assert top["doc"].rel_path == rel
    assert any("试用期月结余测算" in sec for sec in top["matched_sections"])
    assert "68,000" in top["excerpt"]
    assert "2,400" in top["excerpt"]
    assert "银行卡尾号9988" not in top["excerpt"]

    # System prompt injects the matched tail excerpt instead of truncating at the first 2200 chars
    prompt = build_chat_system_prompt(
        store,
        "chat",
        store.load_core_self(),
        [top["doc"]],
        hit_excerpts={rel: top["excerpt"]},
    )
    assert "68,000" in prompt
    assert "2,400" in prompt
    assert "银行卡尾号9988" not in prompt


def test_chat_references_include_excerpt_and_journey_vault_health(temp_env, monkeypatch: pytest.MonkeyPatch):  # noqa: F811
    vault = temp_env["vault"]
    (vault / "00-核心自我/patterns.md").write_text("## 习惯\n\n未提及当时的情绪。\n", encoding="utf-8")
    (vault / "03-重要关系/陈屿.md").write_text(
        "---\ntitle: 陈屿\nprivacy: private\n---\n\n关联 [[02-经历与感受/2026/不存在的文件]]。\n",
        encoding="utf-8",
    )

    async def fake_call_llm(*args, **kwargs):
        from types import SimpleNamespace

        return SimpleNamespace(content="我看到了你过往的记录。", reasoning="", model="fake-model", usage={})

    monkeypatch.setattr(main_mod, "call_llm", fake_call_llm)
    monkeypatch.setattr("app.search_index.EmbeddingEngine", lambda *a, **kw: FakeChineseEmbedder())
    client = TestClient(app)
    res = client.post("/api/chat", json={"messages": [{"role": "user", "content": "面对高压高薪offer感到焦虑"}]})
    assert res.status_code == 200
    refs = [r for r in res.json()["references"] if r.get("source") != "核心自我"]
    assert refs
    assert all("excerpt" in r and isinstance(r["excerpt"], str) and r["excerpt"] for r in refs)

    # Check Journey.vault_health() zero-LLM structural audit
    if str(PERSONA_LAB_DIR) not in sys.path:
        sys.path.insert(0, str(PERSONA_LAB_DIR))
    import journey as journey_mod

    pdir = vault.parent / "persona_test"
    (pdir / "journey").mkdir(parents=True, exist_ok=True)
    j = journey_mod.Journey(pdir, app, "", None, None)
    j.vault = vault
    health = j.vault_health()
    assert health["broken_link_count"] >= 1
    assert "03-重要关系/陈屿.md" in health["broken_links"]
    assert "00-核心自我/patterns.md" in health["missing_frontmatter"]
    assert health["meta_commentary_hits"] >= 1


# ---------- 4. v0.44 review fixes ----------


def _core_update(path: str, content: str) -> dict[str, Any]:
    return {"id": "p1", "action": "update", "path": path, "exists": True, "level": 3, "title": "t",
            "summary": "s", "evidence": "e", "content": content, "diff": "", "dedup": None}


VALUES_WITH_PRIVATE = (
    "---\ntitle: 价值观\nprivacy: private\n---\n\n"
    "## 什么才算升职\n我看重决策权，薪资其次。\n\n"
    "## 家庭\n<private>家里欠款 20 万</private>\n每月陪爸爸复诊。\n"
)


def test_jev_conflict_rewrite_survives_private_blocks(temp_env):  # noqa: F811
    """The model sees the redacted file and copies the placeholder back: the private block must
    be restored in place and the conflicting rule must still be rewritten (not silently dropped)."""
    vault = temp_env["vault"]
    (vault / "00-核心自我/values.md").write_text(VALUES_WITH_PRIVATE, encoding="utf-8")
    store = MemoryStore(vault)
    proposal = _core_update("00-核心自我/values.md", (
        "---\ntitle: 价值观\nprivacy: private\n---\n\n"
        "## 什么才算升职\n现在我更看重薪资，决策权其次。\n\n"
        "## 家庭\n[已根据本地隐私规则隐藏]\n每月陪爸爸复诊。\n"
    ))
    llm = FakeLlm({"classifications": [{"proposal_id": "p1", "change_type": "conflict", "reason": "改口",
                                        "conflict_quote": "我看重决策权，薪资其次。"}]})
    (out,), _ = asyncio.run(classify_core_changes(store, [proposal], provider=PROVIDER, llm=llm))
    assert "现在我更看重薪资" in out["content"] and "薪资其次" not in out["content"]
    assert "## 家庭\n<private>家里欠款 20 万</private>\n每月陪爸爸复诊。" in out["content"]
    assert "[已根据本地隐私规则隐藏]" not in out["content"]
    assert not out["jev"].get("sections_preserved") and not out["jev"].get("private_unaligned")


def test_jev_unaligned_private_blocks_keep_original_and_say_so(temp_env):  # noqa: F811
    vault = temp_env["vault"]
    (vault / "00-核心自我/values.md").write_text(VALUES_WITH_PRIVATE, encoding="utf-8")
    store = MemoryStore(vault)
    proposal = _core_update("00-核心自我/values.md", "---\ntitle: 价值观\n---\n\n## 什么才算升职\n现在我更看重薪资。\n")
    llm = FakeLlm({"classifications": [{"proposal_id": "p1", "change_type": "conflict", "reason": "改口"}]})
    (out,), _ = asyncio.run(classify_core_changes(store, [proposal], provider=PROVIDER, llm=llm))
    assert "<private>家里欠款 20 万</private>" in out["content"]
    assert out["jev"]["private_unaligned"] is True
    assert "手动核对" in out["jev"]["reason"] and "已自动保留原有小节" not in out["jev"]["reason"]


def test_excerpt_keeps_people_and_structured_emotions(temp_env):  # noqa: F811
    vault = temp_env["vault"]
    rel = "02-经历与感受/2026/2026-08-19-陪爸爸复诊.md"
    (vault / rel).write_text(
        "---\ntitle: 陪爸爸复诊\nevent_time: 2026-08-19\npeople: ['周建民（爸爸）']\nprivacy: private\n"
        "emotions:\n  - name: 担忧\n    body: 胃紧一下\n    trigger: 想到爸爸一个人去无锡\n    thought: 那张挂号单\n---\n\n"
        "请了半天假陪爸爸去无锡复诊，把康复训练次数记在挂号单背面。\n",
        encoding="utf-8",
    )
    store = MemoryStore(vault)
    embedder = EmbeddingEngine(EmbeddingConfig(mode="disabled"))
    hits = hybrid_search(store, "陪爸爸去无锡复诊 挂号单", top_k=3, embedder=embedder)
    hit = next(h for h in hits if h["doc"].rel_path == rel)
    assert "人物：周建民（爸爸）" in hit["excerpt"]
    assert "担忧（身体：胃紧一下；触发：想到爸爸一个人去无锡；念头：那张挂号单）" in hit["excerpt"]
    assert "康复训练次数" in hit["excerpt"]


def test_excerpt_fills_budget_beyond_five_sections():
    from app.memory_store import MemoryDoc
    from app.search_index import _build_hit_excerpt

    small = [{"heading": f"小节{i}", "content": f"## 小节{i}\n要点{i}"} for i in range(6)]
    big = {"heading": "长背景", "content": "## 长背景\n" + "铺垫" * 450}
    chunks = small + [big]
    body = "\n\n".join(c["content"] for c in chunks)
    doc = MemoryDoc(rel_path="04-决策实验室/进行中/x.md", title="x", category="04-决策实验室", category_label="决策",
                    privacy="private", importance=5, event_time="", recorded_at="", body=body, raw=body)
    excerpt = _build_hit_excerpt(doc, chunks, list(range(7)), max_chars=600)
    assert all(f"要点{i}" in excerpt for i in range(6))  # the 6th-ranked section is no longer cut by a count cap
    assert "铺垫铺垫" not in excerpt


def test_frontmatter_only_doc_is_not_reindexed_every_search(temp_env):  # noqa: F811
    vault = temp_env["vault"]
    (vault / "03-重要关系/许蔓.md").write_text("---\ntitle: 许蔓\npeople: [许蔓]\nprivacy: private\n---\n", encoding="utf-8")
    store = MemoryStore(vault)
    embedder = EmbeddingEngine(EmbeddingConfig(mode="disabled"))
    sync_vault_index(store, embedder=embedder)
    assert sync_vault_index(store, embedder=embedder)["updated_now"] == 0


def test_person_names_keep_middle_dots_and_hyphens():
    assert normalize_person_name("安娜·卡列尼娜") == "安娜·卡列尼娜"
    assert normalize_person_name("Jean-Paul") == "Jean-Paul"
    assert normalize_person_name("周建民 - 爸爸") == "周建民"
    assert normalize_person_name("周建民 / 爸爸") == "周建民"


# ---------- 5. v0.45 fixes: H3 core guards, frontmatter, multi-clause body signals, section patches ----------


def test_jev_h3_sections_and_same_heading_preserved_in_new_rule(temp_env):  # noqa: F811
    """Reproduces Xiaocheng Step 16 patterns.md data loss: an existing file using `###` headings
    must keep both omitted `###` sections AND prior pattern lines inside a same-titled section."""
    vault = temp_env["vault"]
    patterns = vault / "00-核心自我/patterns.md"
    patterns.write_text(
        "---\ntitle: 行为模式\nprivacy: private\n---\n\n"
        "### 大决定里的算账习惯与沟通偏好\n\n"
        "遇到搬家这类大决定，我习惯先开表算通勤和房租。表里有一格填不上时，我容易把本来可以独立推进的询问也推迟到第二天。\n\n"
        "如果许宁直接问我「你到底想不想去」，我估计自己容易转去报车次和票价。\n\n"
        "### 谈分工没底时，容易先松口\n\n"
        "和周岚谈分工时，我心里一没底，容易先说「也不是不行」，散会走到电梯口才意识到自己原本想拒绝。\n\n"
        "关联决策：[[04-决策实验室/进行中/2026-12-02-厘清带队权限]]\n",
        encoding="utf-8",
    )
    store = MemoryStore(vault)
    proposal = _core_update(
        "00-核心自我/patterns.md",
        "---\ntitle: 行为模式\nprivacy: private\n---\n\n"
        "### 谈分工没底时，容易先松口\n\n"
        "准备分工谈话时，我更容易看进去纸上的笔记，可以把纸分成两列：一列记对方的原话，一列写我还要确认的事。\n",
    )
    llm = FakeLlm({
        "classifications": [{
            "proposal_id": "p1",
            "change_type": "new_rule",
            "reason": "新增纸面两列笔记做法",
            "new_statement": "谈分工前用两列纸笔记对方原话与待确认项。",
        }]
    })
    (out,), summary = asyncio.run(classify_core_changes(store, [proposal], provider=PROVIDER, llm=llm))

    assert "### 大决定里的算账习惯与沟通偏好" in out["content"]
    assert "推迟到第二天" in out["content"]
    assert "报车次和票价" in out["content"]
    # Original pattern inside the same-titled section survives alongside the new coping method.
    assert "也不是不行" in out["content"]
    assert "两列" in out["content"]
    assert summary["sections_preserved"] >= 2


def test_jev_boundary_change_preserves_unrelated_h3_sections(temp_env):  # noqa: F811
    """Reproduces Xiaocheng Step 16 boundaries.md loss: modifying one boundary section must
    never delete unrelated boundary sections that do not contain `conflict_quote`."""
    vault = temp_env["vault"]
    boundaries = vault / "00-核心自我/boundaries.md"
    boundaries.write_text(
        "---\ntitle: 边界\nprivacy: private\n---\n\n"
        "### 工作边界：带队责任要和决策权限匹配\n\n"
        "如果要我承担带队责任，我需要有权调整妨碍团队工作的规则或指标，而不只是排班。\n\n"
        "### 工作边界：周六不固定在线待命\n\n"
        "只要固定排班要求周六在线，加薪也不能抵消，我要留时间陪妈妈复查。\n\n"
        "### 财务边界：共同应急金只留给失业和看病\n\n"
        "不能用和许宁的六万元共同应急金垫付杭州押金和房租。\n",
        encoding="utf-8",
    )
    store = MemoryStore(vault)
    proposal = _core_update(
        "00-核心自我/boundaries.md",
        "---\ntitle: 边界\nprivacy: private\n---\n\n"
        "### 工作边界：带队责任要和决策权限匹配\n\n"
        "我可以接排班，但不把绩效职责一并答应；无权定标准和签字时先不答应解释分数。\n",
    )
    llm = FakeLlm({
        "classifications": [{
            "proposal_id": "p1",
            "change_type": "boundary_change",
            "conflict_quote": "如果要我承担带队责任，我需要有权调整妨碍团队工作的规则或指标，而不只是排班。",
            "reason": "细化了排班与绩效分工边界",
            "new_statement": "可单接排班，但无权定标准和签字时先不答应解释分数。",
        }]
    })
    (out,), _ = asyncio.run(classify_core_changes(store, [proposal], provider=PROVIDER, llm=llm))

    assert "我可以接排班" in out["content"]
    assert "周六不固定在线待命" in out["content"]
    assert "六万元共同应急金" in out["content"]
    assert set(out["jev"]["sections_preserved"]) >= {"工作边界：周六不固定在线待命", "财务边界：共同应急金只留给失业和看病"}


def test_ensure_frontmatter_fixes_missing_core_header_and_enforces_privacy():
    raw_values = "### 亲密关系：保留不必提前协调的日常\n\n我珍惜和许宁随时一起散步的自由。\n"
    fixed = ensure_frontmatter("00-核心自我/values.md", raw_values, privacy="public")
    assert fixed.startswith("---\n")
    assert "privacy: private" in fixed
    assert "核心价值观" in fixed
    assert "保留不必提前协调的日常" in fixed

    # Existing frontmatter on relationship doc with weak privacy is upgraded to private.
    rel_doc = "---\ntitle: 许宁\nprivacy: normal\n---\n\n康复治疗师，轮班。\n"
    fixed_rel = ensure_frontmatter("03-重要关系/许宁.md", rel_doc)
    assert "privacy: private" in fixed_rel
    assert "privacy: normal" not in fixed_rel


def test_compound_body_signal_retrieval_recalls_both_experiences(temp_env):  # noqa: F811
    """Reproduces Xiaocheng q04: a query describing two distinct somatic signals must recall
    both corresponding experience files via structured `emotions[].body` + clause matching."""
    vault = temp_env["vault"]
    (vault / "02-经历与感受/2026").mkdir(parents=True, exist_ok=True)
    p1 = "02-经历与感受/2026/2026-12-02-收到带六人团队消息.md"
    p2 = "02-经历与感受/2026/2026-12-02-想到周六待命看不进车次.md"
    (vault / p1).write_text(
        "---\ntitle: 收到带六人团队消息\nevent_time: 2026-12-02\nprivacy: private\nimportance: 7\n"
        "emotions:\n  - name: 松了一口气\n    body: 肩膀一下就松了\n  - name: 期待\n    thought: 原来真挺想试试\n---\n\n"
        "看到罗嘉发来六个人归你带，我肩膀一下就松了，原来还真挺想试试。\n",
        encoding="utf-8",
    )
    (vault / p2).write_text(
        "---\ntitle: 想到周六待命看不进车次\nevent_time: 2026-12-02\nprivacy: private\nimportance: 8\n"
        "emotions:\n  - name: 担忧\n    body: 胃里发紧\n    trigger: 周六在线可能妨碍陪妈妈复查\n---\n\n"
        "一想到周六必须在线，妈妈散瞳后得自己叫车，我胃里发紧，注意力也没法回到车次上。\n",
        encoding="utf-8",
    )
    store = MemoryStore(vault)
    query = (
        "肩膀一下就松了。心里还有点亮，像是真有那么点期待。"
        "可另一股劲儿上来，胃里又是一紧，注意力怎么都拢不回来。"
        "你记得我之前这两种感觉各是跟什么连在一起的吗？"
    )
    assert len(_split_query_clauses(query)) >= 2

    for embedder in (
        FakeChineseEmbedder(),
        EmbeddingEngine(EmbeddingConfig(mode="disabled")),
    ):
        hits = hybrid_search(store, query, top_k=5, allow_sensitive=True, embedder=embedder)
        paths = [h["doc"].rel_path for h in hits]
        assert p1 in paths, f"missing p1 under {type(embedder).__name__}: {paths}"
        assert p2 in paths, f"missing p2 under {type(embedder).__name__}: {paths}"
        h2 = next(h for h in hits if h["doc"].rel_path == p2)
        assert "身体信号命中" in h2["reasons"]


def test_dedup_section_patches_append_add_and_protect_private(temp_env):  # noqa: F811
    vault = temp_env["vault"]
    rel = "04-决策实验室/进行中/2026-12-02-厘清带队权限.md"
    (vault / "04-决策实验室/进行中").mkdir(parents=True, exist_ok=True)
    orig = (
        "---\ntitle: 厘清带队权限\nrecorded_at: 2026-12-02\nstatus: 进行中\npeople: [罗嘉]\nprivacy: private\n---\n\n"
        "## 要判断什么\n这次带队能不能真正改流程。\n\n"
        "## 准备怎么确认\n- 12 月 10 日前要书面职责。\n\n"
        "## 隐私备忘\n<private>心理底线薪资 18000</private>\n\n"
        "## 关联记忆\n- [[00-核心自我/boundaries]]\n"
    )
    (vault / rel).write_text(orig, encoding="utf-8")
    store = MemoryStore(vault)

    # 1. append_to_section + add_section + frontmatter_updates succeed even with <private> block!
    patched = _apply_section_patches(
        orig,
        [
            {"op": "append_to_section", "heading": "## 准备怎么确认", "content": "- 问清周六是否固定在线。"},
            {"op": "add_section", "heading": "## 住房预算", "content": "不动用六万元应急金。"},
        ],
        {"people": ["周岚（主管）"], "importance": 9},
        allow_replace=True,
    )
    assert patched is not None
    assert "- 问清周六是否固定在线。" in patched
    assert "## 住房预算\n不动用六万元应急金。" in patched
    assert patched.index("## 住房预算") < patched.index("## 关联记忆")
    assert "<private>心理底线薪资 18000</private>" in patched
    assert "周岚" in patched and "主管" not in patched

    # 2. replace_section targeting a section containing <private> is refused.
    rejected = _apply_section_patches(
        orig,
        [{"op": "replace_section", "heading": "## 隐私备忘", "content": "## 隐私备忘\n已清空"}],
        allow_replace=True,
    )
    assert rejected is None

    # 3. End-to-end locked blind update uses section_patches instead of full rewrite or append.
    proposal = {
        "id": "p1",
        "action": "update",
        "path": rel,
        "exists": True,
        "level": 2,
        "title": "补充周六底线",
        "summary": "补充问清周六是否固定在线",
        "importance": 8,
        "emotions": [],
        "relations": [],
        "privacy": "private",
        "evidence": "周六在线就不接",
        "content": "---\ntitle: 补充\n---\n\n问清周六是否固定在线。",
        "diff": "",
    }
    llm = FakeLlm({
        "decisions": [{
            "proposal_id": "p1",
            "action": "merge",
            "target_path": rel,
            "section_patches": [
                {"op": "append_to_section", "heading": "## 准备怎么确认", "content": "- 确认周六在线是否写进固定排班。"},
            ],
            "frontmatter_updates": {"people": ["周岚"]},
            "merged_content": "",
            "reason": "增量补充待确认项",
        }]
    })
    out, _ = asyncio.run(dedup_proposals(store, [proposal], provider=PROVIDER, llm=llm))
    assert out[0]["action"] == "update"
    assert out[0]["dedup"]["patched"] is True
    assert "- 确认周六在线是否写进固定排班。" in out[0]["content"]
    assert "<private>心理底线薪资 18000</private>" in out[0]["content"]


# ---------- 6. Person entity normalization, wikilink relation recall, core-self placement & eval rules ----------


def test_person_entity_normalization_self_filter_and_alias_graph(temp_env):  # noqa: F811
    """Reproduces Xucheng's people pollution: user self-name ('许澄') must be stripped from
    people/graph edges, and '妈妈' / '妈妈沈秋梅' must unify under '沈秋梅'."""
    assert normalize_person_name("妈妈沈秋梅") == "沈秋梅"
    assert normalize_person_name("前同事罗嘉") == "罗嘉"
    assert normalize_person_name("伴侣梁远") == "梁远"
    assert normalize_person_name("老王") == "老王"
    assert normalize_person_name("小程") == "小程"
    assert split_person_role_and_name("妈妈沈秋梅") == ("沈秋梅", ["妈妈"])

    vault = temp_env["vault"]
    (vault / "00-核心自我/identity.md").write_text(
        "---\ntitle: 自我介绍与称呼\nprivacy: private\n---\n\n## 称呼偏好\n\n叫我许澄就好。\n",
        encoding="utf-8",
    )
    (vault / "03-重要关系/妈妈沈秋梅.md").write_text(
        "---\ntitle: 妈妈沈秋梅\nprivacy: private\n---\n\n沈秋梅是我的妈妈，每周四晚上六点做膝关节康复。\n",
        encoding="utf-8",
    )
    (vault / "03-重要关系/周楠.md").write_text(
        "---\ntitle: 周楠\nprivacy: private\n---\n\n同组同事。\n",
        encoding="utf-8",
    )
    (vault / "02-经历与感受/2026/2026-10-22-支援常州新仓首次缺席妈妈康复.md").write_text(
        "---\ntitle: 支援常州新仓，第一次没陪妈妈做周四康复\nevent_time: 2026-10-22\n"
        "people: [许澄, 妈妈, 妈妈沈秋梅]\nprivacy: private\n---\n\n"
        "去常州新仓支援住了一晚，第一次没能陪妈妈去做周四康复。\n\n"
        "## 关联记忆\n- [[03-重要关系/妈妈沈秋梅]]\n",
        encoding="utf-8",
    )
    (vault / "02-经历与感受/2026/2026-05-14-漏贴标签后交接返工.md").write_text(
        "---\ntitle: 漏贴标签后交接返工\nevent_time: 2026-05-14\n"
        "people: [许澄, 周楠, 妈妈]\nprivacy: private\n---\n\n"
        "周楠接手盯返工后，我才赶去接妈妈。\n",
        encoding="utf-8",
    )

    store = MemoryStore(vault)
    reg = build_person_registry(store.scan_all(include_system=False))
    assert "许澄" in reg.self_names
    assert reg.resolve("许澄") == ""
    assert reg.resolve("妈妈") == "沈秋梅"
    assert reg.resolve("母亲") == "沈秋梅"
    assert reg.resolve("妈妈沈秋梅") == "沈秋梅"
    assert reg.clean_people(["许澄", "妈妈", "妈妈沈秋梅", "周楠"]) == ["沈秋梅", "周楠"]

    # Frontmatter normalizer strips user self-name and unifies aliases deterministically
    normalized = normalize_frontmatter_people(
        "---\ntitle: 测试\npeople:\n  - 许澄\n  - 妈妈\n  - 妈妈沈秋梅\n  - 周楠\n---\n\n正文\n",
        registry=reg,
    )
    assert "许澄" not in normalized
    assert "妈妈" not in normalized
    assert "沈秋梅" in normalized and "周楠" in normalized

    # Knowledge graph has zero `许澄` edges and connects both events + relation file under `沈秋梅`
    embedder = EmbeddingEngine(EmbeddingConfig(mode="disabled"))
    sync_vault_index(store, embedder=embedder, force_rebuild=True)
    graph = get_knowledge_graph(store)
    person_labels = {e["label"] for e in graph["edges"] if e["relation_type"] == "shared_person"}
    assert "许澄" not in person_labels
    assert "妈妈" not in person_labels
    assert "妈妈沈秋梅" not in person_labels
    assert "沈秋梅" in person_labels
    mother_edges = {
        tuple(sorted((e["source"], e["target"])))
        for e in graph["edges"]
        if e["relation_type"] == "shared_person" and e["label"] == "沈秋梅"
    }
    assert tuple(sorted((
        "03-重要关系/妈妈沈秋梅.md",
        "02-经历与感受/2026/2026-10-22-支援常州新仓首次缺席妈妈康复.md",
    ))) in mother_edges
    assert tuple(sorted((
        "03-重要关系/妈妈沈秋梅.md",
        "02-经历与感受/2026/2026-05-14-漏贴标签后交接返工.md",
    ))) in mother_edges


def test_wikilink_relation_recall_and_no_function_bigram_body_false_positive(temp_env):  # noqa: F811
    """Reproduces Xucheng q03/q10: hitting an experience doc must follow its explicit wikilink
    to bring back the linked relationship profile, and '肩膀松了一点' must NOT false-match
    '住了一宿' via the function-char bigram '了一'."""
    vault = temp_env["vault"]
    (vault / "00-核心自我/identity.md").write_text(
        "---\ntitle: 自我介绍\nprivacy: private\n---\n\n叫我许澄就好。\n",
        encoding="utf-8",
    )
    rel_mother = "03-重要关系/妈妈沈秋梅.md"
    (vault / rel_mother).write_text(
        "---\ntitle: 妈妈沈秋梅\nprivacy: private\n---\n\n"
        "沈秋梅是我的妈妈，住在胥口，每周四晚上六点做膝关节康复，通常等我下班后一起去。\n",
        encoding="utf-8",
    )
    rel_absent = "02-经历与感受/2026/2026-10-22-支援常州新仓首次缺席妈妈康复.md"
    (vault / rel_absent).write_text(
        "---\ntitle: 支援常州新仓，第一次没陪妈妈做周四康复\nevent_time: 2026-10-22\n"
        "importance: 8\npeople: [许澄, 妈妈沈秋梅]\nprivacy: private\n---\n\n"
        "去常州新仓支援在厂旁住了一晚，第一次没能陪妈妈去做周四康复。\n\n"
        "## 关联记忆\n- [[03-重要关系/妈妈沈秋梅]]\n",
        encoding="utf-8",
    )
    rel_shoulder = "02-经历与感受/2026/2026-12-02-想到能自主排班时肩膀放松.md"
    (vault / rel_shoulder).write_text(
        "---\ntitle: 想到能自主排班时肩膀松了一点\nevent_time: ''\n"
        "importance: 7\npeople: [许澄, 罗静]\n"
        "emotions:\n  - name: 放松\n    body: 肩膀松了一点\n    trigger: 拿到排班权\n"
        "privacy: private\n---\n\n"
        "想到可以自主排班，肩膀松了一点。\n",
        encoding="utf-8",
    )

    store = MemoryStore(vault)
    embedder = EmbeddingEngine(EmbeddingConfig(mode="disabled"))
    sync_vault_index(store, embedder=embedder, force_rebuild=True)

    hits = hybrid_search(
        store,
        "六点。那回我在外头住了一宿，到这个点还回不去。我老想那头是不是照平常等着，后来有一晚怎么都得留出来。",
        top_k=5,
        embedder=embedder,
    )
    paths = [h["doc"].rel_path for h in hits]
    assert rel_absent in paths
    assert rel_mother in paths, f"Linked relationship profile should be recalled via wikilink: {paths}"
    assert paths.index(rel_absent) < paths.index(rel_mother)
    # '肩膀松了一点' must not get a fake somatic hit from '住了一宿' ('了一')
    for h in hits:
        if h["doc"].rel_path == rel_shoulder:
            assert "身体信号命中" not in h["reasons"]


def test_core_self_escalation_and_same_heading_dedup(temp_env):  # noqa: F811
    """1. Explicit boundaries/patterns expressed by user must be escalated to 00-核心自我/
    even when the extraction model only emitted decision/experience proposals.
    2. Expanding an existing paragraph in a same-titled section must not duplicate it."""
    vault = temp_env["vault"]
    store = MemoryStore(vault)
    (vault / "00-核心自我/boundaries.md").write_text(
        "---\ntitle: 我的底线\nprivacy: private\n---\n\n## 带组与升职\n\n缺人不能调人就不算升职。\n",
        encoding="utf-8",
    )
    proposals = [
        {
            "id": "prop_1",
            "action": "update",
            "path": "04-决策实验室/进行中/2026-12-02-常州调岗去留.md",
            "exists": False,
            "level": 2,
            "title": "常州调岗去留",
            "summary": "补记书面签字条件与算账方式",
            "content": "---\ntitle: 常州调岗去留\n---\n\n驻点哪几晚写进确认书才签。",
            "dedup": None,
            "jev": None,
        }
    ]
    new_messages = [
        {
            "id": 10,
            "role": "user",
            "content": (
                "但驻点哪几晚、什么条件下能调回苏州岗，这两条都得写进调岗确认书我才签，口头说以后再看不行。"
                "而且碰到这种选择，我总是先用自己的表格算到手差额，再把少掉的空闲晚上标黄。"
            ),
        }
    ]
    out = ensure_core_self_proposals(store, proposals, new_messages)
    out_paths = {p["path"] for p in out}
    assert "00-核心自我/boundaries.md" in out_paths
    assert "00-核心自我/patterns.md" in out_paths
    b_prop = next(p for p in out if p["path"] == "00-核心自我/boundaries.md")
    assert "缺人不能调人就不算升职" in b_prop["content"]
    assert "调岗确认书" in b_prop["content"]
    assert "[[04-决策实验室/进行中/2026-12-02-常州调岗去留]]" in b_prop["content"]

    # Same-heading paragraph expansion must replace rather than duplicate (Xucheng identity.md bug)
    old_sec = (
        "## 工作角色\n\n"
        "我负责三个客户的出货排期，通常下班前还在核对哪些货能按时出。旺季我也会给新同事分单，但不算正式带人。"
    )
    new_sec = (
        "## 工作角色\n\n"
        "截至 2026 年 12 月，我 32 岁，在苏州吴中一家厂里做交付跟单，税前月薪 13,200 元。\n\n"
        "我做交付跟单，负责三个客户的出货排期，通常下班前还在核对哪些货能按时出。同事拿不准哪批货能不能按时出，可以来找我确认。旺季我也会给新同事分单，但不算正式带人。"
    )
    merged = _merge_same_heading_section(old_sec, new_sec)
    assert merged.count("三个客户的出货排期") == 1
    assert "13,200 元" in merged
    assert "来找我确认" in merged


def test_journey_judge_enforces_core_placement_and_detects_regression(temp_env):  # noqa: F811
    """Journey write judge must:
    1) Downgrade boundaries/patterns/values facts to `partial` + `wrong_place` when only saved
       outside 00-核心自我/.
    2) Flag `regression` whenever a previously `captured` fact drops to `missing`/`partial`."""
    if str(PERSONA_LAB_DIR) not in sys.path:
        sys.path.insert(0, str(PERSONA_LAB_DIR))
    import journey as journey_mod

    vault = temp_env["vault"]
    pdir = vault.parent / "persona_rules_test"
    (pdir / "journey").mkdir(parents=True, exist_ok=True)
    profile = {
        "name": "许澄",
        "summary": "测试人物",
        "voice": "自然",
        "facts": [
            {"id": "f06", "area": "boundaries", "text": "驻点夜数必须写进调岗确认书才签字。"},
            {"id": "f09", "area": "patterns", "text": "散会后被问能不能先顶一下时容易当场答应。"},
        ],
    }
    (pdir / "journey/profile.json").write_text(
        __import__("json").dumps(profile, ensure_ascii=False), encoding="utf-8"
    )
    j = journey_mod.Journey(pdir, app, "", None, None)
    j.vault = vault
    j.state["facts"] = {
        "f06": {"disclosed_step": 5, "verdict": None, "where": [], "note": "", "history": [], "said": "写进确认书才签"},
        "f09": {"disclosed_step": 3, "verdict": "captured", "where": ["00-核心自我/patterns.md"], "note": "已记", "history": [{"step": 3, "verdict": "captured"}], "said": "当场就答应了"},
    }

    async def fake_ask_json(stage, system, user, max_tokens=6000):
        return {
            "facts": [
                # Judge mistakenly says captured even though it only landed in 04-决策实验室/
                {"id": "f06", "verdict": "captured", "where": ["04-决策实验室/进行中/2026-12-02-常州调岗去留.md"], "note": "记下了签字条件"},
                # Previously captured pattern disappeared after a bad rewrite
                {"id": "f09", "verdict": "missing", "where": [], "note": "被覆盖丢失"},
            ],
            "issues": [],
            "score": 6,
            "comment": "存在落位与回退问题",
            "suggestion": "",
        }

    j.ask_json = fake_ask_json  # type: ignore[method-assign]
    after = {
        "04-决策实验室/进行中/2026-12-02-常州调岗去留.md": "---\ntitle: 决策\n---\n\n写进确认书才签。",
        "00-核心自我/patterns.md": "---\ntitle: 模式\n---\n\n已清空。",
    }
    res = asyncio.run(j.judge_write(6, profile["facts"], [{"path": "00-核心自我/patterns.md", "status": "modified", "after": after["00-核心自我/patterns.md"]}], after))

    by_id = {x["id"]: x for x in res["facts"]}
    assert by_id["f06"]["verdict"] == "partial"
    assert "00-核心自我/boundaries.md" in by_id["f06"]["note"]
    assert by_id["f09"]["verdict"] == "missing"
    assert by_id["f09"]["regressed"] is True
    issue_types = {i["type"] for i in res["issues"]}
    assert "wrong_place" in issue_types
    assert "regression" in issue_types
    cov = j.coverage()
    assert cov["regressed"] == 1
    assert cov["core_misplaced"] == 1


# ---------- 10. v0.48: Body-part separation, core-pattern bridge, JEV/dedup & prompt guards ----------


def test_body_part_separation_and_core_pattern_bridge(temp_env):  # noqa: F811
    """Somatic queries must separate body parts from generic verbs like '发紧' and bridge
    matched `00-核心自我/patterns.md` sections to their linked relation & experience files
    without returning core-self files themselves or leaking unrelated wikilink names."""
    vault = temp_env["vault"]
    for p in list(vault.rglob("*.md")):
        p.unlink()

    (vault / "00-核心自我/patterns.md").write_text(
        "---\ntitle: 行为与情绪模式\nprivacy: private\n---\n\n"
        "## 收入不确定时反复做预算\n"
        "- 算到自己那半房租时，才察觉后槽牙又咬紧了。\n"
        "- 关联经历：[[02-经历与感受/2026/2026-12-03-算到房租时咬紧后槽牙]]\n\n"
        "## 和妈妈聊到工作稳不稳时，胃发紧并岔开话题\n"
        "- 触发情境：和妈妈通电话聊到工作稳不稳。\n"
        "- 当下习惯反应：“我胃就发紧”，常还没等妈妈问第二句，就转去问她手腕恢复得怎么样。\n"
        "- 关联记忆：[[03-重要关系/何素琴]]、[[04-决策实验室/进行中/2026-12-03-是否去罗嘉那边工作]]\n",
        encoding="utf-8",
    )
    (vault / "03-重要关系/何素琴.md").write_text(
        "---\ntitle: 何素琴（妈妈）\nprivacy: private\n---\n\n"
        "## 关系\n- 何素琴是我妈妈，住在盐城，通常周日晚上通话。\n",
        encoding="utf-8",
    )
    (vault / "03-重要关系/唐悦.md").write_text(
        "---\ntitle: 唐悦｜直属主管\nprivacy: private\n---\n\n"
        "## 工作关系\n- 唐悦是直属主管，大促常找我顶上。\n",
        encoding="utf-8",
    )
    (vault / "03-重要关系/罗嘉.md").write_text(
        "---\ntitle: 罗嘉\nprivacy: private\n---\n\n"
        "## 关系\n- 插画夜课认识的朋友，开了三人工作室。\n",
        encoding="utf-8",
    )
    (vault / "02-经历与感受/2026").mkdir(parents=True, exist_ok=True)
    (vault / "02-经历与感受/2026/2026-08-09-妈妈摔伤手腕后当天赶回盐城.md").write_text(
        "---\ntitle: 妈妈摔伤手腕后当天赶回盐城\nevent_time: 2026-08-09\nrecorded_at: 2026-12-03\n"
        "importance: 7\npeople: [\"何素琴\"]\nemotions: []\nprivacy: private\n---\n\n"
        "## 发生了什么\n2026年8月9日妈妈摔伤手腕去拍片，我当天赶回盐城。\n\n"
        "## 现在回看\n聊到工作稳不稳时，我容易把话题转到她的手腕恢复得怎么样。\n\n"
        "## 关联记忆\n- [[03-重要关系/何素琴]]\n- [[00-核心自我/patterns]]\n",
        encoding="utf-8",
    )
    (vault / "02-经历与感受/2026/2026-12-03-听到放心时肩膀发紧.md").write_text(
        "---\ntitle: 听到放心时肩膀发紧\nevent_time: null\nrecorded_at: 2026-12-03\n"
        "importance: 7\npeople: [\"唐悦\"]\n"
        "emotions:\n  - name: 紧张\n    body: 肩膀发紧\n    trigger: 替别人收尾\n"
        "privacy: private\n---\n\n"
        "## 发生了什么\n唐悦在群里说还是你来我放心，我肩膀一下发紧。\n\n"
        "## 关联记忆\n- [[03-重要关系/唐悦]]\n",
        encoding="utf-8",
    )
    (vault / "02-经历与感受/2026/2026-12-03-算到房租时咬紧后槽牙.md").write_text(
        "---\ntitle: 算到房租时咬紧后槽牙\nevent_time: null\nrecorded_at: 2026-12-03\n"
        "importance: 6\npeople: [\"罗嘉\"]\n"
        "emotions:\n  - name: 紧张\n    body: 后槽牙又咬紧了\n    trigger: 算到自己那半房租\n"
        "privacy: private\n---\n\n"
        "## 发生了什么\n填预算表算房租时发现后槽牙咬紧了。\n",
        encoding="utf-8",
    )
    (vault / "02-经历与感受/2026/2026-11-26-罗嘉提出全职邀约.md").write_text(
        "---\ntitle: 罗嘉提出全职邀约\nevent_time: 2026-11-26\nrecorded_at: 2026-12-03\n"
        "importance: 8\npeople: [\"罗嘉\"]\nemotions: []\nprivacy: private\n---\n\n"
        "## 发生了什么\n罗嘉约喝咖啡提出全职加入工作室。\n",
        encoding="utf-8",
    )
    (vault / "04-决策实验室/进行中").mkdir(parents=True, exist_ok=True)
    (vault / "04-决策实验室/进行中/2026-12-03-是否去罗嘉那边工作.md").write_text(
        "---\ntitle: 是否去罗嘉那边工作\nrecorded_at: 2026-12-03\nimportance: 9\n"
        "people: [\"罗嘉\", \"何素琴\"]\nprivacy: private\n---\n\n"
        "## 正在考虑什么\n在犹豫是否去罗嘉的工作室，还没告诉妈妈。\n",
        encoding="utf-8",
    )

    store = MemoryStore(vault)
    emb = EmbeddingEngine(EmbeddingConfig(mode="disabled"))
    sync_vault_index(store, embedder=emb, force_rebuild=True)

    # 1) Stomach tightening must bridge via patterns.md to Mom + wrist event, NOT shoulder/Tang Yue or Luo Jia invite
    stomach_hits = hybrid_search(
        store,
        "胃像往里缩了一下，不是疼，就是一下子发紧。我上次说胃是这么紧的时候，我在躲什么？",
        top_k=5,
        embedder=emb,
    )
    stomach_paths = [h["doc"].rel_path for h in stomach_hits]
    assert "02-经历与感受/2026/2026-08-09-妈妈摔伤手腕后当天赶回盐城.md" in stomach_paths[:3]
    assert "03-重要关系/何素琴.md" in stomach_paths[:3]
    assert "02-经历与感受/2026/2026-12-03-听到放心时肩膀发紧.md" not in stomach_paths
    assert "02-经历与感受/2026/2026-11-26-罗嘉提出全职邀约.md" not in stomach_paths

    # 2) Teeth synonym ("后面那几颗牙") must rank teeth-clenching #1 and exclude shoulder tension
    teeth_hits = hybrid_search(
        store,
        "是后面那几颗牙，一下就咬牢了。不是疼，就是紧，自己反应过来才松一点。",
        top_k=5,
        embedder=emb,
    )
    teeth_paths = [h["doc"].rel_path for h in teeth_hits]
    assert teeth_paths[0] == "02-经历与感受/2026/2026-12-03-算到房租时咬紧后槽牙.md"
    assert "02-经历与感受/2026/2026-12-03-听到放心时肩膀发紧.md" not in teeth_paths


def test_jev_blocks_non_event_salvage_and_dedups_links_and_preserves_anchors(temp_env):  # noqa: F811
    """1) JEV folding must NOT fabricate an experience file from an abstract future aspiration
          or content already covered by a sibling goals.md proposal.
       2) Core-self merging must deduplicate wikilinks across bulleted relation lines and
          refuse to drop numeric/amount anchors when paraphrasing a section."""
    vault = temp_env["vault"]
    values_path = vault / "00-核心自我/values.md"
    values_path.write_text(
        "---\ntitle: 核心价值观\nprivacy: private\n---\n\n"
        "## 比起头衔，更看重成品中可辨认的贡献\n"
        "- 我更看重能不能指着一件成品说自己做了哪一块；至今留着第一张署名市集海报（800元稿费）。\n"
        "- 关联记忆：[[02-经历与感受/2026/2026-12-03-至今留着的第一张署名市集海报]]、[[04-决策实验室/进行中/2026-12-03-是否去罗嘉那边工作]]\n",
        encoding="utf-8",
    )
    store = MemoryStore(vault)

    # 1) Folded values update with an aspiration-only `new_event` overlapping goals.md must NOT split
    proposals = [
        {
            "id": "p_goal",
            "action": "create",
            "path": "00-核心自我/goals.md",
            "exists": False,
            "level": 3,
            "title": "整理插画作品集",
            "summary": "整理六件插画作品",
            "evidence": "我想做张海报，能指着画面说，这块是我拿的主意。",
            "content": (
                "---\ntitle: 当下课题与目标\nprivacy: private\n---\n\n"
                "## 整理插画作品集\n"
                "- 我想做张海报，能指着画面说：「这块是我拿的主意。」\n"
            ),
            "diff": "",
            "dedup": None,
        },
        {
            "id": "p_val",
            "action": "update",
            "path": "00-核心自我/values.md",
            "exists": True,
            "level": 3,
            "title": "可辨认的贡献也包括创作判断",
            "summary": "补充创作判断诉求",
            "evidence": "我想做张海报，能指着画面说，这块是我拿的主意。",
            "content": (
                "---\ntitle: 核心价值观\nprivacy: private\n---\n\n"
                "## 比起头衔，更看重成品中可辨认的贡献\n"
                "- 在创作中，我想辨认的不只是自己做了哪一块，还有哪一处是自己拿的主意。\n"
            ),
            "diff": "",
            "dedup": None,
        },
    ]
    llm = FakeLlm({
        "classifications": [
            {
                "proposal_id": "p_val",
                "change_type": "reinforcement",
                "reason": "重申已有贡献观",
                "new_statement": "希望在创作中体现自己的判断",
                "new_event": {
                    "date": "",
                    "title": "在创作中，我想辨认的不只是自己做了哪一块",
                    "text": "- 在创作中，我想辨认的不只是自己做了哪一块，还有哪一处体现了自己的判断：“这块是我拿的主意。”",
                },
            }
        ]
    })
    out, summary = asyncio.run(classify_core_changes(store, proposals, provider=PROVIDER, llm=llm))
    assert summary["events_split"] == 0
    assert not any(p["path"].startswith("02-经历与感受/") for p in out)

    # 2) Same-heading merge must deduplicate wikilinks on bulleted relation lines & preserve numeric anchors
    old_blk = (
        "## 比起头衔，更看重成品中可辨认的贡献\n"
        "- 我更看重能不能指着一件成品说自己做了哪一块；至今留着第一张署名市集海报，拿了 800 元稿费。\n"
        "- 关联记忆：[[02-经历与感受/2026/2026-12-03-至今留着的第一张署名市集海报]]、[[04-决策实验室/进行中/2026-12-03-是否去罗嘉那边工作]]"
    )
    new_blk = (
        "## 比起头衔，更看重成品中可辨认的贡献\n"
        "- 我更看重能不能指着一件成品说自己做了哪一块，也希望能说明哪一处是自己拿的主意。\n"
        "- 关联记忆：[[02-经历与感受/2026/2026-12-03-至今留着的第一张署名市集海报]]、[[00-核心自我/goals]]"
    )
    merged = _merge_same_heading_section(old_blk, new_blk)
    assert merged.count("至今留着的第一张署名市集海报]]") == 1
    assert "[[00-核心自我/goals]]" in merged
    assert "800 元" in merged


def test_dedup_section_patches_backfill_event_time_and_dedup_relations(temp_env):  # noqa: F811
    """When updating an experience whose `event_time` was null with a dated occurrence in
    `## 发生了什么`, dedup must backfill `event_time` without changing `recorded_at`, and
    must not append duplicate wikilinks inside `## 关联记忆`."""
    vault = temp_env["vault"]
    target_rel = "02-经历与感受/2026/2026-12-03-至今留着的第一张署名市集海报.md"
    target_path = vault / target_rel
    target_path.parent.mkdir(parents=True, exist_ok=True)
    target_path.write_text(
        "---\n"
        "id: 2026-12-03-至今留着的第一张署名市集海报\n"
        "title: 至今留着的第一张署名市集海报\n"
        "event_time: null\n"
        "recorded_at: 2026-12-03\n"
        "type: 经历与感受\n"
        "importance: 7\n"
        "people: []\n"
        "emotions: []\n"
        "privacy: private\n"
        "source: chat\n"
        "---\n\n"
        "## 发生了什么\n第一张印着我名字的市集海报，我到现在还留着。\n\n"
        "## 关联记忆 (Relations)\n- [[00-核心自我/values]]\n",
        encoding="utf-8",
    )
    store = MemoryStore(vault)
    proposal = {
        "id": "p_poster",
        "action": "update",
        "path": target_rel,
        "exists": True,
        "title": "向罗嘉交付署名社区市集海报",
        "summary": "补充 2025-05-16 交付日期与 800 元稿费",
        "privacy": "private",
        "content": (
            "---\ntitle: 向罗嘉交付署名社区市集海报\nevent_time: 2025-05-16\nrecorded_at: 2026-12-03\n"
            "people: [\"罗嘉\"]\nprivacy: private\n---\n\n"
            "## 发生了什么\n2025 年 5 月 16 日，我把这张社区市集海报交给罗嘉，拿到 800 元稿费。\n"
        ),
    }
    llm = FakeLlm({
        "decisions": [
            {
                "proposal_id": "p_poster",
                "action": "merge",
                "target_path": target_rel,
                "section_patches": [
                    {
                        "op": "append_to_section",
                        "heading": "## 发生了什么",
                        "content": "2025 年 5 月 16 日，我把这张社区市集海报交给罗嘉，拿到 800 元稿费。",
                    },
                    {
                        "op": "append_to_section",
                        "heading": "## 关联记忆 (Relations)",
                        "content": "- [[00-核心自我/values]]\n- [[03-重要关系/罗嘉]]",
                    },
                ],
                "frontmatter_updates": {"people": ["罗嘉"]},
                "merged_content": "",
                "reason": "补充交稿日期和稿费",
            }
        ]
    })
    out, _ = asyncio.run(dedup_proposals(store, [proposal], provider=PROVIDER, llm=llm))
    updated = out[0]["content"]
    assert "event_time: '2025-05-16'" in updated or "event_time: 2025-05-16" in updated
    assert "recorded_at: 2026-12-03" in updated or "recorded_at: '2026-12-03'" in updated
    assert updated.count("[[00-核心自我/values]]") == 1
    assert "[[03-重要关系/罗嘉]]" in updated


def test_chat_and_extraction_prompts_include_v048_fidelity_and_anchor_rules(temp_env):  # noqa: F811
    """Chat system prompt must enforce visible-only citations, multi-turn anti-contamination,
    and no invented durations; extraction prompt must require self-contained anchors in core self."""
    from app.prompts import build_extraction_prompts

    store = MemoryStore(temp_env["vault"])
    chat_prompt = build_chat_system_prompt(store, "chat", [], [])
    assert "引用只指向本轮可见文件" in chat_prompt
    assert "多轮防自我污染" in chat_prompt
    assert "克制无依据补写" in chat_prompt

    ext_sys, _ = build_extraction_prompts(
        store,
        [{"id": 1, "role": "user", "content": "15,000 元是给妈妈应急用的，不算转职缓冲。"}],
        [],
    )
    assert "自包含关键锚点" in ext_sys
    assert "不要把没有独立事件的未来设想或创作愿望硬拆成" in ext_sys


def test_xiaojian_64_probe_offline_replay_regression():
    """Offline lexical replay over the synthetic 20-doc / 64-probe Xiaojian benchmark must
    stay above regression floors (0 LLM calls, ~1s runtime)."""
    replay_dir = Path(__file__).resolve().parents[1] / "evals" / "retrieval-replay"
    if str(replay_dir) not in sys.path:
        sys.path.insert(0, str(replay_dir))
    import run_replay

    report = run_replay.run_fixture(replay_dir / "fixtures" / "xiaojian", modes=("disabled",), top_k=5)
    disabled = report["modes"]["disabled"]
    assert disabled["overall"]["empty_results"] == 0
    assert disabled["overall"]["recall"] >= 0.89
    assert disabled["overall"]["mrr"] >= 0.90
    assert disabled["by_style"]["feeling"]["recall"] == 1.0
    assert disabled["by_style"]["repeat"]["recall"] == 1.0

