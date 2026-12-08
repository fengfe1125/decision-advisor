from __future__ import annotations

import hmac
import html
import json
import re
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, StreamingResponse
from pydantic import BaseModel, Field

from . import accounts, mcp_audit, monitoring
from .chatgpt_oauth import (
    ChatGPTOAuthError,
    complete_chatgpt_oauth_callback,
    get_default_loopback_port,
    get_pending_flow_status,
    get_public_oauth_status,
    logout_chatgpt_oauth,
    parse_callback_url_params,
    refresh_chatgpt_models,
    start_chatgpt_oauth_flow,
)
from .config import (
    APP_VERSION,
    ProviderPreset,
    ensure_chatgpt_oauth_provider,
    get_data_dir,
    get_deployment_mode,
    load_config,
    merge_config_update,
    normalize_reasoning_effort,
    save_config,
    serialize_public_config,
)
from .db import (
    append_message,
    get_conn,
    get_db_path,
    get_extraction_checkpoint,
    claim_chat_turn,
    claim_client_op,
    client_chat_session,
    create_session,
    delete_session,
    get_session,
    init_db,
    list_sessions,
    log_proposals,
    release_client_op,
    reply_after,
    update_session,
)
from .git_backup import create_snapshot, list_snapshots, trigger_basic_memory_reindex
from .mcp_server import router as mcp_router
from .memory_importer import IMPORT_PROMPT_TEMPLATES, batch_import_chunks, parse_import_payload
from .event_dates import check_event_dates
from .memory_links import LinkIndex, check_proposal_links, repair_links
from .memory_store import (
    CATEGORY_ORDER,
    MemoryStore,
    build_person_registry,
    ensure_frontmatter,
    normalize_frontmatter_people,
)
from .onboarding import (
    ADVISOR_STYLES,
    CORE_SLOT_BY_ID,
    build_interview_opening_fallback,
    build_quick_profile_proposals,
    evaluate_onboarding_status,
    set_onboarding_state,
)
from .prompts import (
    build_chat_system_prompt,
    build_extraction_prompts,
    build_import_extraction_prompts,
    build_interview_kickoff_prompts,
    parse_proposals_json,
)
from .jev_gate import classify_core_changes, ensure_core_self_proposals
from .proposal_dedup import dedup_proposals
from .providers import ProviderError, call_llm, normalize_usage, stream_llm
from .search_index import (
    get_index_stats,
    get_knowledge_graph,
    get_timeline,
    hybrid_search,
    sync_vault_index,
)
from .chat_calendar import compute_chat_calendar
from .usage_stats import compute_usage_stats

API_CAPABILITIES = [
    "chat_stream",
    "reasoning_effort",
    "hybrid_search",
    "timeline",
    "graph",
    "proposals",
    "onboarding",
    "memory_import",
    "mcp",
    "vault_export",
    "chatgpt_oauth",
    "usage_stats",
    "mcp_audit",
    "chat_calendar",
]


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    accounts.init_account_tables()
    yield


app = FastAPI(title="个人成长决策顾问与记忆库 API", version=APP_VERSION, lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(mcp_router)


@app.middleware("http")
async def _collect_metrics(request: Request, call_next):
    started = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception as exc:  # recorded, then re-raised for FastAPI's handler
        monitoring.record_request(
            request.url.path,
            500,
            (time.perf_counter() - started) * 1000,
            method=request.method,
            detail=f"{type(exc).__name__}: {exc}",
        )
        raise
    monitoring.record_request(
        request.url.path,
        response.status_code,
        (time.perf_counter() - started) * 1000,
        method=request.method,
    )
    return response


def _extract_token(authorization: str | None, x_access_token: str | None) -> str:
    if x_access_token:
        return x_access_token.strip()
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return ""


def _auth_required(cfg) -> bool:
    return bool(cfg.access_token) or accounts.has_accounts()


def _token_is_valid(token: str, cfg) -> bool:
    if not token:
        return False
    if cfg.access_token and hmac.compare_digest(token, cfg.access_token):
        return True
    return accounts.account_for_token(token) is not None


def require_auth(
    authorization: str | None = Header(default=None),
    x_access_token: str | None = Header(default=None),
) -> None:
    cfg = load_config()
    if not _auth_required(cfg):
        return
    provided = _extract_token(authorization, x_access_token)
    if not _token_is_valid(provided, cfg):
        raise HTTPException(status_code=401, detail="登录已失效，请重新登录")


def _get_store() -> MemoryStore:
    cfg = load_config()
    return MemoryStore(cfg.vault_path)


def _select_provider(provider_id: str | None) -> ProviderPreset:
    cfg = load_config()
    target_id = provider_id or cfg.active_provider_id
    for p in cfg.providers:
        if p.id == target_id:
            return p
    if cfg.providers:
        return cfg.providers[0]
    raise HTTPException(status_code=400, detail="尚未配置任何大模型提供商")


def _auto_title(text: str) -> str:
    clean = re.sub(r"\s+", " ", text.strip())
    return (clean[:24] + "…") if len(clean) > 24 else (clean or "新对话")


# ---------- Pydantic Request Models ----------


class SessionCreateRequest(BaseModel):
    title: str = "新对话"
    mode: str = "chat"
    provider_id: str = ""


class SessionUpdateRequest(BaseModel):
    title: str | None = None
    mode: str | None = None
    provider_id: str | None = None


MAX_IMAGES_PER_MESSAGE = 6
MAX_IMAGE_BASE64_CHARS = 8_000_000  # ~6 MB binary
ALLOWED_IMAGE_TYPES = {"image/jpeg", "image/png", "image/gif", "image/webp"}


class ChatImage(BaseModel):
    media_type: str = Field(default="image/jpeg", max_length=40)
    data: str = Field(min_length=1, max_length=MAX_IMAGE_BASE64_CHARS)


class ChatMessage(BaseModel):
    role: str
    content: str = ""
    images: list[ChatImage] = Field(default_factory=list, max_length=MAX_IMAGES_PER_MESSAGE)


class ChatRequest(BaseModel):
    messages: list[ChatMessage] = Field(min_length=1)
    mode: str = "chat"
    provider_id: str | None = None
    allow_sensitive: bool = False
    session_id: str | None = None
    as_of: str | None = None
    reasoning_effort: str | None = None
    client_id: str | None = Field(default=None, max_length=80)


class ExtractRequest(BaseModel):
    messages: list[ChatMessage] = Field(min_length=1)
    provider_id: str | None = None
    allow_sensitive: bool = False
    session_id: str | None = None
    dedup: bool = True
    jev_gate: bool = True
    # Ignore the session checkpoint and re-read the most recent messages (e.g. after the
    # user dismissed the last batch of proposals by mistake).
    reprocess: bool = False


class CommitProposalItem(BaseModel):
    action: str = "create"
    path: str
    title: str = ""
    content: str
    privacy: str | None = None


class CommitRequest(BaseModel):
    items: list[CommitProposalItem] = Field(min_length=1)
    commit_message: str | None = None
    session_id: str | None = None


class SaveFileRequest(BaseModel):
    path: str
    content: str
    commit_message: str | None = None
    create_only: bool = False


class InboxRequest(BaseModel):
    text: str = Field(min_length=1)
    mood: str = ""
    client_id: str | None = Field(default=None, max_length=80)


class TestProviderRequest(BaseModel):
    provider_id: str | None = None


class ChatGPTOAuthStartRequest(BaseModel):
    force_register: bool = False
    redirect_port: int | None = Field(default=None, ge=1024, le=65535)


class ChatGPTOAuthCompleteCallbackRequest(BaseModel):
    callback_url: str = ""
    code: str = ""
    state: str = ""
    client_id: str = ""


class ChatGPTOAuthLogoutRequest(BaseModel):
    reset_client: bool = False


class OnboardingStateRequest(BaseModel):
    state: str = Field(default="dismissed")


class QuickProfileRequest(BaseModel):
    preferred_name: str = ""
    life_stage: str = ""
    current_focus: str = ""
    core_values: list[str] = Field(default_factory=list)
    values_note: str = ""
    boundaries: str = ""
    patterns: str = ""
    goals: str = ""
    advisor_style: str = "balanced"
    advisor_style_note: str = ""
    commit: bool = True


class InterviewStartRequest(BaseModel):
    focus_slot: str | None = None
    provider_id: str | None = None
    allow_sensitive: bool = False


class ImportFilePayload(BaseModel):
    filename: str
    content_base64: str


class ImportPreviewRequest(BaseModel):
    raw_text: str = ""
    files: list[ImportFilePayload] = Field(default_factory=list)
    source_hint: str = "auto"


class ImportChunkInput(BaseModel):
    id: str = ""
    source_type: str = ""
    source_label: str = ""
    title: str = ""
    date: str = ""
    content: str


class ImportExtractRequest(BaseModel):
    items: list[ImportChunkInput] = Field(min_length=1)
    source_label: str = "外部 Agent 记忆"
    provider_id: str | None = None
    allow_sensitive: bool = False
    dedup: bool = True
    jev_gate: bool = True


# ---------- Public Auth Check ----------


@app.get("/api/auth/status")
def auth_status(
    authorization: str | None = Header(default=None),
    x_access_token: str | None = Header(default=None),
) -> dict[str, Any]:
    cfg = load_config()
    mode = get_deployment_mode()
    base = {
        "deployment_mode": mode,
        "version": APP_VERSION,
        "has_accounts": accounts.has_accounts(),
        "registration_requires_invite": accounts.registration_requires_invite(cfg.access_token),
    }
    if not _auth_required(cfg):
        return {"auth_required": False, "authenticated": True, **base}
    provided = _extract_token(authorization, x_access_token)
    return {"auth_required": True, "authenticated": _token_is_valid(provided, cfg), **base}


# ---------- Accounts ----------


class AccountRegisterRequest(BaseModel):
    username: str = Field(min_length=1, max_length=40)
    password: str = Field(min_length=1, max_length=200)
    invite_code: str = Field(default="", max_length=200)
    display_name: str = Field(default="", max_length=40)
    device: str = Field(default="", max_length=80)


class AccountLoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=40)
    password: str = Field(min_length=1, max_length=200)
    device: str = Field(default="", max_length=80)


