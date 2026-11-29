from __future__ import annotations

import asyncio
import json
from datetime import date, datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import ProviderPreset
from app.db import append_message, claim_chat_turn, create_session, get_conn, log_proposals
from app.main import app
from app.memory_store import MemoryStore
from app.providers import ChatCompletionResult, ProviderError, build_provider_request, normalize_usage, stream_llm
from app.usage_stats import compute_usage_stats

from tests.test_app import temp_env  # noqa: F401  (pytest fixture re-export)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        pytest.param(
            {"prompt_tokens": 1200, "completion_tokens": 300, "total_tokens": 1500,
             "prompt_tokens_details": {"cached_tokens": 1000},
             "completion_tokens_details": {"reasoning_tokens": 200}},
            {"input": 1200, "output": 300, "cached": 1000, "total": 1500},
            id="openai-chat",
        ),
        pytest.param(
            {"input_tokens": 900, "output_tokens": 100, "total_tokens": 1000,
             "input_tokens_details": {"cached_tokens": 512}, "output_tokens_details": {"reasoning_tokens": 60}},
            {"input": 900, "output": 100, "cached": 512, "total": 1000},
            id="openai-responses",
        ),
        pytest.param(
            {"prompt_tokens": 800, "completion_tokens": 50, "prompt_cache_hit_tokens": 640},
            {"input": 800, "output": 50, "cached": 640, "total": 850},
            id="deepseek-cache-hit",
        ),
        pytest.param(
            {"prompt_tokens": 800, "completion_tokens": 50, "prompt_cache_hit_tokens": 640,
             "prompt_cache_miss_tokens": 160, "prompt_tokens_details": {"cached_tokens": 640}},
            {"input": 800, "output": 50, "cached": 640, "total": 850},
            id="deepseek-aliases",
        ),
        pytest.param(
            {"input_tokens": 20, "cache_read_input_tokens": 700, "cache_creation_input_tokens": 80, "output_tokens": 40},
            {"input": 800, "output": 40, "cached": 700, "total": 840},
            id="claude-cache-read-and-write",
        ),
        pytest.param(
            {"promptTokenCount": 600, "toolUsePromptTokenCount": 30, "candidatesTokenCount": 90,
             "thoughtsTokenCount": 10, "totalTokenCount": 730, "cachedContentTokenCount": 300},
            {"input": 630, "output": 100, "cached": 300, "total": 730},
            id="gemini",
        ),
        pytest.param(
            {"toolUsePromptTokenCount": 30, "thoughtsTokenCount": 10},
            {"input": 30, "output": 10, "cached": 0, "total": 40},
            id="gemini-partial",
        ),
        pytest.param(
            {"prompt_tokens": "10", "completion_tokens": float("inf"),
             "total_tokens": -7, "prompt_tokens_details": {"cached_tokens": 12}},
            {"input": 10, "output": 0, "cached": 10, "total": 10},
            id="invalid-values-and-cache-bound",
        ),
        pytest.param(None, {}, id="missing"),
        pytest.param({"prompt_tokens": 0}, {}, id="empty-counts"),
    ],
)
def test_normalize_usage_across_providers(raw, expected):
    assert normalize_usage(raw) == expected


