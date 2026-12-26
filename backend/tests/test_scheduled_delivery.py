"""Offline alarm delivery tests. Only the final HTTP transport is replaced."""
import asyncio
import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker

import init_db
from auth.tenant import current_tenant_user_id, tenant_scope
from bot import bot_sender, scheduled_tasks as worker
from db import crud_scheduled_tasks as store, crud_my_channels
from db.models import Base, BotAccount, MyChannel, ScheduledTask, UserAccount
from db.scheduled_request import ScheduledRequest


class ScheduleFixture(unittest.IsolatedAsyncioTestCase):
    due = datetime(2027, 1, 1, 1, 30)  # 09:30 Beijing
    day = timedelta(days=1)

    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(directory) / "alarms.db"
        self.engine = create_engine(f"sqlite:///{self.path.as_posix()}")
        self.addCleanup(self.engine.dispose)
        self.Session = sessionmaker(bind=self.engine, autoflush=False)
        for module in (worker, store, crud_my_channels):
            self.enterContext(patch.object(module, "SessionLocal", self.Session))
        models = (UserAccount, BotAccount, MyChannel, ScheduledTask, ScheduledRequest)
        Base.metadata.create_all(self.engine, tables=[model.__table__ for model in models])
        with self.Session.begin() as db:
            db.add(UserAccount(id=1, username="owner", password_hash="unused", plan_tier="paid"))
            db.add(BotAccount(id=1, owner_user_id=1, name="sender", token="fake"))
            db.add(BotAccount(id=2, owner_user_id=2, name="other", token="foreign"))
            db.flush()
            db.add(MyChannel(id=3, owner_user_id=1, title="活动", bot_id=1, chat_id="-100123", username="@events"))
        self.post = self.enterContext(patch.object(bot_sender, "request_post", side_effect=self.receive))

    def receive(self, token, method, data, files):
        self.assertEqual(current_tenant_user_id(), 1)
        self.assertEqual((token, method, data["chat_id"]), ("fake", "sendMessage", "-100123"))
        return {"ok": True, "result": {"message_id": 88}}

    def create(self, **kwargs):
        payload = {
            "my_channel_id": 3, "schedule_date": "2027-01-01", "send_time": "09:30",
            "end_time": None, "repeat": "once", "enabled": True, "buttons": [],
            "content": "活动 🗓\n<a>原样发送</a>", **kwargs,
        }
        with tenant_scope(1):
            versions = {c["id"]: c["binding"] for c in store.list_tasks(1)["channels"]}
            payload["target_bindings"] = [versions[i] for i in [
                3, *payload.get("clone", {}).get("additional_channel_ids", []),
            ]]
            return store.save_task(1, payload, now=self.due - self.day)["id"]

    def item(self):
        return store.list_tasks(1)["items"][0]