class InviteCreateRequest(BaseModel):
    expires_days: int = Field(default=7, ge=1, le=accounts.INVITE_MAX_DAYS)
    note: str = Field(default="", max_length=40)


class AccountPasswordRequest(BaseModel):
    old_password: str = Field(min_length=1, max_length=200)
    new_password: str = Field(min_length=1, max_length=200)


def _client_key(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else ""


def _account_error(exc: accounts.AccountError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=str(exc))


@app.post("/api/account/register")
def account_register(req: AccountRegisterRequest, request: Request) -> dict[str, Any]:
    cfg = load_config()
    try:
        account = accounts.register_account(
            req.username,
            req.password,
            invite_code=req.invite_code,
            server_access_password=cfg.access_token,
            display_name=req.display_name,
            client_key=_client_key(request),
        )
        session = accounts.login(req.username, req.password, device=req.device, client_key=_client_key(request))
    except accounts.AccountError as exc:
        raise _account_error(exc) from exc
    return {"ok": True, "account": account, "token": session["token"], "expires_at": session["expires_at"]}


@app.post("/api/account/login")
def account_login(req: AccountLoginRequest, request: Request) -> dict[str, Any]:
    try:
        session = accounts.login(req.username, req.password, device=req.device, client_key=_client_key(request))
    except accounts.AccountError as exc:
        raise _account_error(exc) from exc
    return {"ok": True, **session}


@app.get("/api/account/me", dependencies=[Depends(require_auth)])
def account_me(
    authorization: str | None = Header(default=None),
    x_access_token: str | None = Header(default=None),
) -> dict[str, Any]:
    token = _extract_token(authorization, x_access_token)
    account = accounts.account_for_token(token)
    return {
        "ok": True,
        "account": account,
        "legacy_token": account is None,
        "session_id": accounts.session_id_for_token(token) if account else None,
    }


@app.post("/api/account/logout")
def account_logout(
    authorization: str | None = Header(default=None),
    x_access_token: str | None = Header(default=None),
) -> dict[str, Any]:
    return {"ok": True, "revoked": accounts.logout(_extract_token(authorization, x_access_token))}


def require_admin(
    authorization: str | None = Header(default=None),
    x_access_token: str | None = Header(default=None),
) -> None:
    """Admin = an account with is_admin, or the legacy server access password."""
    cfg = load_config()
    token = _extract_token(authorization, x_access_token)
    if not _auth_required(cfg):
        return
    if cfg.access_token and token and hmac.compare_digest(token, cfg.access_token):
        return
    account = accounts.account_for_token(token)
    if account is None:
        raise HTTPException(status_code=401, detail="登录已失效，请重新登录")
    if not account.get("is_admin"):
        raise HTTPException(status_code=403, detail="需要管理员权限")


class AdminRoleRequest(BaseModel):
    is_admin: bool


@app.get("/api/admin/accounts", dependencies=[Depends(require_admin)])
def admin_list_accounts() -> dict[str, Any]:
    return {"ok": True, "items": accounts.list_accounts_with_sessions()}


@app.delete("/api/admin/sessions/{session_id}", dependencies=[Depends(require_admin)])
def admin_revoke_session(session_id: str) -> dict[str, Any]:
    if not accounts.revoke_session(session_id):
        raise HTTPException(status_code=404, detail="设备会话不存在或已退出")
    return {"ok": True}


@app.post("/api/admin/accounts/{username}/signout", dependencies=[Depends(require_admin)])
def admin_signout_account(
    username: str,
    authorization: str | None = Header(default=None),
    x_access_token: str | None = Header(default=None),
) -> dict[str, Any]:
    keep = _extract_token(authorization, x_access_token)
    return {"ok": True, "revoked": accounts.revoke_all_sessions(username, keep_token=keep)}


@app.post("/api/admin/accounts/{username}/role", dependencies=[Depends(require_admin)])
def admin_set_role(username: str, req: AdminRoleRequest) -> dict[str, Any]:
    try:
        account = accounts.set_admin(username, req.is_admin)
    except accounts.AccountError as exc:
        raise _account_error(exc) from exc
    return {"ok": True, "account": account}


def _current_username(authorization: str | None, x_access_token: str | None) -> str:
    account = accounts.account_for_token(_extract_token(authorization, x_access_token))
    return account["username"] if account else "管理员"


@app.get("/api/account/invites", dependencies=[Depends(require_auth)])
def account_list_invites() -> dict[str, Any]:
    return {"ok": True, "items": accounts.list_invites()}


@app.post("/api/account/invites", dependencies=[Depends(require_auth)])
def account_create_invite(
    req: InviteCreateRequest,
    authorization: str | None = Header(default=None),
    x_access_token: str | None = Header(default=None),
) -> dict[str, Any]:
    try:
        created = accounts.create_invite(
            _current_username(authorization, x_access_token),
            expires_days=req.expires_days,
            note=req.note,
        )
    except accounts.AccountError as exc:
        raise _account_error(exc) from exc
    return {"ok": True, **created}


@app.delete("/api/account/invites/{invite_id}", dependencies=[Depends(require_auth)])
def account_revoke_invite(invite_id: str) -> dict[str, Any]:
    if not accounts.revoke_invite(invite_id):
        raise HTTPException(status_code=404, detail="邀请码不存在，或已使用 / 已撤销")
    return {"ok": True}


@app.post("/api/account/password", dependencies=[Depends(require_auth)])
def account_change_password(
    req: AccountPasswordRequest,
    authorization: str | None = Header(default=None),
    x_access_token: str | None = Header(default=None),
) -> dict[str, Any]:
    token = _extract_token(authorization, x_access_token)
    account = accounts.account_for_token(token)
    if not account:
        raise HTTPException(status_code=400, detail="请先使用账号登录")
    try:
        accounts.change_password(account["username"], req.old_password, req.new_password, keep_token=token)
    except accounts.AccountError as exc:
        raise _account_error(exc) from exc
    return {"ok": True}


@app.post("/api/auth/verify", dependencies=[Depends(require_auth)])
def auth_verify() -> dict[str, Any]:
    return {"ok": True, "deployment_mode": get_deployment_mode(), "version": APP_VERSION}


# ---------- Health & Index Stats ----------


@app.get("/api/health", dependencies=[Depends(require_auth)])
def health() -> dict[str, Any]:
    init_db()
    store = _get_store()
    cfg = load_config()
    return {
        "ok": True,
        "version": APP_VERSION,
        "deployment_mode": get_deployment_mode(),
        "capabilities": API_CAPABILITIES,
        "stats": store.get_stats(),
        "index": get_index_stats(),
        "active_provider_id": cfg.active_provider_id,
    }


@app.get("/api/stats/calendar", dependencies=[Depends(require_auth)])
def chat_calendar(
    month: str = Query(default="", pattern=r"^(\d{4}-\d{2})?$"),
    tz: str = Query(default="", max_length=64),
) -> dict[str, Any]:
    """聊天日历：某月（默认本月）每天聊了几次，以及今天 / 本月 / 累计次数；tz 为客户端 IANA 时区。"""
    init_db()
    return compute_chat_calendar(month=month or None, tz_name=tz or None)


@app.get("/api/stats", dependencies=[Depends(require_auth)])
def usage_stats(
    range: str = Query(default="all", pattern="^(all|30d|7d)$"),
    mode: str = Query(default="", max_length=32),
    tz: str = Query(default="", max_length=64),
) -> dict[str, Any]:
    """用量面板。mode 按会话模式精确匹配，无匹配时返回空的会话统计。

    tz 使用客户端 IANA 时区按本地日历归并，缺省或无法识别时使用 UTC。
    模式列表按 range 汇总所有模式，热力图按 mode 统计并从周一开始。
    """
    init_db()
    return compute_usage_stats(_get_store(), range_key=range, mode=mode or None, tz_name=tz or None)


@app.post("/api/index/rebuild", dependencies=[Depends(require_auth)])
def rebuild_index() -> dict[str, Any]:
    init_db()
    store = _get_store()
    result = sync_vault_index(store, force_rebuild=True)
    return {"ok": True, **result}


# ---------- SQLite Conversation Sessions ----------


@app.get("/api/sessions", dependencies=[Depends(require_auth)])
def api_list_sessions(limit: int = Query(default=50, ge=1, le=200)) -> dict[str, Any]:
    init_db()
    return {"items": list_sessions(limit=limit)}


@app.post("/api/sessions", dependencies=[Depends(require_auth)])
def api_create_session(req: SessionCreateRequest) -> dict[str, Any]:
    init_db()
    return create_session(title=req.title, mode=req.mode, provider_id=req.provider_id)


@app.get("/api/sessions/{session_id}", dependencies=[Depends(require_auth)])
def api_get_session(session_id: str) -> dict[str, Any]:
    init_db()
    sess = get_session(session_id)
    if not sess:
        raise HTTPException(status_code=404, detail="对话不存在")
    return sess


@app.patch("/api/sessions/{session_id}", dependencies=[Depends(require_auth)])
def api_update_session(session_id: str, req: SessionUpdateRequest) -> dict[str, Any]:
    init_db()
    sess = update_session(session_id, title=req.title, mode=req.mode, provider_id=req.provider_id)
    if not sess:
        raise HTTPException(status_code=404, detail="对话不存在")
    return sess


@app.delete("/api/sessions/{session_id}", dependencies=[Depends(require_auth)])
def api_delete_session(session_id: str) -> dict[str, Any]:
    init_db()
    ok = delete_session(session_id)
    if not ok:
        raise HTTPException(status_code=404, detail="对话不存在")
    return {"ok": True}


# ---------- Memory Browser, Hybrid Search, Timeline & Graph ----------


@app.get("/api/memories", dependencies=[Depends(require_auth)])
def list_memories(
    category: str = Query(default="all"),
    q: str = Query(default=""),
    emotion: str = Query(default=""),
    min_importance: int = Query(default=1, ge=1, le=10),
    include_system: bool = Query(default=False),
) -> dict[str, Any]:
    store = _get_store()
    docs = store.scan_all(include_system=include_system)
    q_low = q.strip().lower()
    emo_low = emotion.strip().lower()

    filtered = []
    all_emotions: set[str] = set()
    for d in docs:
        summary = d.to_summary()
        for e in summary["emotions"]:
            all_emotions.add(e)
        if category != "all" and d.category != category:
            continue
        if d.importance < min_importance:
            continue
        if emo_low and not any(emo_low in e.lower() for e in summary["emotions"]):
            continue
        if q_low:
            haystack = f"{d.title}\n{d.rel_path}\n{' '.join(d.people)}\n{' '.join(summary['emotions'])}\n{d.body}".lower()
            if q_low not in haystack:
                continue
        filtered.append(summary)

    filtered.sort(key=lambda item: (item["category"] != "00-核心自我", -item["updated_ts"]))
    return {
        "categories": [{"id": k, "label": v} for k, v in CATEGORY_ORDER if include_system or k != "_系统协议"],
        "emotions": sorted(all_emotions),
        "items": filtered,
        "total": len(filtered),
    }


@app.get("/api/memories/search", dependencies=[Depends(require_auth)])
def semantic_search_memories(
    q: str = Query(..., min_length=1),
    top_k: int = Query(default=10, ge=1, le=30),
    as_of: str = Query(default=""),
    allow_sensitive: bool = Query(default=True),
) -> dict[str, Any]:
    init_db()
    store = _get_store()
    hits = hybrid_search(
        store,
        q,
        top_k=top_k,
        allow_sensitive=allow_sensitive,
        include_core=True,
        include_inbox=True,
        as_of=as_of or None,
    )
    items = []
    for h in hits:
        s = h["doc"].to_summary()
        s["score"] = h["score"]
        s["semantic"] = h["semantic"]
        s["reasons"] = h["reasons"]
        s["matched_sections"] = h.get("matched_sections") or []
        items.append(s)
    return {"items": items, "total": len(items), "as_of": as_of}


@app.get("/api/memories/timeline", dependencies=[Depends(require_auth)])
def memory_timeline(
    start_date: str = Query(default=""),
    end_date: str = Query(default=""),
    allow_sensitive: bool = Query(default=True),
) -> dict[str, Any]:
    init_db()
    store = _get_store()
    items = get_timeline(store, start_date=start_date, end_date=end_date, allow_sensitive=allow_sensitive)
    return {"items": items, "total": len(items)}


@app.get("/api/memories/graph", dependencies=[Depends(require_auth)])
def memory_graph(allow_sensitive: bool = Query(default=True)) -> dict[str, Any]:
    init_db()
    store = _get_store()
    return get_knowledge_graph(store, allow_sensitive=allow_sensitive)


@app.get("/api/memories/file", dependencies=[Depends(require_auth)])
def get_memory_file(path: str = Query(..., min_length=1)) -> dict[str, Any]:
    store = _get_store()
    try:
        doc = store.read_doc(path)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {
        **doc.to_summary(),
        "frontmatter": doc.frontmatter,
        "body": doc.body,
        "raw": doc.raw,
        "emotions_detail": doc.emotions,
    }


@app.put("/api/memories/file", dependencies=[Depends(require_auth)])
def save_memory_file(req: SaveFileRequest) -> dict[str, Any]:
    init_db()
    store = _get_store()
    try:
        if req.create_only:
            target = store.resolve_safe_path(req.path)
            if target.exists():
                existing = target.read_text(encoding="utf-8")
                wanted = req.content if req.content.endswith("\n") else req.content + "\n"
                if existing == wanted:
                    rel = target.relative_to(store.vault_path).as_posix()
                    return {"ok": True, "path": rel, "snapshot": None, "duplicate": True}
                raise HTTPException(status_code=409, detail="同名记忆已存在，请换个标题")
        saved_rel = store.write_doc(req.path, req.content, action="update")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    snap = create_snapshot(store.vault_path, req.commit_message or f"edit: 手动编辑 {saved_rel}")
    sync_vault_index(store)
    trigger_basic_memory_reindex()
    return {"ok": True, "path": saved_rel, "snapshot": snap}


@app.delete("/api/memories/file", dependencies=[Depends(require_auth)])
def delete_memory_file(path: str = Query(..., min_length=1)) -> dict[str, Any]:
    init_db()
    store = _get_store()
    try:
        deleted_rel = store.delete_doc(path)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    snap = create_snapshot(store.vault_path, f"delete: 删除记忆 {deleted_rel}")
    sync_vault_index(store)
    trigger_basic_memory_reindex()
    return {"ok": True, "path": deleted_rel, "snapshot": snap}


@app.get("/api/vault/export", dependencies=[Depends(require_auth)])
def export_vault_archive() -> Response:
    store = _get_store()
    data = store.export_vault_zip_bytes()
    return Response(
        content=data,
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="decision-vault-backup.zip"'},
    )


@app.post("/api/inbox", dependencies=[Depends(require_auth)])
def add_inbox_note(req: InboxRequest) -> dict[str, Any]:
    init_db()
    store = _get_store()
    if req.client_id and not claim_client_op(req.client_id, "inbox"):
        return {"ok": True, "path": "99-收件箱/inbox.md", "snapshot": None, "duplicate": True}
    try:
        saved_rel = store.append_inbox(req.text, req.mood)
    except Exception:
        if req.client_id:
            release_client_op(req.client_id)
        raise
    snap = create_snapshot(store.vault_path, "inbox: 速记追加")
    sync_vault_index(store)
    trigger_basic_memory_reindex()
    return {"ok": True, "path": saved_rel, "snapshot": snap}


# ---------- Chat & Streaming Decision Advisor (Persisted in SQLite) ----------


def _prepare_chat_context(req: ChatRequest):
    init_db()
    store = _get_store()
    provider = _select_provider(req.provider_id)

    for m in req.messages:
        for img in m.images:
            if img.media_type not in ALLOWED_IMAGE_TYPES:
                raise HTTPException(status_code=400, detail=f"不支持的图片格式：{img.media_type}")

    user_query = "\n".join(m.content for m in req.messages[-3:] if m.role == "user")
    core_docs = store.load_core_self(allow_sensitive=req.allow_sensitive)
    include_inbox = req.mode == "reflect" or ("收件箱" in user_query)

    hits = hybrid_search(
        store,
        user_query,
        top_k=8 if req.mode in {"decision", "reflect"} else 5,
        allow_sensitive=req.allow_sensitive,
        include_core=False,
        include_inbox=include_inbox,
        as_of=req.as_of,
    )
    retrieved_docs = [h["doc"] for h in hits]
    hit_excerpts = {
        h["doc"].rel_path: h["excerpt"]
        for h in hits
        if h.get("excerpt")
    }

    system_prompt = build_chat_system_prompt(
        store,
        req.mode,
        core_docs,
        retrieved_docs,
        allow_sensitive=req.allow_sensitive,
        hit_excerpts=hit_excerpts,
    )

    references = [
        {
            "path": d.rel_path,
            "title": d.title,
            "category": d.category_label,
            "importance": d.importance,
            "source": "核心自我",
            "reasons": ["常驻核心记忆"],
        }
        for d in core_docs
    ] + [
        {
            "path": h["doc"].rel_path,
            "title": h["doc"].title,
            "category": h["doc"].category_label,
            "importance": h["doc"].importance,
            "source": "4路混合召回",
            "reasons": h["reasons"],
            "matched_sections": h.get("matched_sections") or [],
            "excerpt": h.get("excerpt") or "",
        }
        for h in hits
    ]

    # Ensure or create SQLite session and persist latest user turn
    session_id = (client_chat_session(req.client_id) if req.client_id else None) or req.session_id
    latest_user_msg = next((m for m in reversed(req.messages) if m.role == "user"), None)
    latest_user = latest_user_msg.content if latest_user_msg else ""
    latest_images = [img.model_dump() for img in latest_user_msg.images] if latest_user_msg else []
    title_seed = latest_user or ("图片对话" if latest_images else "")
    existing = get_session(session_id) if session_id else None
    if not existing:
        sess = create_session(title=_auto_title(title_seed), mode=req.mode, provider_id=provider.id)
        session_id = sess["id"]

    prior_reply = None
    user_message_id = None
    has_user_turn = bool(latest_user or latest_images)
    if req.client_id and has_user_turn:
        session_id, user_message_id, fresh = claim_chat_turn(
            req.client_id, session_id, latest_user, attachments=latest_images
        )
        if not fresh:
            prior_reply = reply_after(session_id, user_message_id)
    if existing and not prior_reply:
        title = _auto_title(title_seed) if existing["title"] == "新对话" and title_seed else None
        update_session(session_id, title=title, mode=req.mode, provider_id=provider.id)
    if has_user_turn and not req.client_id:
        append_message(session_id, "user", latest_user, attachments=latest_images)

    msg_dicts: list[dict[str, Any]] = []
    for m in req.messages[-20:]:
        item: dict[str, Any] = {"role": m.role, "content": m.content}
        if m.images and m.role == "user":
            item["images"] = [img.model_dump() for img in m.images]
        msg_dicts.append(item)
    return provider, system_prompt, msg_dicts, references, session_id, user_message_id, prior_reply


@app.post("/api/chat", dependencies=[Depends(require_auth)])
async def chat_with_advisor(req: ChatRequest) -> dict[str, Any]:
    provider, system_prompt, msg_dicts, references, session_id, user_message_id, prior_reply = _prepare_chat_context(req)
    effective_effort = (
        normalize_reasoning_effort(req.reasoning_effort)
        if req.reasoning_effort is not None
        else normalize_reasoning_effort(provider.reasoning_effort)
    )
    if prior_reply:
        return {
            "session_id": session_id,
            "reply": prior_reply["content"],
            "reasoning": prior_reply["reasoning"],
            "model": prior_reply["model"],
            "provider_id": provider.id,
            "provider_name": prior_reply["provider_name"],
            "reasoning_effort": effective_effort,
            "references": json.loads(prior_reply["references_json"] or "[]"),
            "replayed": True,
        }
    try:
        result = await call_llm(
            provider,
            system_prompt,
            msg_dicts,
            reasoning_effort=effective_effort,
        )
    except ProviderError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    reply = append_message(
        session_id,
        "assistant",
        result.content,
        reasoning=result.reasoning,
        model=result.model,
        provider_name=provider.name,
        references=references,
        usage=normalize_usage(result.usage),
        reply_to_message_id=user_message_id,
    )

    return {
        "session_id": session_id,
        "reply": reply["content"],
        "reasoning": reply["reasoning"],
        "model": reply["model"],
        "provider_id": provider.id,
        "provider_name": reply["provider_name"],
        "reasoning_effort": effective_effort,
        "references": reply["references"],
    }


@app.post("/api/chat/stream", dependencies=[Depends(require_auth)])
async def chat_stream_with_advisor(req: ChatRequest) -> StreamingResponse:
    provider, system_prompt, msg_dicts, references, session_id, user_message_id, prior_reply = _prepare_chat_context(req)
    effective_effort = (
        normalize_reasoning_effort(req.reasoning_effort)
        if req.reasoning_effort is not None
        else normalize_reasoning_effort(provider.reasoning_effort)
    )

    async def event_generator():
        meta = {
            "type": "meta",
            "session_id": session_id,
            "provider_id": provider.id,
            "provider_name": provider.name,
            "model": provider.model,
            "reasoning_effort": effective_effort,
            "references": references,
        }
        yield f"data: {json.dumps(meta, ensure_ascii=False)}\n\n"
        if prior_reply:
            replay = {"type": "text", "delta": prior_reply["content"], "replayed": True}
            yield f"data: {json.dumps(replay, ensure_ascii=False)}\n\n"
            yield f"data: {json.dumps({'type': 'done', 'session_id': session_id}, ensure_ascii=False)}\n\n"
            return

        full_text: list[str] = []
        full_reasoning: list[str] = []
        stream_meta: dict[str, Any] = {}
        try:
            async for chunk in stream_llm(
                provider,
                system_prompt,
                msg_dicts,
                reasoning_effort=effective_effort,
                meta_out=stream_meta,
            ):
                if chunk["type"] == "text":
                    full_text.append(chunk["delta"])
                elif chunk["type"] == "reasoning":
                    full_reasoning.append(chunk["delta"])
                yield f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n"
        except ProviderError as exc:
            err_msg = str(exc)
            yield f"data: {json.dumps({'type': 'error', 'detail': err_msg}, ensure_ascii=False)}\n\n"
            return

        content_str = "".join(full_text).strip()
        reasoning_str = "".join(full_reasoning).strip()
        if content_str:
            append_message(
                session_id,
                "assistant",
                content_str,
                reasoning=reasoning_str,
                model=str(stream_meta.get("model") or provider.model),
                provider_name=provider.name,
                references=references,
                usage=normalize_usage(stream_meta.get("usage")),
                reply_to_message_id=user_message_id,
            )
        yield f"data: {json.dumps({'type': 'done', 'session_id': session_id}, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ---------- Semi-Auto Memory Proposals ----------


def _enrich_proposals(store: MemoryStore, raw_proposals: list[dict[str, Any]], *, id_prefix: str = "prop") -> list[dict[str, Any]]:
    person_registry = build_person_registry(store.scan_all(include_system=False))
    enriched: list[dict[str, Any]] = []
    for idx, p in enumerate(raw_proposals):
        rel_path = str(p.get("path", "")).strip()
        content = str(p.get("content", "")).strip()
        if not rel_path or not content:
            continue
        action = str(p.get("action", "create")).strip().lower()
        if action not in {"create", "update", "append"}:
            action = "create"
        try:
            full_path = store.resolve_safe_path(rel_path)
            safe_rel = full_path.relative_to(store.vault_path).as_posix()
        except ValueError:
            continue

        exists = full_path.exists()
        if exists and action == "create":
            action = "update"
        title = str(p.get("title") or Path(safe_rel).stem)
        privacy = str(p.get("privacy") or "private")
        if action != "append":
            content = ensure_frontmatter(safe_rel, content, title=title, privacy=privacy)
            if not safe_rel.startswith("00-核心自我/"):
                content = normalize_frontmatter_people(content, registry=person_registry)
        level = store.infer_write_level(safe_rel, action)
        diff = store.compute_diff(safe_rel, content, action) if exists else ""

        enriched.append(
            {
                "id": f"{id_prefix}_{idx + 1}",
                "action": action,
                "path": safe_rel,
                "exists": exists,
                "level": level,
                "title": title,
                "summary": str(p.get("summary") or "待确认写入的记忆条目"),
                "importance": int(p.get("importance") or 6),
                "emotions": p.get("emotions") if isinstance(p.get("emotions"), list) else [],
                "relations": p.get("relations") if isinstance(p.get("relations"), list) else [],
                "privacy": privacy,
                "evidence": str(p.get("evidence") or ""),
                "content": content,
                "diff": diff,
                "dedup": None,
                "jev": None,
                "source_message_ids": _int_ids(p.get("source_message_ids")),
            }
        )
    return enriched


def _int_ids(value: Any) -> list[int]:
    if not isinstance(value, list):
        return []
    out: list[int] = []
    for v in value:
        m = re.fullmatch(r"\s*#?(\d+)\s*", str(v))
        if m and int(m.group(1)) not in out:
            out.append(int(m.group(1)))
    return out


# Session extraction window: new (unprocessed) messages per run, oldest first, plus a few
# already-processed messages before them as context only.
EXTRACT_MAX_NEW = 30
EXTRACT_BACKGROUND = 8
EXTRACT_REPROCESS_WINDOW = 16


def _extraction_window(req: ExtractRequest) -> dict[str, Any]:
    """Pick which messages to extract from.

    With a stored session, extraction is incremental: only messages after the session's
    checkpoint are "new"; a few earlier ones are background. Without stored history (no
    ``session_id`` or an unsaved conversation) the request's own messages are used as-is.
    """
    session = get_session(req.session_id) if req.session_id else None
    stored = [
        {"id": int(m["id"]), "role": m["role"], "content": m["content"]}
        for m in (session or {}).get("messages", [])
        if m.get("role") in {"user", "assistant"} and str(m.get("content", "")).strip()
    ]
    if not stored:
        return {
            "mode": "request",
            "new": [{"role": m.role, "content": m.content} for m in req.messages],
            "background": [],
            "checkpoint": None,
            "last_message_id": None,
            "remaining": 0,
        }

    checkpoint = get_extraction_checkpoint(req.session_id)
    if req.reprocess:
        new = stored[-EXTRACT_REPROCESS_WINDOW:]
        remaining = 0
    else:
        pending = [m for m in stored if m["id"] > checkpoint]
        new = pending[:EXTRACT_MAX_NEW]
        remaining = len(pending) - len(new)
    first_new = new[0]["id"] if new else None
    background = [m for m in stored if first_new is not None and m["id"] < first_new][-EXTRACT_BACKGROUND:]
    return {
        "mode": "session",
        "new": new,
        "background": background,
        "checkpoint": checkpoint,
        "last_message_id": max(new[-1]["id"], checkpoint) if new else checkpoint,
        "remaining": remaining,
    }


def _keep_new_sources(raw: list[dict[str, Any]], new_ids: set[int]) -> tuple[list[dict[str, Any]], int]:
    """Drop proposals whose cited sources are all outside the new messages.

    A proposal that cites ids but none of them is a new message was extracted from the
    background (already processed) context, so it is a repeat. Proposals that cite nothing
    are kept: the model omitting the field is no evidence that the content is old.
    """
    kept: list[dict[str, Any]] = []
    dropped = 0
    for p in raw:
        ids = _int_ids(p.get("source_message_ids"))
        valid = [i for i in ids if i in new_ids]
        if ids and not valid:
            dropped += 1
            continue
        kept.append({**p, "source_message_ids": valid})
    return kept, dropped


@app.post("/api/proposals/extract", dependencies=[Depends(require_auth)])
async def extract_proposals(req: ExtractRequest) -> dict[str, Any]:
    init_db()
    store = _get_store()
    provider = _select_provider(req.provider_id)
    window = _extraction_window(req)
    checkpoint_info = {
        "mode": window["mode"],
        "from_message_id": window["checkpoint"],
        "last_message_id": window["last_message_id"],
        "new_messages": len(window["new"]),
        "background_messages": len(window["background"]),
        "remaining_messages": window["remaining"],
        "up_to_date": window["mode"] == "session" and not window["new"],
        "dropped_from_background": 0,
    }
    if not window["new"]:
        return {"proposals": [], "provider_name": provider.name, "dedup": None, "jev": None, "checkpoint": checkpoint_info}

    existing_paths = [d.rel_path for d in store.scan_all(include_system=False)]
    sys_prompt, user_msgs = build_extraction_prompts(
        store,
        window["new"],
        existing_paths,
        allow_sensitive=req.allow_sensitive,
        background=window["background"],
    )

    try:
        result = await call_llm(provider, sys_prompt, user_msgs, temperature=0.2, max_tokens=4096, reasoning_effort="auto")
    except ProviderError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    try:
        raw_proposals = parse_proposals_json(result.content)
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=f"模型返回的提案无法解析为 JSON，请重试。原始返回片段：{result.content[:240]}",
        ) from exc

    if window["mode"] == "session":
        raw_proposals, dropped = _keep_new_sources(raw_proposals, {m["id"] for m in window["new"]})
        checkpoint_info["dropped_from_background"] = dropped

    enriched = _enrich_proposals(store, raw_proposals, id_prefix="prop")
    if enriched:
        check_event_dates(enriched, window["new"], diff=store.compute_diff)
    dedup_summary = None
    if enriched and req.dedup:
        enriched, dedup_summary = await dedup_proposals(
            store, enriched, provider=provider, llm=call_llm, allow_sensitive=req.allow_sensitive
        )
    if enriched:
        enriched = ensure_core_self_proposals(store, enriched, window["new"])
    jev_summary = None
    if enriched and req.jev_gate:
        enriched, jev_summary = await classify_core_changes(
            store, enriched, provider=provider, llm=call_llm, allow_sensitive=req.allow_sensitive
        )
    links_summary = check_proposal_links(enriched, existing_paths, diff=store.compute_diff) if enriched else None
    if enriched or window["mode"] == "session":
        # In session mode the log also advances the checkpoint, even when nothing was worth saving.
        log_proposals(
            req.session_id,
            enriched,
            status="pending" if enriched else "empty",
            last_message_id=window["last_message_id"],
        )

    return {
        "proposals": enriched,
        "provider_name": provider.name,
        "dedup": dedup_summary,
        "jev": jev_summary,
        "links": links_summary,
        "checkpoint": checkpoint_info,
    }