@pytest.mark.parametrize(
    ("kind", "base_url", "opt_in"),
    [
        ("openai_compatible", "https://api.openai.com/v1", True),
        ("openai_compatible", "https://api.deepseek.com", True),
        ("deepseek", "https://api.deepseek.com/v1", True),
        ("openai_compatible", "https://relay.example", False),
        ("openai_compatible", "https://api.openai.com.relay.example/v1", False),
        ("openai_compatible", "http://api.openai.com/v1", False),
        ("deepseek", "https://relay.example", False),
        ("claude", "https://api.anthropic.com", False),
        ("gemini", "https://generativelanguage.googleapis.com", False),
        ("chatgpt_oauth", "https://api.openai.com/v1", False),
    ],
)
def test_only_official_chat_streams_request_usage(kind, base_url, opt_in):
    preset = ProviderPreset(id="x", name="X", kind=kind, base_url=base_url, api_key="k", model="test-model")
    for stream in (True, False):
        _, _, body = build_provider_request(
            preset, "sys", [{"role": "user", "content": "hi"}], stream=stream, oauth_access_token="fake-token",
        )
        if stream and opt_in:
            assert body["stream_options"] == {"include_usage": True}
        else:
            assert "stream_options" not in body


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kind", "events", "expected"),
    [
        pytest.param(
            "openai_compatible",
            [
                {"choices": [{"delta": {"content": "ok"}}], "usage": None},
                {"choices": [], "usage": {"prompt_tokens": 21, "completion_tokens": 5}},
                {"choices": [], "usage": {}},
            ],
            {"input": 21, "output": 5, "cached": 0, "total": 26},
            id="compatible-usage-only-chunk",
        ),
        pytest.param(
            "deepseek",
            [
                {"choices": [{"delta": {"content": "ok"}}]},
                {"choices": [{"delta": {}, "finish_reason": "stop"}],
                 "usage": {"prompt_tokens": 21, "completion_tokens": 5, "prompt_cache_hit_tokens": 10}},
            ],
            {"input": 21, "output": 5, "cached": 10, "total": 26},
            id="deepseek-usage-with-finish-reason",
        ),
        pytest.param(
            "claude",
            [
                {"type": "message_start",
                 "message": {"usage": {"input_tokens": 3, "cache_read_input_tokens": 20, "cache_creation_input_tokens": 5,
                                       "output_tokens": 1}}},
                {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "ok"}},
                {"type": "message_delta", "usage": {"output_tokens": 6}},
                {"type": "message_delta", "usage": {"output_tokens": 12, "input_tokens": None}},
                {"type": "message_stop"},
            ],
            {"input": 28, "output": 12, "cached": 20, "total": 40},
            id="claude-cumulative-deltas",
        ),
        pytest.param(
            "gemini",
            [
                {"candidates": [{"content": {"parts": [{"text": "ok"}]}}], "usageMetadata": {"promptTokenCount": 20}},
                {"usageMetadata": {"promptTokenCount": 20, "toolUsePromptTokenCount": 5, "candidatesTokenCount": 6,
                                   "thoughtsTokenCount": 4, "cachedContentTokenCount": 12, "totalTokenCount": 35}},
                {"usageMetadata": {}},
            ],
            {"input": 25, "output": 10, "cached": 12, "total": 35},
            id="gemini-final-metadata-without-candidate",
        ),
        *[
            pytest.param(
                "chatgpt_oauth",
                [
                    {"type": "response.output_text.delta", "delta": "ok"},
                    {"type": event_type,
                     "response": {"model": "actual-model", "usage": {"input_tokens": 21, "output_tokens": 5,
                                                                   "input_tokens_details": {"cached_tokens": 10}}}},
                ],
                {"input": 21, "output": 5, "cached": 10, "total": 26},
                id=event_type,
            )
            for event_type in ("response.completed", "response.incomplete")
        ],
    ],
)
async def test_stream_llm_collects_terminal_usage(kind, events, expected, monkeypatch):
    provider = ProviderPreset(id="mock", name="Mock", kind=kind, base_url="https://relay.example", api_key="k", model="mock")
    sse = "".join(f"data: {json.dumps(event)}\n\n" for event in events) + "data: [DONE]\n\n"

    def upstream(request: httpx.Request) -> httpx.Response:
        # The relay does not implement the optional Chat Completions parameter.
        if "stream_options" in json.loads(request.content):
            return httpx.Response(400, json={"error": "unknown parameter stream_options"})
        return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})

    async def fake_access_token(**kwargs):
        return "fake-oauth-token"

    async_client = httpx.AsyncClient
    monkeypatch.setattr("app.providers.httpx.AsyncClient", lambda **kw: async_client(transport=httpx.MockTransport(upstream), **kw))
    monkeypatch.setattr("app.providers.get_valid_access_token", fake_access_token)
    meta = {}
    chunks = [chunk async for chunk in stream_llm(provider, "", [{"role": "user", "content": "hi"}], meta_out=meta)]
    assert chunks == [{"type": "text", "delta": "ok"}]
    assert normalize_usage(meta["usage"]) == expected
    if kind == "chatgpt_oauth":
        assert meta["model"] == "actual-model"


