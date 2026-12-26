"""Exercise both backend roles through the ASGI app with offline Telegram clients."""
import asyncio
import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from accounts import manager, session_storage
from api import server
from auth.tenant import tenant_scope
from bot import account_login
from db import crud, crud_account_inbox, crud_notification, crud_users, plan_requests
from db.models import (
    Account, AccountPrivatePeer, Base, NotificationAccountSetting, SystemSetting, UserAccount,
)


class AccountOwnershipTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        engine = create_engine(f"sqlite:///{root / 'test.db'}", connect_args={"check_same_thread": False})
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        self.sessions = sessionmaker(bind=engine, autoflush=False)
        for module in (crud, crud_users, crud_account_inbox, crud_notification, account_login, plan_requests, manager):
            self.enterContext(patch.object(module, "SessionLocal", self.sessions))
        self.enterContext(patch.object(session_storage, "SESSION_STORAGE_ROOT", root / "sessions"))
        self.enterContext(patch.object(server, "account_login_manager", account_login.AccountLoginManager()))
        self.runtime = manager.AccountManager()
        self.enterContext(patch.object(server, "account_manager", self.runtime))
        self.enterContext(patch.object(self.runtime, "_build_client", side_effect=lambda *_: SimpleNamespace(
            start=AsyncMock(), disconnect=AsyncMock(), is_connected=lambda: True, add_event_handler=Mock(),
        )))
        self.telegram = self.enterContext(patch.object(account_login, "TelegramClient"))
        client = AsyncMock()
        client.is_user_authorized.return_value = False
        client.get_me.return_value = SimpleNamespace(username="same_identity", phone="10000000000")
        self.telegram.return_value = client
        with self.sessions.begin() as db:
            for owner, role in [(1, "admin"), (2, "user")]:
                db.add(UserAccount(id=owner, username=f"operator{owner}", password_hash="unused",
                                   role=role, plan_tier="paid"))
        self.tokens = {owner: crud_users.create_user_session(owner)[0] for owner in (1, 2)}

    async def request(self, owner, method, path, data=None, expected=200, *, etag=None):
        headers = [(b"content-type", b"application/json"),
                   (b"authorization", f"Bearer {self.tokens[owner]}".encode())]
        if etag:
            headers.append((b"if-none-match", etag))
        scope = dict(type="http", asgi={"version": "3.0"}, http_version="1.1", method=method,
                     path="/api/" + path, scheme="http", query_string=b"", headers=headers,
                     server=("testserver", 80), client=("127.0.0.1", 9000))
        incoming = asyncio.Queue()
        incoming.put_nowait({"type": "http.request", "body": json.dumps(data).encode() if data else b""})
        messages = []

        async def send(message):
            messages.append(message)

        await asyncio.wait_for(server.app(scope, incoming.get, send), 10)
        raw = b"".join(m.get("body", b"") for m in messages)
        self.assertEqual(messages[0]["status"], expected, raw[:250])
        self.response_headers = dict(messages[0]["headers"])
        if expected == 304:
            self.assertEqual(raw, b"")
            return None
        return json.loads(raw)

    async def login(self, owner):
        start = await self.request(owner, "POST", "accounts/login/start",
                                   {"phone": "+10000000000", "name": f"owner{owner}"})
        verified = await self.request(owner, "POST", "accounts/login/verify",
                                      {"login_id": start["login_id"], "code": "12345"})
        self.assertTrue(verified["ok"])
        self.assertTrue(verified["runtime_loaded"])
        return verified["account"]["id"]

    async def test_inbox_conditional_get_and_explicit_read_only_for_owner(self):
        account_id = await self.login(2)
        account = crud_account_inbox.get_owned_account(account_id, 2)
        saved = crud_account_inbox.upsert_private_message(account=account, telegram_user_id=77,
                                                         telegram_message_id=301, text="example")
        path = f"accounts/{account_id}/private-chats"
        detail = f"{path}/{saved['peer_id']}"
        messages = detail + "/messages"
        body = {"message_id": saved["id"]}
        client = AsyncMock()
        client.return_value = SimpleNamespace(dialogs=[SimpleNamespace(
            unread_count=1, top_message=301, read_inbox_max_id=300, read_outbox_max_id=0)])
        from account_inbox.service import AccountInboxService
        service = AccountInboxService()
        self.enterContext(patch.object(server, "account_inbox_service", service))
        self.enterContext(patch.object(service, "_get_client", AsyncMock(return_value=client)))
        self.enterContext(patch.object(service, "_sync_history", AsyncMock()))
        self.enterContext(patch("account_inbox.service.get_owner_runtime_access", return_value=SimpleNamespace(allowed=True)))
        tags = {}
        for url in (path, messages):
            await self.request(2, "GET", url)
            self.assertIn(b"no-store", self.response_headers[b"cache-control"])
            tags[url] = self.response_headers[b"etag"]
            await self.request(2, "GET", url, expected=304, etag=tags[url])
            await self.request(1, "GET", url, expected=404, etag=tags[url])
        await self.request(1, "POST", detail + "/read", body, expected=404)
        await self.request(2, "POST", detail + "/read", {"message_id": 0}, expected=422)
        client.send_read_acknowledge.assert_not_awaited()
        for _ in range(2):
            self.assertTrue((await self.request(2, "POST", detail + "/read", body))["ok"])
        client.send_read_acknowledge.assert_awaited_once_with(77, max_id=301)
        updated = await self.request(2, "GET", messages, etag=tags[messages])
        self.assertTrue(updated["messages"][0]["is_read"])
        listing = await self.request(2, "GET", path, etag=tags[path])
        self.assertEqual(listing["items"][0]["unread_count"], 0)

    async def test_latest_inbox_account_includes_read_and_outgoing_messages(self):
        older, latest = datetime(2026, 1, 1), datetime(2026, 1, 2)
        with self.sessions.begin() as db:
            for account_id in (1, 2, 3):
                db.add(Account(id=account_id, owner_user_id=1, name="own", session_path=str(account_id)))
            for account_id, peer_id, unread, stamp in (
                (1, 11, 2, older), (1, 12, 1, older), (2, 21, 0, latest), (2, 22, 0, older), (3, 31, 0, older),
            ):
                db.add(AccountPrivatePeer(owner_user_id=1, account_id=account_id, telegram_user_id=str(peer_id),
                                          unread_count=unread, last_message_at=stamp))
        path = "accounts/1/private-chats"
        listing = await self.request(1, "GET", path)
        self.assertEqual(listing["latest_account_id"], 2)
        self.assertEqual(listing["unread_by_account"], {"1": 3})
        tag = self.response_headers[b"etag"]

        # A same-second outgoing message wins by account id and changes only the suggested account.
        crud_account_inbox.upsert_private_message(
            account=crud_account_inbox.get_owned_account(3, 1), telegram_user_id=31,
            telegram_message_id=1, direction="outgoing", sent_at=latest,
        )
        updated = await self.request(1, "GET", path, etag=tag)
        self.assertEqual(updated, {**listing, "latest_account_id": 3})

    async def test_latest_inbox_account_excludes_disabled_foreign_and_undated_peers(self):
        stamp = datetime(2026, 1, 2)
        with self.sessions.begin() as db:
            for account_id, owner, enabled in ((1, 1, True), (2, 1, False), (3, 2, True)):
                db.add(Account(id=account_id, owner_user_id=owner, enabled=enabled, name="account",
                               session_path=str(account_id)))
            for account_id, owner, peer_id in ((2, 1, 21), (3, 2, 31), (3, 1, 32), (1, 2, 12)):
                db.add(AccountPrivatePeer(owner_user_id=owner, account_id=account_id, telegram_user_id=str(peer_id),
                                          unread_count=1, last_message_at=stamp))
            db.add(AccountPrivatePeer(owner_user_id=1, account_id=1, telegram_user_id="11"))
        admin = await self.request(1, "GET", "accounts/1/private-chats")
        self.assertIsNone(admin["latest_account_id"])
        self.assertEqual(admin["unread_by_account"], {})
        self.assertEqual([row["telegram_user_id"] for row in admin["items"]], ["11"])
        member = await self.request(2, "GET", "accounts/3/private-chats")
        self.assertEqual(member["latest_account_id"], 3)
        self.assertEqual(member["unread_by_account"], {"3": 1})

    async def test_delete_then_another_owner_logs_in_to_the_same_identity(self):
        old_id = await self.login(1)
        previous = self.runtime.get_client(old_id)
        await self.request(1, "PUT", f"notification-settings/{old_id}", {"ntfy_url": "old", "enabled": True})
        await self.request(1, "DELETE", f"accounts/{old_id}")
        previous.disconnect.assert_awaited_once()
        self.assertIsNone(self.runtime.get_client(old_id))
        new_id = await self.login(2)
        current = self.runtime.get_client(new_id)
        self.assertGreater(new_id, old_id)
        self.assertFalse(crud_notification.get_notification_setting(new_id)["has_setting"])
        await self.request(2, "PUT", f"notification-settings/{new_id}", {"ntfy_url": "new", "enabled": True})
        with self.sessions.begin() as db:
            db.add(SystemSetting(owner_user_id=2, key=f"inbox_reply:{new_id}", value="keep"))

        for path in ("accounts", "options/accounts", "notification-settings"):
            self.assertEqual(await self.request(1, "GET", path), [])
        path = f"accounts/{new_id}"
        for suffix in ("impact", "private-chats", "reply-settings"):
            await self.request(1, "GET", f"{path}/{suffix}", expected=404)
        await self.request(1, "PUT", path, {"name": "changed", "enabled": False}, 404)
        await self.request(1, "PUT", f"notification-settings/{new_id}", {"ntfy_url": "other"}, 404)
        await self.request(1, "POST", "listener-tasks/check-source-subscription",
                           {"account_id": new_id, "source_channels": ["@example"]}, 404)
        await self.request(1, "DELETE", f"accounts/{old_id}", expected=404)
        await self.request(1, "DELETE", path, expected=404)
        current.disconnect.assert_not_awaited()
        self.assertIs(self.runtime.get_client(new_id), current)
        self.telegram.reset_mock()
        denied = await self.request(1, "POST", "accounts/login/start", {"account_id": new_id, "phone": ""})
        self.assertEqual(denied["code"], "account_not_found")
        self.telegram.assert_not_called()
        member, = await self.request(2, "GET", "accounts")
        self.assertEqual((member["id"], member["name"], member["is_default"]), (new_id, "owner2", True))
        self.assertTrue(member["enabled"])
        with self.sessions() as db:
            self.assertEqual(db.query(Account).one().owner_user_id, 2)
            self.assertEqual(db.query(SystemSetting).one().value, "keep")
        self.assertEqual(crud_notification.get_notification_setting(new_id)["ntfy_url"], "new")
        self.assertEqual(len((await self.request(1, "GET", "admin/users"))["items"]), 2)
        await self.request(2, "GET", "admin/users", expected=403)

    async def test_two_current_logins_do_not_merge_and_each_owner_keeps_a_default(self):
        admin_id = await self.login(1)
        member_id = await self.login(2)
        self.assertNotEqual(admin_id, member_id)
        self.assertEqual(await self.login(2), member_id)
        for owner, own_id, other_id in [(1, admin_id, member_id), (2, member_id, admin_id)]:
            own, = await self.request(owner, "GET", "options/accounts")
            self.assertEqual((own["id"], own["is_default"]), (own_id, True))
            await self.request(owner, "DELETE", f"accounts/{other_id}", expected=404)
        await self.request(1, "DELETE", f"accounts/{admin_id}")
        await self.request(2, "PUT", f"accounts/{member_id}", {"name": "still mine"})
        await self.request(2, "DELETE", f"accounts/{member_id}")

    def test_legacy_foreign_rows_are_invisible_to_background_workers_too(self):
        with self.sessions.begin() as db:
            db.add(Account(id=4, owner_user_id=2, name="new", session_path="new"))
            db.add(AccountPrivatePeer(id=7, owner_user_id=1, account_id=4, telegram_user_id="test"))
            # Simulate a pre-upgrade row without bypassing the ORM in application code.
            db.execute(NotificationAccountSetting.__table__.insert().values(
                owner_user_id=1, account_id=4, enabled=True, ntfy_url="old"))
        self.assertFalse(crud_notification.get_notification_setting(4, include_secret=True)["configured"])
        self.assertFalse(crud_notification.list_notification_settings()[0]["has_setting"])
        self.assertIsNone(crud_notification.update_notification_test_result(4, "failed", "test"))
        self.assertEqual(crud_account_inbox.get_private_chat_list(4, 2),
                         {"items": [], "unread_by_account": {}, "latest_account_id": None})
        self.assertIsNone(crud_account_inbox.get_private_peer(4, 7, 2))
        with tenant_scope(2), self.assertRaisesRegex(ValueError, "配置冲突"):
            crud_notification.upsert_notification_setting(4, "new", True)
        with self.sessions() as db:
            self.assertEqual(db.query(NotificationAccountSetting).one().ntfy_url, "old")
