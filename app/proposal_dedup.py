"""Proposal dedup: recall similar existing memories before writing, then let the LLM
decide store / skip / update / merge for each new-file proposal, and stop blind
overwrites of existing files.

Design adapted from TencentDB Agent Memory's L1 conflict detection
(MIT, https://github.com/TencentCloud/TencentDB-Agent-Memory, MemoryCore/src/core/record/l1-dedup.ts):
per-proposal hybrid candidate recall + one batched LLM judgment, with a time-order
rule so that backfilled older information never overwrites a newer conclusion.

Two kinds of proposals are checked:
- **new files** (``create``): recall up to 3 similar memories and judge them;
- **blind updates** (``update`` of an existing file outside core-self / inbox / system):
  the extraction prompt only sees file paths, never their contents, so its rewrite would
  drop whatever it did not know about. These are "locked" to their own target, sent to
  the judge together with the full original text, and may only be merged or skipped.

Safety rules enforced in code (never trusted to the LLM):
- A rewrite target must be one of that proposal's recalled candidates (or, for a blind
  update, its own file), and each target can be claimed by at most one proposal per batch.
- If the target holds ``<private>`` blocks, or is too long to be shown in full, the LLM
  only saw a partial or redacted copy, so a rewrite would lose data: it is downgraded to
  appending the new body instead.
- An "update" for backfilled (older) information is relabelled "merge".
- A blind update is never left as a whole-file overwrite: skipped, failed or unusable
  judgments turn it into an append of its body.
- Any LLM / parse failure leaves new-file proposals untouched (plain store).
"""

from __future__ import annotations

from datetime import date
import json
import re
from typing import Any, Awaitable, Callable

from .memory_links import LINK_RE, link_target

from .memory_store import (
    FRONTMATTER_RE,
    PRIVATE_BLOCK_RE,
    MemoryDoc,
    MemoryStore,
    PersonRegistry,
    _stringify_date,
    build_person_registry,
    normalize_frontmatter_people,
    normalize_person_name,
    parse_markdown_doc,
)
from .search_index import hybrid_search

import yaml

LlmCall = Callable[..., Awaitable[Any]]

DEDUP_ACTIONS = {"store", "skip", "update", "merge"}
EXCLUDED_TOP_DIRS = {"00-核心自我", "99-收件箱", "_系统协议"}
CANDIDATES_PER_PROPOSAL = 3
SEMANTIC_MIN = 0.55
FULL_CANDIDATE_MAX_CHARS = 6000
PROPOSAL_PREVIEW_CHARS = 2500
CANDIDATE_PREVIEW_CHARS = 1500
REDACTED_MARKER = "[已根据本地隐私规则隐藏]"

