"""Comprehensive export, mind-map, GPT image generation, and report suite for the Eval Console.

Reads persona directories (both Onboarding Journey personas and regular Persona Lab
personas) as well as eval run directories, and produces:
1. Full chat history (Markdown + JSON)
2. Conversation tool & pipeline call records (Markdown + JSON)
3. Prompt injection audit logs (Markdown + JSON)
4. Mind maps (interactive HTML, vector SVG, Markdown outline, Mermaid .mmd, JSON tree)
5. GPT-generated visual posters (native Images API / ChatGPT OAuth Responses
   image_generation tool / GPT-authored sanitized SVG poster fallback)
6. Comprehensive offline overall report (interactive HTML + Markdown)
7. Complete ZIP archives for both personas and eval runs
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import difflib
import html
import io
import json
import os
import re
import sqlite3
import zipfile
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

import httpx

from app.chatgpt_oauth import ChatGPTOAuthError, get_oauth_store_path, get_valid_access_token
from app.config import ProviderPreset
from app.memory_store import CATEGORY_ORDER, parse_markdown_doc
from app.providers import ProviderError, call_llm

APP_ROOT = Path(__file__).resolve().parents[2]
REPORT_TEMPLATE_PATH = Path(__file__).resolve().parent / "report_template.html"
_REPORT_PLACEHOLDER_RE = re.compile(r"__(?:TITLE|REPORT_DATA_JSON|MINDMAP_SVG|POSTER_HTML)__")

AREAS: dict[str, str] = {
    "identity": "身份与当下阶段",
    "values": "价值观",
    "boundaries": "红线底线",
    "patterns": "情绪与决策模式",
    "goals": "目标与课题",
    "relationships": "重要关系",
    "experiences": "经历事件",
    "decisions": "正在权衡的决定",
    "feelings": "身体感受与情绪信号",
    "preferences": "习惯与偏好",
}

VERDICT_LABELS: dict[str, str] = {
    "captured": "已记住",
    "partial": "记了一部分",
    "distorted": "记错了",
    "missing": "没记下",
    "pending": "待评审",
    "hidden": "未透露",
}

VERDICT_COLORS: dict[str, str] = {
    "captured": "#257455",
    "partial": "#c37c16",
    "distorted": "#af52de",
    "missing": "#ff3b30",
    "pending": "#007aff",
    "hidden": "#8e8e93",
}

PROBE_STYLES: dict[str, str] = {
    "long": "量大",
    "repeat": "重复",
    "oblique": "隐晦",
    "feeling": "说感觉",
}

STAGE_LABELS: dict[str, str] = {
    "chat": "对话回复",
    "extract": "提炼提案",
    "dedup": "去重判定",
    "jev": "JEV 分类",
    "simulate": "模拟用户",
    "judge": "评审",
    "plan": "设计压测",
    "report": "总评",
    "profile": "生成档案",
    "generate": "生成人物",
}

ISSUE_LABELS: dict[str, str] = {
    "hallucination": "编造",
    "wrong_place": "放错位置",
    "duplicate": "重复建档",
    "privacy": "隐私",
    "attribution": "张冠李戴",
    "broken_link": "失效双链",
    "regression": "记忆回退",
    "other": "其他",
}

IMAGE_STYLES: dict[str, dict[str, str]] = {
    "infographic": {
        "label": "评测信息图海报",
        "prompt": (
            "Design a refined editorial infographic poster summarizing this personal growth advisor "
            "memory evaluation persona: include persona identity, key life themes, memory vault "
            "structure, and recall evaluation highlights with clean Chinese typography and warm "
            "pine-green & cream visual hierarchy."
        ),
    },
    "portrait": {
        "label": "人物与记忆意象画",
        "prompt": (
            "Create an evocative warm editorial illustration depicting this persona's inner world, "
            "daily life atmosphere, pivotal decision crossroads, and cherished emotional memories "
            "in a cohesive modern book-cover illustration style with subtle pine-green and amber tones."
        ),
    },
    "mindmap_art": {
        "label": "艺术视觉思维导图",
        "prompt": (
            "Create a clean, artistic visual mind-map poster radiating from the persona's core "
            "identity at the center into branches for values, relationships, life events, decisions, "
            "and emotional patterns, using crisp Chinese labels, botanical pine-green accents, and "
            "off-white paper texture."
        ),
    },
}

_FM_CORE_HEADER_RE = re.compile(r"^### \[\[([^\]]+)\]\](?:（([^）]*)）)?\s*$", re.MULTILINE)
_MODE_BLOCK_RE = re.compile(r"【当前激活模式：([^】]+)】")
_SLOT_BLOCK_RE = re.compile(r"(【当前核心自我档案体检[\s\S]*?)(?=\n---|\Z)")
_HEADING_RE = re.compile(r"^#{1,3}\s+(.+?)\s*$", re.MULTILINE)
_PRIVATE_RE = re.compile(r"<private>.*?</private>", re.DOTALL | re.IGNORECASE)

SVG_POSTER_SYSTEM_PROMPT = """你是资深数据可视化与平面海报设计师。请根据用户提供的「个人成长决策顾问」人物记忆与评测数据，直接输出一张精美、信息丰富、排版考究的独立矢量 SVG 海报（尺寸固定 viewBox="0 0 1080 1440" width="1080" height="1440"）。