def test_chat_stream_persists_usage_and_stats_endpoint(temp_env, monkeypatch: pytest.MonkeyPatch):  # noqa: F811
    async def fake_stream_llm(*args, meta_out=None, **kwargs):
        yield {"type": "text", "delta": "先列出三个选项。"}
        if meta_out is not None:
            meta_out["model"] = "upstream-model"
            meta_out["usage"] = {"prompt_tokens": 1000, "completion_tokens": 200, "prompt_cache_hit_tokens": 750}

    monkeypatch.setattr("app.main.stream_llm", fake_stream_llm)
    client = TestClient(app)
    with client.stream(
        "POST", "/api/chat/stream", json={"messages": [{"role": "user", "content": "要不要换城市？"}], "mode": "decision"}
    ) as resp:
        assert resp.status_code == 200
        list(resp.iter_lines())

    with get_conn() as conn:
        row = conn.execute("SELECT usage_json FROM messages WHERE role = 'assistant'").fetchone()
    assert json.loads(row["usage_json"]) == {"input": 1000, "output": 200, "cached": 750, "total": 1200}

    data = client.get("/api/stats", params={"range": "7d", "tz": "Asia/Shanghai"}).json()
    ov = data["overview"]
    assert ov["sessions"] == 1 and ov["messages"] == 2
    assert ov["user_messages"] == 1 and ov["assistant_messages"] == 1
    assert ov["tokens"]["total"] == 1200 and ov["tokens"]["tracked_replies"] == 1
    assert ov["tokens"]["cache_hit_rate"] == 0.75
    assert ov["active_days"] == 1 and ov["current_streak"] == 1
    assert ov["top_model"]["model"] == "upstream-model" and ov["top_model"]["share"] == 1.0
    assert data["timezone"] == "Asia/Shanghai"
    assert sum(data["heatmap"]["counts"]) == 2
    assert sum(data["heatmap"]["tokens"]) == 1200
    assert len(data["heatmap"]["tokens"]) == len(data["heatmap"]["counts"])
    assert data["modes"][0]["mode"] == "decision"

    response = client.get("/api/stats", params={"mode": "unknown-mode", "tz": "Mars/Base", "range": "7d"})
    assert response.status_code == 200
    filtered = response.json()
    assert filtered["mode"] == "unknown-mode" and filtered["timezone"] == "UTC"
    assert filtered["overview"]["messages"] == 0
    assert filtered["models"] == [] and sum(filtered["heatmap"]["counts"]) == 0
    assert filtered["modes"] == [{"mode": "decision", "sessions": 1, "messages": 2}]
    assert client.get("/api/stats", params={"range": "90d"}).status_code == 422
    assert "usage_stats" in client.get("/api/health").json()["capabilities"]


@pytest.mark.parametrize("result", ["reply", "empty-reply", "error"])
def test_interview_kickoff_accounts_for_reported_usage(temp_env, monkeypatch, result):  # noqa: F811
    async def fake_call_llm(*args, **kwargs):
        if result == "error":
            raise ProviderError("upstream unavailable")
        return ChatCompletionResult(
            content="可以聊聊你最看重什么吗？" if result == "reply" else " ",
            model="actual-model",
            usage={"prompt_tokens": 50, "completion_tokens": 5},
        )

    monkeypatch.setattr("app.main.call_llm", fake_call_llm)
    client = TestClient(app)
    response = client.post("/api/onboarding/interview/start")
    assert response.status_code == 200
    assert response.json()["used_fallback"] is (result != "reply")

    stats = client.get("/api/stats", params={"mode": "interview"}).json()
    assert stats["overview"]["assistant_messages"] == 1
    tokens = stats["overview"]["tokens"]
    model = stats["models"][0]
    if result == "error":
        assert tokens["total"] == 0 and tokens["tracked_replies"] == 0
        assert model["provider_name"] == "引导向导"
    else:
        assert tokens["total"] == 55 and tokens["tracked_replies"] == 1
        assert model["model"] == "actual-model" and model["provider_name"] == "DeepSeek"