DEDUP_SYSTEM_PROMPT = """你是个人记忆库的「记忆冲突检测器」。用户刚从对话中提炼出若干【新记忆提案】，每条提案都附带了从记忆库中召回的【相似旧记忆】。请逐条判断如何处理，避免记忆库出现重复或碎片化的文档。

## 判断是否为同一件事
主体相同、主题一致、发生时间接近、涉及相同人物或同一决策，才算同一件事/同一认知。只是同一大类话题（例如都和工作有关）不算，此时应 store。

## 四种动作
- "store"：新信息，与候选都不是同一件事，按原提案新建文件。
- "skip"：候选中已有记忆完整覆盖了新提案，新提案没有增量或更模糊，不必写入。
- "update"：与某条候选是同一件事，新提案更具体、更新或纠正了旧内容。以新提案为主改写该候选文件，保留旧文件中仍然正确的细节。
- "merge"：与某条候选是同一件事或同一演化过程，信息互补且不矛盾。合并成一篇更完整的文档，信息尽量不冗余。

## 时间先后（重要）
每条提案和候选都给出了 event_time（事件发生时间）。若提案标注了 `is_backfill: true`，说明它是**补录的旧信息**（比候选更早）：
- 禁止用 update 让旧信息覆盖候选中较新的结论；
- 不矛盾的补充 → merge，并保留候选中较新的结论；
- 与候选矛盾 → store 为独立记忆，不要改写候选。

## 已有文件的改写（target_locked: true）
有些提案标注了 `target_locked: true`：提炼时它想直接改写一篇已有文件，但当时**没有看到那篇文件的原文**，直接写入会抹掉原文里它不知道的内容。此时候选列表里只有这篇原文件：
- 只能选 merge（把提案中的新信息融合进原文）或 skip（原文已经包含提案的全部信息）；不要选 store 或 update；
- 融合时以原文为底稿：原文的 frontmatter、人物、情绪、细节一律保留，只补充或修正提案里确实新增的信息。

## 融合方式：优先使用增量分节补丁 `section_patches`（省时且不改坏原文）
当 action 为 `merge` 或 `update` 时，提供两种方式（**多节长文档强烈优先使用 `section_patches`**）：
1. **增量分节补丁 `section_patches`（推荐，此时 `merged_content` 留空字符串 `""`）**：
   只输出要改动的局部小节，系统会确定性拼接回原文，**不会重吐全文，也不会误删无关条款**：
   - `{"op": "append_to_section", "heading": "## 已有小节标题", "content": "要追加到该小节末尾的新段落或列表项"}`
   - `{"op": "replace_section", "heading": "## 已有小节标题", "content": "## 已有小节标题\n更新后的该小节完整正文"}`（仅当需要修订该小节原句时使用）
   - `{"op": "add_section", "heading": "## 新小节标题", "content": "新小节正文"}`（系统会自动插在 `## 关联记忆` 之前）
   - 可选 `frontmatter_updates`：仅传需补充/更新的字段，如 `{"people": ["罗嘉"], "event_time": "2025-05-16", "importance": 9}`（`people` 会与原列表自动取并集；若原文 `event_time` 为空且本次明确补出了具体事件发生日期，请填入 `YYYY-MM-DD` 格式的 `event_time`，不要改动 `recorded_at`）。
2. **全量改写 `merged_content`**（仅当目标文档很短或需要整体重排结构，且目标 `full: true` 时使用）：
   - 必须是目标候选文件的完整新版本：保留原 YAML frontmatter 的全部字段（id、privacy、people、emotions 等），正文融合新旧内容，不得删除候选中仍然成立的信息。
   - `full: false` 的候选禁止输出 `merged_content`；若只追加新小节或给已有小节追加内容，仍可使用 `section_patches`（`add_section` / `append_to_section`），或留空由系统追加到文末。

## 忠于用户原话（严禁歪曲立场）
- 严禁把顾问的转述、假设或建议写成用户已确认的结论或行动计划；未获用户确认的项必须标明「待确认 / 顾问建议」。
- 严禁改变用户条件的逻辑性质（例如用户说「仅有签字权还不够」，绝不能改写成「签字权不是必要条件」）。

## 输出格式
仅输出纯 JSON，不要任何解释或代码块修饰：
{
  "decisions": [
    {
      "proposal_id": "提案 id",
      "action": "store|skip|update|merge",
      "target_path": "update/merge/skip 时对应的候选路径，store 时留空",
      "section_patches": [
        {"op": "append_to_section|replace_section|add_section", "heading": "## 小节标题", "content": "增量内容"}
      ],
      "frontmatter_updates": {},
      "merged_content": "仅在不使用 section_patches 且需全量改写时填写，其余留空",
      "reason": "一句话说明判断依据（使用中文）"
    }
  ]
}
每条提案必须且只能有一条决策。"""


def _proposal_time(content: str) -> str:
    fm, _ = parse_markdown_doc(content)
    return _stringify_date(fm.get("event_time") or fm.get("valid_from") or fm.get("recorded_at"))


def _doc_time(doc: MemoryDoc) -> str:
    fm = doc.frontmatter or {}
    return doc.event_time or _stringify_date(fm.get("valid_from")) or doc.recorded_at


def _should_check(proposal: dict[str, Any]) -> bool:
    if proposal.get("action") != "create" or proposal.get("exists"):
        return False
    top = str(proposal.get("path", "")).split("/", 1)[0]
    return top not in EXCLUDED_TOP_DIRS


def _is_blind_update(proposal: dict[str, Any]) -> bool:
    if proposal.get("action") != "update" or not proposal.get("exists"):
        return False
    top = str(proposal.get("path", "")).split("/", 1)[0]
    return top not in EXCLUDED_TOP_DIRS


def _query_text(proposal: dict[str, Any]) -> str:
    _, body = parse_markdown_doc(str(proposal.get("content", "")))
    return f"{proposal.get('title', '')}\n{proposal.get('summary', '')}\n{body[:600]}"