class ScheduledDeliveryTests(ScheduleFixture):
    async def test_sender_rebound_after_save_is_not_used_even_when_target_stays_the_same(self):
        task_id = self.create()
        with self.Session.begin() as db:
            db.add(BotAccount(id=3, owner_user_id=1, name="replacement", token="new-fake"))
            db.flush()
            db.get(MyChannel, 3).bot_id = 3
        await worker.dispatch_task(1, task_id, now=self.due)
        self.post.assert_not_called()
        self.assertEqual(self.item()["status"], "failed")
        self.assertIn("Bot", self.item()["last_error"])

    async def test_html_opt_in_survives_reload_and_dispatch(self):
        message = '<b>活动</b> <tg-emoji emoji-id="5368324170671202286">⭐</tg-emoji>'
        task_id = self.create(content=message, content_is_html=True)
        self.assertTrue(self.item()["content_is_html"])
        await worker.dispatch_task(1, task_id, now=self.due)
        self.post.assert_called_once()
        data = self.post.call_args.args[2]
        self.assertEqual((data["text"], data["parse_mode"]), (message, "HTML"))

    def test_existing_message_formats_are_preserved_on_upgrade_and_restore(self):
        Base.metadata.create_all(self.engine)
        self.create()
        columns = {
            "accounts": ("away_message", "away_is_html"),
            "support_bots": ("off_hours_message", "off_hours_is_html"),
            "user_accounts": ("advertisement_text", "advertisement_is_html"),
            "scheduled_tasks": ("content", "content_is_html"),
        }
        message = "<b>原样</b> & 1 < 2"
        with self.engine.begin() as conn:
            conn.exec_driver_sql("INSERT INTO accounts(id,owner_user_id,name,session_path) VALUES(1,1,'demo','a')")
            conn.exec_driver_sql("INSERT INTO support_bots(id,owner_user_id,name) VALUES(1,1,'demo')")
            for table, (field, flag) in columns.items():
                conn.exec_driver_sql(f"UPDATE {table} SET {field}=? WHERE id=1", (message,))
                conn.exec_driver_sql(f"ALTER TABLE {table} DROP COLUMN {flag}")
        with patch.object(init_db, "engine", self.engine), patch.object(init_db, "ensure_defaults"):
            init_db.init_db()
            init_db.init_db()
        backup, = self.path.parent.glob("alarms.db.bak_init_db_*")
        source = sqlite3.connect(backup)
        restored = sqlite3.connect(":memory:")
        self.addCleanup(source.close)
        self.addCleanup(restored.close)
        source.backup(restored)
        self.assertEqual(restored.execute("PRAGMA integrity_check").fetchone(), ("ok",))
        with self.engine.connect() as conn:
            for table, (field, flag) in columns.items():
                self.assertEqual(restored.execute(f"SELECT {field} FROM {table} WHERE id=1").fetchone(), (message,))
                self.assertEqual(conn.exec_driver_sql(f"SELECT {field},{flag} FROM {table} WHERE id=1").one(), (message, 0))

    async def test_once_parallel_workers_send_one_keyboard_and_keep_receipt(self):
        buttons = [
            {"text": "查看详情", "url": "https://example.org/?a=1&b=2"},
            {"text": "联系", "url": "tg://resolve?domain=example"},
        ]
        task_id = self.create(buttons=buttons)
        self.assertFalse(worker.due_tasks(self.due - timedelta(seconds=1)))
        self.assertEqual(worker.due_tasks(self.due), [(1, task_id)])
        await asyncio.gather(*(worker.dispatch_task(1, task_id, now=self.due) for _ in range(3)))
        await worker.dispatch_task(1, task_id, now=self.due + self.day)
        self.post.assert_called_once()
        data = self.post.call_args.args[2]
        self.assertEqual(json.loads(data["reply_markup"]), {"inline_keyboard": [[b] for b in buttons]})
        self.assertNotIn("parse_mode", data)
        self.assertEqual(data["text"], self.item()["content"])
        item = self.item()
        self.assertEqual((item["status"], item["last_status"], item["last_message_id"]), ("completed", "sent", 88))
        self.assertFalse(item["enabled"])
        self.assertIsNone(item["next_run_at"])

    async def test_fixed_interval_only_sends_latest_slot_once_and_crosses_midnight(self):
        task = self.create(repeat="interval", interval_minutes=45)
        now = self.due + timedelta(hours=14, minutes=29)  # 23:59, latest 23:45 expired
        await worker.dispatch_task(1, task, now=now)
        self.assertEqual(self.item()["last_status"], "missed")
        self.assertEqual(self.item()["next_run_at"], "2027-01-02 00:30:00")
        self.post.assert_not_called()
        now += timedelta(minutes=38)  # 00:37, still in the latest window
        await asyncio.gather(*(worker.dispatch_task(1, task, now=now) for _ in range(3)))
        self.post.assert_called_once()
        self.assertEqual(self.item()["next_run_at"], "2027-01-02 01:15:00")

    async def test_interval_pause_resume_and_delayed_send_skip_elapsed_slots(self):
        task = self.create(repeat="interval", interval_minutes=2)
        store.set_enabled(1, task, False)
        now = self.due + timedelta(minutes=10)
        item = store.set_enabled(1, task, True, now=now)
        self.assertEqual(item["next_run_at"], "2027-01-01 09:42:00")
        with tenant_scope(1):
            claimed = now + timedelta(minutes=2)
            worker._claim(1, task, claimed)
            worker._finish(1, task, claimed, claimed + timedelta(minutes=5), 88, "")
        self.assertEqual(self.item()["next_run_at"], "2027-01-01 09:48:00")
        self.assertFalse(worker.due_tasks(now + timedelta(minutes=7)))
        self.post.assert_not_called()

    async def test_one_minute_stale_claim_never_replays_on_recovery(self):
        task = self.create(repeat="interval", interval_minutes=1)
        with tenant_scope(1):
            worker._claim(1, task, self.due)
        now = self.due + worker.STALE_AFTER
        await worker.dispatch_task(1, task, now=now)
        await worker.dispatch_task(1, task, now=now)
        self.post.assert_not_called()
        self.assertEqual(self.item()["last_status"], "failed")
        self.assertEqual(self.item()["next_run_at"], "2027-01-01 09:41:00")
        await worker.dispatch_task(1, task, now=now + timedelta(minutes=1))
        self.post.assert_called_once()

    async def test_daily_skips_old_days_and_stays_anchored_after_catchup(self):
        task_id = self.create(repeat="daily", end_time="11:00")
        now = self.due + 3 * self.day + timedelta(minutes=89)
        await worker.dispatch_task(1, task_id, now=now)
        await worker.dispatch_task(1, task_id, now=now)
        self.post.assert_called_once()
        self.assertNotIn("reply_markup", self.post.call_args.args[2])
        self.assertEqual(self.item()["next_run_at"], "2027-01-05 09:30:00")
        await worker.dispatch_task(1, task_id, now=self.due + 4 * self.day)
        self.assertEqual(self.post.call_count, 2)
        self.assertEqual(self.item()["next_run_at"], "2027-01-06 09:30:00")

    async def test_cutoff_excludes_endpoint_and_default_window_crosses_midnight(self):
        task_id = self.create(end_time="09:40")
        await worker.dispatch_task(1, task_id, now=self.due + timedelta(minutes=10))
        self.assertEqual(self.item()["status"], "missed")
        task_id = self.create(repeat="daily")
        await worker.dispatch_task(1, task_id, now=self.due + 2 * self.day + timedelta(minutes=10))
        self.assertEqual(self.item()["last_status"], "missed")
        self.assertEqual(self.item()["next_run_at"], "2027-01-04 09:30:00")
        self.post.assert_not_called()
        task_id = self.create(send_time="23:58")
        await worker.dispatch_task(1, task_id, now=datetime(2027, 1, 1, 16, 2))
        self.assertEqual(self.item()["last_run_at"], "2027-01-02 00:02:00")
        self.post.assert_called_once()

    async def test_recheck_access_channel_and_sender_after_scan(self):
        for model, pk, key, value in [
            (UserAccount, 1, "plan_tier", "free"), (UserAccount, 1, "status", "disabled"),
            (UserAccount, 1, "access_expires_at", self.due), (BotAccount, 1, "enabled", False),
            (MyChannel, 3, "status", "disabled"), (MyChannel, 3, "chat_id", "-100999"),
            (MyChannel, 3, "bot_id", 2),
        ]:
            with self.subTest(key=key):
                task_id = self.create(repeat="daily")
                self.assertIn((1, task_id), worker.due_tasks(self.due))
                with self.Session.begin() as db:
                    previous = getattr(db.get(model, pk), key)
                    db.query(model).filter_by(id=pk).update({key: value})
                await worker.dispatch_task(1, task_id, now=self.due)
                self.assertEqual(self.item()["status"], "paused")
                self.assertTrue(self.item()["last_error"])
                with self.Session.begin() as db:
                    db.query(model).filter_by(id=pk).update({key: previous})
        self.post.assert_not_called()

    async def test_pause_and_resume_do_not_replay_skipped_slot(self):
        task_id = self.create(repeat="daily")
        store.set_enabled(1, task_id, False)
        await worker.dispatch_task(1, task_id, now=self.due)
        item = store.set_enabled(1, task_id, True, now=self.due + timedelta(seconds=1))
        self.assertEqual(item["next_run_at"], "2027-01-02 09:30:00")
        await worker.dispatch_task(2, task_id, now=self.due + self.day)
        self.post.assert_not_called()
        with tenant_scope(1), self.assertRaisesRegex(ValueError, "定时"):
            crud_my_channels.delete_my_channel(3)
        store.delete_task(1, task_id)
        await worker.dispatch_task(1, task_id, now=self.due + self.day)
        self.post.assert_not_called()

    async def test_missing_target_after_downtime_does_not_block_the_queue(self):
        task_id = self.create(repeat="daily")
        with self.Session.begin() as db:
            db.query(MyChannel).filter_by(owner_user_id=1, id=3).delete()
        now = self.due + self.day * 2
        await worker.dispatch_task(1, task_id, now=now)
        self.post.assert_not_called()
        self.assertFalse(worker.due_tasks(now))
        self.assertEqual(self.item()["status"], "paused")

    async def test_lost_response_or_worker_does_not_duplicate(self):
        task_id = self.create()
        self.post.side_effect = bot_sender.BotApiNetworkError("timeout")
        await worker.dispatch_task(1, task_id, now=self.due)
        await worker.dispatch_task(1, task_id, now=self.due + timedelta(minutes=1))
        self.assertEqual(self.item()["status"], "failed")
        self.assertIn("核对频道", self.item()["last_error"])
        task_id = self.create(repeat="daily")
        with tenant_scope(1):
            worker._claim(1, task_id, self.due)
        self.assertFalse(worker.due_tasks(self.due))
        later = self.due + worker.STALE_AFTER
        self.assertIn((1, task_id), worker.due_tasks(later))
        await worker.dispatch_task(1, task_id, now=later)
        self.assertEqual(self.item()["last_status"], "failed")
        self.assertEqual(self.item()["next_run_at"], "2027-01-02 09:30:00")
        self.post.assert_called_once()

    async def test_rejection_redacted_and_daily_schedule_continues(self):
        task_id = self.create(repeat="daily")
        secret = "1234567890:" + "A" * 35
        self.post.side_effect = RuntimeError(f"Forbidden https://api.telegram.org/bot{secret}/sendMessage")
        await worker.dispatch_task(1, task_id, now=self.due)
        item = self.item()
        self.assertNotIn(secret, item["last_error"])
        self.assertIn("Forbidden", item["last_error"])
        self.assertEqual(item["next_run_at"], "2027-01-02 09:30:00")
        self.assertEqual(item["last_status"], "failed")

    def test_existing_install_gets_indexed_table_once_with_verified_backup(self):
        Base.metadata.create_all(self.engine)
        ScheduledTask.__table__.drop(self.engine)
        with patch.object(init_db, "engine", self.engine), patch.object(init_db, "ensure_defaults"):
            init_db.init_db()
            self.create()
            init_db.init_db()
        self.assertEqual(len(store.list_tasks(1)["items"]), 1)
        self.assertIn("ix_scheduled_due", {i["name"] for i in inspect(self.engine).get_indexes("scheduled_tasks")})
        backups = list(self.path.parent.glob("alarms.db.bak_init_db_*"))
        self.assertEqual(len(backups), 1)
        db = sqlite3.connect(backups[0])
        self.addCleanup(db.close)
        self.assertEqual(db.execute("PRAGMA quick_check").fetchone(), ("ok",))
        self.assertEqual(db.execute("SELECT title FROM my_channels WHERE id=3 AND owner_user_id=1").fetchone(), ("活动",))


