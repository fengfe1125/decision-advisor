import asyncio
import json
import threading
import time
from types import SimpleNamespace

from fastapi.testclient import TestClient

from evals.console import exporter, server


def test_background_image_progress_shows_the_prompts_sent_to_each_provider(tmp_path, monkeypatch):
    pid = "p20261202-120000-abcd"
    persona = tmp_path / "personas" / pid
    persona.mkdir(parents=True)
    (persona / "persona.json").write_text(json.dumps({"id": pid, "name": "周叙"}), encoding="utf-8")
    oauth = tmp_path / "oauth.json"
    oauth.touch()
    monkeypatch.setenv("EVAL_CONSOLE_DATA", str(tmp_path))
    monkeypatch.setenv("EVAL_CONSOLE_AUTH", "none")
    monkeypatch.setenv("ADVISOR_CHATGPT_OAUTH_PATH", str(oauth))
    monkeypatch.delenv("EVAL_IMAGE_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    request_sent = threading.Event()
    release_request = threading.Event()
    captured = {}

    async def token(**kwargs):
        return "fake-token"

    class ResponsesClient:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        def stream(self, method, url, *, headers, json):
            captured["responses_prompt"] = json["input"][0]["content"][0]["text"]
            request_sent.set()
            return self

        status_code = 403
        headers = {}

        async def aread(self):
            await asyncio.to_thread(release_request.wait, 5)
            return b"unsupported image generation"

    async def svg_response(provider, system_prompt, messages, **kwargs):
        captured["svg_system"] = system_prompt
        captured["svg_user"] = messages[0]["content"]
        return SimpleNamespace(
            content='<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 20"><rect width="20" height="20"/></svg>',
            model=provider.model,
        )

    monkeypatch.setattr(exporter, "get_valid_access_token", token)
    monkeypatch.setattr(exporter.httpx, "AsyncClient", ResponsesClient)
    monkeypatch.setattr(exporter, "call_llm", svg_response)

    url = f"/api/personas/{pid}/export/image"
    with TestClient(server.app) as client:
        assert client.get(f"{url}/progress").json() == {"status": "idle"}
        body = {"style": "portrait", "custom_prompt": "加入高铁元素"}
        started = client.post(f"{url}?background=true", json=body)
        assert started.status_code == 202
        try:
            assert request_sent.wait(3)
            running = client.get(f"{url}/progress")
            assert running.headers["Cache-Control"] == "no-store"
            assert running.json()["status"] == "running"
            assert running.json()["id"] == started.json()["id"]
            sent = running.json()["events"][-1]
            assert sent["stage"] == "responses"
            assert sent["prompt"] == captured["responses_prompt"]
            assert "加入高铁元素" in sent["prompt"]
            assert "fake-token" not in running.text
            assert client.post(url, json=body).status_code == 409
        finally:
            release_request.set()

        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            state = client.get(f"{url}/progress").json()
            if state["status"] != "running":
                break
            time.sleep(0.01)
        assert state["status"] == "done"
        assert [event["stage"] for event in state["events"]] == [
            "preparing", "auth", "responses", "fallback", "svg", "saving", "done",
        ]
        svg = state["events"][4]
        assert svg["system_prompt"] == captured["svg_system"]
        assert svg["prompt"] == captured["svg_user"]
        assert client.get(f"{url}/file").headers["Content-Type"].startswith("image/svg+xml")

        monkeypatch.setenv("EVAL_CONSOLE_AUTH", "main")
        assert client.get(f"{url}/progress").status_code == 401
        assert client.post(f"{url}?background=true", json=body).status_code == 401