@app.post("/api/proposals/commit", dependencies=[Depends(require_auth)])
def commit_proposals(req: CommitRequest) -> dict[str, Any]:
    init_db()
    store = _get_store()
    person_registry = build_person_registry(store.scan_all(include_system=False))
    written = []
    for item in req.items:
        content = item.content
        if item.action != "append":
            content = ensure_frontmatter(
                item.path,
                content,
                title=item.title or "",
                privacy=item.privacy or "private",
            )
            if not item.path.strip().lstrip("/").startswith("00-核心自我/"):
                content = normalize_frontmatter_people(content, registry=person_registry)
            if item.privacy and content.startswith("---"):
                top_dir = item.path.strip().lstrip("/").split("/", 1)[0]
                eff_priv = item.privacy
                if top_dir in {"00-核心自我", "03-重要关系"} and eff_priv not in {"private", "sensitive"}:
                    eff_priv = "private"
                if re.search(r"^privacy:\s*\w+", content, re.MULTILINE):
                    content = re.sub(r"^privacy:\s*\w+", f"privacy: {eff_priv}", content, count=1, flags=re.MULTILINE)
        try:
            saved_rel = store.write_doc(item.path, content, action=item.action)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"{item.path}: {exc}") from exc
        written.append(saved_rel)
    links = _repair_written_links(store, written)

    msg = req.commit_message or f"memory: 半自动确认写入 {len(written)} 项 ({', '.join(Path(p).stem for p in written[:3])})"
    snap = create_snapshot(store.vault_path, msg)
    log_proposals(req.session_id, [i.model_dump() for i in req.items], status="committed", committed_paths=written)
    sync_vault_index(store)
    trigger_basic_memory_reindex()

    if any(p.startswith("00-核心自我/") for p in written):
        st = evaluate_onboarding_status(store)
        if st["completeness"] >= 40 and st["onboarding_state"] != "completed":
            set_onboarding_state("completed")

    return {"ok": True, "written": written, "snapshot": snap, "links": links}