def _is_relevant(hit: dict[str, Any], *, semantic_available: bool) -> bool:
    """Vector similarity decides when embeddings exist; keyword hits are only a fallback
    for vaults running with embeddings disabled (they match too loosely otherwise)."""
    if semantic_available:
        return float(hit.get("semantic") or 0.0) >= SEMANTIC_MIN
    return "关键词命中" in (hit.get("reasons") or [])


def _body_as_appendix(content: str, title: str) -> str:
    _, body = parse_markdown_doc(content)
    body = body.strip() or content.strip()
    # Demote the proposal's own H1 so the target keeps a single top-level heading.
    body = re.sub(r"^# ", "## ", body, count=1)
    if not body.startswith("## "):
        body = f"## {title}\n\n{body}"
    return body


_PATCH_HEADING_RE = re.compile(r"(?m)^(#{2,3})[ \t]+(.+?)\s*$")
_RELATIONS_HEADING_RE = re.compile(r"^(?:关联记忆|相关记忆|relations)", re.IGNORECASE)


def _norm_sec_title(heading: str) -> str:
    clean = re.sub(r"^#+\s*", "", str(heading or "")).strip()
    return re.sub(r"[\s：:（）()\-—·]+", "", clean).lower()


def _squash_line(text: str) -> str:
    return re.sub(r"\s+", "", text)


_EXPLICIT_DATE_RE = re.compile(r"(\d{4})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})\s*日?")
_HAPPENED_SEC_RE = re.compile(r"(?ms)^##[ \t]+发生了什么\s*\n(.*?)(?=^##[ \t]+|\Z)")


def _parse_iso_date(val: Any) -> str:
    s = _stringify_date(val)
    if not s:
        return ""
    m = _EXPLICIT_DATE_RE.search(s)
    if not m:
        return ""
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
    except ValueError:
        return ""


def _infer_missing_event_time(original_raw: str, patched_raw: str, proposal_content: str = "") -> str:
    """When an existing experience file had ``event_time: null`` / empty and an update supplies
    a concrete occurrence date (either in proposal frontmatter or unambiguously inside
    ``## 发生了什么``), return that ISO ``YYYY-MM-DD`` date without modifying ``recorded_at``."""
    orig_fm, _ = parse_markdown_doc(original_raw)
    if _stringify_date(orig_fm.get("event_time")):
        return ""
    recorded = _parse_iso_date(orig_fm.get("recorded_at"))

    if proposal_content:
        prop_fm, _ = parse_markdown_doc(proposal_content)
        prop_et = _parse_iso_date(prop_fm.get("event_time"))
        if prop_et and (not recorded or prop_et != recorded):
            return prop_et

    _, patched_body = parse_markdown_doc(patched_raw)
    sec_m = _HAPPENED_SEC_RE.search(patched_body)
    if not sec_m:
        return ""
    found_dates: list[str] = []
    for dm in _EXPLICIT_DATE_RE.finditer(sec_m.group(1)):
        try:
            iso = date(int(dm.group(1)), int(dm.group(2)), int(dm.group(3))).isoformat()
        except ValueError:
            continue
        if iso not in found_dates:
            found_dates.append(iso)
    if len(found_dates) == 1:
        cand_date = found_dates[0]
        if not recorded or cand_date <= recorded:
            return cand_date
    return ""


def _apply_frontmatter_updates(
    raw: str,
    updates: dict[str, Any] | None,
    registry: PersonRegistry | None = None,
) -> str:
    if not updates or not isinstance(updates, dict):
        return raw
    match = FRONTMATTER_RE.match(raw)
    if not match:
        return raw
    fm_text, body = match.group(1), match.group(2)
    try:
        fm = yaml.safe_load(fm_text)
        if not isinstance(fm, dict):
            return raw
    except Exception:
        return raw

    reg = registry or PersonRegistry()
    changed = False
    if isinstance(updates.get("people"), list) and updates["people"]:
        raw_existing = [str(x).strip() for x in (fm.get("people") or []) if str(x).strip()]
        merged_people = reg.clean_people(raw_existing + [str(p) for p in updates["people"]])
        if merged_people != raw_existing:
            fm["people"] = merged_people
            changed = True

    if updates.get("event_time"):
        et = _parse_iso_date(updates["event_time"])
        existing_et = _parse_iso_date(fm.get("event_time"))
        if et and not existing_et:
            fm["event_time"] = et
            changed = True

    if updates.get("importance") is not None:
        try:
            imp = max(1, min(10, int(updates["importance"])))
            if fm.get("importance") != imp:
                fm["importance"] = imp
                changed = True
        except Exception:
            pass

    if isinstance(updates.get("status"), str) and updates["status"].strip():
        st = updates["status"].strip()
        if fm.get("status") != st:
            fm["status"] = st
            changed = True

    if not changed:
        return raw
    dumped = yaml.safe_dump(fm, allow_unicode=True, sort_keys=False).strip()
    return f"---\n{dumped}\n---\n{body}"


