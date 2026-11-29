from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from app import accounts, monitoring
from app.config import ProviderPreset
from app.main import app
from app.providers import build_provider_request

# Reuse the shared temp vault/config/db fixture.
from tests.test_app import temp_env  # noqa: F401

PNG_B64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="


@pytest.fixture(autouse=True)
def _reset_state():
    accounts.reset_rate_limits()
    monitoring.reset()
    yield
    accounts.reset_rate_limits()


def test_account_register_login_and_auth(temp_env):  # noqa: F811
    client = TestClient(app)
    # Server access password doubles as the invite code.
    assert client.put("/api/config", json={"access_token": "invite-pass"}).status_code == 200

    status = client.get("/api/auth/status").json()
    assert status["auth_required"] and not status["has_accounts"] and status["registration_requires_invite"]

    bad = client.post("/api/account/register", json={"username": "rowan", "password": "pw123456", "invite_code": "nope"})
    assert bad.status_code == 403

    reg = client.post(
        "/api/account/register",
        json={"username": "rowan", "password": "pw123456", "invite_code": "invite-pass", "display_name": "Rowan"},
    )
    assert reg.status_code == 200, reg.text
    assert reg.json()["account"]["display_name"] == "Rowan"
    assert reg.json()["token"].startswith("das_")

    dup = client.post("/api/account/register", json={"username": "ROWAN", "password": "pw123456", "invite_code": "invite-pass"})
    assert dup.status_code == 409

    assert client.post("/api/account/login", json={"username": "rowan", "password": "wrong-pass"}).status_code == 401
    login = client.post("/api/account/login", json={"username": "rowan", "password": "pw123456", "device": "Mac"})
    assert login.status_code == 200
    token = login.json()["token"]

    # Protected routes: no token / wrong token rejected, session token and legacy password accepted.
    assert client.get("/api/health").status_code == 401
    assert client.get("/api/health", headers={"X-Access-Token": "das_forged"}).status_code == 401
    assert client.get("/api/health", headers={"X-Access-Token": token}).status_code == 200
    assert client.get("/api/health", headers={"X-Access-Token": "invite-pass"}).status_code == 200

    me = client.get("/api/account/me", headers={"X-Access-Token": token}).json()
    assert me["account"]["username"] == "rowan" and me["legacy_token"] is False
    assert me["session_id"] == accounts.session_id_for_token(token)
    assert client.get("/api/account/me", headers={"X-Access-Token": "invite-pass"}).json()["legacy_token"] is True

    # Password change signs out other sessions, keeps the current one.
    other = client.post("/api/account/login", json={"username": "rowan", "password": "pw123456"}).json()["token"]
    changed = client.post(
        "/api/account/password",
        json={"old_password": "pw123456", "new_password": "newpass99"},
        headers={"X-Access-Token": token},
    )
    assert changed.status_code == 200
    assert client.get("/api/health", headers={"X-Access-Token": other}).status_code == 401
    assert client.get("/api/health", headers={"X-Access-Token": token}).status_code == 200

    assert client.post("/api/account/logout", headers={"X-Access-Token": token}).json()["revoked"] is True
    assert client.get("/api/health", headers={"X-Access-Token": token}).status_code == 401


def test_login_rate_limit(temp_env):  # noqa: F811
    client = TestClient(app)
    client.post("/api/account/register", json={"username": "solo", "password": "pw123456"})
    codes = [
        client.post("/api/account/login", json={"username": "solo", "password": "bad-pass"}).status_code
        for _ in range(accounts._FAIL_LIMIT + 1)
    ]
    assert codes[-1] == 429


def test_status_page_and_metrics(temp_env):  # noqa: F811
    client = TestClient(app)
    page = client.get("/admin")
    assert page.status_code == 200 and "决策顾问 · 后台" in page.text
    assert page.headers["x-frame-options"] == "DENY" and "noindex" in page.headers["x-robots-tag"]
    legacy = client.get("/status", follow_redirects=False)
    assert legacy.status_code == 307 and legacy.headers["location"] == "/admin"
    assert client.get("/api/status/ping").json()["ok"] is True

    client.get("/api/health")
    client.get("/api/memories/file", params={"path": "../../etc/passwd"})
    metrics = client.get("/api/status/metrics")
    assert metrics.status_code == 200
    data = metrics.json()
    assert data["overall"] in {"ok", "warn", "down"}
    assert len(data["series"]) == monitoring.HISTORY_MINUTES
    assert data["hour"]["requests"] >= 2
    ids = {c["id"] for c in data["components"]}
    assert {"api", "database", "vault", "index", "model", "accounts"} <= ids
    # Dashboard polling does not count as traffic.
    assert all(not r["route"].startswith("/api/status") for r in data["top_routes"])

    # Once an account exists, metrics require login.
    client.post("/api/account/register", json={"username": "ops", "password": "pw123456"})
    assert client.get("/api/status/metrics").status_code == 401