@pytest.mark.asyncio
async def test_concurrent_client_id_replay_persists_one_reply_and_usage(temp_env, monkeypatch):  # noqa: F811
    sync_entered = asyncio.Event()
    stream_finished = asyncio.Event()
    calls = []

    async def fake_call_llm(*args, **kwargs):
        calls.append("sync")
        sync_entered.set()
        await stream_finished.wait()
        return ChatCompletionResult(content="later result", usage={"prompt_tokens": 999})

    async def fake_stream_llm(*args, meta_out, **kwargs):
        calls.append("stream")
        yield {"type": "text", "delta": "first result"}
        meta_out["usage"] = {"prompt_tokens": 21, "completion_tokens": 5}

    monkeypatch.setattr("app.main.call_llm", fake_call_llm)
    monkeypatch.setattr("app.main.stream_llm", fake_stream_llm)
    body = {"messages": [{"role": "user", "content": "hi"}], "client_id": "turn-1", "mode": "decision"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        pending = asyncio.create_task(client.post("/api/chat", json=body))
        try:
            await asyncio.wait_for(sync_entered.wait(), timeout=5)
            streamed = await client.post("/api/chat/stream", json=body)
            assert streamed.status_code == 200 and "first result" in streamed.text
        finally:
            stream_finished.set()
            completed = await pending

        assert completed.status_code == 200 and completed.json()["reply"] == "first result"
        session_id = completed.json()["session_id"]
        replay = {**body, "mode": "chat"}
        assert (await client.post("/api/chat", json=replay)).json()["replayed"] is True
        streamed_replay = await client.post("/api/chat/stream", json=replay)
        assert '"replayed": true' in streamed_replay.text and "first result" in streamed_replay.text
        assert calls == ["sync", "stream"]

        stats = (await client.get("/api/stats", params={"mode": "decision"})).json()
        assert stats["overview"]["messages"] == 2
        assert stats["overview"]["tokens"]["total"] == 26
        assert stats["overview"]["tokens"]["tracked_replies"] == 1
        messages = (await client.get(f"/api/sessions/{session_id}")).json()["messages"]
        assert all("reply_to_message_id" not in message for message in messages)
        assert (await client.delete(f"/api/sessions/{session_id}")).status_code == 200


def test_client_id_replays_linked_interleaved_and_legacy_replies(temp_env, monkeypatch):  # noqa: F811
    async def unexpected_call(*args, **kwargs):
        pytest.fail("replay called the provider")

    monkeypatch.setattr("app.main.call_llm", unexpected_call)
    sid = create_session(title="t")["id"]
    claim_chat_turn("legacy", sid, "old question")
    append_message(sid, "assistant", "old answer")
    _, first, _ = claim_chat_turn("first", sid, "first question")
    _, second, _ = claim_chat_turn("second", sid, "second question")
    append_message(sid, "assistant", "first answer", reply_to_message_id=first, usage={"input": 10, "total": 10})
    append_message(sid, "assistant", "second answer", reply_to_message_id=second, usage={"input": 20, "total": 20})

    client = TestClient(app)
    for turn, expected in [("legacy", "old answer"), ("first", "first answer"), ("second", "second answer")]:
        result = client.post("/api/chat", json={"client_id": turn, "messages": [{"role": "user", "content": "replay"}]})
        assert result.status_code == 200 and result.json()["replayed"] is True
        assert result.json()["reply"] == expected
    assert client.get("/api/stats").json()["overview"]["tokens"]["total"] == 30


def test_usage_stats_local_days_streaks_refs_and_memory(temp_env):  # noqa: F811
    store = MemoryStore(str(temp_env["vault"]))
    sid = create_session(title="t", mode="reflect")["id"]
    other = create_session(title="o", mode="chat")["id"]

    def msg(session_id: str, role: str, created_at: str, **kw):
        m = append_message(session_id, role, "你好世界", **kw)
        with get_conn() as conn:
            conn.execute("UPDATE messages SET created_at = ? WHERE id = ?", (created_at, m["id"]))

    refs = [
        {"path": "00-核心自我/values.md", "title": "价值观", "source": "核心自我"},
        {"path": "03-重要关系/张伟.md", "title": "张伟", "category": "重要关系", "source": "4路混合召回"},
    ]
    # 2026-11-27 16:30 UTC == 2026-11-28 00:30 Asia/Shanghai: must land on the 28th locally.
    msg(sid, "user", "2026-11-27T16:30:00+00:00")
    msg(sid, "assistant", "2026-11-27T16:31:00+00:00", model="gpt-5.4", references=refs)
    msg(sid, "user", "2026-11-29T02:00:00+00:00")
    msg(sid, "assistant", "2026-11-29T02:01:00+00:00", model="gpt-5.4", references=refs[1:],
        usage={"input": 100, "output": 10, "cached": 0, "total": 110})
    msg(other, "assistant", "2026-10-01T02:00:00+00:00", model="claude-sonnet-5-5")
    proposal_id = log_proposals(sid, [{"path": "x.md"}], status="committed", committed_paths=["a.md", "b.md"])
    with get_conn() as conn:  # pin it so the test does not depend on the wall clock
        conn.execute("UPDATE proposals_log SET created_at = ? WHERE id = ?", ("2026-11-29T02:00:00+00:00", proposal_id))

    now = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)
    data = compute_usage_stats(store, range_key="30d", tz_name="Asia/Shanghai", now=now)
    ov = data["overview"]
    assert ov["active_days"] == 2  # 28th and 29th (local), October message outside 30d
    assert ov["longest_streak"] == 2 and ov["current_streak"] == 2
    assert ov["messages"] == 4 and ov["characters"] == 16
    assert ov["memory_references"] == 3 and ov["distinct_memories_referenced"] == 1
    assert ov["tokens"]["tracked_replies"] == 1 and ov["tokens"]["cache_hit_rate"] == 0.0
    mem = data["memory"]
    assert mem["top_referenced"] == [{"path": "03-重要关系/张伟.md", "count": 2, "title": "张伟", "category": "重要关系"}]
    assert mem["commits"] == 1 and mem["committed_files"] == 2
    assert all(c["category"] != "_系统协议" for c in mem["categories"])

    start = date.fromisoformat(data["heatmap"]["start"])
    assert start.weekday() == 0
    counts = data["heatmap"]["counts"]
    assert counts[(date(2026, 11, 28) - start).days] == 2
    assert counts[(date(2026, 11, 27) - start).days] == 0
    assert counts[(date(2026, 10, 1) - start).days] == 1
    tokens = data["heatmap"]["tokens"]
    # The heatmap keeps its full span when the overview range is 30d.
    assert tokens[(date(2026, 11, 29) - start).days] == 110
    assert sum(tokens) == 110
    assert data["modes"] == [{"mode": "reflect", "sessions": 1, "messages": 4}]

    everything = compute_usage_stats(store, range_key="all", tz_name="Asia/Shanghai", now=now)
    assert [m["model"] for m in everything["models"]] == ["gpt-5.4", "claude-sonnet-5-5"]
    assert everything["overview"]["active_days"] == 3
    assert {item["mode"] for item in everything["modes"]} == {"reflect", "chat"}

    # Unknown timezone falls back to UTC instead of erroring.
    assert compute_usage_stats(store, tz_name="Mars/Base", now=now)["timezone"] == "UTC"


