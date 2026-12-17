"""Explicit, owner-bound operations on the bot's already connected user clients."""
import asyncio
import hashlib
import json
import secrets
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from telethon.errors import FloodWaitError, RPCError

from accounts.manager import account_manager
from auth.rate_limit import RateLimitExceeded, SlidingWindowRateLimiter
from auth.runtime_access import evaluate_user_runtime_access
from auth.tenant import current_tenant_is_admin, current_tenant_user_id, tenant_scope
from bot import telegram_actions
from bot.logger import logger
from db.database import SessionLocal
from db.models import Account, UserAccount, UserSession

router = APIRouter(prefix="/api/admin/telegram")
_TTL = 300
_READ = frozenset(("status", "search", "dialogs", "inspect"))
_rate = SlidingWindowRateLimiter()


class Operation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    account_id: int = Field(gt=0, lt=2**63)
    action: Literal["status", "search", "dialogs", "inspect", "join", "create_channel",
                    "edit_channel", "edit_profile", "set_admin"]
    params: dict = Field(default_factory=dict, max_length=8)


class Confirmation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    ticket: str = Field(pattern=r"^[a-f0-9]{32}$")


@dataclass(frozen=True)
class Pending:
    actor: tuple[int, int]
    operation: Operation
    digest: str
    expires: float


# Only the single running bot process owns the live clients. Restarting it
# invalidates outstanding reviews. No access hashes, callbacks or sessions stored.
_pending: dict[str, Pending] = {}
_busy: set[int] = set()


def _actor(request):
    user = getattr(request.state, "current_user", None) or {}
    owner = current_tenant_user_id()
    session = getattr(request.state, "user_session_id", None)
    if (not owner or not current_tenant_is_admin() or user.get("role") != "admin"
            or user.get("id") != owner or not session):
        raise HTTPException(403, "请使用个人管理员账号登录")
    return owner, session


def _binding(actor, account_id):
    owner, session = actor
    with tenant_scope(owner), SessionLocal() as db:
        user = (db.query(UserAccount).join(UserSession, UserSession.user_id == UserAccount.id)
                .filter(UserAccount.id == owner, UserAccount.role == "admin",
                        UserSession.id == session, UserSession.revoked_at.is_(None),
                        UserSession.expires_at > datetime.utcnow()).first())
        if not user or not evaluate_user_runtime_access(user, "accounts").allowed:
            raise HTTPException(403, "当前后台身份或账号权限已失效")
        row = (db.query(Account.username).filter(Account.id == account_id,
               Account.owner_user_id == owner, Account.enabled.is_(True)).first())
        if not row:
            raise HTTPException(404, "账号不可用或不属于当前用户")
        username = (row[0] or "").strip().lstrip("@").casefold()
        if not username:
            raise HTTPException(409, "请先在账号管理核实该账号的用户名")
    client = account_manager.get_client(account_id)
    if not client or not client.is_connected():
        raise HTTPException(409, "该账号未连接，请先核实登录状态")
    return client, username


def _digest(operation, me, summary):
    payload = json.dumps([operation.model_dump(), me.id, summary], sort_keys=True,
                         separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(payload.encode()).hexdigest()


def _prune():
    now = time.monotonic()
    for key in [k for k, v in _pending.items() if v.expires <= now]:
        del _pending[key]


def _consume(actor, ticket):
    _prune()
    item = _pending.get(ticket)
    if not item or item.actor != actor:
        raise HTTPException(409, "待办不存在、已过期或身份不匹配")
    # No await between lookup and removal. Never retry a Telegram write on a
    # timeout, disconnect, duplicate confirmation or unexpected response.
    return _pending.pop(ticket)


def _review(actor, operation, digest):
    _prune()
    now = time.monotonic()
    for key, item in _pending.items():
        if item.actor == actor and item.digest == digest:
            return key, int(item.expires - now)
    if len(_pending) >= 128 or sum(i.actor == actor for i in _pending.values()) >= 12:
        raise HTTPException(429, "待办过多，请取消不需要的操作")
    key = secrets.token_hex(16)
    _pending[key] = Pending(actor, operation, digest, now + _TTL)
    return key, _TTL


async def _perform(actor, op, item, client, username):
    me = await client.get_me()
    if (not me or getattr(me, "bot", False) or not getattr(me, "id", None)
            or (me.username or "").casefold() != username):
        raise HTTPException(409, "在线身份与账号记录不匹配，请核实账号")
    summary, commit = await telegram_actions.prepare(client, me, op.action, op.params)
    current, current_name = _binding(actor, op.account_id)
    if current is not client or current_name != username:
        raise HTTPException(409, "账号或连接发生变化，请重新预检")
    base = {"ok": True, "account_id": op.account_id, "action": op.action}
    if op.action in _READ and commit is None and item is None:
        return {**base, "mode": "read", "result": summary}
    if not callable(commit) or op.action in _READ:
        raise HTTPException(409, "操作类型不匹配")
    digest = _digest(op, me, summary)
    if item is None:
        ticket, ttl = _review(actor, op, digest)
        return {**base, "mode": "review", "summary": summary, "ticket": ticket, "expires_in": ttl}
    if item.expires <= time.monotonic() or not secrets.compare_digest(digest, item.digest):
        raise HTTPException(409, "账号、目标、权限或待办状态有变化，请重新预检")
    _rate.hit(("write", actor[0], op.account_id), 6, 60)
    logger.info(f"用户号操作开始 | owner={actor[0]} account={op.account_id} action={op.action}")
    result = await commit()
    logger.info(f"用户号操作已返回 | owner={actor[0]} account={op.account_id} action={op.action}")
    return {**base, "mode": "executed", "result": result}


async def _run(actor, op, item=None):
    account_id = op.account_id
    client, username = _binding(actor, account_id)
    if account_id in _busy:
        raise HTTPException(409, "该账号正在处理另一项操作")
    _busy.add(account_id)
    try:
        _rate.hit(("request", actor[0], account_id), 24, 60)
        return await asyncio.wait_for(_perform(actor, op, item, client, username), timeout=45)
    except HTTPException:
        raise
    except telegram_actions.ActionError as exc:
        raise HTTPException(400, str(exc)) from None
    except RateLimitExceeded as exc:
        raise HTTPException(429, f"操作频繁，请等待 {exc.retry_after} 秒") from None
    except FloodWaitError as exc:
        raise HTTPException(429, f"Telegram 要求等待 {exc.seconds} 秒，请先核对操作结果") from None
    except RPCError:
        raise HTTPException(409, "Telegram 返回错误，请核对账号、权限和实际状态") from None
    except Exception as exc:
        logger.warning(f"用户号操作异常 | owner={actor[0]} account={account_id} "
                       f"action={op.action} error={type(exc).__name__}")
        raise HTTPException(502, "未获得完整结果，请先核对实际状态，勿自动重试") from None
    finally:
        _busy.discard(account_id)


@router.post("/preview")
async def preview(data: Operation, request: Request):
    actor = _actor(request)
    if len(json.dumps(data.params, ensure_ascii=False)) > 4096:
        raise HTTPException(400, "请求参数过长")
    return await _run(actor, data)


@router.post("/confirm")
async def confirm(data: Confirmation, request: Request):
    actor = _actor(request)
    item = _consume(actor, data.ticket)
    return await _run(actor, item.operation, item)


@router.post("/cancel")
async def cancel(data: Confirmation, request: Request):
    _consume(_actor(request), data.ticket)
    return {"ok": True, "mode": "cancelled"}
