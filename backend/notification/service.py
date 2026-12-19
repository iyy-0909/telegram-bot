import asyncio
from contextlib import suppress
from datetime import datetime, timezone
from time import monotonic

from telethon import events

from auth.runtime_access import RuntimeAccessDecision, get_owner_runtime_access
from bot.logger import logger
from db.crud_notification import get_notification_setting
from db.database import SessionLocal
from db.models import Account
from notification.config import NotificationConfig
from notification.bark_client import BarkClient, telegram_link
from notification.client import create_push_client
from notification.formatter import (
    entity_display_name,
    entity_username,
    render_notification,
    message_summary,
    notification_priority,
)
from notification.membership import is_chat_member
from notification.mute import is_chat_muted


def load_account_notification_runtime_access(account_id: int):
    """Load the account owner and evaluate notification access from fresh state."""
    db = SessionLocal()
    try:
        account = (
            db.query(Account)
            .filter(Account.id == int(account_id))
            .first()
        )
        if account is None:
            return RuntimeAccessDecision(
                False,
                "account_missing",
                None,
                "notifications",
            )
        owner_user_id = getattr(account, "owner_user_id", None)
        if not account.enabled:
            return RuntimeAccessDecision(
                False,
                "account_disabled",
                int(owner_user_id) if owner_user_id else None,
                "notifications",
            )
        return get_owner_runtime_access(
            owner_user_id,
            "notifications",
            db=db,
        )
    finally:
        db.close()