def _repair_written_links(store: MemoryStore, written: list[str]) -> dict[str, Any]:
    """Last check before the snapshot: fix links to renamed files, report dead ones."""
    index = LinkIndex(d.rel_path for d in store.scan_all(include_system=True))
    fixed: list[dict[str, str]] = []
    broken: dict[str, list[str]] = {}
    for rel in dict.fromkeys(written):
        path = store.resolve_safe_path(rel)
        text = path.read_text(encoding="utf-8")
        new_text, fixed_here, broken_here = repair_links(text, index)
        if new_text != text:
            path.write_text(new_text, encoding="utf-8")
        fixed += [{"path": rel, **f} for f in fixed_here]
        if broken_here:
            broken[rel] = broken_here
    return {"fixed": fixed, "broken": broken}


# ---------- Onboarding & Profile Initialization ----------


@app.get("/api/onboarding/status", dependencies=[Depends(require_auth)])
def onboarding_status() -> dict[str, Any]:
    init_db()
    store = _get_store()
    out = evaluate_onboarding_status(store)
    out["advisor_styles"] = [
        {"id": k, "label": v["label"], "description": v["description"]} for k, v in ADVISOR_STYLES.items()
    ]
    return out


@app.post("/api/onboarding/state", dependencies=[Depends(require_auth)])
def update_onboarding_state(req: OnboardingStateRequest) -> dict[str, Any]:
    init_db()
    store = _get_store()
    try:
        set_onboarding_state(req.state.strip())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "status": evaluate_onboarding_status(store)}


