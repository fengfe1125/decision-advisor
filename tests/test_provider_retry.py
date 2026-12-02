from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from app.config import ProviderPreset
from app.providers import ProviderError, call_llm, stream_llm

_REAL_ASYNC_CLIENT = httpx.AsyncClient


def _oauth_provider() -> ProviderPreset:
    return ProviderPreset(
        id="sandbox",
        name="沙盒 · gpt-6.2-sol",
        kind="chatgpt_oauth",
        base_url="https://api.openai.com/v1",
        api_key="",
        model="gpt-6.2-sol",
    )


def _openai_provider() -> ProviderPreset:
    return ProviderPreset(
        id="openai_compat",
        name="中转 · gpt-6.2-sol",
        kind="openai_compatible",
        base_url="https://relay.example/v1",
        api_key="sk-test",
        model="gpt-6.2-sol",
    )


def _sse_body(events: list[dict[str, Any]]) -> str:
    return "".join(f"data: {json.dumps(event, ensure_ascii=False)}\n\n" for event in events) + "data: [DONE]\n\n"


def _patch_runtime(
    monkeypatch: pytest.MonkeyPatch,
    handler: Any,
    *,
    sleeps: list[float],
    refresh_calls: list[bool] | None = None,
) -> None:
    monkeypatch.setattr(
        "app.providers.httpx.AsyncClient",
        lambda **kw: _REAL_ASYNC_CLIENT(transport=httpx.MockTransport(handler), **kw),
    )

    async def fake_access_token(*, force_refresh: bool = False) -> str:
        if refresh_calls is not None:
            refresh_calls.append(force_refresh)
        return "token-refreshed" if force_refresh else "token-initial"

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    monkeypatch.setattr("app.providers.get_valid_access_token", fake_access_token)
    monkeypatch.setattr("app.providers.asyncio.sleep", fake_sleep)


@pytest.mark.asyncio
async def test_chatgpt_oauth_retries_overloaded_sse_error_in_call_and_stream(monkeypatch: pytest.MonkeyPatch):
    provider = _oauth_provider()
    success_sse = _sse_body(
        [
            {"type": "response.output_text.delta", "delta": "重试后"},
            {"type": "response.output_text.delta", "delta": "成功"},
            {"type": "response.completed", "response": {"model": "gpt-6.2-sol", "usage": {"input_tokens": 10, "output_tokens": 4}}},
        ]
    )
    overloaded_sse = _sse_body(
        [
            {
                "type": "error",
                "error": {
                    "type": "server_error",
                    "code": "server_error",
                    "message": "Our servers are currently overloaded. Please try again later.",
                },
            }
        ]
    )

    call_attempts = 0

    def call_handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_attempts
        call_attempts += 1
        body = overloaded_sse if call_attempts <= 2 else success_sse
        return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})

    sleeps_call: list[float] = []
    _patch_runtime(monkeypatch, call_handler, sleeps=sleeps_call)
    res = await call_llm(provider, "sys", [{"role": "user", "content": "hi"}])
    assert res.content == "重试后成功"
    assert call_attempts == 3
    assert sleeps_call == [2.0, 4.0]

    stream_attempts = 0

    def stream_handler(request: httpx.Request) -> httpx.Response:
        nonlocal stream_attempts
        stream_attempts += 1
        body = overloaded_sse if stream_attempts <= 2 else success_sse
        return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})

    sleeps_stream: list[float] = []
    _patch_runtime(monkeypatch, stream_handler, sleeps=sleeps_stream)
    chunks = [chunk async for chunk in stream_llm(provider, "sys", [{"role": "user", "content": "hi"}])]
    assert "".join(c["delta"] for c in chunks if c["type"] == "text") == "重试后成功"
    assert stream_attempts == 3
    assert sleeps_stream == [2.0, 4.0]


@pytest.mark.asyncio
async def test_chatgpt_oauth_retries_response_failed_server_error(monkeypatch: pytest.MonkeyPatch):
    provider = _oauth_provider()
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            body = _sse_body(
                [
                    {
                        "type": "response.failed",
                        "response": {"error": {"code": "server_error", "message": "Internal failure"}},
                    }
                ]
            )
        else:
            body = _sse_body(
                [
                    {"type": "response.output_text.delta", "delta": "ok"},
                    {"type": "response.completed", "response": {"model": "gpt-6.2-sol"}},
                ]
            )
        return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})

    sleeps: list[float] = []
    _patch_runtime(monkeypatch, handler, sleeps=sleeps)
    res = await call_llm(provider, "sys", [{"role": "user", "content": "hi"}])
    assert res.content == "ok"
    assert attempts == 2
    assert sleeps == [2.0]