硬性要求：
1. 只输出完整的 `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1080 1440" width="1080" height="1440">...</svg>` 代码，不要输出解释文字或 markdown 之外的多余内容。
2. 严禁包含 `<script>`、`<foreignObject>`、`<iframe>`、任何 `on*=` 事件属性或外部 `http(s)://` 链接。
3. 视觉风格：温暖米白纸感底色（#f7f8f5）、松针绿主色（#257455 / #1b4d39）、柔绿卡片（#e6f6ee）、琥珀/蓝/紫点缀，使用 `<defs>` 渐变、柔和阴影/圆角卡片、环形进度/柱状图/时间线或意象插画元素。
4. 确保所有中文文本都转义特殊 XML 字符（`&amp;`、`&lt;`、`&gt;`），文字不要溢出卡片边界，行距充裕，层次清晰。"""


# ---------- low-level helpers ----------


def _load_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    out: list[dict[str, Any]] = []
    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            s = line.strip()
            if not s:
                continue
            try:
                obj = json.loads(s)
            except ValueError:
                continue
            if isinstance(obj, dict):
                out.append(obj)
    except OSError:
        return []
    return out


def _fmt_ts(ts: Any) -> str:
    if ts is None or ts == "":
        return "—"
    if isinstance(ts, (int, float)):
        try:
            return datetime.fromtimestamp(float(ts)).strftime("%Y-%m-%d %H:%M:%S")
        except (OSError, OverflowError, ValueError):
            return str(ts)
    s = str(ts).strip()
    return s.replace("T", " ")[:19] if s else "—"


def _clip(text: Any, limit: int = 160) -> str:
    s = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(s) <= limit:
        return s
    return s[:limit] + "…"


def _safe_filename(name: str, fallback: str = "persona") -> str:
    clean = re.sub(r'[\\/:*?"<>|\s]+', "-", str(name or "").strip()).strip("-.")
    return clean[:48] or fallback


def _fence(text: str, lang: str = "") -> str:
    body = str(text or "")
    tick = "```"
    while tick in body:
        tick += "`"
    return f"{tick}{lang}\n{body}\n{tick}"


def _unified_diff(before: str | None, after: str | None, path: str) -> str:
    a = (before or "").splitlines()
    b = (after or "").splitlines()
    lines = list(difflib.unified_diff(a, b, fromfile=f"a/{path}", tofile=f"b/{path}", lineterm="", n=3))
    return "\n".join(lines) if lines else "（内容无文本差异）"


def _read_vault_files(vault_dir: Path) -> dict[str, dict[str, Any]]:
    if not vault_dir.is_dir():
        return {}
    out: dict[str, dict[str, Any]] = {}
    root_resolved = vault_dir.resolve()
    for p in sorted(vault_dir.rglob("*.md")):
        if p.is_symlink() or not p.is_file():
            continue
        rel = p.relative_to(vault_dir).as_posix()
        if any(part.startswith(".") for part in rel.split("/")):
            continue
        if root_resolved not in p.resolve().parents:
            continue
        raw = p.read_text(encoding="utf-8", errors="replace")
        fm, body = parse_markdown_doc(raw)
        title = str(fm.get("title") or p.stem).strip()
        privacy = str(fm.get("privacy") or "private").strip()
        importance = fm.get("importance")
        try:
            imp_num = int(importance) if importance is not None else 5
        except (TypeError, ValueError):
            imp_num = 5
        headings = [m.group(1).strip() for m in _HEADING_RE.finditer(body)][:10]
        clean_body = _PRIVATE_RE.sub("[私密段落]", body)
        snippet = re.sub(r"\s+", " ", clean_body).strip()[:160]
        out[rel] = {
            "path": rel,
            "top_dir": rel.split("/", 1)[0] if "/" in rel else "根目录",
            "title": title,
            "privacy": privacy,
            "importance": imp_num,
            "type": str(fm.get("type") or "").strip(),
            "event_time": str(fm.get("event_time") or "").strip(),
            "recorded_at": str(fm.get("recorded_at") or "").strip(),
            "headings": headings,
            "snippet": snippet,
            "chars": len(raw),
            "raw": raw,
            "body": body,
        }
    return out


def _read_sandbox_db(db_path: Path) -> dict[str, Any]:
    empty: dict[str, Any] = {"sessions": [], "messages": [], "proposals_log": [], "graph_edges": [], "doc_index": []}
    if not db_path.is_file():
        return empty
    conn: sqlite3.Connection | None = None
    try:
        conn = sqlite3.connect(f"file:{db_path.resolve()}?mode=ro", uri=True, timeout=5.0)
        conn.row_factory = sqlite3.Row
        tables = {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        sessions: list[dict[str, Any]] = []
        if "sessions" in tables:
            for row in conn.execute("SELECT * FROM sessions ORDER BY created_at ASC, id ASC").fetchall():
                sessions.append(dict(row))

        messages: list[dict[str, Any]] = []
        if "messages" in tables:
            for row in conn.execute("SELECT * FROM messages ORDER BY id ASC").fetchall():
                item = dict(row)
                for src_key, dst_key, default in (
                    ("references_json", "references", []),
                    ("usage_json", "usage", {}),
                    ("attachments_json", "attachments", []),
                ):
                    raw_val = item.get(src_key)
                    try:
                        item[dst_key] = json.loads(raw_val) if raw_val else default
                    except (TypeError, ValueError):
                        item[dst_key] = default
                messages.append(item)

        proposals_log: list[dict[str, Any]] = []
        if "proposals_log" in tables:
            for row in conn.execute("SELECT * FROM proposals_log ORDER BY id ASC").fetchall():
                item = dict(row)
                for src_key, dst_key, default in (
                    ("proposals_json", "proposals", []),
                    ("committed_paths_json", "committed_paths", []),
                ):
                    raw_val = item.get(src_key)
                    try:
                        item[dst_key] = json.loads(raw_val) if raw_val else default
                    except (TypeError, ValueError):
                        item[dst_key] = default
                proposals_log.append(item)

        graph_edges: list[dict[str, Any]] = []
        if "graph_edges" in tables:
            for row in conn.execute(
                "SELECT src_path, dst_key, dst_path, relation_type, weight FROM graph_edges ORDER BY id ASC"
            ).fetchall():
                graph_edges.append(dict(row))

        doc_index: list[dict[str, Any]] = []
        if "doc_index" in tables:
            for row in conn.execute(
                "SELECT rel_path, title, category, category_label, privacy, importance, event_time, recorded_at "
                "FROM doc_index ORDER BY rel_path ASC"
            ).fetchall():
                doc_index.append(dict(row))

        return {
            "sessions": sessions,
            "messages": messages,
            "proposals_log": proposals_log,
            "graph_edges": graph_edges,
            "doc_index": doc_index,
        }
    except sqlite3.Error:
        return empty
    finally:
        if conn is not None:
            with contextlib.suppress(sqlite3.Error):
                conn.close()


# ---------- image metadata helpers ----------


def exports_dir(persona_dir: Path) -> Path:
    return persona_dir / "exports"


def load_generated_image_meta(persona_dir: Path) -> dict[str, Any] | None:
    edir = exports_dir(persona_dir)
    meta = _load_json(edir / "generated_image.json", None)
    if not isinstance(meta, dict):
        return None
    filename = str(meta.get("filename") or "").strip()
    if not filename or "/" in filename or "\\" in filename or ".." in filename:
        return None
    target = edir / filename
    if not target.is_file():
        return None
    return {**meta, "exists": True, "size_bytes": target.stat().st_size}


def get_generated_image_file(persona_dir: Path) -> tuple[Path, str, str] | None:
    meta = load_generated_image_meta(persona_dir)
    if not meta:
        return None
    filename = str(meta["filename"])
    target = exports_dir(persona_dir) / filename
    if not target.is_file():
        return None
    media_type = "image/svg+xml" if filename.lower().endswith(".svg") else "image/png"
    return target, media_type, filename


# ---------- bundle loader ----------


def load_persona_bundle(persona_dir: Path) -> dict[str, Any]:
    """Load everything known about a persona (journey + sandbox + vault + logs + report)."""
    persona = _load_json(persona_dir / "persona.json", {})
    if not isinstance(persona, dict):
        persona = {}
    scripts_raw = _load_json(persona_dir / "scripts.json", {})
    scripts = scripts_raw.get("scripts", []) if isinstance(scripts_raw, dict) else []

    seed_files = _read_vault_files(persona_dir / "seed")
    sandbox_vault_dir = persona_dir / "sandbox" / "vault"
    has_sandbox_vault = sandbox_vault_dir.is_dir()
    current_files = _read_vault_files(sandbox_vault_dir) if has_sandbox_vault else dict(seed_files)

    vault_files: list[dict[str, Any]] = []
    for path in sorted(set(seed_files) | set(current_files)):
        s = seed_files.get(path)
        c = current_files.get(path)
        if s is None and c is not None:
            status = "created"
            item = dict(c)
        elif c is None and s is not None:
            status = "removed"
            item = dict(s)
        else:
            assert s is not None and c is not None
            status = "same" if s["raw"] == c["raw"] else "modified"
            item = dict(c)
        item["status"] = status
        item["seed_raw"] = s["raw"] if s else None
        item["current_raw"] = c["raw"] if c else None
        vault_files.append(item)

    is_journey = (persona_dir / "journey").is_dir() or persona.get("lab") == "journey"
    profile = _load_json(persona_dir / "journey" / "profile.json", {}) if is_journey else {}
    state = _load_json(persona_dir / "journey" / "state.json", {}) if is_journey else {}
    journey_events = _load_jsonl(persona_dir / "journey" / "events.jsonl") if is_journey else []
    llm_calls = _load_jsonl(persona_dir / "sandbox" / "llm.jsonl")
    db_data = _read_sandbox_db(persona_dir / "sandbox" / "advisor_state.db")
    generated_image = load_generated_image_meta(persona_dir)

    name = str((profile or {}).get("name") or persona.get("name") or persona_dir.name)
    summary = str((profile or {}).get("summary") or persona.get("summary") or "")
    voice = str((profile or {}).get("voice") or "")

    # Stats computation
    facts = (profile or {}).get("facts") or []
    state_facts = (state or {}).get("facts") or {}
    fact_counts = {k: 0 for k in VERDICT_LABELS}
    area_stats: dict[str, dict[str, Any]] = {}
    for f in facts:
        area = f.get("area") or "other"
        a = area_stats.setdefault(area, {"label": AREAS.get(area, area), "total": 0, "disclosed": 0, **{k: 0 for k in VERDICT_LABELS}})
        a["total"] += 1
        st = state_facts.get(f.get("id"))
        if not st:
            verdict = "hidden"
        else:
            a["disclosed"] += 1
            v = st.get("verdict")
            verdict = v if v in ("captured", "partial", "distorted", "missing") else "pending"
        fact_counts[verdict] += 1
        a[verdict] += 1

    disclosed = len(facts) - fact_counts["hidden"]
    capture_rate = round(fact_counts["captured"] / disclosed, 4) if disclosed > 0 else None

    probes = (state or {}).get("probes") or []
    done_probes = [p for p in probes if p.get("done")]
    probe_stats: dict[str, dict[str, Any]] = {}
    for style_key, style_label in PROBE_STYLES.items():
        group = [p for p in done_probes if p.get("style") == style_key]
        rec = [p["metrics"]["recall"] for p in group if (p.get("metrics") or {}).get("recall") is not None]
        pre = [p["metrics"]["precision"] for p in group if (p.get("metrics") or {}).get("precision") is not None]
        probe_stats[style_key] = {
            "label": style_label,
            "done": len(group),
            "recall": round(sum(rec) / len(rec), 3) if rec else None,
            "precision": round(sum(pre) / len(pre), 3) if pre else None,
            "retrieval_score": round(sum((p.get("judge") or {}).get("retrieval_score", 0) for p in group) / len(group), 1)
            if group
            else None,
            "reply_score": round(sum((p.get("judge") or {}).get("reply_score", 0) for p in group) / len(group), 1)
            if group
            else None,
            "hallucinations": sum(1 for p in group if (p.get("judge") or {}).get("hallucination")),
        }

    stage_stats: dict[str, dict[str, Any]] = {}
    total_tin = 0
    total_tout = 0
    total_sec = 0.0
    for c in llm_calls:
        st_name = str(c.get("stage") or "unknown")
        tok = c.get("tokens") or {}
        tin = int(tok.get("input") or 0)
        tout = int(tok.get("output") or 0)
        sec = float(c.get("seconds") or 0.0)
        total_tin += tin
        total_tout += tout
        total_sec += sec
        bucket = stage_stats.setdefault(
            st_name,
            {"stage": st_name, "label": STAGE_LABELS.get(st_name, st_name), "calls": 0, "input_tokens": 0, "output_tokens": 0, "seconds": 0.0, "errors": 0},
        )
        bucket["calls"] += 1
        bucket["input_tokens"] += tin
        bucket["output_tokens"] += tout
        bucket["seconds"] = round(bucket["seconds"] + sec, 2)
        if c.get("error"):
            bucket["errors"] += 1

    bundle: dict[str, Any] = {
        "pid": persona_dir.name,
        "persona_dir": str(persona_dir),
        "exported_at": datetime.now().isoformat(timespec="seconds"),
        "is_journey": is_journey,
        "name": name,
        "summary": summary,
        "voice": voice,
        "persona": persona,
        "scripts": scripts,
        "profile": profile if isinstance(profile, dict) else {},
        "state": state if isinstance(state, dict) else {},
        "journey_events": journey_events,
        "llm_calls": llm_calls,
        "db": db_data,
        "vault_files": vault_files,
        "generated_image": generated_image,
        "area_stats": area_stats,
        "probe_stats": probe_stats,
        "stage_stats": stage_stats,
        "report": (state or {}).get("report") if isinstance(state, dict) else None,
        "stats": {
            "steps": int((state or {}).get("step") or 0),
            "facts_total": len(facts),
            "facts_disclosed": disclosed,
            "facts_captured": fact_counts["captured"],
            "facts_partial": fact_counts["partial"],
            "facts_distorted": fact_counts["distorted"],
            "facts_missing": fact_counts["missing"],
            "facts_pending": fact_counts["pending"],
            "facts_hidden": fact_counts["hidden"],
            "capture_rate": capture_rate,
            "probes_total": len(probes),
            "probes_done": len(done_probes),
            "vault_total": len([f for f in vault_files if f["status"] != "removed"]),
            "vault_changed": len([f for f in vault_files if f["status"] != "same"]),
            "sessions": len(db_data["sessions"]),
            "db_messages": len(db_data["messages"]),
            "proposals_batches": len(db_data["proposals_log"]),
            "graph_edges": len(db_data["graph_edges"]),
            "llm_calls": len(llm_calls),
            "input_tokens": total_tin,
            "output_tokens": total_tout,
            "llm_seconds": round(total_sec, 1),
            "has_report": bool((state or {}).get("report")),
            "has_image": bool(generated_image),
            "scripts": len(scripts),
        },
    }
    return bundle


def build_summary(bundle: dict[str, Any]) -> dict[str, Any]:
    return {
        "pid": bundle["pid"],
        "name": bundle["name"],
        "summary": bundle["summary"],
        "is_journey": bundle["is_journey"],
        "stats": bundle["stats"],
        "generated_image": bundle["generated_image"],
        "image_styles": [{"id": k, "label": v["label"]} for k, v in IMAGE_STYLES.items()],
        "report_overview": {
            "overall": (bundle["report"] or {}).get("overall"),
            "verdict": (bundle["report"] or {}).get("verdict"),
            "write_score": ((bundle["report"] or {}).get("write") or {}).get("score"),
            "recall_score": ((bundle["report"] or {}).get("recall") or {}).get("score"),
        }
        if bundle["report"]
        else None,
    }


# ---------- 1. Chat history export ----------


def build_chat_history_data(bundle: dict[str, Any]) -> dict[str, Any]:
    events = bundle["journey_events"]
    onboarding_turns: list[dict[str, Any]] = []
    probe_conversations: list[dict[str, Any]] = []

    for ev in events:
        et = ev.get("type")
        if et == "user":
            onboarding_turns.append(
                {
                    "step": ev.get("step"),
                    "role": "user",
                    "time": _fmt_ts(ev.get("t")),
                    "t": ev.get("t"),
                    "manual": bool(ev.get("manual")),
                    "fact_ids": ev.get("fact_ids") or [],
                    "intent": ev.get("intent") or "",
                    "content": ev.get("text") or "",
                }
            )
        elif et == "advisor":
            onboarding_turns.append(
                {
                    "step": ev.get("step"),
                    "role": "assistant",
                    "time": _fmt_ts(ev.get("t")),
                    "t": ev.get("t"),
                    "session_id": ev.get("session_id") or "",
                    "seconds": ev.get("seconds"),
                    "references": ev.get("references") or [],
                    "content": ev.get("text") or "",
                }
            )
        elif et == "probe":
            probe_conversations.append(
                {
                    "probe_id": ev.get("id"),
                    "style": ev.get("style"),
                    "style_label": PROBE_STYLES.get(str(ev.get("style") or ""), str(ev.get("style") or "")),
                    "why": ev.get("why") or "",
                    "time": _fmt_ts(ev.get("t")),
                    "target_fact_ids": ev.get("target_fact_ids") or [],
                    "expected_paths": ev.get("expected") or [],
                    "retrieved_paths": ev.get("retrieved") or [],
                    "hits": ev.get("hits") or [],
                    "metrics": ev.get("metrics") or {},
                    "judge": ev.get("judge") or {},
                    "turns": ev.get("turns") or [],
                }
            )

    db_msgs_by_session: dict[str, list[dict[str, Any]]] = {}
    for m in bundle["db"]["messages"]:
        db_msgs_by_session.setdefault(str(m.get("session_id") or ""), []).append(m)

    sqlite_sessions = []
    for s in bundle["db"]["sessions"]:
        sid = str(s.get("id") or "")
        msgs = db_msgs_by_session.get(sid, [])
        sqlite_sessions.append(
            {
                "session_id": sid,
                "title": s.get("title") or "未命名会话",
                "mode": s.get("mode") or "chat",
                "provider_id": s.get("provider_id") or "",
                "created_at": _fmt_ts(s.get("created_at")),
                "updated_at": _fmt_ts(s.get("updated_at")),
                "messages": [
                    {
                        "id": m.get("id"),
                        "role": m.get("role"),
                        "time": _fmt_ts(m.get("created_at")),
                        "model": m.get("model") or "",
                        "content": m.get("content") or "",
                        "reasoning": m.get("reasoning") or "",
                        "references": m.get("references") or [],
                        "usage": m.get("usage") or {},
                    }
                    for m in msgs
                ],
            }
        )

    return {
        "pid": bundle["pid"],
        "name": bundle["name"],
        "exported_at": bundle["exported_at"],
        "is_journey": bundle["is_journey"],
        "onboarding_turns": onboarding_turns,
        "probe_conversations": probe_conversations,
        "sqlite_sessions": sqlite_sessions,
    }


def build_chat_history_md(bundle: dict[str, Any]) -> str:
    data = build_chat_history_data(bundle)
    lines = [
        f"# {bundle['name']} · 完整聊天记录",
        "",
        f"- **人物 ID**：`{bundle['pid']}`",
        f"- **简介**：{bundle['summary'] or '—'}",
        f"- **导出时间**：{bundle['exported_at']}",
        f"- **建档对话轮次**：{len(data['onboarding_turns'])} 条",
        f"- **召回压测会话**：{len(data['probe_conversations'])} 组",
        f"- **沙盒数据库会话**：{len(data['sqlite_sessions'])} 个",
        "",
    ]

    if data["onboarding_turns"]:
        lines += ["## 一、建档访谈对话（Onboarding Interview）", ""]
        for turn in data["onboarding_turns"]:
            step = turn.get("step")
            if turn["role"] == "user":
                tag = "手动插话" if turn.get("manual") else "模拟用户"
                lines.append(f"### 第 {step} 步 · {bundle['name']}（{tag}） `{turn['time']}`")
                if turn.get("fact_ids"):
                    lines.append(f"- **本步透露事实**：`{', '.join(turn['fact_ids'])}`")
                if turn.get("intent"):
                    lines.append(f"- **意图**：{turn['intent']}")
                lines += ["", turn["content"], ""]
            else:
                sec = f" · 耗时 {turn['seconds']}s" if turn.get("seconds") is not None else ""
                lines.append(f"### 第 {step} 步 · 成长顾问回复 `{turn['time']}`{sec}")
                refs = turn.get("references") or []
                if refs:
                    ref_str = "、".join(f"`{r.get('path')}`（{r.get('source', '')}）" for r in refs)
                    lines.append(f"- **引用记忆（{len(refs)}）**：{ref_str}")
                lines += ["", turn["content"], ""]

    if data["probe_conversations"]:
        lines += ["## 二、召回压测对话（Recall Stress Tests）", ""]
        for p in data["probe_conversations"]:
            m = p["metrics"]
            jd = p["judge"]
            lines += [
                f"### 压测 `{p['probe_id']}` · {p['style_label']} `{p['time']}`",
                f"- **考察目标**：{p['why'] or '—'}",
                f"- **预期召回**：{', '.join(f'`{x}`' for x in p['expected_paths']) or '（仅核心自我）'}",
                f"- **实际召回**：{', '.join(f'`{x}`' for x in p['retrieved_paths']) or '（无非核心召回）'}",
                f"- **指标**：召回率 `{m.get('recall')}` · 精确率 `{m.get('precision')}` · 首个命中排名 `{m.get('first_rank')}` · 检索 `{jd.get('retrieval_score')}/10` · 回复 `{jd.get('reply_score')}/10`",
                "",
            ]
            for idx, tn in enumerate(p["turns"], 1):
                lines += [f"#### 第 {idx} 轮 · 用户消息", "", tn.get("text") or "", ""]
                t_refs = tn.get("references") or []
                lines.append(f"#### 第 {idx} 轮 · 顾问回复")
                if t_refs:
                    ref_paths = "、".join(f"`{r.get('path')}`" for r in t_refs)
                    lines.append(f"- **引用**：{ref_paths}")
                lines += ["", tn.get("reply") or "", ""]
            if jd.get("comment"):
                lines.append(f"> **评审评语**：{jd['comment']}")
                lines.append("")

    if data["sqlite_sessions"]:
        lines += ["## 三、沙盒数据库完整会话档案（SQLite `sessions` + `messages`）", ""]
        for s in data["sqlite_sessions"]:
            lines += [
                f"### 会话 `{s['session_id']}` · {s['title']}（模式：`{s['mode']}`）",
                f"- 创建：{s['created_at']} · 更新：{s['updated_at']} · 消息数：{len(s['messages'])}",
                "",
            ]
            for msg in s["messages"]:
                role_lbl = "用户" if msg["role"] == "user" else "成长顾问"
                model_lbl = f" · `{msg['model']}`" if msg.get("model") else ""
                lines.append(f"#### [#{msg['id']}] {role_lbl}{model_lbl} `{msg['time']}`")
                if msg.get("references"):
                    refs = msg.get("references") or []
                    ref_paths = "、".join(f"`{r.get('path')}`" for r in refs)
                    lines.append(f"- **检索引用**：{ref_paths}")
                if msg.get("usage"):
                    lines.append(f"- **Token 用量**：`{json.dumps(msg['usage'], ensure_ascii=False)}`")
                if msg.get("reasoning"):
                    lines += ["", "<details><summary>思考过程（Reasoning）</summary>", "", _fence(msg["reasoning"]), "", "</details>"]
                lines += ["", msg.get("content") or "", ""]
    elif not data["onboarding_turns"] and not data["probe_conversations"]:
        lines.append("（当前还没有沙盒聊天记录。）")

    return "\n".join(lines).rstrip() + "\n"


# ---------- 2. Tool & pipeline calls export ----------


def build_tool_calls_data(bundle: dict[str, Any]) -> dict[str, Any]:
    timeline: list[dict[str, Any]] = []
    events = bundle["journey_events"]

    for idx, ev in enumerate(events):
        et = ev.get("type")
        t_val = ev.get("t") or 0
        if et == "advisor":
            refs = ev.get("references") or []
            timeline.append(
                {
                    "seq": len(timeline) + 1,
                    "source": "journey",
                    "t": t_val,
                    "time": _fmt_ts(t_val),
                    "tool": "memory_retrieval_and_chat",
                    "step": ev.get("step"),
                    "summary": f"第 {ev.get('step')} 步记忆检索与回复（核心 {sum(1 for r in refs if r.get('source') == '核心自我')} · 召回 {sum(1 for r in refs if r.get('source') != '核心自我')}）",
                    "details": {
                        "session_id": ev.get("session_id"),
                        "seconds": ev.get("seconds"),
                        "fallback": ev.get("fallback"),
                        "references": refs,
                    },
                }
            )
        elif et == "proposals":
            items = ev.get("items") or []
            timeline.append(
                {
                    "seq": len(timeline) + 1,
                    "source": "journey",
                    "t": t_val,
                    "time": _fmt_ts(t_val),
                    "tool": "extract_proposals_dedup_jev",
                    "step": ev.get("step"),
                    "summary": f"第 {ev.get('step')} 步提炼 {len(items)} 条记忆提案（默认采纳 {sum(1 for p in items if p.get('chosen'))} 条）",
                    "details": {
                        "checkpoint": ev.get("checkpoint"),
                        "dedup": ev.get("dedup"),
                        "jev": ev.get("jev"),
                        "items": items,
                    },
                }
            )
        elif et == "write":
            files = ev.get("files") or []
            enriched_files = []
            for f in files:
                enriched_files.append(
                    {
                        "path": f.get("path"),
                        "status": f.get("status"),
                        "diff": _unified_diff(f.get("before"), f.get("after"), str(f.get("path") or "")),
                        "before": f.get("before"),
                        "after": f.get("after"),
                    }
                )
            timeline.append(
                {
                    "seq": len(timeline) + 1,
                    "source": "journey",
                    "t": t_val,
                    "time": _fmt_ts(t_val),
                    "tool": "vault_commit",
                    "step": ev.get("step"),
                    "summary": f"第 {ev.get('step')} 步写入记忆库（变更 {len(files)} 个文件）",
                    "details": {"files": enriched_files},
                }
            )
        elif et == "judge":
            timeline.append(
                {
                    "seq": len(timeline) + 1,
                    "source": "journey",
                    "t": t_val,
                    "time": _fmt_ts(t_val),
                    "tool": "judge_write",
                    "step": ev.get("step"),
                    "summary": f"第 {ev.get('step')} 步写入评审 {ev.get('score')}/10（核对 {len(ev.get('facts') or [])} 条事实，问题 {len(ev.get('issues') or [])} 个）",
                    "details": {
                        "score": ev.get("score"),
                        "facts": ev.get("facts") or [],
                        "issues": ev.get("issues") or [],
                        "comment": ev.get("comment") or "",
                        "suggestion": ev.get("suggestion") or "",
                    },
                }
            )
        elif et == "probe_plan":
            probes = ev.get("probes") or []
            timeline.append(
                {
                    "seq": len(timeline) + 1,
                    "source": "journey",
                    "t": t_val,
                    "time": _fmt_ts(t_val),
                    "tool": "plan_recall_probes",
                    "step": None,
                    "summary": f"设计 {len(probes)} 条召回压测探针",
                    "details": {"probes": probes},
                }
            )
        elif et == "probe":
            timeline.append(
                {
                    "seq": len(timeline) + 1,
                    "source": "journey",
                    "t": t_val,
                    "time": _fmt_ts(t_val),
                    "tool": "run_recall_probe",
                    "step": None,
                    "summary": f"执行压测 {ev.get('id')}（{PROBE_STYLES.get(str(ev.get('style') or ''), '')}）：召回 {(ev.get('metrics') or {}).get('recall')} · 精确 {(ev.get('metrics') or {}).get('precision')}",
                    "details": {
                        "id": ev.get("id"),
                        "style": ev.get("style"),
                        "expected": ev.get("expected") or [],
                        "retrieved": ev.get("retrieved") or [],
                        "hits": ev.get("hits") or [],
                        "metrics": ev.get("metrics") or {},
                        "judge": ev.get("judge") or {},
                        "per_turn": ev.get("per_turn") or [],
                    },
                }
            )

    # Also include SQLite retrieval & proposals_log records (important for free-chat sandbox personas)
    db_retrievals = []
    for m in bundle["db"]["messages"]:
        if m.get("role") == "assistant" and (m.get("references") or []):
            db_retrievals.append(
                {
                    "message_id": m.get("id"),
                    "session_id": m.get("session_id"),
                    "time": _fmt_ts(m.get("created_at")),
                    "model": m.get("model") or "",
                    "references": m.get("references") or [],
                }
            )

    db_proposals = [
        {
            "id": p.get("id"),
            "session_id": p.get("session_id"),
            "status": p.get("status"),
            "created_at": _fmt_ts(p.get("created_at")),
            "committed_paths": p.get("committed_paths") or [],
            "proposals": p.get("proposals") or [],
        }
        for p in bundle["db"]["proposals_log"]
    ]

    llm_ledger = [
        {
            "seq": i + 1,
            "t": c.get("t"),
            "time": _fmt_ts(c.get("t")),
            "stage": c.get("stage") or "unknown",
            "stage_label": STAGE_LABELS.get(str(c.get("stage") or ""), str(c.get("stage") or "")),
            "model": c.get("model") or "",
            "params": c.get("params") or {},
            "seconds": c.get("seconds"),
            "tokens": c.get("tokens") or {},
            "error": c.get("error"),
            "response_preview": _clip(c.get("error") or c.get("response") or "", 220),
        }
        for i, c in enumerate(bundle["llm_calls"])
    ]

    return {
        "pid": bundle["pid"],
        "name": bundle["name"],
        "exported_at": bundle["exported_at"],
        "pipeline_timeline": timeline,
        "db_retrievals": db_retrievals,
        "db_proposals_log": db_proposals,
        "llm_call_ledger": llm_ledger,
        "graph_edges": bundle["db"]["graph_edges"],
    }


def build_tool_calls_md(bundle: dict[str, Any]) -> str:
    data = build_tool_calls_data(bundle)
    lines = [
        f"# {bundle['name']} · 对话工具与流水线调用记录",
        "",
        f"- **人物 ID**：`{bundle['pid']}`",
        f"- **导出时间**：{bundle['exported_at']}",
        f"- **流水线事件**：{len(data['pipeline_timeline'])} 条",
        f"- **数据库检索记录**：{len(data['db_retrievals'])} 条",
        f"- **数据库提案日志**：{len(data['db_proposals_log'])} 批",
        f"- **底层模型调用**：{len(data['llm_call_ledger'])} 次",
        "",
    ]

    if data["pipeline_timeline"]:
        lines += ["## 一、建档与压测流水线调用时间线", ""]
        for item in data["pipeline_timeline"]:
            lines += [f"### #{item['seq']} `{item['tool']}` · {item['summary']} `{item['time']}`", ""]
            det = item["details"]
            if item["tool"] == "memory_retrieval_and_chat":
                refs = det.get("references") or []
                for r in refs:
                    reasons = "、".join(str(x) for x in (r.get("reasons") or [])) or "—"
                    lines.append(f"- `[{r.get('source', '')}]` `{r.get('path')}` — {r.get('title', '')}（原因：{reasons}）")
                if not refs:
                    lines.append("- （未加载或未召回记忆）")
                lines.append("")
            elif item["tool"] == "extract_proposals_dedup_jev":
                for p in det.get("items") or []:
                    chosen_txt = "✅ 采纳" if p.get("chosen") else "⏭️ 跳过"
                    lines.append(f"- {chosen_txt} `{p.get('action')}` `{p.get('path')}` — **{p.get('title', '')}**（重要度 {p.get('importance', '—')} / {p.get('privacy', '—')}）")
                    if p.get("summary"):
                        lines.append(f"  - 摘要：{p['summary']}")
                    if p.get("dedup"):
                        lines.append(f"  - 去重判定：`{p['dedup'].get('action')}` → `{p['dedup'].get('target') or '—'}`（{p['dedup'].get('reason') or ''}）")
                    if p.get("jev"):
                        lines.append(f"  - JEV 分类：`{p['jev'].get('label')}`（折叠={p['jev'].get('folded')} · {p['jev'].get('reason') or ''}）")
                if not det.get("items"):
                    lines.append("- （本步未生成任何提案）")
                lines.append("")
            elif item["tool"] == "vault_commit":
                for f in det.get("files") or []:
                    lines += [f"#### `{f.get('status')}` `{f.get('path')}`", "", _fence(f.get("diff") or "", "diff"), ""]
                if not det.get("files"):
                    lines += ["- （本步无记忆库文件改动）", ""]
            elif item["tool"] == "judge_write":
                lines.append(f"- **评分**：`{det.get('score')}/10`")
                if det.get("comment"):
                    lines.append(f"- **评语**：{det['comment']}")
                if det.get("suggestion"):
                    lines.append(f"- **改进建议**：{det['suggestion']}")
                for fv in det.get("facts") or []:
                    lines.append(f"- `{fv.get('id')}` → `{fv.get('verdict')}`（{', '.join(fv.get('where') or []) or '无文件'}）：{fv.get('note', '')}")
                for iss in det.get("issues") or []:
                    lines.append(f"- ⚠️ 问题 `[{iss.get('type')}]` `{iss.get('path')}`：{iss.get('note', '')}")
                lines.append("")
            else:
                lines += [_fence(json.dumps(det, ensure_ascii=False, indent=2), "json"), ""]

    if data["db_retrievals"] or data["db_proposals_log"]:
        lines += ["## 二、沙盒数据库检索与提案持久化记录（SQLite）", ""]
        for r in data["db_retrievals"]:
            lines.append(f"- **消息 #{r['message_id']}**（会话 `{r['session_id']}` · `{r['time']}` · `{r['model']}`）")
            for ref in r["references"]:
                reasons = "、".join(str(x) for x in (ref.get("reasons") or [])) or "—"
                lines.append(f"  - `[{ref.get('source', '')}]` `{ref.get('path')}`（{reasons}）")
        for p in data["db_proposals_log"]:
            lines.append(f"- **提案批 #{p['id']}**（会话 `{p['session_id']}` · 状态 `{p['status']}` · `{p['created_at']}` · 提交文件：{', '.join(f'`{x}`' for x in p['committed_paths']) or '无'}）")
            for prop in p["proposals"]:
                lines.append(f"  - `{prop.get('action')}` `{prop.get('path')}` — {prop.get('title', '')}")
        lines.append("")

    lines += ["## 三、模型 API 调用台账（`llm.jsonl`）", ""]
    if data["llm_call_ledger"]:
        lines += [
            "| # | 时间 | 阶段 | 模型 | 耗时 | 输入 tok | 输出 tok | 状态 | 返回摘要 |",
            "| ---: | :--- | :--- | :--- | ---: | ---: | ---: | :--- | :--- |",
        ]
        for c in data["llm_call_ledger"]:
            st = "❌ 出错" if c["error"] else "✅ 成功"
            sec = f"{c['seconds']}s" if c["seconds"] is not None else "—"
            tin = c["tokens"].get("input", 0)
            tout = c["tokens"].get("output", 0)
            prev = c["response_preview"].replace("|", "\\|")
            lines.append(f"| {c['seq']} | {c['time']} | {c['stage_label']} (`{c['stage']}`) | `{c['model']}` | {sec} | {tin} | {tout} | {st} | {prev} |")
    else:
        lines.append("（暂无底层模型调用记录。）")

    return "\n".join(lines).rstrip() + "\n"


# ---------- 3. Prompt injection audit export ----------


def _parse_prompt_injection(call: dict[str, Any], seq: int) -> dict[str, Any]:
    system_text = str(call.get("system") or "")
    messages = call.get("messages") or []
    response = str(call.get("response") or "")
    reasoning = str(call.get("reasoning") or "")
    stage = str(call.get("stage") or "unknown")

    mode_m = _MODE_BLOCK_RE.search(system_text)
    active_mode = mode_m.group(1).strip() if mode_m else ""
    slot_m = _SLOT_BLOCK_RE.search(system_text)
    slot_guidance = slot_m.group(1).strip() if slot_m else ""

    core_marker = "## 一、我的核心自我档案"
    ret_marker = "## 二、本次按相关性与显著性召回的历史记忆"
    core_idx = system_text.find(core_marker)
    ret_idx = system_text.find(ret_marker)

    if core_idx >= 0 and ret_idx > core_idx:
        protocol_and_mode = system_text[:core_idx].strip()
        core_section = system_text[core_idx:ret_idx].strip()
        retrieved_section = system_text[ret_idx:].strip()
    elif core_idx >= 0:
        protocol_and_mode = system_text[:core_idx].strip()
        core_section = system_text[core_idx:].strip()
        retrieved_section = ""
    elif ret_idx >= 0:
        protocol_and_mode = system_text[:ret_idx].strip()
        core_section = ""
        retrieved_section = system_text[ret_idx:].strip()
    else:
        protocol_and_mode = system_text
        core_section = ""
        retrieved_section = ""

    injected_core_files = [
        {"path": m.group(1).strip(), "meta": (m.group(2) or "").strip()}
        for m in _FM_CORE_HEADER_RE.finditer(core_section)
    ]
    injected_retrieved_files = [
        {"path": m.group(1).strip(), "meta": (m.group(2) or "").strip()}
        for m in _FM_CORE_HEADER_RE.finditer(retrieved_section)
    ]

    msg_chars = sum(len(str(m.get("content") or "")) for m in messages if isinstance(m, dict))
    return {
        "seq": seq,
        "t": call.get("t"),
        "time": _fmt_ts(call.get("t")),
        "stage": stage,
        "stage_label": STAGE_LABELS.get(stage, stage),
        "model": call.get("model") or "",
        "params": call.get("params") or {},
        "seconds": call.get("seconds"),
        "tokens": call.get("tokens") or {},
        "error": call.get("error"),
        "active_mode": active_mode,
        "has_slot_guidance": bool(slot_guidance),
        "slot_guidance": slot_guidance,
        "injected_core_files": injected_core_files,
        "injected_retrieved_files": injected_retrieved_files,
        "counts": {
            "system_chars": len(system_text),
            "protocol_and_mode_chars": len(protocol_and_mode),
            "core_section_chars": len(core_section),
            "retrieved_section_chars": len(retrieved_section),
            "messages_count": len(messages),
            "messages_chars": msg_chars,
            "reasoning_chars": len(reasoning),
            "response_chars": len(response),
        },
        "system": system_text,
        "messages": messages,
        "reasoning": reasoning,
        "response": response,
    }


def build_prompt_injections_data(bundle: dict[str, Any]) -> dict[str, Any]:
    records = [_parse_prompt_injection(c, i + 1) for i, c in enumerate(bundle["llm_calls"])]
    return {
        "pid": bundle["pid"],
        "name": bundle["name"],
        "exported_at": bundle["exported_at"],
        "total_calls": len(records),
        "records": records,
    }


def build_prompt_injections_md(bundle: dict[str, Any]) -> str:
    data = build_prompt_injections_data(bundle)
    lines = [
        f"# {bundle['name']} · 提示词注入完整记录",
        "",
        f"- **人物 ID**：`{bundle['pid']}`",
        f"- **导出时间**：{bundle['exported_at']}",
        f"- **模型调用总次数**：{data['total_calls']} 次（以下保留每次调用的**完整未截断**系统提示词、注入记忆块、消息上下文、推理过程与返回内容）",
        "",
    ]
    if not data["records"]:
        lines.append("（当前暂无模型调用与提示词注入记录。）")
        return "\n".join(lines) + "\n"

    lines += [
        "## 总览索引",
        "",
        "| # | 时间 | 阶段 | 模型 | System 字数 | 核心记忆注入 | 召回记忆注入 | 消息条数 | Token (入/出) |",
        "| ---: | :--- | :--- | :--- | ---: | ---: | ---: | ---: | :--- |",
    ]
    for r in data["records"]:
        tok = r["tokens"]
        lines.append(
            f"| {r['seq']} | {r['time']} | {r['stage_label']} | `{r['model']}` | "
            f"{r['counts']['system_chars']} | {len(r['injected_core_files'])} | "
            f"{len(r['injected_retrieved_files'])} | {r['counts']['messages_count']} | "
            f"{tok.get('input', 0)} / {tok.get('output', 0)} |"
        )
    lines.append("")

    for r in data["records"]:
        lines += [
            f"---",
            f"## 调用 #{r['seq']} · {r['stage_label']} (`{r['stage']}`) · `{r['time']}`",
            "",
            f"- **模型**：`{r['model']}` · **参数**：`{json.dumps(r['params'], ensure_ascii=False)}` · **耗时**：`{r['seconds']}s` · **Tokens**：入 `{r['tokens'].get('input', 0)}` / 出 `{r['tokens'].get('output', 0)}`",
        ]
        if r["active_mode"]:
            lines.append(f"- **激活模式**：{r['active_mode']}")
        if r["injected_core_files"]:
            core_paths = "、".join(f"`{x['path']}`" for x in r["injected_core_files"])
            lines.append(f"- **注入核心自我（{len(r['injected_core_files'])}）**：{core_paths}")
        if r["injected_retrieved_files"]:
            lines.append(
                "- **注入召回记忆（{n}）**：{items}".format(
                    n=len(r["injected_retrieved_files"]),
                    items="、".join(
                        f"`{x['path']}`" + (f"（{x['meta']}）" if x["meta"] else "")
                        for x in r["injected_retrieved_files"]
                    ),
                )
            )
        if r["error"]:
            lines.append(f"- **错误**：`{r['error']}`")
        lines += [
            "",
            f"### 1. 完整 System Prompt（{r['counts']['system_chars']} 字）",
            "",
            _fence(r["system"], "markdown"),
            "",
            f"### 2. 输入 Messages（{len(r['messages'])} 条，共 {r['counts']['messages_chars']} 字）",
            "",
        ]
        for midx, msg in enumerate(r["messages"], 1):
            role = msg.get("role", "user") if isinstance(msg, dict) else "unknown"
            content = msg.get("content", "") if isinstance(msg, dict) else str(msg)
            lines += [f"#### Message #{midx} `[{role}]`", "", _fence(str(content), "text"), ""]
        if r["reasoning"]:
            lines += [f"### 3. 推理过程 Reasoning（{r['counts']['reasoning_chars']} 字）", "", _fence(r["reasoning"], "text"), ""]
        lines += [
            f"### {'4' if r['reasoning'] else '3'}. 模型返回 Response（{r['counts']['response_chars']} 字）",
            "",
            _fence(r["error"] or r["response"], "text"),
            "",
        ]

    return "\n".join(lines).rstrip() + "\n"


# ---------- 4. Mind map builders ----------


def build_mindmap_tree(bundle: dict[str, Any]) -> dict[str, Any]:
    root: dict[str, Any] = {
        "id": "root",
        "label": bundle["name"],
        "badge": "核心人物",
        "color": "#257455",
        "meta": bundle["summary"],
        "children": [],
    }

    # Branch 1: Vault memory structure
    cat_labels = dict(CATEGORY_ORDER)
    cat_order = [c[0] for c in CATEGORY_ORDER]
    by_top: dict[str, list[dict[str, Any]]] = {}
    for f in bundle["vault_files"]:
        if f["status"] == "removed":
            continue
        by_top.setdefault(f["top_dir"], []).append(f)

    vault_children = []
    sorted_tops = sorted(by_top.keys(), key=lambda d: (cat_order.index(d) if d in cat_order else 999, d))
    for top in sorted_tops:
        files = by_top[top]
        file_nodes = []
        for f in files[:16]:
            leafs = [{"id": f"h:{f['path']}:{i}", "label": h, "color": "#257455", "children": []} for i, h in enumerate(f["headings"][:4])]
            status_tag = {"created": "新建", "modified": "已改"}.get(f["status"], "")
            file_nodes.append(
                {
                    "id": f"file:{f['path']}",
                    "label": f["title"],
                    "badge": status_tag or (f"重要度 {f['importance']}" if f.get("importance") else ""),
                    "color": "#257455",
                    "meta": f["path"],
                    "children": leafs,
                }
            )
        vault_children.append(
            {
                "id": f"dir:{top}",
                "label": cat_labels.get(top, top),
                "badge": f"{len(files)} 篇",
                "color": "#257455",
                "children": file_nodes,
            }
        )
    if vault_children:
        root["children"].append(
            {
                "id": "branch:vault",
                "label": "记忆库结构",
                "badge": f"{bundle['stats']['vault_total']} 篇",
                "color": "#257455",
                "children": vault_children,
            }
        )

    # Branch 2: Truth Profile & Coverage (Journey)
    facts = (bundle["profile"] or {}).get("facts") or []
    if facts:
        state_facts = (bundle["state"] or {}).get("facts") or {}
        area_nodes = []
        for area_key, area_label in AREAS.items():
            afacts = [f for f in facts if f.get("area") == area_key]
            if not afacts:
                continue
            ast = bundle["area_stats"].get(area_key, {})
            fact_nodes = []
            for f in afacts:
                st = state_facts.get(f["id"])
                verdict = (st.get("verdict") if st else None) or ("pending" if st else "hidden")
                if verdict not in VERDICT_LABELS:
                    verdict = "pending" if st else "hidden"
                fact_nodes.append(
                    {
                        "id": f"fact:{f['id']}",
                        "label": f"{f['id']} { _clip(f['text'], 34) }",
                        "badge": VERDICT_LABELS[verdict],
                        "color": VERDICT_COLORS[verdict],
                        "meta": f["text"],
                        "children": [],
                    }
                )
            area_nodes.append(
                {
                    "id": f"area:{area_key}",
                    "label": area_label,
                    "badge": f"{ast.get('captured', 0)}/{len(afacts)} 记住",
                    "color": "#007aff",
                    "children": fact_nodes,
                }
            )
        root["children"].append(
            {
                "id": "branch:truth",
                "label": "真相档案与记忆覆盖",
                "badge": f"{bundle['stats']['facts_captured']}/{bundle['stats']['facts_total']}",
                "color": "#007aff",
                "children": area_nodes,
            }
        )

    # Branch 3: Probes & Report
    probes = (bundle["state"] or {}).get("probes") or []
    rep = bundle["report"]
    if probes or rep:
        eval_children = []
        if rep:
            eval_children.append(
                {
                    "id": "rep:score",
                    "label": f"总评 {rep.get('overall', '—')} 分",
                    "badge": f"写入 {((rep.get('write') or {}).get('score', '—'))} · 召回 {((rep.get('recall') or {}).get('score', '—'))}",
                    "color": "#af52de",
                    "children": [
                        {"id": f"rec:{i}", "label": _clip(r.get("advice"), 38), "badge": r.get("area", ""), "color": "#af52de", "children": []}
                        for i, r in enumerate((rep.get("recommendations") or [])[:5])
                    ],
                }
            )
        if any(p.get("done") for p in probes):
            style_nodes = []
            for sk, sl in PROBE_STYLES.items():
                ps = bundle["probe_stats"].get(sk) or {}
                if not ps.get("done"):
                    continue
                rec_pct = f"{round(ps['recall'] * 100)}%" if ps.get("recall") is not None else "—"
                pre_pct = f"{round(ps['precision'] * 100)}%" if ps.get("precision") is not None else "—"
                style_nodes.append(
                    {
                        "id": f"probe:{sk}",
                        "label": f"{sl}（{ps['done']}条）",
                        "badge": f"召回 {rec_pct} · 精确 {pre_pct}",
                        "color": "#c37c16",
                        "children": [],
                    }
                )
            if style_nodes:
                eval_children.append(
                    {
                        "id": "rep:probes",
                        "label": "召回压测表现",
                        "badge": f"{bundle['stats']['probes_done']} 条",
                        "color": "#c37c16",
                        "children": style_nodes,
                    }
                )
        if eval_children:
            root["children"].append(
                {
                    "id": "branch:eval",
                    "label": "评测与总评诊断",
                    "badge": f"{rep.get('overall')} 分" if rep else f"{len(probes)} 条压测",
                    "color": "#af52de",
                    "children": eval_children,
                }
            )

    # Branch 4: Graph Edges (if present)
    edges = bundle["db"]["graph_edges"]
    if edges:
        by_src: dict[str, list[dict[str, Any]]] = {}
        for e in edges:
            by_src.setdefault(str(e.get("src_path") or ""), []).append(e)
        edge_nodes = []
        for src, elist in list(by_src.items())[:10]:
            edge_nodes.append(
                {
                    "id": f"edge:{src}",
                    "label": Path(src).stem,
                    "badge": f"{len(elist)} 关联",
                    "color": "#c37c16",
                    "children": [
                        {
                            "id": f"e:{src}:{i}",
                            "label": f"→ {Path(str(e.get('dst_path') or e.get('dst_key') or '')).stem}",
                            "badge": str(e.get("relation_type") or "link"),
                            "color": "#c37c16",
                            "children": [],
                        }
                        for i, e in enumerate(elist[:5])
                    ],
                }
            )
        root["children"].append(
            {
                "id": "branch:graph",
                "label": "记忆关联图谱",
                "badge": f"{len(edges)} 条边",
                "color": "#c37c16",
                "children": edge_nodes,
            }
        )

    # Branch 5: Scripts (for regular Persona Lab personas)
    if bundle["scripts"]:
        root["children"].append(
            {
                "id": "branch:scripts",
                "label": "测试剧本",
                "badge": f"{len(bundle['scripts'])} 个",
                "color": "#007aff",
                "children": [
                    {
                        "id": f"scr:{s.get('id')}",
                        "label": str(s.get("title") or s.get("id")),
                        "badge": str(s.get("type") or ""),
                        "color": "#007aff",
                        "children": [],
                    }
                    for s in bundle["scripts"]
                ],
            }
        )

    return root


def _mmd_clean(text: str, max_len: int = 40) -> str:
    s = re.sub(r"[\r\n\t]+", " ", str(text or ""))
    s = re.sub(r'[()\[\]{}"`<>]', " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    if len(s) > max_len:
        s = s[:max_len] + "…"
    return s or "节点"


def build_mindmap_mmd(bundle: dict[str, Any]) -> str:
    tree = build_mindmap_tree(bundle)
    lines = ["mindmap", f"  root(({_mmd_clean(tree['label'], 24)}))"]

    def walk(node: dict[str, Any], depth: int) -> None:
        indent = "  " * depth
        lbl = _mmd_clean(node["label"], 34)
        badge = _mmd_clean(node.get("badge") or "", 18)
        full = f"{lbl} · {badge}" if node.get("badge") else lbl
        lines.append(f"{indent}{full}")
        for ch in node.get("children") or []:
            walk(ch, depth + 1)

    for child in tree.get("children") or []:
        walk(child, 2)
    return "\n".join(lines) + "\n"


def build_mindmap_md(bundle: dict[str, Any]) -> str:
    tree = build_mindmap_tree(bundle)
    lines = [
        f"# {bundle['name']} · 记忆与评测思维导图",
        "",
        f"> 可直接导入 XMind / MindNode / Obsidian Markmap，或使用下方 Mermaid 代码渲染。",
        "",
        "## 大纲结构",
        "",
        f"- **{tree['label']}**" + (f"（{tree['meta']}）" if tree.get("meta") else ""),
    ]

    def walk(node: dict[str, Any], depth: int) -> None:
        indent = "  " * depth
        badge = f" `{node['badge']}`" if node.get("badge") else ""
        lines.append(f"{indent}- {node['label']}{badge}")
        for ch in node.get("children") or []:
            walk(ch, depth + 1)

    for child in tree.get("children") or []:
        walk(child, 1)

    lines += ["", "## Mermaid 思维导图源码", "", _fence(build_mindmap_mmd(bundle).strip(), "mermaid"), ""]
    return "\n".join(lines)


def _display_units(text: str) -> float:
    units = 0.0
    for ch in text:
        units += 1.9 if ord(ch) > 127 else 1.0
    return units


def build_mindmap_svg(bundle: dict[str, Any]) -> str:
    """Render a crisp, balanced horizontal tree SVG mind map in pure Python."""
    tree = build_mindmap_tree(bundle)
    branches = tree.get("children") or []
    if not branches:
        branches = [{"id": "empty", "label": "暂无记忆与档案节点", "badge": "", "color": "#257455", "children": []}]

    # Prune deep leaves if huge so SVG stays readable and uncluttered
    def compact(node: dict[str, Any], depth: int) -> dict[str, Any]:
        ch = node.get("children") or []
        if depth >= 3:
            ch = []
        elif depth == 2 and len(ch) > 6:
            kept = [compact(x, depth + 1) for x in ch[:5]]
            kept.append({"id": node["id"] + ":more", "label": f"… 另有 {len(ch) - 5} 项", "badge": "", "color": node.get("color", "#257455"), "children": []})
            ch = kept
        else:
            ch = [compact(x, depth + 1) for x in ch[:12]]
        return {**node, "children": ch}

    # Split top-level branches into right and left halves for balanced radial layout
    right_branches = [compact(b, 1) for i, b in enumerate(branches) if i % 2 == 0]
    left_branches = [compact(b, 1) for i, b in enumerate(branches) if i % 2 == 1]

    ROW_H = 34
    PAD_X = 28
    COL_GAP = 56

    def node_box(node: dict[str, Any], depth: int) -> tuple[str, float]:
        lbl = str(node.get("label") or "")
        badge = str(node.get("badge") or "")
        text = f"{lbl} · {badge}" if badge else lbl
        max_chars = 24 if depth == 0 else 28
        if len(text) > max_chars:
            text = text[: max_chars - 1] + "…"
        font_px = 16 if depth == 0 else 13.5 if depth == 1 else 12
        w = max(84.0, min(290.0, _display_units(text) * (font_px * 0.56) + 26))
        return text, w

    def subtree_units(node: dict[str, Any]) -> int:
        ch = node.get("children") or []
        if not ch:
            return 1
        return sum(subtree_units(c) for c in ch)

    def layout_side(side_branches: list[dict[str, Any]], direction: int, root_cx: float, root_cy: float, root_w: float) -> tuple[list[dict[str, Any]], list[tuple[float, float, float, float, str]], float, float]:
        placed_nodes: list[dict[str, Any]] = []
        edges: list[tuple[float, float, float, float, str]] = []
        if not side_branches:
            return placed_nodes, edges, 0.0, 0.0

        total_u = sum(subtree_units(b) for b in side_branches) + max(0, len(side_branches) - 1) * 0.6
        total_h = total_u * ROW_H
        cur_y = root_cy - total_h / 2.0

        min_x = root_cx
        max_x = root_cx

        def walk(node: dict[str, Any], depth: int, parent_edge_x: float, parent_y: float, x_cursor: float, top_y: float, color: str) -> float:
            nonlocal min_x, max_x
            u = subtree_units(node)
            h = u * ROW_H
            cy = top_y + h / 2.0
            text, w = node_box(node, depth)
            c = node.get("color") or color

            if direction > 0:
                nx = x_cursor
                edge_in_x = nx
                edge_out_x = nx + w
            else:
                nx = x_cursor - w
                edge_in_x = nx + w
                edge_out_x = nx

            min_x = min(min_x, nx)
            max_x = max(max_x, nx + w)

            placed_nodes.append(
                {
                    "x": nx,
                    "y": cy - 13,
                    "w": w,
                    "h": 26 if depth > 1 else 30,
                    "cy": cy,
                    "text": text,
                    "color": c,
                    "depth": depth,
                }
            )
            edges.append((parent_edge_x, parent_y, edge_in_x, cy, c))

            child_y = top_y
            for ch in node.get("children") or []:
                cu = subtree_units(ch)
                walk(ch, depth + 1, edge_out_x, cy, edge_out_x + direction * COL_GAP, child_y, c)
                child_y += cu * ROW_H
            return h

        root_edge_x = root_cx + (root_w / 2.0) * direction
        x_start = root_edge_x + direction * (COL_GAP + 10)
        for idx, b in enumerate(side_branches):
            h = walk(b, 1, root_edge_x, root_cy, x_start, cur_y, b.get("color") or "#257455")
            cur_y += h + (0.6 * ROW_H if idx < len(side_branches) - 1 else 0)

        return placed_nodes, edges, min_x, max_x

    root_text, root_w = node_box(tree, 0)
    root_w = max(140.0, root_w + 18)
    root_h = 44.0

    r_nodes, r_edges, _, r_max_x = layout_side(right_branches, 1, 0.0, 0.0, root_w)
    l_nodes, l_edges, l_min_x, _ = layout_side(left_branches, -1, 0.0, 0.0, root_w)

    all_nodes = r_nodes + l_nodes
    all_edges = r_edges + l_edges

    min_y = min([n["y"] for n in all_nodes] + [-root_h / 2.0]) - 54
    max_y = max([n["y"] + n["h"] for n in all_nodes] + [root_h / 2.0]) + 40
    min_x = min(l_min_x, -root_w / 2.0) - PAD_X
    max_x = max(r_max_x, root_w / 2.0) + PAD_X

    width = max(720.0, round(max_x - min_x, 1))
    height = max(360.0, round(max_y - min_y, 1))
    ox = -min_x
    oy = -min_y

    svg_parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" height="{height}" role="img" aria-label="{html.escape(bundle["name"])} 思维导图">',
        "<defs><style>"
        "text{font-family:-apple-system,BlinkMacSystemFont,'PingFang SC','Microsoft YaHei',sans-serif;}"
        "</style></defs>",
        f'<rect x="0" y="0" width="{width}" height="{height}" rx="18" fill="#fbfcfc"/>',
        f'<text x="24" y="30" font-size="14" font-weight="700" fill="#1b3e2f">{html.escape(bundle["name"])} · 记忆与评测思维导图</text>',
        f'<text x="24" y="48" font-size="11" fill="#6b7280">{html.escape(_clip(bundle["summary"], 72))}</text>',
    ]

    for x1, y1, x2, y2, col in all_edges:
        sx1, sy1 = round(x1 + ox, 1), round(y1 + oy, 1)
        sx2, sy2 = round(x2 + ox, 1), round(y2 + oy, 1)
        cx = round((sx1 + sx2) / 2.0, 1)
        svg_parts.append(
            f'<path d="M{sx1},{sy1} C{cx},{sy1} {cx},{sy2} {sx2},{sy2}" fill="none" stroke="{html.escape(col)}" stroke-opacity="0.45" stroke-width="1.8"/>'
        )

    for n in all_nodes:
        nx = round(n["x"] + ox, 1)
        ny = round(n["y"] + oy, 1)
        nw = round(n["w"], 1)
        nh = round(n["h"], 1)
        col = html.escape(n["color"])
        fill = col if n["depth"] == 1 else "#ffffff"
        stroke = col if n["depth"] == 1 else "#d6ded9"
        tcol = "#ffffff" if n["depth"] == 1 else "#1f2937"
        fw = "600" if n["depth"] == 1 else "500"
        fs = "12.5" if n["depth"] == 1 else "11.5"
        svg_parts.append(f'<rect x="{nx}" y="{ny}" width="{nw}" height="{nh}" rx="10" fill="{fill}" stroke="{stroke}" stroke-width="1.2"/>')
        if n["depth"] > 1:
            svg_parts.append(f'<circle cx="{nx + 11}" cy="{ny + nh / 2}" r="3.5" fill="{col}"/>')
            tx = nx + 20
        else:
            tx = nx + 12
        ty = round(ny + nh / 2 + 4, 1)
        svg_parts.append(f'<text x="{tx}" y="{ty}" font-size="{fs}" font-weight="{fw}" fill="{tcol}">{html.escape(n["text"])}</text>')

    # Root node on top
    rx = round(-root_w / 2.0 + ox, 1)
    ry = round(-root_h / 2.0 + oy, 1)
    svg_parts.append(f'<rect x="{rx}" y="{ry}" width="{round(root_w, 1)}" height="{root_h}" rx="16" fill="#257455"/>')
    svg_parts.append(
        f'<text x="{round(ox, 1)}" y="{round(oy + 5, 1)}" text-anchor="middle" font-size="15" font-weight="700" fill="#ffffff">{html.escape(root_text)}</text>'
    )
    svg_parts.append("</svg>")
    return "\n".join(svg_parts)


def build_mindmap_html(bundle: dict[str, Any]) -> str:
    tree_json = json.dumps(build_mindmap_tree(bundle), ensure_ascii=False)
    svg_raw = build_mindmap_svg(bundle)
    mmd_raw = build_mindmap_mmd(bundle)
    md_raw = build_mindmap_md(bundle)
    title = html.escape(f"{bundle['name']} · 思维导图")
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>{title}</title>
<style>
  :root {{
    color-scheme: light;
    --bg:#f4f6f4; --card:#fcfcfb; --surface-2:#f1f3f1; --ink:#0b0b0b; --muted:#85847f;
    --border:#e1e0d9; --accent:#2f9d73; --accent-soft:rgba(47,157,115,.12);
  }}
  @media (prefers-color-scheme: dark) {{
    :root {{
      color-scheme: dark;
      --bg:#121312; --card:#1a1a19; --surface-2:#222321; --ink:#f0efec; --muted:#8d8c85;
      --border:#2c2c2a; --accent:#4fc597; --accent-soft:rgba(79,197,151,.14);
    }}
  }}
  * {{ box-sizing:border-box; }}
  html, body {{ height:100%; margin:0; overflow-x:hidden; }}
  body {{ font:14px/1.5 -apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif; background:var(--bg); color:var(--ink); display:flex; flex-direction:column; height:100dvh; }}
  header {{ display:flex; flex-wrap:wrap; align-items:center; gap:6px 8px; padding:10px max(14px, env(safe-area-inset-right)) 10px max(14px, env(safe-area-inset-left)); background:var(--card); border-bottom:1px solid var(--border); flex-shrink:0; }}
  header h1 {{ margin:0; font-size:15px; font-weight:700; margin-right:4px; }}
  .seg {{ display:inline-flex; background:var(--surface-2); border-radius:9px; padding:3px; gap:2px; border:1px solid var(--border); }}
  .seg button {{ border:0; background:none; padding:4px 10px; border-radius:7px; cursor:pointer; font:inherit; font-size:12.5px; color:var(--muted); white-space:nowrap; }}
  .seg button.on {{ background:var(--card); color:var(--ink); font-weight:600; box-shadow:0 1px 3px rgba(0,0,0,.08); }}
  .btn {{ border:1px solid var(--border); background:var(--card); padding:4px 10px; border-radius:8px; cursor:pointer; font:inherit; font-size:12.5px; color:var(--ink); white-space:nowrap; }}
  .btn.pri {{ background:var(--accent); color:#fff; border-color:transparent; font-weight:600; }}
  .inp {{ border:1px solid var(--border); background:var(--surface-2); color:var(--ink); padding:4px 10px; border-radius:8px; font:inherit; font-size:12.5px; width:min(180px, 100%); min-width:120px; }}
  .spacer {{ flex:1; }}
  main {{ flex:1; min-height:0; position:relative; overflow:hidden; }}
  .pane {{ position:absolute; inset:0; overflow:auto; padding:14px; display:none; }}
  .pane.on {{ display:block; }}
  #svg-pane {{ overflow:hidden; cursor:grab; touch-action:none; background:radial-gradient(var(--border) 1px, transparent 1px) 0 0/22px 22px; }}
  #svg-pane:active {{ cursor:grabbing; }}
  #svg-stage {{ transform-origin:0 0; display:inline-block; }}
  .tree ul {{ list-style:none; margin:4px 0 4px 18px; padding-left:12px; border-left:1.5px solid var(--border); }}
  .tree li {{ margin:5px 0; }}
  .node {{ display:inline-flex; align-items:center; gap:6px; padding:5px 11px; border-radius:10px; background:var(--card); border:1px solid var(--border); cursor:pointer; max-width:100%; flex-wrap:wrap; }}
  .node .dot {{ width:8px; height:8px; border-radius:50%; flex:none; }}
  .node .bd {{ font-size:11px; padding:1px 7px; border-radius:99px; background:var(--accent-soft); color:var(--accent); font-weight:600; }}
  .node.hit {{ outline:2px solid #f59e0b; background:rgba(245,158,11,.14); }}
  pre {{ background:var(--card); border:1px solid var(--border); border-radius:12px; padding:14px; font:12.5px/1.6 ui-monospace,SFMono-Regular,Menlo,monospace; white-space:pre-wrap; word-break:break-word; color:var(--ink); }}
</style>
</head>
<body>
<header>
  <h1>{title}</h1>
  <div class="seg" id="tabs">
    <button data-t="svg" class="on">矢量导图</button>
    <button data-t="tree">交互大纲</button>
    <button data-t="mmd">Mermaid 源码</button>
    <button data-t="md">Markdown 大纲</button>
  </div>
  <input class="inp" id="q" placeholder="搜索节点关键词…">
  <button class="btn" id="z-in">放大</button>
  <button class="btn" id="z-out">缩小</button>
  <button class="btn" id="z-fit">适应</button>
  <button class="btn" id="exp-all">全部展开</button>
  <button class="btn" id="col-all">全部折叠</button>
  <span class="spacer"></span>
  <button class="btn" id="dl-svg">下载 SVG</button>
  <button class="btn pri" id="dl-png">导出 PNG</button>
</header>
<main>
  <div class="pane on" id="svg-pane"><div id="svg-stage">{svg_raw}</div></div>
  <div class="pane tree" id="tree-pane"></div>
  <div class="pane" id="mmd-pane"><pre id="mmd-pre"></pre></div>
  <div class="pane" id="md-pane"><pre id="md-pre"></pre></div>
</main>
<script>
(() => {{
  const TREE = {tree_json};
  const MMD = {json.dumps(mmd_raw, ensure_ascii=False)};
  const MD = {json.dumps(md_raw, ensure_ascii=False)};
  document.getElementById("mmd-pre").textContent = MMD;
  document.getElementById("md-pre").textContent = MD;

  const collapsed = new Set();
  let query = "";
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({{ "&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;" }}[c]));
  function renderTree() {{
    const draw = (n) => {{
      const ch = n.children || [];
      const isCol = collapsed.has(n.id);
      const hit = query && (n.label + " " + (n.badge || "") + " " + (n.meta || "")).toLowerCase().includes(query);
      return `<li><span class="node ${{hit ? "hit" : ""}}" data-id="${{esc(n.id)}}" title="${{esc(n.meta || "")}}">` +
        `<span class="dot" style="background:${{esc(n.color || "#257455")}}"></span>` +
        `<span>${{esc(n.label)}}</span>` +
        `${{n.badge ? `<span class="bd">${{esc(n.badge)}}</span>` : ""}}` +
        `${{ch.length ? `<span style="color:var(--muted);font-size:11px">${{isCol ? `▶ ${{ch.length}}` : "▾"}}</span>` : ""}}` +
        `</span>${{ch.length && !isCol ? `<ul>${{ch.map(draw).join("")}}</ul>` : ""}}</li>`;
    }};
    const host = document.getElementById("tree-pane");
    host.innerHTML = `<ul>${{draw(TREE)}}</ul>`;
    host.querySelectorAll("[data-id]").forEach((el) => el.onclick = () => {{
      const id = el.dataset.id;
      collapsed.has(id) ? collapsed.delete(id) : collapsed.add(id);
      renderTree();
    }});
  }}
  renderTree();

  document.getElementById("q").addEventListener("input", (e) => {{ query = e.target.value.trim().toLowerCase(); collapsed.clear(); renderTree(); }});
  document.getElementById("exp-all").onclick = () => {{ collapsed.clear(); renderTree(); }};
  document.getElementById("col-all").onclick = () => {{ (TREE.children || []).forEach((c) => collapsed.add(c.id)); renderTree(); }};

  // Pan & zoom for SVG pane (mouse + touch via Pointer Events)
  const pane = document.getElementById("svg-pane"), stage = document.getElementById("svg-stage");
  let scale = 1, tx = 24, ty = 24, drag = null;
  const apply = () => {{ stage.style.transform = `translate(${{tx}}px,${{ty}}px) scale(${{scale}})`; }};
  const fit = () => {{
    const svg = stage.querySelector("svg"); if (!svg) return;
    const vb = svg.viewBox.baseVal;
    const pw = Math.max(80, pane.clientWidth - 32), ph = Math.max(80, pane.clientHeight - 32);
    scale = Math.min(1.3, Math.max(0.18, Math.min(pw / (vb.width || 1000), ph / (vb.height || 600))));
    tx = Math.max(12, (pane.clientWidth - vb.width * scale) / 2);
    ty = Math.max(12, (pane.clientHeight - vb.height * scale) / 2);
    apply();
  }};
  requestAnimationFrame(fit);
  window.addEventListener("resize", fit);

  document.getElementById("tabs").addEventListener("click", (e) => {{
    const b = e.target.closest("[data-t]"); if (!b) return;
    document.querySelectorAll("#tabs button").forEach((x) => x.classList.toggle("on", x === b));
    ["svg","tree","mmd","md"].forEach((k) => document.getElementById(k + "-pane").classList.toggle("on", k === b.dataset.t));
    if (b.dataset.t === "svg") requestAnimationFrame(fit);
  }});

  document.getElementById("z-in").onclick = () => {{ scale = Math.min(3.5, scale * 1.2); apply(); }};
  document.getElementById("z-out").onclick = () => {{ scale = Math.max(0.15, scale / 1.2); apply(); }};
  document.getElementById("z-fit").onclick = fit;
  pane.addEventListener("wheel", (e) => {{ e.preventDefault(); scale = Math.min(3.5, Math.max(0.15, scale * (e.deltaY < 0 ? 1.1 : 0.9))); apply(); }}, {{ passive: false }});
  pane.addEventListener("pointerdown", (e) => {{ drag = {{ id: e.pointerId, x: e.clientX - tx, y: e.clientY - ty }}; pane.setPointerCapture?.(e.pointerId); }});
  pane.addEventListener("pointermove", (e) => {{ if (!drag || e.pointerId !== drag.id) return; tx = e.clientX - drag.x; ty = e.clientY - drag.y; apply(); }});
  const endDrag = () => {{ drag = null; }};
  pane.addEventListener("pointerup", endDrag);
  pane.addEventListener("pointercancel", endDrag);

  document.getElementById("dl-svg").onclick = () => {{
    const svg = stage.querySelector("svg"); if (!svg) return;
    const blob = new Blob([svg.outerHTML], {{ type: "image/svg+xml;charset=utf-8" }});
    const a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = "{_safe_filename(bundle['name'])}-思维导图.svg"; a.click();
  }};
  document.getElementById("dl-png").onclick = () => {{
    const svg = stage.querySelector("svg"); if (!svg) return;
    const vb = svg.viewBox.baseVal;
    const img = new Image();
    const url = URL.createObjectURL(new Blob([svg.outerHTML], {{ type: "image/svg+xml;charset=utf-8" }}));
    img.onload = () => {{
      const cv = document.createElement("canvas");
      cv.width = Math.round((vb.width || 1200) * 2); cv.height = Math.round((vb.height || 800) * 2);
      const ctx = cv.getContext("2d"); ctx.fillStyle = "#fbfcfc"; ctx.fillRect(0,0,cv.width,cv.height);
      ctx.drawImage(img, 0, 0, cv.width, cv.height);
      URL.revokeObjectURL(url);
      cv.toBlob((b) => {{ const a = document.createElement("a"); a.href = URL.createObjectURL(b); a.download = "{_safe_filename(bundle['name'])}-思维导图.png"; a.click(); }}, "image/png");
    }};
    img.src = url;
  }};
}})();
</script>
</body>
</html>
"""


