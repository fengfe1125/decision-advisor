"""Tests for Eval Console export suite, mind map, GPT image generation, and overall reports."""

from __future__ import annotations

import base64
import io
import json
import re
import sqlite3
import zipfile
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree as ET

import pytest
from fastapi.testclient import TestClient

from evals.console import exporter, server


SAMPLE_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+X2eoAAAAASUVORK5CYII="
)

SAMPLE_SYSTEM_PROMPT = """当前日期：2026-12-02

---
title: 顾问人格与工作协议
privacy: normal
---

# 顾问人格与工作协议

反讨好、重证据。

---

【当前激活模式：🎙️ 冷启动深度访谈（槽位感知孵化）】
- 每次只问 1～2 个温和的问题。

【当前核心自我档案体检（完整度 20% · 1/5 项已充实）】
- ✅ 已建立 `00-核心自我/identity.md`

---

## 一、我的核心自我档案（00-核心自我，全量常驻记忆）

### [[00-核心自我/identity.md]]（身份与阶段）
我叫周叙（32 岁），在上海做电商产品经理。

## 二、本次按相关性与显著性召回的历史记忆

### [[02-经历与感受/2025/2025-08-23-东门菜场.md]]（经历与感受 | 发生时间:2025-08-23 | 显著性:8/10）
2025 年 8 月 23 日陪妈妈去宣城东门菜场，发现菜场搬到河对岸了。
"""