@app.post("/api/onboarding/quick-profile", dependencies=[Depends(require_auth)])
def submit_quick_profile(req: QuickProfileRequest) -> dict[str, Any]:
    init_db()
    store = _get_store()
    proposals = build_quick_profile_proposals(store, req.model_dump())
    if not proposals:
        raise HTTPException(status_code=400, detail="请至少填写一项关于你的信息后再保存")

    if not req.commit:
        return {
            "ok": True,
            "written": [],
            "proposals": proposals,
            "status": evaluate_onboarding_status(store),
        }

    written: list[str] = []
    for p in proposals:
        saved_rel = store.write_doc(p["path"], p["content"], action="update")
        written.append(saved_rel)

    set_onboarding_state("completed")
    snap = create_snapshot(
        store.vault_path,
        f"onboarding: 快速建立核心自我档案 ({', '.join(Path(w).stem for w in written)})",
    )
    log_proposals(None, proposals, status="committed", committed_paths=written)
    sync_vault_index(store)
    trigger_basic_memory_reindex()

    return {
        "ok": True,
        "written": written,
        "proposals": proposals,
        "snapshot": snap,
        "status": evaluate_onboarding_status(store),
    }


@app.post("/api/onboarding/interview/start", dependencies=[Depends(require_auth)])
async def start_onboarding_interview(req: InterviewStartRequest | None = None) -> dict[str, Any]:
    init_db()
    body = req or InterviewStartRequest()
    store = _get_store()
    status = evaluate_onboarding_status(store)

    focus_slot = body.focus_slot if (body.focus_slot and body.focus_slot in CORE_SLOT_BY_ID) else None
    title = (
        f"冷启动访谈 · {CORE_SLOT_BY_ID[focus_slot]['title']}"
        if focus_slot
        else "冷启动访谈 · 认识彼此"
    )

    provider = None
    try:
        provider = _select_provider(body.provider_id)
    except HTTPException:
        provider = None

    opening_text = ""
    used_fallback = False
    model_name = ""
    provider_name = ""
    usage = {}

    if provider is not None:
        has_cred = bool(provider.api_key) or provider.kind == "chatgpt_oauth"
        if has_cred:
            try:
                sys_prompt, user_msgs = build_interview_kickoff_prompts(
                    store,
                    focus_slot=focus_slot,
                    allow_sensitive=body.allow_sensitive,
                )
                res = await call_llm(provider, sys_prompt, user_msgs, max_tokens=1024, timeout=45.0, reasoning_effort="auto")
                opening_text = (res.content or "").strip()
                model_name = res.model or provider.model
                provider_name = provider.name
                usage = normalize_usage(res.usage)
            except ProviderError:
                opening_text = ""

    if not opening_text:
        used_fallback = True
        opening_text = build_interview_opening_fallback(status, focus_slot=focus_slot)
        if not usage:
            model_name = ""
            provider_name = "引导向导"

    sess = create_session(
        title=title,
        mode="interview",
        provider_id=provider.id if provider else "",
    )
    append_message(
        sess["id"],
        "assistant",
        opening_text,
        model=model_name,
        provider_name=provider_name,
        usage=usage,
    )

    return {
        "ok": True,
        "session_id": sess["id"],
        "title": title,
        "mode": "interview",
        "opening_message": opening_text,
        "used_fallback": used_fallback,
        "status": status,
    }