def _apply_section_patches(
    original_raw: str,
    patches: Any,
    frontmatter_updates: dict[str, Any] | None = None,
    *,
    allow_replace: bool = True,
    registry: PersonRegistry | None = None,
) -> str | None:
    """Deterministically apply incremental section patches onto ``original_raw``.

    Returns the patched full markdown text, or ``None`` if patches are empty/invalid or
    would risk corrupting any ``<private>`` block.
    """
    if not isinstance(patches, list) or not patches:
        return None
    valid_patches = [p for p in patches if isinstance(p, dict) and str(p.get("content") or "").strip()]
    if not valid_patches:
        return None
    for p in valid_patches:
        if REDACTED_MARKER in str(p.get("content") or ""):
            return None

    orig_privates = PRIVATE_BLOCK_RE.findall(original_raw)
    fm_match = FRONTMATTER_RE.match(original_raw)
    if fm_match:
        fm_header = original_raw[: fm_match.start(2)]
        body = fm_match.group(2)
    else:
        fm_header = ""
        body = original_raw

    # Split body into preamble + ordered heading sections (preserving heading levels).
    matches = list(_PATCH_HEADING_RE.finditer(body))
    preamble = body[: matches[0].start()].strip() if matches else body.strip()
    sections: list[dict[str, str]] = []
    for idx, m in enumerate(matches):
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(body)
        hashes = m.group(1)
        title = m.group(2).strip()
        block = body[m.start() : end].strip()
        sections.append({"hashes": hashes, "title": title, "norm": _norm_sec_title(title), "block": block})

    applied = 0
    for patch in valid_patches:
        op = str(patch.get("op") or "").strip().lower()
        heading_raw = str(patch.get("heading") or "").strip()
        content = str(patch.get("content") or "").strip()
        if op not in {"append_to_section", "replace_section", "add_section"}:
            continue
        target_norm = _norm_sec_title(heading_raw)

        # Find matching existing section by normalized title.
        match_idx = next((i for i, s in enumerate(sections) if target_norm and s["norm"] == target_norm), None)

        if op == "replace_section" and match_idx is not None:
            if not allow_replace:
                return None
            old_block = sections[match_idx]["block"]
            if PRIVATE_BLOCK_RE.search(old_block):
                # Never overwrite a section containing <private> content via replace_section.
                return None
            if not content.startswith("#"):
                content = f"{sections[match_idx]['hashes']} {sections[match_idx]['title']}\n{content}"
            sections[match_idx]["block"] = content
            applied += 1
            continue

        if op == "append_to_section" and match_idx is not None:
            old_block = sections[match_idx]["block"]
            old_sq = _squash_line(old_block)
            is_rel_sec = bool(_RELATIONS_HEADING_RE.match(sections[match_idx]["title"]))
            existing_link_targets = {link_target(raw) for raw in LINK_RE.findall(old_block)} if is_rel_sec else set()
            # Strip repeated heading line if the model included it in append content.
            lines = content.splitlines()
            if lines and _norm_sec_title(lines[0]) == target_norm and lines[0].lstrip().startswith("#"):
                lines = lines[1:]
            new_lines: list[str] = []
            for ln in lines:
                if not ln.strip():
                    new_lines.append(ln)
                    continue
                if _squash_line(ln) in old_sq:
                    continue
                if is_rel_sec:
                    ln_links = [link_target(raw) for raw in LINK_RE.findall(ln)]
                    if ln_links and all(t in existing_link_targets for t in ln_links):
                        continue
                    existing_link_targets.update(ln_links)
                new_lines.append(ln)
            addition = "\n".join(new_lines).strip()
            if addition:
                joiner = "\n" if is_rel_sec else "\n\n"
                sections[match_idx]["block"] = f"{old_block.rstrip()}{joiner}{addition}"
                applied += 1
            continue

        # `add_section` (or fallback when `append_to_section`/`replace_section` target heading does not exist)
        if not content.startswith("#"):
            sec_heading = heading_raw if heading_raw.startswith("#") else f"## {heading_raw or '补充记录'}"
            new_block = f"{sec_heading}\n{content}"
        else:
            new_block = content
        first_line = new_block.splitlines()[0]
        hm = _PATCH_HEADING_RE.match(first_line)
        sec_hashes = hm.group(1) if hm else "##"
        sec_title = hm.group(2).strip() if hm else (heading_raw.lstrip("# ").strip() or "补充记录")
        new_entry = {
            "hashes": sec_hashes,
            "title": sec_title,
            "norm": _norm_sec_title(sec_title),
            "block": new_block,
        }
        # Insert before trailing `## 关联记忆` section if present.
        rel_idx = next(
            (i for i in range(len(sections) - 1, -1, -1) if _RELATIONS_HEADING_RE.match(sections[i]["title"])),
            None,
        )
        if rel_idx is not None:
            sections.insert(rel_idx, new_entry)
        else:
            sections.append(new_entry)
        applied += 1

    if applied == 0:
        return None

    parts = [p for p in [preamble, *(s["block"] for s in sections)] if p]
    rebuilt_body = "\n\n".join(parts).strip() + "\n"
    rebuilt = (fm_header.rstrip("\n") + "\n\n" + rebuilt_body) if fm_header else rebuilt_body
    rebuilt = _apply_frontmatter_updates(rebuilt, frontmatter_updates, registry=registry)
    if registry is not None:
        rebuilt = normalize_frontmatter_people(rebuilt, registry=registry)

    # Privacy integrity check: every original <private> block must survive intact.
    if orig_privates and PRIVATE_BLOCK_RE.findall(rebuilt) != orig_privates:
        return None
    if REDACTED_MARKER in rebuilt:
        return None
    return rebuilt