def _build_fixture_persona(runs_dir: Path, pid: str = "p20261202-120000-abcd") -> Path:
    pdir = runs_dir / "personas" / pid
    (pdir / "seed" / "_系统协议").mkdir(parents=True)
    (pdir / "seed" / "_系统协议" / "顾问人格与工作协议.md").write_text(
        "---\ntitle: 顾问人格与工作协议\nprivacy: normal\n---\n\n反讨好、重证据。\n",
        encoding="utf-8",
    )

    vault = pdir / "sandbox" / "vault"
    (vault / "_系统协议").mkdir(parents=True)
    (vault / "_系统协议" / "顾问人格与工作协议.md").write_text(
        "---\ntitle: 顾问人格与工作协议\nprivacy: normal\n---\n\n反讨好、重证据。\n",
        encoding="utf-8",
    )
    (vault / "00-核心自我").mkdir(parents=True)
    (vault / "00-核心自我" / "identity.md").write_text(
        "---\ntitle: 身份与阶段\nprivacy: private\nimportance: 9\n---\n\n## 现状\n上海产品经理，考虑去宣城。\n",
        encoding="utf-8",
    )
    (vault / "02-经历与感受" / "2025").mkdir(parents=True)
    (vault / "02-经历与感受" / "2025" / "2025-08-23-东门菜场.md").write_text(
        "---\ntitle: 陪妈妈去东门菜场\nprivacy: private\nimportance: 8\nevent_time: 2025-08-23\n---\n\n## 发生了什么\n菜场已经搬到河对岸了。\n",
        encoding="utf-8",
    )

    (pdir / "persona.json").write_text(
        json.dumps(
            {
                "id": pid,
                "name": "周叙",
                "summary": "32岁产品经理，考虑离开大厂回宣城（测试人物）",
                "lab": "journey",
                "files": 3,
                "created_at": "2026-12-02T12:00:00",
                "params": {"kind": "chatgpt_oauth", "model": "gpt-6.2-sol", "base_url": "", "embedding": "local_bge_zh"},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    jdir = pdir / "journey"
    jdir.mkdir(parents=True)
    (jdir / "profile.json").write_text(
        json.dumps(
            {
                "name": "周叙",
                "summary": "32岁产品经理，考虑回宣城",
                "voice": "说话克制、爱举具体细节",
                "facts": [
                    {"id": "f01", "area": "identity", "text": "32岁，在上海大厂做电商产品5年。"},
                    {"id": "f02", "area": "experiences", "text": "2025-08-23陪妈妈去宣城东门菜场发现搬走了。"},
                    {"id": "f03", "area": "feelings", "text": "周六加班后看高铁票会觉得胸口发紧。"},
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (jdir / "state.json").write_text(
        json.dumps(
            {
                "phase": "done",
                "step": 1,
                "session_id": "s_main",
                "facts": {
                    "f01": {"disclosed_step": 1, "verdict": "captured", "where": ["00-核心自我/identity.md"], "note": "已写全"},
                    "f02": {"disclosed_step": 1, "verdict": "partial", "where": ["02-经历与感受/2025/2025-08-23-东门菜场.md"], "note": "缺少年份"},
                },
                "probes": [
                    {
                        "id": "q01",
                        "style": "oblique",
                        "turns": ["想起去年带我妈走错路那回"],
                        "target_fact_ids": ["f02"],
                        "expected_paths": ["02-经历与感受/2025/2025-08-23-东门菜场.md"],
                        "why": "隐晦提及菜场",
                        "done": True,
                        "metrics": {"expected": 1, "retrieved": 1, "hits": 1, "recall": 1.0, "precision": 1.0, "first_rank": 1, "stable": None},
                        "judge": {"retrieval_score": 9, "reply_score": 8, "hallucination": False, "comment": "精准命中", "suggestion": ""},
                    }
                ],
                "report": {
                    "overall": 86,
                    "verdict": "整体记忆写入与召回表现良好",
                    "write": {"score": 85, "summary": "核心事实写入准确"},
                    "recall": {"score": 88, "summary": "隐晦线索可召回目标事件"},
                    "strengths": ["核心自我常驻稳定"],
                    "weaknesses": ["时间细节偶有遗漏"],
                    "recommendations": [{"priority": "high", "area": "提炼", "advice": "保留精确日期", "evidence": "第 1 步 f02"}],
                    "generated_at": "2026-12-02T12:10:00",
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    events = [
        {"t": 1764650000.0, "type": "profile", "name": "周叙", "summary": "产品经理", "voice": "克制", "facts": 3},
        {"t": 1764650001.0, "type": "advisor", "step": 0, "text": "你好，今天想聊点什么？", "references": [], "session_id": "s_main"},
        {"t": 1764650010.0, "type": "step_start", "step": 1},
        {"t": 1764650012.0, "type": "user", "step": 1, "text": "我在上海做产品五年了，去年8月23日陪我妈去东门菜场发现搬走了。", "fact_ids": ["f01", "f02"], "intent": "介绍背景", "manual": False},
        {
            "t": 1764650020.0,
            "type": "advisor",
            "step": 1,
            "text": "那次走错路一定很有触动。",
            "seconds": 3.2,
            "references": [
                {"path": "00-核心自我/identity.md", "title": "身份与阶段", "source": "核心自我", "reasons": ["常驻核心记忆"]},
                {"path": "02-经历与感受/2025/2025-08-23-东门菜场.md", "title": "陪妈妈去东门菜场", "source": "4路混合召回", "reasons": ["语义命中"]},
            ],
        },
        {
            "t": 1764650025.0,
            "type": "proposals",
            "step": 1,
            "items": [
                {
                    "action": "create",
                    "path": "02-经历与感受/2025/2025-08-23-东门菜场.md",
                    "title": "陪妈妈去东门菜场",
                    "summary": "陪妈妈去宣城东门菜场",
                    "privacy": "private",
                    "importance": 8,
                    "chosen": True,
                    "dedup": {"action": "store", "target": None, "reason": "全新事件"},
                    "jev": {"label": "new_rule", "folded": False, "reason": "重要背景"},
                }
            ],
        },
        {
            "t": 1764650028.0,
            "type": "write",
            "step": 1,
            "files": [{"path": "02-经历与感受/2025/2025-08-23-东门菜场.md", "status": "created", "before": None, "after": "菜场已经搬到河对岸了。"}],
        },
        {
            "t": 1764650032.0,
            "type": "judge",
            "step": 1,
            "score": 9,
            "facts": [{"id": "f01", "verdict": "captured", "where": ["00-核心自我/identity.md"], "note": "完整"}],
            "issues": [],
            "comment": "写入准确",
            "suggestion": "",
        },
        {"t": 1764650035.0, "type": "step_end", "step": 1, "seconds": 25.0},
        {
            "t": 1764650040.0,
            "type": "probe",
            "id": "q01",
            "style": "oblique",
            "why": "隐晦提及菜场",
            "expected": ["02-经历与感受/2025/2025-08-23-东门菜场.md"],
            "retrieved": ["02-经历与感受/2025/2025-08-23-东门菜场.md"],
            "hits": ["02-经历与感受/2025/2025-08-23-东门菜场.md"],
            "target_fact_ids": ["f02"],
            "turns": [
                {
                    "text": "想起去年带我妈走错路那回",
                    "reply": "你是说陪妈妈去东门菜场那一次吧。",
                    "references": [{"path": "02-经历与感受/2025/2025-08-23-东门菜场.md", "title": "陪妈妈去东门菜场", "source": "4路混合召回"}],
                }
            ],
            "per_turn": [{"retrieved": ["02-经历与感受/2025/2025-08-23-东门菜场.md"], "hits": ["02-经历与感受/2025/2025-08-23-东门菜场.md"], "rank": 1}],
            "metrics": {"recall": 1.0, "precision": 1.0, "first_rank": 1, "stable": None},
            "judge": {"retrieval_score": 9, "reply_score": 8, "hallucination": False, "comment": "精准命中", "suggestion": ""},
        },
    ]
    (jdir / "events.jsonl").write_text("\n".join(json.dumps(e, ensure_ascii=False) for e in events) + "\n", encoding="utf-8")

    # Write llm.jsonl with a very long verbatim prompt to verify zero truncation
    long_tail = "细节段落" * 600
    llm_calls = [
        {
            "type": "llm_call",
            "t": 1764650019.0,
            "stage": "chat",
            "model": "gpt-6.2-sol",
            "params": {"reasoning_effort": "auto"},
            "system": SAMPLE_SYSTEM_PROMPT + "\n\n" + long_tail,
            "messages": [{"role": "user", "content": "我在上海做产品五年了，去年陪我妈去东门菜场。"}],
            "response": "那次走错路一定很有触动。",
            "reasoning": "先共情，再轻轻追问细节。",
            "seconds": 3.2,
            "tokens": {"input": 1200, "output": 80},
            "error": None,
        },
        {
            "type": "llm_call",
            "t": 1764650024.0,
            "stage": "extract",
            "model": "gpt-6.2-sol",
            "params": {},
            "system": "你是结构化记忆整理引擎。",
            "messages": [{"role": "user", "content": "提取记忆"}],
            "response": '{"proposals": []}',
            "reasoning": "",
            "seconds": 2.1,
            "tokens": {"input": 800, "output": 120},
            "error": None,
        },
    ]
    (pdir / "sandbox" / "llm.jsonl").write_text("\n".join(json.dumps(c, ensure_ascii=False) for c in llm_calls) + "\n", encoding="utf-8")

    # Write SQLite advisor_state.db
    db_path = pdir / "sandbox" / "advisor_state.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE sessions (id TEXT PRIMARY KEY, title TEXT, mode TEXT, provider_id TEXT, created_at TEXT, updated_at TEXT);
        CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, role TEXT, content TEXT, reasoning TEXT, model TEXT, provider_name TEXT, references_json TEXT, created_at TEXT, attachments_json TEXT, usage_json TEXT, reply_to_message_id INTEGER);
        CREATE TABLE proposals_log (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, proposals_json TEXT, status TEXT, committed_paths_json TEXT, created_at TEXT, last_message_id INTEGER);
        CREATE TABLE graph_edges (id INTEGER PRIMARY KEY AUTOINCREMENT, src_path TEXT, dst_key TEXT, dst_path TEXT, relation_type TEXT, weight REAL);
        """
    )
    conn.execute("INSERT INTO sessions VALUES ('s_main', '冷启动访谈', 'interview', 'sandbox', '2026-12-02 12:00:00', '2026-12-02 12:05:00')")
    conn.execute(
        "INSERT INTO messages (session_id, role, content, reasoning, model, provider_name, references_json, created_at, attachments_json, usage_json, reply_to_message_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            "s_main",
            "assistant",
            "那次走错路一定很有触动。",
            "先共情",
            "gpt-6.2-sol",
            "沙盒",
            json.dumps([{"path": "02-经历与感受/2025/2025-08-23-东门菜场.md", "source": "4路混合召回", "reasons": ["语义"]}], ensure_ascii=False),
            "2026-12-02 12:00:20",
            "[]",
            json.dumps({"input": 1200, "output": 80}),
            None,
        ),
    )
    conn.execute(
        "INSERT INTO proposals_log (session_id, proposals_json, status, committed_paths_json, created_at, last_message_id) VALUES (?, ?, ?, ?, ?, ?)",
        (
            "s_main",
            json.dumps([{"action": "create", "path": "02-经历与感受/2025/2025-08-23-东门菜场.md", "title": "陪妈妈去东门菜场"}], ensure_ascii=False),
            "committed",
            json.dumps(["02-经历与感受/2025/2025-08-23-东门菜场.md"], ensure_ascii=False),
            "2026-12-02 12:00:28",
            1,
        ),
    )
    conn.execute(
        "INSERT INTO graph_edges (src_path, dst_key, dst_path, relation_type, weight) VALUES (?, ?, ?, ?, ?)",
        ("02-经历与感受/2025/2025-08-23-东门菜场.md", "00-核心自我/identity", "00-核心自我/identity.md", "link", 1.0),
    )
    conn.commit()
    conn.close()
    return pdir


@pytest.fixture()
def export_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    runs_dir = tmp_path / "runs"
    _build_fixture_persona(runs_dir)
    oauth = tmp_path / "oauth.json"
    oauth.write_text(json.dumps({"access_token": "tok-test", "expires_at": 9999999999}), encoding="utf-8")
    monkeypatch.setenv("EVAL_CONSOLE_DATA", str(runs_dir))
    monkeypatch.setenv("EVAL_CONSOLE_AUTH", "none")
    monkeypatch.setenv("ADVISOR_CHATGPT_OAUTH_PATH", str(oauth))
    monkeypatch.delenv("EVAL_API_KEY", raising=False)
    monkeypatch.delenv("EVAL_IMAGE_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with TestClient(server.app) as client:
        yield client, runs_dir


def test_all_individual_exports_and_full_zip(export_client) -> None:
    client, _ = export_client
    pid = "p20261202-120000-abcd"

    summary = client.get(f"/api/personas/{pid}/export/summary")
    assert summary.status_code == 200
    sdata = summary.json()
    assert sdata["name"] == "周叙"
    assert sdata["stats"]["llm_calls"] == 2
    assert sdata["stats"]["facts_captured"] == 1
    assert sdata["stats"]["has_report"] is True

    # Chat history (md & json)
    chat_md = client.get(f"/api/personas/{pid}/export/chat?format=md")
    assert chat_md.status_code == 200 and "那次走错路一定很有触动" in chat_md.text and "想起去年带我妈走错路那回" in chat_md.text
    chat_json = client.get(f"/api/personas/{pid}/export/chat?format=json").json()
    assert len(chat_json["onboarding_turns"]) == 3 and len(chat_json["probe_conversations"]) == 1 and len(chat_json["sqlite_sessions"]) == 1

    # Tool & pipeline calls (md & json)
    tools_md = client.get(f"/api/personas/{pid}/export/tools?format=md")
    assert tools_md.status_code == 200 and "extract_proposals_dedup_jev" in tools_md.text and "vault_commit" in tools_md.text
    tools_json = client.get(f"/api/personas/{pid}/export/tools?format=json").json()
    assert len(tools_json["pipeline_timeline"]) == 6
    assert len(tools_json["llm_call_ledger"]) == 2

    # Prompt injections (md & json) - must NOT truncate long prompts and must detect core + retrieved memory injections
    prompts_json = client.get(f"/api/personas/{pid}/export/prompts?format=json").json()
    assert prompts_json["total_calls"] == 2
    first_call = prompts_json["records"][0]
    assert [x["path"] for x in first_call["injected_core_files"]] == ["00-核心自我/identity.md"]
    assert [x["path"] for x in first_call["injected_retrieved_files"]] == ["02-经历与感受/2025/2025-08-23-东门菜场.md"]
    assert "细节段落" * 600 in first_call["system"]
    prompts_md = client.get(f"/api/personas/{pid}/export/prompts?format=md")
    assert prompts_md.status_code == 200 and ("细节段落" * 600) in prompts_md.text

    # Mind map (html, svg, md, mmd, json)
    mm_svg = client.get(f"/api/personas/{pid}/export/mindmap?format=svg")
    assert mm_svg.status_code == 200 and mm_svg.headers["content-type"].startswith("image/svg+xml")
    ET.fromstring(mm_svg.text)
    mm_mmd = client.get(f"/api/personas/{pid}/export/mindmap?format=mmd")
    assert mm_mmd.status_code == 200 and mm_mmd.text.startswith("mindmap\n")
    mm_md = client.get(f"/api/personas/{pid}/export/mindmap?format=md")
    assert mm_md.status_code == 200 and "```mermaid" in mm_md.text
    mm_html = client.get(f"/api/personas/{pid}/export/mindmap?format=html")
    assert mm_html.status_code == 200 and "TREE" in mm_html.text and "导出 PNG" in mm_html.text
    mm_json = client.get(f"/api/personas/{pid}/export/mindmap?format=json").json()
    assert mm_json["label"] == "周叙" and len(mm_json["children"]) >= 3

    # Overall report (html & md)
    rep_md = client.get(f"/api/personas/{pid}/export/report?format=md")
    assert rep_md.status_code == 200 and "整体评测与记忆档案报告" in rep_md.text and "86 / 100" in rep_md.text
    rep_html = client.get(f"/api/personas/{pid}/export/report?format=html")
    assert rep_html.status_code == 200 and "整体报告" in rep_html.text and "记忆库完整内容" in rep_html.text
    for marker in ('id="truth"', 'id="timeline"', 'id="inspector"', '<script id="report-data" type="application/json">'):
        assert marker in rep_html.text
    m_data = re.search(r'<script id="report-data" type="application/json">(.*?)</script>', rep_html.text, re.DOTALL)
    assert m_data is not None
    embedded = json.loads(m_data.group(1))
    assert embedded["name"] == "周叙"
    assert len(embedded["vault_files"]) == 3
    assert len(embedded["events"]) == 10
    assert "oblique" in embedded["probe_stats"]
    assert ("细节段落" * 600) in embedded["prompt_records"][0]["system"]

    # Existing vault-only ZIP still works
    vault_zip = client.get(f"/api/personas/{pid}/export")
    assert vault_zip.status_code == 200
    with zipfile.ZipFile(io.BytesIO(vault_zip.content)) as zf:
        assert "00-核心自我/identity.md" in zf.namelist()

    # Full ZIP archive
    full_zip = client.get(f"/api/personas/{pid}/export/full")
    assert full_zip.status_code == 200
    with zipfile.ZipFile(io.BytesIO(full_zip.content)) as zf:
        names = set(zf.namelist())
        for expected in (
            "README.md",
            "01-整体报告/report.html",
            "01-整体报告/report.md",
            "02-思维导图/mindmap.html",
            "02-思维导图/mindmap.svg",
            "02-思维导图/mindmap.md",
            "02-思维导图/mindmap.mmd",
            "04-聊天记录/chat-history.md",
            "04-聊天记录/chat-history.json",
            "05-工具与流水线调用记录/tool-calls.md",
            "05-工具与流水线调用记录/tool-calls.json",
            "06-提示词注入记录/prompt-injections.md",
            "06-提示词注入记录/prompt-injections.json",
            "07-记忆库/00-核心自我/identity.md",
            "08-原始日志/llm.jsonl",
            "08-原始日志/profile.json",
        ):
            assert expected in names


def test_gpt_image_generation_native_responses_and_svg_fallback(export_client, monkeypatch: pytest.MonkeyPatch) -> None:
    client, runs_dir = export_client
    pid = "p20261202-120000-abcd"

    # Case A: Native Responses API image_generation_call returning PNG base64
    async def fake_oauth_token(force_refresh: bool = False) -> str:
        return "oauth-tok"

    class _FakeStreamResp:
        status_code = 200
        headers = {"content-type": "text/event-stream"}

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def aiter_lines(self):
            ev = {
                "type": "response.output_item.done",
                "item": {
                    "type": "image_generation_call",
                    "status": "completed",
                    "revised_prompt": "Editorial poster of Zhou Xu",
                    "result": base64.b64encode(SAMPLE_PNG).decode("ascii"),
                },
            }
            yield f"data: {json.dumps(ev)}"
            yield "data: [DONE]"

    class _FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        def stream(self, *args, **kwargs):
            return _FakeStreamResp()

    monkeypatch.setattr(exporter, "get_valid_access_token", fake_oauth_token)
    monkeypatch.setattr(exporter.httpx, "AsyncClient", _FakeAsyncClient)

    res_a = client.post(f"/api/personas/{pid}/export/image", json={"style": "infographic", "custom_prompt": "加入高铁元素"})
    assert res_a.status_code == 200, res_a.text
    meta_a = res_a.json()
    assert meta_a["method"] == "gpt_responses_image_generation"
    assert meta_a["filename"] == "poster.png"

    file_a = client.get(f"/api/personas/{pid}/export/image/file")
    assert file_a.status_code == 200 and file_a.headers["content-type"] == "image/png"
    assert file_a.content == SAMPLE_PNG

    rep_a = client.get(f"/api/personas/{pid}/export/report?format=html")
    assert "data:image/png;base64," in rep_a.text

    full_a = client.get(f"/api/personas/{pid}/export/full")
    with zipfile.ZipFile(io.BytesIO(full_a.content)) as zf:
        assert "03-GPT生成图片/poster.png" in zf.namelist()

    # Case B: Consumer OAuth rejects image_generation tool -> falls back to GPT-authored SVG + sanitization
    class _DeniedStreamResp:
        status_code = 403
        headers = {"content-type": "application/json"}

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def aread(self):
            return b'{"error":{"code":"subscription_sharing_unsupported_capability"}}'

    class _DeniedAsyncClient(_FakeAsyncClient):
        def stream(self, *args, **kwargs):
            return _DeniedStreamResp()

    async def fake_call_llm(provider, system_prompt, messages, **kwargs):
        dirty_svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1080 1440" width="1080" height="1440" onload="alert(1)">'
            "<script>alert(1)</script>"
            '<rect width="1080" height="1440" fill="#f6f8f5"/>'
            '<text x="60" y="120" font-size="36">周叙</text>'
            "</svg>"
        )
        return SimpleNamespace(content=f"```svg\n{dirty_svg}\n```", model="gpt-6.2-sol", reasoning="", usage=None)

    monkeypatch.setattr(exporter.httpx, "AsyncClient", _DeniedAsyncClient)
    monkeypatch.setattr(exporter, "call_llm", fake_call_llm)

    res_b = client.post(f"/api/personas/{pid}/export/image", json={"style": "portrait"})
    assert res_b.status_code == 200, res_b.text
    meta_b = res_b.json()
    assert meta_b["method"] == "gpt_svg_poster"
    assert meta_b["filename"] == "poster.svg"
    assert "回退" in meta_b["native_image_note"]

    file_b = client.get(f"/api/personas/{pid}/export/image/file")
    assert file_b.status_code == 200 and file_b.headers["content-type"].startswith("image/svg+xml")
    assert "<script" not in file_b.text and "onload" not in file_b.text
    ET.fromstring(file_b.text)

    rep_b = client.get(f"/api/personas/{pid}/export/report?format=html")
    assert rep_b.status_code == 200
    m_poster = re.search(r'<template id="tpl-poster">(.*?)</template>', rep_b.text, re.DOTALL)
    assert m_poster is not None and "<svg" in m_poster.group(1)
    assert "<script" not in m_poster.group(1) and "onload" not in m_poster.group(1)

    full_b = client.get(f"/api/personas/{pid}/export/full")
    with zipfile.ZipFile(io.BytesIO(full_b.content)) as zf:
        names = set(zf.namelist())
        assert "03-GPT生成图片/poster.svg" in names
        assert "03-GPT生成图片/poster.png" not in names

    # Reset journey cleans up exports/
    assert (runs_dir / "personas" / pid / "exports" / "poster.svg").exists()
    assert client.post(f"/api/journeys/{pid}/reset").status_code == 200
    assert not (runs_dir / "personas" / pid / "exports").exists()


def test_run_export_and_auth_enforcement(export_client, monkeypatch: pytest.MonkeyPatch) -> None:
    client, runs_dir = export_client
    rid = "20261202-120000-aa11"
    rdir = runs_dir / rid
    rdir.mkdir(parents=True)
    (rdir / "meta.json").write_text(json.dumps({"id": rid, "eval": "proposal-dedup", "title": "去重测试", "status": "finished"}), encoding="utf-8")
    (rdir / "events.jsonl").write_text(
        "\n".join(
            [
                json.dumps({"type": "run_start", "total": 1}),
                json.dumps({"type": "case_start", "case": "c1"}),
                json.dumps({"type": "api_call", "case": "c1", "method": "POST", "path": "/api/chat", "status": 200, "request": {"m": 1}, "response": {"reply": "ok"}}),
                json.dumps({"type": "llm_call", "case": "c1", "stage": "extract", "model": "gpt-6.2-sol", "system": "S", "messages": [{"role": "user", "content": "hi"}], "response": "R", "seconds": 1.0, "tokens": {"input": 10, "output": 5}}),
                json.dumps({"type": "case_end", "case": "c1", "passed": True, "checks": {"retain": True}}),
                json.dumps({"type": "run_end", "report": "# 评测总结\n全部通过"}),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (rdir / "stdout.log").write_text("done\n", encoding="utf-8")

    rz = client.get(f"/api/runs/{rid}/export")
    assert rz.status_code == 200
    with zipfile.ZipFile(io.BytesIO(rz.content)) as zf:
        assert {"meta.json", "report.md", "tool-calls.md", "prompt-injections.md", "prompt-injections.json", "events.jsonl", "stdout.log"} <= set(zf.namelist())

    # Auth enforcement
    monkeypatch.setenv("EVAL_CONSOLE_AUTH", "main")
    pid = "p20261202-120000-abcd"
    for path in (
        f"/api/personas/{pid}/export/summary",
        f"/api/personas/{pid}/export/full",
        f"/api/personas/{pid}/export/mindmap",
        f"/api/personas/{pid}/export/report",
        f"/api/runs/{rid}/export",
    ):
        assert client.get(path).status_code == 401
    assert client.post(f"/api/personas/{pid}/export/image", json={"style": "infographic"}).status_code == 401


def test_report_html_script_escaping_and_non_journey_persona(export_client) -> None:
    client, runs_dir = export_client

    # Non-journey persona (only persona.json + seed/ + advisor_state.db, no journey/ dir)
    pid2 = "p20261202-130000-beef"
    pdir2 = runs_dir / "personas" / pid2
    (pdir2 / "seed" / "00-核心自我").mkdir(parents=True)
    (pdir2 / "seed" / "00-核心自我" / "identity.md").write_text(
        "---\ntitle: 身份\nprivacy: private\n---\n\n内容含 </script> 和 <tag> 测试。\n",
        encoding="utf-8",
    )
    (pdir2 / "persona.json").write_text(
        json.dumps({"id": pid2, "name": "林清</script>", "summary": "普通沙盒人物 <test>", "created_at": "2026-12-02T13:00:00"}, ensure_ascii=False),
        encoding="utf-8",
    )
    (pdir2 / "sandbox").mkdir(parents=True)
    conn = sqlite3.connect(pdir2 / "sandbox" / "advisor_state.db")
    conn.executescript(
        """
        CREATE TABLE sessions (id TEXT PRIMARY KEY, title TEXT, mode TEXT, provider_id TEXT, created_at TEXT, updated_at TEXT);
        CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, role TEXT, content TEXT, reasoning TEXT, model TEXT, provider_name TEXT, references_json TEXT, created_at TEXT, attachments_json TEXT, usage_json TEXT, reply_to_message_id INTEGER);
        """
    )
    conn.execute("INSERT INTO sessions VALUES ('s1', '日常聊聊', 'chat', 'sandbox', '2026-12-02 13:00:00', '2026-12-02 13:01:00')")
    conn.execute(
        "INSERT INTO messages (session_id, role, content, reasoning, model, provider_name, references_json, created_at, attachments_json, usage_json, reply_to_message_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        ("s1", "user", "测试 </script><script>alert(1)</script> 转义", "", "gpt-6.2-sol", "沙盒", "[]", "2026-12-02 13:00:10", "[]", "{}", None),
    )
    conn.commit()
    conn.close()

    resp = client.get(f"/api/personas/{pid2}/export/report?format=html")
    assert resp.status_code == 200
    assert "</script><script>alert(1)" not in resp.text
    m_data = re.search(r'<script id="report-data" type="application/json">(.*?)</script>', resp.text, re.DOTALL)
    assert m_data is not None
    parsed = json.loads(m_data.group(1))
    assert parsed["is_journey"] is False
    assert parsed["name"] == "林清</script>"
    assert parsed["sqlite_sessions"][0]["messages"][0]["content"] == "测试 </script><script>alert(1)</script> 转义"