# ---------- Cross-Agent Memory Importer ----------


@app.get("/api/import/prompts", dependencies=[Depends(require_auth)])
def get_import_prompts() -> dict[str, Any]:
    return {"templates": IMPORT_PROMPT_TEMPLATES}


@app.post("/api/import/preview", dependencies=[Depends(require_auth)])
def preview_agent_memory_import(req: ImportPreviewRequest) -> dict[str, Any]:
    files_payload = [{"filename": f.filename, "content_base64": f.content_base64} for f in req.files]
    result = parse_import_payload(
        raw_text=req.raw_text,
        files=files_payload,
        source_hint=req.source_hint,
    )
    return result


@app.post("/api/import/extract", dependencies=[Depends(require_auth)])
async def extract_imported_memories(req: ImportExtractRequest) -> dict[str, Any]:
    init_db()
    store = _get_store()
    provider = _select_provider(req.provider_id)
    existing_paths = [d.rel_path for d in store.scan_all(include_system=False)]

    batches = batch_import_chunks([i.model_dump() for i in req.items])
    if not batches:
        raise HTTPException(status_code=400, detail="没有可提炼的有效记忆内容")

    merged_by_path: dict[str, dict[str, Any]] = {}
    ordered_raw: list[dict[str, Any]] = []

    for batch_text in batches:
        sys_prompt, user_msgs = build_import_extraction_prompts(
            store,
            batch_text,
            req.source_label or "外部 Agent 记忆",
            existing_paths,
            allow_sensitive=req.allow_sensitive,
        )
        try:
            result = await call_llm(provider, sys_prompt, user_msgs, temperature=0.2, max_tokens=4096, timeout=150.0, reasoning_effort="auto")
        except ProviderError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

        try:
            raw_list = parse_proposals_json(result.content)
        except Exception as exc:
            raise HTTPException(
                status_code=502,
                detail=f"模型返回的导入提案无法解析为 JSON，请重试。原始片段：{result.content[:240]}",
            ) from exc

        for item in raw_list:
            path_key = str(item.get("path", "")).strip()
            if not path_key:
                continue
            if path_key in merged_by_path:
                # If multiple batches touch the same file, append the newer body cleanly
                prev = merged_by_path[path_key]
                prev_content = str(prev.get("content", "")).rstrip()
                new_content = str(item.get("content", "")).strip()
                if new_content and new_content not in prev_content:
                    # Strip duplicate frontmatter when combining two batches targeting the same path
                    new_body = re.sub(r"^---\s*\n.*?\n---\s*\n?", "", new_content, count=1, flags=re.DOTALL).strip()
                    if new_body:
                        prev["content"] = f"{prev_content}\n\n{new_body}"
                        prev["summary"] = f"{prev.get('summary', '')}；{item.get('summary', '')}".strip("；")
            else:
                merged_by_path[path_key] = item
                ordered_raw.append(item)

    enriched = _enrich_proposals(store, ordered_raw, id_prefix="impprop")
    dedup_summary = None
    if enriched and req.dedup:
        enriched, dedup_summary = await dedup_proposals(
            store, enriched, provider=provider, llm=call_llm, allow_sensitive=req.allow_sensitive
        )
    jev_summary = None
    if enriched and req.jev_gate:
        enriched, jev_summary = await classify_core_changes(
            store, enriched, provider=provider, llm=call_llm, allow_sensitive=req.allow_sensitive
        )
    if enriched:
        log_proposals(None, enriched, status="pending")

    return {
        "proposals": enriched,
        "provider_name": provider.name,
        "batches_processed": len(batches),
        "dedup": dedup_summary,
        "jev": jev_summary,
    }


# ---------- MCP Audit Log & Memory Overview (v0.49) ----------


class MCPRevertRequest(BaseModel):
    source: str = Field(default="app", max_length=20)


def _audit_error(exc: mcp_audit.AuditError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=str(exc))