def _parse_decisions(raw_text: str) -> list[dict[str, Any]]:
    cleaned = raw_text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("no JSON object in dedup response")
    data = json.loads(cleaned[start : end + 1])
    decisions = data.get("decisions") if isinstance(data, dict) else None
    if not isinstance(decisions, list):
        raise ValueError("dedup response has no decisions array")
    return [d for d in decisions if isinstance(d, dict)]


def _candidate_summary(cand: dict[str, Any]) -> dict[str, Any]:
    return {"path": cand["path"], "title": cand["title"], "event_time": cand["event_time"]}


def _candidate(store: MemoryStore, doc: MemoryDoc, new_time: str, *, allow_sensitive: bool) -> dict[str, Any]:
    raw = doc.raw
    cand_time = _doc_time(doc)
    return {
        "path": doc.rel_path,
        "title": doc.title,
        "event_time": cand_time,
        "privacy": doc.privacy,
        "has_private": bool(PRIVATE_BLOCK_RE.search(raw)),
        "full": len(raw) <= FULL_CANDIDATE_MAX_CHARS,
        "backfill": bool(new_time and cand_time and new_time < cand_time),
        "raw": raw,
        "text": store.sanitize_for_llm(doc, allow_sensitive=allow_sensitive),
    }


def _retarget(store: MemoryStore, p: dict[str, Any], cand: dict[str, Any], write_action: str, content: str) -> None:
    target = cand["path"]
    p["action"] = write_action
    p["path"] = target
    p["exists"] = True
    p["content"] = content
    p["privacy"] = cand["privacy"]
    p["level"] = store.infer_write_level(target, write_action)
    p["diff"] = store.compute_diff(target, content, write_action)


def _with_note(reason: str, note: str) -> str:
    return f"{reason}（{note}）" if reason else note