class ScheduledCapacityTests(ScheduleFixture):
    def setUp(self):
        super().setUp()
        with self.Session.begin() as db:
            db.add(UserAccount(id=2, username="second", password_hash="unused", plan_tier="paid"))
            db.add(MyChannel(id=4, owner_user_id=2, title="另一用户", bot_id=2, chat_id="-100456"))

    def add_due(self, *, owner=1, due=None, video=False, end_time=None, interval=None):
        with self.Session.begin() as db:
            task = ScheduledTask(
                owner_user_id=owner, my_channel_id=3 if owner == 1 else 4,
                target_channel="-100123" if owner == 1 else "-100456", content="notice",
                schedule_date="2027-01-01", send_time="09:30", end_time=end_time,
                next_run_at=due or self.due, repeat="interval" if interval else "once",
                interval_minutes=interval, video={"name": "unit.mp4", "size": 128} if video else None,
            )
            db.add(task)
            db.flush()
            return task.id

    def test_deadlines_then_owner_rotation_and_original_wait_within_owner(self):
        normal = [self.add_due() for _ in range(8)]
        other = self.add_due(owner=2)
        urgent = self.add_due(end_time="09:31")
        expired = self.add_due(due=self.due - self.day)
        ready = worker.due_tasks(self.due)
        self.assertEqual(ready[:3], [(1, urgent), (2, other), (1, normal[0])])
        self.assertEqual(len(ready), 8)
        self.assertNotIn((1, expired), ready)
        self.assertEqual(ready[2:], [(1, task) for task in normal[:6]])

    def test_interval_uses_latest_slot_and_next_occurrence_as_deadline(self):
        broad = self.add_due(end_time="10:30")
        interval = self.add_due(due=self.due - self.day, interval=1)
        self.assertEqual(worker.due_tasks(self.due), [(1, interval), (1, broad)])

    async def test_equal_deadlines_rotate_across_single_slot_refills(self):
        first = [self.add_due(end_time="09:31") for _ in range(10)]
        second = self.add_due(owner=2, end_time="09:31")
        now = self.due
        busy = tuple(worker._Job(3, 100 + i, True) for i in range(7))
        original = worker._dispatch_plan
        order = []
        done = asyncio.Event()

        def with_videos(*, active, **kwargs):
            return original(now=now, active=busy + active, **kwargs)

        async def process(job):
            nonlocal now
            await worker.dispatch_task(job.owner, job.task_id, now=now, allow_long=job.long_running)
            order.append(job.task_id)
            now += timedelta(seconds=8)
            if len(order) == len(first) + 1:
                done.set()

        self.post.side_effect = None
        self.post.return_value = {"result": {"message_id": 80}}
        with patch.object(worker, "_dispatch_plan", side_effect=with_videos), patch.object(
            worker, "_run_one", side_effect=process,
        ):
            supervisor = asyncio.create_task(worker.scheduled_task_worker())
            try:
                await asyncio.wait_for(done.wait(), timeout=15)
            finally:
                supervisor.cancel()
                await asyncio.gather(supervisor, return_exceptions=True)
        self.assertEqual(order[:3], [first[0], second, first[1]])
        self.assertEqual(self.post.call_count, 8)
        with self.Session() as db:
            self.assertEqual(db.get(ScheduledTask, second).last_status, "sent")
            self.assertEqual(db.get(ScheduledTask, first[-1]).last_status, "missed")

    async def test_short_lane_cannot_claim_a_video_added_since_scan(self):
        task_id = self.add_due()
        job, = worker._dispatch_plan(self.due)
        self.assertFalse(job.long_running)
        with self.Session.begin() as db:
            db.get(ScheduledTask, task_id).video = {"name": "new.mp4", "size": 512}
        await worker.dispatch_task(1, task_id, now=self.due, allow_long=job.long_running)
        self.assertEqual(self.item()["status"], "pending")
        self.assertTrue(worker._dispatch_plan(self.due)[0].long_running)
        self.post.assert_not_called()

    async def test_running_videos_leave_capacity_for_another_owners_notice_then_miss_expired_video(self):
        due = datetime.utcnow() - timedelta(seconds=2)
        videos = [self.add_due(due=due, video=True) for _ in range(8)]
        ready, release, notified = asyncio.Event(), asyncio.Event(), asyncio.Event()
        jobs, destinations = set(), []
        active = peak = 0

        async def hold_video(*args, **kwargs):
            nonlocal active, peak
            jobs.add(asyncio.current_task())
            active += 1
            peak = max(peak, active)
            if active >= 7:
                ready.set()
            await release.wait()
            active -= 1
            return {"result": {"message_id": 10}}

        async def text(token, target, body, **kwargs):
            nonlocal peak
            jobs.add(asyncio.current_task())
            destinations.append((current_tenant_user_id(), target))
            peak = max(peak, active + 1)
            notified.set()
            return {"result": {"message_id": 20}}

        with (
            patch.object(worker, "video_path", return_value=self.path.parent / "unit.mp4"),
            patch.object(worker, "bot_send_single_file", side_effect=hold_video) as send_video,
            patch.object(worker, "bot_send_text", side_effect=text) as send_text,
        ):
            supervisor = asyncio.create_task(worker.scheduled_task_worker())
            try:
                await asyncio.wait_for(ready.wait(), timeout=15)
                self.assertEqual(active, 7)
                notice = self.add_due(owner=2, due=due)
                await asyncio.wait_for(notified.wait(), timeout=12)
                self.assertEqual(active, 7)
                self.assertEqual(peak, 8)
            finally:
                supervisor.cancel()
                await asyncio.gather(supervisor, return_exceptions=True)
                release.set()
                await asyncio.gather(*jobs)
            self.assertEqual(destinations, [(2, "-100456")])
            await worker.dispatch_task(1, videos[-1], now=due + timedelta(minutes=10, seconds=1))
            send_text.assert_awaited_once()
            self.assertEqual(send_video.await_count, 7)
        with self.Session() as db:
            self.assertEqual(db.get(ScheduledTask, videos[-1]).status, "missed")
            self.assertEqual(db.get(ScheduledTask, notice).last_message_id, 20)


