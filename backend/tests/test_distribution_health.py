"""Offline ASGI and worker tests. No accounts or service entry point are started."""
import asyncio
import json
import tempfile
import threading
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from api import distribution_health as health, server
from auth.tenant import tenant_scope
from bot import handlers, queue, runtime_queue, scheduled_tasks, send_queue, worker_health
from db import models as m


class DistributionHealthTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.clock = 1000
        clock = lambda: self.clock
        self.enterContext(patch.object(health, "monotonic", clock))
        self.enterContext(patch.object(worker_health, "monotonic", clock))
        self.enterContext(patch.object(runtime_queue, "time", SimpleNamespace(monotonic=clock)))
        self.sender, self.scheduler = worker_health.WorkerHeartbeat(), worker_health.WorkerHeartbeat()
        self.enterContext(patch.object(queue, "send_heartbeat", self.sender))
        self.enterContext(patch.object(scheduled_tasks, "scheduler_heartbeat", self.scheduler))
        self.enterContext(patch.object(health, "send_heartbeat", self.sender))
        self.enterContext(patch.object(health, "scheduler_heartbeat", self.scheduler))
        self.state = runtime_queue.RuntimeQueueState()
        for module in (server, send_queue):
            self.enterContext(patch.object(module, "runtime_queue_state", self.state))
        self.disk = self.enterContext(patch.object(health.shutil, "disk_usage",
            return_value=SimpleNamespace(total=8 * health.RESERVE, free=2 * health.RESERVE)))
        self.enterContext(patch.object(handlers, "_registered_listener_groups", []))
        self.enterContext(patch.object(handlers, "_registered_handlers", []))
        self.enterContext(patch.object(server, "is_legacy_admin_token", return_value=False))
        self.user = dict(id=1, role="admin", access_state="active")
        self.enterContext(patch.object(server, "get_user_by_session_token", side_effect=lambda _: (self.user, 1)))
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.engine = create_engine(f"sqlite:///{root / 'health.db'}", connect_args={"check_same_thread": False})
        self.addCleanup(self.engine.dispose)
        for model in (m.Account, m.ListenerTask, m.CloneSendEvent, m.ListenerSendEvent,
                      m.DouyinDelivery, m.ScheduledTask):
            model.__table__.create(self.engine)
        self.enterContext(patch.object(health, "SessionLocal", sessionmaker(bind=self.engine)))
        self.sql = []
        event.listen(self.engine, "before_cursor_execute", lambda _, __, statement, *args: self.sql.append(statement))

    def insert(self, model, **values):
        with self.engine.begin() as db:
            db.execute(model.__table__.insert(), values)

    async def get(self, *, auth=True, expected=200):
        headers = [(b"authorization", b"Bearer local-session")] if auth else []
        scope = dict(type="http", asgi={"version": "3.0"}, http_version="1.1", method="GET",
                     path="/api/runtime/distribution-health", scheme="http", query_string=b"", headers=headers,
                     server=("testserver", 80), client=("127.0.0.1", 9000))
        incoming, messages = asyncio.Queue(), []
        incoming.put_nowait({"type": "http.request", "body": b""})

        async def send(message):
            messages.append(message)

        await asyncio.wait_for(server.app(scope, incoming.get, send), 15)
        raw = b"".join(message.get("body", b"") for message in messages)
        self.assertEqual(messages[0]["status"], expected)
        self.assertNotIn(b"private-marker", raw)
        if expected == 200:
            self.assertIn(b"no-store", dict(messages[0]["headers"])[b"cache-control"])
        return json.loads(raw)

    def as_user(self, owner, *features):
        self.user = dict(id=owner, role="user", access_state="active", feature_keys=list(features))

    async def test_authentication_feature_scope_and_no_heavy_reads_for_dashboard_only(self):
        await self.get(auth=False, expected=401)
        self.as_user(1, "accounts")
        await self.get(expected=403)
        self.as_user(1, "dashboard")
        self.user["access_state"] = "expired"
        await self.get(expected=403)
        self.user["access_state"] = "active"
        self.clock += 80
        result = await self.get()
        self.assertEqual(result["status"], "ok")
        self.assertIsNone(result["system"])
        self.assertEqual(result["tenant"], dict(queue=None, receipts=None, listeners=None))
        self.assertFalse(self.sql)
        self.disk.assert_not_called()

    async def test_cold_start_idle_stop_disk_and_failed_read_do_not_leak_paths(self):
        self.assertEqual((await self.get())["status"], "starting")
        self.clock += worker_health.HEARTBEAT_TIMEOUT
        result = await self.get()
        self.assertEqual(result["system"]["scheduler"], dict(state="stopped", heartbeat_age_seconds=None))
        self.assertEqual(result["status"], "degraded")
        self.assertIn("历史补发队列", result["issues"][0]["message"])
        with self.sender.running(), self.scheduler.running():
            result = await self.get()
            self.assertEqual(result["status"], "ok")
            self.assertEqual(result["system"]["disk"]["free_percent"], 25)
            self.assertEqual(result["tenant"]["queue"], dict(waiting=0, sending=0, oldest_wait_seconds=None))
            self.scheduler.beat(error=True)
            self.assertEqual((await self.get())["system"]["scheduler"]["state"], "error")
            self.scheduler.beat()
            self.disk.return_value = SimpleNamespace(total=9 * health.RESERVE, free=health.RESERVE - 1)
            self.assertEqual((await self.get())["issues"][0]["code"], "disk_low")
            self.disk.side_effect = OSError("private-marker")
            result = await self.get()
            self.assertIsNone(result["system"]["disk"]["free_bytes"])
            self.assertEqual(result["issues"][0]["code"], "disk_unavailable")
        self.assertEqual((await self.get())["system"]["send_worker"]["state"], "stopped")

    async def test_blocked_real_scheduler_loop_reports_stale_without_dispatch(self):
        entered, release = asyncio.Event(), threading.Event()
        loop = asyncio.get_running_loop()

        def blocked(**_):
            loop.call_soon_threadsafe(entered.set)
            release.wait(15)
            return []

        with patch.object(scheduled_tasks, "_dispatch_plan", side_effect=blocked), \
                patch.object(scheduled_tasks, "dispatch_task", AsyncMock()) as dispatch:
            worker = asyncio.create_task(scheduled_tasks.scheduled_task_worker())
            try:
                await asyncio.wait_for(entered.wait(), 5)
                self.clock += 31
                self.sender.beat()
                result = await self.get()
                self.assertEqual(result["issues"][0]["code"], "scheduler_stale")
                self.assertEqual(result["system"]["scheduler"], dict(state="stale", heartbeat_age_seconds=31))
            finally:
                release.set()
                worker.cancel()
                await asyncio.gather(worker, return_exceptions=True)
            dispatch.assert_not_awaited()
            self.assertEqual((await self.get())["system"]["scheduler"]["state"], "stopped")

    async def test_job_fault_survives_other_success_but_expires_while_scheduler_keeps_polling(self):
        with self.scheduler.running(), self.sender.running(), \
                patch.object(scheduled_tasks, "dispatch_task", side_effect=[RuntimeError("private-marker"), None]), \
                patch.object(scheduled_tasks, "asyncio", SimpleNamespace(sleep=AsyncMock())):
            await scheduled_tasks._run_one(scheduled_tasks._Job(1, 1, True))
            self.clock += 3
            self.scheduler.beat()
            await scheduled_tasks._run_one(scheduled_tasks._Job(2, 2, False))
            result = await self.get()
            self.assertEqual(result["issues"][0]["code"], "scheduler_error")
            self.assertEqual(result["system"]["scheduler"]["heartbeat_age_seconds"], 0)
            self.clock += worker_health.JOB_ERROR_WINDOW
            self.scheduler.beat()
            self.sender.beat()
            self.assertEqual((await self.get())["status"], "ok")

    async def test_idle_send_loop_updates_heartbeat_and_detects_blocked_send(self):
        entered, parked = asyncio.Event(), asyncio.Event()
        idle, ready = asyncio.Event(), asyncio.Event()

        async def stuck():
            entered.set()
            await parked.wait()

        async def pull():
            if self.clock < 1040:
                self.clock += 5
                raise TimeoutError
            idle.set()
            await ready.wait()
            return stuck, (), {}

        with patch.object(queue, "send_queue", Mock(get=pull)) as inbox:
            worker = asyncio.create_task(queue.send_worker())
            try:
                await asyncio.wait_for(idle.wait(), 5)
                self.assertEqual((await self.get())["system"]["send_worker"],
                                 dict(state="healthy", heartbeat_age_seconds=0))
                ready.set()
                await asyncio.wait_for(entered.wait(), 5)
                self.assertEqual((await self.get())["system"]["send_worker"]["state"], "healthy")
                self.clock += worker_health.SEND_TIMEOUT
                self.assertEqual((await self.get())["system"]["send_worker"]["state"], "stale")
            finally:
                worker.cancel()
                await asyncio.gather(worker, return_exceptions=True)
            inbox.task_done.assert_called_once()
            self.assertEqual(self.sender.snapshot()["state"], "stopped")

    async def test_real_send_lock_oldest_wait_and_owner_filter_without_replay(self):
        lock = send_queue.SendQueue()
        entered, release = asyncio.Event(), asyncio.Event()

        async def blocked():
            entered.set()
            await release.wait()
            return True

        first, second = AsyncMock(side_effect=blocked), AsyncMock(return_value=True)
        settings = dict(global_send_delay=0, send_retry_count=0, send_retry_delay=0)
        with patch.object(send_queue, "get_send_settings", return_value=settings):
            meta = dict(source_type="clone", task_name="private-marker")
            one = asyncio.create_task(lock.send(first, queue_meta=meta, owner_user_id=1))
            await asyncio.wait_for(entered.wait(), 5)
            two = asyncio.create_task(lock.send(second, queue_meta=meta, owner_user_id=2))
            try:
                await asyncio.sleep(0)
                self.clock += 601
                self.assertEqual((await self.get())["tenant"]["queue"], dict(
                    waiting=0, sending=1, oldest_wait_seconds=None))
                self.as_user(2, "dashboard", "clone_tasks", "accounts", "bots")
                result = await self.get()
                self.assertEqual(result["tenant"]["queue"], dict(waiting=1, sending=0, oldest_wait_seconds=601))
                self.assertEqual([issue["code"] for issue in result["issues"]], ["queue_delayed"])
                self.assertIsNone(result["system"])
                second.assert_not_awaited()
            finally:
                release.set()
                await asyncio.gather(one, two)
            first.assert_awaited_once()
            second.assert_awaited_once()
            self.assertEqual((await self.get())["status"], "ok")

    async def test_intentional_delay_and_hidden_or_non_send_work_are_not_backlogs(self):
        self.as_user(1, "dashboard", "listener_tasks", "accounts", "bots")
        with tenant_scope(1):
            self.state.add_waiting(dict(queue_kind="batch_progress", source_type="listener_catchup"))
            self.state.add_waiting(dict(queue_kind="global_send", source_type="clone"))
            item = self.state.add_waiting(dict(queue_kind="global_send", source_type="listener",
                                                estimated_send_remaining_seconds=800))
            self.state.mark_current(item)
        self.clock += 750
        result = await self.get()
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["tenant"]["queue"], dict(waiting=1, sending=0, oldest_wait_seconds=750))
        self.clock += 350
        self.assertEqual((await self.get())["issues"][0]["code"], "queue_delayed")

    async def test_listener_diff_checks_live_callbacks_not_counts_and_ignores_disabled_tasks(self):
        clients = {}
        for owner in (1, 2):
            self.insert(m.Account, id=owner, owner_user_id=owner, name="private-marker", session_path="unused")
            self.insert(m.ListenerTask, id=owner, owner_user_id=owner, name="private-marker", enabled=True,
                        account_id=owner, source_channel="private-marker")
            client = clients[owner] = Mock()
            client.is_connected.return_value = True
            callback, builder = SimpleNamespace(), object()
            callback._distribution_route = (owner, owner, "private-marker", (owner,), builder)
            client.list_event_handlers.return_value = [(callback, builder)]
        self.insert(m.ListenerTask, id=3, owner_user_id=1, name="private-marker", account_id=1,
                    enabled=False, status="waiting_clone", source_channel="private-marker")
        with patch.object(server.account_manager, "clients", clients), \
                patch.object(server.account_manager, "_client_owners", {1: 1, 2: 2}):
            self.assertEqual((await self.get())["tenant"]["listeners"],
                             dict(expected=1, registered=1, missing=0, unexpected=0))
            clients[2].list_event_handlers.assert_not_called()
            callback, builder = clients[1].list_event_handlers.return_value[0]
            callback._distribution_route = (1, 1, "private-marker", (3,), builder)
            result = await self.get()
            self.assertEqual(result["tenant"]["listeners"], dict(expected=1, registered=1, missing=1, unexpected=1))
            callback._distribution_route = (1, 1, "private-marker", (1,), builder)
            clients[1].list_event_handlers.return_value *= 2
            self.assertEqual((await self.get())["tenant"]["listeners"]["unexpected"], 1)
            clients[1].list_event_handlers.return_value = []
            self.assertEqual((await self.get())["tenant"]["listeners"]["missing"], 1)
            clients[1].is_connected.return_value = False
            self.assertEqual((await self.get())["tenant"]["listeners"]["missing"], 1)
            clients[1].add_event_handler.assert_not_called()
            clients[1].connect.assert_not_called()

    async def test_live_listener_detects_previous_generation_after_failed_removal(self):
        self.insert(m.Account, id=1, owner_user_id=1, name="unused", session_path="unused")
        task = dict(id=1, owner_user_id=1, name="unused", account_id=1, enabled=True,
                    source_channel="@private_marker", target_channels="[]")
        self.insert(m.ListenerTask, **task)
        installed = []
        client = Mock()
        client.is_connected.return_value = True
        client.add_event_handler.side_effect = lambda fn, event: installed.append((fn, event))
        client.remove_event_handler.side_effect = RuntimeError("remove failed")
        client.list_event_handlers.return_value = installed
        with patch.object(server.account_manager, "clients", {1: client}), \
                patch.object(server.account_manager, "_client_owners", {1: 1}), \
                patch.object(handlers, "_handler_event_loop", None), \
                patch.object(handlers, "get_enabled_listener_tasks", return_value=[SimpleNamespace(**task)]), \
                patch.object(handlers, "filter_runtime_allowed_listener_tasks", side_effect=lambda rows, **_: rows):
            handlers.register_handlers()
            handlers.register_handlers()
            installed.append((lambda _: None, object()))  # unrelated callback
            self.assertEqual(len(handlers.get_registered_listener_snapshot()), 1)
            result = await self.get()
            self.assertEqual(result["tenant"]["listeners"], dict(expected=1, registered=2, missing=0, unexpected=1))
            client.list_event_handlers.assert_called_once()
            client.remove_event_handler.assert_called_once()
            self.assertEqual(client.add_event_handler.call_count, 2)

    async def test_disabled_account_and_unavailable_metrics_are_distinct(self):
        self.insert(m.Account, id=1, owner_user_id=1, name="unused", session_path="unused", enabled=False)
        self.insert(m.ListenerTask, id=1, owner_user_id=1, name="unused", enabled=True,
                    account_id=1, source_channel="private-marker")
        self.as_user(1, "dashboard", "listener_tasks", "accounts", "bots")
        result = await self.get()
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["tenant"]["listeners"]["expected"], 0)
        with patch.object(server, "get_live_listener_routes", side_effect=RuntimeError("private-marker")), \
                patch.object(health, "SessionLocal", side_effect=health.SQLAlchemyError("private-marker")):
            result = await self.get()
        self.assertEqual(result["status"], "degraded")
        self.assertIsNone(result["tenant"]["receipts"])
        self.assertIsNone(result["tenant"]["listeners"])
        self.assertEqual([x["code"] for x in result["issues"]], ["listeners_unavailable", "metrics_unavailable"])

    async def test_scheduling_grant_without_clone_grant_hides_clone_claims_and_alerts(self):
        self.as_user(1, "dashboard", "scheduled_tasks", "channels", "bots")
        now = datetime.utcnow()
        task = dict(owner_user_id=1, my_channel_id=1, target_channel="private-marker",
                    content="private-marker", repeat="once", schedule_date="2026-12-26", send_time="10:00")
        running = dict(status="sending", claimed_at=now, updated_at=now)
        self.insert(m.ScheduledTask, **task, **running)  # SQL NULL
        self.insert(m.ScheduledTask, **task, **running, clone_config=None)  # JSON null
        self.insert(m.ScheduledTask, **task, **running, clone_config={"settings": {}})
        self.insert(m.ScheduledTask, **task, status="failed", last_status="failed",
                    clone_config={"last_target_results": [{"status": "unknown"}]})
        result = await self.get()
        self.assertEqual(result["tenant"]["receipts"], dict(pending=2, unknown=0))
        self.assertEqual(result["issues"], [])
        self.user["feature_keys"].extend(["accounts", "clone_tasks"])
        self.assertEqual((await self.get())["tenant"]["receipts"], dict(pending=4, unknown=1))

    async def test_same_process_intent_is_overdue_only_without_matching_send_or_queue(self):
        self.as_user(1, "dashboard", "clone_tasks", "listener_tasks", "accounts", "bots")
        now = datetime.utcnow()
        self.enterContext(patch.object(health, "PROCESS_STARTED", now - timedelta(hours=1)))
        for model in (m.CloneSendEvent, m.ListenerSendEvent):
            self.insert(model, owner_user_id=1, task_id=7, source_message_id=8, target="@private_marker",
                        status="sending", created_at=now - timedelta(minutes=11))
        self.insert(m.CloneSendEvent, owner_user_id=1, task_id=8, target="@another",
                    status="sending", created_at=now - timedelta(minutes=9))
        meta = dict(task_id=7, target_channel="@PRIVATE_MARKER", source_message_id=8, queue_kind="global_send")
        with tenant_scope(1):
            current = self.state.add_waiting(dict(meta, source_type="clone"))
            self.state.mark_current(current)
            self.state.mark_sending(current)
            pending = self.state.add_waiting(dict(meta, source_type="listener_catchup",
                                                   estimated_send_remaining_seconds=1000))
        self.assertEqual((await self.get())["status"], "ok")
        self.clock += 620
        self.assertEqual([x["code"] for x in (await self.get())["issues"]], ["send_slow"])
        self.state.remove_waiting(pending)
        self.state.add_waiting(dict(meta, source_type="listener"), owner_user_id=2)
        self.state.add_waiting(dict(meta, source_type="listener", source_message_id=9), owner_user_id=1)
        result = await self.get()
        self.assertEqual([x["code"] for x in result["issues"]], ["send_slow", "receipt_overdue"])
        self.assertEqual(result["tenant"]["receipts"], dict(pending=3, unknown=0))
        self.state.finish(current)
        self.assertEqual([x["code"] for x in (await self.get())["issues"]], ["receipt_overdue"])

    async def test_receipts_count_only_visible_in_flight_and_ambiguous_results_with_read_only_sql(self):
        now = datetime.utcnow()
        for cls, owner, status, stamp in (
            (m.CloneSendEvent, 1, "unknown", now), (m.CloneSendEvent, 1, "sending", now),
            (m.CloneSendEvent, 1, "success", now), (m.CloneSendEvent, 2, "unknown", now),
            (m.ListenerSendEvent, 1, "sending", now - timedelta(days=1)),
        ):
            self.insert(cls, owner_user_id=owner, text="private-marker", status=status, created_at=stamp)
        for i, age in enumerate((1, 8, 8 * 1440)):
            self.insert(m.DouyinDelivery, owner_user_id=1, request_id=str(i), fingerprint="private-marker",
                        created_at=now - timedelta(minutes=age), status="sending")
        task = dict(owner_user_id=1, my_channel_id=1, target_channel="private-marker",
                    content="private-marker", repeat="once", schedule_date="2026-12-26", send_time="10:00")
        self.insert(m.ScheduledTask, **task, status="sending", claimed_at=now - timedelta(hours=1), updated_at=now)
        expired = now - health.STALE_AFTER - timedelta(seconds=1)
        self.insert(m.ScheduledTask, **task, status="sending", claimed_at=expired, updated_at=expired)
        self.insert(m.ScheduledTask, **task, status="failed", last_status="failed", last_error=health.UNCERTAIN)
        self.insert(m.ScheduledTask, **task, status="pending", last_status="failed", clone_config={
            "last_target_results": [{"status": "unknown"}, {"status": "sent"}, {"status": "unknown"}]})
        self.sql.clear()
        result = await self.get()
        self.assertEqual(result["tenant"]["receipts"], dict(pending=10, unknown=7))
        self.assertEqual(result["issues"][0]["code"], "receipt_unknown")
        self.assertLessEqual(len(self.sql), 5)
        self.assertTrue(all(statement.lstrip().startswith("SELECT") for statement in self.sql))
        self.assertNotIn("scheduled_tasks.content", " ".join(self.sql))
        self.as_user(1, "dashboard", "scheduled_tasks", "channels", "bots")
        self.assertEqual((await self.get())["tenant"]["receipts"], dict(pending=3, unknown=2))
        self.as_user(1, "dashboard", "clone_tasks", "accounts", "bots")
        result = await self.get()
        self.assertEqual(result["tenant"]["receipts"], dict(pending=2, unknown=1))
        self.assertIsNone(result["tenant"]["listeners"])
        self.as_user(2, "dashboard", "clone_tasks", "accounts", "bots")
        self.assertEqual((await self.get())["tenant"]["receipts"], dict(pending=1, unknown=1))


if __name__ == "__main__":
    unittest.main()
