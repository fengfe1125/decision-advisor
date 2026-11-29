from __future__ import annotations

from datetime import datetime, timezone

from fastapi.testclient import TestClient

from app.chat_calendar import compute_chat_calendar
from app.db import append_message, create_session, get_conn
from app.main import app
from tests.test_app import temp_env  # noqa: F401  (pytest fixture re-export)


def _msg(session_id: str, role: str, created_at: str) -> None:
    m = append_message(session_id, role, "你好")
    with get_conn() as conn:
        conn.execute("UPDATE messages SET created_at = ? WHERE id = ?", (created_at, m["id"]))


def test_chat_calendar_counts_sessions_per_local_day(temp_env):  # noqa: F811
    a = create_session(title="a", mode="decision")["id"]
    b = create_session(title="b", mode="chat")["id"]
    c = create_session(title="c", mode="chat")["id"]
    # 2026-11-27 16:30 UTC == 2026-11-28 00:30 Asia/Shanghai
    _msg(a, "user", "2026-11-27T16:30:00+00:00")
    _msg(a, "user", "2026-11-27T16:40:00+00:00")
    _msg(a, "assistant", "2026-11-27T16:41:00+00:00")
    _msg(b, "user", "2026-11-28T03:00:00+00:00")       # 28th local
    _msg(a, "user", "2026-11-29T01:00:00+00:00")       # same session, next day: counts again
    _msg(c, "assistant", "2026-11-29T02:00:00+00:00")  # assistant-only: not a chat
    _msg(c, "user", "2026-10-05T02:00:00+00:00")       # previous month

    now = datetime(2026, 11, 29, 12, tzinfo=timezone.utc)
    cal = compute_chat_calendar(tz_name="Asia/Shanghai", now=now)
    assert cal["month"] == "2026-11" and cal["today"] == "2026-11-29"
    assert len(cal["days"]) == 30
    by_day = {d["date"]: d for d in cal["days"]}
    assert by_day["2026-11-27"]["chats"] == 0
    assert by_day["2026-11-28"] == {"date": "2026-11-28", "chats": 2, "messages": 3}
    assert by_day["2026-11-29"]["chats"] == 1
    assert cal["today_chats"] == 1
    assert cal["month_chats"] == 2 and cal["active_days"] == 2
    assert cal["total_chats"] == 3
    assert cal["earliest_month"] == "2026-10"

    oct_cal = compute_chat_calendar(month="2026-10", tz_name="Asia/Shanghai", now=now)
    assert len(oct_cal["days"]) == 31 and oct_cal["month_chats"] == 1
    assert oct_cal["today_chats"] == 1  # today is still computed while browsing another month


def test_chat_calendar_endpoint(temp_env):  # noqa: F811
    client = TestClient(app)
    data = client.get("/api/stats/calendar", params={"month": "2026-02", "tz": "Asia/Shanghai"}).json()
    assert data["month"] == "2026-02" and len(data["days"]) == 28
    assert data["total_chats"] == 0 and data["earliest_month"] is None
    assert client.get("/api/stats/calendar", params={"month": "2026/02"}).status_code == 422
    assert "chat_calendar" in client.get("/api/health").json()["capabilities"]
