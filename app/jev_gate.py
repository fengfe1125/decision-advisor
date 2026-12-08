"""JEV gate: classify every proposed change to the core self (``00-核心自我/``) before it
is allowed to rewrite the profile.

Idea adapted from the "JEV gate" of a persona-memory engine (``persona/jev-gate.ts``): a
change to the user's profile is first sorted into one of five kinds, and only the first
three are real changes worth a rewrite.

- ``conflict``        — the new statement contradicts what the file currently says;
- ``boundary_change`` — an existing rule still holds but its scope / exceptions changed;
- ``new_rule``        — a value / boundary / pattern / goal the file does not have yet;
- ``reinforcement``   — the conversation only re-confirms something already written;
- ``none``            — no actual change to the core self.

Only conflict / boundary_change / new_rule trigger a rewrite. Reinforcement and none are
returned folded and unselected, so the user is not interrupted and ``values.md`` is not
rewritten over and over with the same content.

Safety rules enforced in code (never trusted to the LLM):
- The quoted "conflicting original text" must actually appear in the current file; an
  invented quote is dropped and flagged rather than shown as if it were the user's words.
- A new core file has nothing to conflict with: it is ``new_rule`` without an LLM call.
- A file the model may not see (``privacy: sensitive`` without consent) is not sent; the
  proposal is left ``unclassified`` and stays selected, exactly as before this gate.
- Any LLM / parse failure leaves the proposals ``unclassified`` and selected.
- Folding must never lose a new event: when a folded (reinforcement / none) proposal
  carries a concrete new event — reported by the model in ``new_event``, or detected in
  code as newly added lines that contain a date — the event is split out into its own
  ``create 02-经历与感受/<year>/<date>-<title>.md`` proposal, which stays selected. The core
  file itself is still not rewritten.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime
from typing import Any, Awaitable, Callable

from .memory_links import LINK_RE, link_target
from .memory_store import (
    PRIVATE_BLOCK_RE,
    MemoryStore,
    ensure_frontmatter,
    parse_markdown_doc,
    strip_private_blocks,
)

LlmCall = Callable[..., Awaitable[Any]]

CORE_PREFIX = "00-核心自我/"
CHANGE_TYPES = ("conflict", "boundary_change", "new_rule", "reinforcement", "none")
REWRITE_TYPES = {"conflict", "boundary_change", "new_rule"}
QUOTE_TYPES = {"conflict", "boundary_change"}
FOLDED_TYPES = {"reinforcement", "none"}
EVENT_DIR = "02-经历与感受"
EVENT_TEXT_MAX_CHARS = 2000
CURRENT_MAX_CHARS = 6000
PROPOSAL_MAX_CHARS = 4000

JEV_SYSTEM_PROMPT = """你是个人记忆库的「核心自我变更分类器」。用户的核心自我画像（价值观、底线、模式、身份、目标）保存在若干 Markdown 文件中。刚刚从对话里提炼出了若干条【核心自我更新提案】，每条都附带了该文件的【当前原文】与提案的【新版本】和【触发依据】。

请判断每条提案相对当前原文到底带来了哪一类变化（只看实质含义，不看措辞和排版）：
- "conflict"：新信息与原文的某条表述直接矛盾（例如原文说“最看重稳定”，新信息说“现在更看重自由，愿意放弃稳定”）。
- "boundary_change"：原文的某条规则/底线仍然成立，但适用范围、条件或例外发生了变化（例如“绝不加班” → “项目上线周可以加班，其余时间不加班”）。
- "new_rule"：原文中完全没有的新价值观、底线、模式、身份信息或目标。
- "reinforcement"：只是再次确认、举例佐证或换个说法重复原文已有的内容，没有新的含义。
- "none"：对核心自我没有实质变化（例如只是格式调整、情绪化表达、与本文件无关）。

规则：
1. 拿不准是 reinforcement 还是 new_rule 时，问自己：把新版本写入后，未来的顾问会不会因此给出**不同**的建议？不会 → reinforcement。
2. conflict 与 boundary_change 必须在 `conflict_quote` 中**逐字摘抄**当前原文里被矛盾或被改变的那一句（原样复制，不要改写、不要加省略号），否则留空字符串。
3. `new_statement` 用一句话概括新信息（用户这次表达的立场），不超过 60 字。
4. `reason` 用一句话说明判断依据，不超过 80 字。
5. 具体事件不属于核心自我：如果新版本里出现了当前原文没有的、**已经实际发生过的具体事件**（必须有明确时间/日期、人物或真实经过，例如“12 月 2 日某人帮我做了某事，我很惊喜”），无论 change_type 是什么，都把它摘到 `new_event`：`{"date": "YYYY-MM-DD（不知道就留空）", "title": "不超过 20 字的标题", "text": "按用户原意完整复述这件事和当时的感受"}`；如果只是未来设想、创作愿望、目标打算或对价值观/原则的重述（没有独立发生过的事件），`new_event` 必须为 null。