@pytest.mark.asyncio
async def test_chatgpt_oauth_retries_transient_http_503(monkeypatch: pytest.MonkeyPatch):
    provider = _oauth_provider()
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(503, text="Service Unavailable")
        if attempts == 2:
            return httpx.Response(502, text="Bad Gateway")
        return httpx.Response(
            200,
            text=_sse_body(
                [
                    {"type": "response.output_text.delta", "delta": "recovered"},
                    {"type": "response.completed", "response": {"model": "gpt-6.2-sol"}},
                ]
            ),
            headers={"content-type": "text/event-stream"},
        )

    sleeps: list[float] = []
    _patch_runtime(monkeypatch, handler, sleeps=sleeps)
    res = await call_llm(provider, "sys", [{"role": "user", "content": "hi"}])
    assert res.content == "recovered"
    assert attempts == 3
    assert sleeps == [2.0, 4.0]


@pytest.mark.asyncio
async def test_chatgpt_oauth_exhausts_retries_and_raises_provider_error(monkeypatch: pytest.MonkeyPatch):
    provider = _oauth_provider()
    attempts = 0
    overloaded_sse = _sse_body(
        [
            {
                "type": "error",
                "error": {"message": "Our servers are currently overloaded. Please try again later."},
            }
        ]
    )

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(200, text=overloaded_sse, headers={"content-type": "text/event-stream"})

    sleeps: list[float] = []
    _patch_runtime(monkeypatch, handler, sleeps=sleeps)

    with pytest.raises(ProviderError) as exc_info:
        await call_llm(provider, "sys", [{"role": "user", "content": "hi"}])

    msg = str(exc_info.value)
    assert "ChatGPT 接口错误" in msg
    assert "overloaded" in msg
    assert attempts == 4
    assert sleeps == [2.0, 4.0, 8.0]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "response_factory",
    [
        pytest.param(lambda: httpx.Response(429, text="rate limit exceeded"), id="http-429"),
        pytest.param(lambda: httpx.Response(400, json={"error": {"code": "invalid_request_error"}}), id="http-400"),
        pytest.param(
            lambda: httpx.Response(
                200,
                text=_sse_body(
                    [
                        {
                            "type": "error",
                            "error": {
                                "code": "rate_limit_exceeded",
                                "message": "Rate limit reached. Please try again later.",
                            },
                        }
                    ]
                ),
                headers={"content-type": "text/event-stream"},
            ),
            id="sse-rate-limit-exceeded",
        ),
    ],
)
async def test_chatgpt_oauth_does_not_retry_non_transient_errors(response_factory, monkeypatch: pytest.MonkeyPatch):
    provider = _oauth_provider()
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return response_factory()

    sleeps: list[float] = []
    _patch_runtime(monkeypatch, handler, sleeps=sleeps)

    with pytest.raises(ProviderError):
        await call_llm(provider, "sys", [{"role": "user", "content": "hi"}])

    assert attempts == 1
    assert sleeps == []


@pytest.mark.asyncio
async def test_chatgpt_oauth_401_refresh_composes_with_transient_retry(monkeypatch: pytest.MonkeyPatch):
    provider = _oauth_provider()
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(401, text="Unauthorized")
        if attempts == 2:
            return httpx.Response(503, text="Temporarily Unavailable")
        return httpx.Response(
            200,
            text=_sse_body(
                [
                    {"type": "response.output_text.delta", "delta": "auth+retry ok"},
                    {"type": "response.completed", "response": {"model": "gpt-6.2-sol"}},
                ]
            ),
            headers={"content-type": "text/event-stream"},
        )

    sleeps: list[float] = []
    refresh_calls: list[bool] = []
    _patch_runtime(monkeypatch, handler, sleeps=sleeps, refresh_calls=refresh_calls)

    res = await call_llm(provider, "sys", [{"role": "user", "content": "hi"}])
    assert res.content == "auth+retry ok"
    assert attempts == 3
    assert refresh_calls == [False, True, False]
    assert sleeps == [2.0]


