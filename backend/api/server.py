import asyncio
import hashlib
import ipaddress
import os
import re
import secrets
import threading
from datetime import datetime
from typing import Annotated, List, Optional, Literal
from types import SimpleNamespace
from urllib.parse import urlparse

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from bot.watermark_config import WatermarkSettings
from pydantic import BaseModel, ConfigDict, Field
from db.scheduled_clone_config import CloneContentOptions
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from telethon import errors, functions, types

from auth import (
    CaptchaError,
    PasswordValidationError,
    UsernameValidationError,
    captcha_manager,
    hash_password,
    normalize_username,
    validate_password,
    validate_username,
    verify_password,
)
from auth.access import (
    DEFAULT_ADVERTISEMENT_SEND_TIME,
    DEFAULT_FREE_ADVERTISEMENT_TEXT,
    FEATURE_DEFINITIONS,
    FEATURE_ORDER,
    PLAN_DEFINITIONS,
    PLAN_FREE,
    PLAN_PAID,
    apply_plan_task_constraints,
    dump_feature_keys_json,
    normalize_plan_tier,
    normalize_utc_datetime,
    plan_feature_keys,
    user_has_feature,
)
from auth.rate_limit import RateLimitExceeded, auth_rate_limiter
from auth.tenant import bind_tenant, current_tenant_user_id, reset_tenant, tenant_scope
from utils.redaction import (
    is_masked_secret,
    mask_phone,
    redact_sensitive_data,
    redact_sensitive_text,
)

from bot.handlers import (
    get_live_listener_routes,
    get_registered_listener_snapshot,
    request_reload_handlers,
)
from bot.clone_manager import clone_manager

from db import crud_users as user_store
from db import plan_requests
from db.crud_bot import get_bot, get_bot_for_target, validate_new_task_bindings
from bot.bot_sender import (
    BotApiError,
    BotApiNetworkError,
    bot_download_profile_photo,
    bot_get_me,
    bot_get_public_profile,
    bot_remove_profile_photo,
    BotProfilePartialUpdateError,
    bot_set_commands,
    bot_send_text,
    bot_set_profile_photo,
    bot_update_public_profile,
    redact_bot_token,
    request_post,
)
from bot.botfather_profile import (
    BotFatherFlowError,
    BotProfileCapabilityError,
    BotProfileReadError,
    download_description_photo,
    get_botfather_profile_fields,
    set_description_picture,
    set_privacy_policy,
)
from bot.profile_photo import (
    MAX_PROFILE_PHOTO_BYTES,
    ProfilePhotoValidationError,
    normalize_static_profile_photo,
)

from bot.notifier import send_control_alert
from bot.message_links import validate_message_range
from api.channel_pages import ChannelPageQuery, channel_page
from api.distribution_health import distribution_health
from api.task_history import HistoryQuery, query_history
from db.task_overview import dashboard_summary, event_overview, listener_states
from db.operations import operations_snapshot
from bot.bulk_replace import execute_bulk_replace, preview_bulk_replace
from bot.account_login import account_login_manager
from bot.runtime_queue import runtime_queue_state
from bot.search_bot_submissions import (
    normalize_admin_rights,
    run_search_bot_submission,
    update_search_bot_submission_permissions,
)
from bot.listener_auto_catchup import (
    catchup_latest_listener_message,
    is_listener_catchup_running,
    start_listener_catchup_background,
)
from bot.listener_catchup import build_listener_catchup_plan, select_catchup_items
from db.crud_control_alerts import (
    acknowledge_ack_alert,
    acknowledge_all_control_alerts,
    get_control_alert_stats,
    list_control_alerts,
)
from db.crud_users import (
    UsernameAlreadyExists,
    create_user_session,
    get_single_active_admin,
    get_user_by_session_token,
    get_user_by_username,
    list_users,
    record_login_failure,
    record_login_success,
    revoke_user_session,
    update_user_access,
    user_to_dict,
)
from db.models import Account, AiPromptTemplate, BotAccount, ContentTemplate, MyChannel, UserAccount
from accounts.manager import account_manager
from branding import PRODUCT_NAME
from api.telegram_admin import router as telegram_admin_router
from api.scheduled_tasks import router as scheduled_tasks_router
from api.rewrite_history import router as rewrite_history_router
from api.douyin_copy import router as douyin_copy_router
from api.douyin_publish import router as douyin_publish_router
from api.watermark_preview import router as watermark_preview_router
from api.watermark_source import router as watermark_source_router
from account_inbox import account_inbox_service
from account_inbox.preferences import MAX_PHRASE_MEDIA, get_preferences, save_preferences, phrase_file, store_phrase_file
from auto_reply.greetings import account_greetings, validate_greetings
from account_inbox.media import MAX_PRIVATE_MEDIA_BYTES, PrivateMediaError, resolve_media_path
from init_db import ensure_defaults_for_owner
from bot.channel_utils import channel_identifier_key, normalize_channel_identifier, normalize_channel_list, normalize_channel_list_json
from bot.support_bot import (
    check_group_topic_permission,
    get_recent_support_updates,
    get_token_for_support_bot,
    test_support_bot_config,
)
from bot.support_media import save_uploaded_media

from db.crud import (
    get_all_rules,
    create_rule,
    delete_rule,
    update_rule,
    get_all_accounts,
    create_account,
    update_account,
    delete_account,
    sync_clone_task_to_channel_rules,
)
from db.crud_account_inbox import (
    PRIVATE_HISTORY_LIMIT,
    get_owned_account,
    get_private_message,
    list_private_messages,
    get_private_chat_list,
)

from db.crud_listener import (
    ListenerEditConflict,
    listener_edit_version,
    create_listener_task,
    delete_listener_task,
    get_all_listener_tasks,
    get_listener_task,
    parse_target_channels as parse_listener_targets,
    clone_handoff,
    sync_clone_task_to_listener_tasks,
    update_listener_status,
    update_listener_task,
)

from db.crud_clone import (
    effective_clone_limit,
    resolve_clone_account_id,
    get_all_clone_tasks,
    get_clone_task,
    create_clone_task,
    update_clone_task,
    delete_clone_task,
)

from db.crud_ai_prompts import (
    create_ai_prompt,
    delete_ai_prompt,
    list_ai_prompts,
    set_default_ai_prompt,
    update_ai_prompt,
)

from db.crud_settings import (
    ensure_default_settings,
    get_ai_common_rewrite_rules,
    get_ai_settings,
    get_send_settings,
    update_ai_settings,
    update_ai_common_rewrite_rules,
    update_send_settings,
)
from db.crud_notification import (
    get_notification_setting,
    list_notification_settings,
    update_notification_test_result,
    upsert_notification_setting,
)
from notification.config import NotificationConfig
from notification.bark_client import validate_server as validate_bark_server
from notification.client import create_push_client
from notification.filters import NotificationFilters
from notification.formatter import render_notification
from notification.ntfy_client import (
    generate_ntfy_topic,
    normalize_ntfy_topic,
)

from db.crud_support import (
    create_quick_reply,
    create_support_bot,
    create_tag,
    delete_support_bot,
    delete_quick_reply,
    ensure_support_defaults,
    get_conversation_detail,
    get_customer_detail,
    get_support_settings,
    get_support_bot_config,
    list_support_bots,
    list_customers,
    list_conversations,
    list_messages,
    list_quick_replies,
    list_tags,
    mark_conversation_read,
    set_customer_blocked,
    set_customer_tags,
    update_conversation_status,
    update_quick_reply,
    update_support_bot,
    update_support_settings,
)

from db.crud_bot import (
    get_all_bots,
    create_bot,
    update_bot,
    update_bot_error,
    delete_bot,
    get_all_bindings,
    get_binding,
    create_binding,
    update_binding,
    delete_binding,
)

from db.crud_my_channels import (
    channel_bots,
    create_my_channel,
    delete_my_channel,
    get_channel_collections,
    get_my_channel,
    list_channel_options,
    list_my_channels,
    my_channel_to_dict,
    set_my_channel_check_result,
    update_my_channel,
)
from db.channel_overview import channel_task_activity, get_channel_overview
from db.crud_search_bots import (
    create_search_bot,
    create_submission,
    delete_search_bot,
    get_search_bot,
    list_search_bots,
    list_submissions,
    list_submission_events,
    render_submission_text,
    search_bot_to_dict,
    set_search_bot_check_result,
    update_search_bot,
    update_submission_runtime,
    update_submission_status,
)
from db.crud_clone_channels import (
    clone_channel_to_dict,
    create_clone_channel,
    delete_clone_channel,
    get_clone_channel,
    list_clone_channels,
    update_clone_channel,
)

from db.crud_templates import (
    create_template,
    create_template_rule,
    delete_template,
    delete_template_rule,
    get_all_templates,
    get_template_rules,
    update_template_rule,
    update_template,
)

app = FastAPI(title=f"{PRODUCT_NAME} API")
app.include_router(telegram_admin_router)
app.include_router(scheduled_tasks_router)
app.include_router(rewrite_history_router)
app.include_router(douyin_copy_router)
app.include_router(douyin_publish_router)
app.include_router(watermark_preview_router)
app.include_router(watermark_source_router)


ADMIN_PASSWORD = (os.getenv("ADMIN_PASSWORD") or "").strip()
ADMIN_TOKEN = (os.getenv("ADMIN_TOKEN") or "").strip()
USER_REGISTRATION_ENABLED = os.getenv(
    "USER_REGISTRATION_ENABLED",
    "false",
).strip().lower() in {"1", "true", "yes", "on"}
AUTH_SESSION_DAYS = max(int(os.getenv("AUTH_SESSION_DAYS", "7")), 1)
AUTH_EXEMPT_PATHS = {
    "/api/auth/captcha",
    "/api/auth/login",
    "/api/auth/register",
}
_REGISTRATION_CREATE_LOCK = threading.Lock()

_READ_METHODS = frozenset({"GET", "HEAD"})
_WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_ADMIN_ONLY_API_RULES = (
    (_READ_METHODS, re.compile(r"^/api/logs$")),
)
_CONTENT_PROCESSING_API_PATTERNS = (
    re.compile(r"^/api/ai/rewrite-history(?:/[0-9]+)?$"),
    re.compile(r"^/api/ai/douyin/(?:source|caption|speech|channels|publish|receipts?)$"),
    re.compile(r"^/api/video-watermark/(?:preview|source)$"),
    re.compile(r"^/api/content-templates(?:/.*)?$"),
    re.compile(r"^/api/content-template-rules(?:/.*)?$"),
    re.compile(r"^/api/settings/ai$"),
    re.compile(r"^/api/ai/prompts(?:/.*)?$"),
    re.compile(r"^/api/ai/common-rules$"),
)
_API_FEATURE_RULES = (
    (_READ_METHODS, re.compile(r"^/api/ai/rewrite-history(?:/[0-9]+)?$"), frozenset({"ai_settings"})),
    (frozenset({"POST"}), re.compile(r"^/api/ai/douyin/(?:source|caption|speech|publish|receipt)$"), frozenset({"ai_settings"})),
    (_READ_METHODS, re.compile(r"^/api/ai/douyin/(?:channels|receipts)$"), frozenset({"ai_settings"})),
    (frozenset({"POST"}), re.compile(r"^/api/video-watermark/source$"), frozenset({"clone_tasks"})),
    (frozenset({"POST"}), re.compile(r"^/api/video-watermark/preview$"),
     frozenset({"listener_tasks", "clone_tasks"})),
    (_READ_METHODS, re.compile(r"^/api/status$"), frozenset({"dashboard"})),
    (
        _READ_METHODS,
        re.compile(r"^/api/runtime/(?:dashboard|operations|distribution-health)$"),
        frozenset({"dashboard"}),
    ),
    (
        _READ_METHODS,
        re.compile(r"^/api/runtime/listener-handlers$"),
        frozenset({"listener_tasks"}),
    ),
    (
        _READ_METHODS,
        re.compile(r"^/api/clone-send-events$"),
        frozenset({"clone_tasks"}),
    ),
    (
        _READ_METHODS,
        re.compile(r"^/api/listener-send-events$"),
        frozenset({"listener_tasks"}),
    ),
    (
        _READ_METHODS,
        re.compile(r"^/api/clone-workers$"),
        frozenset({"clone_tasks"}),
    ),
    (
        _READ_METHODS,
        re.compile(r"^/api/options/accounts$"),
        frozenset({"accounts", "listener_tasks", "clone_tasks", "channels"}),
    ),
    (
        _READ_METHODS,
        re.compile(r"^/api/options/bots$"),
        frozenset(
            {"bots", "listener_tasks", "clone_tasks", "channels", "support"}
        ),
    ),
    (
        _READ_METHODS,
        re.compile(r"^/api/content-templates(?:/.*)?$"),
        frozenset({"listener_tasks", "clone_tasks", "system_settings"}),
    ),
    (
        _READ_METHODS,
        re.compile(r"^/api/content-template-rules(?:/.*)?$"),
        frozenset({"listener_tasks", "clone_tasks", "system_settings"}),
    ),
    (
        _WRITE_METHODS,
        re.compile(r"^/api/content-templates(?:/.*)?$"),
        frozenset({"system_settings"}),
    ),
    (
        _WRITE_METHODS,
        re.compile(r"^/api/content-template-rules(?:/.*)?$"),
        frozenset({"system_settings"}),
    ),
    (
        _READ_METHODS,
        re.compile(r"^/api/settings/ai$"),
        frozenset({"listener_tasks", "clone_tasks", "ai_settings"}),
    ),
    (
        _WRITE_METHODS,
        re.compile(r"^/api/settings/ai$"),
        frozenset({"ai_settings"}),
    ),
    (
        _READ_METHODS,
        re.compile(r"^/api/ai/prompts(?:/.*)?$"),
        frozenset({"listener_tasks", "clone_tasks", "ai_settings"}),
    ),
    (
        _WRITE_METHODS,
        re.compile(r"^/api/ai/prompts(?:/.*)?$"),
        frozenset({"ai_settings"}),
    ),
    (
        _READ_METHODS,
        re.compile(r"^/api/ai/common-rules$"),
        frozenset({"listener_tasks", "clone_tasks", "ai_settings"}),
    ),
    (
        _WRITE_METHODS,
        re.compile(r"^/api/ai/common-rules$"),
        frozenset({"ai_settings"}),
    ),
    (
        _READ_METHODS | _WRITE_METHODS,
        re.compile(r"^/api/settings/send$"),
        frozenset({"system_settings"}),
    ),
    (
        _READ_METHODS | _WRITE_METHODS,
        re.compile(r"^/api/rules(?:/.*)?$"),
        frozenset({"listener_tasks"}),
    ),
    (
        _READ_METHODS | _WRITE_METHODS,
        re.compile(r"^/api/listener-tasks(?:/.*)?$"),
        frozenset({"listener_tasks"}),
    ),
    (
        _READ_METHODS | _WRITE_METHODS,
        re.compile(r"^/api/clone-tasks(?:/.*)?$"),
        frozenset({"clone_tasks"}),
    ),
    (
        _READ_METHODS | _WRITE_METHODS,
        re.compile(r"^/api/scheduled-tasks(?:/.*)?$"),
        frozenset({"scheduled_tasks"}),
    ),
    (
        _READ_METHODS | _WRITE_METHODS,
        re.compile(r"^/api/my-channels(?:/.*)?$"),
        frozenset({"channels"}),
    ),
    (
        _READ_METHODS | _WRITE_METHODS,
        re.compile(r"^/api/search-bots(?:/.*)?$"),
        frozenset({"channels"}),
    ),
    (
        _READ_METHODS | _WRITE_METHODS,
        re.compile(r"^/api/search-bot-submissions(?:/.*)?$"),
        frozenset({"channels"}),
    ),
    (
        _READ_METHODS | _WRITE_METHODS,
        re.compile(r"^/api/clone-channels(?:/.*)?$"),
        frozenset({"channels"}),
    ),
    (
        _READ_METHODS | _WRITE_METHODS,
        re.compile(r"^/api/bulk-replace(?:/.*)?$"),
        frozenset({"bulk_replace"}),
    ),
    (
        _READ_METHODS | _WRITE_METHODS,
        re.compile(r"^/api/support(?:/.*)?$"),
        frozenset({"support"}),
    ),
    (
        _READ_METHODS | _WRITE_METHODS,
        re.compile(r"^/api/accounts(?:/.*)?$"),
        frozenset({"accounts"}),
    ),
    (
        _READ_METHODS | _WRITE_METHODS,
        re.compile(r"^/api/notification-settings(?:/.*)?$"),
        frozenset({"notifications"}),
    ),
    (
        _READ_METHODS | _WRITE_METHODS,
        re.compile(r"^/api/control-alerts(?:/.*)?$"),
        frozenset({"alerts"}),
    ),
    (
        _READ_METHODS | _WRITE_METHODS,
        re.compile(r"^/api/notify/test$"),
        frozenset({"alerts"}),
    ),
    (
        _READ_METHODS | _WRITE_METHODS,
        re.compile(r"^/api/bots(?:/.*)?$"),
        frozenset({"bots"}),
    ),
    (
        _READ_METHODS | _WRITE_METHODS,
        re.compile(r"^/api/bot-bindings(?:/.*)?$"),
        frozenset({"bots"}),
    ),
)


app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:5174",
        "http://127.0.0.1:5174",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError):
    # Pydantic validation errors can include the submitted body (including keys).
    if request.url.path.rstrip("/") == "/api/settings/ai":
        return JSONResponse(status_code=422, content={"detail": "请检查供应商、模型名称和提示词的格式及长度。"},
                            headers={"Cache-Control": "no-store"})
    return await request_validation_exception_handler(request, exc)


@app.exception_handler(PermissionError)
async def tenant_permission_error_handler(_request: Request, _exc: PermissionError):
    return JSONResponse(
        status_code=404,
        content={"detail": "Resource not found or access denied"},
    )


def user_role(user) -> str:
    if isinstance(user, dict):
        return str(user.get("role") or "")
    return str(getattr(user, "role", "") or "")


def is_admin_user(user) -> bool:
    return user_role(user).strip().lower() == "admin"


def request_required_features(method: str, path: str):
    normalized_method = str(method or "").upper()
    normalized_path = str(path or "").rstrip("/") or "/"
    for methods, pattern, feature_keys in _API_FEATURE_RULES:
        if normalized_method in methods and pattern.fullmatch(normalized_path):
            return feature_keys
    return None


def is_admin_only_api(method: str, path: str) -> bool:
    normalized_method = str(method or "").upper()
    normalized_path = str(path or "").rstrip("/") or "/"
    return any(
        normalized_method in methods and pattern.fullmatch(normalized_path)
        for methods, pattern in _ADMIN_ONLY_API_RULES
    )


def is_content_processing_api(path: str) -> bool:
    normalized_path = str(path or "").rstrip("/") or "/"
    return any(
        pattern.fullmatch(normalized_path)
        for pattern in _CONTENT_PROCESSING_API_PATTERNS
    )


def request_user_plan(request: Request) -> str:
    current_user = getattr(request.state, "current_user", None) or {}
    if is_admin_user(current_user):
        return PLAN_PAID
    return normalize_plan_tier(current_user.get("plan_tier"))


def require_task_owner(task, request: Request):
    user = getattr(request.state, "current_user", None) or {}
    if not user.get("id") or getattr(task, "owner_user_id", None) != user["id"]:
        raise HTTPException(status_code=404, detail="任务不存在")
    return task


def visible_tasks(tasks, request: Request):
    user = getattr(request.state, "current_user", None) or {}
    return [
        task for task in tasks
        if user.get("id") and getattr(task, "owner_user_id", None) == user["id"]
    ]


def new_task_channels(data):
    payload = data.model_dump()
    if "ai_rewrite_provider" not in data.model_fields_set:
        payload.pop("ai_rewrite_provider", None)
    return normalize_task_channels(payload)


def prepare_task_payload(data: dict, request: Request, existing_task=None) -> dict:
    if existing_task is not None:
        require_task_owner(existing_task, request)
    owner = request.state.current_user["id"]
    payload = apply_plan_task_constraints(dict(data or {}), request_user_plan(request))
    payload.pop("owner_user_id", None)
    if existing_task is None:
        payload["owner_user_id"] = owner
    validate_task_resource_ownership(payload, owner)
    with tenant_scope(owner):
        validate_delivery_changes(payload, existing_task)
    return payload


def validate_delivery_changes(payload, existing=None):
    # Existing tasks can still be stopped or have unrelated fields edited.
    if existing is None or "account_id" in payload:
        account_id = payload.get("account_id")
        if not account_id or account_id != getattr(existing, "account_id", None):
            with user_store.SessionLocal() as db:
                try:
                    payload["account_id"] = resolve_clone_account_id(db, account_id)
                except ValueError as exc:
                    raise HTTPException(status_code=400, detail=str(exc)) from exc

    previous = getattr(existing, "target_channels", None)
    targets = normalize_channel_list(payload.get("target_channels", previous))
    if existing is None:
        try:
            validate_new_task_bindings(targets, payload.get("bot_id"))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return
    if not targets and "target_channels" in payload:
        raise HTTPException(status_code=400, detail="请至少选择一个目标频道")
    previous_bot = getattr(existing, "bot_id", None)
    bot_id = payload.get("bot_id", previous_bot)
    old = {channel_identifier_key(t) for t in normalize_channel_list(previous)}
    changed = [t for t in targets if channel_identifier_key(t) not in old]
    if not changed and bot_id == previous_bot:
        return
    with user_store.SessionLocal() as db:
        disabled = db.query(MyChannel.username, MyChannel.chat_id).filter_by(status="disabled")
        blocked = {channel_identifier_key(key) for pair in disabled for key in pair if key}
        if any(channel_identifier_key(t) in blocked for t in changed):
            raise HTTPException(status_code=400, detail="不能新增已停用的目标频道")
        if bot_id:
            if not db.query(BotAccount.id).filter_by(id=bot_id, enabled=True).first():
                raise HTTPException(status_code=400, detail="指定的分发 Bot 不存在或未启用")
            return
    missing = [t for t in (targets if previous_bot else changed)
               if channel_identifier_key(t) not in blocked and not get_bot_for_target(t)]
    if missing:
        raise HTTPException(status_code=400, detail="请指定分发 Bot 或检查频道绑定：" + "、".join(missing))