仅输出纯 JSON，不要任何解释或代码块修饰：
{"classifications": [{"proposal_id": "prop_1", "change_type": "conflict", "conflict_quote": "原文中的那一句", "new_statement": "……", "reason": "……", "new_event": null}]}
"""


def is_core_self(proposal: dict[str, Any]) -> bool:
    return str(proposal.get("path", "")).startswith(CORE_PREFIX)


def _jev(change_type: str, *, reason: str = "", quote: str = "", new_statement: str = "", quote_verified: bool | None = None) -> dict[str, Any]:
    rewrite = change_type in REWRITE_TYPES or change_type == "unclassified"
    return {
        "change_type": change_type,
        "triggers_rewrite": rewrite,
        "folded": not rewrite,
        "reason": reason,
        "conflict_quote": quote,
        "quote_verified": quote_verified,
        "new_statement": new_statement,
    }


def _squash(text: str) -> str:
    return re.sub(r"\s+", "", text)


def _clean_quote(quote: str) -> str:
    q = quote.strip().strip("「」“”\"'`")
    return re.sub(r"^(?:[-*+]\s+|\d+[.)、]\s*|#+\s*)", "", q).strip()


def verify_quote(quote: str, current: str) -> str:
    """Return the quote if it really occurs in ``current`` (ignoring whitespace), else ""."""
    q = _clean_quote(quote)
    if len(_squash(q)) < 2:
        return ""
    if q in current or _squash(q) in _squash(current):
        return q
    return ""


def _parse(raw_text: str) -> list[dict[str, Any]]:
    cleaned = raw_text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("no JSON object in JEV response")
    data = json.loads(cleaned[start : end + 1])
    items = data.get("classifications") if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise ValueError("JEV response has no classifications array")
    return [d for d in items if isinstance(d, dict)]


def _summary(proposals: list[dict[str, Any]], error: str | None) -> dict[str, Any]:
    counts = {t: 0 for t in (*CHANGE_TYPES, "unclassified")}
    sections_preserved = 0
    for p in proposals:
        jev = p.get("jev")
        if jev:
            counts[jev["change_type"]] += 1
            sections_preserved += len(jev.get("sections_preserved") or [])
    checked = sum(counts.values())
    folded = counts["reinforcement"] + counts["none"]
    events_split = sum(1 for p in proposals if p.get("split_from"))
    return {
        "checked": checked,
        "folded": folded,
        **counts,
        "events_split": events_split,
        "sections_preserved": sections_preserved,
        "error": error,
    }


# ---------- Core-self overwrite protection (prevent silent loss of existing sections) ----------

_H2_SPLIT_RE = re.compile(r"(?m)^##[ \t]+(.+?)\s*$")
_H3_SPLIT_RE = re.compile(r"(?m)^###[ \t]+(.+?)\s*$")
_FRONTMATTER_RAW_RE = re.compile(r"^---\s*\n.*?\n---\s*\n?", re.DOTALL)
_REDACTED_MARKER = "[已根据本地隐私规则隐藏]"


def _split_frontmatter_raw(text: str) -> tuple[str, str]:
    m = _FRONTMATTER_RAW_RE.match(text)
    if not m:
        return "", text
    return m.group(0).rstrip("\n"), text[m.end() :]


def _split_top_sections(body: str) -> tuple[str, list[tuple[str, str]]]:
    """Split markdown body by its primary section heading level (``## `` if present, else ``### ``).
    Returns ``(preamble, [(heading_title, full_section_block), ...])``.
    """
    matches = list(_H2_SPLIT_RE.finditer(body))
    if not matches:
        matches = list(_H3_SPLIT_RE.finditer(body))
    if not matches:
        return body.strip(), []
    preamble = body[: matches[0].start()].strip()
    sections: list[tuple[str, str]] = []
    for idx, m in enumerate(matches):
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(body)
        title = m.group(1).strip()
        block = body[m.start() : end].strip()
        sections.append((title, block))
    return preamble, sections


def _norm_heading(title: str) -> str:
    return re.sub(r"[\s：:（）()\-—·]+", "", title).lower()


def _substantive_lines(block: str) -> list[str]:
    out: list[str] = []
    for ln in block.splitlines()[1:]:
        s = ln.strip()
        if not s or s.startswith("关联") or s.startswith("经历参照"):
            continue
        sq = _squash(s.lstrip("-*+•> "))
        if len(sq) >= 6:
            out.append(sq)
    return out


def _char_bigrams(text: str) -> set[str]:
    sq = _squash(text)
    if len(sq) < 2:
        return {sq} if sq else set()
    return {sq[i : i + 2] for i in range(len(sq) - 1)}


def _bigram_coverage(src: str, dst: str) -> float:
    """Fraction of ``src``'s character bigrams that also appear in ``dst``."""
    a = _char_bigrams(src)
    if not a:
        return 1.0
    b = _char_bigrams(dst)
    return len(a & b) / len(a)


def _section_content_retained(block: str, target_text: str) -> bool:
    """Return True if at least half of ``block``'s substantive lines still appear (or are expanded) in ``target_text``."""
    target_sq = _squash(target_text)
    lines = _substantive_lines(block)
    if not lines:
        return True
    kept = sum(1 for ln in lines if ln in target_sq or _bigram_coverage(ln, target_sq) >= 0.65)
    return kept >= max(1, (len(lines) + 1) // 2)


def _section_retained(title: str, block: str, new_body: str, new_titles: set[str]) -> bool:
    if _norm_heading(title) in new_titles:
        return True
    return _section_content_retained(block, new_body)


_LINK_LINE_RE = re.compile(r"^(?P<prefix>(?:[-*+]\s*)?(?:关联(?:记忆|经历|决策|讨论|关系)|经历参照)[：:])\s*(?P<rest>.*)$")
_ANCHOR_NUM_RE = re.compile(r"\d+(?:,\d{3})*(?:\.\d+)?(?:\s*(?:元|块|万|千|百|%|年|月|日|号|天|周|小时|分钟|版|件|张|次|圈))?")


def _extract_concrete_anchors(text: str) -> set[str]:
    """Extract numeric/date/amount anchors from a core-self rule so rewrites never silently drop them."""
    plain = LINK_RE.sub("", text)
    return {re.sub(r"[\s,]+", "", m.group(0)) for m in _ANCHOR_NUM_RE.finditer(plain) if m.group(0).strip()}


def _split_section_items(body_lines: list[str]) -> tuple[list[str], list[str]]:
    """Split a section's body lines into logical content items (bullet items or paragraphs)
    and trailing/inline relation link lines."""
    items: list[str] = []
    link_lines: list[str] = []
    para_buf: list[str] = []

    def flush_para() -> None:
        if para_buf:
            items.append("\n".join(para_buf).strip())
            para_buf.clear()

    for ln in body_lines:
        s = ln.strip()
        if not s:
            flush_para()
            continue
        if _LINK_LINE_RE.match(s):
            flush_para()
            link_lines.append(s)
            continue
        if re.match(r"^[-*+•]\s+", s):
            flush_para()
            items.append(s)
            continue
        para_buf.append(ln.rstrip())
    flush_para()
    return items, link_lines


def _consolidate_link_lines(link_lines: list[str]) -> list[str]:
    """Deduplicate wikilinks across relation link lines while preserving order and prefix style."""
    if not link_lines:
        return []
    seen_targets: set[str] = set()
    ordered_links: list[str] = []
    first_prefix = ""
    extras: list[str] = []
    for ln in link_lines:
        m = _LINK_LINE_RE.match(ln.strip())
        if not m:
            if ln.strip() not in extras:
                extras.append(ln.strip())
            continue
        if not first_prefix:
            first_prefix = m.group("prefix")
        rest = m.group("rest")
        found = LINK_RE.findall(rest)
        if not found:
            if ln.strip() not in extras:
                extras.append(ln.strip())
            continue
        for raw in found:
            norm = link_target(raw)
            if norm and norm not in seen_targets:
                seen_targets.add(norm)
                ordered_links.append(f"[[{raw}]]")
    out: list[str] = []
    if ordered_links:
        out.append(f"{first_prefix or '- 关联记忆：'}{'、'.join(ordered_links)}")
    out.extend(extras)
    return out


def _dedup_links_in_body(body: str) -> str:
    """Deduplicate repeated wikilinks on relation lines inside each section of a core-self doc."""
    preamble, secs = _split_top_sections(body)
    if not secs:
        lines = body.splitlines()
        out_lines: list[str] = []
        link_buf: list[str] = []
        for ln in lines:
            if _LINK_LINE_RE.match(ln.strip()):
                link_buf.append(ln.strip())
            else:
                if link_buf:
                    out_lines.extend(_consolidate_link_lines(link_buf))
                    link_buf.clear()
                out_lines.append(ln)
        if link_buf:
            out_lines.extend(_consolidate_link_lines(link_buf))
        return "\n".join(out_lines)

    rebuilt_secs: list[str] = []
    for _, blk in secs:
        lines = blk.splitlines()
        if len(lines) <= 1:
            rebuilt_secs.append(blk)
            continue
        heading = lines[0]
        body_lines = lines[1:]
        link_indices = [i for i, ln in enumerate(body_lines) if _LINK_LINE_RE.match(ln.strip())]
        if not link_indices:
            rebuilt_secs.append(blk)
            continue
        raw_links = [body_lines[i].strip() for i in link_indices]
        consolidated = _consolidate_link_lines(raw_links)
        if consolidated == raw_links:
            rebuilt_secs.append(blk)
            continue
        non_link_lines = [ln for i, ln in enumerate(body_lines) if i not in set(link_indices)]
        while non_link_lines and not non_link_lines[-1].strip():
            non_link_lines.pop()
        is_bullet_section = any(re.match(r"^[-*+•]\s+", ln.strip()) for ln in non_link_lines)
        sep = "\n" if is_bullet_section else "\n\n"
        sec_text = "\n".join([heading, *non_link_lines]).rstrip()
        if consolidated:
            sec_text = f"{sec_text}{sep}" + "\n".join(consolidated)
        rebuilt_secs.append(sec_text)

    parts = ([preamble] if preamble else []) + rebuilt_secs
    return "\n\n".join(p for p in parts if p).strip()


def _section_anchors_retained(old_block: str, new_block: str) -> bool:
    """Return True if all concrete numeric/date/amount anchors from ``old_block`` survive in ``new_block``."""
    old_anchors = _extract_concrete_anchors(old_block)
    if not old_anchors:
        return True
    new_sq = re.sub(r"[\s,]+", "", LINK_RE.sub("", new_block))
    return all(a in new_sq for a in old_anchors)


def _merge_same_heading_section(old_block: str, new_block: str) -> str:
    """Preserve existing paragraphs/rules inside a same-titled section and append genuinely new lines,
    while replacing (rather than duplicating) paragraphs that were merely expanded/rephrased —
    never silently dropping concrete numeric/date anchors or creating duplicate wikilinks."""
    old_lines_all = old_block.strip().splitlines()
    if not old_lines_all:
        return new_block.strip()
    heading = old_lines_all[0]
    old_items, old_links = _split_section_items(old_lines_all[1:])
    new_items, new_links = _split_section_items(new_block.strip().splitlines()[1:])

    merged_items = list(old_items)
    for np in new_items:
        s = np.strip()
        np_sq = _squash(s.lstrip("-*+•> "))
        if not np_sq:
            continue
        old_joined_sq = _squash("\n".join(merged_items))
        if np_sq in old_joined_sq:
            continue

        # Check if this new item is an expansion or paraphrase of an existing item
        matched_idx: int | None = None
        best_cov = 0.0
        for idx, op in enumerate(merged_items):
            cov_old_in_new = _bigram_coverage(op, np)
            cov_new_in_old = _bigram_coverage(np, op)
            score = max(cov_old_in_new, cov_new_in_old)
            if score >= 0.65 and score > best_cov:
                best_cov = score
                matched_idx = idx

        if matched_idx is not None:
            op = merged_items[matched_idx]
            # Replace only when the new item preserves most of the old item AND keeps its concrete anchors
            if (
                _bigram_coverage(op, np) >= 0.65
                and len(_squash(np)) >= len(_squash(op))
                and _section_anchors_retained(op, np)
            ):
                merged_items[matched_idx] = np
            elif not _section_anchors_retained(np, op) and _bigram_coverage(np, op) < 0.85:
                # New item adds distinct concrete anchors not in old item: keep both
                merged_items.append(np)
            continue

        merged_items.append(np)

    tail_links = _consolidate_link_lines(old_links + new_links)
    is_bullet_section = any(re.match(r"^[-*+•]\s+", it.strip()) for it in merged_items)
    if is_bullet_section:
        body_lines = [heading, *merged_items, *tail_links]
        return "\n".join(p for p in body_lines if p).strip()
    parts = [heading] + merged_items
    if tail_links:
        parts.append("\n".join(tail_links))
    return "\n\n".join(p for p in parts if p).strip()


def _section_affected_by_quote(block: str, quote: str) -> bool:
    if not quote:
        return False
    return _squash(quote) in _squash(block)


def _guard_note(jev: dict[str, Any], preserved: list[str]) -> str:
    if jev.get("private_unaligned"):
        return "原文含私密段，改写无法与之对齐：已保留原文，只追加了新增小节，这条修改请手动核对"
    return f"已自动保留原有小节：{'、'.join(preserved[:3])}"


def _protect_core_proposal(
    store: MemoryStore,
    proposal: dict[str, Any],
    current_raw: str,
    change_type: str,
    *,
    conflict_quote: str = "",
) -> list[str]:
    """Guard an existing ``00-核心自我/`` update from silently dropping frontmatter, private
    blocks, or unrelated existing ``##``/``###`` sections (across ``new_rule``, ``unclassified``,
    ``conflict``, and ``boundary_change``).
    Returns the list of preserved section titles (empty if no sections had to be restored).
    """
    if proposal.get("action") != "update":
        return []
    new_raw = str(proposal.get("content") or "")
    if not new_raw.strip() or not current_raw.strip():
        return []

    cur_fm, cur_body = _split_frontmatter_raw(current_raw)
    new_fm, new_body = _split_frontmatter_raw(new_raw)
    changed = False

    # 1. Never drop existing YAML frontmatter or corrupt <private> blocks.
    final_fm = new_fm or cur_fm
    if not new_fm and cur_fm:
        changed = True

    cur_privates = PRIVATE_BLOCK_RE.findall(current_raw)
    if (
        cur_privates
        and not PRIVATE_BLOCK_RE.search(new_body)
        and new_body.count(_REDACTED_MARKER) == len(cur_privates)
    ):
        # The model only ever sees the redacted file, so it copies one placeholder per block.
        # When they line up, put each original block back where it stood and keep the rewrite
        # (a conflict / boundary_change must still change the rule it targets).
        originals = iter(cur_privates)
        new_body = re.sub(re.escape(_REDACTED_MARKER), lambda _m: next(originals), new_body)
        changed = True
    elif cur_privates and (_REDACTED_MARKER in new_body or not PRIVATE_BLOCK_RE.search(new_body)):
        # Placeholders missing or out of step: the rewrite cannot be merged without risking the
        # private text, so keep the current body, append only brand-new sections, and say so.
        if isinstance(proposal.get("jev"), dict):
            proposal["jev"]["private_unaligned"] = True
        _, cur_secs = _split_top_sections(cur_body)
        _, new_secs = _split_top_sections(new_body)
        cur_titles = {_norm_heading(t) for t, _ in cur_secs}
        extra = [blk for t, blk in new_secs if _norm_heading(t) not in cur_titles and _REDACTED_MARKER not in blk]
        if not extra and _REDACTED_MARKER not in new_body:
            added = _added_lines(new_raw, current_raw)
            if added:
                extra = ["\n".join(added)]
        merged_body = cur_body.strip() + ("\n\n" + "\n\n".join(extra) if extra else "")
        final_content = (f"{final_fm}\n\n{merged_body}\n" if final_fm else f"{merged_body}\n")
        proposal["content"] = final_content
        proposal["diff"] = store.compute_diff(proposal["path"], final_content, "update")
        return [t for t, _ in cur_secs] or ["<private>"]

    # 2. Protect unrelated existing sections (supports both `##` and `###` primary headings).
    # - For `new_rule` / `unclassified`: keep every missing old section AND protect same-titled
    #   sections whose old substantive lines were overwritten instead of appended to.
    # - For `conflict` / `boundary_change`: keep every old section that is NOT affected by
    #   `conflict_quote` and was silently omitted from the new version.
    preserved_titles: list[str] = []
    final_body = new_body.strip()
    if change_type in {"new_rule", "unclassified", "conflict", "boundary_change"}:
        cur_pre, cur_secs = _split_top_sections(cur_body)
        new_pre, new_secs = _split_top_sections(new_body)
        new_by_norm: dict[str, tuple[str, str]] = {_norm_heading(t): (t, blk) for t, blk in new_secs}
        new_titles = set(new_by_norm.keys())

        missing_blocks: list[str] = []
        merged_new_secs: list[tuple[str, str]] = list(new_secs)

        for title, block in cur_secs:
            norm_t = _norm_heading(title)
            if norm_t in new_by_norm:
                # Same heading exists in both old and new. For additive updates (`new_rule` /
                # `unclassified`), prevent replacing existing core patterns/rules with only a
                # new tip or coping strategy.
                if change_type in {"new_rule", "unclassified"}:
                    _, new_blk = new_by_norm[norm_t]
                    if not _section_content_retained(block, new_blk) or not _section_anchors_retained(block, new_blk):
                        merged_blk = _merge_same_heading_section(block, new_blk)
                        merged_new_secs = [
                            (t, merged_blk if _norm_heading(t) == norm_t else b)
                            for t, b in merged_new_secs
                        ]
                        preserved_titles.append(title)
                continue

            # Section title is missing from new version.
            if change_type in QUOTE_TYPES:
                # Allow replacing/removing the specific section that held the conflicting quote.
                if _section_affected_by_quote(block, conflict_quote):
                    continue
                # If no verified quote matched any section and only one old section existed,
                # allow the rewrite to supersede that single section.
                if not conflict_quote and len(cur_secs) <= 1:
                    continue

            if not _section_retained(title, block, new_body, new_titles):
                missing_blocks.append(block)
                preserved_titles.append(title)

        if missing_blocks or preserved_titles:
            parts: list[str] = []
            preamble = new_pre or cur_pre
            if preamble:
                parts.append(preamble)
            parts.extend(missing_blocks)
            parts.extend(blk for _, blk in merged_new_secs)
            if not merged_new_secs and new_body.strip():
                parts.append(new_body.strip())
            final_body = "\n\n".join(p for p in parts if p).strip()
            changed = True

    deduped_body = _dedup_links_in_body(final_body)
    if deduped_body != final_body:
        final_body = deduped_body
        changed = True

    if changed:
        final_content = f"{final_fm}\n\n{final_body}\n" if final_fm else f"{final_body}\n"
        final_content = ensure_frontmatter(
            proposal["path"],
            final_content,
            title=str(proposal.get("title") or ""),
            privacy=str(proposal.get("privacy") or "private"),
        )
        proposal["content"] = final_content
        proposal["diff"] = store.compute_diff(proposal["path"], final_content, "update")
    return preserved_titles


# ---------- Event salvage for folded proposals ----------

_FRONTMATTER = re.compile(r"^---\s*\n.*?\n---\s*\n?", re.DOTALL)
_DATE = re.compile(r"(\d{4})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})\s*日?")
_UNSAFE_NAME = re.compile(r"[\\/:*?\"<>|#\[\]\s]+")


def _body(text: str) -> str:
    return _FRONTMATTER.sub("", text, count=1)


def _find_date(text: str) -> str:
    for m in _DATE.finditer(text):
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
        except ValueError:
            continue
    return ""


def _added_lines(new_version: str, current: str) -> list[str]:
    """Lines of the proposal body that do not occur anywhere in the current file."""
    seen = _squash(_body(current))
    out = []
    for line in _body(strip_private_blocks(new_version)).splitlines():
        sq = _squash(line)
        if sq and sq.strip("#-*>|") and sq not in seen:
            out.append(line.rstrip())
    return out


_ASPIRATION_ONLY_RE = re.compile(
    r"(?:我想|我希望|我打算|我准备|我想做|想要|更看重|原则|底线|目标是|想辨认|想尝试|以后想|希望能)"
)
_CONCRETE_PAST_EVENT_RE = re.compile(
    r"(?:\d{4}[-/.年]\d{1,2}|\d{1,2}\s*月\s*\d{1,2}\s*[日号]|今天|昨天|前天|上周|上个月|去年|前年|那天|当时|那次|入职|摔伤|见面|喝咖啡|聊了|问我|约我|帮我|给了|收到|交付|赶回|垫了|去了|买了|发了|打了|吵了|辞职|签了|面试|复盘时)"
)


def _looks_like_real_event(event: dict[str, str]) -> bool:
    """Reject abstract aspirations, future plans, or value restatements that have no concrete
    past happening (prevents JEV folding from fabricating empty `(待补充)` experience files)."""
    text = (event.get("text") or "").strip()
    title = (event.get("title") or "").strip()
    if event.get("date"):
        return True
    combined = f"{title} {LINK_RE.sub('', text)}"
    has_past = bool(_CONCRETE_PAST_EVENT_RE.search(combined))
    if has_past:
        return True
    if _ASPIRATION_ONLY_RE.search(combined):
        return False
    # Without an explicit date or past-event verb/time marker, short abstract lines are not events
    return len(_squash(LINK_RE.sub("", text))) >= 45


def _detect_event(proposal: dict[str, Any], current: str, reported: Any) -> dict[str, str] | None:
    """The new event a folded proposal carries, from the model's ``new_event`` or, failing
    that, from newly added lines that contain a date (a concrete, dated happening)."""
    if isinstance(reported, dict) and str(reported.get("text") or "").strip():
        text = str(reported["text"]).strip()
        cand = {
            "date": _find_date(str(reported.get("date") or "")) or _find_date(text),
            "title": str(reported.get("title") or "").strip(),
            "text": text,
        }
        if _looks_like_real_event(cand):
            return cand
        return None
    added = _added_lines(str(proposal.get("content", "")), current)
    when = _find_date("\n".join(added))
    if not when:
        return None
    heading = next((ln.lstrip("#").strip() for ln in added if ln.lstrip().startswith("#")), "")
    body = [ln for ln in added if not ln.lstrip().startswith("#")] or added
    return {"date": when, "title": heading, "text": "\n".join(body).strip()}


def _event_title(event: dict[str, str]) -> str:
    title = _DATE.sub("", event.get("title") or "").strip(" ：:-—·，,。")
    if not title:
        first = _DATE.sub("", event["text"].splitlines()[0]).lstrip("-*>#0123456789.、) ").strip(" ：:-—，,。")
        title = first[:20]
    return title or "新经历"


def _event_proposal(store: MemoryStore, source: dict[str, Any], event: dict[str, str], taken: set[str]) -> dict[str, Any]:
    today = datetime.now().strftime("%Y-%m-%d")
    when = event.get("date") or today
    title = _event_title(event)
    slug = _UNSAFE_NAME.sub("-", title).strip("-")[:30] or "新经历"
    rel = f"{EVENT_DIR}/{when[:4]}/{when}-{slug}.md"
    n = 2
    while rel in taken or store.resolve_safe_path(rel).exists():
        rel = f"{EVENT_DIR}/{when[:4]}/{when}-{slug}-{n}.md"
        n += 1
    privacy = str(source.get("privacy") or "private")
    core_link = str(source["path"]).removesuffix(".md")
    text = event["text"][:EVENT_TEXT_MAX_CHARS]
    content = (
        "---\n"
        f"id: evt_{when.replace('-', '')}_{slug}\n"
        f"title: {json.dumps(title, ensure_ascii=False)}\n"
        f"event_time: {when}\n"
        f"recorded_at: {today}\n"
        "type: 经历\n"
        f"importance: {int(source.get('importance') or 6)}\n"
        "people: []\n"
        "emotions: []\n"
        f"privacy: {privacy}\n"
        "source: chat\n"
        "---\n\n"
        f"# {title}\n\n"
        f"## 发生了什么\n{text}\n\n"
        "## 我当时怎么想 & 什么感受\n（待补充）\n\n"
        "## 现在回看\n（待补充）\n\n"
        f"## 关键观察 (Observations)\n- [事件] {title}\n\n"
        f"## 关联记忆 (Relations)\n- [[{core_link}]]\n"
    )
    return {
        "id": f"{source['id']}_event",
        "action": "create",
        "path": rel,
        "exists": False,
        "level": store.infer_write_level(rel, "create"),
        "title": title,
        "summary": f"从「{source['path']}」的折叠更新中拆出的新经历：{title}",
        "importance": int(source.get("importance") or 6),
        "emotions": [],
        "relations": [core_link],
        "privacy": privacy,
        "evidence": str(source.get("evidence") or ""),
        "content": content,
        "diff": "",
        "dedup": None,
        "jev": None,
        "source_message_ids": list(source.get("source_message_ids") or []),
        "split_from": source["id"],
    }


def _salvage_events(
    store: MemoryStore,
    proposals: list[dict[str, Any]],
    found: dict[str, tuple[dict[str, Any], str, Any]],
) -> list[dict[str, Any]]:
    """Insert an experience-file proposal right after every folded core proposal that
    carries a new event, unless the extraction already proposed a file for that day."""
    if not found:
        return proposals
    taken = {str(p.get("path", "")) for p in proposals}
    out: list[dict[str, Any]] = []
    for p in proposals:
        out.append(p)
        if p["id"] not in found or not (p.get("jev") or {}).get("folded"):
            continue
        _, current, reported = found[p["id"]]
        event = _detect_event(p, current, reported)
        if not event:
            continue
        when = event.get("date") or ""
        already = any(
            str(o.get("path", "")).startswith(f"{EVENT_DIR}/") and when and _file_name(o).startswith(when)
            for o in proposals
        )
        if already:
            continue
        # Skip if another non-folded proposal in this same batch (e.g. goals.md or a new event)
        # already covers this text, preventing duplicate synthetic experience files.
        ev_plain = LINK_RE.sub("", event.get("text") or "").strip()
        covered_in_batch = any(
            o is not p
            and not (o.get("jev") or {}).get("folded")
            and (o.get("dedup") or {}).get("action") != "skip"
            and _bigram_coverage(ev_plain, LINK_RE.sub("", str(o.get("content") or ""))) >= 0.45
            for o in proposals
        )
        if covered_in_batch:
            continue
        extra = _event_proposal(store, p, event, taken)
        taken.add(extra["path"])
        p["jev"]["event_split_to"] = extra["path"]
        out.append(extra)
    return out


def _file_name(proposal: dict[str, Any]) -> str:
    return str(proposal.get("path", "")).rsplit("/", 1)[-1]


async def classify_core_changes(
    store: MemoryStore,
    proposals: list[dict[str, Any]],
    *,
    provider: Any,
    llm: LlmCall,
    allow_sensitive: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """Attach ``jev`` to every core-self proposal (in place) and return a summary.

    Proposals outside ``00-核心自我/`` are untouched (``jev`` stays ``None``). Returns
    ``(proposals, None)`` when there is no core-self proposal at all.
    """
    for p in proposals:
        p.setdefault("jev", None)
    core = [p for p in proposals if is_core_self(p)]
    if not core:
        return proposals, None

    pending: list[tuple[dict[str, Any], str, str]] = []
    for p in core:
        path = p["path"]
        try:
            doc = store.read_doc(path) if p.get("exists") else None
        except (FileNotFoundError, ValueError, RuntimeError):
            doc = None
        if doc is None:
            p["content"] = ensure_frontmatter(
                path,
                str(p.get("content") or ""),
                title=str(p.get("title") or ""),
                privacy=str(p.get("privacy") or "private"),
            )
            p["jev"] = _jev("new_rule", reason="核心自我中还没有这个文件，属于新增内容")
            continue
        if doc.privacy == "sensitive" and not allow_sensitive:
            p["jev"] = _jev("unclassified", reason="原文为敏感级，未发送给模型分类，请人工核对")
            continue
        pending.append((p, store.sanitize_for_llm(doc, allow_sensitive=allow_sensitive), doc.raw))

    error: str | None = None
    if pending:
        items = [
            {
                "proposal_id": p["id"],
                "path": p["path"],
                "current_text": current[:CURRENT_MAX_CHARS],
                "current_truncated": len(current) > CURRENT_MAX_CHARS,
                "proposal_summary": p.get("summary", ""),
                "evidence": p.get("evidence", ""),
                "new_version": str(p.get("content", ""))[:PROPOSAL_MAX_CHARS],
            }
            for p, current, _ in pending
        ]
        user_msg = "请对下面每条核心自我更新提案分类，严格返回 JSON：\n\n" + json.dumps(
            {"proposals": items}, ensure_ascii=False, indent=1
        )
        by_id: dict[str, dict[str, Any]] = {}
        found: dict[str, tuple[dict[str, Any], str, Any]] = {}
        try:
            result = await llm(
                provider,
                JEV_SYSTEM_PROMPT,
                [{"role": "user", "content": user_msg}],
                temperature=0.1,
                max_tokens=2048,
                timeout=90.0,
                reasoning_effort="auto",
            )
            by_id = {str(d.get("proposal_id")): d for d in _parse(result.content)}
        except Exception as exc:  # noqa: BLE001 - the gate must never break extraction
            error = f"核心自我变化分类未完成，已按原提案保留：{str(exc)[:160]}"

        for p, current, raw_current in pending:
            d = by_id.get(p["id"])
            change_type = str(d.get("change_type", "")).strip().lower() if d else ""
            if change_type not in CHANGE_TYPES:
                p["jev"] = _jev("unclassified", reason="分类结果缺失，请人工核对")
                preserved = _protect_core_proposal(store, p, raw_current, "unclassified")
                if preserved:
                    p["jev"]["sections_preserved"] = preserved
                    p["jev"]["reason"] = f"分类结果缺失，请人工核对（{_guard_note(p['jev'], preserved)}）"
                continue
            reason = str(d.get("reason") or "")[:200]
            new_statement = str(d.get("new_statement") or "")[:200]
            quote, verified = "", None
            if change_type in QUOTE_TYPES:
                raw_quote = str(d.get("conflict_quote") or "")
                quote = verify_quote(raw_quote, current)
                verified = bool(quote)
            p["jev"] = _jev(change_type, reason=reason, quote=quote, new_statement=new_statement, quote_verified=verified)
            if change_type in REWRITE_TYPES:
                preserved = _protect_core_proposal(
                    store,
                    p,
                    raw_current,
                    change_type,
                    conflict_quote=quote if verified else "",
                )
                if preserved:
                    p["jev"]["sections_preserved"] = preserved
                    note = _guard_note(p["jev"], preserved)
                    p["jev"]["reason"] = f"{reason}（{note}）" if reason else note
            if change_type in FOLDED_TYPES:
                found[p["id"]] = (p, current, d.get("new_event"))

        proposals[:] = _salvage_events(store, proposals, found)

    return proposals, _summary(proposals, error)


# ---------- Deterministic Core-Self Placement Escalation ----------

_BOUNDARY_SIGNAL_RE = re.compile(
    r"(?:"
    r"(?:必须|都得|得先)[^，。！？]{1,20}(?:写进|落到|落在)[^，。！？]{0,10}(?:确认书|合同|书面|协议)[^。！？]{0,12}(?:才签|才接)?"
    r"|(?:才签|不会签|就不签|不接岗|不会接|绝不接|我不接|绝不)"
    r"|(?:口头说[^，。！？]{0,12}(?:不行|不算|不接受))"
    r"|(?:不(?:想|愿|会|能)(?:拿|动用)[^，。！？]{1,20}(?:垫|付|花|用))"
    r"|(?:哪怕|就算|即使)[^，。！？]{1,22}也(?:不会|不想|不愿|不能|不接|不签|不动)"
    r"|(?:只要[^，。！？]{1,22}就(?:不接|不签|不会|不行))"
    r"|(?:这是我的(?:红线|底线)|(?:红线|底线)是)"
    r")"
)

_PATTERN_SIGNAL_RE = re.compile(
    r"(?:"
    r"(?:总是|习惯|一般都|通常会?)先[^，。！？]{2,24}"
    r"|(?:每次|只要|碰到|遇到)[^，。！？]{2,22}(?:就会|我就|都容易|就容易|通常会|总是)"
    r"|一(?:聊到|提到|听到|看到|说|问)[^。！？]{1,28}(?:我就|就)(?:听成|容易|开始|转去|转回|拖到|松口|报|想)"
    r"|越[^，。！？]{1,14}越(?:容易|爱|想|会)"
    r"|(?:先用|喜欢先在)[^，。！？]{1,16}(?:表格|表|方格纸|纸上?)[^，。！？]{0,14}(?:算|列|标)"
    r")"
)

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？!?])\s*|\n+")


def _extract_matching_sentences(user_texts: list[str], pattern: re.Pattern[str]) -> list[str]:
    """Extract 1-2 original user sentences matching ``pattern`` (including adjacent context when short)."""
    hits: list[str] = []
    seen: set[str] = set()
    for text in user_texts:
        sents = [s.strip() for s in _SENTENCE_SPLIT_RE.split(text or "") if s.strip()]
        for idx, s in enumerate(sents):
            if not pattern.search(s):
                continue
            snippet = s
            # If the matching sentence is very short (e.g. "我才签。"), include the preceding clause.
            if len(snippet) < 16 and idx > 0:
                snippet = sents[idx - 1] + snippet
            if idx + 1 < len(sents) and len(sents[idx + 1]) <= 20 and pattern.search(sents[idx + 1]):
                snippet = snippet + sents[idx + 1]
            sq = _squash(snippet)
            if sq and sq not in seen:
                seen.add(sq)
                hits.append(snippet[:220])
            if len(hits) >= 2:
                return hits
    return hits


def _build_core_escalation_proposal(
    store: MemoryStore,
    *,
    target_path: str,
    section_title: str,
    body_text: str,
    evidence: str,
    source_paths: list[str],
    existing_ids: set[str],
    source_message_ids: list[int],
) -> dict[str, Any] | None:
    try:
        doc = store.read_doc(target_path)
        current_raw = doc.raw
        exists = True
    except (FileNotFoundError, ValueError, RuntimeError):
        current_raw = ""
        exists = False

    # Skip if the core file already covers this statement (zero duplicate noise).
    if current_raw and _bigram_coverage(body_text, current_raw) >= 0.55:
        return None

    link_lines = "\n".join(f"关联记忆：[[{p[:-3] if p.endswith('.md') else p}]]" for p in source_paths[:2])
    new_section = f"## {section_title}\n\n{body_text}" + (f"\n\n{link_lines}" if link_lines else "")

    if exists and current_raw.strip():
        merged = current_raw.rstrip() + "\n\n" + new_section + "\n"
        content = ensure_frontmatter(target_path, merged, privacy="private")
        action = "update"
    else:
        content = ensure_frontmatter(target_path, new_section + "\n", privacy="private")
        action = "create"

    pid_num = 1
    while f"prop_core_{pid_num}" in existing_ids:
        pid_num += 1
    pid = f"prop_core_{pid_num}"
    existing_ids.add(pid)

    return {
        "id": pid,
        "action": action,
        "path": target_path,
        "exists": exists,
        "level": 3,
        "title": section_title,
        "summary": f"同步沉淀至核心自我：{body_text[:100]}",
        "importance": 8,
        "emotions": [],
        "relations": [p[:-3] if p.endswith(".md") else p for p in source_paths[:2]],
        "privacy": "private",
        "evidence": evidence[:240],
        "content": content,
        "diff": store.compute_diff(target_path, content, action) if exists else "",
        "dedup": None,
        "jev": None,
        "source_message_ids": source_message_ids,
        "core_escalated": True,
    }


def ensure_core_self_proposals(
    store: MemoryStore,
    proposals: list[dict[str, Any]],
    new_messages: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Deterministically ensure explicit user boundaries and behavioral/decision patterns
    are also proposed for ``00-核心自我/`` instead of living only inside decision/experience docs.

    Must run *before* :func:`classify_core_changes` so every escalated core proposal is still
    vetted by the JEV gate (duplicates / reinforcements are folded automatically).
    """
    active_noncore = [
        p for p in proposals
        if not is_core_self(p)
        and (p.get("dedup") or {}).get("action") != "skip"
        and str(p.get("path") or "").startswith(("04-决策实验室/", "02-经历与感受/", "03-重要关系/"))
    ]
    if not active_noncore:
        return proposals

    user_msgs = [m for m in new_messages if m.get("role") == "user" and str(m.get("content") or "").strip()]
    if not user_msgs:
        return proposals

    user_texts = [str(m["content"]) for m in user_msgs]
    user_msg_ids = [int(m["id"]) for m in user_msgs if isinstance(m.get("id"), int)]
    existing_paths = {str(p.get("path") or "") for p in proposals}
    existing_ids = {str(p.get("id") or "") for p in proposals}
    source_paths = list(dict.fromkeys(str(p.get("path") or "") for p in active_noncore if p.get("path")))

    added: list[dict[str, Any]] = []

    if "00-核心自我/boundaries.md" not in existing_paths:
        b_sents = _extract_matching_sentences(user_texts, _BOUNDARY_SIGNAL_RE)
        if b_sents:
            # Prefer a concise heading derived from the first non-core proposal title
            src_title = str(active_noncore[0].get("title") or "原则与红线").strip()[:22]
            body_text = "\n\n".join(b_sents)
            esc = _build_core_escalation_proposal(
                store,
                target_path="00-核心自我/boundaries.md",
                section_title=f"底线：{src_title}",
                body_text=body_text,
                evidence=" ".join(b_sents),
                source_paths=source_paths,
                existing_ids=existing_ids,
                source_message_ids=user_msg_ids,
            )
            if esc is not None:
                added.append(esc)

    if "00-核心自我/patterns.md" not in existing_paths:
        p_sents = _extract_matching_sentences(user_texts, _PATTERN_SIGNAL_RE)
        if p_sents:
            src_title = str(active_noncore[0].get("title") or "习惯与反应模式").strip()[:22]
            body_text = "\n\n".join(p_sents)
            esc = _build_core_escalation_proposal(
                store,
                target_path="00-核心自我/patterns.md",
                section_title=f"模式：{src_title}",
                body_text=body_text,
                evidence=" ".join(p_sents),
                source_paths=source_paths,
                existing_ids=existing_ids,
                source_message_ids=user_msg_ids,
            )
            if esc is not None:
                added.append(esc)

    if added:
        proposals.extend(added)
    return proposals