# ---------- 5. GPT image generation + SVG poster fallback ----------


def _sanitize_svg(raw_svg: str) -> str:
    """Extract <svg>...</svg>, strip dangerous elements/attributes, and validate XML."""
    m = re.search(r"<svg\b[\s\S]*?</svg>", raw_svg or "", re.IGNORECASE)
    if not m:
        raise ValueError("未找到有效 SVG 根标签")
    svg = m.group(0)
    # Strip dangerous tags completely
    for tag in ("script", "foreignObject", "iframe", "object", "embed"):
        svg = re.sub(rf"<{tag}\b[^>]*>[\s\S]*?</{tag}>", "", svg, flags=re.IGNORECASE)
        svg = re.sub(rf"<{tag}\b[^>]*/?>", "", svg, flags=re.IGNORECASE)
    # Strip event handlers and javascript:/external URIs
    svg = re.sub(r"""\s+on[a-z]+\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+)""", "", svg, flags=re.IGNORECASE)
    svg = re.sub(r"""\s+(?:xlink:)?href\s*=\s*(?:"(?:javascript:|https?:|//)[^"]*"|'(?:javascript:|https?:|//)[^']*')""", "", svg, flags=re.IGNORECASE)
    root = ET.fromstring(svg)
    if not root.tag.lower().endswith("svg"):
        raise ValueError("根元素不是 svg")
    return svg