@app.get("/api/mcp/logs", dependencies=[Depends(require_auth)])
def mcp_logs(
    kind: str = Query(default="", pattern="^(|read|write|connect)$"),
    tool: str = Query(default="", max_length=40),
    client: str = Query(default="", max_length=120),
    status: str = Query(default="", pattern="^(|ok|error)$"),
    path: str = Query(default="", max_length=300),
    before_id: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=200),
) -> dict[str, Any]:
    """MCP 调用记录（最新在前），用 next_before_id 翻页。列表不含 diff，详情接口才返回。"""
    init_db()
    return mcp_audit.list_logs(
        kind=kind, tool=tool, client=client, status=status, path=path, before_id=before_id, limit=limit
    )


@app.get("/api/mcp/stats", dependencies=[Depends(require_auth)])
def mcp_stats(
    days: int = Query(default=14, ge=1, le=90),
    tz: str = Query(default="", max_length=64),
) -> dict[str, Any]:
    init_db()
    return mcp_audit.stats(days=days, tz=tz)


@app.get("/api/mcp/logs/{log_id}", dependencies=[Depends(require_auth)])
def mcp_log_detail(log_id: int) -> dict[str, Any]:
    init_db()
    try:
        return mcp_audit.get_log(log_id, _get_store())
    except mcp_audit.AuditError as exc:
        raise _audit_error(exc) from exc


@app.post("/api/mcp/logs/{log_id}/revert", dependencies=[Depends(require_auth)])
def mcp_log_revert(
    log_id: int,
    req: MCPRevertRequest | None = None,
    authorization: str | None = Header(default=None),
    x_access_token: str | None = Header(default=None),
) -> dict[str, Any]:
    """把 MCP 写入的那篇记忆恢复到写入前；之后若又被改过则返回 409。"""
    init_db()
    source = re.sub(r"[^a-z]", "", ((req.source if req else "") or "app").lower())[:20] or "app"
    actor = _current_username(authorization, x_access_token)
    try:
        return mcp_audit.revert(log_id, _get_store(), actor=actor, source=source)
    except mcp_audit.AuditError as exc:
        raise _audit_error(exc) from exc


@app.get("/api/memories/overview", dependencies=[Depends(require_auth)])
def memories_overview(include_sensitive: bool = Query(default=False)) -> dict[str, Any]:
    """记忆库可视化概览：分类/月份/人物/情绪/显著性分布 + 知识图谱 + 最近快照。"""
    init_db()
    return mcp_audit.memory_overview(_get_store(), include_sensitive=include_sensitive)


# ---------- Git History & Config ----------


@app.get("/api/git/history", dependencies=[Depends(require_auth)])
def git_history(limit: int = Query(default=20, ge=1, le=50)) -> dict[str, Any]:
    store = _get_store()
    return {"items": list_snapshots(store.vault_path, limit=limit)}


@app.get("/api/config", dependencies=[Depends(require_auth)])
def get_config() -> dict[str, Any]:
    return serialize_public_config(load_config())


@app.put("/api/config", dependencies=[Depends(require_auth)])
def update_config(payload: dict[str, Any]) -> dict[str, Any]:
    current = load_config()
    try:
        merged = merge_config_update(current, payload)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"配置格式错误: {exc}") from exc
    save_config(merged)
    return serialize_public_config(merged)


@app.post("/api/config/test", dependencies=[Depends(require_auth)])
async def test_provider(req: TestProviderRequest) -> dict[str, Any]:
    provider = _select_provider(req.provider_id)
    try:
        res = await call_llm(
            provider,
            "你是连通性测试助手。",
            [{"role": "user", "content": "请只回复：连接成功"}],
            temperature=0.0,
            max_tokens=512,
            timeout=30.0,
            reasoning_effort="auto",
        )
    except ProviderError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {"ok": True, "provider": provider.name, "model": res.model, "reply": res.content or "连接成功"}


# ---------- Official Sign in with ChatGPT (OAuth 2.0 PKCE + Plan Usage) ----------


def _resolve_loopback_port(request: Request) -> int:
    host = (request.url.hostname or "").lower()
    if host in {"127.0.0.1", "localhost"} and request.url.port:
        return int(request.url.port)
    return get_default_loopback_port()


def _sync_provider_after_chatgpt_oauth(status: dict[str, Any]) -> dict[str, Any]:
    cfg = load_config()
    updated = ensure_chatgpt_oauth_provider(
        cfg,
        discovered_models=status.get("available_models"),
        activate_if_no_other_key=True,
    )
    save_config(updated)
    return serialize_public_config(updated)