def test_provider_requests_include_images():
    msgs = [{"role": "user", "content": "这张图是什么？", "images": [{"media_type": "image/png", "data": PNG_B64}]}]

    gpt = ProviderPreset(id="g", name="g", kind="chatgpt_oauth", base_url="https://api.openai.com/v1", model="gpt-5.4")
    _, _, body = build_provider_request(gpt, "sys", msgs, oauth_access_token="tok")
    parts = body["input"][0]["content"]
    assert parts[0] == {"type": "input_text", "text": "这张图是什么？"}
    assert parts[1]["type"] == "input_image" and parts[1]["image_url"].startswith("data:image/png;base64,")

    oai = ProviderPreset(id="o", name="o", kind="openai_compatible", base_url="https://api.openai.com/v1", model="gpt-6.2-sol", api_key="k")
    _, _, body = build_provider_request(oai, "sys", msgs)
    assert body["messages"][1]["content"][1]["image_url"]["url"].startswith("data:image/png;base64,")

    claude = ProviderPreset(id="c", name="c", kind="claude", base_url="https://api.anthropic.com", model="claude-sonnet-5-5", api_key="k")
    _, _, body = build_provider_request(claude, "sys", msgs)
    blocks = body["messages"][0]["content"]
    assert blocks[0]["type"] == "image" and blocks[0]["source"]["data"] == PNG_B64
    assert blocks[-1] == {"type": "text", "text": "这张图是什么？"}

    gemini = ProviderPreset(id="m", name="m", kind="gemini", base_url="https://generativelanguage.googleapis.com", model="gemini-4-neon", api_key="k")
    _, _, body = build_provider_request(gemini, "sys", msgs)
    assert body["contents"][0]["parts"][0]["inline_data"]["mime_type"] == "image/png"

    ds = ProviderPreset(id="d", name="d", kind="deepseek", base_url="https://api.deepseek.com/v1", model="deepseek-v4-pro", api_key="k")
    _, _, body = build_provider_request(ds, "sys", msgs)
    assert isinstance(body["messages"][1]["content"], str) and "不支持识别图片" in body["messages"][1]["content"]

    # Image-only user turn: Claude gets no empty text block.
    _, _, body = build_provider_request(claude, "sys", [{"role": "user", "content": "", "images": msgs[0]["images"]}])
    assert all(b["type"] == "image" for b in body["messages"][0]["content"])


def test_chat_stream_persists_image_attachments(temp_env, monkeypatch: pytest.MonkeyPatch):  # noqa: F811
    seen: dict = {}

    async def fake_stream_llm(provider, system_prompt, messages, **kwargs):
        seen["messages"] = messages
        yield {"type": "text", "delta": "看到了一张图。"}

    monkeypatch.setattr("app.main.stream_llm", fake_stream_llm)
    client = TestClient(app)
    payload = {
        "messages": [{"role": "user", "content": "", "images": [{"media_type": "image/png", "data": PNG_B64}]}],
        "mode": "chat",
    }
    with client.stream("POST", "/api/chat/stream", json=payload) as resp:
        assert resp.status_code == 200
        events = [json.loads(line[5:]) for line in resp.iter_lines() if line.startswith("data:")]
    sid = next(e for e in events if e["type"] == "meta")["session_id"]
    assert seen["messages"][-1]["images"][0]["data"] == PNG_B64

    detail = client.get(f"/api/sessions/{sid}").json()
    assert detail["title"] == "图片对话"
    assert detail["messages"][0]["attachments"][0]["media_type"] == "image/png"
    assert detail["messages"][1]["attachments"] == []

    bad = dict(payload, messages=[{"role": "user", "content": "x", "images": [{"media_type": "text/html", "data": "AAAA"}]}])
    assert client.post("/api/chat/stream", json=bad).status_code == 400


