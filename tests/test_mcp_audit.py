from __future__ import annotations

import json

from fastapi.testclient import TestClient

from app.main import app

# Reuse the shared temp vault/config/db fixture.
from tests.test_app import temp_env  # noqa: F401

PASSWORD = "mcp-audit-pass"


def _client():
    client = TestClient(app)
    assert client.put("/api/config", json={"access_token": PASSWORD}).status_code == 200
    return client, {"Authorization": f"Bearer {PASSWORD}"}, {"X-Access-Token": PASSWORD}


def _call(client, hdrs, name, **arguments):
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}}
    result = client.post("/mcp", headers=hdrs, json=body).json()["result"]
    return result["isError"], result["content"][0]["text"]


def test_mcp_tools_list_and_edit_guards(temp_env):  # noqa: F811
    client, mcp, _ = _client()
    vault = temp_env["vault"]
    names = {t["name"] for t in client.post("/mcp", headers=mcp, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).json()["result"]["tools"]}
    assert {"list_memories", "edit_memory", "save_memory", "get_memory"} <= names

    err, text = _call(client, mcp, "list_memories", category="02-经历与感受")
    assert not err
    listing = json.loads(text)
    assert listing["total"] == 2 and all(i["category"] == "经历与感受" for i in listing["items"])
    _, all_text = _call(client, mcp, "list_memories")
    assert "secret_trauma" not in all_text  # sensitive docs are never listed

    # edit_memory: unique, exact replacement
    rel = "03-重要关系/张伟.md"
    err, text = _call(client, mcp, "edit_memory", path=rel, old_text="常给我泼冷水", new_text="常给我泼冷水，但很靠谱")
    assert not err, text
    assert "但很靠谱" in (vault / rel).read_text(encoding="utf-8")
    assert json.loads(text)["diff"].count("+") >= 1

    err, text = _call(client, mcp, "edit_memory", path=rel, old_text="不存在的句子", new_text="x")
    assert err and "找不到" in text

    # private blocks cannot be edited or overwritten wholesale
    err, text = _call(client, mcp, "edit_memory", path="00-核心自我/values.md", old_text="绝密银行卡123456", new_text="x")
    assert err
    err, text = _call(client, mcp, "save_memory", path="00-核心自我/values.md", action="update", content="# 覆盖")
    assert err and "私密" in text
    assert "绝密银行卡123456" in (vault / "00-核心自我/values.md").read_text(encoding="utf-8")

    # sensitive docs and the system protocol are off-limits
    err, _ = _call(client, mcp, "edit_memory", path="00-核心自我/secret_trauma.md", old_text="高度敏感", new_text="x")
    assert err
    err, text = _call(client, mcp, "save_memory", path="_系统协议/顾问人格与工作协议.md", action="update", content="# 改协议")
    assert err and "_系统协议" in text

    # create never overwrites an existing file
    err, text = _call(client, mcp, "save_memory", path=rel, content="# 张伟\n全新内容")
    assert err and "已存在" in text
    assert "但很靠谱" in (vault / rel).read_text(encoding="utf-8")


