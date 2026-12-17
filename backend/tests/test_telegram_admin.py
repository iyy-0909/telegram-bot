"""No live sessions, external requests or persistent business data."""
import asyncio
from datetime import datetime, timedelta
import json
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from telethon import types

from api import telegram_admin as admin
from auth.rate_limit import SlidingWindowRateLimiter
from auth.tenant import current_tenant_is_admin, tenant_scope
from db.models import Account, Base, UserAccount, UserSession


def request(owner=11, session=31, role="admin"):
    return SimpleNamespace(state=SimpleNamespace(
        current_user={"role": role, "id": owner}, user_session_id=session))


class TelegramAdminTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        self.session = sessionmaker(bind=engine)
        with self.session() as db:
            for user in [11, 12]:
                db.add(UserAccount(id=user, username=f"actor{user}", role="admin",
                                   password_hash="unused", status="active"))
                db.add(Account(id=user + 10, name="example", username=f"@example{user}",
                               owner_user_id=user, enabled=True, session_path=str(user)))
            for sid, owner in [(31, 11), (32, 12), (33, 11)]:
                db.add(UserSession(id=sid, user_id=owner, token_hash=str(sid),
                                   expires_at=datetime.utcnow() + timedelta(days=1)))
            db.commit()
        self.client = AsyncMock()
        self.client.is_connected = lambda: True
        self.client.get_me.return_value = types.User(id=500, username="example11")
        self.clients = {21: self.client}
        self.enterContext(tenant_scope(11, is_admin=True))
        self.enterContext(patch.object(admin, "SessionLocal", self.session))
        self.enterContext(patch.object(admin.account_manager, "get_client", self.clients.get))
        self.enterContext(patch.object(admin, "_pending", {}))
        self.enterContext(patch.object(admin, "_busy", set()))
        self.enterContext(patch.object(admin, "_rate", SlidingWindowRateLimiter()))
        self.op = admin.Operation(account_id=21, action="create_channel", params={"title": "Test"})
        self.req = request()

    async def denied(self, coro, code):
        with self.assertRaises(HTTPException) as cm:
            await coro
        self.assertEqual(cm.exception.status_code, code)
        return cm.exception.detail

    async def ticket(self):
        p = await admin.preview(self.op, self.req)
        self.assertEqual(p["mode"], "review")
        self.assertEqual(p["summary"]["title"], "Test")
        self.client.assert_not_awaited()
        return admin.Confirmation(ticket=p["ticket"])

    async def test_status_uses_existing_client(self):
        op = admin.Operation(account_id=21, action="status")
        result = await admin.preview(op, self.req)
        self.assertEqual(result["mode"], "read")
        self.assertEqual(result["result"]["telegram_user_id"], "500")
        self.assertTrue(current_tenant_is_admin())
        self.assertFalse(admin._pending)

    async def test_middleware_protects_all_three_admin_routes(self):
        from api import server

        async def post(path, role):
            body = json.dumps({"account_id": 21, "action": "status"}).encode()
            headers = [(b"content-type", b"application/json")]
            if role:
                headers.append((b"authorization", b"Bearer test-only"))
            scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
                     "method": "POST", "scheme": "http", "path": "/api/admin/telegram/" + path,
                     "query_string": b"", "headers": headers, "client": ("127.0.0.1", 9000),
                     "server": ("localhost", 80)}
            sent = []
            delivered = False

            async def receive():
                nonlocal delivered
                if delivered:
                    await asyncio.Event().wait()
                delivered = True
                return {"type": "http.request", "body": body}

            async def send(message):
                sent.append(message)

            with (tenant_scope(), patch.object(server, "is_legacy_admin_token", return_value=False),
                  patch.object(server, "get_user_by_session_token",
                               return_value=({"id": 11, "role": role}, 31))):
                await asyncio.wait_for(server.app(scope, receive, send), 5)
            return sent[0]["status"]

        for name in ("preview", "confirm", "cancel"):
            self.assertEqual(await post(name, None), 401)
            self.assertEqual(await post(name, "user"), 403)
        self.client.get_me.assert_not_awaited()
        self.assertEqual(await post("preview", "admin"), 200)
        self.client.get_me.assert_awaited_once()

    async def test_rejects_foreign_owner_session_and_non_admin(self):
        other = self.op.model_copy(update={"account_id": 22})
        await self.denied(admin.preview(other, self.req), 404)
        for req in [request(role="user"), request(session=None), request(session=32), request(owner=12)]:
            await self.denied(admin.preview(self.op, req), 403)
        with tenant_scope(11):
            await self.denied(admin.preview(self.op, self.req), 403)
        self.client.get_me.assert_not_awaited()

    async def test_session_bound_and_cancel(self):
        ticket = await self.ticket()
        await self.denied(admin.confirm(ticket, request(session=33)), 409)
        with tenant_scope(12, is_admin=True):
            await self.denied(admin.cancel(ticket, request(12, 32)), 409)
        await admin.cancel(ticket, self.req)
        await self.denied(admin.confirm(ticket, self.req), 409)
        self.client.assert_not_awaited()

    async def test_deduplicated_review_and_concurrent_confirm(self):
        ticket = await self.ticket()
        self.assertEqual(ticket, await self.ticket())
        chat = types.Channel(id=1000000999, title="Test", date=None, photo=None,
                             creator=True, broadcast=True, left=False)
        self.client.return_value = SimpleNamespace(chats=[chat])
        responses = await asyncio.gather(admin.confirm(ticket, self.req),
                                         admin.confirm(ticket, self.req), return_exceptions=True)
        self.assertEqual(responses[0]["result"]["status"], "created")
        self.assertEqual(responses[1].status_code, 409)
        self.client.assert_awaited_once()

    async def test_expired_ticket_and_changed_telegram_identity(self):
        ticket = await self.ticket()
        with patch.object(admin.time, "monotonic", return_value=10**12):
            await self.denied(admin.confirm(ticket, self.req), 409)
        second = await self.ticket()
        self.client.get_me.return_value = types.User(id=501, username="example11")
        await self.denied(admin.confirm(second, self.req), 409)
        self.client.assert_not_awaited()

    async def test_revoked_session_or_disabled_account(self):
        ticket = await self.ticket()
        with self.session() as db:
            db.get(UserSession, 31).revoked_at = datetime.utcnow()
            db.commit()
        await self.denied(admin.confirm(ticket, self.req), 403)
        with self.session() as db:
            db.get(Account, 21).enabled = False
            db.commit()
        await self.denied(admin.preview(self.op, request(session=33)), 404)
        self.client.assert_not_awaited()

    async def test_disconnect_mismatch_and_concurrent_reload(self):
        self.clients.clear()
        await self.denied(admin.preview(self.op, self.req), 409)
        self.clients[21] = self.client
        self.client.get_me.return_value = types.User(id=501, username="other_account")
        await self.denied(admin.preview(self.op, self.req), 409)

        async def reload_client():
            self.clients.clear()
            return types.User(id=500, username="example11")

        self.client.get_me.side_effect = reload_client
        await self.denied(admin.preview(self.op, self.req), 409)
        self.client.assert_not_awaited()

    async def test_no_raw_error_or_retry_when_outcome_unknown(self):
        ticket = await self.ticket()
        self.client.side_effect = TimeoutError("unsafe debug detail")
        detail = await self.denied(admin.confirm(ticket, self.req), 502)
        self.assertNotIn("unsafe", detail)
        await self.denied(admin.confirm(ticket, self.req), 409)
        self.client.assert_awaited_once()

    async def test_invalid_inputs(self):
        for data in [dict(account_id=True, action="status"), dict(account_id=0, action="status"),
                     dict(account_id=21, action="raw"), dict(account_id=21, action="status", extra=1)]:
            with self.assertRaises(ValidationError):
                admin.Operation(**data)
        with self.assertRaises(ValidationError):
            admin.Confirmation(ticket="a" * 31)
        op = admin.Operation(account_id=21, action="create_channel", params={"title": ""})
        await self.denied(admin.preview(op, self.req), 400)
        self.client.assert_not_awaited()

    async def test_account_busy_and_throttle(self):
        admin._busy.add(21)
        await self.denied(admin.preview(self.op, self.req), 409)
        admin._busy.clear()
        for _ in range(24):
            admin._rate.hit(("request", 11, 21), 24, 60)
        await self.denied(admin.preview(self.op, self.req), 429)
        self.client.get_me.assert_not_awaited()
