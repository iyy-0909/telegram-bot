import asyncio
import tempfile
import unittest
from contextlib import ExitStack, contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from auth import runtime_access
from auth.tenant import tenant_scope
from bot import bot_distributor, clone_send_events, cloner, handlers, listener_catchup, listener_events, send_queue
from bot.clone_manager import CloneWorkerManager
from bot.runtime_queue import RuntimeQueueState
from db import crud_clone, crud_listener, crud_search_bots, crud_sent, task_overview
from db.database import Base
from db.models import (
    Account, BotAccount, CloneTask, ListenerTask, MyChannel, SearchBot, SearchBotChannelSubmission, UserAccount,
)


class DeliveryReliabilityTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        directory = stack.enter_context(tempfile.TemporaryDirectory())
        engine = create_engine("sqlite:///" + (Path(directory) / "dispatch.db").as_posix())
        stack.callback(engine.dispose)
        Base.metadata.create_all(engine)
        self.sessions = sessionmaker(bind=engine, expire_on_commit=False)
        for module in (cloner, handlers, clone_send_events, listener_catchup, listener_events, runtime_access, crud_clone,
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

    @contextmanager
    def history(self, *, limit=1, end=3, groups=None, filtered=(), targets='["@target1"]'):
        """Exercise the real worker, queue, distributor and temporary SQLite DB."""
        pages, read = [], []
        manager = CloneWorkerManager()
        bot = BotAccount(id=1, enabled=True, owner_user_id=1, name="unit", token="test")
        settings = {"global_send_delay": 0, "send_retry_count": 2, "send_retry_delay": 0}

        async def history_page(source, *, min_id, max_id, reverse, limit):
            pages.append((min_id, max_id, limit))
            for mid in range(min_id + 1, min(end + 1, max_id, min_id + limit + 1)):
                read.append(mid)
                yield SimpleNamespace(id=mid, message=str(mid), entities=[], media=None,
                                      grouped_id=(groups or {}).get(mid))

        async def process(text, task, **kwargs):
            return task, {"text": text, "blocked": int(text) in filtered}

        async def prepare(messages, text):
            return {"ok": True, "type": "text", "text": text, "files": []}

        self.client.get_messages = AsyncMock(return_value=[SimpleNamespace(id=end)])
        self.client.iter_messages = history_page
        with (
            tenant_scope(1),
            patch.object(cloner, "notify_task_event"),
            patch.object(cloner, "notify_error") as notify,
            patch.object(cloner, "process_current_clone_content", side_effect=process),
            patch.object(cloner, "prepare_single_message", side_effect=prepare),
            patch.object(cloner, "prepare_album", side_effect=prepare),
            patch.object(cloner, "disabled_target_keys", return_value=set()),
            patch.object(cloner, "update_my_channel_clone_status"),
            patch.object(cloner, "wait_clone_limit_for_next_item", return_value=False),
            patch.object(cloner, "send_queue", send_queue.SendQueue()),
            patch.object(handlers, "reload_handlers"),
            patch.object(send_queue, "get_send_settings", return_value=settings),
            patch.object(send_queue, "runtime_queue_state", RuntimeQueueState()) as queue_state,
            patch.object(send_queue, "wait_or_stop", return_value=False),
            patch.object(bot_distributor, "notify_error"),
            patch.object(bot_distributor, "get_bot_for_target", return_value=bot),
            patch.object(bot_distributor, "update_bot_error") as health,
            patch.object(bot_distributor, "bot_send_prepared", return_value={"message_id": 700}) as send,
        ):
            with self.sessions.begin() as db:
                db.add(bot)
                row = db.get(CloneTask, self.clone.id)
                row.enable_listener = False
                row.status = "idle"
                row.target_channels = targets
                row.clone_limit = limit
                row.clone_limit_explicit = True
            yield SimpleNamespace(manager=manager, send=send, pages=pages, read=read, health=health,
                                  queue_state=queue_state, notify=notify)

    async def run_history(self, case, *, resume=False):
        start = case.manager.resume if resume else case.manager.start
        result = await start(self.clone.id)
        self.assertTrue(result["ok"], result)
        await case.manager.workers[self.clone.id]
        return crud_clone.get_clone_task(self.clone.id)

    async def test_album_around_failed_message_only_retries_the_gap_after_restart(self):
        with self.history(limit=0, end=22, groups={20: 900, 22: 900}) as case, patch(
            "bot.clone_scan.PAGE_SIZE", 2,
        ):
            crud_clone.update_clone_task(5, {"start_message_url": "https://t.me/src1/20"})
            case.send.side_effect = [{"message_id": 700}, ValueError("确定未发送"), {"message_id": 701}]
            first = await self.run_history(case)
            self.assertEqual((first.status, first.last_message_id, first.clone_delivered_count), ("error", 20, 1))
            self.assertTrue(crud_sent.is_album_sent(5, 900))
            self.assertFalse(crud_sent.is_message_sent(5, 21))
            case.manager = CloneWorkerManager()
            case.read.clear()
            result = await self.run_history(case)
            self.assertEqual(case.read, [21, 22])
            self.assertEqual([c.kwargs["prepared"]["text"] for c in case.send.await_args_list], ["20", "21", "21"])
            self.assertEqual((result.status, result.last_message_id, result.clone_delivered_count), ("done", 22, 2))
            self.assertTrue(crud_sent.is_message_sent(5, 21))

    async def test_disabled_clone_is_idle_until_explicitly_enabled_then_started(self):
        from api import server
        from db import crud, crud_bot
        from db.models import ChannelRule

        request = SimpleNamespace(state=SimpleNamespace(current_user={"id": 1, "plan_tier": "paid"}))
        options = dict(name="new", source_channel="@src1", target_channels='["@target1"]', account_id=1)
        with (
            tenant_scope(1),
            patch.object(server.user_store, "SessionLocal", self.sessions),
            patch.object(crud, "SessionLocal", self.sessions),
            patch.object(crud_bot, "get_bot_for_target", return_value=SimpleNamespace(token="fixture")),
            patch.object(server, "request_reload_handlers"),
            patch("bot.clone_manager.clone_task", new_callable=AsyncMock) as run,
        ):
            created = server.api_create_clone_task(
                server.CloneTaskCreate(**options, enabled=False, enable_listener=True), request,
            )
            task_id = created["id"]
            self.assertEqual((created["enabled"], created["status"]), (False, "idle"))
            with self.sessions() as db:
                self.assertFalse(db.get(CloneTask, task_id).enabled)
                for model in (ListenerTask, ChannelRule):
                    self.assertFalse(db.query(model).filter_by(clone_task_id=task_id, enabled=True).first())
            manager = CloneWorkerManager()
            for command in (manager.start, manager.resume):
                rejected = await command(task_id)
                self.assertFalse(rejected["ok"])
                self.assertIn("启用", rejected["message"])
                self.assertFalse(manager.is_running(task_id))
            with self.assertRaisesRegex(ValueError, "启用"):
                crud_clone.update_clone_task(task_id, {"status": "running"})
            self.assertEqual(crud_clone.get_clone_task(task_id).status, "idle")
            enabled = crud_clone.update_clone_task(task_id, {"enabled": True})
            self.assertEqual((enabled.enabled, enabled.status), (True, "idle"))
            run.assert_not_awaited()
            self.assertTrue((await manager.start(task_id))["ok"])
            await manager.workers[task_id]
            run.assert_awaited_once()
            default = server.api_create_clone_task(server.CloneTaskCreate(**options), request)
            self.assertEqual((default["enabled"], default["status"]), (True, "idle"))
            self.assertEqual(run.await_count, 1)

    async def test_clone_disabled_between_start_check_and_write_does_not_launch(self):
        def concurrent_edit(task_id, data):
            crud_clone.update_clone_task(task_id, {"enabled": False})
            return crud_clone.update_clone_task(task_id, data)

        with self.history() as case, patch("bot.clone_manager.update_clone_task", side_effect=concurrent_edit):
            result = await case.manager.start(5)
            self.assertFalse(result["ok"])
            self.assertIn("启用", result["message"])
            self.assertFalse(case.manager.workers or case.manager.stop_events)
            self.assertEqual(crud_clone.get_clone_task(5).status, "idle")
            case.send.assert_not_awaited()

    async def test_history_stops_reading_as_soon_as_quota_is_spent(self):
        with self.history(end=100000) as case:
            task = await self.run_history(case)
            self.assertEqual((task.status, task.last_message_id, task.clone_delivered_count), ("done", 1, 1))
            self.assertEqual(case.pages, [(0, 100001, 1)])
            self.assertEqual(case.read, [1])
            await self.run_history(case)
            case.send.assert_awaited_once()
            self.assertEqual(case.read, [1])

    async def test_public_private_range_rechecks_current_channel_before_reading(self):
        from telethon import types
        from db import database

        with self.history() as case, patch.object(database, "SessionLocal", self.sessions):
            with self.sessions.begin() as db:
                db.add(MyChannel(owner_user_id=1, title="checked", username="@src1", chat_id="-100314159",
                                 last_check_at=self.now))
                db.get(CloneTask, 5).start_message_url = "https://t.me/c/314159/2"
            moved = MagicMock(spec=types.Channel, id=271828)
            current = MagicMock(spec=types.Channel, id=314159)
            self.client.get_entity = AsyncMock(side_effect=[moved, ValueError("unavailable"), current])
            for _ in range(2):
                self.assertEqual((await self.run_history(case)).status, "error")
                self.client.get_messages.assert_not_awaited()
                self.assertFalse(case.read)
                case.send.assert_not_awaited()
            self.assertEqual((await self.run_history(case)).status, "done")
            self.client.get_entity.assert_awaited_with("@src1")
            self.client.get_messages.assert_awaited_once_with(current, limit=1)
            self.assertEqual(case.read, [2])
            case.send.assert_awaited_once()

    async def test_earlier_start_does_not_hide_a_partially_delivered_group_at_the_limit(self):
        with self.history(limit=1, end=25, targets='["@target1","@target2"]') as case:
            crud_clone.update_clone_task(5, {"start_message_url": "https://t.me/src1/22"})

            async def pause_first(**kwargs):
                case.manager.pause(5)
                return {"message_id": 123}

            case.send.side_effect = pause_first
            self.assertEqual((await self.run_history(case)).status, "paused")
            case.send.side_effect = None
            crud_clone.update_clone_task(5, {"start_message_url": "https://t.me/src1/20"})
            task = await self.run_history(case, resume=True)
            self.assertEqual((task.status, task.clone_delivered_count), ("done", 1))
            self.assertEqual([(call.kwargs["chat_id"], call.kwargs["prepared"]["text"])
                              for call in case.send.await_args_list], [("@target1", "22"), ("@target2", "22")])
            self.assertTrue(crud_sent.is_message_sent(5, 22))
            self.assertFalse(crud_sent.is_message_sent(5, 20))
            crud_clone.update_clone_task(5, {"clone_limit": 2})
            task = await self.run_history(case)
            self.assertEqual(task.clone_delivered_count, 2)
            self.assertEqual([call.kwargs["prepared"]["text"] for call in case.send.await_args_list],
                             ["22", "22", "20", "20"])

    async def test_media_detection_and_caption_guard_survive_clone_processing(self):
        result = {"text": "test", "_protect_caption": True}
        with patch.object(cloner, "process_content_async", return_value=result) as process, \
                patch.object(cloner, "send_to_targets", return_value=True) as send:
            for group, photo, expected in ((None, None, False), (None, True, True), (34, None, True)):
                # A non-downloadable web preview is still a text message.
                msg = SimpleNamespace(id=1, message="test", media=object(), photo=photo, entities=[])
                item = {"messages": [msg], "type": "album" if group else "single", "grouped_id": group}
                await cloner._process_clone_group(None, self.clone, item, stop_event=None, first_send=True)
                self.assertIs(process.await_args.kwargs["has_media"], expected)
                payload = send.await_args.args[7]
                self.assertTrue(payload["_protect_caption"])
                prepared = cloner._build_clone_target_payload(
                    {"files": []}, msg, payload, self.clone, "@target1", raw_text="test", passthrough=False,
                )
                self.assertTrue(prepared["_protect_caption"])

    async def test_history_limit_ignores_filter_and_dedupe_counts_album_once_across_targets(self):
        with self.history(end=12, filtered=(1,), groups={3: 22, 4: 22},
                          targets='["@target1","@target2"]') as case:
            crud_sent.mark_message_sent(5, 2)
            task = await self.run_history(case)
            self.assertEqual((task.status, task.last_message_id, task.clone_delivered_count), ("done", 4, 1))
            self.assertEqual(case.send.await_count, 2)
            self.assertEqual([call.kwargs["prepared"]["text"] for call in case.send.await_args_list], ["3", "3"])
            self.assertTrue(crud_sent.is_album_sent(task.id, 22))
            self.assertEqual(len(clone_send_events.delivered_targets(task, 4, 22)), 2)

    async def test_short_inclusive_range_under_quota_stops_at_specified_end(self):
        with self.history(limit=50, end=100000) as case, patch.object(
            cloner, "validate_message_range", return_value=(7, 8),
        ):
            with self.sessions.begin() as db:
                row = db.get(CloneTask, 5)
                row.start_message_url = "https://t.me/src1/7"
                row.end_message_url = "https://t.me/src1/8"
            task = await self.run_history(case)
            self.assertEqual((task.status, task.last_message_id, task.clone_delivered_count), ("done", 8, 2))
            self.assertEqual(case.read, [7, 8])
            self.client.get_messages.assert_not_awaited()

    async def test_history_zero_limit_and_album_crossing_page_do_not_drop_interleaved_posts(self):
        with self.history(limit=0, end=5, groups={2: 800, 4: 800},
                          filtered=(1,)) as case, patch("bot.clone_scan.PAGE_SIZE", 2):
            task = await self.run_history(case)
            self.assertEqual((task.status, task.last_message_id, task.clone_delivered_count), ("done", 5, 3))
            self.assertEqual(case.pages, [(0, 6, 2), (2, 6, 2), (4, 6, 2)])
            self.assertEqual([call.kwargs["prepared"]["text"] for call in case.send.await_args_list],
                             ["2", "3", "5"])
            self.assertTrue(crud_sent.is_album_sent(task.id, 800))

    async def check_in_flight(self, *, pause):
        started, release = asyncio.Event(), asyncio.Event()

        async def send(**kwargs):
            started.set()
            await release.wait()
            return {"message_id": 700}

        with self.history(targets='["@target1","@target2"]') as case:
            case.send.side_effect = send
            manager = case.manager
            self.assertTrue((await manager.start(5))["ok"])
            worker = manager.workers[5]
            try:
                await asyncio.wait_for(started.wait(), timeout=10)
                response = manager.pause(5) if pause else await manager.stop(5)
                self.assertTrue(response["in_flight"])
                self.assertFalse((await manager.resume(5))["ok"])
            finally:
                release.set()
                await worker
            task = crud_clone.get_clone_task(5)
            self.assertEqual(task.status, "paused" if pause else "stopped")
            self.assertEqual(task.clone_delivered_count, 1)
            self.assertFalse(crud_sent.is_message_sent(5, 1))
            case.send.assert_awaited_once()
            self.assertEqual(len(clone_send_events.delivered_targets(task, 1, None)), 1)
            task = await self.run_history(case, resume=pause)
            self.assertEqual([call.kwargs["chat_id"] for call in case.send.await_args_list],
                             ["@target1", "@target2"])
            self.assertEqual((task.status, task.last_message_id, task.clone_delivered_count), ("done", 1, 1))
            self.assertTrue(crud_sent.is_message_sent(5, 1))

    async def test_pause_in_flight_preserves_original_receipt_and_resumes_only_unsent_targets(self):
        await self.check_in_flight(pause=True)

    async def test_pause_before_network_dispatch_leaves_no_receipt(self):
        with self.history() as case:
            with patch.object(case.queue_state, "mark_sending", side_effect=lambda *a, **kw: case.manager.pause(5)):
                task = await self.run_history(case)
            self.assertEqual((task.status, task.last_message_id, task.clone_delivered_count), ("paused", 0, 0))
            case.send.assert_not_awaited()
            self.assertEqual(clone_send_events.get_clone_send_events(task_id=5), [])
            task = await self.run_history(case, resume=True)
            self.assertEqual((task.status, task.last_message_id, task.clone_delivered_count), ("done", 1, 1))
            case.send.assert_awaited_once()

    async def test_stop_in_flight_preserves_original_receipt_and_restarts_only_unsent_targets(self):
        await self.check_in_flight(pause=False)

    async def test_pause_between_queue_validation_and_claim_makes_no_request(self):
        with self.history() as case:
            def pause_before_claim(**fields):
                if fields["status"] == "sending":
                    case.manager.pause(5)
                return clone_send_events.add_clone_send_event(**fields)

            with patch.object(cloner, "add_clone_send_event", side_effect=pause_before_claim):
                row = await self.run_history(case)
            self.assertEqual(row.status, "paused")
            case.send.assert_not_awaited()
            self.assertEqual(clone_send_events.get_clone_send_events(task_id=5), [])
            await self.run_history(case, resume=True)
            case.send.assert_awaited_once()

    async def test_recover_after_last_receipt_before_whole_group_marker_does_not_send_again(self):
        with self.history() as case:
            async def send(**kwargs):
                case.manager.pause(5)
                return {"message_id": 700}
            case.send.side_effect = send
            task = await self.run_history(case)
            self.assertEqual((task.status, task.last_message_id, task.clone_delivered_count), ("paused", 0, 1))
            task = await self.run_history(case, resume=True)
            self.assertEqual((task.status, task.last_message_id, task.clone_delivered_count), ("done", 1, 1))
            self.assertTrue(crud_sent.is_message_sent(5, 1))
            case.send.assert_awaited_once()

    async def test_retry_local_receipt_after_commit_does_not_charge_another_slot(self):
        first = True

        def write(**fields):
            nonlocal first
            result = clone_send_events.add_clone_send_event(**fields)
            if first and fields["status"] == "success":
                first = False
                raise RuntimeError("commit result unknown")
            return result

        with self.history() as case, patch.object(cloner, "add_clone_send_event", side_effect=write):
            task = await self.run_history(case)
            self.assertEqual((task.status, task.last_message_id, task.clone_delivered_count), ("done", 1, 1))
            self.assertFalse(first)
            case.send.assert_awaited_once()

    async def test_incomplete_success_envelope_is_not_treated_as_a_receipt(self):
        with self.history() as case:
            case.send.return_value = {"ok": True, "result": {}}
            task = await self.run_history(case)
            self.assertEqual((task.status, task.last_message_id, task.clone_delivered_count), ("error", 0, 0))
            self.assertIn("待核对", (await case.manager.start(5))["message"])
            case.send.assert_awaited_once()

    async def test_auxiliary_failures_cannot_requeue_accepted_post(self):
        with self.history() as case, patch.object(
            case.queue_state, "finish", side_effect=RuntimeError("dashboard offline"),
        ), patch.object(bot_distributor, "build_message_urls", side_effect=RuntimeError("link error")):
            case.health.side_effect = RuntimeError("health offline")
            task = await self.run_history(case)
            self.assertEqual(case.health.call_count, 2)
            self.assertEqual((task.status, task.last_message_id, task.clone_delivered_count), ("done", 1, 1))
            case.send.assert_awaited_once()
            receipt, = clone_send_events.get_clone_send_events(task_id=5)
            self.assertEqual((receipt["status"], receipt["target_message_id"]), ("success", 700))

    async def test_ambiguous_network_error_stops_later_groups_and_rejects_restart(self):
        from api import task_history
        with self.history(limit=0) as case:
            case.send.side_effect = bot_distributor.BotApiNetworkError("timeout")
            task = await self.run_history(case)
            self.assertEqual((task.status, task.last_message_id, task.clone_delivered_count), ("error", 0, 0))
            self.assertIn("待核对", (await case.manager.resume(5))["message"])
            self.assertEqual(clone_send_events.get_clone_send_events(task_id=5)[0]["status"], "unknown")
            with patch.object(task_history, "SessionLocal", self.sessions):
                review = task_history.query_history(
                    task_history.HistoryQuery(event_type="unconfirmed"), listener=False,
                )
                self.assertEqual(review["total"], 1)
                self.assertIn("待核对", review["events"][0]["message"])
                retryable = task_history.query_history(task_history.HistoryQuery(event_type="failed"), listener=False)
                self.assertEqual(retryable["total"], 0)
            case.send.assert_awaited_once()

    def pending_review(self):
        with self.sessions() as db:
            event = db.query(clone_send_events.CloneSendEvent).filter_by(event_type="unconfirmed").one()
            return dict(owner=1, task_id=5, event_id=event.id, version=event.created_at.isoformat(),
                        is_running=lambda _: False, delivered=True, message_url="https://t.me/target1/777")

    async def test_confirming_a_missing_receipt_is_scoped_and_does_not_send_or_resume(self):
        review = clone_send_events.review_clone_receipt
        with self.history() as case:
            case.send.side_effect = bot_distributor.BotApiNetworkError("timeout")
            await self.run_history(case)
            fields = self.pending_review()
            for changes, error in [
                ({"owner": 2}, LookupError), ({"task_id": 99}, LookupError),
                ({"is_running": lambda _: True}, clone_send_events.PendingDelivery),
                ({"version": "stale"}, clone_send_events.PendingDelivery),
                ({"message_url": "https://t.me/another/77"}, ValueError),
                ({"message_url": ""}, ValueError), ({"delivered": False}, ValueError),
            ]:
                with self.subTest(changes=list(changes)), self.assertRaises(error):
                    review(**{**fields, **changes})
            self.assertEqual(crud_clone.get_clone_task(5).clone_delivered_count, 0)
            self.assertEqual(review(**fields)["status"], "success")
            with self.assertRaises(clone_send_events.PendingDelivery):
                review(**fields)
            row = crud_clone.get_clone_task(5)
            self.assertEqual((row.status, row.clone_delivered_count), ("error", 1))
            self.assertFalse(case.manager.is_running(5))
            self.assertEqual(clone_send_events.get_clone_send_events(task_id=5)[0]["target_message_id"], 777)
            task = await self.run_history(case, resume=True)
            self.assertEqual((task.last_message_id, task.status), (1, "done"))
            case.send.assert_awaited_once()

    async def test_confirming_no_post_requires_a_separate_manual_resume(self):
        with self.history() as case:
            case.send.side_effect = [bot_distributor.BotApiNetworkError("timeout"), {"message_id": 700}]
            await self.run_history(case)
            fields = self.pending_review()
            fields.update(delivered=False, message_url="")
            self.assertEqual(clone_send_events.review_clone_receipt(**fields)["status"], "failed")
            row = crud_clone.get_clone_task(5)
            self.assertEqual((row.status, row.clone_delivered_count), ("error", 0))
            case.send.assert_awaited_once()
            task = await self.run_history(case, resume=True)
            self.assertEqual((task.last_message_id, task.status, task.clone_delivered_count), (1, "done", 1))
            self.assertEqual(case.send.await_count, 2)

    async def test_explicit_rejection_is_retryable_and_does_not_spend_quota(self):
        with self.history() as case:
            case.send.side_effect = [ValueError("字幕超长"), {"message_id": 707}]
            task = await self.run_history(case)
            self.assertEqual((task.status, task.last_message_id, task.clone_delivered_count), ("error", 0, 0))
            self.assertIn("字幕超长", clone_send_events.get_clone_send_events(task_id=5)[0]["error"])
            task = await self.run_history(case)
            self.assertEqual((task.status, task.last_message_id, task.clone_delivered_count), ("done", 1, 1))
            self.assertEqual(case.send.await_count, 2)

    async def test_failed_receipt_writes_preserve_intent_and_do_not_repeat_request(self):
        def write(**fields):
            if fields["status"] == "success":
                raise RuntimeError("DB write failure")
            return clone_send_events.add_clone_send_event(**fields)

        with self.history() as case, patch.object(cloner, "add_clone_send_event", side_effect=write) as receipt:
            task = await self.run_history(case)
            self.assertEqual((task.status, task.last_message_id, task.clone_delivered_count), ("error", 0, 0))
            self.assertEqual([c.kwargs["status"] for c in receipt.call_args_list],
                             ["sending", "success", "success"])
            self.assertIn("待核对", (await case.manager.start(5))["message"])
            case.send.assert_awaited_once()

    async def test_interrupted_request_blocks_automatic_recovery_after_restart(self):
        with self.history() as case:
            case.send.side_effect = asyncio.CancelledError()
            with self.assertRaises(asyncio.CancelledError):
                await self.run_history(case)
            self.assertEqual(crud_clone.get_clone_task(5).status, "running")
            summary = await CloneWorkerManager().restore_running_tasks()
            self.assertEqual(summary["restored"], 0)
            self.assertIn("待核对", summary["failed"][0]["message"])
            self.assertEqual(crud_clone.get_clone_task(5).status, "error")
            case.send.assert_awaited_once()

    async def test_range_is_checked_before_manual_start_resume_and_recovery(self):
        with self.history() as case, patch.object(
            cloner, "validate_message_range", side_effect=ValueError("源频道不一致"),
        ) as validate:
            with self.sessions.begin() as db:
                row = db.get(CloneTask, 5)
                row.status = "running"
                row.start_message_url = "https://t.me/other_source/7"
            for start in (case.manager.start, case.manager.resume):
                self.assertIn("源频道不一致", (await start(5))["message"])
            summary = await case.manager.restore_running_tasks()
            self.assertEqual(summary["restored"], 0)
            self.assertEqual(validate.call_count, 3)
            self.assertEqual(validate.call_args.kwargs["owner_user_id"], 1)
            self.assertEqual(case.pages, [])
            case.send.assert_not_awaited()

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

    async def test_catchup_pages_past_filtered_posts_and_revalidates_the_selected_page(self):
        from api import server
        from db.models import ListenerSendEvent

        task = crud_listener.get_listener_task(1)
        with self.sessions.begin() as db:
            db.execute(ListenerSendEvent.__table__.insert(), [
                dict(owner_user_id=1, task_id=1, target=target, source_channel="@src1",
                     source_message_id=mid, event_type="filtered", status="filtered")
                for mid in range(2, 501) for target in ("@target1", "@target2")
            ])
        for target in ("@target1", "@target2"):
            crud_listener.mark_listener_message_sent(1, target, 1)
        offsets = []
        async def messages(channel, *, min_id, reverse, limit):
            self.assertTrue(reverse)
            offsets.append(min_id)
            for mid in range(min_id + 1, min(last, min_id + limit) + 1):
                yield SimpleNamespace(id=mid, grouped_id=None)

        self.client.iter_messages = messages
        for last in (499, 500, 501):
            page = await listener_catchup.build_listener_catchup_plan(task)
            self.assertTrue(page["ok"])
            self.assertEqual(page["items"], [])
            self.assertEqual((page["scanned_from"], page["scanned_through"], page["scan_count"]),
                             (1, min(last, 500), min(last, 500)))
            self.assertEqual(bool(page["next_cursor"]), last > 500)
            self.assertEqual(page["has_more"], last > 500)
        self.assertIn("继续检查", page["message"])
        token = page["next_cursor"]
        request = SimpleNamespace(state=SimpleNamespace(current_user={"id": 1}))
        with patch.object(server.runtime_queue_state, "add_waiting", return_value="q") as enqueue, patch.object(
            server, "start_listener_catchup_background",
        ) as worker:
            page = await server.api_listener_catchup_check(1, request, server.ListenerCatchupCheck(scan_cursor=token))
            self.assertEqual(offsets[-1], 500)
            self.assertFalse(page["has_more"])
            self.assertNotIn("_pending_items", page)
            self.assertEqual(page["items"][0]["targets"], ["@target1", "@target2"])
            self.assertEqual(page["scan_cursor"], token)
            # Only the second destination still needs post 501 when the operator confirms.
            crud_listener.mark_listener_message_sent(1, "@target1", 501)
            payload = server.ListenerCatchupRequest(scan_cursor=token, plan_id=page["plan_id"], limit=1, background=True)
            changed = await server.api_listener_catchup_latest(1, request, payload)
            self.assertFalse(changed["ok"])
            self.assertEqual(changed["plan"]["items"][0]["targets"], ["@target2"])
            self.assertNotIn("_pending_items", changed["plan"])
            enqueue.assert_not_called()
            payload.plan_id = changed["plan"]["plan_id"]
            self.assertTrue((await server.api_listener_catchup_latest(1, request, payload))["ok"])
            sent = worker.call_args.kwargs["selected_items"]
            self.assertEqual([(i["source_message_id"], i["targets"]) for i in sent], [(501, ["@target2"])])
            enqueue.assert_called_once()
        before = len(offsets)
        for other, cursor in ((crud_listener.get_listener_task(2), token), (task, "x" + token)):
            self.assertFalse((await listener_catchup.build_listener_catchup_plan(other, scan_cursor=cursor))["ok"])
        with patch("bot.listener_scan.time.time", return_value=4_000_000_000):
            self.assertFalse((await listener_catchup.build_listener_catchup_plan(task, scan_cursor=token))["ok"])
        self.assertEqual(len(offsets), before)

    async def test_catchup_page_never_splits_an_album_around_the_cut(self):
        task = crud_listener.get_listener_task(1)
        for target in ("@target1", "@target2"):
            crud_listener.mark_listener_message_sent(1, target, 1)

        async def messages(channel, *, min_id, reverse, limit):
            for mid in range(min_id + 1, 503):
                yield SimpleNamespace(id=mid, grouped_id=55 if mid in (500, 502) else None)

        self.client.iter_messages = messages
        page = await listener_catchup.build_listener_catchup_plan(task)
        self.assertEqual((page["scanned_through"], page["has_more"]), (499, True))
        tail = await listener_catchup.build_listener_catchup_plan(task, scan_cursor=page["next_cursor"])
        self.assertEqual((tail["scan_count"], tail["has_more"]), (3, False))
        self.assertEqual([[m.id for m in row["_messages"]] for row in tail["_pending_items"]], [[501], [500, 502]])

    async def test_catchup_new_destination_keeps_recent_window_without_hiding_an_older_gap(self):
        crud_listener.mark_listener_message_sent(1, "@target1", 1)
        task = crud_listener.get_listener_task(1)

        async def messages(channel, *, min_id=0, reverse=False, limit):
            ids = range(min_id + 1, 203) if reverse else range(202, min_id, -1)
            for mid in ids[:limit]:
                yield SimpleNamespace(id=mid, grouped_id=None)

        self.client.iter_messages = messages
        page = await listener_catchup.build_listener_catchup_plan(task)
        needed = {row["source_message_id"]: row["targets"] for row in page["items"]}
        self.assertEqual(needed[2], ["@target1"])
        self.assertEqual(needed[102], ["@target1"])
        self.assertEqual(needed[103], ["@target1", "@target2"])
        self.assertEqual(needed[202], ["@target1", "@target2"])

    async def test_catchup_empty_recent_window_never_expands_new_target_to_history(self):
        crud_listener.mark_listener_message_sent(1, "@target1", 1)
        task = crud_listener.get_listener_task(1)
        with patch.object(listener_catchup, "get_recent_source_content_items", return_value=[]), \
                patch.object(listener_catchup, "get_source_content_items_after") as forward:
            page = await listener_catchup.build_listener_catchup_plan(task)
        self.assertTrue(page["ok"])
        self.assertEqual(page["items"], [])
        self.assertFalse(page["has_more"])
        forward.assert_not_awaited()

    async def test_catchup_oldest_recent_album_includes_members_before_interleaved_post(self):
        task = crud_listener.get_listener_task(1)

        async def messages(channel, *, min_id=0, reverse=False, limit):
            ids = range(min_id + 1, 203) if reverse else range(202, min_id, -1)
            for mid in ids[:limit]:
                yield SimpleNamespace(id=mid, grouped_id=55 if mid in (101, 103) else None)

        self.client.iter_messages = messages
        for existing in (False, True):
            if existing:
                crud_listener.mark_listener_message_sent(1, "@target1", 180)
            page = await listener_catchup.build_listener_catchup_plan(task)
            first = page["_pending_items"][0]
            self.assertEqual([m.id for m in first["_messages"]], [101, 103])
            self.assertEqual(first["targets"], ["@target2"] if existing else ["@target1", "@target2"])
            self.assertNotIn(102, [item["source_message_id"] for item in page["items"]])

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
