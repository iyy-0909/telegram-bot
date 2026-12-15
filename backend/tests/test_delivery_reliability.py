import tempfile
import unittest
from contextlib import ExitStack
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from auth.tenant import tenant_scope
from bot import clone_send_events, cloner, handlers, listener_catchup, listener_events
from db import crud_listener, crud_search_bots, crud_sent, task_overview
from db.database import Base
from db.models import Account, CloneTask, ListenerTask, MyChannel, SearchBot, SearchBotChannelSubmission, UserAccount


class DeliveryReliabilityTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        directory = stack.enter_context(tempfile.TemporaryDirectory())
        engine = create_engine("sqlite:///" + (Path(directory) / "dispatch.db").as_posix())
        stack.callback(engine.dispose)
        Base.metadata.create_all(engine)
        self.sessions = sessionmaker(bind=engine, expire_on_commit=False)
        for module in (cloner, handlers, clone_send_events, listener_catchup, listener_events,
                       crud_listener, crud_search_bots, crud_sent, task_overview):
            stack.enter_context(patch.object(module, "SessionLocal", self.sessions))
        stack.enter_context(patch.object(listener_events, "notify_listener_event_background"))
        self.client = MagicMock()
        stack.enter_context(patch.object(handlers.account_manager, "get_client", return_value=self.client))
        self.now = datetime.utcnow()
        with tenant_scope(), self.sessions.begin() as db:
            for key in (1, 2):
                db.add(UserAccount(
                    id=key, username=f"member{key}", role="user", status="active",
                    plan_tier="paid", password_hash="test",
                    feature_keys_json='["listener_tasks","clone_tasks"]',
                    access_expires_at=self.now + timedelta(days=7),
                ))
                db.add(Account(id=key, owner_user_id=key, name=f"a{key}",
                               session_path=f"local{key}", enabled=True))
            db.flush()
            self.clone = CloneTask(
                id=5, owner_user_id=1, name="clone", source_channel="@src1",
                target_channels='["@target1","@target2"]', account_id=1,
                enable_listener=True, status="done",
            )
            db.add(self.clone)
            db.flush()
            for key in (1, 2):
                db.add(ListenerTask(
                    id=key, owner_user_id=key, name=f"L{key}", source_channel=f"@src{key}",
                    account_id=key, target_channels=self.clone.target_channels, enabled=True,
                    status="running", last_received_at=self.now, clone_task_id=5 if key == 1 else None,
                    listen_required_keywords='["keep"]',
                ))

    def event(self, target, mid, kind, group=None):
        row = listener_events.add_listener_send_event(
            task_id=1, task_name="L1", source_channel="@src1", target=target,
            source_message_id=mid, grouped_id=group, event_type=kind, status=kind,
        )
        self.assertIsNotNone(row)

    def test_album_results_are_per_target_and_retry_cannot_erase_success(self):
        self.event("@target1", 101, "success", 22)
        self.event("@target2", 102, "failed", 22)
        self.event("@TARGET1", 102, "deduped", 22)
        stats, latest = task_overview.event_overview([crud_listener.get_listener_task(1)], listener=True)
        self.assertEqual(stats[1], dict(success=1, failed=1, skipped=0))
        self.assertEqual(latest[1]["event_type"], "failed")
        self.event("@target2", 101, "success", 22)
        events = listener_events.get_listener_send_events(task_id=1)
        self.assertCountEqual([(r["target"], r["event_type"]) for r in events],
                              [("@target1", "success"), ("@target2", "success")])

    def test_clone_resync_preserves_manual_stop_and_receipts(self):
        crud_listener.mark_listener_message_sent(1, "@target1", 10)
        crud_listener.update_listener_status(1, enabled=False, status="stopped")
        self.clone.name = "updated"
        result = crud_listener.sync_clone_task_to_listener_tasks(self.clone)
        self.assertEqual(result.get("updated"), 1, result)
        task = crud_listener.get_listener_task(1)
        self.assertFalse(task.enabled)
        self.assertIn("updated", task.name)
        self.assertEqual(task.last_received_at, self.now)
        self.assertEqual(task.listen_required_keywords, '["keep"]')
        self.assertTrue(crud_listener.is_listener_message_sent(1, "@target1", 10))

    async def test_registry_reload_from_one_tenant_keeps_both_and_rolls_back_failure(self):
        with patch.object(handlers, "_registered_handlers", []), \
                patch.object(handlers, "_registered_listener_groups", []), \
                patch.object(handlers, "_handler_event_loop", None), tenant_scope(1):
            handlers.register_handlers()
            groups = handlers.get_registered_listener_snapshot()
            self.assertEqual({g["account_id"] for g in groups}, {1, 2})
            self.client.add_event_handler.side_effect = [None, RuntimeError("unavailable")]
            with self.assertRaises(RuntimeError):
                handlers.register_handlers()
            self.assertEqual(handlers.get_registered_listener_snapshot(), groups)
            self.client.remove_event_handler.assert_called_once()
            handlers.clear_handlers()

    async def test_catchup_includes_hole_before_later_success_and_excludes_filtered(self):
        for target in ("@target1", "@target2"):
            for mid in (99, 101):
                crud_listener.mark_listener_message_sent(1, target, mid)
            self.event(target, 102, "filtered")
        self.event("@target1", 100, "success")
        self.event("@target2", 100, "failed")
        rows = [dict(source_message_id=mid, messages=[]) for mid in range(98, 103)]
        with patch.object(listener_catchup, "get_source_content_items_after", return_value=rows):
            plan = await listener_catchup.build_listener_catchup_plan(crud_listener.get_listener_task(1))
        self.assertEqual(plan["items"], [dict(source_message_id=100, grouped_id=None,
                                              targets=["@target2"], failed_targets=["@target2"])])

    async def test_clone_retry_only_sends_failed_destination(self):
        task = SimpleNamespace(id=5, name="clone", account_id=1, source_channel="@src1",
                               bot_id=None, filter_qr_code=False)
        args = (None, task, ["@target1", "@target2"], 999, None, "single",
                SimpleNamespace(message="test", entities=[]), "test")
        send = AsyncMock(side_effect=[{"target_message_ids": [3]}, False, {"target_message_ids": [4]}])
        with patch.object(cloner, "prepare_single_message", return_value={"ok": True, "files": [], "text": "test"}), \
                patch.object(cloner, "_build_clone_target_payload", return_value={"text": "test"}), \
                patch.object(cloner.send_queue, "send", send):
            self.assertFalse(await cloner.send_to_targets(*args, delay=0))
            self.assertFalse(crud_sent.is_message_sent(5, 999))
            self.assertTrue(await cloner.send_to_targets(*args, delay=0))
            self.assertTrue(crud_sent.is_message_sent(5, 999))
        self.assertEqual(send.await_count, 3)
        self.assertIn("@target2", str(send.await_args))

    async def test_clone_handoff_uses_album_receipt_and_filter_and_honors_stop(self):
        latest = SimpleNamespace(id=101, media=True, grouped_id=88)
        clone_send_events.add_clone_send_event(
            task_id=5, target="@target1", source_message_id=101, grouped_id=88,
            source_message_url="https://t.me/src1/101", target_message_url="https://t.me/target1/10",
        )
        cloner._record_clone_content_filter(self.clone, ["@target2"], 101, 88, "filtered")
        with patch.object(listener_catchup, "get_latest_message", return_value=latest) as read:
            result = await listener_catchup.check_latest_content_consistency(self.clone)
        self.assertTrue(result["consistent"])
        read.assert_awaited_once_with(self.client, "@src1")
        with (
            patch.object(cloner, "check_latest_content_consistency", return_value=result),
            patch.object(cloner, "load_current_clone_runtime_task", return_value=None),
            patch.object(cloner, "update_clone_task") as update,
        ):
            self.assertTrue((await cloner.enter_listener_after_clone(self.clone))["cancelled"])
        update.assert_not_called()

    def test_restore_interval_is_scoped_to_completed_cursor_and_excludes_filters(self):
        task = self.clone
        task.single_delay = 36000
        task.last_message_id = 40
        self.assertEqual(cloner.remaining_clone_interval(task), 0)
        sent = crud_sent.mark_message_sent(task.id, 40, 12345)
        now = sent.created_at + timedelta(seconds=15, milliseconds=500)
        self.assertEqual(cloner.remaining_clone_interval(task, now=now), 35985)
        self.assertEqual(cloner.remaining_clone_interval(task, now=now + timedelta(hours=10)), 0)
        task.last_message_id = 41
        self.assertEqual(cloner.remaining_clone_interval(task), 0)
        crud_sent.mark_message_sent(task.id, 41)
        cloner._record_clone_content_filter(task, ["@target1"], 41, None, "filtered")
        self.assertEqual(cloner.remaining_clone_interval(task), 0)

    async def test_restored_clone_wait_is_interruptible_before_first_send(self):
        async def messages(*args, **kwargs):
            yield SimpleNamespace(id=42, message="test", grouped_id=None)

        self.client.iter_messages = messages
        task = SimpleNamespace(id=5, owner_user_id=1, name="clone", account_id=1,
                               source_channel="@src1", target_channels=self.clone.target_channels,
                               last_message_id=41, single_delay=36000, target_delay=1)
        crud_sent.mark_message_sent(task.id, 41)
        with (
            patch.object(cloner, "send_to_targets") as send,
            patch.object(cloner, "wait_or_stop", return_value=True) as wait,
            patch.object(cloner, "notify_task_event"),
            patch.object(cloner, "update_clone_task"),
            patch.object(cloner, "mark_stopped") as stopped,
        ):
            await cloner.clone_task(task, restoring=True)
        wait.assert_awaited_once()
        self.assertGreater(wait.await_args.args[0], 35990)
        stopped.assert_called_once_with(task.id)
        send.assert_not_awaited()

    async def test_dates_and_later_album_caption_filter_without_stopping_clone(self):
        async def messages(*args, **kwargs):
            for mid, caption, group in (
                (1, "12.1 特惠", None), (2, "今晚见", 22), (3, "春节快乐", 22),
                (4, "今天正常营业", None),
            ):
                yield SimpleNamespace(id=mid, message=caption, grouped_id=group)

        self.client.iter_messages = messages
        self.clone.filter_dates_holidays = True
        self.clone.enable_listener = False
        with self.sessions.begin() as db:
            db.merge(self.clone)
        with (
            patch.object(cloner, "process_content_async", return_value={"text": "今天正常营业"}) as process,
            patch.object(cloner, "send_to_targets", return_value=True) as send,
            patch.object(cloner, "notify_task_event"),
            patch.object(cloner, "update_my_channel_clone_status"),
            patch.object(cloner, "update_clone_progress") as progress,
            patch.object(cloner, "update_clone_task"),
            patch.object(cloner, "wait_clone_limit_for_next_item", return_value=False),
        ):
            await cloner.clone_task(self.clone)
        process.assert_awaited_once()
        send.assert_awaited_once()
        self.assertEqual(send.await_args.args[3], 4)
        self.assertEqual([c.args[1] for c in progress.call_args_list], [1, 3, 4])
        with self.sessions() as db:
            events = db.query(cloner.CloneSendEvent).all()
            self.assertCountEqual([e.source_message_id for e in events], [1, 1, 3, 3])
            for event in events:
                self.assertEqual(event.status, "filtered")
                self.assertIn("12.1" if event.source_message_id == 1 else "春节", event.message)

    async def test_clone_cursor_does_not_jump_past_failure(self):
        async def messages(*args, **kwargs):
            for mid in (1, 2, 3):
                yield SimpleNamespace(id=mid, message="test", grouped_id=None)

        self.client.iter_messages = messages
        task = SimpleNamespace(id=5, name="clone", account_id=1, source_channel="@src1",
                               target_channels=self.clone.target_channels, last_message_id=0,
                               single_delay=1, target_delay=1)
        with (
            patch.object(cloner, "process_current_clone_content", return_value=(task, {"text": "test"})),
            patch.object(cloner, "send_to_targets", side_effect=[True, False, True]) as send,
            patch.object(cloner, "wait_clone_limit_for_next_item", return_value=False),
            patch.object(cloner, "notify_task_event"),
            patch.object(cloner, "notify_error"),
            patch.object(cloner, "update_clone_progress") as progress,
            patch.object(cloner, "update_clone_task") as update,
            patch.object(cloner, "enter_listener_after_clone") as listen,
        ):
            await cloner.clone_task(task)
        self.assertEqual(send.await_count, 3)
        progress.assert_called_once_with(5, 1)
        self.assertEqual(update.call_args.args[1]["status"], "error")
        listen.assert_not_called()

    async def test_preview_selection_and_disabled_targets_are_owner_scoped(self):
        with self.sessions.begin() as db:
            db.add(MyChannel(owner_user_id=1, username="@target2", title="off", status="disabled"))
            db.add(MyChannel(owner_user_id=2, username="@target1", title="other", status="disabled"))
        rows = [dict(source_message_id=mid, messages=[]) for mid in (3, 4, 5)]
        task = crud_listener.get_listener_task(1)
        with patch.object(listener_catchup, "get_recent_source_content_items", return_value=rows):
            plan = await listener_catchup.build_listener_catchup_plan(task)
            selected = listener_catchup.select_catchup_items(plan, 2)
            self.assertEqual([r["source_message_id"] for r in selected], [4, 5])
            self.assertTrue(all(r["targets"] == ["@target1"] for r in selected))
            rows.append(dict(source_message_id=6, messages=[]))
            changed = await listener_catchup.build_listener_catchup_plan(task)
            self.assertNotEqual(plan["plan_id"], changed["plan_id"])

    def test_current_collection_is_per_bot_and_excludes_superseded_submissions(self):
        with self.sessions.begin() as db:
            db.add(MyChannel(id=1, owner_user_id=1, username="@target1", title="channel", status="enabled"))
            for key in (1, 2):
                db.add(SearchBot(id=key, owner_user_id=1, username=f"@search{key}", name=f"bot{key}"))
            db.flush()
            for key in (1, 2, 1):
                db.add(SearchBotChannelSubmission(
                    owner_user_id=1, my_channel_id=1, search_bot_id=key,
                    collection_status="collected", is_current=True,
                ))
        with tenant_scope(1):
            bots = crud_search_bots.list_search_bots()
            self.assertEqual([bot["current_channel_count"] for bot in bots], [1, 1])
            self.assertFalse(crud_search_bots.get_submission(1)["is_current"])
            self.assertTrue(crud_search_bots.get_submission(2)["is_current"])
            crud_search_bots.update_submission_status(3, {"collection_status": "not_collected"})
            bots = crud_search_bots.list_search_bots()
            self.assertEqual([bot["current_channel_count"] for bot in bots], [1, 0])
