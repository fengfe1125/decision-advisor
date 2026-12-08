"""MCP 调用与记忆修改审计日志（v0.49）。

每次 MCP `initialize` / `tools/call` 都记一行；写入类工具额外保存写入前后的原文与去隐私 diff，
让网页后台、macOS 与 iOS App 能查看 Agent 改了什么，并在没有后续改动时一键撤销。
"""
from __future__ import annotations

import difflib
import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from .db import _now_iso, get_conn
from .memory_store import MemoryStore, strip_private_blocks

WRITE_TOOLS = {"add_inbox_note", "save_memory", "edit_memory"}
LONG_ARG_KEYS = {"content", "text", "old_text", "new_text"}
ARG_PREVIEW_CHARS = 300
DIFF_MAX_LINES = 400
MAX_ROWS = 5000
PRUNE_EVERY = 200

TOOL_LABELS = {
    "initialize": "建立连接",
    "get_core_self": "读取核心自我",
    "search_memories": "检索记忆",
    "get_memory": "读取记忆",
    "list_memories": "浏览记忆列表",
    "get_timeline": "读取时间轴",
    "add_inbox_note": "追加速记",
    "save_memory": "写入记忆",
    "edit_memory": "精确修改记忆",
    "list_chat_sessions": "列出对话",
    "search_chat_history": "检索对话原文",
    "get_chat_messages": "读取对话原文",
    "revert": "撤销修改",
}


class AuditError(Exception):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


def tool_kind(tool: str, method: str = "tools/call") -> str:
    if method == "initialize":
        return "connect"
    return "write" if tool in WRITE_TOOLS or tool == "revert" else "read"


def summarize_args(args: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in (args or {}).items():
        if isinstance(value, str) and (key in LONG_ARG_KEYS or len(value) > ARG_PREVIEW_CHARS):
            if len(value) > ARG_PREVIEW_CHARS:
                value = f"{value[:ARG_PREVIEW_CHARS]}…（共 {len(value)} 字）"
        out[key] = value
    return out


def privacy_diff(rel_path: str, before: str | None, after: str | None) -> str:
    """Unified diff of the change with <private> blocks masked on both sides."""
    old = strip_private_blocks(before or "")
    new = strip_private_blocks(after or "")
    lines = list(
        difflib.unified_diff(
            old.splitlines(),
            new.splitlines(),
            fromfile=f"a/{rel_path}" if before is not None else "/dev/null",
            tofile=f"b/{rel_path}" if after is not None else "/dev/null",
            lineterm="",
            n=3,
        )
    )
    if len(lines) > DIFF_MAX_LINES:
        lines = lines[:DIFF_MAX_LINES] + [f"…（diff 共 {len(lines)} 行，已截断）"]
    return "\n".join(lines)


def record(
    *,
    method: str,
    tool: str = "",
    args: dict[str, Any] | None = None,
    identity: dict[str, str] | None = None,
    source: str = "mcp",
    ok: bool = True,
    error: str = "",
    duration_ms: float = 0.0,
    result_chars: int = 0,
    path: str = "",
    action: str = "",
    snapshot: str = "",
    before: str | None = None,
    after: str | None = None,
    revert_of: int | None = None,
) -> int:
    ident = identity or {}
    kind = tool_kind(tool, method)
    changed = kind == "write" and ok and path and before != after
    diff = privacy_diff(path, before, after) if changed else ""
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO mcp_audit_log (
                created_at, ts, source, client_id, client_name, auth_kind, method, tool, kind,
                args_json, ok, error, duration_ms, result_chars, path, action, snapshot, diff,
                before_content, after_content, revert_of
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                _now_iso(),
                time.time(),
                source,
                ident.get("client_id", ""),
                ident.get("client_name", ""),
                ident.get("auth_kind", ""),
                method,
                tool,
                kind,
                json.dumps(summarize_args(args or {}), ensure_ascii=False),
                1 if ok else 0,
                (error or "")[:1000],
                round(float(duration_ms), 1),
                int(result_chars),
                path,
                action,
                snapshot,
                diff,
                before if changed else None,
                after if changed else None,
                revert_of,
            ),
        )
        new_id = int(cur.lastrowid)
        if new_id % PRUNE_EVERY == 0:
            conn.execute("DELETE FROM mcp_audit_log WHERE id <= ?", (new_id - MAX_ROWS,))
    return new_id


