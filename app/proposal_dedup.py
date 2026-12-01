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

import json
import re
from typing import Any, Awaitable, Callable

from .memory_store import PRIVATE_BLOCK_RE, MemoryDoc, MemoryStore, _stringify_date, parse_markdown_doc
from .search_index import hybrid_search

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
- 只能选 merge（把提案中的新信息融合进原文，输出完整 merged_content）或 skip（原文已经包含提案的全部信息）；不要选 store 或 update；
- 融合时以原文为底稿：原文的 frontmatter、人物、情绪、细节一律保留，只补充或修正提案里确实新增的信息。

## merged_content 要求（update / merge 时必填）
- 必须是目标候选文件的**完整新版本**：保留原 YAML frontmatter 的全部字段（id、privacy、people、emotions 等），只在需要时修改或补充字段（例如 importance、emotions、people 取并集）；正文融合新旧内容，不得删除候选中仍然成立的信息。
- 只能改写候选中 `full: true` 的文件；`full: false` 的候选只能选 store、skip，或者 merge 且 merged_content 留空（系统会把新内容追加到该文件末尾）。
- 使用与候选文件相同的语言和 Markdown 结构。

## 输出格式
仅输出纯 JSON，不要任何解释或代码块修饰：
{
  "decisions": [
    {
      "proposal_id": "提案 id",
      "action": "store|skip|update|merge",
      "target_path": "update/merge/skip 时对应的候选路径，store 时留空",
      "merged_content": "update/merge 时目标文件的完整新内容，其余留空",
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
            if summary["error"]:
                info["reason"] = "去重检查未完成，为避免覆盖原文改为追加到末尾"
                _retarget(store, p, cand, "append", body_appendix)
            elif action == "skip":
                # Unchecked by default; if the user still ticks it, it only appends.
                info["action"] = "skip"
                summary["skipped"] += 1
                _retarget(store, p, cand, "append", body_appendix)
            elif cand["full"] and not cand["has_private"] and merged.startswith("---") and REDACTED_MARKER not in merged:
                _retarget(store, p, cand, "update", merged)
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

        if cand["full"] and not cand["has_private"] and merged.startswith("---") and REDACTED_MARKER not in merged:
            _retarget(store, p, cand, "update", merged)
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
