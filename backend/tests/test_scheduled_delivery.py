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
        models = (UserAccount, BotAccount, MyChannel, ScheduledTask)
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
            return store.save_task(1, payload, now=self.due - self.day)["id"]

    def item(self):
        return store.list_tasks(1)["items"][0]


class ScheduledDeliveryTests(ScheduleFixture):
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
                       enabled=True, send_now=True, buttons=[], end_time=None)
        with tenant_scope(1):
            item = store.save_task(1, payload, now=now)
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
        self.edit.side_effect = RuntimeError("private-test")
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