def _client_label(row: dict[str, Any]) -> str:
    if row.get("source") != "mcp":
        return row.get("client_name") or "App"
    if row.get("auth_kind") == "password":
        return "访问密码直连"
    if row.get("auth_kind") == "open":
        return "本机（未设访问密码）"
    return row.get("client_name") or row.get("client_id") or "OAuth 客户端"


def _public_row(row: Any, *, full: bool = False) -> dict[str, Any]:
    item = dict(row)
    before = item.pop("before_content", None)
    after = item.pop("after_content", None)
    try:
        item["args"] = json.loads(item.pop("args_json") or "{}")
    except Exception:
        item["args"] = {}
    item["ok"] = bool(item["ok"])
    item["client_label"] = _client_label(item)
    item["tool_label"] = TOOL_LABELS.get(item["tool"] or item["method"], item["tool"] or item["method"])
    item["has_diff"] = bool(item["diff"])
    item["reverted"] = bool(item["reverted_at"])
    item["revertable"] = bool(
        item["kind"] == "write" and item["ok"] and item["has_diff"] and not item["reverted"]
        and item["revert_of"] is None and after is not None
    )
    args = item["args"] if isinstance(item["args"], dict) else {}
    item["summary"] = item["path"] or str(args.get("query") or args.get("client") or args.get("text") or args.get("session_id") or "")[:120]
    if not full:
        item.pop("diff", None)
    else:
        item["args_pretty"] = json.dumps(item["args"], ensure_ascii=False, indent=2)
        item["created_file"] = before is None and after is not None
        item["deleted_file"] = after is None and before is not None
    return item


def list_logs(
    *,
    kind: str = "",
    tool: str = "",
    client: str = "",
    status: str = "",
    path: str = "",
    before_id: int = 0,
    limit: int = 50,
) -> dict[str, Any]:
    limit = max(1, min(200, int(limit or 50)))
    where, params = [], []
    if kind in {"read", "write", "connect"}:
        where.append("kind = ?")
        params.append(kind)
    if tool:
        where.append("tool = ?")
        params.append(tool)
    if client:
        where.append("(client_id = ? OR client_name = ?)")
        params += [client, client]
    if status == "error":
        where.append("ok = 0")
    elif status == "ok":
        where.append("ok = 1")
    if path:
        where.append("INSTR(path, ?) > 0")
        params.append(path)
    if before_id > 0:
        where.append("id < ?")
        params.append(before_id)
    sql = "SELECT * FROM mcp_audit_log"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY id DESC LIMIT ?"
    with get_conn() as conn:
        rows = conn.execute(sql, (*params, limit + 1)).fetchall()
    items = [_public_row(r) for r in rows[:limit]]
    return {"items": items, "next_before_id": items[-1]["id"] if len(rows) > limit else None}


def _read_current(store: MemoryStore, rel_path: str) -> str | None:
    full = store.resolve_safe_path(rel_path)
    return full.read_text(encoding="utf-8") if full.exists() else None


def _revert_block_reason(store: MemoryStore, row: Any) -> str:
    if row["kind"] != "write" or not row["ok"]:
        return "只有成功的写入操作可以撤销"
    if row["revert_of"] is not None:
        return "这本身是一次撤销操作"
    if row["reverted_at"]:
        return f"已于 {row['reverted_at'][:16].replace('T', ' ')} 被撤销"
    if row["after_content"] is None or not row["path"]:
        return "这次调用没有改动记忆内容"
    try:
        current = _read_current(store, row["path"])
    except ValueError:
        return "路径无效"
    if current != row["after_content"]:
        return "这篇记忆在此之后又被修改过，不能直接撤销，请打开记忆手动编辑"
    return ""