def _render_oauth_result_html(
    *,
    success: bool,
    title: str,
    subtitle: str,
    details: list[tuple[str, str]] | None = None,
    warning: str = "",
) -> str:
    badge_bg = "#e6f0ec" if success else "#fee2e2"
    badge_fg = "#2c5e4f" if success else "#b91c1c"
    badge_icon = "✅" if success else "⚠️"
    detail_rows = "".join(
        f'<div class="row"><span class="k">{html.escape(k)}</span><span class="v">{html.escape(v)}</span></div>'
        for k, v in (details or [])
        if v
    )
    warn_html = (
        f'<div class="warn">{html.escape(warning)}</div>'
        if warning
        else ""
    )
    post_msg_js = (
        '<script>try{if(window.opener){window.opener.postMessage({type:"chatgpt-oauth-success"},"*");}}catch(e){}</script>'
        if success
        else ""
    )
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1" />
  <title>{html.escape(title)} · 成长决策顾问</title>
  <style>
    body {{ font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", sans-serif; background:#f6f4ef; color:#1f2421; display:grid; place-items:center; min-height:100vh; margin:0; padding:20px; }}
    .card {{ background:#fff; border:1px solid #e3ded3; border-radius:18px; padding:28px 30px; max-width:460px; width:100%; box-shadow:0 6px 24px rgba(24,24,20,0.07); }}
    .badge {{ display:inline-flex; align-items:center; gap:6px; padding:5px 12px; border-radius:999px; font-size:13px; font-weight:600; background:{badge_bg}; color:{badge_fg}; margin-bottom:14px; }}
    h1 {{ margin:0 0 8px; font-size:21px; line-height:1.35; }}
    p {{ margin:0 0 18px; color:#6c6a64; font-size:14px; line-height:1.65; }}
    .box {{ background:#f8f7f3; border:1px solid #eae6dc; border-radius:12px; padding:12px 14px; margin-bottom:16px; }}
    .row {{ display:flex; justify-content:space-between; gap:12px; padding:5px 0; font-size:13px; }}
    .k {{ color:#6c6a64; }}
    .v {{ color:#1f2421; font-weight:500; text-align:right; word-break:break-all; }}
    .warn {{ background:#fef3c7; border:1px solid #f59e0b55; color:#92400e; border-radius:10px; padding:10px 12px; font-size:12.5px; line-height:1.55; margin-bottom:16px; }}
    .hint {{ font-size:12.5px; color:#6c6a64; text-align:center; margin-top:6px; }}
  </style>
</head>
<body>
  <div class="card">
    <div class="badge">{badge_icon} 成长决策顾问 · Sign in with ChatGPT</div>
    <h1>{html.escape(title)}</h1>
    <p>{html.escape(subtitle)}</p>
    {f'<div class="box">{detail_rows}</div>' if detail_rows else ''}
    {warn_html}
    <div class="hint">现在可以直接关闭此浏览器标签页，回到「成长决策顾问」继续对话。</div>
  </div>
  {post_msg_js}
</body>
</html>"""


@app.get("/api/chatgpt-oauth/status", dependencies=[Depends(require_auth)])
def chatgpt_oauth_status(state: str = Query(default="")) -> dict[str, Any]:
    out = get_public_oauth_status()
    if state:
        out["flow"] = get_pending_flow_status(state)
    return out


@app.post("/api/chatgpt-oauth/start", dependencies=[Depends(require_auth)])
async def chatgpt_oauth_start(
    request: Request,
    req: ChatGPTOAuthStartRequest | None = None,
) -> dict[str, Any]:
    body = req or ChatGPTOAuthStartRequest()
    port = body.redirect_port or _resolve_loopback_port(request)
    try:
        return await start_chatgpt_oauth_flow(
            port=port,
            force_register=body.force_register,
        )
    except ChatGPTOAuthError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.get("/auth/callback", response_class=HTMLResponse)
async def chatgpt_oauth_loopback_callback(
    code: str = Query(default=""),
    state: str = Query(default=""),
    client_id: str = Query(default=""),
    issued_client_id: str = Query(default=""),
    error: str = Query(default=""),
    error_description: str = Query(default=""),
) -> HTMLResponse:
    try:
        status = await complete_chatgpt_oauth_callback(
            code=code,
            state=state,
            callback_client_id=client_id or issued_client_id,
            error=error,
            error_description=error_description,
        )
        _sync_provider_after_chatgpt_oauth(status)
    except ChatGPTOAuthError as exc:
        page = _render_oauth_result_html(
            success=False,
            title="ChatGPT 授权未完成",
            subtitle=str(exc),
            warning="常见排查：请确认是从本程序设置页点击生成的最新链接进入、已登录可访问的 ChatGPT 账号，且网络代理未拦截 OpenAI 回调。",
        )
        return HTMLResponse(page, status_code=400)

    models = status.get("available_models") or []
    warn = ""
    if not status.get("has_plan_usage_scope"):
        warn = (
            "提示：本次授权令牌中未检测到 chatgpt.tokens.use.direct 订阅额度权限。"
            "如果调用模型提示 403，请返回设置页点击「重新授权」并确保勾选允许使用你的 ChatGPT 套餐额度。"
        )
    details = [
        ("已登录账号", status.get("account_email") or status.get("account_name") or "ChatGPT 用户"),
        ("订阅方案", (status.get("plan_type") or "ChatGPT 订阅").upper() if status.get("plan_type") else "ChatGPT 订阅"),
        ("套餐额度调用权限", "已授予 (chatgpt.tokens.use.direct)" if status.get("has_plan_usage_scope") else "待确认"),
        ("同步可用模型", f"{len(models)} 个" if models else "已就绪（可在设置页刷新模型列表）"),
    ]
    page = _render_oauth_result_html(
        success=True,
        title="ChatGPT 授权登录成功",
        subtitle="你的本地程序已安全保存 OAuth 令牌并自动配置「ChatGPT 订阅授权」模型预设，现在可以直接调用你的 GPT 额度和模型。",
        details=details,
        warning=warn,
    )
    return HTMLResponse(page, status_code=200)


@app.post("/api/chatgpt-oauth/complete-callback", dependencies=[Depends(require_auth)])
async def chatgpt_oauth_complete_callback_api(req: ChatGPTOAuthCompleteCallbackRequest) -> dict[str, Any]:
    if req.callback_url.strip():
        parsed = parse_callback_url_params(req.callback_url)
        code = parsed["code"]
        state = parsed["state"]
        cid = parsed["client_id"]
        err = parsed["error"]
        err_desc = parsed["error_description"]
    else:
        code = req.code
        state = req.state
        cid = req.client_id
        err = ""
        err_desc = ""

    try:
        status = await complete_chatgpt_oauth_callback(
            code=code,
            state=state,
            callback_client_id=cid,
            error=err,
            error_description=err_desc,
        )
    except ChatGPTOAuthError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    public_cfg = _sync_provider_after_chatgpt_oauth(status)
    return {"ok": True, "oauth": status, "config": public_cfg}


@app.post("/api/chatgpt-oauth/models/refresh", dependencies=[Depends(require_auth)])
async def chatgpt_oauth_refresh_models() -> dict[str, Any]:
    try:
        models = await refresh_chatgpt_models()
    except ChatGPTOAuthError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    status = get_public_oauth_status()
    public_cfg = _sync_provider_after_chatgpt_oauth(status)
    return {"ok": True, "models": models, "oauth": status, "config": public_cfg}


@app.post("/api/chatgpt-oauth/logout", dependencies=[Depends(require_auth)])
async def chatgpt_oauth_logout(req: ChatGPTOAuthLogoutRequest | None = None) -> dict[str, Any]:
    body = req or ChatGPTOAuthLogoutRequest()
    status = await logout_chatgpt_oauth(reset_client=body.reset_client)
    public_cfg = serialize_public_config(load_config())
    return {"ok": True, "oauth": status, "config": public_cfg}


# ---------- Service Status Dashboard ----------

ADMIN_PAGE_PATH = Path(__file__).resolve().parent / "admin_page.html"


@app.get("/admin", response_class=HTMLResponse, include_in_schema=False)
def admin_page() -> HTMLResponse:
    return HTMLResponse(
        ADMIN_PAGE_PATH.read_text(encoding="utf-8"),
        headers={
            "Cache-Control": "no-store",
            "X-Robots-Tag": "noindex, nofollow",
            "X-Frame-Options": "DENY",
            "Referrer-Policy": "no-referrer",
        },
    )


@app.get("/status", include_in_schema=False)
def status_page_redirect() -> Response:
    return Response(status_code=307, headers={"Location": "/admin"})


@app.get("/api/status/ping")
def status_ping() -> dict[str, Any]:
    return {"ok": True, "version": APP_VERSION, "uptime_sec": int(time.time() - monitoring.STARTED_AT)}


def _component(name: str, label: str, state: str, summary: str, **extra: Any) -> dict[str, Any]:
    return {"id": name, "label": label, "state": state, "summary": summary, **extra}


def _status_components() -> list[dict[str, Any]]:
    cfg = load_config()
    out: list[dict[str, Any]] = [_component("api", "接口服务", "ok", f"v{APP_VERSION} 运行中")]

    db_path = get_db_path()
    try:
        started = time.perf_counter()
        with get_conn() as conn:
            conn.execute("SELECT 1").fetchone()
            n_sessions = conn.execute("SELECT COUNT(*) AS c FROM sessions").fetchone()["c"]
            n_messages = conn.execute("SELECT COUNT(*) AS c FROM messages").fetchone()["c"]
        ms = (time.perf_counter() - started) * 1000
        size_mb = sum(
            f.stat().st_size for f in db_path.parent.glob(db_path.name + "*") if f.is_file()
        ) / 1e6
        out.append(
            _component(
                "database", "会话数据库", "ok" if ms < 200 else "warn",
                f"{n_sessions} 个会话 · {n_messages} 条消息 · {size_mb:.1f} MB · {ms:.0f} ms",
            )
        )
    except Exception as exc:  # pragma: no cover - defensive
        out.append(_component("database", "会话数据库", "down", f"不可用：{type(exc).__name__}"))

    try:
        store = _get_store()
        if store.vault_path.exists():
            stats = store.get_stats()
            out.append(_component("vault", "记忆库", "ok", f"{stats.get('total', 0)} 篇记忆"))
        else:
            out.append(_component("vault", "记忆库", "down", "记忆库目录不存在"))
    except Exception as exc:  # pragma: no cover
        out.append(_component("vault", "记忆库", "down", f"读取失败：{type(exc).__name__}"))

    idx = get_index_stats()
    if cfg.embedding.mode == "disabled":
        out.append(_component("index", "语义索引", "warn", f"向量检索已关闭 · {idx['total_docs']} 篇参与词法检索"))
    else:
        missing = idx["total_docs"] - idx["embedded_docs"]
        out.append(
            _component(
                "index", "语义索引", "ok" if missing <= 0 else "warn",
                f"{idx['embedded_docs']}/{idx['total_docs']} 篇已向量化 · {idx['graph_edges']} 条图谱边",
            )
        )

    provider = next((p for p in cfg.providers if p.id == cfg.active_provider_id), None)
    oauth = get_public_oauth_status()
    if provider is None:
        out.append(_component("model", "对话模型", "down", "未配置默认模型"))
    else:
        ready = bool(provider.api_key) or (provider.kind == "chatgpt_oauth" and oauth.get("connected"))
        out.append(
            _component(
                "model", "对话模型", "ok" if ready else "down",
                f"{provider.name} · {provider.model}" + ("" if ready else "（未授权或缺少密钥）"),
            )
        )

    snaps = list_snapshots(Path(cfg.vault_path), limit=1)
    out.append(
        _component(
            "snapshots", "版本快照", "ok" if snaps else "warn",
            f"最近一次：{snaps[0]['date']}" if snaps else "暂无快照",
        )
    )

    n_sessions = accounts.count_active_sessions()
    out.append(
        _component(
            "accounts", "账号登录", "ok" if accounts.has_accounts() else "warn",
            f"{n_sessions} 个设备在线登录" if accounts.has_accounts() else "尚未创建账号",
        )
    )
    return out


@app.get("/api/status/metrics", dependencies=[Depends(require_auth)])
def status_metrics() -> dict[str, Any]:
    components = _status_components()
    worst = "ok"
    for c in components:
        if c["state"] == "down":
            worst = "down"
            break
        if c["state"] == "warn":
            worst = "warn"
    return {
        "ok": True,
        "version": APP_VERSION,
        "overall": worst,
        "components": components,
        **monitoring.snapshot(get_data_dir()),
    }


# ---------- Pure API Service Root (Web UI Retired -> demo-mvp/) ----------


@app.get("/")
def service_root() -> dict[str, Any]:
    return {
        "service": "decision-advisor-api",
        "version": APP_VERSION,
        "deployment_mode": get_deployment_mode(),
        "api_base": "/api",
        "mcp_endpoint": "/mcp",
        "health": "/api/health",
        "web_ui": "disabled",
    }