def validate_task_resource_ownership(payload, owner_user_id):
    if owner_user_id in (None, "", 0, "0"):
        return

    resource_fields = {
        "account_id": Account,
        "bot_id": BotAccount,
        "ai_prompt_template_id": AiPromptTemplate,
        "selected_head_template_group_id": ContentTemplate,
        "selected_body_template_group_id": ContentTemplate,
        "selected_footer_template_group_id": ContentTemplate,
        "selected_filter_template_group_id": ContentTemplate,
        "selected_link_template_group_id": ContentTemplate,
        "selected_contact_template_group_id": ContentTemplate,
        "selected_head_template_id": ContentTemplate,
        "selected_body_template_id": ContentTemplate,
        "selected_footer_template_id": ContentTemplate,
    }
    db = user_store.SessionLocal()
    try:
        for field_name, model in resource_fields.items():
            resource_id = payload.get(field_name)
            if resource_id in (None, "", 0, "0"):
                continue
            exists = db.query(model.id).filter(
                model.id == int(resource_id),
                model.owner_user_id == int(owner_user_id),
            ).first()
            if not exists:
                raise HTTPException(
                    status_code=400,
                    detail=f"{field_name} 不属于当前任务归属账号",
                )
    finally:
        db.close()


def api_auth_error(status_code: int, code: str, detail: str, **extra):
    return JSONResponse(
        status_code=status_code,
        content={
            "ok": False,
            "code": code,
            "detail": detail,
            **extra,
        },
    )


def legacy_admin_login_enabled() -> bool:
    return bool(str(ADMIN_PASSWORD or "").strip() and str(ADMIN_TOKEN or "").strip())


def is_legacy_admin_token(token: str) -> bool:
    configured_token = str(ADMIN_TOKEN or "").strip()
    candidate = str(token or "").strip()
    return bool(
        configured_token
        and candidate
        and secrets.compare_digest(candidate, configured_token)
    )


def get_bound_legacy_admin():
    """Bind the compatibility token to one real database administrator."""
    return get_single_active_admin()


def is_loopback_registration_request(request: Request) -> bool:
    client = getattr(request, "client", None)
    host = str(getattr(client, "host", "") or "").strip()
    if not host:
        return False

    normalized_host = host.split("%", 1)[0]
    try:
        is_loopback = ipaddress.ip_address(normalized_host).is_loopback
    except ValueError:
        is_loopback = normalized_host.lower() == "localhost"
    if not is_loopback:
        return False

    # A remote request relayed by a local reverse proxy must not become a
    # bootstrap request merely because the immediate TCP peer is loopback.
    headers = getattr(request, "headers", None)
    if headers:
        for header_name in ("forwarded", "x-forwarded-for", "x-real-ip"):
            if str(headers.get(header_name) or "").strip():
                return False
    return True


def create_registration_user(
    username: str,
    password_hash: str,
    *,
    registration_enabled: bool,
    loopback_request: bool,
):
    """Atomically choose the first-user role and create one web account."""
    with _REGISTRATION_CREATE_LOCK:
        db = user_store.SessionLocal()
        try:
            has_user = db.query(UserAccount.id).first() is not None
            if not has_user:
                if not loopback_request:
                    raise HTTPException(
                        status_code=403,
                        detail="首次管理员账号只能在服务器本机创建",
                    )
                role = "admin"
            else:
                if not registration_enabled:
                    raise HTTPException(
                        status_code=403,
                        detail="当前暂未开放新用户注册",
                    )
                role = "user"

            user = UserAccount(
                username=username,
                password_hash=password_hash,
                role=role,
                status="active",
                plan_tier=PLAN_PAID if role == "admin" else PLAN_FREE,
                feature_keys_json=dump_feature_keys_json(
                    plan_feature_keys(PLAN_PAID if role == "admin" else PLAN_FREE)
                ),
                access_expires_at=None,
                advertisement_text=DEFAULT_FREE_ADVERTISEMENT_TEXT,
                advertisement_send_time=DEFAULT_ADVERTISEMENT_SEND_TIME,
            )
            db.add(user)
            try:
                db.commit()
            except IntegrityError as exc:
                db.rollback()
                raise UsernameAlreadyExists("用户名已被使用") from exc
            db.refresh(user)
            ensure_defaults_for_owner(user.id)
            return user
        finally:
            db.close()


def require_bot_profile_admin(request: Request):
    if not user_has_feature(getattr(request.state, "current_user", None), "bots"):
        raise HTTPException(
            status_code=403,
            detail="仅管理员或拥有 Bot 管理权限的用户可以修改 Telegram Bot 公开资料",
        )


def require_access_admin(request: Request):
    if not is_admin_user(getattr(request.state, "current_user", None)):
        raise HTTPException(status_code=403, detail="仅管理员可以管理用户权限")


async def call_next_with_tenant(request, call_next, current_user):
    if not current_user.get("id"):
        return api_auth_error(401, "AUTH_REQUIRED", "当前登录身份无效")
    tokens = bind_tenant(
        current_user["id"],
        is_admin=is_admin_user(current_user),
    )
    try:
        return await call_next(request)
    finally:
        reset_tenant(tokens)


@app.middleware("http")
async def require_admin_auth(request: Request, call_next):
    path = request.url.path.rstrip("/") or "/"

    if request.method == "OPTIONS" or not path.startswith("/api/"):
        return await call_next(request)

    if path in AUTH_EXEMPT_PATHS:
        return await call_next(request)

    auth_header = request.headers.get("authorization") or ""
    token = auth_header.removeprefix("Bearer ").strip()

    if is_legacy_admin_token(token):
        current_user = get_bound_legacy_admin()
        if not current_user:
            return api_auth_error(
                401,
                "AUTH_REQUIRED",
                "静态管理员令牌未绑定唯一数据库管理员",
            )
        request.state.auth_token = token
    else:
        session_result = get_user_by_session_token(token) if token else None
        if not session_result:
            return api_auth_error(
                401,
                "AUTH_REQUIRED",
                "未登录或登录已失效",
            )

        current_user, session_id = session_result
        request.state.user_session_id = session_id
        request.state.auth_token = token

    request.state.current_user = current_user
    method = request.method.upper()
    self_service_request = (
        (method == "GET" and path == "/api/auth/me")
        or (method == "POST" and path == "/api/auth/logout")
        or (method in {"GET", "POST"} and path == "/api/plan-requests")
        or (method == "POST" and re.fullmatch(r"/api/plan-requests/[0-9]+/cancel", path))
    )
    if self_service_request or is_admin_user(current_user):
        return await call_next_with_tenant(request, call_next, current_user)

    if path == "/api/admin" or path.startswith("/api/admin/"):
        return api_auth_error(
            403,
            "ADMIN_REQUIRED",
            "仅管理员可以管理用户权限",
        )

    if is_admin_only_api(method, path):
        return api_auth_error(
            403,
            "ADMIN_REQUIRED",
            "仅管理员可以访问该接口",
        )

    if current_user.get("access_state") == "expired":
        return api_auth_error(
            403,
            "ACCESS_EXPIRED",
            "账号使用期限已到期，请联系管理员续期",
        )

    if current_user.get("access_state") == "pending":
        return api_auth_error(
            403,
            "ACCESS_PENDING",
            "账号正在等待管理员分配功能权限",
        )

    if (
        normalize_plan_tier(current_user.get("plan_tier")) == PLAN_FREE
        and is_content_processing_api(path)
    ):
        return api_auth_error(
            403,
            "PLAN_RESTRICTED",
            "免费版为一比一原样克隆，不能配置内容处理、AI 改写或内容模板",
        )

    required_features = request_required_features(method, path)
    if required_features is None:
        return api_auth_error(
            403,
            "API_FORBIDDEN",
            "当前接口未向普通用户开放",
        )

    if not any(user_has_feature(current_user, key) for key in required_features):
        ordered_required = [
            key for key in FEATURE_ORDER if key in required_features
        ]
        return api_auth_error(
            403,
            "FEATURE_FORBIDDEN",
            "当前账号没有此功能权限，请联系管理员授权",
            required_features=ordered_required,
        )

    return await call_next_with_tenant(request, call_next, current_user)


class LoginRequest(BaseModel):
    username: str = ""
    password: str


class RegisterRequest(BaseModel):
    username: str
    password: str
    captcha_id: str
    captcha_code: str


class UserAccessUpdate(BaseModel):
    expected_revision: Optional[str] = None
    plan_tier: Optional[str] = None
    access_expires_at: Optional[datetime] = None
    status: Optional[str] = None
    advertisement_text: Optional[str] = None
    advertisement_is_html: Optional[bool] = None
    advertisement_send_time: Optional[str] = None


class PaidPlanApplication(BaseModel):
    days: Literal[30, 90, 365]


class PlanReview(BaseModel):
    action: Literal["approved", "rejected"]
    reason: str = Field(default="", max_length=200)


class RuleCreate(BaseModel):
    source: str
    target: str
    account_id: Optional[int] = None
    enabled: bool = True
    blocked_keywords: str = "[]"
    replace_words: str = "{}"
    footer: str = ""
    remove_contact_lines: bool = True

class RuleUpdate(BaseModel):
    source: str
    target: str
    enabled: bool = True
    blocked_keywords: str = "[]"
    replace_words: str = "{}"
    footer: str = ""
    remove_contact_lines: bool = True


class ListenerTaskCreate(BaseModel):
    name: str
    source_channel: str
    target_channels: str = "[]"
    account_id: Optional[int] = None
    bot_id: Optional[int] = None
    enabled: bool = True
    status: str = "running"
    blocked_keywords: str = "[]"
    listen_required_keywords: str = "[]"
    replace_words: str = "{}"
    footer: str = ""
    remove_contact_lines: bool = True
    filter_qr_code: bool = True
    filter_chat_screenshot: bool = False
    video_watermark: Optional[WatermarkSettings] = None
    ai_rewrite_enabled: bool = False
    ai_rewrite_provider: str = "grok"
    ai_rewrite_model: str = ""
    ai_rewrite_prompt: str = ""
    ai_prompt_template_id: Optional[int] = None
    ai_prompt_mode: Literal["fixed", "auto", "routed"] = "auto"
    ai_rewrite_max_chars: int = 800
    ai_rewrite_ratio: int = 70
    ai_rewrite_failure_mode: str = "fallback"
    use_random_head: bool = False
    use_random_body: bool = False
    use_random_footer: bool = False
    footer_leading_blank_line: bool = True
    selected_head_template_group_id: Optional[int] = None
    selected_body_template_group_id: Optional[int] = None
    selected_footer_template_group_id: Optional[int] = None
    selected_filter_template_group_id: Optional[int] = None
    selected_link_template_group_id: Optional[int] = None
    selected_contact_template_group_id: Optional[int] = None
    selected_head_template_id: Optional[int] = None
    selected_body_template_id: Optional[int] = None
    selected_footer_template_id: Optional[int] = None
    album_wait_seconds: int = 3


class ListenerTaskUpdate(BaseModel):
    edit_version: Optional[str] = None
    name: Optional[str] = None
    source_channel: Optional[str] = None
    target_channels: Optional[str] = None
    account_id: Optional[int] = None
    bot_id: Optional[int] = None
    enabled: Optional[bool] = None
    status: Optional[str] = None
    blocked_keywords: Optional[str] = None
    listen_required_keywords: Optional[str] = None
    replace_words: Optional[str] = None
    footer: Optional[str] = None
    remove_contact_lines: Optional[bool] = None
    filter_qr_code: Optional[bool] = None
    filter_chat_screenshot: bool = False
    video_watermark: Optional[WatermarkSettings] = None
    ai_rewrite_enabled: Optional[bool] = None
    ai_rewrite_provider: Optional[str] = None
    ai_rewrite_model: Optional[str] = None
    ai_rewrite_prompt: Optional[str] = None
    ai_prompt_template_id: Optional[int] = None
    ai_prompt_mode: Optional[Literal["fixed", "auto", "routed"]] = None
    ai_rewrite_max_chars: Optional[int] = None
    ai_rewrite_ratio: Optional[int] = None
    ai_rewrite_failure_mode: Optional[str] = None
    use_random_head: Optional[bool] = None
    use_random_body: Optional[bool] = None
    use_random_footer: Optional[bool] = None
    footer_leading_blank_line: Optional[bool] = None
    selected_head_template_group_id: Optional[int] = None
    selected_body_template_group_id: Optional[int] = None
    selected_footer_template_group_id: Optional[int] = None
    selected_filter_template_group_id: Optional[int] = None
    selected_link_template_group_id: Optional[int] = None
    selected_contact_template_group_id: Optional[int] = None
    selected_head_template_id: Optional[int] = None
    selected_body_template_id: Optional[int] = None
    selected_footer_template_id: Optional[int] = None
    album_wait_seconds: Optional[int] = None


class ContentTemplateCreate(BaseModel):
    name: str = ""
    type: str
    content: str = ""
    parent_id: Optional[int] = None
    enabled: bool = True
    weight: int = 1


class ContentTemplateUpdate(BaseModel):
    name: Optional[str] = None
    type: Optional[str] = None
    content: Optional[str] = None
    parent_id: Optional[int] = None
    enabled: Optional[bool] = None
    weight: Optional[int] = None


class ContentTemplateRuleItem(BaseModel):
    id: Optional[int] = None
    name: str = ""
    content: str = ""
    enabled: bool = True
    weight: int = 1


class ContentTemplateRuleCreate(BaseModel):
    name: str = ""
    type: str
    enabled: bool = True
    items: List[ContentTemplateRuleItem] = []


class ContentTemplateRuleUpdate(BaseModel):
    name: Optional[str] = None
    type: Optional[str] = None
    enabled: Optional[bool] = None
    items: Optional[List[ContentTemplateRuleItem]] = None


class PhraseMedia(BaseModel):
    ref: str = Field(pattern=r"^[0-9a-f]{64}$")
    name: str = Field(min_length=1, max_length=180, pattern=r"^[^/\\:\x00-\x1f]+$")
    mime: str = Field(max_length=160, pattern=r"^[\w.+-]+/[\w.+-]+$")


class GreetingMessage(BaseModel):
    text: str = Field(default="", max_length=4096)
    media: Optional[PhraseMedia] = None


class AccountCreate(BaseModel):
    name: str
    username: str = ""
    proxy: str = ""
    remark: str = ""
    is_default: bool = False
    greeting_enabled: bool = False
    greeting_message: str = ""
    greeting_messages: Optional[List[GreetingMessage]] = Field(default=None, max_length=10)
    away_enabled: bool = False
    away_message: str = ""
    away_is_html: bool = False
    business_start_time: str = "09:00"
    business_end_time: str = "18:00"
    away_repeat_hours: int = 12


class AccountUpdate(BaseModel):
    name: str
    username: str = ""
    proxy: Optional[str] = None
    clear_proxy: bool = False
    enabled: bool = True
    remark: str = ""
    is_default: Optional[bool] = None
    greeting_enabled: bool = False
    greeting_message: str = ""
    greeting_messages: Optional[List[GreetingMessage]] = Field(default=None, max_length=10)
    away_enabled: bool = False
    away_message: str = ""
    away_is_html: bool = False
    business_start_time: str = "09:00"
    business_end_time: str = "18:00"
    away_repeat_hours: int = 12


class NotificationSettingUpdate(BaseModel):
    filters: Optional[NotificationFilters] = None
    title_template: Optional[str] = None
    body_template: Optional[str] = None
    provider: Literal["ntfy", "bark"] = "ntfy"
    bark_key: Optional[str] = None
    bark_sound: Optional[str] = None
    bark_encryption_key: Optional[str] = None
    ntfy_url: str = ""
    enabled: bool = False


class AccountLoginStart(BaseModel):
    phone: str
    name: str = ""
    proxy: str = ""
    remark: str = ""
    account_id: Optional[int] = None


class AccountLoginVerify(BaseModel):
    login_id: str
    code: str
    password: str = ""


class AccountPrivateMessageCreate(BaseModel):
    text: str = Field(..., max_length=4000)
    format: Literal["text", "html"] = "text"
    media: PhraseMedia | Annotated[List[PhraseMedia], Field(min_length=1, max_length=MAX_PHRASE_MEDIA)] | None = None


class InboxPreferencesUpdate(BaseModel):
    phrases: List[Annotated[str, Field(max_length=4000)] | AccountPrivateMessageCreate] = Field(..., max_length=50)
    prompt: Optional[str] = Field(default=None, max_length=8000)


class CloneTaskCreate(CloneContentOptions):
    name: str
    source_channel: str
    target_channels: str = "[]"
    account_id: Optional[int] = None
    bot_id: Optional[int] = None

    clone_limit: int = Field(default=100, ge=0, le=2147483647, strict=True)
    filter_dates_holidays: bool = False
    start_message_url: str = ""
    end_message_url: str = ""
    single_delay: int = 3
    album_delay: int = 8
    target_delay: int = 2

    enabled: bool = True
    enable_listener: bool = False


class CloneTaskUpdate(BaseModel):
    name: Optional[str] = None
    source_channel: Optional[str] = None
    target_channels: Optional[str] = None
    account_id: Optional[int] = None
    bot_id: Optional[int] = None

    clone_limit: Optional[int] = Field(default=None, ge=0, le=2147483647, strict=True)
    filter_dates_holidays: bool = False
    start_message_url: Optional[str] = None
    end_message_url: Optional[str] = None
    single_delay: Optional[int] = None
    album_delay: Optional[int] = None
    target_delay: Optional[int] = None

    blocked_keywords: Optional[str] = None
    replace_words: Optional[str] = None
    footer: Optional[str] = None

    remove_contact_lines: Optional[bool] = None
    filter_qr_code: Optional[bool] = None
    filter_chat_screenshot: bool = False
    video_watermark: Optional[WatermarkSettings] = None
    ai_rewrite_enabled: Optional[bool] = None
    ai_rewrite_provider: Optional[str] = None
    ai_rewrite_model: Optional[str] = None
    ai_rewrite_prompt: Optional[str] = None
    ai_prompt_template_id: Optional[int] = None
    ai_prompt_mode: Optional[Literal["fixed", "auto", "routed"]] = None
    ai_rewrite_max_chars: Optional[int] = None
    ai_rewrite_ratio: Optional[int] = None
    ai_rewrite_failure_mode: Optional[str] = None
    enable_listener: Optional[bool] = None

    use_random_head: Optional[bool] = None
    use_random_body: Optional[bool] = None
    use_random_footer: Optional[bool] = None
    footer_leading_blank_line: Optional[bool] = None
    selected_head_template_group_id: Optional[int] = None
    selected_body_template_group_id: Optional[int] = None
    selected_footer_template_group_id: Optional[int] = None
    selected_filter_template_group_id: Optional[int] = None
    selected_link_template_group_id: Optional[int] = None
    selected_contact_template_group_id: Optional[int] = None
    selected_head_template_id: Optional[int] = None
    selected_body_template_id: Optional[int] = None
    selected_footer_template_id: Optional[int] = None

    enabled: Optional[bool] = None
    status: Optional[str] = None
    last_message_id: Optional[int] = None


class SupportQuickReplyCreate(BaseModel):
    title: str
    content: str
    sort: int = 0
    enabled: bool = True


class SupportQuickReplyUpdate(BaseModel):
    title: Optional[str] = None
    content: Optional[str] = None
    sort: Optional[int] = None
    enabled: Optional[bool] = None


class SupportSettingsUpdate(BaseModel):
    support_bot_id: Optional[str] = None
    support_bot_token: Optional[str] = None
    support_polling_enabled: Optional[str] = None
    support_group_chat_id: Optional[str] = None
    support_backend_base_url: Optional[str] = None
    welcome_message: Optional[str] = None
    off_hours_message: Optional[str] = None
    business_hours_enabled: Optional[str] = None
    business_start_hour: Optional[str] = None
    business_end_hour: Optional[str] = None


class SupportBotCreate(BaseModel):
    name: str = "客服 Bot"
    bot_id: Optional[int] = None
    bot_token: str = ""
    price: str = ""
    support_group_chat_id: str = ""
    polling_enabled: bool = False
    welcome_message: str = ""
    welcome_text_type: str = "plain"
    welcome_media_type: str = "text"
    welcome_media_file_id: str = ""
    off_hours_message: str = ""
    off_hours_is_html: bool = False
    business_hours_enabled: bool = False
    business_start_hour: int = 9
    business_end_hour: int = 22
    backend_base_url: str = ""
    status: str = "enabled"


class SupportBotUpdate(BaseModel):
    name: Optional[str] = None
    bot_id: Optional[int] = None
    bot_token: Optional[str] = None
    price: Optional[str] = None
    support_group_chat_id: Optional[str] = None
    polling_enabled: Optional[bool] = None
    welcome_message: Optional[str] = None
    welcome_text_type: Optional[str] = None
    welcome_media_type: Optional[str] = None
    welcome_media_file_id: Optional[str] = None
    off_hours_is_html: Optional[bool] = None
    off_hours_message: Optional[str] = None
    business_hours_enabled: Optional[bool] = None
    business_start_hour: Optional[int] = None
    business_end_hour: Optional[int] = None
    backend_base_url: Optional[str] = None
    status: Optional[str] = None


class SupportTagCreate(BaseModel):
    name: str
    color: str = ""


class SupportCustomerTagsUpdate(BaseModel):
    tag_ids: List[int] = []


class BotCreate(BaseModel):
    name: str
    token: str
    enabled: bool = True
    remark: str = ""


class BotUpdate(BaseModel):
    name: Optional[str] = None
    token: Optional[str] = None
    enabled: Optional[bool] = None
    remark: Optional[str] = None
    last_error: Optional[str] = None


class BotProfileUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    short_description: Optional[str] = None


class BotCommandInput(BaseModel):
    command: str
    description: str


class BotCommandsUpdate(BaseModel):
    commands: List[BotCommandInput] = Field(default_factory=list)


class BotPrivacyPolicyUpdate(BaseModel):
    url: str = ""


class BotBindingCreate(BaseModel):
    target_channel: str
    bot_id: int
    enabled: bool = True
    remark: str = ""


class BotBindingUpdate(BaseModel):
    target_channel: Optional[str] = None
    bot_id: Optional[int] = None
    enabled: Optional[bool] = None
    remark: Optional[str] = None


class SendSettingsUpdate(BaseModel):
    global_send_delay: Optional[int] = None
    send_retry_count: Optional[int] = None
    send_retry_delay: Optional[int] = None


class AiProviderUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    id: str | None = Field(default=None, max_length=64)
    kind: Literal["grok", "deepseek", "openai", "compatible"] | None = None
    name: str | None = Field(default=None, max_length=60)
    base_url: str | None = Field(default=None, max_length=1024)
    model: str | None = Field(default=None, max_length=120)
    api_key: str | None = Field(default=None, repr=False, max_length=4096)
    clear_api_key: bool = False
    make_default: bool = False
    rewrite_prompt: str | None = Field(default=None, max_length=8000)
    douyin_prompt: str | None = Field(default=None, max_length=8000)
    inbox_prompt: str | None = Field(default=None, max_length=8000)


class AiSettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    profile: AiProviderUpdate | None = None
    remove_provider: str | None = Field(default=None, max_length=64)
    default_provider: str | None = Field(default=None, max_length=64)
    grok_api_key: Optional[str] = Field(default=None, repr=False)
    deepseek_api_key: Optional[str] = Field(default=None, repr=False)
    clear_grok_api_key: bool = False
    clear_deepseek_api_key: bool = False
    grok_model: Optional[str] = None
    deepseek_model: Optional[str] = None
    default_rewrite_prompt: Optional[str] = None


class AiCommonRulesUpdate(BaseModel):
    content: str = Field(min_length=1, max_length=20000)


class AiPromptCreate(BaseModel):
    content_type: Literal["", "product", "promotion", "notice", "tutorial", "story", "general"] = ""
    name: str
    content: str
    is_default: bool = False
    enabled: bool = True


class AiPromptUpdate(BaseModel):
    content_type: Optional[Literal["", "product", "promotion", "notice", "tutorial", "story", "general"]] = None
    name: Optional[str] = None
    content: Optional[str] = None
    is_default: Optional[bool] = None
    enabled: Optional[bool] = None


class AiRewritePreview(BaseModel):
    prompt_mode: Literal["auto", "routed"] = "auto"
    text: str = Field(min_length=1, max_length=16000)
    provider: str = Field(default="grok", min_length=1, max_length=64, pattern=r"^(grok|deepseek|openai|ai_[0-9a-f]{16})$")
    max_chars: int = Field(default=800, ge=100, le=4000)
    rewrite_ratio: int = Field(default=70, ge=0, le=100)


class BotSendTestRequest(BaseModel):
    chat_id: str
    text: str = "Bot 测试发送"


class MyChannelCreate(BaseModel):
    title: str = ""
    username: str = ""
    chat_id: str = ""
    channel_type: str = ""
    group_name: str = ""
    tags: str = "[]"
    bot_id: Optional[int] = None
    status: str = "enabled"
    delivery_status: str = ""
    collection_status: str = ""
    is_default: bool = False
    remark: str = ""


class MyChannelUpdate(BaseModel):
    title: Optional[str] = None
    username: Optional[str] = None
    chat_id: Optional[str] = None
    channel_type: Optional[str] = None
    group_name: Optional[str] = None
    tags: Optional[str] = None
    bot_id: Optional[int] = None
    status: Optional[str] = None
    delivery_status: Optional[str] = None
    collection_status: Optional[str] = None
    is_default: Optional[bool] = None
    remark: Optional[str] = None


class SearchBotCreate(BaseModel):
    name: str
    username: str
    group_name: str = ""
    account_id: Optional[int] = None
    monthly_active_users: Optional[int] = None
    status: str = "enabled"
    submit_template: str = "{{channel_link}}"
    remark: str = ""


class SearchBotUpdate(BaseModel):
    name: Optional[str] = None
    username: Optional[str] = None
    group_name: Optional[str] = None
    account_id: Optional[int] = None
    monthly_active_users: Optional[int] = None
    status: Optional[str] = None
    submit_template: Optional[str] = None
    remark: Optional[str] = None


class SearchBotSubmissionCreate(BaseModel):
    search_bot_id: int
    my_channel_id: int
    account_id: Optional[int] = None
    manual_account_id: str = ""
    submission_mode: str = "queue"
    review_status: str = "pending"
    collection_status: str = "unknown"
    block_status: str = "normal"
    is_current: bool = False
    admin_rights: Optional[dict] = None


class SearchBotSubmissionBatchCreate(BaseModel):
    items: List[SearchBotSubmissionCreate] = []


class SearchBotSubmissionUpdate(BaseModel):
    review_status: Optional[str] = None
    collection_status: Optional[str] = None
    block_status: Optional[str] = None
    is_current: Optional[bool] = None


class SearchBotSubmissionPermissionUpdate(BaseModel):
    account_id: Optional[int] = None
    admin_rights: Optional[dict] = None


class CloneChannelCreate(BaseModel):
    title: str = ""
    channel_link: str
    group_name: str = ""
    channel_type: str = ""
    remark: str = ""


class CloneChannelUpdate(BaseModel):
    title: Optional[str] = None
    channel_link: Optional[str] = None
    group_name: Optional[str] = None
    channel_type: Optional[str] = None
    remark: Optional[str] = None


class BulkReplacePreviewRequest(BaseModel):
    channel_ids: List[int] = []
    old_text: str
    new_text: str = ""
    action_type: str = "replace"
    message_type: str = "all"
    date_range: Optional[List[str]] = None
    limit: int = 500
    source_type: str = "all"


class BulkReplaceExecuteRequest(BaseModel):
    records: List[dict] = []
    old_text: str
    new_text: str = ""
    action_type: str = "replace"
    channel_ids: List[int] = []
    message_type: str = "all"
    source_type: str = "all"
    dry_run: bool = False


class ListenerCatchupCheck(BaseModel):
    scan_cursor: str = Field(default="", max_length=128)


class ListenerCatchupRequest(ListenerCatchupCheck):
    plan_id: Optional[str] = Field(default=None, min_length=64, max_length=64)
    force: bool = True
    limit: int = Field(default=500, ge=1, le=500, strict=True)
    background: bool = False
    interval_seconds: int = Field(default=60, ge=1, le=86400, strict=True)


class ListenerSourceSubscriptionCheckRequest(BaseModel):
    account_id: int
    source_channels: List[str] = []

def clone_task_to_dict(task):
    return {
        "id": task.id,
        "owner_user_id": getattr(task, "owner_user_id", None),
        "name": task.name,
        "source_channel": task.source_channel,
        "target_channels": task.target_channels,
        "account_id": task.account_id,
        "bot_id": getattr(task, "bot_id", None),
        "status": task.status,
        "last_message_id": task.last_message_id,
        "clone_limit": effective_clone_limit(task),
        "clone_delivered_count": getattr(task, "clone_delivered_count", 0) or 0,
        "filter_dates_holidays": bool(getattr(task, "filter_dates_holidays", False)),
        "start_message_url": getattr(task, "start_message_url", "") or "",
        "end_message_url": getattr(task, "end_message_url", "") or "",
        "single_delay": task.single_delay,
        "album_delay": task.album_delay,
        "target_delay": task.target_delay,
        "blocked_keywords": task.blocked_keywords,
        "replace_words": task.replace_words,
        "footer": task.footer,
        "remove_contact_lines": getattr(task, "remove_contact_lines", True),
        "filter_qr_code": getattr(task, "filter_qr_code", True),
        "filter_chat_screenshot": bool(getattr(task, "filter_chat_screenshot", False)),
        "video_watermark": getattr(task, "video_watermark", None),
        "ai_rewrite_enabled": getattr(task, "ai_rewrite_enabled", False),
        "ai_rewrite_provider": getattr(task, "ai_rewrite_provider", "grok") or "grok",
        "ai_rewrite_model": getattr(task, "ai_rewrite_model", "") or "",
        "ai_rewrite_prompt": getattr(task, "ai_rewrite_prompt", "") or "",
        "ai_prompt_template_id": getattr(task, "ai_prompt_template_id", None),
        "ai_prompt_mode": getattr(task, "ai_prompt_mode", "fixed") or "fixed",
        "ai_rewrite_max_chars": getattr(task, "ai_rewrite_max_chars", 800) or 800,
        "ai_rewrite_ratio": getattr(task, "ai_rewrite_ratio", 70),
        "ai_rewrite_failure_mode": getattr(task, "ai_rewrite_failure_mode", "fallback") or "fallback",
        "enable_listener": getattr(task, "enable_listener", False),
        "use_random_head": getattr(task, "use_random_head", False),
        "use_random_body": getattr(task, "use_random_body", False),
        "use_random_footer": getattr(task, "use_random_footer", False),
        "footer_leading_blank_line": (
            getattr(task, "footer_leading_blank_line", True) is not False
        ),
        "selected_head_template_group_id": getattr(task, "selected_head_template_group_id", None),
        "selected_body_template_group_id": getattr(task, "selected_body_template_group_id", None),
        "selected_footer_template_group_id": getattr(task, "selected_footer_template_group_id", None),
        "selected_filter_template_group_id": getattr(task, "selected_filter_template_group_id", None),
        "selected_link_template_group_id": getattr(task, "selected_link_template_group_id", None),
        "selected_contact_template_group_id": getattr(task, "selected_contact_template_group_id", None),
        "selected_head_template_id": getattr(task, "selected_head_template_id", None),
        "selected_body_template_id": getattr(task, "selected_body_template_id", None),
        "selected_footer_template_id": getattr(task, "selected_footer_template_id", None),
        "enabled": task.enabled,
        "worker_running": clone_manager.is_running(task.id),
    }


def content_template_to_dict(template):
    return {
        "id": template.id,
        "parent_id": getattr(template, "parent_id", None),
        "name": template.name,
        "type": template.type,
        "content": template.content,
        "enabled": template.enabled,
        "weight": template.weight,
        "created_at": str(template.created_at) if template.created_at else "",
        "updated_at": str(template.updated_at) if template.updated_at else "",
    }



def content_template_rule_to_dict(rule):
    group = rule.get("group")
    items = rule.get("items") or []

    data = content_template_to_dict(group)
    data["items"] = [
        content_template_to_dict(item)
        for item in items
    ]
    data["item_count"] = len(data["items"])
    return data


def normalize_task_channels(data):
    payload = dict(data)

    if "source_channel" in payload and payload.get("source_channel") is not None:
        payload["source_channel"] = normalize_channel_identifier(payload.get("source_channel"))

    if "target_channels" in payload and payload.get("target_channels") is not None:
        payload["target_channels"] = normalize_channel_list_json(payload.get("target_channels"))

    return payload


def normalize_source_channel_list(value):
    if isinstance(value, list):
        items = value
    else:
        items = [value]

    result = []
    seen = set()
    for item in items:
        channel = normalize_channel_identifier(item)
        key = channel.lower()
        if not channel or key in seen:
            continue
        seen.add(key)
        result.append(channel)
    return result


async def check_listener_source_subscription(account_id: int, source_channel: str):
    source = normalize_channel_identifier(source_channel)

    if not source:
        return {
            "source_channel": source_channel,
            "normalized_source": "",
            "ok": False,
            "joined": False,
            "warning": True,
            "message": "源频道为空，无法检测监听账号是否订阅。",
        }

    client = account_manager.get_client(account_id)
    if not client:
        await account_manager.load_account(account_id)
        client = account_manager.get_client(account_id)

    if not client:
        return {
            "source_channel": source_channel,
            "normalized_source": source,
            "ok": False,
            "joined": False,
            "warning": True,
            "message": f"监听账号未加载，无法检测订阅状态：account_id={account_id}",
        }

    try:
        if hasattr(client, "is_connected") and not client.is_connected():
            await client.connect()

        entity = await client.get_entity(source)
        entity_type = type(entity).__name__

        if isinstance(entity, types.Channel):
            me = await client.get_me()
            try:
                participant = await client(
                    functions.channels.GetParticipantRequest(
                        channel=entity,
                        participant=me,
                    )
                )
                return {
                    "source_channel": source_channel,
                    "normalized_source": source,
                    "ok": True,
                    "joined": True,
                    "warning": False,
                    "entity_type": entity_type,
                    "title": getattr(entity, "title", "") or "",
                    "username": f"@{getattr(entity, 'username', '')}" if getattr(entity, "username", "") else "",
                    "participant_type": type(getattr(participant, "participant", None)).__name__,
                    "message": "监听账号已订阅该源频道，实时监听较稳定。",
                }
            except errors.UserNotParticipantError:
                return {
                    "source_channel": source_channel,
                    "normalized_source": source,
                    "ok": True,
                    "joined": False,
                    "warning": True,
                    "entity_type": entity_type,
                    "title": getattr(entity, "title", "") or "",
                    "username": f"@{getattr(entity, 'username', '')}" if getattr(entity, "username", "") else "",
                    "message": "监听账号未订阅该源频道。公开频道可能能读取历史，但实时监听不稳定，建议先用监听账号加入/订阅该频道。",
                }

        if isinstance(entity, types.Chat):
            left = bool(getattr(entity, "left", False))
            return {
                "source_channel": source_channel,
                "normalized_source": source,
                "ok": True,
                "joined": not left,
                "warning": left,
                "entity_type": entity_type,
                "title": getattr(entity, "title", "") or "",
                "message": (
                    "监听账号已在该群组中。"
                    if not left
                    else "监听账号不在该群组中，实时监听不稳定。"
                ),
            }

        return {
            "source_channel": source_channel,
            "normalized_source": source,
            "ok": True,
            "joined": True,
            "warning": True,
            "entity_type": entity_type,
            "message": "该源不是标准频道/群组，已解析但无法精确检测订阅状态。",
        }

    except Exception as e:
        return {
            "source_channel": source_channel,
            "normalized_source": source,
            "ok": False,
            "joined": False,
            "warning": True,
            "message": f"检测源频道订阅状态失败：{redact_sensitive_text(e)}",
            "error": redact_sensitive_text(repr(e)),
        }


def rule_to_dict(rule):
    return {
        "id": rule.id,
        "source": rule.source,
        "target": rule.target,
        "account_id": getattr(rule, "account_id", 1),
        "enabled": rule.enabled,
        "blocked_keywords": getattr(rule, "keywords", None)
        or getattr(rule, "blocked_keywords", "[]")
        or "[]",
        "replace_words": rule.replace_words,
        "footer": rule.footer,
        "remove_contact_lines": getattr(rule, "remove_contact_lines", True),
        "clone_task_id": getattr(rule, "clone_task_id", None),
        "last_message_id": rule.last_message_id,
    }


def listener_task_to_dict(task):
    return {
        "id": task.id,
        "edit_version": listener_edit_version(task),
        "owner_user_id": getattr(task, "owner_user_id", None),
        "name": task.name,
        "source_channel": task.source_channel,
        "target_channels": task.target_channels,
        "target_count": len(parse_listener_targets(task.target_channels)),
        "account_id": task.account_id,
        "bot_id": getattr(task, "bot_id", None),
        "enabled": task.enabled,
        "status": task.status,
        "blocked_keywords": task.blocked_keywords,
        "listen_required_keywords": getattr(task, "listen_required_keywords", "[]") or "[]",
        "replace_words": task.replace_words,
        "footer": task.footer,
        "remove_contact_lines": task.remove_contact_lines,
        "filter_qr_code": getattr(task, "filter_qr_code", True),
        "filter_chat_screenshot": bool(getattr(task, "filter_chat_screenshot", False)),
        "video_watermark": getattr(task, "video_watermark", None),
        "ai_rewrite_enabled": getattr(task, "ai_rewrite_enabled", False),
        "ai_rewrite_provider": getattr(task, "ai_rewrite_provider", "grok") or "grok",
        "ai_rewrite_model": getattr(task, "ai_rewrite_model", "") or "",
        "ai_rewrite_prompt": getattr(task, "ai_rewrite_prompt", "") or "",
        "ai_prompt_template_id": getattr(task, "ai_prompt_template_id", None),
        "ai_prompt_mode": getattr(task, "ai_prompt_mode", "fixed") or "fixed",
        "ai_rewrite_max_chars": getattr(task, "ai_rewrite_max_chars", 800) or 800,
        "ai_rewrite_ratio": getattr(task, "ai_rewrite_ratio", 70),
        "ai_rewrite_failure_mode": getattr(task, "ai_rewrite_failure_mode", "fallback") or "fallback",
        "use_random_head": getattr(task, "use_random_head", False),
        "use_random_body": getattr(task, "use_random_body", False),
        "use_random_footer": getattr(task, "use_random_footer", False),
        "footer_leading_blank_line": (
            getattr(task, "footer_leading_blank_line", True) is not False
        ),
        "selected_head_template_group_id": getattr(task, "selected_head_template_group_id", None),
        "selected_body_template_group_id": getattr(task, "selected_body_template_group_id", None),
        "selected_footer_template_group_id": getattr(task, "selected_footer_template_group_id", None),
        "selected_filter_template_group_id": getattr(task, "selected_filter_template_group_id", None),
        "selected_link_template_group_id": getattr(task, "selected_link_template_group_id", None),
        "selected_contact_template_group_id": getattr(task, "selected_contact_template_group_id", None),
        "selected_head_template_id": getattr(task, "selected_head_template_id", None),
        "selected_body_template_id": getattr(task, "selected_body_template_id", None),
        "selected_footer_template_id": getattr(task, "selected_footer_template_id", None),
        "album_wait_seconds": task.album_wait_seconds,
        "last_error": redact_sensitive_text(task.last_error),
        "last_received_at": str(task.last_received_at) if getattr(task, "last_received_at", None) else "",
        "clone_task_id": getattr(task, "clone_task_id", None),
        "created_at": str(task.created_at) if task.created_at else "",
        "updated_at": str(task.updated_at) if task.updated_at else "",
    }


def account_to_dict(account):
    phone = getattr(account, "phone", "") or ""
    session_path = getattr(account, "session_path", "") or ""
    proxy = getattr(account, "proxy", "") or ""
    return {
        "id": account.id,
        "name": account.name,
        "username": getattr(account, "username", "") or "",
        # 登录凭证相关信息只写不回显，避免拥有账号模块权限的成员
        # 通过列表接口取得手机号、Session 路径或代理认证信息。
        "phone": "",
        "phone_masked": mask_phone(phone),
        "has_phone": bool(phone),
        "session_path": "",
        "has_session_path": bool(session_path),
        "proxy": "",
        "has_proxy": bool(proxy),
        "enabled": account.enabled,
        "is_default": bool(getattr(account, "is_default", False)),
        "remark": account.remark,
        "greeting_enabled": bool(getattr(account, "greeting_enabled", False)),
        "greeting_message": getattr(account, "greeting_message", "") or "",
        "greeting_messages": account_greetings(account),
        "away_enabled": bool(getattr(account, "away_enabled", False)),
        "away_message": getattr(account, "away_message", "") or "",
        "away_is_html": bool(getattr(account, "away_is_html", False)),
        "business_start_time": getattr(account, "business_start_time", "09:00") or "09:00",
        "business_end_time": getattr(account, "business_end_time", "18:00") or "18:00",
        "away_repeat_hours": int(getattr(account, "away_repeat_hours", 12) or 12),
        "updated_at": str(account.updated_at) if getattr(account, "updated_at", None) else "",
    }

def bot_to_dict(bot):
    return {
        "id": bot.id,
        "name": bot.name,
        "token": mask_secret(bot.token),
        "has_token": bool(bot.token),
        "username": getattr(bot, "username", "") or "",
        "bot_link": getattr(bot, "bot_link", "") or "",
        "enabled": bot.enabled,
        "remark": bot.remark,
        "last_error": redact_sensitive_text(bot.last_error),
        "created_at": str(bot.created_at) if bot.created_at else "",
        "updated_at": str(bot.updated_at) if bot.updated_at else "",
    }


def mask_secret(value):
    text = str(value or "")

    if not text:
        return ""
    return "******"


def support_settings_for_api(settings):
    """Return legacy support settings without exposing the stored Bot Token."""
    result = dict(settings or {})
    token = str(result.pop("support_bot_token", "") or "").strip()
    result["support_bot_token"] = ""
    result["support_bot_token_masked"] = "******" if token else ""
    result["has_support_bot_token"] = bool(token)
    return result


async def refresh_bot_profile(bot):
    try:
        result = await bot_get_me(bot.token)
        profile = result.get("result") or {}
        username = profile.get("username") or ""
        update_bot(bot.id, {
            "username": username,
            "bot_link": f"https://t.me/{username}" if username else "",
            "last_error": "",
        })
        refreshed = get_bot(bot.id)
        return refreshed or bot
    except Exception:
        return bot


def get_profile_bot_or_404(bot_id: int):
    bot = get_bot(bot_id)

    if not bot:
        raise HTTPException(status_code=404, detail="Bot 不存在")

    if not (getattr(bot, "token", "") or "").strip():
        raise HTTPException(status_code=400, detail="Bot Token 为空")

    return bot


def visible_account_clients():
    """Return only Telegram clients owned by the active tenant."""
    visible_account_ids = {
        int(account.id)
        for account in get_all_accounts()
        if getattr(account, "id", None) is not None
    }
    return {
        int(account_id): client
        for account_id, client in account_manager.clients.items()
        if int(account_id) in visible_account_ids
    }


def require_visible_account(account_id: int):
    db = user_store.SessionLocal()
    try:
        account = db.query(Account).filter_by(
            id=int(account_id), owner_user_id=current_tenant_user_id(),
        ).first()
        if not account:
            raise HTTPException(status_code=404, detail="Telegram account not found")
        return account
    finally:
        db.close()


def safe_bot_profile_error(error: Exception, token: str) -> str:
    message = redact_sensitive_text(error)
    token = (token or "").strip()

    if token:
        message = message.replace(token, "<hidden>")

    return message[:1000] or "Telegram Bot API 请求失败"


BOT_TOKEN_INVALID_DETAIL = (
    "Bot Token 无效或已被 BotFather 撤销，请从 BotFather 获取当前有效 Token 后重试。"
)
BOT_API_NETWORK_DETAIL = (
    "暂时无法连接 Telegram Bot API，请检查服务器网络或代理后重试。"
)


def bot_api_error_code(error: Exception):
    code = getattr(error, "error_code", None)
    try:
        if code is not None:
            return int(code)
    except (TypeError, ValueError):
        pass

    message = str(error or "")
    match = re.search(r"error_code[^0-9]{0,8}(\d{3})", message, re.IGNORECASE)
    if match:
        return int(match.group(1))
    if "unauthorized" in message.lower() or re.search(r"\b401\b", message):
        return 401
    return None