class NotificationService:
    def __init__(
        self,
        config=None,
        ntfy_client=None,
        setting_loader=None,
        access_loader=None,
    ):
        self.config = config or NotificationConfig.from_env()
        self.ntfy_client = ntfy_client
        self.setting_loader = setting_loader or (
            lambda account_id: get_notification_setting(account_id, include_secret=True)
        )
        self.access_loader = access_loader or load_account_notification_runtime_access
        self.account_manager = None
        self.registrations = {}
        self.sync_task = None
        self.account_titles = {}
        self.membership_cache = {}
        self.membership_cache_seconds = 300

    def start(self, account_manager):
        self.account_manager = account_manager
        if self.sync_task and not self.sync_task.done():
            return

        self.sync_task = asyncio.create_task(self._sync_loop())
        logger.info(
            "消息通知模块已启动 | "
            f"only_unmuted={self.config.only_unmuted}"
        )

    async def resolve_push_client(self, account_id: int):
        setting = await asyncio.to_thread(self.setting_loader, account_id)
        if setting and setting["has_setting"]:
            if not setting["enabled"]:
                return None, "account_notification_disabled", {}
            if not setting["account_enabled"]:
                return None, "account_disabled", {}
            if not setting["configured"]:
                return None, "address_not_configured", {}
            return create_push_client(self.config, setting), "", setting

        return None, "address_not_configured", {}

    async def stop(self):
        if self.sync_task:
            self.sync_task.cancel()
            with suppress(asyncio.CancelledError):
                await self.sync_task
            self.sync_task = None
        self._clear_registrations()

    async def _sync_loop(self):
        while True:
            try:
                self.sync_clients()
            except Exception as exc:
                logger.exception(f"ntfy 账号监听同步失败 | error={exc}")
            await asyncio.sleep(self.config.sync_interval)

    def _load_runtime_access(self, account_id: int):
        try:
            decision = self.access_loader(int(account_id))
        except Exception:
            logger.warning(
                "ntfy runtime access check failed closed | "
                f"account_id={account_id} | reason=access_check_error"
            )
            return RuntimeAccessDecision(
                False,
                "access_check_error",
                None,
                "notifications",
            )
        if not isinstance(decision, RuntimeAccessDecision) and not hasattr(
            decision,
            "allowed",
        ):
            logger.warning(
                "ntfy runtime access check failed closed | "
                f"account_id={account_id} | reason=invalid_access_decision"
            )
            return RuntimeAccessDecision(
                False,
                "invalid_access_decision",
                None,
                "notifications",
            )
        return decision

    async def _load_runtime_access_async(self, account_id: int):
        return await asyncio.to_thread(self._load_runtime_access, account_id)

    def _remove_registration(self, account_id: int, *, expected_client=None):
        registration = self.registrations.get(account_id)
        if registration is None:
            return False
        client, handler, builder = registration
        if expected_client is not None and client is not expected_client:
            return False
        with suppress(Exception):
            client.remove_event_handler(handler, builder)
        self.registrations.pop(account_id, None)
        self.account_titles.pop(account_id, None)
        for cache_key in tuple(self.membership_cache):
            if cache_key[0] == account_id:
                self.membership_cache.pop(cache_key, None)
        return True

    def _deny_runtime_access(self, account_id: int, decision, *, client=None):
        self._remove_registration(account_id, expected_client=client)
        logger.info(
            "ntfy notification blocked by runtime access | "
            f"account_id={account_id} | reason={decision.reason}"
        )

    def sync_clients(self):
        clients = dict(getattr(self.account_manager, "clients", {}) or {})
        access_decisions = {
            account_id: self._load_runtime_access(account_id)
            for account_id in clients
        }

        for account_id, (old_client, handler, builder) in list(self.registrations.items()):
            decision = access_decisions.get(account_id)
            if (
                clients.get(account_id) is old_client
                and decision is not None
                and decision.allowed
            ):
                continue
            self._remove_registration(account_id)
            if decision is not None and not decision.allowed:
                logger.info(
                    "ntfy Telegram listener removed by runtime access | "
                    f"account_id={account_id} | reason={decision.reason}"
                )

        for account_id, client in clients.items():
            decision = access_decisions[account_id]
            if not decision.allowed:
                logger.info(
                    "ntfy Telegram listener not registered by runtime access | "
                    f"account_id={account_id} | reason={decision.reason}"
                )
                continue
            registration = self.registrations.get(account_id)
            if registration and registration[0] is client:
                continue

            builder = events.NewMessage(incoming=True)

            async def handler(event, current_account_id=account_id):
                await self.handle_event(current_account_id, event)

            client.add_event_handler(handler, builder)
            self.registrations[account_id] = (client, handler, builder)
            logger.info(f"ntfy Telegram 消息监听已注册 | account_id={account_id}")

    def _clear_registrations(self):
        for client, handler, builder in self.registrations.values():
            with suppress(Exception):
                client.remove_event_handler(handler, builder)
        self.registrations.clear()
        self.account_titles.clear()
        self.membership_cache.clear()

    async def _notification_title(self, account_id: int, client) -> str:
        cached = self.account_titles.get(account_id)
        if cached:
            return cached

        try:
            me = await client.get_me()
            username = str(getattr(me, "username", "") or "").strip().lstrip("@")
        except Exception as exc:
            logger.warning(
                "ntfy 获取账号用户名失败 | "
                f"account_id={account_id} | error={exc}"
            )
            username = ""

        title = f"@{username}" if username else f"Telegram账号 {account_id}"
        self.account_titles[account_id] = title
        return title

    async def _is_joined_chat(self, account_id: int, event, chat) -> bool:
        if getattr(event, "is_private", False):
            return True

        if not (
            getattr(event, "is_group", False)
            or getattr(event, "is_channel", False)
        ):
            return True

        if getattr(chat, "left", False) or getattr(chat, "deactivated", False):
            return False

        chat_id = getattr(event, "chat_id", None)
        cache_key = (account_id, chat_id)
        cached = self.membership_cache.get(cache_key)
        now = monotonic()
        if cached and cached[0] > now:
            return cached[1]

        joined = await is_chat_member(event.client, chat)
        self.membership_cache[cache_key] = (
            now + self.membership_cache_seconds,
            joined,
        )
        return joined

    async def handle_event(self, account_id: int, event):
        runtime_access = await self._load_runtime_access_async(account_id)
        if not runtime_access.allowed:
            self._deny_runtime_access(
                account_id,
                runtime_access,
                client=getattr(event, "client", None),
            )
            return

        message = event.message
        chat_id = getattr(event, "chat_id", None)
        message_id = getattr(message, "id", None)
        source = (
            "private" if getattr(event, "is_private", False)
            else "group" if getattr(event, "is_group", False)
            else "channel" if getattr(event, "is_channel", False)
            else "unknown"
        )

        provider = "消息"
        try:
            client, skip_reason, setting = await self.resolve_push_client(account_id)
            if not client:
                logger.info(
                    f"通知未发送 | reason={skip_reason} | account_id={account_id} | "
                    f"source={source} | chat_id={chat_id} | message_id={message_id}"
                )
                return
            provider = "Bark" if isinstance(client, BarkClient) else "ntfy"
            chat = await event.get_chat()
            sender = await event.get_sender()
            # In a private chat the peer can be the only available sender entity.
            if getattr(sender, "bot", False) or (
                source == "private" and getattr(chat, "bot", False)
            ):
                return

            chat_title = entity_display_name(chat, fallback=str(chat_id or "-"))
            username = entity_username(sender)
            if username == "-":
                username = entity_username(chat)

            try:
                joined = await self._is_joined_chat(account_id, event, chat)
            except Exception as exc:
                logger.warning(
                    f"{provider} 通知未发送 | reason=membership_check_error | "
                    f"account_id={account_id} | source={source} | chat_id={chat_id} | "
                    f"message_id={message_id} | error={exc}"
                )
                return
            if not joined:
                logger.info(
                    f"{provider} 通知未发送 | reason=not_participant | "
                    f"account_id={account_id} | source={source} | "
                    f"chat={chat_title} | chat_id={chat_id} | message_id={message_id}"
                )
                return

            if self.config.only_unmuted:
                try:
                    input_peer = None
                    get_input_chat = getattr(event, "get_input_chat", None)
                    if callable(get_input_chat):
                        input_peer = await get_input_chat()
                    muted = await is_chat_muted(
                        event.client,
                        chat,
                        input_peer=input_peer,
                    )
                except Exception as exc:
                    logger.warning(
                        f"{provider} 通知未发送 | reason=notify_settings_error | "
                        f"account_id={account_id} | source={source} | chat_id={chat_id} | "
                        f"message_id={message_id} | error={exc}"
                    )
                    return
                if muted:
                    logger.info(
                        f"{provider} 通知未发送 | reason=mute | "
                        f"account_id={account_id} | source={source} | "
                        f"chat={chat_title} | chat_id={chat_id} | message_id={message_id}"
                    )
                    return

            sent_at = getattr(message, "date", None) or datetime.now(timezone.utc)
            title, body = render_notification(
                setting,
                account=await self._notification_title(account_id, event.client),
                sender=entity_display_name(sender, fallback=username),
                source=source,
                chat_title=chat_title,
                username=username,
                text=message_summary(message),
                sent_at=sent_at,
            )
            priority = notification_priority(event)
            runtime_access = await self._load_runtime_access_async(account_id)
            if not runtime_access.allowed:
                self._deny_runtime_access(
                    account_id,
                    runtime_access,
                    client=getattr(event, "client", None),
                )
                return
            options = {"link": telegram_link(event, chat)} if isinstance(client, BarkClient) else {}
            status = await client.publish(
                title=title,
                message=body,
                priority=priority,
                **options,
            )
            logger.info(
                f"{provider} 通知已发送 | "
                f"account_id={account_id} | source={source} | chat={chat_title} | "
                f"chat_id={chat_id} | message_id={message_id} | "
                f"priority={priority} | {provider}_status={status}"
            )
        except Exception as exc:
            status = getattr(exc, "status_code", "-")
            logger.exception(
                f"{provider} 通知发送失败 | "
                f"account_id={account_id} | source={source} | chat_id={chat_id} | "
                f"message_id={message_id} | {provider}_status={status} | error={exc}"
            )


notification_service = NotificationService()


def start_notification_service(account_manager):
    notification_service.start(account_manager)
    return notification_service