def get_log(log_id: int, store: MemoryStore) -> dict[str, Any]:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM mcp_audit_log WHERE id = ?", (log_id,)).fetchone()
    if not row:
        raise AuditError("记录不存在", 404)
    item = _public_row(row, full=True)
    reason = _revert_block_reason(store, row)
    item["can_revert"] = not reason
    item["revert_block_reason"] = reason
    try:
        item["path_exists"] = bool(row["path"]) and store.resolve_safe_path(row["path"]).exists()
    except ValueError:
        item["path_exists"] = False
    return item


def revert(log_id: int, store: MemoryStore, *, actor: str, source: str) -> dict[str, Any]:
    """Restore the file to its content before the logged write. Returns the new log entry."""
    from .git_backup import create_snapshot, trigger_basic_memory_reindex
    from .search_index import sync_vault_index

    with get_conn() as conn:
        row = conn.execute("SELECT * FROM mcp_audit_log WHERE id = ?", (log_id,)).fetchone()
    if not row:
        raise AuditError("记录不存在", 404)
    reason = _revert_block_reason(store, row)
    if reason:
        raise AuditError(reason, 409)

    rel = row["path"]
    full = store.resolve_safe_path(rel)
    current = row["after_content"]
    restored = row["before_content"]
    started = time.perf_counter()
    if restored is None:
        full.unlink()
    else:
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_text(restored, encoding="utf-8")
    label = row["client_name"] or row["client_id"] or "MCP"
    snap = create_snapshot(store.vault_path, f"revert: {actor} 撤销 {label} 对 {rel} 的修改（记录 #{log_id}）")
    sync_vault_index(store)
    trigger_basic_memory_reindex()

    now = _now_iso()
    with get_conn() as conn:
        conn.execute(
            "UPDATE mcp_audit_log SET reverted_at = ?, reverted_by = ? WHERE id = ?",
            (now, actor, log_id),
        )
    new_id = record(
        method="revert",
        tool="revert",
        args={"log_id": log_id},
        identity={"client_name": actor, "auth_kind": "account"},
        source=source,
        duration_ms=(time.perf_counter() - started) * 1000,
        path=rel,
        action="delete" if restored is None else "restore",
        snapshot=(snap or {}).get("hash", "") if isinstance(snap, dict) else "",
        before=current,
        after=restored,
        revert_of=log_id,
    )
    return {"ok": True, "path": rel, "deleted": restored is None, "revert_log_id": new_id, "snapshot": snap}


def _zone(tz: str) -> Any:
    try:
        return ZoneInfo(tz) if tz else datetime.now().astimezone().tzinfo
    except Exception:
        return timezone.utc


def stats(*, days: int = 14, tz: str = "") -> dict[str, Any]:
    days = max(1, min(90, int(days or 14)))
    zone = _zone(tz)
    today = datetime.now(zone).date()
    start_day = today - timedelta(days=days - 1)
    start_ts = datetime.combine(start_day, datetime.min.time(), tzinfo=zone).timestamp()
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT ts, source, tool, kind, ok, client_id, client_name, auth_kind, duration_ms, reverted_at "
            "FROM mcp_audit_log WHERE ts >= ?",
            (start_ts,),
        ).fetchall()
        total_all = conn.execute("SELECT COUNT(*) AS c FROM mcp_audit_log").fetchone()["c"]
        last = conn.execute("SELECT created_at FROM mcp_audit_log WHERE source = 'mcp' ORDER BY id DESC LIMIT 1").fetchone()

    buckets = {
        (start_day + timedelta(days=i)).isoformat(): {"read": 0, "write": 0, "connect": 0, "errors": 0}
        for i in range(days)
    }
    tools: dict[str, dict[str, Any]] = {}
    clients: dict[str, dict[str, Any]] = {}
    totals = {"calls": 0, "reads": 0, "writes": 0, "errors": 0, "reverted": 0, "connects": 0}
    durations: list[float] = []
    for r in rows:
        r = dict(r)
        day = datetime.fromtimestamp(r["ts"], zone).date().isoformat()
        b = buckets.get(day)
        if b is None or r["source"] != "mcp":
            continue
        if not r["ok"]:
            b["errors"] += 1
            totals["errors"] += 1
        b[r["kind"]] = b.get(r["kind"], 0) + 1
        if r["kind"] == "connect":
            totals["connects"] += 1
            continue
        totals["calls"] += 1
        totals["writes" if r["kind"] == "write" else "reads"] += 1
        if r["reverted_at"]:
            totals["reverted"] += 1
        durations.append(float(r["duration_ms"] or 0))
        t = tools.setdefault(r["tool"], {"tool": r["tool"], "label": TOOL_LABELS.get(r["tool"], r["tool"]), "count": 0, "errors": 0, "kind": r["kind"]})
        t["count"] += 1
        t["errors"] += 0 if r["ok"] else 1
        label = _client_label(r)
        c = clients.setdefault(label, {"label": label, "client_id": r["client_id"], "count": 0, "writes": 0})
        c["count"] += 1
        c["writes"] += 1 if r["kind"] == "write" else 0
    durations.sort()
    p95 = durations[min(len(durations) - 1, int(len(durations) * 0.95))] if durations else 0.0
    return {
        "days": days,
        "series": [{"day": d, **v} for d, v in buckets.items()],
        "totals": {**totals, "p95_ms": round(p95, 1), "all_time": total_all},
        "tools": sorted(tools.values(), key=lambda x: -x["count"]),
        "clients": sorted(clients.values(), key=lambda x: -x["count"]),
        "last_call_at": last["created_at"] if last else None,
    }


