import asyncio
import os
from contextlib import suppress

from telethon import events

from accounts.manager import account_manager
from auth.runtime_access import get_owner_runtime_access
from bot.grok_rewriter import PROVIDERS, _request_completion, normalize_ai_output
from bot.logger import logger
from db.crud_account_inbox import (
    get_owned_account,
    get_private_peer,
    list_private_messages,
    upsert_private_message,
)
from db.crud_settings import get_ai_provider_config, get_default_ai_provider
from db.database import SessionLocal
from db.models import Account


class AccountInboxService:
    def __init__(self, sync_interval=5):
        self.sync_interval = sync_interval
        self.account_manager = None
        self.registrations = {}
        self.sync_task = None

    def start(self, manager):
        self.account_manager = manager
        if self.sync_task and not self.sync_task.done():
            return
        self.sync_task = asyncio.create_task(self._sync_loop())
        logger.info("账号私信收件箱已启动")

    async def _sync_loop(self):
        while True:
            try:
                self.sync_clients()
            except Exception:
                logger.exception("账号私信监听同步失败")
            await asyncio.sleep(self.sync_interval)

    def sync_clients(self):
        clients = dict(getattr(self.account_manager, "clients", {}) or {})
        for account_id, (old_client, handler, builder) in list(self.registrations.items()):
            if clients.get(account_id) is old_client:
                continue
            with suppress(Exception):
                old_client.remove_event_handler(handler, builder)
            self.registrations.pop(account_id, None)

        for account_id, client in clients.items():
            current = self.registrations.get(account_id)
            if current and current[0] is client:
                continue
            builder = events.NewMessage(incoming=True)

            async def handler(event, current_account_id=account_id):
                await self.handle_event(current_account_id, event)

            client.add_event_handler(handler, builder)
            self.registrations[account_id] = (client, handler, builder)

    async def handle_event(self, account_id, event):
        if not getattr(event, "is_private", False):
            return
        message = getattr(event, "message", None)
        sender = await event.get_sender()
        if not sender or getattr(sender, "bot", False) or getattr(sender, "is_self", False):
            return
        telegram_user_id = str(getattr(sender, "id", "") or "")
        message_id = getattr(message, "id", None)
        if not telegram_user_id or not message_id:
            return

        account = self._get_account(account_id)
        if not account or not account.enabled:
            return
        access = get_owner_runtime_access(account.owner_user_id, "accounts")
        if not access.allowed:
            return
        first_name = getattr(sender, "first_name", "") or ""
        last_name = getattr(sender, "last_name", "") or ""
        username = getattr(sender, "username", "") or ""
        display_name = " ".join(item for item in (first_name, last_name) if item).strip()
        text = getattr(message, "message", "") or ""
        if not text and getattr(message, "media", None):
            text = "[媒体消息]"
        upsert_private_message(
            account=account,
            telegram_user_id=telegram_user_id,
            telegram_message_id=message_id,
            text=text,
            direction="incoming",
            sender_name=display_name or username or telegram_user_id,
            username=username,
            first_name=first_name,
            last_name=last_name,
            sent_at=getattr(message, "date", None),
        )

    @staticmethod
    def _get_account(account_id):
        db = SessionLocal()
        try:
            return db.query(Account).filter(Account.id == int(account_id)).first()
        finally:
            db.close()

    async def send_message(self, account_id, peer_id, text, owner_user_id=None):
        account = get_owned_account(account_id, owner_user_id)
        if not account:
            raise ValueError("Telegram 账号不存在或无权访问")
        peer = get_private_peer(account_id, peer_id, owner_user_id)
        if not peer:
            raise ValueError("私信联系人不存在或无权访问")
        client = self.account_manager.get_client(int(account_id)) if self.account_manager else None
        if client is None:
            await account_manager.load_account(int(account_id))
            client = account_manager.get_client(int(account_id))
        if client is None:
            raise ValueError("Telegram 账号当前未连接，请先检查账号登录状态")
        result = await client.send_message(int(peer.telegram_user_id), text.strip())
        message_id = getattr(result, "id", None)
        if not message_id:
            raise ValueError("Telegram 未返回消息编号，消息可能未发送")
        return upsert_private_message(
            account=account,
            telegram_user_id=peer.telegram_user_id,
            telegram_message_id=message_id,
            text=text.strip(),
            direction="outgoing",
            sender_name=account.name,
            sent_at=getattr(result, "date", None),
        )

    async def generate_ai_reply(self, account_id, peer_id, owner_user_id=None):
        account = get_owned_account(account_id, owner_user_id)
        if not account:
            raise ValueError("Telegram 账号不存在或无权访问")
        data = list_private_messages(account_id, peer_id, owner_user_id, limit=20)
        if not data:
            raise ValueError("私信联系人不存在或无权访问")
        incoming = [item for item in data["messages"] if item["direction"] == "incoming" and item["text"]]
        if not incoming:
            raise ValueError("当前对话没有可供 AI 参考的对方消息")

        provider_name = get_default_ai_provider(account.owner_user_id)
        provider = PROVIDERS.get(provider_name)
        config = get_ai_provider_config(provider_name, account.owner_user_id) or {}
        api_key = config.get("api_key")
        if not provider or not api_key:
            raise ValueError("请先在 AI 设置中配置可用的 API Key")
        model = config.get("model") or provider["default_model"]
        transcript = "\n".join(
            f"{'客户' if item['direction'] == 'incoming' else '我'}：{item['text']}"
            for item in data["messages"][-12:]
        )
        prompt = (
            "你正在帮助运营人员回复 Telegram 私聊。请根据最近对话生成一条自然、简短、明确的中文回复。"
            "不要解释过程，不要添加称呼或引号，不要编造对话中没有的事实。只返回可以直接发送的回复正文。\n\n"
            f"最近对话：\n{transcript}"
        )
        api_url = os.getenv(provider.get("base_url_env", ""), provider.get("default_url", ""))
        raw, error = await _request_completion(
            api_url,
            api_key,
            {
                "model": model,
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0.5,
                "max_completion_tokens": 500,
            },
        )
        if error:
            raise ValueError(f"AI 请求失败：{error}")
        draft = normalize_ai_output(raw).strip()
        if not draft:
            raise ValueError("AI 没有生成可发送的回复")
        return {"draft": draft, "provider": provider_name, "model": model}


account_inbox_service = AccountInboxService()


def start_account_inbox_service(manager=None):
    account_inbox_service.start(manager or account_manager)
    return account_inbox_service
