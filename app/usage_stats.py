"""用量统计：会话、消息、Token、模型分布、记忆引用与沉淀，供客户端「用量」面板使用。

所有按天归并的指标都换算到客户端传入的时区（VPS 本身运行在 UTC），
保证“活跃天数”和热力图与用户本地日历一致。
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta, timezone, tzinfo
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .db import get_conn
from .memory_store import CATEGORY_ORDER, SYSTEM_PREFIX, MemoryStore

RANGE_DAYS = {"7d": 7, "30d": 30, "all": None}
HEATMAP_WEEKS = 26
CORE_SOURCE = "核心自我"


def _resolve_tz(name: str | None) -> tzinfo:
    if name:
        try:
            return ZoneInfo(name)
        except (ZoneInfoNotFoundError, ValueError):
            pass
    return timezone.utc


def _parse_ts(raw: str, tz: tzinfo) -> datetime | None:
    try:
        dt = datetime.fromisoformat(raw)
    except (TypeError, ValueError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(tz)


def _sql_date_floor(day: date, tz: tzinfo) -> str:
    # Stored ISO timestamps can carry a host offset of either sign. Include
    # the prior UTC date as well, then apply the exact local day in Python.
    utc_day = datetime.combine(day, time.min, tz).astimezone(timezone.utc).date()
    return (utc_day - timedelta(days=1)).isoformat()


def _json_obj(raw: str | None, default: Any) -> Any:
    try:
        value = json.loads(raw or "")
    except (TypeError, ValueError):
        return default
    return value if isinstance(value, type(default)) else default


def _longest_streak(days: set[date]) -> int:
    best = run = 0
    prev: date | None = None
    for d in sorted(days):
        run = run + 1 if prev is not None and d - prev == timedelta(days=1) else 1
        best = max(best, run)
        prev = d
    return best


def _current_streak(days: set[date], today: date) -> int:
    # 今天还没聊也不算断：从今天或昨天往回数。
    cursor = today if today in days else today - timedelta(days=1)
    n = 0
    while cursor in days:
        n += 1
        cursor -= timedelta(days=1)
    return n


def compute_usage_stats(
    store: MemoryStore,
    *,
    range_key: str = "all",
    mode: str | None = None,
    tz_name: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Aggregate messages by local calendar day.

    Modes count active sessions and messages in the requested range across all
    modes, so the breakdown stays available when a mode is selected. The
    heatmap covers HEATMAP_WEEKS calendar weeks through today and follows only
    the mode filter. Its first date is the Monday of the oldest week; it carries
    per-day message counts and per-day reported token totals.
    Vault inventory and proposal commits are shared across modes.
    """
    tz = _resolve_tz(tz_name)
    range_key = range_key if range_key in RANGE_DAYS else "all"
    mode = (mode or "").strip() or None
    local_now = (now or datetime.now(timezone.utc)).astimezone(tz)
    today = local_now.date()
    span = RANGE_DAYS[range_key]
    start_day = today - timedelta(days=span - 1) if span else None

    heat_start = today - timedelta(days=today.weekday()) - timedelta(weeks=HEATMAP_WEEKS - 1)

    heat_counts: Counter[date] = Counter()
    heat_tokens: Counter[date] = Counter()
    active_days: set[date] = set()
    mode_sessions: dict[str, set[str]] = defaultdict(set)
    mode_messages: Counter[str] = Counter()
    sessions_in_range: set[str] = set()
    user_msgs = assistant_msgs = chars = 0
    tok = {"input": 0, "output": 0, "cached": 0, "total": 0}
    tracked_replies = 0
    models: dict[str, dict[str, Any]] = {}
    model_providers: dict[str, Counter[str]] = defaultdict(Counter)
    ref_total = 0
    ref_counter: Counter[str] = Counter()
    ref_meta: dict[str, dict[str, str]] = {}

    last_used_at: dict[str, datetime] = {}
    with get_conn() as conn:
        conn.execute("BEGIN")
        # Keep the full heatmap when the overview uses a shorter range.
        msg_filter = "WHERE m.created_at >= ?" if start_day else ""
        msg_params = (_sql_date_floor(min(start_day, heat_start), tz),) if start_day else ()
        msg_rows = conn.execute(
            f"""
            SELECT m.session_id, m.role, m.model, m.provider_name, m.created_at,
                   length(m.content) AS chars, m.references_json, m.usage_json, s.mode
            FROM messages m JOIN sessions s ON s.id = m.session_id
            {msg_filter}
            """,
            msg_params,
        )
        for row in msg_rows:
            ts = _parse_ts(row["created_at"], tz)
            if ts is None:
                continue
            day = ts.date()
            if day > today:
                continue
            selected = mode is None or row["mode"] == mode
            if selected and day >= heat_start:
                heat_counts[day] += 1
                if row["role"] == "assistant":
                    heat_tokens[day] += int(_json_obj(row["usage_json"], {}).get("total") or 0)
            if (start_day and day < start_day) or row["role"] not in {"user", "assistant"}:
                continue
            mode_sessions[row["mode"]].add(row["session_id"])
            mode_messages[row["mode"]] += 1
            if not selected:
                continue

            active_days.add(day)
            sessions_in_range.add(row["session_id"])
            chars += int(row["chars"] or 0)
            if row["role"] == "user":
                user_msgs += 1
                continue
            assistant_msgs += 1

            key = (row["model"] or row["provider_name"] or "未知模型").strip()
            entry = models.setdefault(
                key,
                {"model": key, "replies": 0, "sessions": set(), "tokens": 0, "output_tokens": 0, "last_used": ""},
            )
            entry["replies"] += 1
            entry["sessions"].add(row["session_id"])
            utc_time = ts.astimezone(timezone.utc)
            if key not in last_used_at or utc_time > last_used_at[key]:
                last_used_at[key] = utc_time
                entry["last_used"] = row["created_at"]
            if row["provider_name"]:
                model_providers[key][row["provider_name"]] += 1

            usage = _json_obj(row["usage_json"], {})
            if usage:
                tracked_replies += 1
                for k in tok:
                    tok[k] += int(usage.get(k) or 0)
                entry["tokens"] += int(usage.get("total") or 0)
                entry["output_tokens"] += int(usage.get("output") or 0)

            for ref in _json_obj(row["references_json"], []):
                if not isinstance(ref, dict) or not ref.get("path"):
                    continue
                ref_total += 1
                if ref.get("source") == CORE_SOURCE:
                    continue  # 核心自我每轮常驻加载，单独排名没有信息量
                path = str(ref["path"])
                ref_counter[path] += 1
                ref_meta[path] = {"title": str(ref.get("title") or path), "category": str(ref.get("category") or "")}

        date_filter = " AND created_at >= ?" if start_day else ""
        date_params = (_sql_date_floor(start_day, tz),) if start_day else ()
        session_rows = conn.execute(
            f"SELECT created_at FROM sessions WHERE (? IS NULL OR mode = ?){date_filter}",
            (mode, mode, *date_params),
        )
        new_sessions = sum(
            1 for row in session_rows
            if (ts := _parse_ts(row["created_at"], tz))
            and ts.date() <= today and (start_day is None or ts.date() >= start_day)
        )

        commits = commit_files = 0
        proposal_rows = conn.execute(
            f"SELECT created_at, committed_paths_json FROM proposals_log WHERE status = 'committed'{date_filter}",
            date_params,
        )
        for row in proposal_rows:
            ts = _parse_ts(row["created_at"], tz)
            if ts is None or ts.date() > today or (start_day and ts.date() < start_day):
                continue
            commits += 1
            commit_files += len(_json_obj(row["committed_paths_json"], []))

    model_items = []
    for key, entry in models.items():
        providers = model_providers.get(key)
        model_items.append(
            {
                "model": key,
                "provider_name": providers.most_common(1)[0][0] if providers else "",
                "replies": entry["replies"],
                "sessions": len(entry["sessions"]),
                "tokens": entry["tokens"],
                "output_tokens": entry["output_tokens"],
                "share": round(entry["replies"] / assistant_msgs, 4) if assistant_msgs else 0.0,
                "last_used": entry["last_used"],
            }
        )
    model_items.sort(key=lambda x: (-x["replies"], x["model"]))

    vault = store.get_stats()
    labels = dict(CATEGORY_ORDER)
    categories = [
        {"category": k, "label": labels.get(k, k), "count": int(v)}
        for k, v in vault.get("by_category", {}).items()
        if k != SYSTEM_PREFIX
    ]

    heat_days = (today - heat_start).days + 1
    return {
        "range": range_key,
        "mode": mode or "",
        "timezone": getattr(tz, "key", "UTC"),
        "generated_at": local_now.isoformat(timespec="seconds"),
        "overview": {
            "sessions": len(sessions_in_range),
            "new_sessions": new_sessions,
            "messages": user_msgs + assistant_msgs,
            "user_messages": user_msgs,
            "assistant_messages": assistant_msgs,
            "characters": chars,
            "active_days": len(active_days),
            "longest_streak": _longest_streak(active_days),
            "current_streak": _current_streak(active_days, today),
            "tokens": {
                **tok,
                "tracked_replies": tracked_replies,
                "cache_hit_rate": round(tok["cached"] / tok["input"], 4) if tok["input"] else None,
            },
            "top_model": model_items[0] if model_items else None,
            "memory_references": ref_total,
            "distinct_memories_referenced": len(ref_counter),
        },
        "heatmap": {
            "start": heat_start.isoformat(),
            "counts": [heat_counts.get(heat_start + timedelta(days=i), 0) for i in range(heat_days)],
            # 每天顾问回复上报的 Token 总量，与 counts 逐日对齐（v0.30+）。
            "tokens": [heat_tokens.get(heat_start + timedelta(days=i), 0) for i in range(heat_days)],
        },
        "models": model_items,
        "modes": [
            {"mode": key, "sessions": len(mode_sessions[key]), "messages": mode_messages[key]}
            for key in sorted(mode_sessions, key=lambda key: (-len(mode_sessions[key]), key))
        ],
        "memory": {
            "total": int(vault.get("total", 0)),
            "high_importance": int(vault.get("high_importance_events", 0)),
            "sensitive_protected": int(vault.get("sensitive_protected", 0)),
            "categories": categories,
            "commits": commits,
            "committed_files": commit_files,
            "top_referenced": [
                {"path": p, "count": c, **ref_meta.get(p, {"title": p, "category": ""})}
                for p, c in ref_counter.most_common(6)
            ],
        },
    }