@pytest.mark.asyncio
async def test_chatgpt_oauth_does_not_retry_after_partial_output(monkeypatch: pytest.MonkeyPatch):
    provider = _oauth_provider()
    attempts = 0
    partial_then_error = _sse_body(
        [
            {"type": "response.output_text.delta", "delta": "部分内容"},
            {
                "type": "error",
                "error": {"message": "Our servers are currently overloaded. Please try again later."},
            },
        ]
    )

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(200, text=partial_then_error, headers={"content-type": "text/event-stream"})

    sleeps: list[float] = []
    _patch_runtime(monkeypatch, handler, sleeps=sleeps)

    received: list[dict[str, str]] = []
    with pytest.raises(ProviderError):
        async for chunk in stream_llm(provider, "sys", [{"role": "user", "content": "hi"}]):
            received.append(chunk)

    assert received == [{"type": "text", "delta": "部分内容"}]
    assert attempts == 1
    assert sleeps == []


@pytest.mark.asyncio
async def test_chatgpt_oauth_retries_connect_error_but_not_read_timeout(monkeypatch: pytest.MonkeyPatch):
    provider = _oauth_provider()

    connect_attempts = 0

    def connect_handler(request: httpx.Request) -> httpx.Response:
        nonlocal connect_attempts
        connect_attempts += 1
        if connect_attempts == 1:
            raise httpx.ConnectError("connection reset", request=request)
        return httpx.Response(
            200,
            text=_sse_body(
                [
                    {"type": "response.output_text.delta", "delta": "connected"},
                    {"type": "response.completed", "response": {"model": "gpt-6.2-sol"}},
                ]
            ),
            headers={"content-type": "text/event-stream"},
        )

    sleeps_connect: list[float] = []
    _patch_runtime(monkeypatch, connect_handler, sleeps=sleeps_connect)
    res = await call_llm(provider, "sys", [{"role": "user", "content": "hi"}])
    assert res.content == "connected"
    assert connect_attempts == 2
    assert sleeps_connect == [2.0]

    timeout_attempts = 0

    def timeout_handler(request: httpx.Request) -> httpx.Response:
        nonlocal timeout_attempts
        timeout_attempts += 1
        raise httpx.ReadTimeout("timed out", request=request)

    sleeps_timeout: list[float] = []
    _patch_runtime(monkeypatch, timeout_handler, sleeps=sleeps_timeout)
    with pytest.raises(ProviderError):
        await call_llm(provider, "sys", [{"role": "user", "content": "hi"}])
    assert timeout_attempts == 1
    assert sleeps_timeout == []


@pytest.mark.asyncio
async def test_non_oauth_call_and_stream_retry_http_503(monkeypatch: pytest.MonkeyPatch):
    provider = _openai_provider()

    call_attempts = 0

    def call_handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_attempts
        call_attempts += 1
        if call_attempts == 1:
            return httpx.Response(503, text="upstream overloaded")
        return httpx.Response(
            200,
            json={
                "model": "gpt-6.2-sol",
                "choices": [{"message": {"content": "非oauth成功"}}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8},
            },
        )

    sleeps_call: list[float] = []
    _patch_runtime(monkeypatch, call_handler, sleeps=sleeps_call)
    res = await call_llm(provider, "sys", [{"role": "user", "content": "hi"}])
    assert res.content == "非oauth成功"
    assert call_attempts == 2
    assert sleeps_call == [2.0]

    stream_attempts = 0

    def stream_handler(request: httpx.Request) -> httpx.Response:
        nonlocal stream_attempts
        stream_attempts += 1
        if stream_attempts == 1:
            return httpx.Response(503, text="upstream overloaded")
        return httpx.Response(
            200,
            text=_sse_body([{"choices": [{"delta": {"content": "流式恢复"}}]}]),
            headers={"content-type": "text/event-stream"},
        )

    sleeps_stream: list[float] = []
    _patch_runtime(monkeypatch, stream_handler, sleeps=sleeps_stream)
    chunks = [chunk async for chunk in stream_llm(provider, "sys", [{"role": "user", "content": "hi"}])]
    assert chunks == [{"type": "text", "delta": "流式恢复"}]
    assert stream_attempts == 2
    assert sleeps_stream == [2.0]