def test_mcp_audit_log_detail_stats_and_revert(temp_env):  # noqa: F811
    client, mcp, api = _client()
    vault = temp_env["vault"]
    init = {"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {"clientInfo": {"name": "claude-code", "version": "2.1"}}}
    assert client.post("/mcp", headers=mcp, json=init).status_code == 200

    _call(client, mcp, "search_memories", query="焦虑")
    new_rel = "02-经历与感受/2026/2026-12-08-新记忆.md"
    err, _ = _call(client, mcp, "save_memory", path=new_rel, content="---\ntitle: 新记忆\n---\n\n# 新记忆\n来自 Agent")
    assert not err
    rel = "03-重要关系/张伟.md"
    original = (vault / rel).read_text(encoding="utf-8")
    err, _ = _call(client, mcp, "edit_memory", path=rel, old_text="很好的朋友", new_text="大学室友、很好的朋友")
    assert not err
    _call(client, mcp, "get_memory", path="不存在.md")

    # auth required
    assert client.get("/api/mcp/logs").status_code == 401

    logs = client.get("/api/mcp/logs", headers=api).json()["items"]
    tools = [i["tool"] for i in logs]
    assert tools[:5] == ["get_memory", "edit_memory", "save_memory", "search_memories", "initialize"]
    assert logs[0]["ok"] is False and logs[0]["error"]
    assert logs[-1]["kind"] == "connect" and logs[-1]["args"]["client"] == "claude-code"
    assert logs[1]["client_label"] == "访问密码直连" and logs[1]["revertable"]
    assert "diff" not in logs[1] and logs[1]["has_diff"]

    writes = client.get("/api/mcp/logs", params={"kind": "write"}, headers=api).json()["items"]
    assert [w["tool"] for w in writes] == ["edit_memory", "save_memory"]
    assert client.get("/api/mcp/logs", params={"status": "error"}, headers=api).json()["items"][0]["tool"] == "get_memory"

    stats = client.get("/api/mcp/stats", params={"days": 7, "tz": "Asia/Shanghai"}, headers=api).json()
    assert stats["totals"]["calls"] == 4 and stats["totals"]["writes"] == 2 and stats["totals"]["errors"] == 1
    assert stats["totals"]["connects"] == 1 and len(stats["series"]) == 7
    assert {t["tool"] for t in stats["tools"]} >= {"edit_memory", "save_memory"}

    edit_id, create_id = writes[0]["id"], writes[1]["id"]
    detail = client.get(f"/api/mcp/logs/{edit_id}", headers=api).json()
    assert detail["can_revert"] and "+大学室友" in detail["diff"].replace(" ", "")

    # Revert the edit → original content restored, logged, and not revertable twice.
    res = client.post(f"/api/mcp/logs/{edit_id}/revert", json={"source": "ios"}, headers=api)
    assert res.status_code == 200, res.text
    assert (vault / rel).read_text(encoding="utf-8") == original
    again = client.post(f"/api/mcp/logs/{edit_id}/revert", headers=api)
    assert again.status_code == 409
    detail = client.get(f"/api/mcp/logs/{edit_id}", headers=api).json()
    assert detail["reverted"] and not detail["can_revert"]
    revert_row = client.get("/api/mcp/logs", params={"tool": "revert"}, headers=api).json()["items"][0]
    assert revert_row["source"] == "ios" and revert_row["revert_of"] == edit_id and not revert_row["revertable"]

    # A file changed after the MCP write cannot be blindly reverted.
    (vault / new_rel).write_text("手动改过", encoding="utf-8")
    blocked = client.get(f"/api/mcp/logs/{create_id}", headers=api).json()
    assert not blocked["can_revert"] and "又被修改" in blocked["revert_block_reason"]
    assert client.post(f"/api/mcp/logs/{create_id}/revert", headers=api).status_code == 409
    # Restoring the MCP version re-enables revert, which deletes the created file.
    (vault / new_rel).write_text("---\ntitle: 新记忆\n---\n\n# 新记忆\n来自 Agent\n", encoding="utf-8")
    ok = client.post(f"/api/mcp/logs/{create_id}/revert", headers=api).json()
    assert ok["deleted"] and not (vault / new_rel).exists()


def test_private_blocks_masked_in_audit_diff(temp_env):  # noqa: F811
    client, mcp, api = _client()
    err, _ = _call(client, mcp, "edit_memory", path="00-核心自我/values.md", old_text="1. 自主权", new_text="1. 自主权与自由")
    assert not err
    item = client.get("/api/mcp/logs", params={"kind": "write"}, headers=api).json()["items"][0]
    detail = client.get(f"/api/mcp/logs/{item['id']}", headers=api).json()
    assert "绝密银行卡" not in json.dumps(detail, ensure_ascii=False)
    assert "自主权与自由" in detail["diff"]


def test_memory_overview(temp_env):  # noqa: F811
    client, _, api = _client()
    data = client.get("/api/memories/overview", headers=api).json()
    assert data["hidden_sensitive"] == 1
    assert data["total"] == sum(c["count"] for c in data["categories"])
    assert any(p["name"] == "张伟" for p in data["people"])
    ids = {n["id"] for n in data["graph"]["nodes"]}
    assert "00-核心自我/secret_trauma.md" not in ids
    assert all("degree" in n for n in data["graph"]["nodes"])
    assert {m["month"] for m in data["months"]} >= {"2024-05", "2026-06"}
    full = client.get("/api/memories/overview", params={"include_sensitive": True}, headers=api).json()
    assert full["hidden_sensitive"] == 0 and full["total"] == data["total"] + 1
