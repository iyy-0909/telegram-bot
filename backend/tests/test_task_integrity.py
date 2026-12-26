"""Offline regressions for source identity, clone limits and listener edits."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from auth.tenant import tenant_scope
from bot import message_links
from db import crud_bot, crud_clone, crud_listener, crud_my_channels, crud_sent, database
from db.database import Base
from db.models import (
    Account, BotAccount, CloneTask, ListenerTask, MyChannel, SentMessage, SupportBot, UserAccount,
)


class RangeTests(unittest.TestCase):
    def test_requires_a_provable_source_for_both_endpoints(self):
        for start, end in [
            ("https://t.me/another_src/2", "https://t.me/third_src/4"),
            ("https://t.me/source_name/2", "@another_src/4"),
            ("https://t.me/another_src/2", ""),
            ("", "https://t.me/another_src/4"),
            ("https://t.me/source_name/4", "@source_name/2"),
            ("https://example.invalid/source_name/2", ""),
            ("https://t.me/source_name/0", ""),
            ("https://t.me/source_name/7/8", ""),
        ]:
            with self.subTest(start=start, end=end), self.assertRaises(ValueError):
                message_links.validate_message_range("@source_name", start, end)

    def test_same_source_alternatives_and_open_bounds(self):
        self.assertEqual((2, 4), message_links.validate_message_range(
            "https://t.me/Source_name", "@source_name/2", "t.me/s/source_name/4?single"))
        self.assertEqual((None, 4), message_links.validate_message_range(
            -100314159, "", "https://t.me/c/314159/4"))
        self.assertEqual((2, None), message_links.validate_message_range(
            "@source_name", "https://telegram.me/Source_name/2?t=4", ""))
        self.assertEqual((None, None), message_links.validate_message_range("@source_name", "", ""))


class TaskIntegrityTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.engine = create_engine(f"sqlite:///{Path(tmp) / 'tasks.db'}")
        self.addCleanup(self.engine.dispose)
        Base.metadata.create_all(self.engine)
        self.sessions = sessionmaker(bind=self.engine, expire_on_commit=False)
        for module in (crud_bot, crud_clone, crud_listener, crud_my_channels, crud_sent, database):
            self.enterContext(patch.object(module, "SessionLocal", self.sessions))
        with self.sessions.begin() as db:
            db.add(UserAccount(id=1, username="owner", password_hash="unused", plan_tier="paid"))
            db.add(Account(id=1, name="demo", session_path="unused", owner_user_id=1))
            db.flush()
            db.add(CloneTask(id=6, owner_user_id=1, name="history", source_channel="@source_a", account_id=1))
            db.add(ListenerTask(id=7, owner_user_id=1, name="live", source_channel="@source_a",
                                enabled=True, status="running", account_id=1))
        self.enterContext(tenant_scope(1))

    def test_numeric_link_and_username_must_share_a_verified_owner_binding(self):
        from datetime import datetime
        with self.sessions.begin() as db:
            db.add(MyChannel(owner_user_id=1, title="demo", chat_id="-100314159", username="@source_a",
                             last_check_at=datetime.utcnow()))
        url = "https://t.me/c/314159/42"
        self.assertEqual(message_links.validate_message_range(
            "@source_a", url, "", owner_user_id=1), (42, None))
        with tenant_scope(2), self.assertRaisesRegex(ValueError, "无法核实"):
            message_links.validate_message_range("@source_a", url, "", owner_user_id=2)
        with self.assertRaisesRegex(ValueError, "无法核实"):
            message_links.validate_message_range("@source_b", url, "", owner_user_id=1)
        with self.sessions.begin() as db:
            row = db.query(MyChannel).one()
            row.last_error = "检查失败"
        with self.assertRaisesRegex(ValueError, "无法核实"):
            message_links.validate_message_range("@source_a", url, "", owner_user_id=1)
        with self.sessions.begin() as db:
            db.query(MyChannel).one().last_error = ""
        changed = crud_my_channels.update_my_channel(row.id, {"username": "@source_b"})
        self.assertIsNone(changed.last_check_at)
        with self.assertRaisesRegex(ValueError, "无法核实"):
            message_links.validate_message_range("@source_b", url, "", owner_user_id=1)

    def test_shared_bot_cannot_be_deleted_while_bound_to_support(self):
        with self.sessions.begin() as db:
            db.add(BotAccount(owner_user_id=1, id=12, name="demo", token="offline"))
            db.flush()
            db.add(SupportBot(owner_user_id=1, name="support", bot_id=12))
        with self.assertRaisesRegex(ValueError, "客服"):
            crud_bot.delete_bot(12)
        with self.sessions() as db:
            self.assertIsNotNone(db.get(BotAccount, 12))

    def test_merged_update_with_one_foreign_endpoint_rejected_before_commit(self):
        crud_clone.update_clone_task(6, {"start_message_url": "https://t.me/source_a/3"})
        with self.assertRaisesRegex(ValueError, "源频道"):
            crud_clone.update_clone_task(6, {"end_message_url": "https://t.me/source_b/5"})
        with self.assertRaisesRegex(ValueError, "源频道"):
            crud_clone.update_clone_task(6, {"source_channel": "@source_b"})
        self.assertFalse(crud_clone.get_clone_task(6).end_message_url)

    def test_history_keeps_source_after_progress_reset(self):
        crud_sent.mark_message_sent(6, 300)
        crud_clone.update_clone_progress(6, 300)
        for progress in (300, 0):
            crud_clone.update_clone_task(6, {"last_message_id": progress})
            with self.assertRaisesRegex(ValueError, "新建"):
                crud_clone.update_clone_task(6, {"source_channel": "@source_b"})
            self.assertEqual("@source_a", crud_clone.get_clone_task(6).source_channel)
        crud_clone.update_clone_task(6, {"source_channel": "https://t.me/SOURCE_A"})
        self.assertTrue(crud_sent.is_message_sent(6, 300))

    def test_listener_with_history_cannot_silently_change_sources(self):
        crud_listener.mark_listener_message_sent(7, "@target", 300)
        crud_listener.update_listener_status(7, enabled=False, status="stopped")
        with self.assertRaisesRegex(ValueError, "新建"):
            crud_listener.update_listener_task(7, {"source_channel": "@source_b"})
        self.assertEqual("@source_a", crud_listener.get_listener_task(7).source_channel)

    def test_unused_task_can_correct_source_but_running_task_cannot(self):
        self.assertEqual("@source_b", crud_clone.update_clone_task(6, {"source_channel": "@source_b"}).source_channel)
        crud_clone.update_clone_task(6, {"status": "running"})
        with self.assertRaises(ValueError):
            crud_clone.update_clone_task(6, {"source_channel": "@source_c"})
        with self.assertRaises(ValueError):
            crud_listener.update_listener_task(7, {"source_channel": "@source_b"})

    def test_recreation_cannot_recycle_deleted_task_receipts(self):
        crud_sent.mark_message_sent(6, 123)
        self.assertTrue(crud_clone.delete_clone_task(6))
        new = crud_clone.create_clone_task(dict(name="new", source_channel="@source_b", account_id=1,
                                                owner_user_id=1, clone_limit=100))
        self.assertGreater(new.id, 6)
        self.assertFalse(crud_sent.is_message_sent(new.id, 123))
        self.assertEqual(100, crud_clone.effective_clone_limit(new))
        with self.sessions() as db:
            self.assertEqual(1, db.query(SentMessage).filter_by(task_id=6).count())

    def test_limits_distinguish_legacy_defaults_from_confirmed_limits(self):
        self.assertEqual(0, crud_clone.effective_clone_limit(crud_clone.get_clone_task(6)))
        new = crud_clone.create_clone_task(dict(owner_user_id=1, source_channel="@new_source",
                                                name="无界面默认值", account_id=1))
        self.assertEqual(100, crud_clone.effective_clone_limit(new))
        for number in (1, 0, 100):
            task = crud_clone.update_clone_task(6, {"clone_limit": number})
            self.assertEqual(number, crud_clone.effective_clone_limit(task))
        with self.assertRaises(ValueError):
            crud_clone.update_clone_task(6, {"clone_limit": -1})

    def test_listener_version_ignores_traffic_and_blocks_stale_edits(self):
        old = crud_listener.listener_edit_version(crud_listener.get_listener_task(7))
        crud_listener.update_listener_last_received([7])
        self.assertEqual(old, crud_listener.listener_edit_version(crud_listener.get_listener_task(7)))
        crud_listener.update_listener_status(7, enabled=False, status="stopped")
        with self.assertRaises(crud_listener.ListenerEditConflict):
            crud_listener.update_listener_task(7, dict(edit_version=old, name="old",
                                                        enabled=True, status="running"))
        current = crud_listener.get_listener_task(7)
        self.assertEqual((False, "stopped", "live"), (current.enabled, current.status, current.name))
        version = crud_listener.listener_edit_version(current)
        saved = crud_listener.update_listener_task(7, dict(name="new", edit_version=version))
        self.assertEqual((False, "stopped", "new"), (saved.enabled, saved.status, saved.name))
        with self.assertRaises(crud_listener.ListenerEditConflict):
            crud_listener.update_listener_task(7, dict(name="stale", edit_version=version))

    def test_explicit_control_bot_toggle_passes_the_version_it_read(self):
        from bot import control_bot
        with patch.object(control_bot, "reload_handlers"):
            result = control_bot.handle_task_set("listener 7 enabled false")
        self.assertIn("已更新", result)
        self.assertFalse(crud_listener.get_listener_task(7).enabled)