def friendly_bot_api_error(error: Exception, token: str) -> str:
    """Return an actionable, credential-safe Bot API error for UI and storage."""
    if bot_api_error_code(error) == 401:
        return BOT_TOKEN_INVALID_DETAIL
    if isinstance(error, BotApiNetworkError):
        return BOT_API_NETWORK_DETAIL
    return safe_bot_profile_error(error, token)


def bot_token_validation_http_error(error: Exception, token: str) -> HTTPException:
    code = bot_api_error_code(error)
    detail = friendly_bot_api_error(error, token)
    if isinstance(error, BotApiNetworkError) or code == 429 or (code or 0) >= 500:
        return HTTPException(status_code=502, detail=detail)
    if isinstance(error, BotApiError) or code is not None:
        return HTTPException(status_code=422, detail=detail)
    return HTTPException(status_code=502, detail=detail)


async def validate_bot_token(token: str) -> dict:
    normalized_token = str(token or "").strip()
    if not normalized_token or is_masked_secret(normalized_token):
        raise HTTPException(status_code=422, detail="请填写真实的 Bot Token")

    try:
        result = await bot_get_me(normalized_token)
    except Exception as exc:
        raise bot_token_validation_http_error(exc, normalized_token) from exc

    profile = result.get("result") or {}
    username = str(profile.get("username") or "").strip().lstrip("@")
    return {
        "username": username,
        "bot_link": f"https://t.me/{username}" if username else "",
        "last_error": "",
    }


def validate_bot_profile_update(data: BotProfileUpdate):
    update_data = (
        data.model_dump(exclude_unset=True)
        if hasattr(data, "model_dump")
        else data.dict(exclude_unset=True)
    )
    limits = {
        "name": 64,
        "description": 512,
        "short_description": 120,
    }

    for field_name, value in update_data.items():
        if value is None:
            raise HTTPException(
                status_code=422,
                detail=f"{field_name} 必须是字符串",
            )

        if len(value) > limits[field_name]:
            raise HTTPException(
                status_code=422,
                detail=f"{field_name} 不能超过 {limits[field_name]} 个字符",
            )

    return update_data


def validate_bot_commands(data: BotCommandsUpdate):
    raw_commands = data.commands or []

    if len(raw_commands) > 100:
        raise HTTPException(status_code=422, detail="Bot 命令最多允许 100 条")

    commands = []
    seen = set()
    for index, item in enumerate(raw_commands, start=1):
        raw = (
            item.model_dump()
            if hasattr(item, "model_dump")
            else item.dict()
            if hasattr(item, "dict")
            else dict(item)
        )
        command = str(raw.get("command") or "").strip().lstrip("/")
        description = str(raw.get("description") or "").strip()

        if not re.fullmatch(r"[a-z0-9_]{1,32}", command):
            raise HTTPException(
                status_code=422,
                detail=(
                    f"第 {index} 条命令格式无效：仅允许 1-32 位小写英文字母、数字和下划线"
                ),
            )
        if not 1 <= len(description) <= 256:
            raise HTTPException(
                status_code=422,
                detail=f"第 {index} 条命令说明必须为 1-256 个字符",
            )
        if command in seen:
            raise HTTPException(
                status_code=422,
                detail=f"Bot 命令重复：/{command}",
            )

        seen.add(command)
        commands.append({"command": command, "description": description})

    return commands


def validate_privacy_policy_url(url: str) -> str:
    normalized = str(url or "").strip()

    if not normalized:
        return ""
    if len(normalized) > 2048:
        raise HTTPException(status_code=422, detail="隐私政策链接不能超过 2048 个字符")

    parsed = urlparse(normalized)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise HTTPException(
            status_code=422,
            detail="隐私政策必须是完整的 http:// 或 https:// 链接",
        )
    if parsed.username or parsed.password:
        raise HTTPException(
            status_code=422,
            detail="隐私政策链接不能包含用户名或密码",
        )

    return normalized


def bot_profile_capabilities(
    read_available: bool,
    owner_available: bool,
    *,
    read_reason: str = "",
    write_reason: str = "",
):
    direct_capability = {
        "read": True,
        "write": True,
        "remove": True,
        "reason": "",
        "read_reason": "",
    }
    extended_capability = {
        "read": bool(read_available),
        "write": bool(owner_available),
        "remove": bool(owner_available),
        "reason": "" if owner_available else (write_reason or read_reason),
        "read_reason": "" if read_available else read_reason,
    }
    return {
        "profile": dict(direct_capability),
        "profile_photo": dict(direct_capability),
        "commands": dict(direct_capability),
        "description_photo": dict(extended_capability),
        "description_media": dict(extended_capability),
        "privacy_policy": dict(extended_capability),
    }


def apply_profile_role_capabilities(profile: dict, request: Request | None):
    if request is None:
        return profile
    current_user = getattr(request.state, "current_user", None)
    if user_has_feature(current_user, "bots"):
        return profile

    reason = "仅管理员或拥有 Bot 管理权限的用户可以修改 Telegram Bot 公开资料"
    for capability in (profile.get("capabilities") or {}).values():
        if not isinstance(capability, dict):
            continue
        capability["write"] = False
        capability["remove"] = False
        capability["reason"] = reason
    return profile


async def get_enriched_bot_profile(bot, base_profile=None, extended_fields=None):
    """Combine HTTP Bot API fields with owner-only MTProto/BotFather fields."""
    profile = (
        dict(base_profile)
        if base_profile is not None
        else await bot_get_public_profile(bot.token)
    )
    username = profile.get("username") or ""

    try:
        fields = (
            dict(extended_fields)
            if extended_fields is not None
            else await get_botfather_profile_fields(
                visible_account_clients(),
                username,
            )
        )
        owner_available = bool(
            fields.get("owner_available")
            or fields.get("owner_account_id") is not None
        )
        profile.update(fields)
        profile["capabilities"] = bot_profile_capabilities(
            True,
            owner_available,
            write_reason=(
                "已成功读取 Bot，但已加载账号均不是该 Bot 的所有者"
                if not owner_available
                else ""
            ),
        )
    except BotProfileCapabilityError as exc:
        reason = safe_bot_profile_error(exc, bot.token)
        profile.update(
            {
                "has_description_photo": False,
                "has_description_document": False,
                "has_description_media": False,
                "description_media_type": "",
                "privacy_policy_url": "",
                "owner_available": False,
                "owner_account_id": None,
                "capabilities": bot_profile_capabilities(
                    False,
                    False,
                    read_reason=reason,
                    write_reason=reason,
                ),
            }
        )

    return profile


async def get_bot_username_or_error(bot):
    result = await bot_get_me(bot.token)
    username = str((result.get("result") or {}).get("username") or "").strip()
    if not username:
        raise BotProfileCapabilityError("Telegram 未返回 Bot username")
    return username


def bot_profile_response(bot_id: int, profile: dict):
    profile = dict(profile or {})
    profile["photo_url"] = (
        f"/api/bots/{bot_id}/profile/photo"
        if profile.get("has_photo")
        else ""
    )
    profile["about"] = profile.get("short_description") or profile.get("about") or ""
    profile["description_photo_url"] = (
        f"/api/bots/{bot_id}/profile/description-photo"
        if profile.get("has_description_photo")
        else ""
    )
    return {
        "ok": True,
        "profile": profile,
    }


def bot_binding_to_dict(binding):
    return {
        "id": binding.id,
        "target_channel": binding.target_channel,
        "bot_id": binding.bot_id,
        "enabled": binding.enabled,
        "remark": binding.remark,
        "created_at": str(binding.created_at) if binding.created_at else "",
    }


def resolve_default_bot(bot_id=None, target=None):
    if bot_id:
        bot = get_bot(bot_id)
        return bot if bot and bot.enabled else None
    return get_bot_for_target(target) if target else None


def member_permissions(member):
    status = member.get("status") or ""
    is_member = status in {"creator", "administrator", "member"}
    is_admin = status in {"creator", "administrator"}

    return {
        "bot_is_member": is_member,
        "bot_is_admin": is_admin,
        "can_post_messages": bool(
            member.get("can_post_messages")
            or member.get("can_send_messages")
            or status == "creator"
        ),
        "can_edit_messages": bool(member.get("can_edit_messages") or status == "creator"),
        "can_delete_messages": bool(member.get("can_delete_messages") or status == "creator"),
        "can_manage_topics": bool(member.get("can_manage_topics") or status == "creator"),
    }


async def fetch_channel_member_count(bot_token, chat_id):
    try:
        result = await asyncio.to_thread(
            request_post,
            bot_token,
            "getChatMemberCount",
            {"chat_id": chat_id},
            None,
        )
        count = result.get("result")
        return {
            "member_count": int(count) if count is not None else None,
            "can_view_member_count": count is not None,
        }
    except Exception:
        return {
            "member_count": None,
            "can_view_member_count": False,
        }


async def fetch_channel_creator(bot_token, chat_id):
    try:
        result = await asyncio.to_thread(
            request_post,
            bot_token,
            "getChatAdministrators",
            {"chat_id": chat_id},
            None,
        )
        admins = result.get("result") or []
        creator = next(
            (
                admin.get("user") or {}
                for admin in admins
                if admin.get("status") == "creator"
            ),
            None,
        )

        if not creator:
            return {
                "creator_user_id": "",
                "creator_username": "",
                "creator_name": "",
                "can_view_creator": False,
            }

        full_name = " ".join(
            part
            for part in [
                creator.get("first_name") or "",
                creator.get("last_name") or "",
            ]
            if part
        ).strip()
        username = creator.get("username") or ""

        return {
            "creator_user_id": str(creator.get("id") or ""),
            "creator_username": f"@{username}" if username else "",
            "creator_name": full_name,
            "can_view_creator": True,
        }
    except Exception:
        return {
            "creator_user_id": "",
            "creator_username": "",
            "creator_name": "",
            "can_view_creator": False,
        }


async def check_my_channel_permissions(
    channel,
    fill_empty_only=False,
    preserve_disabled_status=True,
):
    from bot.channel_activity import refresh_channel_activity
    await refresh_channel_activity(channel, account_manager)
    fill_empty_only_fields = {
        "title",
        "username",
        "chat_id",
        "channel_type",
        "bot_id",
    } if fill_empty_only else set()

    def save_check_result(data):
        return set_my_channel_check_result(
            channel.id,
            data,
            fill_empty_only_fields=fill_empty_only_fields,
            preserve_disabled_status=preserve_disabled_status,
        )

    with tenant_scope(getattr(channel, "owner_user_id", None) or current_tenant_user_id()):
        bot = resolve_default_bot(
            getattr(channel, "bot_id", None),
            getattr(channel, "chat_id", None) or getattr(channel, "username", None),
        )

    if not bot:
        updated = save_check_result(
            {
                "status": "error",
                "last_error": "请为该频道绑定已启用的分发 Bot",
            },
        )
        return my_channel_to_dict(updated)

    target = channel.chat_id or channel.username

    if not target:
        updated = save_check_result(
            {
                "status": "error",
                "last_error": "频道 username 和 chat_id 为空",
            },
        )
        return my_channel_to_dict(updated)

    try:
        chat_result = await asyncio.to_thread(
            request_post,
            bot.token,
            "getChat",
            {"chat_id": target},
            None,
        )
        chat = chat_result.get("result") or {}
        resolved_chat_id = chat.get("id") or target
        permission_error = ""
        permissions = member_permissions({})
        try:
            bot_info = await bot_get_me(bot.token)
            bot_user_id = (bot_info.get("result") or {}).get("id")
            member_result = await asyncio.to_thread(
                request_post,
                bot.token,
                "getChatMember",
                {
                    "chat_id": resolved_chat_id,
                    "user_id": bot_user_id,
                },
                None,
            )
            permissions = member_permissions(member_result.get("result") or {})
        except Exception as permission_exception:
            permission_error = str(permission_exception)[:1000]

        member_count_info, creator_info = await asyncio.gather(
            fetch_channel_member_count(bot.token, resolved_chat_id),
            fetch_channel_creator(bot.token, resolved_chat_id),
        )
        status = "enabled" if permissions["bot_is_member"] else "error"
        last_error = "" if permissions["bot_is_member"] else (
            permission_error or "Bot 不在频道或群内"
        )

        updated = save_check_result(
            {
                "title": chat.get("title") or channel.title,
                "username": f"@{chat.get('username')}".lower() if chat.get("username") else channel.username,
                "chat_id": str(chat.get("id") or channel.chat_id or ""),
                "channel_type": chat.get("type") or channel.channel_type,
                "bot_id": bot.id,
                "status": status,
                "last_error": last_error,
                **permissions,
                **member_count_info,
                **creator_info,
            },
        )
        return my_channel_to_dict(updated)

    except Exception as e:
        updated = save_check_result(
            {
                "status": "error",
                "last_error": redact_sensitive_text(e)[:1000],
                "bot_id": bot.id,
                "bot_is_member": False,
                "bot_is_admin": False,
                "can_post_messages": False,
                "can_edit_messages": False,
                "can_delete_messages": False,
                "can_manage_topics": False,
                "member_count": None,
                "can_view_member_count": False,
                "creator_user_id": "",
                "creator_username": "",
                "creator_name": "",
                "can_view_creator": False,
            },
        )
        return my_channel_to_dict(updated)


def _parse_client_ip(value):
    candidate = str(value or "").strip().strip('"')
    if not candidate:
        return None
    if candidate.lower().startswith("for="):
        candidate = candidate[4:].strip().strip('"')
    if candidate.startswith("[") and "]" in candidate:
        candidate = candidate[1:candidate.index("]")]
    elif candidate.count(":") == 1 and "." in candidate:
        host, port = candidate.rsplit(":", 1)
        if port.isdigit():
            candidate = host
    candidate = candidate.split("%", 1)[0]
    try:
        return ipaddress.ip_address(candidate)
    except ValueError:
        return None


def _trusted_forwarded_public_ip(request: Request):
    headers = getattr(request, "headers", None)
    if not headers:
        return None
    header_values = (
        headers.get("x-forwarded-for") or "",
        headers.get("x-real-ip") or "",
    )
    for header_value in header_values:
        for candidate in reversed(str(header_value).split(",")):
            parsed = _parse_client_ip(candidate)
            if parsed is not None and parsed.is_global:
                return str(parsed)
    return None


def _auth_client_key(request: Request):
    client = getattr(request, "client", None)
    direct_host = str(getattr(client, "host", "") or "").strip()
    direct_ip = _parse_client_ip(direct_host)

    if direct_ip is not None and (direct_ip.is_loopback or direct_ip.is_private):
        forwarded_ip = _trusted_forwarded_public_ip(request)
        if forwarded_ip:
            return forwarded_ip

    if direct_ip is not None:
        return str(direct_ip)
    return direct_host or "unknown"


def _apply_auth_rate_limit(key, limit, window_seconds):
    try:
        auth_rate_limiter.hit(key, limit, window_seconds)
    except RateLimitExceeded as exc:
        raise HTTPException(
            status_code=429,
            detail=f"请求过于频繁，请在 {exc.retry_after} 秒后重试",
            headers={"Retry-After": str(exc.retry_after)},
        ) from exc


@app.get("/api/auth/captcha")
async def api_auth_captcha(request: Request, response: Response):
    _apply_auth_rate_limit(
        f"captcha:{_auth_client_key(request)}",
        limit=30,
        window_seconds=10 * 60,
    )
    response.headers["Cache-Control"] = "no-store, max-age=0"
    return {
        "ok": True,
        **captcha_manager.create(),
    }


