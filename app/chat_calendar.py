"""聊天日历：按客户端本地时区统计每天和顾问聊了几次。

「一次聊天」= 当天至少发过一条消息的一个会话；同一会话跨天聊，会在每个有发言的日子各记一次。
"""

from __future__ import annotations

import calendar
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Any

from .db import get_conn
from .usage_stats import _parse_ts, _resolve_tz, _sql_date_floor


def _parse_month(raw: str | None, today: date) -> date:
    try:
        year, month = (int(x) for x in (raw or "").split("-", 1))
        return date(year, month, 1)
    except (TypeError, ValueError):
        return today.replace(day=1)


def compute_chat_calendar(
    *, month: str | None = None, tz_name: str | None = None, now: datetime | None = None
) -> dict[str, Any]:
    tz = _resolve_tz(tz_name)
    today = (now or datetime.now(timezone.utc)).astimezone(tz).date()
    first = _parse_month(month, today)
    days_in_month = calendar.monthrange(first.year, first.month)[1]
    last = first.replace(day=days_in_month)
    # 查询窗口覆盖本月与今天，两端各多留一天，再在 Python 里按本地日期精确归并。
    lo = min(first, today)
    hi = max(last, today) + timedelta(days=2)

    sessions_by_day: dict[date, set[str]] = defaultdict(set)
    messages_by_day: dict[date, int] = defaultdict(int)
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT session_id, created_at FROM messages WHERE role = 'user' AND created_at >= ? AND created_at < ?",
            (_sql_date_floor(lo, tz), hi.isoformat()),
        ).fetchall()
        total = conn.execute("SELECT COUNT(DISTINCT session_id) FROM messages WHERE role = 'user'").fetchone()[0]
        earliest_raw = conn.execute("SELECT MIN(created_at) FROM messages WHERE role = 'user'").fetchone()[0]

    for row in rows:
        ts = _parse_ts(row["created_at"], tz)
        if ts is None:
            continue
        sessions_by_day[ts.date()].add(row["session_id"])
        messages_by_day[ts.date()] += 1

    month_days = [first + timedelta(days=i) for i in range(days_in_month)]
    month_sessions: set[str] = set().union(*(sessions_by_day[d] for d in month_days if d <= today))
    earliest = _parse_ts(earliest_raw, tz) if earliest_raw else None

    return {
        "month": f"{first.year:04d}-{first.month:02d}",
        "timezone": getattr(tz, "key", "UTC"),
        "today": today.isoformat(),
        "days": [
            {"date": d.isoformat(), "chats": len(sessions_by_day[d]), "messages": messages_by_day[d]}
            for d in month_days
        ],
        "month_chats": len(month_sessions),
        "active_days": sum(1 for d in month_days if sessions_by_day[d] and d <= today),
        "today_chats": len(sessions_by_day[today]),
        "total_chats": int(total or 0),
        "earliest_month": f"{earliest.year:04d}-{earliest.month:02d}" if earliest else None,
    }