def test_heatmap_and_range_keep_legacy_offset_boundary(temp_env, monkeypatch):  # noqa: F811
    from app import usage_stats

    store = MemoryStore(str(temp_env["vault"]))
    sid = create_session(title="offset boundary", mode="custom-mode")["id"]
    old = "2020-01-01T00:00:00+00:00"
    first_monday = date(2026, 11, 23) - timedelta(weeks=usage_stats.HEATMAP_WEEKS - 1)
    # Midnight in UTC+14 is 22:00 two calendar dates earlier when stored as UTC-12.
    stored_date = first_monday - timedelta(days=2)
    with get_conn() as conn:
        conn.executemany(
            "INSERT INTO messages (session_id, role, content, created_at) VALUES (?, 'user', 'abc', ?)",
            [
                (sid, old),
                (sid, f"{stored_date}T21:59:59-12:00"),
                (sid, f"{stored_date}T22:00:00-12:00"),
                (sid, "2026-11-21T21:59:59-12:00"),  # Nov 22 23:59:59 local
                (sid, "2026-11-21T22:00:00-12:00"),  # Nov 23 00:00 local, 7d starts
                (sid, "2026-11-28T10:00:00"),        # Naive UTC, Nov 29 00:00 local
                (sid, "2026-11-29T10:00:00+00:00"),  # Nov 30 00:00 local, future
            ],
        )
        # The legacy offset also applies to the session and proposal boundaries.
        conn.execute("UPDATE sessions SET created_at = ? WHERE id = ?", ("2026-11-21T22:00:00-12:00", sid))
    proposal_id = log_proposals(sid, [], status="committed", committed_paths=["a.md"])
    with get_conn() as conn:
        conn.execute("UPDATE proposals_log SET created_at = ? WHERE id = ?", ("2026-11-21T22:00:00-12:00", proposal_id))

    parse_ts = usage_stats._parse_ts

    def check_filtered(raw, tz):
        assert raw != old
        return parse_ts(raw, tz)

    monkeypatch.setattr(usage_stats, "_parse_ts", check_filtered)
    data = compute_usage_stats(
        store, range_key="7d", mode="custom-mode", tz_name="Pacific/Kiritimati",
        now=datetime(2026, 11, 28, 12, tzinfo=timezone.utc),
    )
    assert data["generated_at"] == "2026-11-29T02:00:00+14:00"
    assert data["overview"]["messages"] == 2
    assert data["overview"]["new_sessions"] == 1
    assert data["memory"]["commits"] == 1
    assert data["heatmap"]["start"] == first_monday.isoformat()
    counts = data["heatmap"]["counts"]
    assert len(counts) == usage_stats.HEATMAP_WEEKS * 7 and sum(counts) == 4
    assert counts[0] == counts[-8] == counts[-7] == counts[-1] == 1