@app.post("/api/auth/register")
async def api_auth_register(payload: RegisterRequest, request: Request):
    try:
        username = validate_username(payload.username)
        password = validate_password(payload.password)
    except (UsernameValidationError, PasswordValidationError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    client_key = _auth_client_key(request)
    _apply_auth_rate_limit(
        f"register-ip:{client_key}",
        limit=5,
        window_seconds=15 * 60,
    )
    _apply_auth_rate_limit(
        f"register-username:{username}",
        limit=5,
        window_seconds=15 * 60,
    )

    try:
        captcha_manager.verify(payload.captcha_id, payload.captcha_code)
    except CaptchaError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    try:
        user = create_registration_user(
            username,
            hash_password(password),
            registration_enabled=USER_REGISTRATION_ENABLED,
            loopback_request=is_loopback_registration_request(request),
        )
    except UsernameAlreadyExists as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    token, expires_at = create_user_session(user.id, AUTH_SESSION_DAYS)
    return {
        "ok": True,
        "token": token,
        "expires_at": expires_at.isoformat(),
        "user": user_to_dict(user),
    }


@app.post("/api/auth/login")
async def api_auth_login(payload: LoginRequest, request: Request):
    username = normalize_username(payload.username)
    client_key = _auth_client_key(request)
    _apply_auth_rate_limit(
        f"login:{client_key}:{username or 'admin'}",
        limit=10,
        window_seconds=10 * 60,
    )

    if not username:
        if not legacy_admin_login_enabled():
            raise HTTPException(
                status_code=403,
                detail="静态管理员登录未启用，请使用数据库账号登录",
            )
        if not secrets.compare_digest(payload.password, ADMIN_PASSWORD):
            raise HTTPException(status_code=401, detail="用户名或密码错误")
        current_user = get_bound_legacy_admin()
        if not current_user:
            raise HTTPException(
                status_code=403,
                detail="静态管理员登录未绑定唯一数据库管理员，请使用数据库账号登录",
            )
        return {
            "ok": True,
            "token": ADMIN_TOKEN,
            "user": current_user,
        }

    user = get_user_by_username(username)
    if not user or user.status != "active":
        raise HTTPException(status_code=401, detail="用户名或密码错误")

    now = datetime.utcnow()
    if user.locked_until and user.locked_until > now:
        remaining = max(int((user.locked_until - now).total_seconds()), 1)
        raise HTTPException(
            status_code=423,
            detail=f"登录失败次数过多，请在 {remaining} 秒后重试",
        )

    if not verify_password(payload.password, user.password_hash):
        record_login_failure(user.id)
        raise HTTPException(status_code=401, detail="用户名或密码错误")

    # Expired members can authenticate for self-service only. Business routes
    # and background tasks still require a current entitlement.
    user = record_login_success(user.id)
    token, expires_at = create_user_session(user.id, AUTH_SESSION_DAYS)
    return {
        "ok": True,
        "token": token,
        "expires_at": expires_at.isoformat(),
        "user": user_to_dict(user),
    }


@app.get("/api/auth/me")
async def api_auth_me(request: Request):
    return {
        "ok": True,
        "user": request.state.current_user,
    }


@app.post("/api/auth/logout")
async def api_auth_logout(request: Request):
    token = getattr(request.state, "auth_token", "")
    if token and not is_legacy_admin_token(token):
        revoke_user_session(token)
    return {"ok": True}


@app.exception_handler(user_store.AccessConflict)
async def access_conflict(request: Request, exc: user_store.AccessConflict):
    return api_auth_error(409, "ACCESS_CONFLICT", str(exc))


@app.get("/api/plan-requests")
def api_my_plan_requests(request: Request):
    user = request.state.current_user
    return {
        "user": user,
        "features": [item["name"] for item in FEATURE_DEFINITIONS if item["key"] in user["feature_keys"]],
        "items": plan_requests.my_requests(user["id"]),
    }


@app.post("/api/plan-requests")
def api_request_paid_plan(payload: PaidPlanApplication, request: Request):
    user_id = request.state.current_user["id"]
    _apply_auth_rate_limit(f"plan:{user_id}", 10, 3600)
    return {"item": plan_requests.create_request(user_id, payload.days)}


@app.post("/api/plan-requests/{request_id}/cancel")
def api_cancel_paid_plan(request_id: int, request: Request):
    return {"item": plan_requests.decide_request(
        request_id, "cancelled", request.state.current_user["id"],
    )}


@app.get("/api/admin/plan-requests")
def api_admin_plan_requests(request: Request):
    require_access_admin(request)
    return {"items": plan_requests.admin_requests()}


@app.post("/api/admin/plan-requests/{request_id}/review")
def api_admin_review_plan(request_id: int, payload: PlanReview, request: Request):
    require_access_admin(request)
    if payload.action == "rejected" and not payload.reason.strip():
        raise HTTPException(status_code=422, detail="请填写拒绝原因")
    item = plan_requests.decide_request(
        request_id, payload.action, request.state.current_user["id"], payload.reason,
    )
    if payload.action == "approved":
        request_reload_handlers()
    return {"item": item}


@app.get("/api/admin/features")
def api_admin_features(request: Request):
    require_access_admin(request)
    return {
        "ok": True,
        "items": [dict(item) for item in FEATURE_DEFINITIONS],
        "plans": [dict(item) for item in PLAN_DEFINITIONS],
    }


@app.get("/api/admin/users")
def api_admin_users(request: Request):
    require_access_admin(request)
    return {
        "ok": True,
        "items": list_users(),
    }


@app.patch("/api/admin/users/{user_id}/access")
def api_admin_update_user_access(
    user_id: int,
    payload: UserAccessUpdate,
    request: Request,
):
    require_access_admin(request)
    updates = (
        payload.model_dump(exclude_unset=True)
        if hasattr(payload, "model_dump")
        else payload.dict(exclude_unset=True)
    )
    expected_revision = updates.pop("expected_revision", None)
    if not updates:
        raise HTTPException(status_code=422, detail="至少需要提交一项权限设置")

    plan_tier = updates.get("plan_tier")
    if "plan_tier" in updates:
        if plan_tier is None:
            raise HTTPException(status_code=422, detail="必须选择免费版或付费版")
        try:
            plan_tier = normalize_plan_tier(plan_tier, strict=True)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    status = updates.get("status")
    if "status" in updates and status not in {"active", "disabled"}:
        raise HTTPException(
            status_code=422,
            detail="账号状态只能是 active 或 disabled",
        )

    access_expires_at_provided = "access_expires_at" in updates
    access_expires_at = normalize_utc_datetime(
        updates.get("access_expires_at")
    )

    advertisement_text_provided = "advertisement_text" in updates
    advertisement_text = updates.get("advertisement_text")
    if advertisement_text_provided and len(str(advertisement_text or "")) > 4000:
        raise HTTPException(status_code=422, detail="广告内容不能超过 4000 个字符")

    advertisement_send_time_provided = "advertisement_send_time" in updates
    advertisement_send_time = updates.get("advertisement_send_time")
    if advertisement_send_time_provided:
        advertisement_send_time = str(advertisement_send_time or "").strip()
        if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", advertisement_send_time):
            raise HTTPException(status_code=422, detail="广告发送时间必须是 HH:MM 格式")

    try:
        user = update_user_access(
            user_id,
            expected_revision=expected_revision,
            plan_tier=plan_tier,
            advertisement_text=advertisement_text,
            advertisement_text_provided=advertisement_text_provided,
            advertisement_is_html=updates.get("advertisement_is_html", False),
            advertisement_send_time=advertisement_send_time,
            advertisement_send_time_provided=advertisement_send_time_provided,
            access_expires_at=access_expires_at,
            access_expires_at_provided=access_expires_at_provided,
            status=status,
        )
    except user_store.AccessConflict:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    if user and {"plan_tier", "access_expires_at", "status"}.intersection(updates):
        # This endpoint is synchronous and normally runs in an AnyIO worker
        # thread. Marshal handler mutation back onto the bot event loop.
        request_reload_handlers()

    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")
    return {
        "ok": True,
        "user": user,
    }


@app.get("/api/status")
def status():
    listener_tasks = get_all_listener_tasks()

    return {
        "status": "running",
        "rules_count": len(listener_tasks),
    }


@app.get("/api/runtime/distribution-health")
async def api_distribution_health(request: Request, response: Response):
    response.headers["Cache-Control"] = "private, no-store"
    return await distribution_health(request.state.current_user, runtime_queue_state, get_live_listener_routes)


@app.get("/api/runtime/listener-handlers")
def api_runtime_listener_handlers(request: Request):
    listener_tasks = get_all_listener_tasks()
    visible = {task.id: task for task in listener_tasks}
    registered_groups = []
    for group in get_registered_listener_snapshot():
        members = [
            visible[task_id] for task_id in group.get("task_ids", ())
            if task_id in visible and visible[task_id].account_id == group.get("account_id")
            and visible[task_id].source_channel == group.get("source")
        ]
        if members:
            registered_groups.append({
                "account_id": group["account_id"], "source": group["source"],
                "task_ids": [task.id for task in members],
                "targets": list(dict.fromkeys(
                    target for task in members for target in parse_listener_targets(task.target_channels)
                )),
            })
    registered_task_ids = {
        task_id
        for group in registered_groups
        for task_id in group.get("task_ids", [])
    }

    client_states = {}
    for account_id, client in visible_account_clients().items():
        connected = None
        try:
            if hasattr(client, "is_connected"):
                connected = bool(client.is_connected())
        except Exception:
            connected = None

        client_states[int(account_id)] = {
            "loaded": True,
            "connected": connected,
        }

    tasks = []
    for task in listener_tasks:
        account_id = getattr(task, "account_id", None)
        client_state = client_states.get(int(account_id or 0), {
            "loaded": False,
            "connected": False,
        })
        targets = parse_listener_targets(task.target_channels)

        tasks.append({
            "id": task.id,
            "name": task.name,
            "enabled": bool(task.enabled),
            "status": task.status,
            "source_channel": task.source_channel,
            "target_channels": targets,
            "account_id": account_id,
            "client_loaded": client_state.get("loaded", False),
            "client_connected": client_state.get("connected"),
            "registered": task.id in registered_task_ids,
            "last_received_at": str(task.last_received_at) if getattr(task, "last_received_at", None) else "",
            "last_error": redact_sensitive_text(task.last_error),
        })

    return {
        "registered_groups": registered_groups,
        "registered_count": len(registered_groups),
        "client_states": client_states,
        "tasks": tasks,
    }


@app.get("/api/runtime/operations")
def api_operations(request: Request):
    user = request.state.current_user
    with user_store.SessionLocal() as db:
        return operations_snapshot(
            db, user, account_manager.clients, get_registered_listener_snapshot(),
            set(clone_manager.snapshot().get("running_task_ids", [])),
        )


class DeliveryCheck(BaseModel):
    target: str
    bot_id: int


async def check_task_delivery(kind, task, data, request):
    from db.channel_overview import disabled_target_keys

    require_task_owner(task, request)
    targets = {channel_identifier_key(t): t for t in normalize_channel_list(task.target_channels)}
    key = channel_identifier_key(data.target)
    if key not in targets or key in disabled_target_keys(kind, task):
        raise HTTPException(status_code=409, detail="目标已变更或已停用，请刷新待办")
    target = targets[key]
    with tenant_scope(task.owner_user_id):
        bot = resolve_default_bot(task.bot_id, target)
    if not bot or bot.id != data.bot_id:
        raise HTTPException(status_code=409, detail="分发 Bot 已变更或已停用，请刷新待办")

    # A task override must never overwrite the channel's own binding or its permission snapshot.
    try:
        identity = (await bot_get_me(bot.token))["result"]["id"]
        chat = (await asyncio.to_thread(request_post, bot.token, "getChat", {"chat_id": target}))["result"]
        member = (await asyncio.to_thread(request_post, bot.token, "getChatMember", {
            "chat_id": chat["id"], "user_id": identity,
        }))["result"]
    except Exception as exc:
        raise HTTPException(status_code=502, detail="Telegram 核验失败，请检查 Bot 和频道后重试") from exc
    rights = member_permissions(member)
    if not rights["bot_is_member"]:
        return {"ok": False, "message": "Bot 不在频道或群内"}
    if chat.get("type") != "channel":
        return {"ok": None, "message": "Bot 在群内，群发言权限需另行确认"}
    if not rights["can_post_messages"]:
        return {"ok": False, "message": "Bot 无发帖权限"}
    return {"ok": True, "message": "Bot 可发帖"}


@app.post("/api/listener-tasks/{task_id}/check-delivery")
async def api_check_listener_delivery(task_id: int, data: DeliveryCheck, request: Request):
    return await check_task_delivery("listener", get_listener_task(task_id), data, request)


@app.post("/api/clone-tasks/{task_id}/check-delivery")
async def api_check_clone_delivery(task_id: int, data: DeliveryCheck, request: Request):
    return await check_task_delivery("clone", get_clone_task(task_id), data, request)


@app.get("/api/runtime/dashboard")
def api_runtime_dashboard(request: Request, summary: bool = False):
    if summary:
        features = {key for key in ("accounts", "listener_tasks", "clone_tasks")
                    if user_has_feature(request.state.current_user, key)}
        with user_store.SessionLocal() as db:
            return dashboard_summary(
                db, features, account_manager.clients,
                get_registered_listener_snapshot() if "listener_tasks" in features else [],
                set(clone_manager.snapshot()["running_task_ids"]) if "clone_tasks" in features else set(),
            )

    # Preserve the existing contract for clients that still use the queue view.
    queue_snapshot = runtime_queue_state.snapshot()
    listener_tasks = get_all_listener_tasks()
    clone_snapshot = clone_manager.snapshot()
    loaded_account_ids = sorted(visible_account_clients().keys())

    enabled_listener_count = len([
        task for task in listener_tasks
        if getattr(task, "enabled", False)
    ])
    runtime_states = listener_states(listener_tasks, get_registered_listener_snapshot(), visible_account_clients())
    active_count = sum(row["runtime_status"] in {"running", "waiting"} for row in runtime_states.values())

    current_user = getattr(request.state, "current_user", None)
    admin_view = is_admin_user(current_user)
    visible_clone_task_ids = {int(task.id) for task in get_all_clone_tasks()}
    visible_running_clone_ids = [
        int(task_id)
        for task_id in clone_snapshot.get("running_task_ids", [])
        if int(task_id) in visible_clone_task_ids
    ]
    raw_queue_stats = queue_snapshot.get("stats", {})
    queue_stats = raw_queue_stats if admin_view else {
        key: 0 for key in raw_queue_stats
    }
    stats = {
        **queue_stats,
        "clone_running_count": len(visible_running_clone_ids),
        "listener_enabled_count": enabled_listener_count,
        "listener_active_count": active_count,
        "listener_abnormal_count": enabled_listener_count - active_count,
        "loaded_account_count": len(loaded_account_ids),
    }

    public_queue = queue_snapshot if admin_view else {
        "current": None,
        "waiting": [],
        "recent": [],
        "stats": queue_stats,
    }
    public_clone_workers = {
        "running_task_ids": visible_running_clone_ids,
        "total_running": len(visible_running_clone_ids),
    }

    return {
        "queue": redact_sensitive_data(public_queue),
        "clone_workers": public_clone_workers,
        "listener": {
            "enabled_count": enabled_listener_count,
            "total_count": len(listener_tasks),
        },
        "accounts": {
            "loaded_count": len(loaded_account_ids),
            "loaded_ids": loaded_account_ids if admin_view else [],
        },
        "stats": stats,
    }


def channel_task_snapshot(request, channel_ids, *, compact=False):
    user = getattr(request.state, "current_user", None)
    permissions = {
        "include_listener": user_has_feature(user, "listener_tasks"),
        "include_clone": user_has_feature(user, "clone_tasks"),
    }
    activity = channel_task_activity(
        channel_ids, **permissions, use_runtime_view=compact,
        registrations=get_registered_listener_snapshot() if permissions["include_listener"] else [],
        client_for_account=account_manager.get_client,
        workers=set(clone_manager.snapshot()["running_task_ids"]) if permissions["include_clone"] else set(),
    )
    return permissions, activity


@app.get("/api/my-channels/options")
def api_channel_options(bot_id: Optional[int] = None):
    return {"items": list_channel_options(bot_id)}


@app.get("/api/my-channels")
def api_get_my_channels(
    request: Request,
    keyword: str = "",
    status: str = "",
    group_name: str = "",
    collection_status: str = "",
    bot_id: Optional[int] = None,
    managed_account_id: Optional[int] = None,
    managed_role: Literal["", "creator", "administrator"] = "",
):
    channels = list_my_channels(
        keyword=keyword,
        status=status,
        group_name=group_name,
        bot_id=bot_id,
    )
    collections = get_channel_collections([channel.id for channel in channels])
    expected_collection_status = {
        "collected": "已收录",
        "reviewing": "审核中",
        "not_collected": "未收录",
        "已收录": "已收录",
        "审核中": "审核中",
        "未收录": "未收录",
    }.get(collection_status, "")
    if expected_collection_status:
        channels = [
            channel
            for channel in channels
            if collections[channel.id]["collection_status"] == expected_collection_status
        ]
    from db.crud_managed_channels import enrich_channels
    bots = channel_bots(channels)
    items = enrich_channels(channels, [
        {**my_channel_to_dict(channel, bots=bots), **collections[channel.id]}
        for channel in channels
    ], account_id=managed_account_id, role=managed_role, account_manager=account_manager)
    add_channel_task_counts(request, items)
    return {"items": items}


def add_channel_task_counts(request, items, *, compact=False):
    permissions, activity = channel_task_snapshot(request, [item["id"] for item in items], compact=compact)
    for item in items:
        item["running_task_count"] = (
            sum(state["is_running"] for state in activity.get(item["id"], {}).values())
            if any(permissions.values()) else None
        )


@app.get("/api/my-channels/page")
def api_channel_page(request: Request, filters: Annotated[ChannelPageQuery, Query()]):
    result = channel_page(filters, account_manager)
    add_channel_task_counts(request, result["items"], compact=filters.compact)
    return result


class ManagedChannelImport(BaseModel):
    chat_ids: List[str] = Field(min_length=1, max_length=200)


@app.get("/api/my-channels/managed/discovery")
def api_managed_channel_discovery():
    from db.crud_managed_channels import discovery_data
    return discovery_data(account_manager)


@app.post("/api/my-channels/managed/sync/{account_id}")
async def api_sync_managed_channels(account_id: int):
    from bot.managed_channels import sync_account
    try:
        return await sync_account(account_id, account_manager)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@app.post("/api/my-channels/managed/import")
def api_import_managed_channels(data: ManagedChannelImport):
    from db.crud_managed_channels import import_channels
    try:
        return import_channels(data.chat_ids, account_manager)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/search-bots")
def api_get_search_bots(keyword: str = "", group_name: str = "", status: str = ""):
    return {
        "items": list_search_bots(keyword=keyword, group_name=group_name, status=status),
    }


@app.post("/api/search-bots")
def api_create_search_bot(data: SearchBotCreate):
    try:
        return create_search_bot(data.dict())
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.put("/api/search-bots/{bot_id}")
def api_update_search_bot(bot_id: int, data: SearchBotUpdate):
    try:
        item = update_search_bot(bot_id, data.dict(exclude_unset=True))
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not item:
        raise HTTPException(status_code=404, detail="搜索机器人不存在")
    return item


@app.delete("/api/search-bots/{bot_id}")
def api_delete_search_bot(bot_id: int):
    try:
        ok = delete_search_bot(bot_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not ok:
        raise HTTPException(status_code=404, detail="搜索机器人不存在")
    return {"ok": True}


@app.post("/api/search-bots/{bot_id}/check")
async def api_check_search_bot(bot_id: int):
    bot = get_search_bot(bot_id)
    if not bot:
        raise HTTPException(status_code=404, detail="搜索机器人不存在")
    if not bot.account_id:
        item = set_search_bot_check_result(bot_id, False, "请先选择用于检测的 Telegram 用户号")
        return {"ok": False, "message": "请先选择用于检测的 Telegram 用户号", "item": item}
    client = account_manager.get_client(bot.account_id)
    if not client:
        item = set_search_bot_check_result(bot_id, False, "检测账号未加载或 session 已失效")
        return {"ok": False, "message": "检测账号未加载或 session 已失效", "item": item}
    try:
        entity = await client.get_entity(bot.username)
        if not getattr(entity, "bot", False):
            raise ValueError("该 username 不是 Telegram 机器人")
        item = set_search_bot_check_result(
            bot_id,
            True,
            identity={"username": getattr(entity, "username", "")},
        )
        return {
            "ok": True,
            "message": "机器人身份和可用性检测正常；第三方机器人月活仍需手动维护",
            "item": item,
            "identity": {
                "telegram_id": getattr(entity, "id", None),
                "username": getattr(entity, "username", "") or "",
                "name": " ".join(filter(None, [getattr(entity, "first_name", ""), getattr(entity, "last_name", "")])).strip(),
            },
        }
    except Exception as exc:
        safe_error = redact_sensitive_text(exc)
        item = set_search_bot_check_result(bot_id, False, safe_error)
        return {"ok": False, "message": safe_error, "item": item}


@app.get("/api/search-bot-submissions")
def api_get_search_bot_submissions(
    keyword: str = "",
    group_name: str = "",
    search_bot_id: Optional[int] = None,
    my_channel_id: Optional[int] = None,
    block_status: str = "",
):
    return {
        "items": list_submissions(
            keyword=keyword,
            group_name=group_name,
            search_bot_id=search_bot_id,
            my_channel_id=my_channel_id,
            block_status=block_status,
        ),
    }


@app.get("/api/search-bot-submissions/{submission_id}/history")
def api_get_search_bot_submission_history(submission_id: int):
    events = list_submission_events(submission_id)
    if events is None:
        raise HTTPException(status_code=404, detail="提交记录不存在")
    return {"events": events}


async def execute_search_bot_submission(data):
    bot = get_search_bot(data.search_bot_id)
    channel = get_my_channel(data.my_channel_id)
    if not bot:
        raise ValueError("搜索机器人不存在")
    if not channel:
        raise ValueError("频道不存在")
    if data.submission_mode not in {"queue", "manual"}:
        raise ValueError("提交方式无效")
    manual_mode = data.submission_mode == "manual"
    manual_account_id = str(data.manual_account_id or "").strip()
    if manual_mode:
        allowed_statuses = {
            "review_status": {"unknown", "pending", "reviewing", "approved", "rejected"},
            "collection_status": {"unknown", "collected", "not_collected"},
            "block_status": {"unknown", "normal", "blocked"},
        }
        for field, values in allowed_statuses.items():
            if getattr(data, field) not in values:
                raise ValueError(f"{field} 状态值无效")
        if data.account_id:
            manual_account_id = ""
        elif not manual_account_id:
            raise ValueError("手动登记需要选择系统账号，或输入系统外账号 ID")
        elif not manual_account_id.isdigit():
            raise ValueError("系统外账号 ID 只能填写数字")
    else:
        manual_account_id = ""
    account_id = data.account_id if manual_mode else (data.account_id or bot.account_id)
    if not manual_mode and not account_id:
        raise ValueError("系统添加需要选择操作账号，或为搜索机器人配置默认操作账号")
    submitted_text = render_submission_text(bot, channel)
    if not submitted_text:
        raise ValueError("提交内容为空，请检查机器人的提交模板")
    admin_rights = normalize_admin_rights(data.admin_rights)
    item = create_submission(
        bot.id,
        channel.id,
        account_id,
        submitted_text,
        manual_account_id=manual_account_id,
        admin_rights=admin_rights,
        submit_status="manual" if manual_mode else "queued",
        submitted_at=datetime.utcnow() if manual_mode else None,
    )
    if manual_mode:
        item = update_submission_runtime(
            item["id"],
            applied_admin_rights_json=admin_rights,
            permission_status="unverified",
            permission_last_error="人工登记，尚未通过 Telegram 自动验证",
        )
        item = update_submission_status(item["id"], {
            "review_status": data.review_status,
            "collection_status": data.collection_status,
            "block_status": data.block_status,
            "is_current": data.is_current,
        })
    else:
        item = await run_search_bot_submission(item)
    return item


@app.put("/api/search-bot-submissions/{submission_id}/permissions")
async def api_update_search_bot_submission_permissions(
    submission_id: int,
    data: SearchBotSubmissionPermissionUpdate,
):
    try:
        admin_rights = normalize_admin_rights(data.admin_rights)
        item = await update_search_bot_submission_permissions(
            submission_id,
            admin_rights,
            account_id=data.account_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not item:
        raise HTTPException(status_code=404, detail="提交记录不存在")
    return {
        "ok": item.get("permission_status") == "applied",
        "item": item,
        "message": (
            "机器人频道权限已更新并通过 Telegram 回查"
            if item.get("permission_status") == "applied"
            else item.get("permission_last_error") or "机器人频道权限更新失败"
        ),
    }


@app.post("/api/search-bot-submissions")
async def api_create_search_bot_submission(data: SearchBotSubmissionCreate):
    try:
        item = await execute_search_bot_submission(data)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"ok": True, "item": item}


@app.post("/api/search-bot-submissions/batch")
async def api_batch_create_search_bot_submissions(data: SearchBotSubmissionBatchCreate):
    if not data.items:
        raise HTTPException(status_code=400, detail="至少选择一组频道和搜索机器人")
    result = []
    errors_result = []
    for index, entry in enumerate(data.items):
        try:
            result.append(await execute_search_bot_submission(entry))
        except ValueError as exc:
            errors_result.append({
                "index": index,
                "message": redact_sensitive_text(exc),
            })
    return {
        "ok": bool(result),
        "items": result,
        "errors": errors_result,
        "message": f"已处理 {len(result)} 条，失败 {len(errors_result)} 条",
    }


@app.put("/api/search-bot-submissions/{submission_id}")
def api_update_search_bot_submission(submission_id: int, data: SearchBotSubmissionUpdate):
    allowed = {
        "review_status": {"unknown", "pending", "reviewing", "approved", "rejected"},
        "collection_status": {"unknown", "collected", "not_collected"},
        "block_status": {"unknown", "normal", "blocked"},
    }
    payload = data.dict(exclude_unset=True)
    for field, values in allowed.items():
        if field in payload and payload[field] not in values:
            raise HTTPException(status_code=400, detail=f"{field} 状态值无效")
    item = update_submission_status(submission_id, payload)
    if not item:
        raise HTTPException(status_code=404, detail="提交记录不存在")
    return item


@app.post("/api/my-channels/batch-check")
async def api_batch_check_my_channels(channel_ids: Optional[List[int]] = None):
    result = []
    selected = set(channel_ids) if channel_ids is not None else None

    for channel in list_my_channels():
        if selected is not None and channel.id not in selected:
            continue
        if channel.status == "disabled":
            continue
        result.append(await check_my_channel_permissions(channel))

    return {
        "ok": True,
        "items": result,
    }


@app.get("/api/my-channels/{channel_id}")
def api_get_my_channel(channel_id: int):
    channel = get_my_channel(channel_id)

    if not channel:
        return {
            "ok": False,
            "message": "channel not found",
        }

    return {
        "ok": True,
        "item": my_channel_to_dict(channel),
    }


@app.get("/api/my-channels/{channel_id}/overview")
def api_get_my_channel_overview(channel_id: int, request: Request):
    permissions, activity = channel_task_snapshot(request, [channel_id])
    overview = get_channel_overview(channel_id, **permissions, activity=activity.get(channel_id))
    if overview is None:
        raise HTTPException(status_code=404, detail="频道不存在或无权查看")
    channel = get_my_channel(channel_id)
    if channel is None:
        raise HTTPException(status_code=404, detail="频道不存在或无权查看")
    for task in overview["tasks"]:
        if task["type"] == "clone":
            task["worker_running"] = clone_manager.is_running(task["id"])
    return {
        **overview,
        "channel": my_channel_to_dict(
            channel,
            collection_status_override=overview["collection_status"],
        ),
    }


def with_auto_check_result(item):
    result = dict(item or {})
    result["auto_check_ok"] = not bool(result.get("last_error"))
    result["auto_check_message"] = result.get("last_error") or "频道信息检测完成"
    return result


@app.post("/api/my-channels")
async def api_create_my_channel(data: MyChannelCreate):
    try:
        channel = create_my_channel(data.dict())
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    checked = await check_my_channel_permissions(
        channel,
        fill_empty_only=True,
        preserve_disabled_status=True,
    )
    return with_auto_check_result(checked)


@app.put("/api/my-channels/{channel_id}")
async def api_update_my_channel(channel_id: int, data: MyChannelUpdate):
    try:
        channel = update_my_channel(
            channel_id,
            data.dict(exclude_unset=True),
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    if not channel:
        return {
            "ok": False,
            "message": "channel not found",
        }

    checked = await check_my_channel_permissions(
        channel,
        fill_empty_only=True,
        preserve_disabled_status=True,
    )
    return with_auto_check_result(checked)


@app.delete("/api/my-channels/{channel_id}")
def api_delete_my_channel(channel_id: int):
    try:
        ok = delete_my_channel(channel_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    return {
        "ok": ok,
        "message": "ok" if ok else "channel not found",
    }


@app.get("/api/clone-channels")
def api_get_clone_channels(
    keyword: str = "",
    group_name: str = "",
    channel_type: str = "",
):
    return {
        "items": [
            clone_channel_to_dict(channel)
            for channel in list_clone_channels(
                keyword=keyword,
                group_name=group_name,
                channel_type=channel_type,
            )
        ],
    }


@app.get("/api/clone-channels/{channel_id}")
def api_get_clone_channel(channel_id: int):
    channel = get_clone_channel(channel_id)

    if not channel:
        return {
            "ok": False,
            "message": "channel not found",
        }

    return {
        "ok": True,
        "item": clone_channel_to_dict(channel),
    }


@app.post("/api/clone-channels")
def api_create_clone_channel(data: CloneChannelCreate):
    try:
        channel = create_clone_channel(data.dict())
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    return clone_channel_to_dict(channel)


@app.put("/api/clone-channels/{channel_id}")
def api_update_clone_channel(channel_id: int, data: CloneChannelUpdate):
    try:
        channel = update_clone_channel(
            channel_id,
            data.dict(exclude_unset=True),
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    if not channel:
        return {
            "ok": False,
            "message": "channel not found",
        }

    return clone_channel_to_dict(channel)


@app.delete("/api/clone-channels/{channel_id}")
def api_delete_clone_channel(channel_id: int):
    ok = delete_clone_channel(channel_id)

    return {
        "ok": ok,
        "message": "ok" if ok else "channel not found",
    }


def parse_optional_datetime(value):
    text = (value or "").strip()
    if not text:
        return None

    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except Exception:
        return None


@app.post("/api/bulk-replace/preview")
def api_bulk_replace_preview(payload: BulkReplacePreviewRequest):
    date_range = payload.date_range or []
    start_time = parse_optional_datetime(date_range[0]) if len(date_range) >= 1 else None
    end_time = parse_optional_datetime(date_range[1]) if len(date_range) >= 2 else None

    try:
        return preview_bulk_replace(
            channel_ids=payload.channel_ids,
            old_text=payload.old_text,
            new_text=payload.new_text,
            message_type=payload.message_type,
            source_type=payload.source_type,
            start_time=start_time,
            end_time=end_time,
            limit=payload.limit,
            action_type=payload.action_type,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/bulk-replace/execute")
async def api_bulk_replace_execute(payload: BulkReplaceExecuteRequest):
    try:
        return await execute_bulk_replace(
            records=payload.records,
            old_text=payload.old_text,
            new_text=payload.new_text,
            channel_ids=payload.channel_ids,
            message_type=payload.message_type,
            source_type=payload.source_type,
            dry_run=payload.dry_run,
            action_type=payload.action_type,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/my-channels/{channel_id}/check")
async def api_check_my_channel(channel_id: int):
    channel = get_my_channel(channel_id)

    if not channel:
        return {
            "ok": False,
            "message": "channel not found",
        }

    checked = redact_sensitive_data(await check_my_channel_permissions(channel))
    return {
        "ok": checked.get("status") != "error" and not checked.get("last_error"),
        "item": checked,
        "message": checked.get("last_error") or "ok",
    }


@app.get("/api/rules")
def rules():
    rules = get_all_rules()

    return [
        rule_to_dict(rule)
        for rule in rules
    ]


@app.post("/api/rules")
def add_rule(rule: RuleCreate, request: Request):
    current_user = getattr(request.state, "current_user", None) or {}
    owner_user_id = current_user.get("id")
    owned_accounts = [
        account
        for account in get_all_accounts()
        if getattr(account, "owner_user_id", None) == owner_user_id
    ]
    if rule.account_id is not None:
        account = next(
            (item for item in owned_accounts if int(item.id) == int(rule.account_id)),
            None,
        )
        if account is None:
            raise HTTPException(status_code=404, detail="Telegram account not found")
    else:
        account = next(
            (item for item in owned_accounts if bool(getattr(item, "is_default", False))),
            None,
        ) or next(iter(owned_accounts), None)
        if account is None:
            raise HTTPException(
                status_code=400,
                detail="Please add a Telegram account before creating a listener rule",
            )
    try:
        new_rule = create_rule(
            source=rule.source,
            target=rule.target,
            account_id=account.id,
            enabled=rule.enabled,
            blocked_keywords=rule.blocked_keywords,
            replace_words=rule.replace_words,
            footer=rule.footer,
            remove_contact_lines=rule.remove_contact_lines,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    request_reload_handlers()

    return rule_to_dict(new_rule)


@app.delete("/api/rules/{rule_id}")
def remove_rule(rule_id: int):
    delete_rule(rule_id)
    request_reload_handlers()

    return {
        "message": "ok",
    }


@app.put("/api/rules/{rule_id}")
def edit_rule(rule_id: int, data: RuleUpdate):
    try:
        updated = update_rule(
            rule_id,
            data.dict(),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if not updated:
        return {
            "message": "rule not found",
        }

    request_reload_handlers()

    return rule_to_dict(updated)


@app.get("/api/logs")
def get_logs(limit: int = 200):
    from db.business_logs import recent_activity

    return {"logs": recent_activity(limit)}


@app.get("/api/clone-send-events")
def api_get_clone_send_events(filters: Annotated[HistoryQuery, Query()]):
    return query_history(filters, listener=False)


class CloneReceiptReview(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    version: str = Field(min_length=1, max_length=40)
    delivered: bool
    message_url: str = Field(default="", max_length=512)


@app.post("/api/clone-tasks/{task_id}/receipts/{event_id}/review")
def api_review_clone_receipt(task_id: int, event_id: int, data: CloneReceiptReview, request: Request):
    from bot.clone_send_events import PendingDelivery, review_clone_receipt

    task = require_task_owner(get_clone_task(task_id), request)
    try:
        return review_clone_receipt(
            task.owner_user_id, task_id, event_id, **data.model_dump(), is_running=clone_manager.is_running,
        )
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except PendingDelivery as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.get("/api/listener-send-events")
def api_get_listener_send_events(filters: Annotated[HistoryQuery, Query()]):
    return query_history(filters, listener=True)


@app.get("/api/support/conversations")
def api_support_conversations(status: str = "all", q: str = "", limit: int = 100):
    return {
        "conversations": list_conversations(status=status, q=q, limit=limit),
    }


@app.get("/api/support/customers")
def api_support_customers(q: str = "", limit: int = 100):
    return {
        "customers": list_customers(q=q, limit=limit),
    }


@app.get("/api/support/customers/{customer_id}")
def api_support_customer_detail(customer_id: int):
    customer = get_customer_detail(customer_id)

    if not customer:
        return {
            "ok": False,
            "message": "customer not found",
        }

    return {
        "ok": True,
        "customer": customer,
    }


@app.get("/api/support/conversations/{conversation_id}")
def api_support_conversation_detail(conversation_id: int):
    detail = get_conversation_detail(conversation_id)

    if not detail:
        return {
            "ok": False,
            "message": "conversation not found",
        }

    mark_conversation_read(conversation_id)
    detail["ok"] = True
    return detail


@app.post("/api/support/conversations/{conversation_id}/close")
def api_support_close_conversation(conversation_id: int):
    conversation = update_conversation_status(conversation_id, "closed")

    if not conversation:
        return {
            "ok": False,
            "message": "conversation not found",
        }

    return {
        "ok": True,
        "message": "conversation closed",
    }


@app.post("/api/support/customers/{customer_id}/block")
def api_support_block_customer(customer_id: int):
    customer = set_customer_blocked(customer_id, True)

    if not customer:
        return {
            "ok": False,
            "message": "customer not found",
        }

    return {
        "ok": True,
        "message": "customer blocked",
    }


@app.post("/api/support/customers/{customer_id}/unblock")
def api_support_unblock_customer(customer_id: int):
    customer = set_customer_blocked(customer_id, False)

    if not customer:
        return {
            "ok": False,
            "message": "customer not found",
        }

    return {
        "ok": True,
        "message": "customer unblocked",
    }


@app.get("/api/support/messages")
def api_support_messages(conversation_id: Optional[int] = None, customer_id: Optional[int] = None, limit: int = 200):
    return {
        "messages": list_messages(
            conversation_id=conversation_id,
            customer_id=customer_id,
            limit=limit,
        ),
    }


@app.get("/api/support/conversations/{conversation_id}/messages")
def api_support_conversation_messages(conversation_id: int, limit: int = 200):
    return {
        "messages": list_messages(conversation_id=conversation_id, limit=limit),
    }


@app.get("/api/support/quick-replies")
def api_support_quick_replies(include_disabled: bool = True):
    return {
        "items": list_quick_replies(include_disabled=include_disabled),
    }


@app.post("/api/support/quick-replies")
def api_support_create_quick_reply(data: SupportQuickReplyCreate):
    return create_quick_reply(data.dict())


@app.put("/api/support/quick-replies/{reply_id}")
def api_support_update_quick_reply(reply_id: int, data: SupportQuickReplyUpdate):
    reply = update_quick_reply(reply_id, data.dict(exclude_unset=True))

    if not reply:
        return {
            "ok": False,
            "message": "quick reply not found",
        }

    return reply


@app.delete("/api/support/quick-replies/{reply_id}")
def api_support_delete_quick_reply(reply_id: int):
    ok = delete_quick_reply(reply_id)

    return {
        "ok": ok,
        "message": "ok" if ok else "quick reply not found",
    }


@app.get("/api/support/settings")
def api_support_settings():
    ensure_support_defaults()

    return {
        "settings": support_settings_for_api(get_support_settings()),
    }


@app.put("/api/support/settings")
def api_support_update_settings(data: SupportSettingsUpdate):
    payload = (
        data.model_dump(exclude_unset=True)
        if hasattr(data, "model_dump")
        else data.dict(exclude_unset=True)
    )
    if not str(payload.get("support_bot_token") or "").strip():
        payload.pop("support_bot_token", None)

    return {
        "settings": support_settings_for_api(update_support_settings(payload)),
    }


@app.get("/api/support/bots")
def api_support_bots():
    return {
        "items": list_support_bots(include_disabled=True),
    }


@app.post("/api/support/bots")
def api_create_support_bot(data: SupportBotCreate):
    create_data = data.dict()
    if is_masked_secret(create_data.get("bot_token")):
        if not create_data.get("bot_id"):
            raise HTTPException(status_code=422, detail="请填写真实的 Bot Token")
        create_data["bot_token"] = ""
    try:
        return create_support_bot(create_data)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.put("/api/support/bots/{support_bot_id}")
def api_update_support_bot(support_bot_id: int, data: SupportBotUpdate):
    update_data = data.dict(exclude_unset=True)
    if "bot_token" in update_data:
        submitted_token = str(update_data.get("bot_token") or "").strip()
        if not submitted_token or is_masked_secret(submitted_token):
            update_data.pop("bot_token", None)
    try:
        item = update_support_bot(support_bot_id, update_data)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not item:
        return {
            "ok": False,
            "message": "support bot not found",
        }
    return item


@app.delete("/api/support/bots/{support_bot_id}")
def api_delete_support_bot(support_bot_id: int):
    ok = delete_support_bot(support_bot_id)
    return {
        "ok": ok,
        "message": "ok" if ok else "support bot not found",
    }


@app.post("/api/support/bots/{support_bot_id}/test")
async def api_test_support_bot_item(support_bot_id: int):
    config = get_support_bot_config(support_bot_id)
    if not config:
        return {
            "ok": False,
            "message": "support bot not found",
        }
    token = get_token_for_support_bot(config)
    if not token:
        return {
            "ok": False,
            "message": "support bot token empty",
        }
    try:
        result = await bot_get_me(token)
        group_chat_id = (config.get("support_group_chat_id") or "").strip()
        permission = (
            await check_group_topic_permission(token, group_chat_id)
            if group_chat_id
            else None
        )
        return {
            "ok": True,
            "mode": "polling",
            "bot": result.get("result") or {},
            "group_permission": permission,
        }
    except Exception as e:
        return {
            "ok": False,
            "mode": "polling",
            "message": redact_sensitive_text(e),
        }


@app.post("/api/support/media/upload")
async def api_upload_support_media(file: UploadFile = File(...)):
    owner_user_id = current_tenant_user_id()
    if owner_user_id is None:
        raise HTTPException(status_code=403, detail="support media requires an owned user account")

    content = await file.read()
    max_size = 50 * 1024 * 1024

    if not content:
        raise HTTPException(status_code=400, detail="上传文件不能为空")

    if len(content) > max_size:
        raise HTTPException(status_code=400, detail="上传文件不能超过 50MB")

    result = save_uploaded_media(
        file.filename or "welcome-media",
        content,
        owner_user_id=owner_user_id,
    )
    return {
        "ok": True,
        "media_ref": result["media_ref"],
        "filename": result["filename"],
        "size": result["size"],
        "content_type": file.content_type or "",
    }


@app.post("/api/support/bot/test")
async def api_support_test_bot():
    return redact_sensitive_data(await test_support_bot_config())


@app.get("/api/support/updates/recent")
async def api_support_recent_updates(limit: int = 30):
    return redact_sensitive_data(await get_recent_support_updates(limit=limit))


@app.get("/api/support/tags")
def api_support_tags():
    return {
        "items": list_tags(),
    }


@app.post("/api/support/tags")
def api_support_create_tag(data: SupportTagCreate):
    return create_tag(data.dict())


@app.put("/api/support/customers/{customer_id}/tags")
def api_support_update_customer_tags(customer_id: int, data: SupportCustomerTagsUpdate):
    return {
        "items": set_customer_tags(customer_id, data.tag_ids),
    }


@app.get("/api/content-templates")
def api_get_content_templates():
    return [
        content_template_to_dict(template)
        for template in get_all_templates()
    ]


@app.get("/api/content-template-rules")
def api_get_content_template_rules():
    return [
        content_template_rule_to_dict(rule)
        for rule in get_template_rules()
    ]


@app.post("/api/content-template-rules")
def api_create_content_template_rule(data: ContentTemplateRuleCreate):
    template = create_template_rule(data.dict())
    return content_template_to_dict(template)


@app.put("/api/content-template-rules/{rule_id}")
def api_update_content_template_rule(rule_id: int, data: ContentTemplateRuleUpdate):
    template = update_template_rule(
        rule_id,
        data.dict(exclude_unset=True),
    )

    if not template:
        return {
            "ok": False,
            "message": "template rule not found",
        }

    return content_template_to_dict(template)


@app.delete("/api/content-template-rules/{rule_id}")
def api_delete_content_template_rule(rule_id: int):
    ok = delete_template_rule(rule_id)

    return {
        "ok": ok,
        "message": "ok" if ok else "template rule not found",
    }


@app.post("/api/content-templates")
def api_create_content_template(data: ContentTemplateCreate):
    template = create_template(data.dict())
    return content_template_to_dict(template)


@app.put("/api/content-templates/{template_id}")
def api_update_content_template(template_id: int, data: ContentTemplateUpdate):
    template = update_template(
        template_id,
        data.dict(exclude_unset=True),
    )

    if not template:
        return {
            "ok": False,
            "message": "template not found",
        }

    return content_template_to_dict(template)


@app.delete("/api/content-templates/{template_id}")
def api_delete_content_template(template_id: int):
    ok = delete_template(template_id)

    return {
        "ok": ok,
        "message": "ok" if ok else "template not found",
    }


@app.get("/api/listener-tasks")
def api_get_listener_tasks(request: Request):
    tasks = visible_tasks(get_all_listener_tasks(), request)
    stats, latest = event_overview(tasks, listener=True)
    states = listener_states(tasks, get_registered_listener_snapshot(), visible_account_clients())
    return [
        {**listener_task_to_dict(task), **states[task.id], "today": stats[task.id],
         "latest_event": latest.get(task.id)}
        for task in tasks
    ]


@app.post("/api/listener-tasks/check-source-subscription")
async def api_check_listener_source_subscription(data: ListenerSourceSubscriptionCheckRequest):
    require_visible_account(data.account_id)
    sources = normalize_source_channel_list(data.source_channels)

    if not sources:
        return {
            "ok": False,
            "message": "source_channels empty",
            "results": [],
            "warning_count": 0,
        }

    results = redact_sensitive_data([
        await check_listener_source_subscription(data.account_id, source)
        for source in sources
    ])
    warning_count = len([item for item in results if item.get("warning")])

    return {
        "ok": True,
        "message": "ok" if warning_count == 0 else "存在源频道订阅风险",
        "account_id": data.account_id,
        "results": results,
        "warning_count": warning_count,
    }


@app.post("/api/listener-tasks")
def api_create_listener_task(data: ListenerTaskCreate, request: Request):
    task_data = prepare_task_payload(
        new_task_channels(data),
        request,
    )
    try:
        task = create_listener_task(task_data)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    request_reload_handlers()
    return listener_task_to_dict(task)


@app.put("/api/listener-tasks/{task_id}")
def api_update_listener_task(task_id: int, data: ListenerTaskUpdate, request: Request):
    existing_task = get_listener_task(task_id)
    if not existing_task:
        return {
            "ok": False,
            "message": "listener task not found",
        }
    require_task_owner(existing_task, request)
    if not data.edit_version:
        raise HTTPException(status_code=409, detail="缺少监听任务版本，请刷新列表并核对最新设置后再保存")
    try:
        task = update_listener_task(
            task_id,
            prepare_task_payload(
                normalize_task_channels(data.dict(exclude_unset=True)),
                request,
                existing_task,
            ),
        )
    except ListenerEditConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if not task:
        return {
            "ok": False,
            "message": "listener task not found",
        }

    if not task.enabled or str(task.status or "").strip().lower() != "running":
        from bot.listener_health import resolve_health_alerts

        resolve_health_alerts(task_id, "监听任务已停用或停止", stopped=True)

    request_reload_handlers()
    return listener_task_to_dict(task)


@app.delete("/api/listener-tasks/{task_id}")
def api_delete_listener_task(task_id: int, request: Request):
    require_task_owner(get_listener_task(task_id), request)
    ok = delete_listener_task(task_id)
    if ok:
        from bot.listener_health import resolve_health_alerts
        resolve_health_alerts(task_id, "监听任务已删除", stopped=True)
    request_reload_handlers()

    return {
        "ok": ok,
        "message": "ok" if ok else "listener task not found",
    }


@app.post("/api/listener-tasks/{task_id}/start")
async def api_start_listener_task(task_id: int, request: Request):
    require_task_owner(get_listener_task(task_id), request)
    task = update_listener_status(
        task_id,
        enabled=True,
        status="running",
        last_error="",
    )

    if not task:
        return {
            "ok": False,
            "message": "listener task not found",
        }

    if not account_manager.get_client(task.account_id):
        await account_manager.load_account(task.account_id)

    if not account_manager.get_client(task.account_id):
        error = f"监听账号不存在或未加载：account_id={task.account_id}"
        task = update_listener_status(
            task_id,
            enabled=False,
            status="stopped",
            last_error=error,
        )
        from bot.listener_health import resolve_health_alerts

        resolve_health_alerts(task_id, "监听任务因账号未加载而停止", stopped=True)
        request_reload_handlers()
        return {
            "ok": False,
            "message": error,
            "task": listener_task_to_dict(task) if task else None,
        }

    request_reload_handlers()

    return {
        "ok": True,
        "message": "listener task started",
        "task": listener_task_to_dict(task),
    }


@app.post("/api/listener-tasks/{task_id}/stop")
def api_stop_listener_task(task_id: int, request: Request):
    require_task_owner(get_listener_task(task_id), request)
    task = update_listener_status(
        task_id,
        enabled=False,
        status="stopped",
    )

    if not task:
        return {
            "ok": False,
            "message": "listener task not found",
        }

    from bot.listener_health import resolve_health_alerts

    resolve_health_alerts(task_id, "监听任务已停止", stopped=True)

    request_reload_handlers()

    return {
        "ok": True,
        "message": "listener task stopped",
        "task": listener_task_to_dict(task),
    }


@app.post("/api/listener-tasks/{task_id}/catchup-check")
async def api_listener_catchup_check(
    task_id: int, request: Request, payload: Optional[ListenerCatchupCheck] = None,
):
    task = get_listener_task(task_id)

    if not task:
        return {
            "ok": False,
            "consistent": False,
            "message": "listener task not found",
        }
    require_task_owner(task, request)

    plan = await build_listener_catchup_plan(task, scan_cursor=payload.scan_cursor if payload else "")
    plan.pop("_pending_items", None)
    return plan


@app.post("/api/listener-tasks/{task_id}/catchup-latest")
async def api_listener_catchup_latest(
    task_id: int,
    request: Request,
    payload: Optional[ListenerCatchupRequest] = None,
):
    task = get_listener_task(task_id)

    if not task:
        return {
            "ok": False,
            "message": "listener task not found",
        }
    require_task_owner(task, request)

    force = bool(payload.force) if payload else True
    limit = payload.limit if payload else 500
    background = bool(payload.background) if payload else False
    interval_seconds = payload.interval_seconds if payload else 60

    selected_items = None
    if payload and payload.scan_cursor and not payload.plan_id:
        return {"ok": False, "message": "请先检查并确认本页待补内容"}
    if payload and payload.plan_id:
        plan = await build_listener_catchup_plan(task, scan_cursor=payload.scan_cursor)
        if not plan.get("ok"):
            return {"ok": False, "message": plan.get("message") or "补齐检查失败"}
        if plan["plan_id"] != payload.plan_id or plan["catchup_count"] < limit:
            plan.pop("_pending_items", None)
            message = "补齐清单已更新，请重新确认"
            if not plan["items"]:
                message = "本页已无待补内容，请继续检查" if plan.get("has_more") else "当前已无待补内容"
            return {"ok": False, "plan": plan, "message": message}
        selected_items = select_catchup_items(plan, limit)

    if background:
        if is_listener_catchup_running(task.id):
            return {
                "ok": False,
                "message": "该监听任务已有补齐任务正在执行，请勿重复提交",
                "background": True,
            }

        targets = parse_listener_targets(task.target_channels)
        queue_item_id = runtime_queue_state.add_waiting({
            "source_type": "listener_catchup",
            "queue_kind": "batch_progress",
            "task_id": task.id,
            "task_name": task.name,
            "source_channel": task.source_channel,
            "target_channel": ", ".join(targets),
            "message_type": "批量补齐",
            "reason": "正在检查可补齐内容",
            "requested_count": limit,
            "interval_seconds": interval_seconds,
            "total_count": 0,
            "processed_count": 0,
            "sent_count": 0,
            "skipped_count": 0,
            "failed_count": 0,
            "progress_text": "0/?",
        })
        worker = start_listener_catchup_background(
            task,
            selected_items=selected_items,
            force=force,
            limit=limit,
            queue_item_id=queue_item_id,
            interval_seconds=interval_seconds,
        )
        if worker is None:
            runtime_queue_state.cancel(queue_item_id, "已有补齐任务正在执行")
            return {
                "ok": False,
                "message": "该监听任务已有补齐任务正在执行，请勿重复提交",
                "background": True,
            }
        return {
            "ok": True,
            "message": "补齐任务已开始，发送进度会显示在首页排队任务列表",
            "background": True,
            "queue_item_id": queue_item_id,
            "interval_seconds": interval_seconds,
        }

    return await catchup_latest_listener_message(
        task, force=force, limit=limit, interval_seconds=interval_seconds, selected_items=selected_items,
    )


@app.get("/api/options/accounts")
def account_options():
    return [
        {
            "id": account.id,
            "name": account.name,
            "username": getattr(account, "username", "") or "",
            "enabled": bool(account.enabled),
            "is_default": bool(getattr(account, "is_default", False)),
        }
        for account in get_all_accounts()
    ]


@app.get("/api/options/bots")
def bot_options():
    return [
        {
            "id": bot.id,
            "name": bot.name,
            "username": getattr(bot, "username", "") or "",
            "bot_link": getattr(bot, "bot_link", "") or "",
            "enabled": bool(bot.enabled),
        }
        for bot in get_all_bots()
    ]


@app.get("/api/accounts")
def accounts():
    return [
        account_to_dict(account)
        for account in get_all_accounts()
    ]


def greeting_updates(data, account=None):
    current = account_greetings(account)
    enabled = (data.greeting_enabled if "greeting_enabled" in data.model_fields_set
               else getattr(account, "greeting_enabled", False))
    if data.greeting_messages is not None:
        items = [item.model_dump() for item in data.greeting_messages]
    elif "greeting_message" in data.model_fields_set:
        # Legacy clients echo the first text even on a simple status change.
        text = data.greeting_message.strip()
        if current and text == current[0]["text"].strip():
            items = current
        else:
            items = [{"text": text, "media": None}] if text else []
    else:
        items = current
    if enabled and not items:
        raise HTTPException(400, "启用问候消息后，请至少添加一条消息")
    if items == current and (not enabled or getattr(account, "greeting_enabled", False)):
        return {}
    try:
        validate_greetings(items, account)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"greeting_messages": items, "greeting_message": items[0]["text"] if items else ""}


@app.post("/api/accounts")
def add_account(data: AccountCreate):
    account = create_account(
        name=data.name,
        username=data.username,
        proxy=data.proxy,
        remark=data.remark,
        is_default=data.is_default,
        greeting_enabled=data.greeting_enabled,
        **greeting_updates(data),
        away_enabled=data.away_enabled,
        away_message=data.away_message,
        away_is_html=data.away_is_html,
        business_start_time=data.business_start_time,
        business_end_time=data.business_end_time,
        away_repeat_hours=data.away_repeat_hours,
    )

    return account_to_dict(account)


@app.post("/api/accounts/login/start")
async def api_account_login_start(data: AccountLoginStart):
    result = await account_login_manager.start_login(
        phone=data.phone,
        name=data.name,
        proxy=data.proxy,
        remark=data.remark,
        account_id=data.account_id,
    )

    account = result.get("account") if isinstance(result, dict) else None
    if result.get("ok") and account and account.get("id"):
        result["runtime_loaded"] = await account_manager.load_account(
            account["id"],
            force_reload=True,
        )

    return result


@app.post("/api/accounts/login/verify")
async def api_account_login_verify(data: AccountLoginVerify):
    result = await account_login_manager.verify_code(
        login_id=data.login_id,
        code=data.code,
        password=data.password,
    )

    account = result.get("account") if isinstance(result, dict) else None
    if result.get("ok") and account and account.get("id"):
        result["runtime_loaded"] = await account_manager.load_account(
            account["id"],
            force_reload=True,
        )

    return result


def private_inbox_response(request: Request, data):
    # Validate ownership and build the current representation before comparing the client's tag.
    response = JSONResponse(data)
    tag = 'W/"' + hashlib.sha256(response.body).hexdigest() + '"'
    headers = {"ETag": tag, "Cache-Control": "private, no-store"}
    if request.headers.get("if-none-match") == tag:
        return Response(status_code=304, headers=headers)
    response.headers.update(headers)
    return response


@app.get("/api/accounts/{account_id}/private-chats")
def api_account_private_chats(account_id: int, request: Request):
    result = get_private_chat_list(account_id, current_tenant_user_id())
    if result is None:
        raise HTTPException(status_code=404, detail="Telegram 账号不存在或无权访问")
    return private_inbox_response(request, result)


def owned_inbox_account(account_id: int):
    account = get_owned_account(account_id, current_tenant_user_id())
    if not account:
        raise HTTPException(status_code=404, detail="Telegram 账号不存在或无权访问")
    return account


class InboxPushRequest(BaseModel):
    endpoint: str = Field(default="", max_length=4096)
    keys: dict[str, str] | None = None


def inbox_push_preference(account_id, request, data, change):
    from account_inbox.web_push import preference
    account = owned_inbox_account(account_id)
    session_id = getattr(request.state, "user_session_id", None)
    if not session_id or not current_tenant_user_id():
        raise HTTPException(status_code=403, detail="请使用个人账号登录后设置通知")
    try:
        return preference(account, session_id, data.endpoint, data.keys, change=change)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="浏览器推送订阅无效，请重新授权") from exc


@app.post("/api/accounts/{account_id}/push/status")
def inbox_push_status(account_id: int, request: Request, data: InboxPushRequest):
    return inbox_push_preference(account_id, request, data, False)


@app.put("/api/accounts/{account_id}/push")
def inbox_push_save(account_id: int, request: Request, data: InboxPushRequest):
    return inbox_push_preference(account_id, request, data, True)


class InboxPushSeen(BaseModel):
    endpoint: str = Field(max_length=4096)
    peer_id: int = Field(gt=0)
    message_id: int = Field(gt=0)


@app.post("/api/accounts/{account_id}/push/seen")
def inbox_push_seen(account_id: int, request: Request, data: InboxPushSeen):
    from account_inbox.web_push import mark_visible
    account = owned_inbox_account(account_id)
    if session_id := getattr(request.state, "user_session_id", None):
        mark_visible(account, session_id, data.endpoint, data.peer_id, data.message_id)
    return {"ok": True}


@app.get("/api/accounts/{account_id}/reply-settings")
def api_get_inbox_preferences(account_id: int):
    return get_preferences(owned_inbox_account(account_id))


@app.put("/api/accounts/{account_id}/reply-settings")
def api_save_inbox_preferences(account_id: int, data: InboxPreferencesUpdate):
    try:
        return save_preferences(owned_inbox_account(account_id), data.model_dump()["phrases"], data.prompt)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/accounts/{account_id}/reply-settings/media")
async def api_upload_phrase_media(account_id: int, file: UploadFile = File(...)):
    account = owned_inbox_account(account_id)
    try:
        return store_phrase_file(account, await file.read(MAX_PRIVATE_MEDIA_BYTES + 1), file.filename, file.content_type)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/accounts/{account_id}/private-chats/{peer_id}/messages")
async def api_account_private_messages(account_id: int, peer_id: int, request: Request,
                                       limit: int = PRIVATE_HISTORY_LIMIT, polling: bool = False):
    result = await account_inbox_service.load_messages_for_view(
        account_id,
        peer_id,
        current_tenant_user_id(),
        limit=limit, polling=polling,
    )
    if result is None:
        raise HTTPException(status_code=404, detail="私信联系人不存在或无权访问")
    return private_inbox_response(request, result)


class InboxRead(BaseModel):
    message_id: int = Field(gt=0)


@app.post("/api/accounts/{account_id}/private-chats/{peer_id}/read")
async def api_acknowledge_private_message(account_id: int, peer_id: int, data: InboxRead):
    ok = await account_inbox_service.acknowledge_visible_message(
        account_id, peer_id, data.message_id, current_tenant_user_id(),
    )
    if ok is None:
        raise HTTPException(status_code=404, detail="收到的私信不存在或无权访问")
    return {"ok": ok}


@app.post("/api/accounts/{account_id}/private-chats/{peer_id}/messages")
async def api_send_account_private_message(
    account_id: int,
    peer_id: int,
    data: AccountPrivateMessageCreate,
):
    try:
        if isinstance(data.media, list):
            messages = await account_inbox_service.send_phrase_media(
                account_id, peer_id, [item.model_dump() for item in data.media],
                data.text, current_tenant_user_id(), rich=data.format == "html",
            )
            return {"ok": True, "message": messages[-1], "messages": messages}
        if data.media:
            path = phrase_file(owned_inbox_account(account_id), data.media.ref)
            message = await account_inbox_service.send_media(
                account_id, peer_id, path.read_bytes(), data.media.name, data.media.mime,
                data.text, current_tenant_user_id(), rich=data.format == "html",
            )
        elif data.text.strip():
            message = await account_inbox_service.send_message(
                account_id, peer_id, data.text, current_tenant_user_id(), rich=data.format == "html",
            )
        else:
            raise ValueError("请输入消息或添加附件")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "message": message}


@app.post("/api/accounts/{account_id}/private-chats/{peer_id}/media")
async def api_send_account_private_media(
    account_id: int,
    peer_id: int,
    file: UploadFile = File(...),
    caption: str = Form(""),
    rich: bool = Form(False),
):
    content = await file.read(MAX_PRIVATE_MEDIA_BYTES + 1)
    if not content:
        raise HTTPException(status_code=400, detail="媒体文件不能为空")
    if len(content) > MAX_PRIVATE_MEDIA_BYTES:
        raise HTTPException(status_code=400, detail="媒体文件不能超过 50MB")
    if len(caption or "") > 4000:
        raise HTTPException(status_code=400, detail="消息内容不能超过 4000 个字符")
    try:
        message = await account_inbox_service.send_media(
            account_id,
            peer_id,
            content,
            file.filename or "media",
            file.content_type or "",
            caption,
            current_tenant_user_id(),
            rich=rich,
        )
    except (ValueError, PrivateMediaError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "message": message}


@app.get("/api/accounts/{account_id}/private-chats/{peer_id}/messages/{message_id}/media")
async def api_account_private_message_media(account_id: int, peer_id: int, message_id: int):
    message = get_private_message(
        account_id,
        peer_id,
        message_id,
        current_tenant_user_id(),
    )
    if not message or not message.get("media_type"):
        raise HTTPException(status_code=404, detail="媒体文件不存在")
    if not message.get("media_path"):
        account = owned_inbox_account(account_id)
        if account.enabled:
            try:
                message["media_path"] = await account_inbox_service.fetch_history_media(account, message)
            except Exception as exc:
                raise HTTPException(status_code=503, detail="暂时无法从 Telegram 加载附件") from exc
        if not message.get("media_path"):
            raise HTTPException(status_code=404, detail="媒体文件不存在")
    try:
        path = resolve_media_path(message["media_path"])
    except PrivateMediaError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return FileResponse(
        path,
        media_type=message.get("media_mime_type") or "application/octet-stream",
        filename=message.get("media_name") or path.name,
    )


@app.post("/api/accounts/{account_id}/private-chats/{peer_id}/ai-reply")
async def api_generate_account_private_ai_reply(account_id: int, peer_id: int):
    try:
        result = await account_inbox_service.generate_ai_reply(
            account_id,
            peer_id,
            current_tenant_user_id(),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, **result}


@app.get("/api/accounts/{account_id}/impact")
def account_impact(account_id: int):
    from db.models import CloneTask, ListenerTask, NotificationAccountSetting, SearchBot

    account = require_visible_account(account_id)
    with user_store.SessionLocal() as db:
        def related(model):
            return db.query(model).filter_by(owner_user_id=account.owner_user_id, account_id=account_id)

        listeners = related(ListenerTask)
        clones = related(CloneTask)
        return {
            "is_default": account.is_default,
            "listeners": listeners.count(),
            "active_listeners": listeners.filter_by(enabled=True).count(),
            "clones": clones.count(),
            "active_clones": clones.filter_by(status="running").count(),
            "search_bots": related(SearchBot).count(),
            "push_enabled": related(NotificationAccountSetting).filter_by(enabled=True).first() is not None,
        }


@app.put("/api/accounts/{account_id}")
def edit_account(account_id: int, data: AccountUpdate):
    updates = data.model_dump(exclude_unset=True, exclude={"greeting_message", "greeting_messages"})
    if data.model_fields_set & {"greeting_enabled", "greeting_message", "greeting_messages"}:
        updates.update(greeting_updates(data, require_visible_account(account_id)))
    for write_only_field in ("proxy",):
        value = updates.get(write_only_field)
        if value is None or (isinstance(value, str) and not value.strip()):
            updates.pop(write_only_field, None)

    account = update_account(
        account_id,
        updates,
    )

    if not account:
        raise HTTPException(status_code=404, detail="账号不存在")

    return account_to_dict(account)


def remove_account(account_id: int):
    impact = account_impact(account_id)
    if impact["listeners"] or impact["clones"] or impact["search_bots"]:
        raise HTTPException(status_code=409, detail="账号仍有关联任务或搜索机器人，请先解除关联或改为停用")
    if not delete_account(account_id):
        raise HTTPException(status_code=404, detail="账号不存在")

    return {
        "message": "ok",
    }


@app.delete("/api/accounts/{account_id}")
async def api_remove_account(account_id: int):
    result = await asyncio.to_thread(remove_account, account_id)
    await account_manager.disconnect_account(account_id)
    return result


@app.get("/api/notification-settings")
def api_list_notification_settings():
    return list_notification_settings()


@app.put("/api/notification-settings/{account_id}")
def api_update_notification_setting(account_id: int, data: NotificationSettingUpdate):
    try:
        ntfy_url = data.ntfy_url.strip()
        if data.provider == "ntfy":
            if data.enabled and not ntfy_url:
                raise ValueError("启用通知前请填写 ntfy 主题")
            if ntfy_url:
                ntfy_url = normalize_ntfy_topic(ntfy_url)
        elif data.enabled:
            validate_bark_server(NotificationConfig.from_env())
        setting = upsert_notification_setting(
            account_id, ntfy_url, data.enabled, provider=data.provider,
            bark_key=data.bark_key, bark_sound=data.bark_sound,
            bark_encryption_key=data.bark_encryption_key,
            title_template=data.title_template, body_template=data.body_template,
            filters=data.filters,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not setting:
        raise HTTPException(status_code=404, detail="Telegram 账号不存在")
    return setting


@app.post("/api/notification-settings/{account_id}/generate")
def api_generate_notification_setting(account_id: int):
    account_setting = get_notification_setting(account_id)
    if not account_setting:
        raise HTTPException(status_code=404, detail="Telegram 账号不存在")

    try:
        ntfy_url = generate_ntfy_topic(account_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    setting = upsert_notification_setting(
        account_id=account_id,
        ntfy_url=ntfy_url,
        enabled=False,
    )
    return {
        "ok": True,
        "message": "ntfy 主题已自动生成并保存",
        "setting": setting,
    }


@app.post("/api/notification-settings/{account_id}/test")
async def api_test_notification_setting(account_id: int):
    setting = get_notification_setting(account_id, include_secret=True)
    if not setting:
        raise HTTPException(status_code=404, detail="Telegram 账号不存在")
    if not setting["account_enabled"]:
        raise HTTPException(status_code=400, detail="请先启用 Telegram 账号")
    if not setting["configured"]:
        raise HTTPException(status_code=400, detail="请先保存推送配置")

    provider = "Bark" if setting["provider"] == "bark" else "ntfy"
    try:
        client = create_push_client(NotificationConfig.from_env(), setting)
        username = setting["account_username"].strip().lstrip("@")
        title, body = render_notification(
            setting, account=f"@{username}" if username else f"Telegram账号 {account_id}",
            chat_title="项目交流群", sender="小林", username="@xiaolin",
            text=f"这是一条 {provider} 测试通知。", sent_at=datetime.now(), source="group",
        )
        status = await client.publish(
            title=title,
            message=body,
            priority="default",
        )
        result = update_notification_test_result(
            account_id,
            "success",
            f"{provider} 返回 HTTP {status}",
        )
        return {
            "ok": True,
            "message": "测试通知已发送",
            "setting": result,
        }
    except Exception as exc:
        status = getattr(exc, "status_code", None)
        code = f"（HTTP {status}）" if status and status >= 300 else ""
        message = f"{provider} 推送失败{code}：{redact_sensitive_text(exc)}"
        update_notification_test_result(account_id, "error", message)
        raise HTTPException(status_code=502, detail=message) from exc


@app.get("/api/clone-tasks")
def api_get_clone_tasks(request: Request):
    """获取克隆任务列表"""
    tasks = visible_tasks(get_all_clone_tasks(), request)
    stats, _ = event_overview(tasks, listener=False)

    can_view = user_has_feature(getattr(request.state, "current_user", None), "listener_tasks")
    listeners = visible_tasks(get_all_listener_tasks(), request) if can_view else []
    states = listener_states(listeners, get_registered_listener_snapshot(), visible_account_clients()) if listeners else {}
    return [
        {**clone_task_to_dict(task), "today": stats[task.id],
         "handoff": clone_handoff(task, listeners, states) if can_view else None}
        for task in tasks
    ]


@app.post("/api/clone-tasks")
def api_create_clone_task(data: CloneTaskCreate, request: Request):
    """创建克隆任务"""
    task_data = prepare_task_payload(
        new_task_channels(data),
        request,
    )
    task_data = validate_clone_task_message_range(task_data)

    try:
        task = create_clone_task(task_data)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    sync_result = sync_clone_task_to_listener_tasks(task)
    legacy_sync_result = sync_clone_task_to_channel_rules(task)

    request_reload_handlers()

    result = clone_task_to_dict(task)
    result["listener_sync"] = sync_result
    result["legacy_listener_sync"] = legacy_sync_result

    return result


@app.put("/api/clone-tasks/{task_id}")
def api_update_clone_task(task_id: int, data: CloneTaskUpdate, request: Request):
    """更新克隆任务"""
    existing_task = get_clone_task(task_id)
    if not existing_task:
        return {
            "message": "clone task not found",
        }
    require_task_owner(existing_task, request)
    update_data = prepare_task_payload(
        normalize_task_channels(data.dict(exclude_unset=True)),
        request,
        existing_task,
    )
    update_data = validate_clone_task_update_message_range(task_id, update_data)
    if clone_manager.is_running(task_id) or existing_task.status == "running":
        current = {
            "clone_limit": effective_clone_limit(existing_task),
            "start_message_url": existing_task.start_message_url or "",
            "end_message_url": existing_task.end_message_url or "",
            "source_channel": existing_task.source_channel,
        }
        if any(key in update_data and current[key] != update_data[key] for key in current):
            raise HTTPException(status_code=409, detail="克隆任务仍在执行，请停止并等待投递结束后再修改范围或上限")

    try:
        task = update_clone_task(
            task_id,
            update_data,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if not task:
        return {
            "message": "clone task not found",
        }

    sync_result = sync_clone_task_to_listener_tasks(task, previous=existing_task)
    legacy_sync_result = sync_clone_task_to_channel_rules(task)

    request_reload_handlers()

    result = clone_task_to_dict(task)
    result["listener_sync"] = sync_result
    result["legacy_listener_sync"] = legacy_sync_result

    return result


@app.delete("/api/clone-tasks/{task_id}")
def api_delete_clone_task(task_id: int, request: Request):
    """删除克隆任务"""
    from bot.clone_send_events import PendingDelivery

    require_task_owner(get_clone_task(task_id), request)
    if clone_manager.is_running(task_id):
        return {
            "ok": False,
            "message": "clone task is running, stop it before delete",
        }

    try:
        deleted = delete_clone_task(task_id)
    except PendingDelivery as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if not deleted:
        return {"ok": False, "message": "clone task not found"}

    request_reload_handlers()

    return {
        "ok": True,
        "message": "ok",
        **deleted,
    }


@app.post("/api/clone-tasks/{task_id}/start")
async def api_start_clone_task(task_id: int, request: Request):
    """开始克隆任务"""
    require_task_owner(get_clone_task(task_id), request)
    return await clone_manager.start(task_id)


@app.post("/api/clone-tasks/{task_id}/pause")
def api_pause_clone_task(task_id: int, request: Request):
    """暂停克隆任务"""
    require_task_owner(get_clone_task(task_id), request)
    return clone_manager.pause(task_id)


@app.post("/api/clone-tasks/{task_id}/resume")
async def api_resume_clone_task(task_id: int, request: Request):
    """继续克隆任务"""
    require_task_owner(get_clone_task(task_id), request)
    return await clone_manager.resume(task_id)


@app.post("/api/clone-tasks/{task_id}/stop")
async def api_stop_clone_task(task_id: int, request: Request):
    """停止克隆任务"""
    require_task_owner(get_clone_task(task_id), request)
    return await clone_manager.stop(task_id)


@app.post("/api/clone-tasks/{task_id}/reset")
def api_reset_clone_task(task_id: int, request: Request):
    """重置克隆进度"""
    from bot.clone_send_events import pending_delivery_message

    existing = require_task_owner(get_clone_task(task_id), request)
    if existing.status == "running" or clone_manager.is_running(task_id):
        raise HTTPException(status_code=409, detail="任务尚未停止，请等待当前投递结束后再重置进度")
    pending = pending_delivery_message(existing)
    if pending:
        raise HTTPException(status_code=409, detail=pending)
    task = update_clone_task(
        task_id,
        {
            "status": "idle",
            "last_message_id": 0,
            "clone_delivered_count": 0,
        },
    )

    if not task:
        return {
            "ok": False,
            "message": "clone task not found",
        }

    sync_result = sync_clone_task_to_listener_tasks(task)
    legacy_sync_result = sync_clone_task_to_channel_rules(task)

    request_reload_handlers()

    return {
        "ok": True,
        "message": "clone reset",
        "listener_sync": sync_result,
        "legacy_listener_sync": legacy_sync_result,
    }


@app.get("/api/clone-workers")
def api_clone_workers(request: Request):
    """查看当前真实运行中的 clone worker"""
    snapshot = clone_manager.snapshot()
    visible_ids = {int(task.id) for task in get_all_clone_tasks()}
    running_ids = [
        int(task_id)
        for task_id in snapshot.get("running_task_ids", [])
        if int(task_id) in visible_ids
    ]
    return {
        "running_task_ids": running_ids,
        "total_running": len(running_ids),
    }


@app.get("/api/settings/send")
def api_get_send_settings():
    ensure_default_settings()
    return get_send_settings()


@app.put("/api/settings/send")
def api_update_send_settings(data: SendSettingsUpdate):
    return update_send_settings(data.dict(exclude_unset=True))


@app.get("/api/settings/ai")
def api_get_ai_settings(response: Response = None):
    if response is not None:
        response.headers["Cache-Control"] = "private, no-store"
    return get_ai_settings()


@app.put("/api/settings/ai")
def api_update_ai_settings(data: AiSettingsUpdate, response: Response = None):
    if response is not None:
        response.headers["Cache-Control"] = "private, no-store"
    try:
        return update_ai_settings(data.model_dump(exclude_unset=True))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except IntegrityError:
        raise HTTPException(status_code=409, detail="配置已变更，请刷新后重试") from None
    except SQLAlchemyError:
        # Driver exceptions may contain bound values, including submitted keys.
        raise HTTPException(status_code=503, detail="无法确认保存结果，请刷新后核对") from None


@app.get("/api/ai/common-rules")
def api_get_ai_common_rules():
    return {"content": get_ai_common_rewrite_rules()}


@app.put("/api/ai/common-rules")
def api_update_ai_common_rules(data: AiCommonRulesUpdate):
    try:
        return update_ai_common_rewrite_rules(data.content)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/ai/prompts")
def api_list_ai_prompts():
    return list_ai_prompts()


@app.get("/api/ai/prompts/presets")
def api_ai_prompt_presets():
    from bot.ai_prompt_routing import prompt_presets
    return prompt_presets()


async def api_ai_rewrite_preview(data: AiRewritePreview):
    from bot.rewrite_comparison import RewriteComparison
    task = SimpleNamespace(ai_rewrite_enabled=True, ai_prompt_mode=data.prompt_mode,
                           ai_rewrite_provider=data.provider, ai_rewrite_model="",
                           ai_rewrite_max_chars=data.max_chars, ai_rewrite_ratio=data.rewrite_ratio,
                           owner_user_id=current_tenant_user_id())
    comparison = RewriteComparison(task, data.text)
    output, error = await comparison.rewrite(data.text)
    snapshot = await comparison.finish()
    return {"text": output if not error else "", "error": error, **comparison.details, **snapshot}


async def _preview_chunks(data, *, interval=10, deadline=600):
    # Leading whitespace keeps the proxy connection active while remaining
    # one JSON document for existing clients (which time out after 620s).
    from bot.logger import logger

    pending = asyncio.create_task(asyncio.wait_for(api_ai_rewrite_preview(data), deadline))
    try:
        while not pending.done():
            done, _ = await asyncio.wait({pending}, timeout=interval)
            if not done:
                yield b" "
        try:
            payload = JSONResponse(pending.result()).body
        except asyncio.TimeoutError:
            error = "试写等待超时，请缩短源文案后再试。源文案已保留。"
        except Exception as exc:
            logger.error("AI 试写处理失败 | provider=%s type=%s", data.provider, type(exc).__name__)
            error = "试写服务处理异常，请稍后再试。源文案已保留。"
        else:
            yield payload
            return
        yield JSONResponse({"text": "", "error": error, "rewrite_status": "failed"}).body
    finally:
        if not pending.done():
            pending.cancel()
        await asyncio.gather(pending, return_exceptions=True)


@app.post("/api/ai/prompts/preview")
async def stream_ai_rewrite_preview(data: AiRewritePreview):
    if not data.text.strip():
        raise HTTPException(status_code=422, detail="请输入源文案")
    return StreamingResponse(
        _preview_chunks(data), media_type="application/json",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@app.post("/api/ai/prompts")
def api_create_ai_prompt(data: AiPromptCreate):
    try:
        return create_ai_prompt(data.dict())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.put("/api/ai/prompts/{prompt_id}")
def api_update_ai_prompt(prompt_id: int, data: AiPromptUpdate):
    try:
        return update_ai_prompt(prompt_id, data.dict(exclude_unset=True))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/ai/prompts/{prompt_id}/default")
def api_set_default_ai_prompt(prompt_id: int):
    try:
        return set_default_ai_prompt(prompt_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/api/ai/prompts/{prompt_id}")
def api_delete_ai_prompt(prompt_id: int):
    try:
        return delete_ai_prompt(prompt_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# =========================
# Bot 分发端管理
# =========================

@app.get("/api/bots")
def api_get_bots():
    """获取 Bot 列表"""
    bots = get_all_bots()

    return [
        bot_to_dict(bot)
        for bot in bots
    ]


@app.post("/api/bots")
async def api_create_bot(data: BotCreate):
    """添加 Bot"""
    create_data = data.dict()
    create_data["token"] = str(create_data.get("token") or "").strip()
    token_profile = await validate_bot_token(create_data["token"])
    create_data.update(token_profile)
    bot = create_bot(create_data)

    return bot_to_dict(bot)


@app.put("/api/bots/{bot_id}")
async def api_update_bot(bot_id: int, data: BotUpdate):
    """更新 Bot"""
    existing_bot = get_bot(bot_id)
    if not existing_bot:
        return {
            "ok": False,
            "message": "bot not found",
        }

    update_data = data.dict(exclude_unset=True)
    if "token" in update_data:
        submitted_token = str(update_data.get("token") or "").strip()
        if not submitted_token or is_masked_secret(submitted_token):
            update_data.pop("token", None)
        else:
            token_profile = await validate_bot_token(submitted_token)
            update_data["token"] = submitted_token
            update_data.update(token_profile)

    bot = update_bot(bot_id, update_data)

    if not bot:
        return {
            "ok": False,
            "message": "bot not found",
        }

    return bot_to_dict(bot)


@app.get("/api/bots/{bot_id}/profile")
async def api_get_bot_profile(bot_id: int, request: Request = None):
    """从 Telegram 实时读取 Bot 默认语言公开资料。"""
    bot = get_profile_bot_or_404(bot_id)

    try:
        profile = await get_enriched_bot_profile(bot)
        profile = apply_profile_role_capabilities(profile, request)
        return bot_profile_response(bot_id, profile)
    except Exception as exc:
        detail = friendly_bot_api_error(exc, bot.token)
        update_bot_error(bot.id, detail)
        raise HTTPException(
            status_code=422 if bot_api_error_code(exc) == 401 else 502,
            detail=detail,
        ) from exc


@app.put(
    "/api/bots/{bot_id}/profile",
    dependencies=[Depends(require_bot_profile_admin)],
)
async def api_update_bot_profile(bot_id: int, data: BotProfileUpdate):
    """更新 Telegram Bot 默认语言名称、简介与短简介。"""
    bot = get_profile_bot_or_404(bot_id)
    update_data = validate_bot_profile_update(data)

    try:
        base_profile = await bot_update_public_profile(
            bot.token,
            name=update_data.get("name"),
            description=update_data.get("description"),
            short_description=update_data.get("short_description"),
        )
        profile = await get_enriched_bot_profile(bot, base_profile)
        return bot_profile_response(bot_id, profile)
    except BotProfilePartialUpdateError as exc:
        partial_profile = dict(exc.profile or {})
        if partial_profile:
            try:
                partial_profile = await get_enriched_bot_profile(
                    bot,
                    partial_profile,
                )
            except Exception:
                pass
        failed_fields = {
            field_name: safe_bot_profile_error(error, bot.token)
            for field_name, error in exc.failed_fields.items()
        }
        raise HTTPException(
            status_code=502,
            detail={
                "message": redact_sensitive_text(exc),
                "updated_fields": exc.updated_fields,
                "failed_fields": failed_fields,
                "profile": (
                    bot_profile_response(bot_id, partial_profile)["profile"]
                    if partial_profile
                    else {}
                ),
            },
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=safe_bot_profile_error(exc, bot.token),
        ) from exc


@app.post(
    "/api/bots/{bot_id}/profile/photo",
    dependencies=[Depends(require_bot_profile_admin)],
)
async def api_upload_bot_profile_photo(
    bot_id: int,
    photo: UploadFile = File(...),
):
    """上传 JPG、PNG 或 WebP，并转换为 Telegram 要求的静态 JPG。"""
    bot = get_profile_bot_or_404(bot_id)
    content = await photo.read(MAX_PROFILE_PHOTO_BYTES + 1)

    try:
        jpeg_content = await asyncio.to_thread(
            normalize_static_profile_photo,
            content,
            content_type=photo.content_type or "",
        )
    except ProfilePhotoValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    try:
        await bot_set_profile_photo(
            bot.token,
            jpeg_content,
            "profile.jpg",
        )
        profile = await get_enriched_bot_profile(bot)
        return bot_profile_response(bot_id, profile)
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=safe_bot_profile_error(exc, bot.token),
        ) from exc


@app.get("/api/bots/{bot_id}/profile/photo")
async def api_get_bot_profile_photo(bot_id: int):
    """代理下载当前头像，避免把带 Token 的 Telegram 文件地址交给前端。"""
    bot = get_profile_bot_or_404(bot_id)

    try:
        photo = await bot_download_profile_photo(bot.token)
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=safe_bot_profile_error(exc, bot.token),
        ) from exc

    if not photo:
        raise HTTPException(status_code=404, detail="Bot 当前没有头像")

    return Response(
        content=photo.get("content") or b"",
        media_type=(photo.get("content_type") or "image/jpeg").split(";", 1)[0],
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@app.delete(
    "/api/bots/{bot_id}/profile/photo",
    dependencies=[Depends(require_bot_profile_admin)],
)
async def api_delete_bot_profile_photo(bot_id: int):
    """移除 Telegram Bot 当前头像。"""
    bot = get_profile_bot_or_404(bot_id)

    try:
        await bot_remove_profile_photo(bot.token)
        profile = await get_enriched_bot_profile(bot)
        return bot_profile_response(bot_id, profile)
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=safe_bot_profile_error(exc, bot.token),
        ) from exc


@app.put(
    "/api/bots/{bot_id}/profile/commands",
    dependencies=[Depends(require_bot_profile_admin)],
)
async def api_update_bot_commands(bot_id: int, data: BotCommandsUpdate):
    """更新默认作用域、默认语言的 Bot 命令；空列表会删除该命令集。"""
    bot = get_profile_bot_or_404(bot_id)
    commands = validate_bot_commands(data)

    try:
        base_profile = await bot_set_commands(bot.token, commands)
        profile = await get_enriched_bot_profile(bot, base_profile)
        return bot_profile_response(bot_id, profile)
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=safe_bot_profile_error(exc, bot.token),
        ) from exc


@app.post(
    "/api/bots/{bot_id}/profile/description-photo",
    dependencies=[Depends(require_bot_profile_admin)],
)
async def api_upload_bot_description_photo(
    bot_id: int,
    photo: UploadFile = File(...),
):
    """通过 Bot 所有者账号和 BotFather 更新聊天空白页描述图片。"""
    bot = get_profile_bot_or_404(bot_id)
    content = await photo.read(MAX_PROFILE_PHOTO_BYTES + 1)

    try:
        jpeg_content = await asyncio.to_thread(
            normalize_static_profile_photo,
            content,
            content_type=photo.content_type or "",
        )
    except ProfilePhotoValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    try:
        username = await get_bot_username_or_error(bot)
        verified = await set_description_picture(
            visible_account_clients(),
            username,
            jpeg_content,
        )
        base_profile = await bot_get_public_profile(bot.token)
        profile = await get_enriched_bot_profile(
            bot,
            base_profile,
            verified,
        )
        return bot_profile_response(bot_id, profile)
    except BotProfileCapabilityError as exc:
        raise HTTPException(
            status_code=409,
            detail=safe_bot_profile_error(exc, bot.token),
        ) from exc
    except BotFatherFlowError as exc:
        raise HTTPException(
            status_code=502,
            detail=safe_bot_profile_error(exc, bot.token),
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=safe_bot_profile_error(exc, bot.token),
        ) from exc


@app.get("/api/bots/{bot_id}/profile/description-photo")
async def api_get_bot_description_photo(bot_id: int):
    """代理下载描述图片，不向前端暴露账号 session 或 Bot Token。"""
    bot = get_profile_bot_or_404(bot_id)

    try:
        username = await get_bot_username_or_error(bot)
        photo = await download_description_photo(
            visible_account_clients(),
            username,
        )
    except BotProfileCapabilityError as exc:
        raise HTTPException(
            status_code=409,
            detail=safe_bot_profile_error(exc, bot.token),
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=safe_bot_profile_error(exc, bot.token),
        ) from exc

    if not photo:
        raise HTTPException(status_code=404, detail="Bot 当前没有描述图片")

    return Response(
        content=photo.get("content") or b"",
        media_type=(photo.get("content_type") or "image/jpeg").split(";", 1)[0],
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@app.delete(
    "/api/bots/{bot_id}/profile/description-photo",
    dependencies=[Depends(require_bot_profile_admin)],
)
async def api_delete_bot_description_photo(bot_id: int):
    """通过 BotFather 的 /empty 流程移除描述图片。"""
    bot = get_profile_bot_or_404(bot_id)

    try:
        username = await get_bot_username_or_error(bot)
        verified = await set_description_picture(
            visible_account_clients(),
            username,
            None,
        )
        base_profile = await bot_get_public_profile(bot.token)
        profile = await get_enriched_bot_profile(
            bot,
            base_profile,
            verified,
        )
        return bot_profile_response(bot_id, profile)
    except BotProfileCapabilityError as exc:
        raise HTTPException(
            status_code=409,
            detail=safe_bot_profile_error(exc, bot.token),
        ) from exc
    except BotFatherFlowError as exc:
        raise HTTPException(
            status_code=502,
            detail=safe_bot_profile_error(exc, bot.token),
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=safe_bot_profile_error(exc, bot.token),
        ) from exc


@app.put(
    "/api/bots/{bot_id}/profile/privacy-policy",
    dependencies=[Depends(require_bot_profile_admin)],
)
async def api_update_bot_privacy_policy(
    bot_id: int,
    data: BotPrivacyPolicyUpdate,
):
    """更新 Bot 隐私政策 URL；空字符串通过 BotFather /empty 清除。"""
    bot = get_profile_bot_or_404(bot_id)
    url = validate_privacy_policy_url(data.url)

    try:
        username = await get_bot_username_or_error(bot)
        verified = await set_privacy_policy(
            visible_account_clients(),
            username,
            url,
        )
        base_profile = await bot_get_public_profile(bot.token)
        profile = await get_enriched_bot_profile(
            bot,
            base_profile,
            verified,
        )
        return bot_profile_response(bot_id, profile)
    except BotProfileCapabilityError as exc:
        raise HTTPException(
            status_code=409,
            detail=safe_bot_profile_error(exc, bot.token),
        ) from exc
    except BotFatherFlowError as exc:
        raise HTTPException(
            status_code=502,
            detail=safe_bot_profile_error(exc, bot.token),
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=safe_bot_profile_error(exc, bot.token),
        ) from exc


@app.delete(
    "/api/bots/{bot_id}/profile/privacy-policy",
    dependencies=[Depends(require_bot_profile_admin)],
)
async def api_delete_bot_privacy_policy(bot_id: int):
    """清除 Bot 隐私政策 URL。"""
    return await api_update_bot_privacy_policy(
        bot_id,
        BotPrivacyPolicyUpdate(url=""),
    )


@app.delete("/api/bots/{bot_id}")
def api_delete_bot(bot_id: int):
    """删除 Bot"""
    try:
        ok = delete_bot(bot_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    return {
        "ok": ok,
        "message": "ok" if ok else "bot not found",
    }


# =========================
# 目标频道绑定 Bot
# =========================

@app.get("/api/bot-bindings")
def api_get_bot_bindings():
    """获取目标频道 Bot 绑定列表"""
    bindings = get_all_bindings()

    return [
        bot_binding_to_dict(binding)
        for binding in bindings
    ]


def validate_channel_binding(values, existing=None):
    target = channel_identifier_key(values.get("target_channel", getattr(existing, "target_channel", None)))
    if not target:
        raise HTTPException(status_code=400, detail="请填写目标频道")
    if "target_channel" in values:
        values["target_channel"] = target
    enabled = values.get("enabled", getattr(existing, "enabled", True))
    bot_id = values.get("bot_id", getattr(existing, "bot_id", None))
    if not enabled and existing and bot_id == existing.bot_id:
        return
    bot = get_bot(bot_id)
    if not bot or not bot.enabled or not (bot.token or "").strip():
        raise HTTPException(status_code=400, detail="请选择当前账号已启用的 Bot")
    if not enabled:
        return
    if any(row.enabled and row.id != getattr(existing, "id", None)
           and channel_identifier_key(row.target_channel) == target for row in get_all_bindings()):
        raise HTTPException(status_code=400, detail="该频道已有启用的绑定，请编辑原绑定")


@app.post("/api/bot-bindings")
def api_create_bot_binding(data: BotBindingCreate):
    """创建目标频道 Bot 绑定"""
    values = data.dict()
    validate_channel_binding(values)
    binding = create_binding(values)

    return bot_binding_to_dict(binding)


@app.put("/api/bot-bindings/{binding_id}")
def api_update_bot_binding(binding_id: int, data: BotBindingUpdate):
    """更新目标频道 Bot 绑定"""
    update_data = data.dict(exclude_unset=True)

    existing = get_binding(binding_id)
    if not existing:
        raise HTTPException(status_code=404, detail="未找到频道绑定")
    validate_channel_binding(update_data, existing)
    binding = update_binding(binding_id, update_data)

    if not binding:
        return {
            "ok": False,
            "message": "binding not found",
        }

    return bot_binding_to_dict(binding)


@app.delete("/api/bot-bindings/{binding_id}")
def api_delete_bot_binding(binding_id: int):
    """删除目标频道 Bot 绑定"""
    ok = delete_binding(binding_id)

    return {
        "ok": ok,
        "message": "ok" if ok else "binding not found",
    }

@app.get("/api/bots/{bot_id}/test")
async def api_test_bot(bot_id: int):
    """测试 Bot Token 是否可用"""
    bot = get_bot(bot_id)

    if not bot:
        return {
            "ok": False,
            "message": "bot not found",
        }

    try:
        result = await bot_get_me(bot.token)
        profile = result.get("result") or {}
        username = profile.get("username") or ""
        update_bot(bot.id, {
            "username": username,
            "bot_link": f"https://t.me/{username}" if username else "",
            "last_error": "",
        })

        return {
            "ok": True,
            "message": "bot ok",
            "bot": result.get("result"),
        }

    except Exception as e:
        message = friendly_bot_api_error(e, bot.token)
        update_bot_error(bot.id, message)
        return {
            "ok": False,
            "message": message,
        }
    

@app.get("/api/control-alerts")
def api_control_alerts(
    status: str = "all",
    level: str = "all",
    module: str = "",
    q: str = "",
    limit: int = 100,
    offset: int = 0,
    grouped: bool = False,
):
    result = list_control_alerts(
        grouped=grouped,
        status=status,
        level=level,
        module=module,
        q=q,
        limit=limit,
        offset=offset,
    )
    return {
        "ok": True,
        **result,
        "stats": get_control_alert_stats(),
        "telegram_notifications_enabled": False,
    }


@app.post("/api/control-alerts/acknowledge-selected")
def api_acknowledge_selected_control_alerts(alert_ids: List[int]):
    count = acknowledge_all_control_alerts("web_admin", alert_ids=alert_ids)
    return {"ok": True, "message": f"已确认 {count} 条告警", "acknowledged_count": count}


@app.post("/api/control-alerts/acknowledge-all")
def api_acknowledge_all_control_alerts():
    count = acknowledge_all_control_alerts("web_admin")
    return {
        "ok": True,
        "message": f"已确认 {count} 条告警",
        "acknowledged_count": count,
    }


@app.post("/api/control-alerts/{alert_id}/acknowledge")
def api_acknowledge_control_alert(alert_id: int):
    alert = acknowledge_ack_alert(alert_id, "web_admin")
    if not alert:
        raise HTTPException(status_code=404, detail="告警不存在")
    return {
        "ok": True,
        "message": "告警已确认",
        "alert": alert,
    }


@app.post("/api/bots/{bot_id}/send-test")
async def api_bot_send_test(bot_id: int, data: BotSendTestRequest):
    """测试 Bot 是否能发送到目标频道"""
    bot = get_bot(bot_id)

    if not bot:
        return {
            "ok": False,
            "message": "bot not found",
        }

    if not data.chat_id:
        return {
            "ok": False,
            "message": "chat_id required",
        }

    try:
        result = await bot_send_text(
            token=bot.token,
            chat_id=data.chat_id,
            text=data.text or "Bot 测试发送",
        )

        return {
            "ok": True,
            "message": "send ok",
            "result": result.get("result"),
        }

    except Exception as e:
        return {
            "ok": False,
            "message": redact_sensitive_text(e),
        }
    
@app.get("/api/notify/test")
async def api_notify_test():
    alert = await send_control_alert(
        "系统告警测试",
        "这是一条后台系统告警测试，不会发送到 Telegram。",
        level="warning",
        context={
            "module": "系统告警",
            "alert_key": "system_alert_test",
        },
    )

    return {
        "ok": bool(alert),
        "message": "系统测试告警已创建" if alert else "系统测试告警创建失败",
        "alert": alert,
    }


def validate_clone_task_message_range(data: dict):
    start_url = (data.get("start_message_url") or "").strip()
    end_url = (data.get("end_message_url") or "").strip()

    try:
        validate_message_range(data.get("source_channel"), start_url, end_url,
                               owner_user_id=data.get("owner_user_id"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    data["start_message_url"] = start_url
    data["end_message_url"] = end_url

    return data


def validate_clone_task_update_message_range(task_id: int, data: dict):
    current = get_clone_task(task_id)

    if not current:
        return validate_clone_task_message_range(data)

    merged = {
        "source_channel": current.source_channel,
        "owner_user_id": current.owner_user_id,
        "start_message_url": getattr(current, "start_message_url", "") or "",
        "end_message_url": getattr(current, "end_message_url", "") or "",
    }
    merged.update(data)

    validate_clone_task_message_range(merged)

    if "start_message_url" in data:
        data["start_message_url"] = merged["start_message_url"]

    if "end_message_url" in data:
        data["end_message_url"] = merged["end_message_url"]

    return data
