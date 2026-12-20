"""Exercise the scheduler routes through the real ASGI auth and tenant middleware."""
import asyncio
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from api import server
from db import crud_scheduled_tasks, crud_users
from db.database import Base
from db.models import Account, AiPromptTemplate, ContentTemplate, BotAccount, MyChannel, ScheduledTask, UserAccount, UserSession


class ScheduledTasksApiTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        path = Path(directory) / "schedule.db"
        engine = create_engine(f"sqlite:///{path.as_posix()}", connect_args={"check_same_thread": False})
        self.addCleanup(engine.dispose)
        models = (Account, ContentTemplate, AiPromptTemplate, UserAccount, UserSession, BotAccount, MyChannel, ScheduledTask)
        Base.metadata.create_all(engine, tables=[model.__table__ for model in models])
        self.Session = sessionmaker(bind=engine, autoflush=False)
        for module in (crud_users, crud_scheduled_tasks):
            self.enterContext(patch.object(module, "SessionLocal", self.Session))

        with self.Session.begin() as db:
            for owner, tier in [(1, "paid"), (2, "paid"), (3, "free")]:
                db.add(Account(id=owner, owner_user_id=owner, name=f"采集{owner}", session_path="private-test-session"))
                db.add(UserAccount(id=owner, username=f"user{owner}", password_hash="unused", plan_tier=tier))
                db.add(BotAccount(id=owner, owner_user_id=owner, name=f"bot{owner}", token=f"private-test-{owner}"))
            db.flush()
            for channel, owner, bot, status in [
                (11, 1, 1, "enabled"), (12, 1, 1, "disabled"),
                (13, 1, None, "enabled"), (21, 2, 2, "enabled"),
            ]:
                db.add(MyChannel(
                    id=channel, owner_user_id=owner, bot_id=bot, status=status,
                    title=f"频道{channel}", chat_id=f"-10000000000{channel}",
                    bot_is_member=True, bot_is_admin=True, can_post_messages=True,
                ))
        self.tokens = {owner: crud_users.create_user_session(owner)[0] for owner in (1, 2, 3)}
        tomorrow = datetime.now(timezone(timedelta(hours=8))).date() + timedelta(days=1)
        self.payload = {
            "my_channel_id": 11, "content": "活动通知 🗓️\n请查看详情", "repeat": "once",
            "schedule_date": tomorrow.isoformat(), "send_time": "09:30", "end_time": "10:00",
            "buttons": [
                {"text": "查看详情", "url": "https://example.org/events?x=1&y=2"},
                {"text": "联系", "url": "tg://resolve?domain=example"},
            ],
            "enabled": True,
        }

    async def request(self, method="GET", suffix="", data=None, *, user=1, expected=200):
        # In-process ASGI requests keep the test offline and avoid an httpx dependency.
        headers = [(b"content-type", b"application/json")]
        if user:
            headers.append((b"authorization", f"Bearer {self.tokens[user]}".encode()))
        scope = {
            "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
            "method": method, "path": "/api/scheduled-tasks" + suffix, "scheme": "http",
            "query_string": b"", "headers": headers, "server": ("testserver", 80),
            "client": ("127.0.0.1", 9000),
        }
        incoming = asyncio.Queue()
        incoming.put_nowait({"type": "http.request", "body": json.dumps(data).encode() if data else b""})
        messages = []

        async def send(message):
            messages.append(message)

        await asyncio.wait_for(server.app(scope, incoming.get, send), 5)
        raw = b"".join(m.get("body", b"") for m in messages)
        self.assertNotIn(b"private-test-", raw)
        self.assertEqual(messages[0]["status"], expected, raw[:300])
        return json.loads(raw)

    async def test_auth_and_plan_apply_to_every_method(self):
        for method, suffix, data in [
            ("GET", "", None), ("POST", "", self.payload), ("PUT", "/1", self.payload),
            ("PATCH", "/1/enabled", {"enabled": False}), ("DELETE", "/1", None),
        ]:
            with self.subTest(method=method):
                await self.request(method, suffix, data, user=None, expected=401)
                error = await self.request(method, suffix, data, user=3, expected=403)
                self.assertEqual(error["required_features"], ["scheduled_tasks"])
        with self.Session.begin() as db:
            db.get(UserAccount, 1).access_expires_at = datetime(2000, 1, 1)
        self.assertEqual((await self.request(expected=403))["code"], "ACCESS_EXPIRED")

    async def test_create_edit_pause_resume_delete(self):
        listing = await self.request()
        self.assertEqual(listing["items"], [])
        self.assertEqual([c["id"] for c in listing["channels"]], [11])
        item = (await self.request("POST", data=self.payload))["item"]
        for field, value in self.payload.items():
            self.assertEqual(item[field], value)
        self.assertEqual(item["status"], "pending")
        self.assertEqual(item["next_run_at"], self.payload["schedule_date"] + " 09:30:00")
        self.assertEqual(item["channel_title"], "频道11")
        self.assertIsNone(item["last_status"])
        self.assertIsNone(item["last_message_id"])
        self.assertEqual((await self.request())["items"], [item])
        with self.Session() as db:
            saved = db.get(ScheduledTask, item["id"])
            self.assertEqual(saved.owner_user_id, 1)
            self.assertEqual(saved.next_run_at.isoformat(), self.payload["schedule_date"] + "T01:30:00")

        path = f"/{item['id']}"
        update = dict(self.payload, repeat="daily", send_time="18:15", end_time=None, buttons=[])
        updated = (await self.request("PUT", path, update))["item"]
        self.assertEqual(updated["next_run_at"], self.payload["schedule_date"] + " 18:15:00")
        self.assertEqual(updated["repeat"], "daily")
        self.assertEqual(updated["buttons"], [])
        for enabled, status in [(False, "paused"), (True, "pending")]:
            result = await self.request("PATCH", path + "/enabled", {"enabled": enabled})
            self.assertEqual(result["item"]["status"], status)
            self.assertEqual(result["item"]["enabled"], enabled)
            self.assertEqual((await self.request())["items"], [result["item"]])
        await self.request("DELETE", path)
        self.assertEqual((await self.request())["items"], [])

    async def test_paused_task_cannot_resume_after_bot_was_disabled(self):
        item = (await self.request("POST", data=dict(self.payload, enabled=False)))["item"]
        self.assertEqual(item["status"], "paused")
        with self.Session.begin() as db:
            db.get(BotAccount, 1).enabled = False
        self.assertEqual((await self.request())["channels"], [])
        path = f"/{item['id']}/enabled"
        await self.request("PATCH", path, {"enabled": True}, expected=400)
        self.assertEqual((await self.request())["items"][0]["status"], "paused")

    async def test_inflight_send_cannot_be_overwritten_paused_or_deleted(self):
        item = (await self.request("POST", data=self.payload))["item"]
        path = f"/{item['id']}"
        with self.Session.begin() as db:
            task = db.get(ScheduledTask, item["id"])
            task.status = "sending"
            task.claimed_at = datetime.now(timezone.utc).replace(tzinfo=None)
        await self.request("PUT", path, dict(self.payload, content="修改"), expected=409)
        await self.request("PATCH", path + "/enabled", {"enabled": False}, expected=409)
        await self.request("DELETE", path, expected=409)
        current = (await self.request())["items"][0]
        self.assertEqual(current["status"], "sending")
        self.assertEqual(current["content"], self.payload["content"])

    async def test_tenants_cannot_see_modify_or_bind_foreign_resources(self):
        item = (await self.request("POST", data=self.payload))["item"]
        path = f"/{item['id']}"
        other_listing = await self.request(user=2)
        self.assertEqual(other_listing["items"], [])
        self.assertEqual([c["id"] for c in other_listing["channels"]], [21])
        other_payload = dict(self.payload, my_channel_id=21)
        await self.request("PUT", path, other_payload, user=2, expected=404)
        await self.request("PATCH", path + "/enabled", {"enabled": False}, user=2, expected=404)
        await self.request("DELETE", path, user=2, expected=404)
        await self.request("POST", data=dict(other_payload, owner_user_id=2), expected=422)
        for channel_id in [12, 13, 21, 999]:
            invalid = dict(self.payload, my_channel_id=channel_id)
            await self.request("POST", data=invalid, expected=400)
            await self.request("PUT", path, invalid, expected=400)
        self.assertEqual((await self.request())["items"], [item])

    async def test_invalid_times_content_and_buttons_are_not_saved(self):
        await self.request("POST", data=dict(self.payload, repeat="weekly"), expected=422)
        for change in [
            {"schedule_date": "2000-01-01"}, {"schedule_date": "2030-02-30"},
            {"send_time": "24:00"}, {"end_time": "09:30"}, {"end_time": "09:29"},
            {"content": "   "}, {"content": "🙂" * 2049},
            {"buttons": [{"text": "", "url": "https://example.org"}]},
            {"buttons": [{"text": "长" * 65, "url": "https://example.org"}]},
            {"buttons": [{"text": "查看", "url": "javascript:alert(1)"}]},
            {"buttons": [{"text": "查看", "url": "https://"}]},
            {"buttons": [{"text": "查看", "url": "https://user@example.org"}]},
            {"buttons": [{"text": "查看", "url": "https://example.org"}] * 9},
        ]:
            with self.subTest(field=next(iter(change))):
                await self.request("POST", data={**self.payload, **change}, expected=400)
        self.assertEqual((await self.request())["items"], [])

    async def test_single_post_options_and_resource_isolation(self):
        opts = await self.request(suffix="/clone-options")
        self.assertEqual(opts["accounts"], [{"id": 1, "name": "采集1", "is_default": False}])
        await self.request(suffix="/clone-options", user=3, expected=403)
        settings = {"account_id": 1, "source_url": "https://t.me/c/567/123?single"}
        values = dict(self.payload, content="", clone=settings)
        saved = (await self.request("POST", data=values))["item"]
        self.assertEqual(saved["clone"]["source_url"], settings["source_url"])
        self.assertNotIn("enable_listener", saved["clone"])
        self.assertEqual((await self.request(user=2))["items"], [])
        for changes in (
            {"account_id": 2}, {"bot_id": 2}, {"additional_channel_ids": [21]}, {"additional_channel_ids": [11]},
            {"selected_link_template_group_id": 4}, {"ai_prompt_template_id": 9},
            {"source_url": "https://t.me/source"}, {"source_url": "https://t.me/abcde/1?comment=2"},
            {"source_url": "https://malicious.example/source/4"}, {"source_url": "https://t.me/c/1/0"},
        ):
            await self.request("POST", data=dict(values, clone={**settings, **changes}), expected=400)
        await self.request("POST", data=dict(values, content="不得同时发送"), expected=400)
        for field in ("enable_listener", "end_message_url", "targets", "bot_id"):
            await self.request("POST", data=dict(values, clone={**settings, field: True}), expected=422)
        await self.request("PATCH", f"/{saved['id']}/enabled", {"enabled": False})
        with self.Session.begin() as db:
            db.get(Account, 1).enabled = False
        await self.request("PATCH", f"/{saved['id']}/enabled", {"enabled": True}, expected=400)

    async def test_interval_validation_round_trip_edit_and_reset(self):
        data = dict(self.payload, repeat="interval", end_time=None, interval_minutes=90)
        item = (await self.request("POST", data=data))["item"]
        self.assertEqual(item["interval_minutes"], 90)
        self.assertEqual((await self.request())["items"], [item])
        self.assertEqual((await self.request(user=2))["items"], [])
        path = f"/{item['id']}"
        for invalid in (True, 0, -10, 1.5, "30", 2147483648):
            await self.request("PUT", path, dict(data, interval_minutes=invalid), expected=422)
        for invalid in (dict(data, end_time="12:00"), dict(data, interval_minutes=None),
                        dict(self.payload, interval_minutes=1)):
            await self.request("PUT", path, invalid, expected=400)
        self.assertEqual((await self.request())["items"], [item])
        updated = (await self.request("PUT", path, dict(data, interval_minutes=2880)))["item"]
        self.assertEqual(updated["interval_minutes"], 2880)
        once = (await self.request("PUT", path, self.payload))["item"]
        self.assertIsNone(once["interval_minutes"])
        self.assertEqual(once["repeat"], "once")
