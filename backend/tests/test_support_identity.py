"""Only in-memory accounts and simulated Telegram polling."""
import asyncio
from datetime import datetime
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from sqlalchemy import create_engine

from auth.tenant import tenant_scope
from bot import support_bot
from db import crud_support
from db.database import SessionLocal
from db.models import Base, BotAccount, SupportBot


class SupportIdentityTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        engine = create_engine("sqlite:///:memory:")
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        self.enterContext(patch.dict(SessionLocal.kw, bind=engine))
        with SessionLocal.begin() as db:
            db.add_all([
                BotAccount(id=1, owner_user_id=1, name="first", token="fake-first"),
                BotAccount(id=2, owner_user_id=2, name="other", token="fake-other"),
                BotAccount(id=3, owner_user_id=1, name="off", token="fake-off", enabled=False),
            ])
        self.enterContext(tenant_scope(1))
        self.item_id = crud_support.create_support_bot({"bot_id": 1, "polling_enabled": True})["id"]

    def config(self):
        return crud_support.get_support_bot_config(self.item_id)

    def update(self, **data):
        return crud_support.update_support_bot(self.item_id, data)

    def test_midnight_survives_creation_edit_serialization_and_runtime(self):
        for start, end, boundaries in [
            (0, 8, [(23, 59, True), (0, 0, False), (7, 59, False), (8, 0, True), (9, 0, True)]),
            (18, 0, [(17, 59, True), (18, 0, False), (23, 59, False), (0, 0, True), (8, 0, True)]),
            (9, 22, [(8, 59, True), (9, 0, False), (21, 59, False), (22, 0, True)]),
            (22, 6, [(21, 59, True), (22, 0, False), (0, 0, False), (5, 59, False), (6, 0, True)]),
        ]:
            with self.subTest(start=start, end=end):
                hours = dict(business_hours_enabled=True, business_start_hour=start, business_end_hour=end)
                created = crud_support.create_support_bot({"bot_id": 1, **hours})
                for saved in (created, self.update(**hours), self.config()):
                    self.assertEqual((saved["business_start_hour"], saved["business_end_hour"]), (start, end))
                settings = support_bot.support_bot_settings(self.config())
                self.assertEqual((settings["business_start_hour"], settings["business_end_hour"]), (str(start), str(end)))
                with patch.object(support_bot, "datetime") as clock:
                    for hour, minute, outside in boundaries:
                        clock.now.return_value = datetime(2026, 1, 1, hour, minute)
                        for values in (settings, hours):
                            self.assertEqual(support_bot.is_outside_business_hours(values), outside, (hour, minute))
                self.assertFalse(support_bot.is_outside_business_hours({**hours, "business_hours_enabled": False}))

    def test_legacy_hours_keep_zero_and_apply_defaults_only_for_missing_values(self):
        for start, end in [(0, 8), (18, 0)]:
            crud_support.set_support_setting("business_start_hour", start)
            crud_support.set_support_setting("business_end_hour", end)
            legacy = crud_support.legacy_settings_to_support_bot_data(1)
            self.assertEqual((legacy["business_start_hour"], legacy["business_end_hour"]), (start, end))
        for config in ({}, {"business_start_hour": None, "business_end_hour": ""}):
            settings = support_bot.support_bot_settings(config)
            self.assertEqual((settings["business_start_hour"], settings["business_end_hour"]), ("9", "22"))

    def test_identity_switch_is_exclusive_and_greeting_edits_preserve_identity(self):
        self.update(welcome_message="欢迎")
        self.assertEqual(support_bot.get_token_for_support_bot(self.config()), "fake-first")
        item = self.update(bot_id=None, bot_token="fake-independent")
        self.assertIsNone(item["bot_id"])
        self.assertTrue(item["has_bot_token"])
        self.assertNotIn("fake-independent", str(item))
        for enabled in (False, True):
            with SessionLocal.begin() as db:
                db.get(BotAccount, 1).enabled = enabled
            self.update(welcome_message="只修改欢迎语")
            self.assertEqual(support_bot.get_token_for_support_bot(self.config()), "fake-independent")
        self.update(bot_id=None, bot_token="******")
        self.assertEqual(self.config()["bot_token"], "fake-independent")
        self.update(bot_token="fake-replacement")
        self.assertEqual(self.config()["bot_token"], "fake-replacement")
        self.update(bot_id=1)
        with SessionLocal() as db:
            self.assertEqual(db.get(SupportBot, self.item_id).bot_token, "")
        self.assertEqual(support_bot.get_token_for_support_bot(self.config()), "fake-first")

    def test_rejects_foreign_disabled_ambiguous_or_empty_changes_atomically(self):
        for values in ({"bot_id": 2}, {"bot_id": 3}, {"bot_id": 99}, {"bot_id": 0},
                       {"bot_token": "fake-new"}, {"bot_id": 1, "bot_token": "fake-new"},
                       {"bot_id": None}, {"bot_id": None, "bot_token": "******"}):
            with self.subTest(fields=list(values)):
                with self.assertRaises(ValueError):
                    self.update(welcome_message="不应保存", **values)
                self.assertEqual(self.config()["bot_id"], 1)
                self.assertNotEqual(self.config()["welcome_message"], "不应保存")
        for values in ({}, {"bot_id": 2}, {"bot_id": 1, "bot_token": "fake-new"}):
            with self.assertRaises(ValueError):
                crud_support.create_support_bot(values)

    def test_legacy_dual_binding_never_falls_back(self):
        with SessionLocal.begin() as db:
            db.get(SupportBot, self.item_id).bot_token = "fake-dormant"
            db.get(BotAccount, 1).enabled = False
        self.assertFalse(self.config()["bot_available"])
        self.assertFalse(self.config()["has_bot_token"])
        self.assertIsNone(support_bot.get_token_for_support_bot(self.config()))
        with self.assertRaises(ValueError):
            self.update(bot_id=None)
        for bot_id in (1, 2, 99):
            self.assertIsNone(support_bot.get_token_for_support_bot({
                "bot_id": bot_id, "bot_token": "fake-dormant", "_owner_user_id": 1,
            }))

    async def test_recheck_identity_even_after_an_update_was_accepted(self):
        async def late_reply(config):
            old = support_bot.get_token_for_support_bot(config)
            self.update(bot_id=None, bot_token="fake-independent")
            await support_bot.request_post_with_retry(old, "sendMessage", {})

        with (patch.object(support_bot, "_poll_owned_bot", side_effect=late_reply),
              patch.object(support_bot, "request_post") as transport):
            with self.assertRaises(support_bot.SupportIdentityChanged):
                await support_bot.support_polling_worker(self.config())
            transport.assert_not_called()
            self.assertIsNone(support_bot._polling_identity.get())

    async def test_ignore_late_poll_and_isolate_offsets_when_identity_changes(self):
        polls = []

        async def fake_poll(token, method, data, *args, **kwargs):
            polls.append((token, data.get("offset")))
            if len(polls) == 1:
                return {"result": [{"update_id": 41}]}
            if len(polls) == 2:
                self.update(bot_id=None, bot_token="fake-independent")
                return {"result": [{"update_id": 42}]}
            raise asyncio.CancelledError()

        with (
            patch.object(support_bot, "_offsets", {}),
            patch.object(support_bot, "get_owner_runtime_access", return_value=SimpleNamespace(allowed=True)),
            patch.object(support_bot, "request_post_with_retry", side_effect=fake_poll),
            patch.object(support_bot, "ensure_polling_mode", new=AsyncMock()),
            patch.object(support_bot, "resolve_support_bot_alerts", new=AsyncMock()),
            patch.object(support_bot, "notify_support_warning", new=AsyncMock()),
            patch.object(support_bot, "handle_support_update", new=AsyncMock()) as handle,
        ):
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(support_bot._poll_owned_bot(self.config()), 5)
        self.assertEqual(polls, [("fake-first", None), ("fake-first", 42), ("fake-independent", None)])
        self.assertEqual(handle.await_count, 1)
        self.assertEqual(handle.await_args.args[0]["update_id"], 41)