def _fill_months(months: dict[str, int]) -> list[dict[str, Any]]:
    """Continuous YYYY-MM axis (empty months as 0) so the time scale is not distorted."""
    keys = sorted(k for k in months if k[:4].isdigit() and k[5:7].isdigit())
    if not keys:
        return []
    y, m = int(keys[0][:4]), int(keys[0][5:7])
    end_y, end_m = int(keys[-1][:4]), int(keys[-1][5:7])
    out = []
    while (y, m) <= (end_y, end_m) and len(out) < 600:
        key = f"{y:04d}-{m:02d}"
        out.append({"month": key, "count": months.get(key, 0)})
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def memory_overview(store: MemoryStore, *, include_sensitive: bool = False) -> dict[str, Any]:
    """Aggregate view of the vault for the admin visualisation page."""
    from collections import Counter

    from .git_backup import list_snapshots
    from .memory_store import CATEGORY_ORDER, SYSTEM_PREFIX
    from .search_index import get_knowledge_graph

    graph = get_knowledge_graph(store, allow_sensitive=include_sensitive)
    all_docs = store.scan_all(include_system=False)
    docs = [d for d in all_docs if include_sensitive or d.privacy != "sensitive"]
    by_cat = Counter(d.category for d in docs)
    months = Counter((d.event_time or "")[:7] for d in docs if len(d.event_time or "") >= 7 and d.event_time[4] == "-")
    people = Counter(p for d in docs for p in d.people)
    summaries = {d.rel_path: d.to_summary() for d in docs}
    emotions = Counter(e for s in summaries.values() for e in s["emotions"])
    importance = Counter(d.importance for d in docs)
    privacy = Counter(d.privacy for d in docs)
    for node in graph["nodes"]:
        s = summaries.get(node["id"])
        if s:
            node["event_time"] = s["event_time"]
            node["people"] = s["people"]
            node["snippet"] = strip_private_blocks(s["snippet"])
            node["privacy"] = s["privacy"]
    degree: Counter[str] = Counter()
    for e in graph["edges"]:
        degree[e["source"]] += 1
        degree[e["target"]] += 1
    for node in graph["nodes"]:
        node["degree"] = degree.get(node["id"], 0)
    hidden = len(all_docs) - len(docs)
    return {
        "total": len(docs),
        "hidden_sensitive": hidden,
        "categories": [
            {"id": k, "label": v, "count": by_cat.get(k, 0)} for k, v in CATEGORY_ORDER if k != SYSTEM_PREFIX
        ],
        "months": _fill_months(months),
        "people": [{"name": n, "count": c} for n, c in people.most_common(15)],
        "emotions": [{"name": n, "count": c} for n, c in emotions.most_common(15)],
        "importance": [{"level": i, "count": importance.get(i, 0)} for i in range(1, 11)],
        "privacy": dict(privacy),
        "graph": graph,
        "snapshots": list_snapshots(Path(store.vault_path), limit=12),
    }