def _build_fallback_poster_svg(bundle: dict[str, Any], style: str) -> str:
    """Deterministic, guaranteed-valid 1080x1440 visual poster when GPT SVG XML fails."""
    st = bundle["stats"]
    rep = bundle["report"] or {}
    overall = rep.get("overall")
    write_s = (rep.get("write") or {}).get("score")
    recall_s = (rep.get("recall") or {}).get("score")
    verdict = rep.get("verdict") or bundle["summary"] or "个人成长记忆库与评测快照"
    style_lbl = IMAGE_STYLES.get(style, IMAGE_STYLES["infographic"])["label"]

    cards = []
    facts = (bundle["profile"] or {}).get("facts") or []
    state_facts = (bundle["state"] or {}).get("facts") or {}
    y = 480
    for f in facts[:6]:
        fv = (state_facts.get(f["id"]) or {}).get("verdict") or "hidden"
        col = VERDICT_COLORS.get(fv, "#8e8e93")
        txt = html.escape(_clip(f["text"], 46))
        lbl = html.escape(VERDICT_LABELS.get(fv, fv))
        cards.append(
            f'<rect x="72" y="{y}" width="936" height="72" rx="16" fill="#ffffff" stroke="#e2e8e4" stroke-width="1.5"/>'
            f'<circle cx="106" cy="{y + 36}" r="8" fill="{col}"/>'
            f'<text x="130" y="{y + 42}" font-size="22" font-weight="500" fill="#1b2621">{txt}</text>'
            f'<text x="980" y="{y + 42}" text-anchor="end" font-size="20" font-weight="700" fill="{col}">{lbl}</text>'
        )
        y += 88

    if not cards:
        for vf in bundle["vault_files"][:6]:
            if vf["status"] == "removed":
                continue
            txt = html.escape(_clip(f"{vf['title']} · {vf['snippet']}", 48))
            cards.append(
                f'<rect x="72" y="{y}" width="936" height="72" rx="16" fill="#ffffff" stroke="#e2e8e4" stroke-width="1.5"/>'
                f'<circle cx="106" cy="{y + 36}" r="8" fill="#257455"/>'
                f'<text x="130" y="{y + 42}" font-size="22" font-weight="500" fill="#1b2621">{txt}</text>'
            )
            y += 88

    score_text = f"{overall}" if overall is not None else f"{st['vault_total']}"
    score_sub = "综合总评分" if overall is not None else "记忆库文件"
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1080 1440" width="1080" height="1440">
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stop-color="#f6f8f5"/><stop offset="100%" stop-color="#ebf2ed"/></linearGradient>
    <linearGradient id="hero" x1="0" y1="0" x2="1" y2="1"><stop offset="0%" stop-color="#1d5b42"/><stop offset="100%" stop-color="#2e8b65"/></linearGradient>
  </defs>
  <rect width="1080" height="1440" fill="url(#bg)"/>
  <rect x="56" y="56" width="968" height="270" rx="34" fill="url(#hero)"/>
  <text x="96" y="122" font-size="22" font-weight="600" fill="#bfe8d4">DECISION ADVISOR · {html.escape(style_lbl)}</text>
  <text x="96" y="196" font-size="56" font-weight="800" fill="#ffffff">{html.escape(bundle['name'])}</text>
  <text x="96" y="252" font-size="24" fill="#e6f6ee">{html.escape(_clip(verdict, 36))}</text>
  <circle cx="910" cy="191" r="76" fill="rgba(255,255,255,0.16)" stroke="#bfe8d4" stroke-width="4"/>
  <text x="910" y="203" text-anchor="middle" font-size="52" font-weight="800" fill="#ffffff">{html.escape(score_text)}</text>
  <text x="910" y="236" text-anchor="middle" font-size="18" fill="#d9f5e6">{html.escape(score_sub)}</text>
  <rect x="56" y="352" width="228" height="96" rx="20" fill="#ffffff" stroke="#dbe5df"/><text x="80" y="392" font-size="18" fill="#6b7280">记忆文件</text><text x="80" y="430" font-size="32" font-weight="700" fill="#257455">{st['vault_total']} 篇</text>
  <rect x="302" y="352" width="228" height="96" rx="20" fill="#ffffff" stroke="#dbe5df"/><text x="326" y="392" font-size="18" fill="#6b7280">事实记住</text><text x="326" y="430" font-size="32" font-weight="700" fill="#257455">{st['facts_captured']}/{st['facts_total']}</text>
  <rect x="548" y="352" width="228" height="96" rx="20" fill="#ffffff" stroke="#dbe5df"/><text x="572" y="392" font-size="18" fill="#6b7280">写入 / 召回分</text><text x="572" y="430" font-size="32" font-weight="700" fill="#007aff">{write_s if write_s is not None else '—'} / {recall_s if recall_s is not None else '—'}</text>
  <rect x="794" y="352" width="230" height="96" rx="20" fill="#ffffff" stroke="#dbe5df"/><text x="818" y="392" font-size="18" fill="#6b7280">模型调用</text><text x="818" y="430" font-size="32" font-weight="700" fill="#af52de">{st['llm_calls']} 次</text>
  {''.join(cards)}
  <text x="540" y="1384" text-anchor="middle" font-size="20" fill="#6b7280">Decision Advisor Eval Console · {html.escape(bundle['exported_at'][:16])}</text>
