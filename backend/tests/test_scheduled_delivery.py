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
        task = self.clone(bot_id=3, additional_channel_ids=[4], target_delay=1)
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
