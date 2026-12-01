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
"""

from __future__ import annotations

import json
import re
from typing import Any, Awaitable, Callable

from .memory_store import MemoryStore

LlmCall = Callable[..., Awaitable[Any]]

CORE_PREFIX = "00-核心自我/"
CHANGE_TYPES = ("conflict", "boundary_change", "new_rule", "reinforcement", "none")
REWRITE_TYPES = {"conflict", "boundary_change", "new_rule"}
QUOTE_TYPES = {"conflict", "boundary_change"}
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

仅输出纯 JSON，不要任何解释或代码块修饰：
{"classifications": [{"proposal_id": "prop_1", "change_type": "conflict", "conflict_quote": "原文中的那一句", "new_statement": "……", "reason": "……"}]}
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
    for p in proposals:
        if p.get("jev"):
            counts[p["jev"]["change_type"]] += 1
    checked = sum(counts.values())
    folded = counts["reinforcement"] + counts["none"]
    return {"checked": checked, "folded": folded, **counts, "error": error}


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

    pending: list[tuple[dict[str, Any], str]] = []
    for p in core:
        path = p["path"]
        try:
            doc = store.read_doc(path) if p.get("exists") else None
        except (FileNotFoundError, ValueError, RuntimeError):
            doc = None
        if doc is None:
            p["jev"] = _jev("new_rule", reason="核心自我中还没有这个文件，属于新增内容")
            continue
        if doc.privacy == "sensitive" and not allow_sensitive:
            p["jev"] = _jev("unclassified", reason="原文为敏感级，未发送给模型分类，请人工核对")
            continue
        pending.append((p, store.sanitize_for_llm(doc, allow_sensitive=allow_sensitive)))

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
            for p, current in pending
        ]
        user_msg = "请对下面每条核心自我更新提案分类，严格返回 JSON：\n\n" + json.dumps(
            {"proposals": items}, ensure_ascii=False, indent=1
        )
        by_id: dict[str, dict[str, Any]] = {}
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

        for p, current in pending:
            d = by_id.get(p["id"])
            change_type = str(d.get("change_type", "")).strip().lower() if d else ""
            if change_type not in CHANGE_TYPES:
                p["jev"] = _jev("unclassified", reason="分类结果缺失，请人工核对")
                continue
            reason = str(d.get("reason") or "")[:200]
            new_statement = str(d.get("new_statement") or "")[:200]
            quote, verified = "", None
            if change_type in QUOTE_TYPES:
                raw_quote = str(d.get("conflict_quote") or "")
                quote = verify_quote(raw_quote, current)
                verified = bool(quote)
            p["jev"] = _jev(change_type, reason=reason, quote=quote, new_statement=new_statement, quote_verified=verified)

    return proposals, _summary(proposals, error)