</svg>"""


def _build_image_prompt(bundle: dict[str, Any], style: str, custom_prompt: str) -> tuple[str, str]:
    style_info = IMAGE_STYLES.get(style, IMAGE_STYLES["infographic"])
    st = bundle["stats"]
    rep = bundle["report"] or {}
    facts = (bundle["profile"] or {}).get("facts") or []
    vault_titles = [f"{f['title']}({f['top_dir']})" for f in bundle["vault_files"] if f["status"] != "removed"][:10]
    facts_brief = [f"{f['id']}: {f['text']}" for f in facts[:10]]
    clean_custom = re.sub(r"[\x00-\x1f\x7f]+", " ", custom_prompt or "").strip()[:500]

    context = (
        f"人物名称：{bundle['name']}\n"
        f"人物简介：{bundle['summary'] or '—'}\n"
        f"说话风格：{bundle['voice'] or '自然'}\n"
        f"统计指标：记忆文件 {st['vault_total']} 篇，建档 {st['steps']} 步，透露 {st['facts_disclosed']}/{st['facts_total']} 条事实（已记住 {st['facts_captured']}），"
        f"召回压测 {st['probes_done']} 条，模型调用 {st['llm_calls']} 次。\n"
        f"总评：{rep.get('overall', '暂无')} 分 · {rep.get('verdict', '')}\n"
        f"核心记忆条目：{'；'.join(vault_titles) or '—'}\n"
        f"代表事实：{'；'.join(facts_brief) or '—'}\n"
    )
    if clean_custom:
        context += f"用户附加要求：{clean_custom}\n"
    prompt = f"{style_info['prompt']}\n\nContext:\n{context}"
    return prompt, context


def _resolve_image_provider(persona: dict[str, Any], kind: str | None, model: str | None, base_url: str | None) -> ProviderPreset:
    params = persona.get("params") if isinstance(persona.get("params"), dict) else {}
    oauth_ok = get_oauth_store_path().exists()
    eff_kind = kind or str(params.get("kind") or ("chatgpt_oauth" if oauth_ok else "deepseek"))
    eff_model = model or str(params.get("model") or os.environ.get("EVAL_DEFAULT_MODEL") or ("gpt-6.2-sol" if eff_kind == "chatgpt_oauth" else "deepseek-v4-pro"))
    eff_base = base_url or str(params.get("base_url") or os.environ.get("EVAL_DEFAULT_BASE_URL") or ("https://api.openai.com/v1" if eff_kind == "chatgpt_oauth" else "https://api.deepseek.com/v1"))
    api_key = os.environ.get("EVAL_API_KEY", "").strip()
    if eff_kind == "chatgpt_oauth":
        eff_base = "https://api.openai.com/v1"
        api_key = ""
    return ProviderPreset(id="eval-image", name="Eval Image", kind=eff_kind, base_url=eff_base, api_key=api_key, model=eff_model)


async def _try_openai_images_api(
    base_url: str, api_key: str, prompt: str, progress: Callable[..., None],
) -> tuple[bytes, str, str]:
    clean_base = base_url.strip().rstrip("/") or "https://api.openai.com/v1"
    if not clean_base.endswith("/v1"):
        clean_base = f"{clean_base}/v1"
    url = f"{clean_base}/images/generations"
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    prompt = prompt[:3900]

    async with httpx.AsyncClient(timeout=180.0) as client:
        used_model = "gpt-image-1"
        progress("images", model=used_model, prompt=prompt)
        resp = await client.post(
            url,
            headers=headers,
            json={"model": used_model, "prompt": prompt, "size": "1024x1536", "quality": "medium"},
        )
        if resp.status_code in (400, 404):
            used_model = "dall-e-3"
            progress("fallback", detail="切换到 DALL·E 3 重试")
            progress("images", model=used_model, prompt=prompt)
            resp = await client.post(
                url,
                headers=headers,
                json={"model": used_model, "prompt": prompt, "size": "1024x1792", "response_format": "b64_json"},
            )
        if resp.status_code >= 400:
            raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:300]}")
        payload = resp.json()
        item = (payload.get("data") or [{}])[0]
        if item.get("b64_json"):
            return base64.b64decode(item["b64_json"]), used_model, str(item.get("revised_prompt") or "")
        if item.get("url"):
            img_r = await client.get(item["url"])
            if img_r.status_code == 200:
                return img_r.content, used_model, str(item.get("revised_prompt") or "")
    raise RuntimeError("Images API 未返回有效图片数据")


async def _try_chatgpt_oauth_responses_image(
    model: str, prompt: str, progress: Callable[..., None],
) -> tuple[bytes, str, str]:
    url = "https://api.openai.com/v1/responses"
    prompt = prompt[:4000]
    body = {
        "model": model,
        "input": [{"role": "user", "content": [{"type": "input_text", "text": prompt}]}],
        "tools": [{"type": "image_generation", "size": "1024x1536", "quality": "medium"}],
        "store": False,
        "stream": True,
    }
    progress("auth")
    for attempt in range(2):
        token = await get_valid_access_token(force_refresh=(attempt == 1))
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
        }
        b64_result = ""
        revised = ""
        async with httpx.AsyncClient(timeout=240.0) as client:
            progress("responses", model=model, prompt=prompt)
            async with client.stream("POST", url, headers=headers, json=body) as resp:
                if resp.status_code == 401 and attempt == 0:
                    await resp.aread()
                    progress("auth", detail="正在刷新 ChatGPT 授权后重试")
                    continue
                if resp.status_code >= 400:
                    err_txt = (await resp.aread()).decode("utf-8", "replace")[:400]
                    raise RuntimeError(f"HTTP {resp.status_code}: {err_txt}")
                ctype = (resp.headers.get("content-type") or "").lower()
                if "application/json" in ctype and "text/event-stream" not in ctype:
                    data = json.loads((await resp.aread()).decode("utf-8", "replace"))
                    for out_item in data.get("output") or []:
                        if isinstance(out_item, dict) and out_item.get("type") == "image_generation_call" and out_item.get("result"):
                            b64_result = str(out_item["result"])
                            revised = str(out_item.get("revised_prompt") or "")
                            break
                else:
                    async for raw_line in resp.aiter_lines():
                        line = raw_line.strip()
                        if not line.startswith("data:"):
                            continue
                        payload = line[5:].strip()
                        if not payload or payload == "[DONE]":
                            continue
                        try:
                            chunk = json.loads(payload)
                        except ValueError:
                            continue
                        ev = str(chunk.get("type") or "")
                        if ev == "response.output_item.done":
                            item = chunk.get("item") or {}
                            if isinstance(item, dict) and item.get("type") == "image_generation_call" and item.get("result"):
                                b64_result = str(item["result"])
                                revised = str(item.get("revised_prompt") or "")
                        elif ev == "response.image_generation_call.partial_image" and not b64_result:
                            if chunk.get("partial_image_b64"):
                                b64_result = str(chunk["partial_image_b64"])
                        elif ev == "response.completed":
                            for out_item in ((chunk.get("response") or {}).get("output") or []):
                                if isinstance(out_item, dict) and out_item.get("type") == "image_generation_call" and out_item.get("result"):
                                    b64_result = str(out_item["result"])
                                    revised = str(out_item.get("revised_prompt") or "")
                                    break
                        elif ev in ("response.failed", "error"):
                            err = (chunk.get("response") or {}).get("error") or chunk.get("error") or {}
                            msg = err.get("message") if isinstance(err, dict) else str(err)
                            raise RuntimeError(f"Responses API 生图失败: {msg}")
        if b64_result:
            return base64.b64decode(b64_result), model, revised
        raise RuntimeError("Responses API 未返回 image_generation_call 结果")
    raise RuntimeError("ChatGPT OAuth 授权失败")


async def generate_persona_image(
    persona_dir: Path,
    *,
    style: str = "infographic",
    custom_prompt: str = "",
    kind: str | None = None,
    model: str | None = None,
    base_url: str | None = None,
    on_progress: Callable[..., None] | None = None,
) -> dict[str, Any]:
    """Generate a visual image/poster for a persona using GPT, saving into <persona>/exports/."""
    if style not in IMAGE_STYLES:
        raise ValueError(f"未知图片风格：{style}")

    def progress(stage: str, **fields: str) -> None:
        if on_progress:
            on_progress(stage, **fields)

    bundle = await asyncio.to_thread(load_persona_bundle, persona_dir)
    provider = _resolve_image_provider(bundle["persona"], kind, model, base_url)
    image_prompt, context_txt = _build_image_prompt(bundle, style, custom_prompt)

    edir = exports_dir(persona_dir)
    edir.mkdir(parents=True, exist_ok=True)

    method = ""
    used_model = provider.model
    revised_prompt = ""
    note = ""
    img_bytes: bytes | None = None
    svg_text: str | None = None

    # Tier 1: Native OpenAI / compatible Images API if API key available
    img_api_key = os.environ.get("EVAL_IMAGE_API_KEY", "").strip() or os.environ.get("OPENAI_API_KEY", "").strip()
    img_api_base = os.environ.get("EVAL_IMAGE_BASE_URL", "https://api.openai.com/v1")
    if not img_api_key and provider.kind == "openai_compatible":
        img_api_key = provider.api_key
        img_api_base = provider.base_url
    if img_api_key:
        try:
            img_bytes, used_model, revised_prompt = await _try_openai_images_api(img_api_base, img_api_key, image_prompt, progress)
            method = "gpt_images_api"
        except Exception as exc:  # noqa: BLE001
            note = f"Images API 回退：{str(exc)[:240]}"
            progress("fallback", detail="Images API 未返回可用图片")

    # Tier 2: ChatGPT OAuth Responses API image_generation tool
    if img_bytes is None and provider.kind == "chatgpt_oauth" and get_oauth_store_path().exists():
        try:
            img_bytes, used_model, revised_prompt = await _try_chatgpt_oauth_responses_image(provider.model, image_prompt, progress)
            method = "gpt_responses_image_generation"
        except (ChatGPTOAuthError, httpx.HTTPError, RuntimeError, ValueError) as exc:
            note = f"ChatGPT 原生生图回退为 GPT 矢量海报：{str(exc)[:240]}"
            progress("fallback", detail="ChatGPT 原生生图未返回可用图片")

    # Tier 3: GPT-authored SVG visual poster (guaranteed output)
    if img_bytes is None:
        has_cred = (provider.kind == "chatgpt_oauth" and get_oauth_store_path().exists()) or bool(provider.api_key)
        if has_cred:
            poster_user = (
                f"请绘制风格为「{IMAGE_STYLES[style]['label']}」的视觉海报。\n"
                f"设计需求：{IMAGE_STYLES[style]['prompt']}\n\n数据素材：\n{context_txt}"
            )
            try:
                progress("svg", model=provider.model, system_prompt=SVG_POSTER_SYSTEM_PROMPT, prompt=poster_user)
                res = await call_llm(
                    provider,
                    SVG_POSTER_SYSTEM_PROMPT,
                    [{"role": "user", "content": poster_user}],
                    max_tokens=8000,
                    timeout=240.0,
                    reasoning_effort="auto",
                )
                svg_text = _sanitize_svg(res.content)
                used_model = res.model or provider.model
                method = "gpt_svg_poster"
            except (ProviderError, ChatGPTOAuthError, ValueError, ET.ParseError, httpx.HTTPError) as exc:
                note = (note + "；" if note else "") + f"GPT SVG 生成回退：{str(exc)[:200]}"
                progress("fallback", detail="GPT 矢量海报生成失败")

        if svg_text is None:
            progress("template", detail="使用本地模板生成海报")
            svg_text = _build_fallback_poster_svg(bundle, style)
            method = "deterministic_svg_fallback"

    progress("saving")
    if img_bytes is not None:
        filename = "poster.png"
        (edir / "poster.svg").unlink(missing_ok=True)
        (edir / filename).write_bytes(img_bytes)
        media_type = "image/png"
    else:
        assert svg_text is not None
        filename = "poster.svg"
        (edir / "poster.png").unlink(missing_ok=True)
        (edir / filename).write_text(svg_text, encoding="utf-8")
        media_type = "image/svg+xml"

    meta = {
        "pid": bundle["pid"],
        "filename": filename,
        "media_type": media_type,
        "style": style,
        "style_label": IMAGE_STYLES[style]["label"],
        "method": method,
        "model": used_model,
        "prompt": image_prompt,
        "revised_prompt": revised_prompt,
        "native_image_note": note,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "size_bytes": (edir / filename).stat().st_size,
        "exists": True,
    }
    tmp = edir / f"generated_image.json.tmp.{os.getpid()}"
    tmp.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, edir / "generated_image.json")
    return meta


# ---------- 6. Overall report (Markdown + self-contained HTML) ----------


def build_report_md(bundle: dict[str, Any]) -> str:
    st = bundle["stats"]
    rep = bundle["report"]
    pct = lambda v: "—" if v is None else f"{round(v * 100)}%"
    lines = [
        f"# {bundle['name']} · 整体评测与记忆档案报告",
        "",
        f"- **人物 ID**：`{bundle['pid']}`",
        f"- **简介**：{bundle['summary'] or '—'}",
        f"- **说话风格**：{bundle['voice'] or '—'}",
        f"- **导出时间**：{bundle['exported_at']}",
        "",
        "## 一、核心量化指标",
        "",
        "| 指标 | 数值 |",
        "| :--- | :--- |",
        f"| 建档步数 | {st['steps']} 步 |",
        f"| 记忆文件总数（沙盒改动） | {st['vault_total']} 篇（改动 {st['vault_changed']} 篇） |",
        f"| 事实揭示 / 记住 | {st['facts_disclosed']} / {st['facts_total']} 透露 · {st['facts_captured']} 记住（记住率 {pct(st['capture_rate'])}） |",
        f"| 召回压测 | {st['probes_done']} / {st['probes_total']} 条完成 |",
        f"| 沙盒会话 / 消息 | {st['sessions']} 会话 · {st['db_messages']} 条消息 |",
        f"| 模型调用 / Token | {st['llm_calls']} 次 · 入 {st['input_tokens']:,} / 出 {st['output_tokens']:,} tok · 耗时 {st['llm_seconds']}s |",
        "",
    ]

    if rep:
        lines += [
            "## 二、评审模型总评与改进建议",
            "",
            f"- **综合评分**：**{rep.get('overall', '—')} / 100**",
            f"- **总评结论**：{rep.get('verdict', '—')}",
            f"- **写入能力（{(rep.get('write') or {}).get('score', '—')}/100）**：{(rep.get('write') or {}).get('summary', '—')}",
            f"- **召回能力（{(rep.get('recall') or {}).get('score', '—')}/100）**：{(rep.get('recall') or {}).get('summary', '—')}",
            "",
        ]
        if rep.get("strengths"):
            lines += ["### 做得好的地方", ""] + [f"- {x}" for x in rep["strengths"]] + [""]
        if rep.get("weaknesses"):
            lines += ["### 主要问题", ""] + [f"- {x}" for x in rep["weaknesses"]] + [""]
        if rep.get("recommendations"):
            lines += ["### 优先改进建议", "", "| 优先级 | 领域 | 建议 | 依据 |", "| :--- | :--- | :--- | :--- |"]
            for rec in rep["recommendations"]:
                lines.append(
                    f"| {rec.get('priority', '')} | {rec.get('area', '')} | "
                    f"{str(rec.get('advice', '')).replace('|', '/')} | {str(rec.get('evidence', '')).replace('|', '/')} |"
                )
            lines.append("")

    if bundle["area_stats"]:
        lines += ["## 三、分领域事实记忆覆盖", "", "| 领域 | 总数 | 已透露 | 已记住 | 部分 | 记错 | 漏记 |", "| :--- | ---: | ---: | ---: | ---: | ---: | ---: |"]
        for ak, al in AREAS.items():
            a = bundle["area_stats"].get(ak)
            if not a:
                continue
            lines.append(f"| {al} | {a['total']} | {a['disclosed']} | {a['captured']} | {a['partial']} | {a['distorted']} | {a['missing']} |")
        lines.append("")

    if any(ps["done"] > 0 for ps in bundle["probe_stats"].values()):
        lines += ["## 四、召回压测分风格统计", "", "| 压测风格 | 条数 | 召回率 | 精确率 | 检索分 | 回复分 | 幻觉次数 |", "| :--- | ---: | ---: | ---: | ---: | ---: | ---: |"]
        for sk in PROBE_STYLES:
            ps = bundle["probe_stats"][sk]
            if not ps["done"]:
                continue
            lines.append(f"| {ps['label']} | {ps['done']} | {pct(ps['recall'])} | {pct(ps['precision'])} | {ps['retrieval_score']} | {ps['reply_score']} | {ps['hallucinations']} |")
        lines.append("")

    if bundle["stage_stats"]:
        lines += ["## 五、模型调用分阶段统计", "", "| 阶段 | 调用次数 | 输入 Tokens | 输出 Tokens | 耗时 (s) | 错误 |", "| :--- | ---: | ---: | ---: | ---: | ---: |"]
        for s in bundle["stage_stats"].values():
            lines.append(f"| {s['label']} (`{s['stage']}`) | {s['calls']} | {s['input_tokens']:,} | {s['output_tokens']:,} | {s['seconds']} | {s['errors']} |")
        lines.append("")

    facts = (bundle["profile"] or {}).get("facts") or []
    state_facts = (bundle["state"] or {}).get("facts") or {}
    if facts:
        lines += ["## 六、真相档案逐条审计", "", "| ID | 领域 | 事实内容 | 状态 | 透露步 | 落盘文件 | 评审备注 |", "| :--- | :--- | :--- | :--- | ---: | :--- | :--- |"]
        for f in facts:
            fs = state_facts.get(f["id"]) or {}
            verdict = fs.get("verdict") or ("pending" if fs else "hidden")
            where = ", ".join(fs.get("where") or []) or "—"
            lines.append(
                f"| `{f['id']}` | {AREAS.get(f.get('area',''), f.get('area',''))} | "
                f"{str(f.get('text','')).replace('|','/')} | {VERDICT_LABELS.get(verdict, verdict)} | "
                f"{fs.get('disclosed_step') or '—'} | `{where}` | {str(fs.get('note','')).replace('|','/')} |"
            )
        lines.append("")

    lines += [
        "## 七、思维导图",
        "",
        _fence(build_mindmap_mmd(bundle).strip(), "mermaid"),
        "",
        "## 八、记忆库文件清单",
        "",
    ]
    for vf in bundle["vault_files"]:
        lines.append(f"- `{vf['path']}` — {vf['title']}（`{vf['status']}` · {vf['privacy']} · {vf['chars']} 字）")
    if not bundle["vault_files"]:
        lines.append("- （记忆库为空）")

    return "\n".join(lines).rstrip() + "\n"


def _safe_json_for_script(obj: Any) -> str:
    """Serialize JSON safely for embedding inside a <script type="application/json"> tag."""
    return (
        json.dumps(obj, ensure_ascii=False)
        .replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def build_report_html(bundle: dict[str, Any]) -> str:
    """Build a rich, 100% offline self-contained three-column HTML overall report."""
    chat_data = build_chat_history_data(bundle)
    prompt_data = build_prompt_injections_data(bundle)
    mindmap_svg = build_mindmap_svg(bundle)

    poster_html = ""
    img_info = get_generated_image_file(Path(bundle["persona_dir"]))
    if img_info and bundle["generated_image"]:
        img_path, mtype, _ = img_info
        if mtype == "image/png":
            b64 = base64.b64encode(img_path.read_bytes()).decode("ascii")
            poster_html = f'<img id="gpt-img" src="data:image/png;base64,{b64}" alt="GPT 生成图片">'
        else:
            svg_body = _sanitize_svg(img_path.read_text(encoding="utf-8", errors="replace"))
            poster_html = f'<div id="gpt-svg-wrap">{svg_body}</div>'

    state = bundle.get("state") or {}
    payload = {
        "pid": bundle["pid"],
        "name": bundle["name"],
        "summary": bundle["summary"],
        "voice": bundle["voice"],
        "exported_at": bundle["exported_at"],
        "is_journey": bundle["is_journey"],
        "model": ((bundle.get("persona") or {}).get("params") or {}).get("model", ""),
        "safe_name": _safe_filename(bundle["name"], bundle["pid"]),
        "stats": bundle["stats"],
        "profile": bundle["profile"],
        "state": {
            "phase": state.get("phase"),
            "step": state.get("step"),
            "facts": state.get("facts") or {},
            "probes": state.get("probes") or [],
        },
        "events": bundle["journey_events"],
        "report": bundle["report"],
        "probe_stats": bundle["probe_stats"],
        "stage_stats": bundle["stage_stats"],
        "area_stats": bundle["area_stats"],
        "vault_files": [
            {
                "path": vf["path"],
                "top_dir": vf["top_dir"],
                "title": vf["title"],
                "status": vf["status"],
                "privacy": vf["privacy"],
                "importance": vf["importance"],
                "chars": vf["chars"],
                "seed_raw": vf.get("seed_raw"),
                "current_raw": vf.get("current_raw"),
            }
            for vf in bundle["vault_files"]
        ],
        "prompt_records": prompt_data["records"],
        "sqlite_sessions": chat_data["sqlite_sessions"],
        "sqlite_proposals": bundle["db"]["proposals_log"],
        "generated_image": bundle["generated_image"],
    }

    replacements = {
        "__TITLE__": html.escape(f"{bundle['name']} · 整体报告"),
        "__REPORT_DATA_JSON__": _safe_json_for_script(payload),
        "__MINDMAP_SVG__": mindmap_svg,
        "__POSTER_HTML__": poster_html,
    }
    tpl = REPORT_TEMPLATE_PATH.read_text(encoding="utf-8")
    return _REPORT_PLACEHOLDER_RE.sub(lambda m: replacements[m.group(0)], tpl)


# ---------- 7. Complete ZIP builders ----------


def build_full_export_zip(persona_dir: Path) -> tuple[bytes, str]:
    """Pack every artifact (report, mindmap, GPT image, chat, tools, prompts, vault, raw logs) into one ZIP."""
    bundle = load_persona_bundle(persona_dir)
    safe = _safe_filename(bundle["name"], persona_dir.name)
    filename = f"{safe}-完整评测报告-{datetime.now():%Y%m%d}.zip"

    chat_json = json.dumps(build_chat_history_data(bundle), ensure_ascii=False, indent=2)
    chat_md = build_chat_history_md(bundle)
    tools_json = json.dumps(build_tool_calls_data(bundle), ensure_ascii=False, indent=2)
    tools_md = build_tool_calls_md(bundle)
    prompts_json = json.dumps(build_prompt_injections_data(bundle), ensure_ascii=False, indent=2)
    prompts_md = build_prompt_injections_md(bundle)
    mm_html = build_mindmap_html(bundle)
    mm_svg = build_mindmap_svg(bundle)
    mm_md = build_mindmap_md(bundle)
    mm_mmd = build_mindmap_mmd(bundle)
    rep_html = build_report_html(bundle)
    rep_md = build_report_md(bundle)

    readme = (
        f"# {bundle['name']} · 完整导出归档\n\n"
        f"- 导出时间：{bundle['exported_at']}\n"
        f"- `01-整体报告/`：`report.html`（离线交互式完整报告）、`report.md`\n"
        f"- `02-思维导图/`：`mindmap.html`（可缩放导图）、`mindmap.svg`、`mindmap.md`、`mindmap.mmd`\n"
        f"- `03-GPT生成图片/`：已生成的海报图与元数据（如有）\n"
        f"- `04-聊天记录/`：`chat-history.md`、`chat-history.json`\n"
        f"- `05-工具与流水线调用记录/`：`tool-calls.md`、`tool-calls.json`\n"
        f"- `06-提示词注入记录/`：`prompt-injections.md`、`prompt-injections.json`\n"
        f"- `07-记忆库/`：当前沙盒或初始记忆库全部 Markdown\n"
        f"- `08-原始日志/`：底层 JSON/JSONL/SQLite 导出\n"
    )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("README.md", readme)
        zf.writestr("01-整体报告/report.html", rep_html)
        zf.writestr("01-整体报告/report.md", rep_md)
        zf.writestr("02-思维导图/mindmap.html", mm_html)
        zf.writestr("02-思维导图/mindmap.svg", mm_svg)
        zf.writestr("02-思维导图/mindmap.md", mm_md)
        zf.writestr("02-思维导图/mindmap.mmd", mm_mmd)

        img_info = get_generated_image_file(persona_dir)
        if img_info and bundle["generated_image"]:
            img_path, _, img_name = img_info
            zf.write(img_path, arcname=f"03-GPT生成图片/{img_name}")
            zf.writestr("03-GPT生成图片/meta.json", json.dumps(bundle["generated_image"], ensure_ascii=False, indent=2))

        zf.writestr("04-聊天记录/chat-history.md", chat_md)
        zf.writestr("04-聊天记录/chat-history.json", chat_json)
        zf.writestr("05-工具与流水线调用记录/tool-calls.md", tools_md)
        zf.writestr("05-工具与流水线调用记录/tool-calls.json", tools_json)
        zf.writestr("06-提示词注入记录/prompt-injections.md", prompts_md)
        zf.writestr("06-提示词注入记录/prompt-injections.json", prompts_json)

        for vf in bundle["vault_files"]:
            if vf["status"] == "removed":
                continue
            content = vf.get("current_raw") or vf.get("seed_raw") or ""
            zf.writestr(f"07-记忆库/{vf['path']}", content)

        for rel_src, arc_name in (
            ("persona.json", "08-原始日志/persona.json"),
            ("scripts.json", "08-原始日志/scripts.json"),
            ("journey/profile.json", "08-原始日志/profile.json"),
            ("journey/state.json", "08-原始日志/state.json"),
            ("journey/events.jsonl", "08-原始日志/journey-events.jsonl"),
            ("sandbox/llm.jsonl", "08-原始日志/llm.jsonl"),
        ):
            p = persona_dir / rel_src
            if p.is_file():
                zf.write(p, arcname=arc_name)
        if bundle["db"]["sessions"]:
            zf.writestr("08-原始日志/sqlite-sessions.json", json.dumps(bundle["db"]["sessions"], ensure_ascii=False, indent=2))
        if bundle["db"]["proposals_log"]:
            zf.writestr("08-原始日志/proposals-log.json", json.dumps(bundle["db"]["proposals_log"], ensure_ascii=False, indent=2))

    return buf.getvalue(), filename


def build_run_export_zip(run_dir: Path) -> tuple[bytes, str]:
    """Pack an eval run's report, tool/API calls, prompt injections, and raw logs into a ZIP."""
    meta = _load_json(run_dir / "meta.json", {})
    events = _load_jsonl(run_dir / "events.jsonl")
    llm_calls = [e for e in events if e.get("type") == "llm_call"]
    api_calls = [e for e in events if e.get("type") in ("api_call", "vault_diff", "case_start", "case_end")]
    end_ev = next((e for e in reversed(events) if e.get("type") == "run_end"), {})

    pseudo_bundle = {
        "pid": run_dir.name,
        "name": str(meta.get("title") or meta.get("eval") or run_dir.name),
        "exported_at": datetime.now().isoformat(timespec="seconds"),
        "llm_calls": llm_calls,
    }
    prompts_md = build_prompt_injections_md(pseudo_bundle)
    prompts_json = json.dumps(build_prompt_injections_data(pseudo_bundle), ensure_ascii=False, indent=2)

    tool_lines = [f"# {pseudo_bundle['name']} · API 与评测用例调用记录", ""]
    for ev in api_calls:
        et = ev.get("type")
        if et == "case_start":
            tool_lines.append(f"## 用例 `{ev.get('case')}`")
        elif et == "api_call":
            tool_lines += [
                f"- `{ev.get('method')} {ev.get('path')}` → HTTP `{ev.get('status')}`",
                _fence(json.dumps({"request": ev.get("request"), "response": ev.get("response")}, ensure_ascii=False, indent=2), "json"),
            ]
        elif et == "vault_diff":
            tool_lines.append(f"- 记忆库变化：{len(ev.get('files') or [])} 个文件")
        elif et == "case_end":
            tool_lines.append(f"- 判定：{'✅ 通过' if ev.get('passed') else '❌ 未通过'} · checks=`{json.dumps(ev.get('checks'), ensure_ascii=False)}`")
            tool_lines.append("")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("meta.json", json.dumps(meta, ensure_ascii=False, indent=2))
        if end_ev.get("report"):
            zf.writestr("report.md", str(end_ev["report"]))
        zf.writestr("tool-calls.md", "\n".join(tool_lines) + "\n")
        zf.writestr("prompt-injections.md", prompts_md)
        zf.writestr("prompt-injections.json", prompts_json)
        if (run_dir / "events.jsonl").is_file():
            zf.write(run_dir / "events.jsonl", arcname="events.jsonl")
        if (run_dir / "stdout.log").is_file():
            zf.write(run_dir / "stdout.log", arcname="stdout.log")

    filename = f"eval-{run_dir.name}-完整导出.zip"
    return buf.getvalue(), filename
