"""Year checks for dated event proposals.

Users rarely say the year: "11月26号她说……" is spoken in the current year, but an
extraction model that just read "2024年11月12号" in the same breath tends to carry 2024
over. A wrong year files the event under the wrong folder and pushes it down in recall
(the bi-temporal ranking treats it as two years old). This module compares the date in an
event proposal's path with what the user's own words actually said and flags guesses for
the user to confirm; it never silently rewrites the date.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from datetime import date
from typing import Any

EVENT_PATH_RE = re.compile(r"^02-经历与感受/(?:\d{4}/)?(\d{4})-(\d{2})-(\d{2})-")
_RELATIVE_YEARS = {"大前年": -3, "前年": -2, "去年": -1, "今年": 0, "明年": 1}
CN_DATE_RE = re.compile(
    r"(?:(\d{4})\s*年\s*|(大前年|前年|去年|今年|明年)\s*)?(?<!\d)(\d{1,2})\s*月\s*(\d{1,2})(?!\d)\s*[日号]?"
)
ISO_DATE_RE = re.compile(r"(?<!\d)(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?!\d)")
CONFIDENCE_KEY = "event_time_confidence"


def date_mentions(text: str, today: date) -> list[dict[str, Any]]:
    """Month/day mentions in ``text`` with the year the speaker actually gave (or None)."""
    out: list[dict[str, Any]] = []
    for m in CN_DATE_RE.finditer(text):
        year = int(m.group(1)) if m.group(1) else None
        if year is None and m.group(2):
            year = today.year + _RELATIVE_YEARS[m.group(2)]
        out.append({"year": year, "month": int(m.group(3)), "day": int(m.group(4)), "said": m.group(0).strip()})
    for m in ISO_DATE_RE.finditer(text):
        out.append({"year": int(m.group(1)), "month": int(m.group(2)), "day": int(m.group(3)), "said": m.group(0)})
    return out


def latest_past(month: int, day: int, today: date) -> date | None:
    """The most recent date on or before ``today`` with this month/day."""
    for year in range(today.year, today.year - 5, -1):
        try:
            d = date(year, month, day)
        except ValueError:
            continue
        if d <= today:
            return d
    return None


def _mark_inferred(content: str) -> str:
    if not content.startswith("---"):
        return content
    end = content.find("\n---", 3)
    if end < 0:
        return content
    front = content[:end]
    if re.search(rf"^{CONFIDENCE_KEY}\s*:", front, re.MULTILINE):
        return content
    line = f"{CONFIDENCE_KEY}: inferred"
    m = re.search(r"^event_time\s*:.*$", front, re.MULTILINE)
    if m:
        return content[: m.end()] + "\n" + line + content[m.end():]
    return front + "\n" + line + content[end:]


def check_event_date(path: str, texts: Iterable[str], today: date) -> dict[str, Any] | None:
    """Return a warning when the path's year is not what the user's words support."""
    m = EVENT_PATH_RE.match(path)
    if not m:
        return None
    y, mo, d = (int(x) for x in m.groups())
    written = f"{y:04d}-{mo:02d}-{d:02d}"
    mentions = [x for t in texts for x in date_mentions(t, today) if x["month"] == mo and x["day"] == d]
    if not mentions:
        return None  # "今天" / "上周" etc.: nothing to compare against
    stated = [x for x in mentions if x["year"] is not None]
    if any(x["year"] == y for x in stated):
        return None
    if stated:
        said = stated[0]
        return {
            "date": written,
            "suggested": f"{said['year']:04d}-{mo:02d}-{d:02d}",
            "said": said["said"],
            "reason": f"原话说的是「{said['said']}」，这里写成了 {written}",
        }
    anchored = latest_past(mo, d, today)
    if anchored is None or anchored.year == y:
        return None
    return {
        "date": written,
        "suggested": anchored.isoformat(),
        "said": mentions[0]["said"],
        "reason": f"原话只说了「{mentions[0]['said']}」，没说年份；按今天推算是 {anchored.isoformat()}，这里写成了 {written}",
    }


def check_event_dates(
    proposals: list[dict[str, Any]],
    messages: list[dict[str, Any]],
    *,
    today: date | None = None,
    diff: Callable[[str, str, str], str] | None = None,
) -> int:
    """Flag event proposals whose year was guessed; returns how many were flagged.

    Only the user's own messages count as evidence (cited ones first). A flagged proposal
    gets ``date_check``, a warning line on top of its summary, and
    ``event_time_confidence: inferred`` in its frontmatter so the guess stays visible after
    it is committed.
    """
    today = today or date.today()
    users = [m for m in messages if m.get("role") == "user"]
    flagged = 0
    for p in proposals:
        cited = set(p.get("source_message_ids") or [])
        texts = [str(m.get("content") or "") for m in users if m.get("id") in cited] or [
            str(m.get("content") or "") for m in users
        ]
        warning = check_event_date(str(p.get("path") or ""), texts, today)
        if not warning:
            continue
        flagged += 1
        p["date_check"] = warning
        p["summary"] = f"⚠️ 日期待确认：{warning['reason']}。\n{p.get('summary') or ''}".rstrip()
        content = _mark_inferred(str(p.get("content") or ""))
        if content != p.get("content"):
            p["content"] = content
            if diff and p.get("exists"):
                p["diff"] = diff(str(p["path"]), content, str(p.get("action") or "update"))
    return flagged