def test_invite_codes_single_use_revoke_and_bootstrap(temp_env):  # noqa: F811
    client = TestClient(app)
    # No access password and no accounts: the very first account needs no invite.
    assert client.get("/api/auth/status").json()["registration_requires_invite"] is False
    first = client.post("/api/account/register", json={"username": "owner", "password": "pw123456"})
    assert first.status_code == 200
    token = first.json()["token"]
    hdr = {"X-Access-Token": token}

    # After that, registering requires an invite.
    assert client.get("/api/auth/status").json()["registration_requires_invite"] is True
    assert client.post("/api/account/register", json={"username": "guest", "password": "pw123456"}).status_code == 403

    # Invite management requires login.
    assert client.post("/api/account/invites", json={}).status_code == 401
    made = client.post("/api/account/invites", json={"expires_days": 3, "note": "手机"}, headers=hdr)
    assert made.status_code == 200, made.text
    code = made.json()["code"]
    assert code.startswith("DA-") and len(code) == 12
    invite = made.json()["invite"]
    assert invite["state"] == "active" and invite["hint"] == code[-4:] and invite["created_by"] == "owner"

    listed = client.get("/api/account/invites", headers=hdr).json()["items"]
    assert [i["id"] for i in listed] == [invite["id"]]
    assert "code" not in listed[0] and all(code not in json.dumps(i) for i in listed)

    # Codes are case/format-insensitive and single-use.
    loose = code.lower().replace("-", " ")
    ok = client.post("/api/account/register", json={"username": "guest", "password": "pw123456", "invite_code": loose})
    assert ok.status_code == 200, ok.text
    reuse = client.post("/api/account/register", json={"username": "guest2", "password": "pw123456", "invite_code": code})
    assert reuse.status_code == 403 and "已被使用" in reuse.json()["detail"]
    used = client.get("/api/account/invites", headers=hdr).json()["items"][0]
    assert used["state"] == "used" and used["used_by"] == "guest"

    # Revoked codes stop working; used codes cannot be revoked.
    assert client.delete(f"/api/account/invites/{invite['id']}", headers=hdr).status_code == 404
    second = client.post("/api/account/invites", json={}, headers=hdr).json()
    assert client.delete(f"/api/account/invites/{second['invite']['id']}", headers=hdr).status_code == 200
    revoked = client.post(
        "/api/account/register", json={"username": "guest3", "password": "pw123456", "invite_code": second["code"]}
    )
    assert revoked.status_code == 403 and "撤销" in revoked.json()["detail"]


def test_access_password_still_works_as_invite(temp_env):  # noqa: F811
    client = TestClient(app)
    assert client.put("/api/config", json={"access_token": "server-pass"}).status_code == 200
    reg = client.post(
        "/api/account/register", json={"username": "a1", "password": "pw123456", "invite_code": "server-pass"}
    )
    assert reg.status_code == 200
    # Legacy access password may also manage invites.
    made = client.post("/api/account/invites", json={}, headers={"X-Access-Token": "server-pass"})
    assert made.status_code == 200 and made.json()["invite"]["created_by"] == "管理员"



def test_admin_role_accounts_and_sessions(temp_env):  # noqa: F811
    client = TestClient(app)
    owner = client.post("/api/account/register", json={"username": "owner", "password": "pw123456"}).json()
    assert owner["account"]["is_admin"] is True  # first account is admin
    oh = {"X-Access-Token": owner["token"]}

    code = client.post("/api/account/invites", json={}, headers=oh).json()["code"]
    member = client.post(
        "/api/account/register", json={"username": "kid", "password": "pw123456", "invite_code": code, "device": "Mac"}
    ).json()
    assert member["account"]["is_admin"] is False  # invitees are members
    mh = {"X-Access-Token": member["token"]}
    client.post("/api/account/login", json={"username": "kid", "password": "pw123456", "device": "iPad"})

    # Members cannot use admin APIs.
    assert client.get("/api/admin/accounts", headers=mh).status_code == 403
    assert client.get("/api/admin/accounts").status_code == 401

    items = client.get("/api/admin/accounts", headers=oh).json()["items"]
    kid = next(a for a in items if a["username"] == "kid")
    assert {s["device"] for s in kid["sessions"]} == {"iPad", "Mac"}
    assert all(len(s["id"]) == 16 for s in kid["sessions"]) and "token" not in json.dumps(kid)

    # Kick one device.
    ipad = next(s for s in kid["sessions"] if s["device"] == "iPad")
    assert client.delete(f"/api/admin/sessions/{ipad['id']}", headers=oh).status_code == 200
    assert client.delete(f"/api/admin/sessions/{ipad['id']}", headers=oh).status_code == 404
    assert client.delete("/api/admin/sessions/not-a-hex-id", headers=oh).status_code == 404
    assert client.get("/api/health", headers=mh).status_code == 200  # the other kid session survives

    # Sign out every device of an account.
    assert client.post("/api/admin/accounts/kid/signout", headers=oh).json()["revoked"] == 1
    assert client.get("/api/health", headers=mh).status_code == 401

    # Role changes; the last admin cannot be demoted.
    assert client.post("/api/admin/accounts/owner/role", json={"is_admin": False}, headers=oh).status_code == 409
    promoted = client.post("/api/admin/accounts/kid/role", json={"is_admin": True}, headers=oh)
    assert promoted.status_code == 200 and promoted.json()["account"]["is_admin"] is True
    assert client.post("/api/admin/accounts/ghost/role", json={"is_admin": True}, headers=oh).status_code == 404


def test_existing_accounts_get_an_admin_on_migration(temp_env):  # noqa: F811
    from app.db import get_conn

    client = TestClient(app)
    client.post("/api/account/register", json={"username": "solo", "password": "pw123456"})
    with get_conn() as conn:
        conn.execute("UPDATE accounts SET is_admin = 0")
    accounts.init_account_tables()
    token = client.post("/api/account/login", json={"username": "solo", "password": "pw123456"}).json()["token"]
    me = client.get("/api/account/me", headers={"X-Access-Token": token}).json()
    assert me["account"]["is_admin"] is True