class ScheduledCloneTests(ScheduleFixture):
    def setUp(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, Mock
        from telethon import types
        from bot import scheduled_clone
        from db.models import Account, ContentTemplate, AiPromptTemplate
        from db import crud_templates

        super().setUp()
        self.enterContext(patch.object(scheduled_clone, "SessionLocal", self.Session))
        self.enterContext(patch.object(crud_templates, "SessionLocal", self.Session))
        Base.metadata.create_all(self.engine, tables=[m.__table__ for m in (Account, ContentTemplate, AiPromptTemplate)])
        with self.Session.begin() as db:
            db.add(Account(id=9, owner_user_id=1, name="read", session_path="offline"))
            db.add(MyChannel(id=4, owner_user_id=1, title="其他", bot_id=1, chat_id="-100456"))

        self.client = AsyncMock()
        self.client.get_entity.return_value = Mock(spec=types.Channel, id=789, username="sample")
        self.message = SimpleNamespace(message="原文", media=None, grouped_id=None, id=51, entities=[])
        self.client.get_messages.return_value = self.message
        self.enterContext(patch.object(scheduled_clone.account_manager, "get_client", return_value=self.client))
        self.edit = self.enterContext(patch.object(scheduled_clone, "request_post"))
        self.button = {"text": "详情", "url": "https://example.org"}

    def clone(self, repeat="once", interval_minutes=None, **kwargs):
        from db.scheduled_clone_config import SingleClone
        options = SingleClone(**{
            "source_url": "https://t.me/sample/51", "account_id": 9,
            "remove_contact_lines": False, **kwargs,
        })
        return self.create(content="", clone=options.model_dump(), buttons=[self.button],
                           repeat=repeat, interval_minutes=interval_minutes)

    async def test_immediate_clone_due_now_once_even_with_concurrent_workers(self):
        from db.scheduled_clone_config import SingleClone
        opts = SingleClone(source_url="https://t.me/sample/51", account_id=9)
        now = datetime(2027, 1, 1, 16, 0, 12, 123456)
        payload = dict(my_channel_id=3, clone=opts.model_dump(), content="", repeat="once",
                       enabled=True, send_now=True, buttons=[], end_time=None, request_id="a" * 32)
        with tenant_scope(1):
            payload["target_bindings"] = [next(c["binding"] for c in store.list_tasks(1)["channels"] if c["id"] == 3)]
            item = store.save_task(1, payload, now=now)
            self.assertEqual(store.save_task(1, payload, now=now), item)
        task_id = item["id"]
        self.assertEqual(item["next_run_at"], "2027-01-02 00:00:12")
        self.assertFalse(worker.due_tasks(now - timedelta(microseconds=1)))
        self.assertEqual(worker.due_tasks(now), [(1, task_id)])
        store.set_enabled(1, task_id, False)
        await worker.dispatch_task(1, task_id, now=now)
        self.post.assert_not_called()
        now += self.day
        resumed = store.set_enabled(1, task_id, True, now=now)
        self.assertEqual(resumed["next_run_at"], "2027-01-03 00:00:12")
        await asyncio.gather(*(worker.dispatch_task(1, task_id, now=now) for _ in range(3)))
        await worker.dispatch_task(1, task_id, now=now + self.day)
        self.client.get_messages.assert_awaited_once()
        self.post.assert_called_once()
        self.assertEqual(self.item()["status"], "completed")
        self.assertIsNone(self.item()["next_run_at"])
        self.assertEqual(store.save_task(1, payload, now=now)["status"], "completed")
        self.assertFalse(worker.due_tasks(now + self.day))

    async def test_plain_post_keeps_all_1404_characters_through_dispatch(self):
        self.message.message = "文" * 1400 + "核对尾部"
        await worker.dispatch_task(1, self.clone(), now=self.due)
        self.assertEqual(self.item()["last_status"], "sent", self.item())
        self.post.assert_called_once()
        self.assertEqual(self.post.call_args.args[2]["text"], self.message.message)

    async def test_incomplete_fixed_rewrite_obeys_skip_before_bot_request(self):
        from unittest.mock import AsyncMock, MagicMock
        task = self.clone(ai_rewrite_enabled=True, ai_rewrite_provider="deepseek",
                          ai_prompt_mode="fixed", ai_rewrite_failure_mode="skip")
        answer = MagicMock()
        reply = answer.__aenter__.return_value
        reply.status = 200
        reply.json = AsyncMock(return_value={"choices": [
            {"message": {"content": "这篇文章还没写"}, "finish_reason": "length"}
        ]})
        with (patch("db.crud_settings.get_ai_provider_config",
                    return_value={"api_key": "offline", "model": "deepseek-chat"}),
              patch("db.crud_ai_prompts.get_prompt_content_for_task", return_value="保留原意"),
              patch("bot.grok_rewriter.build_common_rewrite_rules", return_value=""),
              patch("bot.rewrite_comparison.save_rewrite_history") as history,
              patch("aiohttp.ClientSession.post", return_value=answer) as provider):
            await worker.dispatch_task(1, task, now=self.due)
        provider.assert_called_once()
        self.assertEqual(history.call_args.kwargs["status"], "skipped")
        self.assertEqual(history.call_args.kwargs["rewritten_text"], "")
        self.assertEqual(self.item()["last_status"], "filtered")
        self.post.assert_not_called()

    async def test_interval_clone_fetches_same_link_each_time_and_keeps_filter_schedule(self):
        task = self.clone(repeat="interval", interval_minutes=90, blocked_keywords='["原文"]')
        await worker.dispatch_task(1, task, now=self.due)
        self.assertEqual(self.item()["last_status"], "filtered")
        self.assertEqual(self.item()["next_run_at"], "2027-01-01 11:00:00")
        self.message.message = "修改后"
        await worker.dispatch_task(1, task, now=self.due + timedelta(minutes=90))
        self.assertEqual(self.item()["next_run_at"], "2027-01-01 12:30:00")
        self.assertEqual([c.kwargs["ids"] for c in self.client.get_messages.await_args_list], [51, 51])
        self.post.assert_called_once()

    async def test_single_clone_transforms_video_and_cleans_up(self):
        from bot import cloner, scheduled_clone
        task = self.clone(video_watermark={"enabled": True, "method": "blur"})
        self.message.media = True
        payload = {"ok": True, "type": "single", "files": ["demo.mp4"], "text": "原文"}
        with (patch.object(cloner, "prepare_single_message", return_value=payload),
              patch.object(cloner, "cleanup_prepared") as cleanup,
              patch("bot.video_policy.transform", return_value=1) as process,
              patch.object(scheduled_clone, "bot_send_prepared",
                           return_value={"message_id": 35}) as send):
            await worker.dispatch_task(1, task, now=self.due)
        process.assert_awaited_once()
        send.assert_awaited_once()
        self.assertEqual(send.call_args.args[2]["files"], [str(process.call_args.args[1])])
        cleanup.assert_called_once_with(payload)
        self.assertEqual(self.item()["last_status"], "sent", self.item())
        self.assertIn("视频已处理 1 处水印", self.item()["last_media_result"])

    async def test_long_clone_keeps_its_claim_then_recovers_once_if_worker_dies(self):
        task_id = self.clone(video_watermark={"enabled": True, "method": "text"})
        renewed = self.due + timedelta(minutes=8)
        with tenant_scope(1):
            worker._claim(1, task_id, self.due)
            self.assertFalse(worker._renew_claim(2, task_id, self.due, renewed))
            self.assertFalse(worker._renew_claim(1, task_id, self.due - self.day, renewed))
            self.assertTrue(worker._renew_claim(1, task_id, self.due, renewed))
        later = self.due + worker.STALE_AFTER
        self.assertNotIn((1, task_id), worker.due_tasks(later))
        await worker.dispatch_task(1, task_id, now=later)
        self.assertEqual(self.item()["status"], "sending")
        expired = renewed + worker.STALE_AFTER
        self.assertIn((1, task_id), worker.due_tasks(expired))
        await worker.dispatch_task(1, task_id, now=expired)
        self.assertEqual(self.item()["status"], "failed")
        self.assertFalse(worker._renew_claim(1, task_id, self.due, expired))
        self.assertNotIn((1, task_id), worker.due_tasks(expired))
        self.post.assert_not_called()

    async def test_live_video_renewal_keeps_original_receipt_identity(self):
        from bot import cloner, scheduled_clone
        from bot.media_timeouts import MAX_POST_PROCESSING

        task_id = self.clone(video_watermark={"enabled": True, "method": "repair"})
        self.message.media = True
        payload = {"ok": True, "type": "single", "files": ["demo.mp4"], "text": "原文"}
        renewed = asyncio.Event()
        seen = []

        async def heartbeat(owner, task, claimed):
            worker._renew_claim(owner, task, claimed, self.due + timedelta(minutes=8))
            renewed.set()

        async def scan(prepared, task):
            await renewed.wait()
            seen.append(round(task.video_deadline - asyncio.get_running_loop().time()))
            await worker.dispatch_task(1, task_id, now=self.due + worker.STALE_AFTER)

        with (patch.object(worker, "_heartbeat", side_effect=heartbeat),
              patch.object(cloner, "prepare_single_message", return_value=payload),
              patch.object(cloner, "cleanup_prepared"),
              patch.object(scheduled_clone, "scan_task_media", side_effect=scan),
              patch.object(scheduled_clone, "bot_send_prepared", return_value={"message_id": 53}) as send):
            await asyncio.wait_for(worker.dispatch_task(1, task_id, now=self.due), 5)
        self.assertEqual(seen, [MAX_POST_PROCESSING])
        send.assert_awaited_once()
        self.assertEqual(self.item()["last_message_id"], 53)

    async def test_album_timeout_only_skips_failed_video_and_does_not_resend(self):
        from bot import cloner, scheduled_clone
        from bot.watermark_video import VideoError
        task = self.clone(video_watermark={"enabled": True, "method": "text", "failure": "skip"},
                          filter_qr_code=False)
        self.message.media = True
        prepared = {"ok": True, "type": "album", "files": ["demo.mp4", "still.jpg"], "text": "原文"}
        with (patch.object(scheduled_clone, "read_post", return_value=[self.message, self.message]),
              patch.object(cloner, "prepare_album", return_value=prepared),
              patch.object(cloner, "cleanup_prepared") as cleanup,
              patch("bot.video_policy.transform", side_effect=VideoError("逐帧修复超时")) as process,
              patch.object(scheduled_clone, "bot_send_prepared", return_value={"message_id": 35}) as send):
            await worker.dispatch_task(1, task, now=self.due)
            await worker.dispatch_task(1, task, now=self.due + timedelta(minutes=1))
        send.assert_awaited_once()
        process.assert_awaited_once()
        cleanup.assert_called_once_with(prepared)
        self.assertEqual(send.call_args.args[2]["files"], ["still.jpg"])
        self.assertEqual(self.item()["last_status"], "sent")
        self.assertIn("逐帧修复超时", self.item()["last_media_result"])
        self.assertIn("已跳过视频", self.item()["last_media_result"])

    async def test_single_clone_reports_unmatched_video_separately_from_delivery(self):
        from bot import cloner, scheduled_clone
        task = self.clone(repeat="daily", video_watermark={
            "enabled": True, "method": "text", "target_text": "demo_link",
        })
        self.message.media = True
        payload = {"ok": True, "type": "single", "files": ["demo.mp4"], "text": "原文"}
        with (patch.object(cloner, "prepare_single_message", return_value=payload),
              patch.object(cloner, "cleanup_prepared") as cleanup,
              patch("bot.video_policy.transform", return_value=0) as process,
              patch.object(scheduled_clone, "bot_send_prepared",
                           return_value={"message_id": 35}) as send):
            await worker.dispatch_task(1, task, now=self.due)
        process.assert_awaited_once()
        send.assert_awaited_once()
        self.assertEqual(send.call_args.args[2]["files"], ["demo.mp4"])
        cleanup.assert_called_once_with(payload)
        self.assertEqual(self.item()["last_status"], "sent", self.item())
        self.assertFalse(self.item()["last_error"])
        self.assertEqual(self.item()["last_media_result"], "未匹配指定文字，保留原片")
        self.assertNotIn("last_media_result", self.item()["clone"])
        self.client.get_messages.return_value = None
        await worker.dispatch_task(1, task, now=self.due + self.day)
        self.assertEqual(self.item()["last_status"], "failed")
        self.assertEqual(self.item()["last_media_result"], "")

    async def test_chat_filter_sends_caption_and_preserves_schedule(self):
        from bot import cloner, media_policy
        task = self.clone(filter_chat_screenshot=True, filter_qr_code=False)
        self.message.media = True
        payload = {"ok": True, "type": "single", "files": ["chat.jpg"], "text": "原文"}
        with (patch.object(cloner, "prepare_single_message", return_value=payload),
              patch.object(cloner, "cleanup_prepared"),
              patch.object(media_policy, "find_chat_screenshot_files", return_value=["chat.jpg"]) as scan):
            await worker.dispatch_task(1, task, now=self.due)
        scan.assert_called_once()
        self.post.assert_called_once()
        self.assertEqual(self.post.call_args.args[1], "sendMessage")
        self.assertEqual(self.item()["last_status"], "sent")

    async def test_exact_post_replacement_concurrent_claim(self):
        task = self.clone(replace_words='{"原文":"修改后"}')
        await asyncio.gather(*(worker.dispatch_task(1, task, now=self.due) for _ in range(3)))
        self.assertEqual(self.item()["last_status"], "sent", self.item())
        self.client.get_messages.assert_awaited_once_with(self.client.get_entity.return_value, ids=51)
        self.post.assert_called_once()
        self.assertEqual(self.post.call_args.args[2]["text"], "修改后")
        self.assertIn("reply_markup", self.post.call_args.args[2])

    async def test_missing_source_and_filtered_daily(self):
        task = self.clone(repeat="daily", blocked_keywords='["原文"]')
        await worker.dispatch_task(1, task, now=self.due)
        self.assertEqual(self.item()["last_status"], "filtered")
        self.assertEqual(self.item()["next_run_at"], "2027-01-02 09:30:00")
        self.client.get_messages.return_value = None
        await worker.dispatch_task(1, task, now=self.due + self.day)
        self.assertEqual(self.item()["last_status"], "failed")
        self.post.assert_not_called()

    async def test_second_target_disabled_after_read_not_sent(self):
        from db.channel_overview import channel_task_references
        task = self.clone(additional_channel_ids=[4], target_delay=1)
        with self.Session() as db:
            self.assertIn(f"定时 #{task}", channel_task_references(db, db.get(MyChannel, 4)))

        def receive_and_disable(*args):
            with self.Session.begin() as db:
                db.get(MyChannel, 4).status = "disabled"
            return self.receive(*args)
        self.post.side_effect = receive_and_disable
        await worker.dispatch_task(1, task, now=self.due)
        self.assertIn("1/2", self.item()["last_error"])
        self.post.assert_called_once()

    def three_targets(self, **kwargs):
        with self.Session.begin() as db:
            db.add(MyChannel(id=5, owner_user_id=1, title="第三个", bot_id=1, chat_id="-1007890"))
        self.post.side_effect = None
        self.post.return_value = {"ok": True, "result": {"message_id": 88}}
        return self.clone(additional_channel_ids=[4, 5], target_delay=1, **kwargs)

    def disable(self, channel_id):
        with self.Session.begin() as db:
            db.get(MyChannel, channel_id).status = "disabled"

    def sent_to(self):
        return [call.args[2]["chat_id"] for call in self.post.call_args_list]

    async def test_disabled_secondary_does_not_block_other_targets_or_pause_daily_clone(self):
        task = self.three_targets(repeat="daily")
        self.disable(4)
        await worker.dispatch_task(1, task, now=self.due)
        self.assertEqual(self.sent_to(), ["-100123", "-1007890"])
        item = self.item()
        self.assertEqual((item["status"], item["last_status"]), ("pending", "sent"))
        self.assertIn("2/3", item["last_error"])
        self.assertIn("已停用", item["last_error"])
        self.assertIn("-100456", item["last_error"])
        self.assertEqual([r["status"] for r in item["last_target_results"]], ["sent", "disabled", "sent"])
        with self.Session.begin() as db:
            db.get(MyChannel, 4).status = "enabled"
        await worker.dispatch_task(1, task, now=self.due + timedelta(minutes=1))
        self.assertEqual(self.post.call_count, 2)
        await worker.dispatch_task(1, task, now=self.due + self.day)
        self.assertEqual(self.sent_to()[2:], ["-100123", "-100456", "-1007890"])
        self.assertEqual(self.item()["last_error"], "")
        self.assertEqual([r["status"] for r in self.item()["last_target_results"]], ["sent"] * 3)

    async def test_resume_with_primary_disabled_still_sends_bound_secondaries(self):
        task = self.three_targets()
        store.set_enabled(1, task, False)
        self.disable(3)
        with self.Session.begin() as db:
            primary = db.get(MyChannel, 3)
            primary.last_check_at = self.due
            primary.bot_is_member = False
        store.set_enabled(1, task, True, now=self.due - self.day)
        await worker.dispatch_task(1, task, now=self.due)
        self.assertEqual(self.sent_to(), ["-100456", "-1007890"])
        self.assertEqual(self.item()["status"], "completed")
        self.assertIn("目标 1（-100123）已停用", self.item()["last_error"])

    async def test_all_disabled_pause_daily_without_reading_the_post(self):
        task = self.three_targets(repeat="daily")
        for channel_id in (3, 4, 5):
            self.disable(channel_id)
        await worker.dispatch_task(1, task, now=self.due)
        self.assertEqual((self.item()["status"], self.item()["last_status"]), ("paused", "failed"))
        self.assertIn("均已停用", self.item()["last_error"])
        self.assertEqual([r["status"] for r in self.item()["last_target_results"]], ["disabled"] * 3)
        self.client.get_entity.assert_not_awaited()
        self.post.assert_not_called()

    async def test_all_disabled_while_ai_is_working_pauses_without_any_send(self):
        from bot import cloner

        task = self.three_targets(repeat="daily")

        async def disable_during_processing(*args, **kwargs):
            for channel in (3, 4, 5):
                self.disable(channel)
            return {"text": "改写后"}

        with patch.object(cloner, "process_clone_content", side_effect=disable_during_processing):
            await worker.dispatch_task(1, task, now=self.due)
        item = self.item()
        self.assertEqual((item["status"], item["last_status"]), ("paused", "failed"))
        self.assertIsNone(item["next_run_at"])
        self.assertEqual([r["status"] for r in item["last_target_results"]], ["disabled"] * 3)
        self.post.assert_not_called()

    async def test_disable_all_after_first_receipt_keeps_that_slot_successful(self):
        task = self.three_targets(repeat="daily")

        def disable_all(*args):
            for channel in (3, 4, 5):
                self.disable(channel)
            return {"result": {"message_id": 75}}

        self.post.side_effect = disable_all
        await worker.dispatch_task(1, task, now=self.due)
        self.assertEqual(self.sent_to(), ["-100123"])
        item = self.item()
        self.assertEqual((item["status"], item["last_status"], item["last_message_id"]), ("pending", "sent", 75))
        self.assertEqual([r["status"] for r in item["last_target_results"]], ["sent", "disabled", "disabled"])

    async def test_disable_middle_during_delivery_preserves_receipts_before_next_request(self):
        task = self.three_targets()
        observed = []

        def receive(token, method, data, files):
            if data["chat_id"] == "-100123":
                self.disable(4)
                return {"result": {"message_id": 21}}
            observed.extend(self.item()["last_target_results"])
            return {"result": {"message_id": 23}}

        self.post.side_effect = receive
        await asyncio.gather(*(worker.dispatch_task(1, task, now=self.due) for _ in range(2)))
        self.assertEqual(self.sent_to(), ["-100123", "-1007890"])
        self.assertEqual([r["status"] for r in observed], ["sent", "disabled"])
        self.assertEqual([r["message_id"] for r in self.item()["last_target_results"]], [21, None, 23])
        self.assertEqual(self.item()["last_message_id"], 23)
        await worker.dispatch_task(1, task, now=self.due + self.day)
        self.assertEqual(self.post.call_count, 2)

    async def test_disabled_target_cannot_hide_changed_binding(self):
        task = self.three_targets()
        with self.Session.begin() as db:
            channel = db.get(MyChannel, 4)
            channel.status = "disabled"
            channel.chat_id = "-100999"
        await worker.dispatch_task(1, task, now=self.due)
        self.assertEqual(self.item()["status"], "failed")
        self.assertIn("变化", self.item()["last_error"])
        self.client.get_entity.assert_not_awaited()
        self.post.assert_not_called()

    async def test_disabled_target_cannot_mask_rebound_bot_mid_delivery(self):
        task = self.three_targets()

        def rebind(*args):
            with self.Session.begin() as db:
                db.add(BotAccount(id=3, owner_user_id=1, name="changed", token="replacement"))
                db.flush()
                channel = db.get(MyChannel, 4)
                channel.status = "disabled"
                channel.bot_id = 3
            return {"result": {"message_id": 72}}

        self.post.side_effect = rebind
        await worker.dispatch_task(1, task, now=self.due)
        self.assertEqual(self.sent_to(), ["-100123"])
        self.assertEqual(self.item()["last_status"], "failed")
        self.assertIn("Bot 已变化", self.item()["last_error"])
        self.assertEqual(self.item()["last_message_id"], 72)

    async def test_disabled_target_cannot_mask_revoked_access_mid_delivery(self):
        task = self.three_targets()

        def revoke(*args):
            with self.Session.begin() as db:
                db.get(MyChannel, 4).status = "disabled"
                db.get(UserAccount, 1).status = "disabled"
            return {"result": {"message_id": 21}}

        self.post.side_effect = revoke
        await worker.dispatch_task(1, task, now=self.due)
        self.assertEqual(self.sent_to(), ["-100123"])
        self.assertEqual(store.list_tasks(1)["items"], [])
        with self.Session() as db:
            row = db.get(ScheduledTask, task)
            self.assertEqual((row.status, row.last_message_id), ("failed", 21))
            self.assertEqual([r["status"] for r in row.clone_config["last_target_results"]], ["sent", "failed"])

    async def test_stale_claim_after_partial_delivery_keeps_receipts_without_resend(self):
        from bot import scheduled_clone

        task = self.three_targets()
        self.disable(4)
        with patch.object(scheduled_clone, "bot_send_prepared", side_effect=[
            {"result": {"message_id": 21}}, asyncio.CancelledError(),
        ]) as send:
            with self.assertRaises(asyncio.CancelledError):
                await worker.dispatch_task(1, task, now=self.due)
            self.assertEqual(self.item()["status"], "sending")
            stale = max(self.due, datetime.utcnow()) + worker.STALE_AFTER
            await worker.dispatch_task(1, task, now=stale)
            await worker.dispatch_task(1, task, now=stale + self.day)
        self.assertEqual([call.args[1] for call in send.await_args_list], ["-100123", "-1007890"])
        item = self.item()
        self.assertEqual((item["status"], item["last_message_id"]), ("failed", 21))
        self.assertIn("未收到确认", item["last_error"])
        self.assertEqual([r["status"] for r in item["last_target_results"]], ["sent", "disabled", "unknown"])

    async def test_scheduler_keeps_text_capacity_when_many_clones_are_due(self):
        clones = [self.clone() for _ in range(worker.MAX_IN_FLIGHT)]
        notice = self.create()
        batch = worker.due_tasks(self.due)
        self.assertEqual(len(batch), worker.MAX_IN_FLIGHT)
        self.assertIn((1, notice), batch)
        self.assertNotIn((1, clones[-1]), batch)

    async def test_album_from_middle_sorted_no_neighbours_or_repeat_on_button_error(self):
        from types import SimpleNamespace
        from bot import cloner
        task = self.clone(source_url="https://t.me/c/789/51?single")
        messages = [SimpleNamespace(id=i, message="", entities=[], grouped_id=g, media=True)
                    for i, g in [(52, 8), (53, 9), (50, 8), (51, 8)]]
        self.client.get_messages.side_effect = [messages[-1], [None, *messages]]
        files = []
        for i, ext in enumerate(["jpg", "mp4", "jpg"]):
            file = self.path.parent / f"media{i}.{ext}"
            file.write_bytes(b"test")
            files.append(str(file))
        self.post.side_effect = None
        self.post.return_value = {"ok": True, "result": [{"message_id": i} for i in [5, 6, 7]]}
        during_edit = []

        def button_error(*args):
            during_edit.append(self.item())
            raise RuntimeError("private-test")

        self.edit.side_effect = button_error
        with patch.object(cloner, "prepare_album", return_value={"ok": True, "files": files, "type": "album"}) as prepare:
            await worker.dispatch_task(1, task, now=self.due)
            await worker.dispatch_task(1, task, now=self.due)
        self.client.get_entity.assert_awaited_once_with(-100789)
        self.assertEqual([m.id for m in prepare.call_args.args[0]], [50, 51, 52])
        self.post.assert_called_once()
        self.assertEqual(self.post.call_args.args[1], "sendMediaGroup")
        self.assertEqual(len(json.loads(self.post.call_args.args[2]["media"])), 3)
        self.edit.assert_called_once()
        self.assertEqual(self.edit.call_args.args[2]["message_id"], 7)
        self.assertEqual(during_edit[0]["last_message_id"], 7)
        receipt, = during_edit[0]["last_target_results"]
        self.assertEqual((receipt["status"], receipt["message_ids"]), ("sent", [5, 6, 7]))
        final, = self.item()["last_target_results"]
        self.assertEqual((final["status"], final["buttons"], final["message_id"]), ("sent", "failed", 7))
        self.assertIn("添加按钮失败", self.item()["last_error"])
        self.assertNotIn("private-test", self.item()["last_error"])
        self.assertFalse(any(Path(f).exists() for f in files))

    async def test_reassigned_target_or_account_revocation_fails_closed(self):
        from db.models import Account
        task = self.clone(additional_channel_ids=[4])
        with self.Session.begin() as db:
            db.get(MyChannel, 4).chat_id = "-100999"
        await worker.dispatch_task(1, task, now=self.due)
        self.assertEqual(self.item()["last_status"], "failed")
        task = self.clone()
        with self.Session.begin() as db:
            db.get(Account, 9).enabled = False
        await worker.dispatch_task(1, task, now=self.due)
        self.client.get_entity.assert_not_awaited()
        self.post.assert_not_called()

    async def test_explicit_bot_and_two_targets_share_a_single_download(self):
        from bot import cloner
        with self.Session.begin() as db:
            db.add(BotAccount(id=3, owner_user_id=1, name="chosen", token="chosen"))
        task = self.clone(additional_channel_ids=[4], target_delay=1)
        # Reproduce a task saved before new tasks required channel-bound delivery.
        with self.Session.begin() as db:
            row = db.get(ScheduledTask, task)
            row.delivery_binding = None
            row.clone_config = {**row.clone_config, "settings": {**row.clone_config["settings"], "bot_id": 3}}
        file = self.path.parent / "photo.jpg"
        file.write_bytes(b"test")
        self.message.media = True
        self.post.side_effect = None
        self.post.return_value = {"ok": True, "result": {"message_id": 65}}
        with patch.object(cloner, "prepare_single_message", return_value={
            "ok": True, "type": "single", "files": [str(file)],
        }) as prepare:
            await worker.dispatch_task(1, task, now=self.due)
        prepare.assert_awaited_once()
        self.assertEqual(self.item()["last_status"], "sent", self.item())
        self.assertEqual([call.args[2]["chat_id"] for call in self.post.call_args_list], ["-100123", "-100456"])
        for call in self.post.call_args_list:
            self.assertEqual(call.args[:2], ("chosen", "sendPhoto"))
            self.assertEqual(json.loads(call.args[2]["reply_markup"]), {"inline_keyboard": [[self.button]]})
        self.assertFalse(file.exists())

    async def test_incomplete_album_and_no_receipt_never_fall_back_to_another_post(self):
        task = self.clone()
        self.message.grouped_id = 7
        self.client.get_messages.side_effect = [self.message, [None, self.message]]
        await worker.dispatch_task(1, task, now=self.due)
        self.assertIn("完整相册", self.item()["last_error"])
        self.post.assert_not_called()
        self.client.get_messages.side_effect = None
        self.message.grouped_id = None
        self.post.side_effect = None
        self.post.return_value = {}
        task = self.clone()
        await worker.dispatch_task(1, task, now=self.due)
        await worker.dispatch_task(1, task, now=self.due)
        self.post.assert_called_once()
        self.assertIn("未收到回执", self.item()["last_error"])


class ScheduledVideoDeliveryTests(ScheduleFixture):
    def setUp(self):
        super().setUp()
        from bot import scheduled_video
        self.enterContext(patch.object(scheduled_video, "ROOT", self.path.parent / "video"))
        self.clip = scheduled_video.ROOT / "1" / ("d" * 32 + ".mp4")
        self.clip.parent.mkdir(parents=True)
        self.clip.write_bytes(b"video fixture")
        self.button = {"text": "详情", "url": "https://example.org"}

    def video_task(self):
        task = self.create(content="<b>活动</b>", content_is_html=True, buttons=[self.button])
        with self.Session.begin() as db:
            db.get(ScheduledTask, task).video = {
                "key": self.clip.stem, "name": "party.mp4", "size": self.clip.stat().st_size,
            }
        return task

    async def test_two_workers_send_one_video_with_caption_and_button(self):
        def inspect_upload(token, method, data, files):
            self.assertEqual((current_tenant_user_id(), token, method), (1, "fake", "sendVideo"))
            self.assertEqual(data, {
                "chat_id": "-100123", "caption": "<b>活动</b>", "parse_mode": "HTML",
                "reply_markup": json.dumps({"inline_keyboard": [[self.button]]}, ensure_ascii=False),
            })
            self.assertEqual(files["video"].read(), b"video fixture")
            return {"ok": True, "result": {"message_id": 41}}

        self.post.side_effect = inspect_upload
        task = self.video_task()
        await asyncio.gather(*(worker.dispatch_task(1, task, now=self.due) for _ in range(2)))
        await worker.dispatch_task(1, task, now=self.due + self.day)
        self.post.assert_called_once()
        result = self.item()
        self.assertEqual((result["status"], result["last_message_id"]), ("completed", 41))
        self.assertIsNone(result["next_run_at"])

    async def test_missing_attachment_never_sends_caption_alone(self):
        task = self.video_task()
        self.clip.unlink()
        await worker.dispatch_task(1, task, now=self.due)
        self.post.assert_not_called()
        self.assertEqual(self.item()["status"], "failed")
        self.assertIn("视频附件", self.item()["last_error"])

    async def test_uncertain_video_response_no_resend(self):
        self.post.side_effect = bot_sender.BotApiNetworkError("timeout")
        task = self.video_task()
        await worker.dispatch_task(1, task, now=self.due)
        await worker.dispatch_task(1, task, now=self.due + self.day)
        self.post.assert_called_once()
        self.assertEqual(self.post.call_args.args[1], "sendVideo")
        self.assertEqual(self.item()["last_error"], worker.UNCERTAIN)
        self.assertEqual(self.item()["status"], "failed")