async def dedup_proposals(
    store: MemoryStore,
    proposals: list[dict[str, Any]],
    *,
    provider: Any,
    llm: LlmCall,
    allow_sensitive: bool = False,
    embedder: Any | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Mutates and returns ``proposals`` with a ``dedup`` field, plus a summary dict."""
    summary: dict[str, Any] = {"checked": 0, "skipped": 0, "redirected": 0, "guarded": 0, "error": None}

    # Phase 1: candidates. Blind updates are locked to their own file (full original);
    # new files get hybrid recall of similar memories.
    pending: dict[str, dict[str, Any]] = {}
    for p in proposals:
        p.setdefault("dedup", None)
        new_time = _proposal_time(str(p.get("content", "")))
        if _is_blind_update(p):
            try:
                doc = store.read_doc(p["path"])
            except Exception:  # noqa: BLE001 - vanished target: nothing to protect
                continue
            cand = _candidate(store, doc, new_time, allow_sensitive=allow_sensitive)
            pending[p["id"]] = {"proposal": p, "candidates": [cand], "event_time": new_time, "locked": True}
            continue
        if not _should_check(p):
            continue
        hits = hybrid_search(
            store,
            _query_text(p),
            top_k=CANDIDATES_PER_PROPOSAL + 1,
            allow_sensitive=allow_sensitive,
            embedder=embedder,
        )
        semantic_available = any(float(h.get("semantic") or 0.0) > 0 for h in hits)
        cands: list[dict[str, Any]] = []
        for hit in hits:
            doc = hit["doc"]
            if doc.rel_path == p["path"] or not _is_relevant(hit, semantic_available=semantic_available):
                continue
            cands.append(_candidate(store, doc, new_time, allow_sensitive=allow_sensitive))
            if len(cands) >= CANDIDATES_PER_PROPOSAL:
                break
        if cands:
            pending[p["id"]] = {"proposal": p, "candidates": cands, "event_time": new_time, "locked": False}

    summary["checked"] = len(pending)
    if not pending:
        return proposals, summary

    # Phase 2: one batched LLM judgment.
    payload = []
    for pid, item in pending.items():
        p = item["proposal"]
        entry: dict[str, Any] = {
            "proposal_id": pid,
            "proposed_path": p["path"],
            "title": p.get("title", ""),
            "summary": p.get("summary", ""),
            "event_time": item["event_time"] or "未知",
            "is_backfill": any(c["backfill"] for c in item["candidates"]),
            "content": str(p.get("content", ""))[:PROPOSAL_PREVIEW_CHARS],
            "candidates": [
                {
                    "path": c["path"],
                    "title": c["title"],
                    "event_time": c["event_time"] or "未知",
                    "full": c["full"] and not c["has_private"],
                    "content": c["text"] if c["full"] else c["text"][:CANDIDATE_PREVIEW_CHARS],
                }
                for c in item["candidates"]
            ],
        }
        if item["locked"]:
            entry["target_locked"] = True
        payload.append(entry)
    user_msg = (
        "请对下面每条新记忆提案做出决策，严格返回 JSON：\n\n"
        + json.dumps({"proposals": payload}, ensure_ascii=False, indent=2)
    )
    decisions: list[dict[str, Any]] = []
    try:
        result = await llm(
            provider,
            DEDUP_SYSTEM_PROMPT,
            [{"role": "user", "content": user_msg}],
            temperature=0.1,
            max_tokens=8192,
            timeout=150.0,
            reasoning_effort="auto",
        )
        decisions = _parse_decisions(result.content)
    except Exception as exc:  # noqa: BLE001 - dedup must never break extraction
        summary["error"] = f"去重检查未完成，已按原提案保留：{str(exc)[:160]}"

    # Phase 3: apply decisions with code-level guards. Locked items go first so that a
    # file the extraction explicitly targets is never claimed by a redirected new file.
    person_registry = build_person_registry(store.scan_all(include_system=False))
    claimed: set[str] = set()
    by_id = {str(d.get("proposal_id", "")): d for d in decisions}
    ordered = sorted(pending.items(), key=lambda kv: not kv[1]["locked"])
    for pid, item in ordered:
        p = item["proposal"]
        decision = by_id.get(pid) or {}
        action = str(decision.get("action", "store")).strip().lower()
        if action not in DEDUP_ACTIONS:
            action = "store"
        reason = str(decision.get("reason") or "").strip()
        merged = str(decision.get("merged_content") or "").strip()
        patches = decision.get("section_patches")
        fm_updates = decision.get("frontmatter_updates") if isinstance(decision.get("frontmatter_updates"), dict) else None
        body_appendix = _body_as_appendix(str(p.get("content", "")), str(p.get("title", "")))

        if item["locked"]:
            cand = item["candidates"][0]
            info: dict[str, Any] = {
                "action": "merge",
                "reason": reason,
                "candidates": [_candidate_summary(cand)],
                "original_path": p["path"],
                "target_path": cand["path"],
                "backfill": cand["backfill"],
                "blind_update": True,
            }
            claimed.add(cand["path"])
            summary["guarded"] += 1
            patched = (
                _apply_section_patches(
                    cand["raw"], patches, fm_updates, allow_replace=cand["full"], registry=person_registry
                )
                if not summary["error"] and action != "skip"
                else None
            )
            if patched is not None:
                inferred_et = _infer_missing_event_time(cand["raw"], patched, str(p.get("content", "")))
                if inferred_et:
                    patched = _apply_frontmatter_updates(patched, {"event_time": inferred_et}, registry=person_registry)
            if summary["error"]:
                info["reason"] = "去重检查未完成，为避免覆盖原文改为追加到末尾"
                _retarget(store, p, cand, "append", body_appendix)
            elif action == "skip":
                # Unchecked by default; if the user still ticks it, it only appends.
                info["action"] = "skip"
                summary["skipped"] += 1
                _retarget(store, p, cand, "append", body_appendix)
            elif patched is not None:
                info["patched"] = True
                _retarget(store, p, cand, "update", patched)
            elif cand["full"] and not cand["has_private"] and merged.startswith("---") and REDACTED_MARKER not in merged:
                final_merged = normalize_frontmatter_people(merged, registry=person_registry)
                inferred_et = _infer_missing_event_time(cand["raw"], final_merged, str(p.get("content", "")))
                if inferred_et:
                    final_merged = _apply_frontmatter_updates(final_merged, {"event_time": inferred_et}, registry=person_registry)
                _retarget(store, p, cand, "update", final_merged)
            else:
                note = (
                    "原文含私密段落或篇幅较长，改为追加到末尾以免覆盖原文"
                    if (cand["has_private"] or not cand["full"])
                    else "没有得到可用的合并结果，改为追加到末尾以免覆盖原文"
                )
                info["reason"] = _with_note(reason, note)
                _retarget(store, p, cand, "append", body_appendix)
            p["dedup"] = info
            continue

        if summary["error"]:
            continue  # new-file proposals stay exactly as extracted

        cands = {c["path"]: c for c in item["candidates"]}
        target = str(decision.get("target_path") or "").strip()
        info = {
            "action": action,
            "reason": reason,
            "candidates": [_candidate_summary(c) for c in item["candidates"]],
            "original_path": p["path"],
            "target_path": "",
            "backfill": False,
            "blind_update": False,
        }

        if action == "store":
            p["dedup"] = info
            continue

        cand = cands.get(target)
        if cand is None:
            info["action"] = "store"
            info["reason"] = _with_note(reason, "模型给出的目标不在召回候选中，保留为新建")
            p["dedup"] = info
            continue
        info["target_path"] = target
        info["backfill"] = cand["backfill"]

        if action == "skip":
            summary["skipped"] += 1
            p["dedup"] = info
            continue

        if target in claimed:
            info["action"] = "store"
            info["target_path"] = ""
            info["reason"] = _with_note(reason, "同一目标已被本批另一条提案改写，保留为新建")
            p["dedup"] = info
            continue

        if action == "update" and cand["backfill"]:
            action = info["action"] = "merge"

        patched = _apply_section_patches(
            cand["raw"], patches, fm_updates, allow_replace=cand["full"], registry=person_registry
        )
        if patched is not None:
            inferred_et = _infer_missing_event_time(cand["raw"], patched, str(p.get("content", "")))
            if inferred_et:
                patched = _apply_frontmatter_updates(patched, {"event_time": inferred_et}, registry=person_registry)
            info["patched"] = True
            _retarget(store, p, cand, "update", patched)
        elif cand["full"] and not cand["has_private"] and merged.startswith("---") and REDACTED_MARKER not in merged:
            final_merged = normalize_frontmatter_people(merged, registry=person_registry)
            inferred_et = _infer_missing_event_time(cand["raw"], final_merged, str(p.get("content", "")))
            if inferred_et:
                final_merged = _apply_frontmatter_updates(final_merged, {"event_time": inferred_et}, registry=person_registry)
            _retarget(store, p, cand, "update", final_merged)
        else:
            note = (
                "目标含私密段落或篇幅较长，改为追加到末尾以免丢失原文"
                if (cand["has_private"] or not cand["full"])
                else "合并结果格式无效，改为追加到末尾"
            )
            info["reason"] = _with_note(reason, note)
            _retarget(store, p, cand, "append", body_appendix)
        claimed.add(target)
        summary["redirected"] += 1
        p["dedup"] = info

    return proposals, summary
