"""Authenticated requests, real SQLite and in-memory workers, no external services."""
import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from sqlalchemy import create_engine, event
from sqlalchemy.orm import aliased

from api import server
from auth.tenant import current_tenant_user_id, tenant_scope
from bot import bot_distributor, bulk_replace, control_bot, notifier, support_bot
from bot.runtime_queue import RuntimeQueueState
from bot.send_queue import SendQueue
from db import crud_bot, crud_users, models as m
from db.database import SessionLocal


class BusinessIsolationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        engine = create_engine(f"sqlite:///{root / 'console.db'}", connect_args={"check_same_thread": False})
        self.addCleanup(engine.dispose)
        m.Base.metadata.create_all(engine)
        self.enterContext(patch.dict(SessionLocal.kw, bind=engine))
        self.enterContext(patch.object(server, "request_reload_handlers"))
        self.enterContext(patch.object(server, "_apply_auth_rate_limit"))
        self.enterContext(patch.object(server.account_manager, "clients", {}))
        self.enterContext(patch.object(server.clone_manager, "snapshot", return_value={
            "running_task_ids": [1, 2, 3], "total_running": 3,
        }))
        self.enterContext(patch.object(server, "get_registered_listener_snapshot", return_value=[]))
        self.queue = self.enterContext(patch.object(server, "runtime_queue_state", RuntimeQueueState()))
        self.names = {i: f"isolated{i}user" for i in range(1, 4)}
        with SessionLocal.begin() as db:
            for i, name in self.names.items():
                common = dict(id=i, owner_user_id=i)
                db.add_all([
                    m.UserAccount(id=i, username=f"operator{i}", password_hash="unused",
                                  role="admin" if i == 1 else "user", plan_tier="free" if i == 3 else "paid"),
                    m.Account(**common, name=name, username=name, session_path=name, is_default=True),
                    m.BotAccount(**common, name=name, token="fake"),
                    m.SupportBot(**common, name=name, polling_enabled=False),
                    m.SupportQuickReply(**common, title=name, content=name),
                    m.SupportTag(**common, name=name),
                    m.MyChannel(**common, title=name, username="@"+name, chat_id=str(-10000-i)),
                    m.CloneChannel(**common, title=name, channel_link="@"+name),
                    m.ContentTemplate(**common, name=name, type="body", content=name),
                    m.SearchBot(**common, name=name, username=name),
                    m.ControlAckAlert(**common, alert_key=name, title=name, status="pending"),
                ])
            db.flush()
            for i, name in self.names.items():
                common = dict(id=i, owner_user_id=i)
                task = dict(**common, name=name, account_id=i, bot_id=i, enabled=False, status="stopped",
                            source_channel="@"+name, target_channels='[]', ai_rewrite_enabled=True)
                db.add_all([
                    m.ListenerTask(**task), m.CloneTask(**task),
                    m.TargetBotBinding(**common, target_channel="@shared", bot_id=i),
                    m.ChannelRule(**common, account_id=i, source="@"+name, target="@dest", enabled=False),
                    m.SupportCustomer(**common, support_bot_id=i, username=name,
                                      telegram_user_id=str(i), telegram_chat_id=str(i)),
                ])
            db.flush()
            for i, name in self.names.items():
                event = dict(id=i, owner_user_id=i, task_id=i, bot_id=i, target="@"+name, text=name,
                             target_chat_id=str(-10000-i), target_message_id=70+i, message=name)
                db.add_all([m.ListenerSendEvent(**event, account_id=i), m.CloneSendEvent(**event)])
        self.tokens = {i: crud_users.create_user_session(i)[0] for i in self.names}

    async def request(self, actor, path, method="GET", body=None, codes=(200,)):
        url, _, query = path.partition("?")
        headers = [(b"content-type", b"application/json"),
                   (b"authorization", f"Bearer {self.tokens[actor]}".encode())]
        scope = dict(type="http", asgi={"version": "3.0"}, http_version="1.1", method=method,
                     path="/api/" + url, scheme="http", query_string=query.encode(), headers=headers,
                     server=("testserver", 80), client=("127.0.0.1", 9000))
        incoming, messages = asyncio.Queue(), []
        incoming.put_nowait({"type": "http.request", "body": json.dumps(body).encode() if body else b""})

        async def send(message):
            messages.append(message)

        await asyncio.wait_for(server.app(scope, incoming.get, send), 30)
        raw = b"".join(msg.get("body", b"") for msg in messages)
        self.assertIn(messages[0]["status"], codes, (path, raw[:180]))
        return json.loads(raw)

    async def test_listener_edits_require_a_version_even_without_status_changes(self):
        initial = (await self.request(1, "listener-tasks"))[0]
        self.assertTrue(initial["edit_version"])
        for payload in ({"name": "old form"}, {"name": "old form", "edit_version": None}):
            result = await self.request(1, "listener-tasks/1", "PUT", payload, codes=(409,))
            self.assertIn("版本", result["detail"])
        with SessionLocal() as db:
            self.assertEqual(db.get(m.ListenerTask, 1).name, initial["name"])

    async def test_unresolved_receipt_preserves_task_and_links_until_review(self):
        with SessionLocal.begin() as db:
            db.get(m.ListenerTask, 1).clone_task_id = 1
            db.get(m.ChannelRule, 1).clone_task_id = 1
        for status in ("sending", "unknown"):
            with SessionLocal.begin() as db:
                db.get(m.CloneSendEvent, 1).status = status
            result = await self.request(1, "clone-tasks/1", "DELETE", codes=(409,))
            self.assertIn("核对", result["detail"])
            with SessionLocal() as db:
                for model in (m.ListenerTask, m.ChannelRule, m.CloneTask):
                    self.assertIsNotNone(db.get(model, 1))
        with SessionLocal.begin() as db:
            db.get(m.CloneSendEvent, 1).status = "success"
        result = await self.request(1, "clone-tasks/1", "DELETE")
        self.assertEqual((result["deleted_listener_tasks"], result["deleted_listener_rules"]), (1, 1))
        with SessionLocal() as db:
            for model in (m.ListenerTask, m.ChannelRule, m.CloneTask):
                self.assertIsNone(db.get(model, 1))
                self.assertIsNotNone(db.get(model, 2))
            self.assertIsNotNone(db.get(m.CloneSendEvent, 1))

    async def test_channel_options_and_batch_bots_are_owner_scoped(self):
        with SessionLocal.begin() as db:
            db.add_all([
                m.MyChannel(owner_user_id=1, username="@demo"+str(i), bot_id=1, status="disabled" if i == 0 else "enabled")
                for i in range(66)
            ])
            db.get(m.MyChannel, 2).bot_id = 2
            engine = db.get_bind()
        queries = []

        def record(_conn, _cursor, statement, *_args):
            if "bot_accounts" in statement.lower():
                queries.append(statement)

        event.listen(engine, "before_cursor_execute", record)
        self.addCleanup(event.remove, engine, "before_cursor_execute", record)
        options = (await self.request(1, "my-channels/options"))["items"]
        self.assertEqual(len(queries), 1)
        self.assertEqual(len(options), 67)
        self.assertEqual(set(options[0]), {"id", "title", "username", "chat_id", "status", "group_name",
                                           "bot_id", "bot_name", "target_value"})
        self.assertEqual(options[-1]["bot_name"], "")
        self.assertEqual(options[-2]["status"], "disabled")
        self.assertEqual(options[0]["bot_name"], self.names[1])
        queries.clear()
        full = (await self.request(1, "my-channels"))["items"]
        self.assertEqual(len(queries), 1)
        self.assertEqual([{k: item[k] for k in options[0]} for item in full], options)
        self.assertIn("running_task_count", full[0])
        self.assertIn("collection_status", full[0])
        self.assertEqual((await self.request(1, "my-channels/options?bot_id=1"))["items"], options[:-1])
        self.assertEqual((await self.request(1, "my-channels/options?bot_id=2"))["items"], [])
        other = (await self.request(2, "my-channels/options"))["items"]
        self.assertEqual([row["bot_name"] for row in other], [self.names[2]])
        await self.request(3, "my-channels/options", codes=(403,))

    async def test_channel_pages_search_filter_and_count_only_owned_rows(self):
        with SessionLocal.begin() as db:
            db.get(m.MyChannel, 2).group_name = "private"
            db.add_all(m.MyChannel(owner_user_id=1, id=10+i, username=f"@page_{i}",
                                   group_name="old" if i == 0 else "new",
                                   status="disabled" if i == 1 else "enabled",
                                   last_error="issue" if i == 2 else "",
                                   remark="远方" if i == 0 else "", bot_id=1) for i in range(26))
        path = "my-channels/page"
        first = await self.request(1, path)
        self.assertEqual((first["page"], first["total"], len(first["items"])), (1, 26, 10))
        self.assertEqual(first["groups"], ["new", "old"])
        self.assertEqual(first["items"][0]["id"], 35)
        self.assertIn("running_task_count", first["items"][0])
        second = await self.request(1, path+"?page=2")
        last = await self.request(1, path+"?page=99")
        self.assertEqual((last["page"], len(last["items"])), (3, 6))
        self.assertEqual([r["id"] for p in (first, second, last) for r in p["items"]],
                         [i for i in range(35, 9, -1) if i != 11]+[1])
        for query in ("keyword=https://t.me/page_0/2", "keyword=%E8%BF%9C%E6%96%B9", "group_name=old"):
            data = await self.request(1, path+"?"+query)
            self.assertEqual([x["id"] for x in data["items"]], [10])
        self.assertEqual((await self.request(1, path+"?group_name=private"))["total"], 0)
        self.assertEqual((await self.request(1, path+"?disabled=true"))["items"][0]["id"], 11)
        self.assertEqual((await self.request(1, path+"?problem=true&order=recent"))["items"][0]["id"], 12)
        scoped = await self.request(2, path+"?status=enabled&page_size=20")
        self.assertEqual((scoped["total"], scoped["groups"]), (1, ["private"]))
        self.assertEqual((await self.request(2, path+"?keyword=page_0"))["total"], 0)
        await self.request(3, path, codes=(403,))
        for query in ("page=0", "page_size=51", "order=unsafe"):
            await self.request(1, path+"?"+query, codes=(422,))

    async def test_administrator_business_lists_and_deletes_are_personal(self):
        resources = {
            "bots": m.BotAccount, "bot-bindings": m.TargetBotBinding,
            "rules": m.ChannelRule, "listener-tasks": m.ListenerTask, "clone-tasks": m.CloneTask,
            "my-channels": m.MyChannel, "clone-channels": m.CloneChannel,
            "content-templates": m.ContentTemplate, "search-bots": m.SearchBot,
            "support/quick-replies": m.SupportQuickReply, "support/bots": m.SupportBot,
        }
        for path, model in resources.items():
            with self.subTest(path=path):
                data = await self.request(1, path)
                items = data.get("items") if isinstance(data, dict) else data
                self.assertEqual([item["id"] for item in items], [1])
                await self.request(1, path + "/2", "DELETE", codes=(200, 404))
                with SessionLocal() as db:
                    self.assertEqual(db.get(model, 2).owner_user_id, 2)
        await self.request(1, "bots/2", "PUT", {"name": "changed"}, (200, 404))
        await self.request(1, "bots/1", "PUT", {"name": "personal-isolated1user"})
        with SessionLocal() as db:
            self.assertEqual(db.get(m.BotAccount, 2).name, self.names[2])
            self.assertEqual(db.get(m.BotAccount, 1).name, "personal-isolated1user")
        for path in ("support/customers", "support/tags", "control-alerts", "logs", "options/bots",
                     "listener-send-events?event_type=success", "clone-send-events?event_type=success"):
            data = json.dumps(await self.request(1, path))
            self.assertIn(self.names[1], data, path)
            self.assertNotIn(self.names[2], data, path)
        self.assertEqual((await self.request(1, "control-alerts/acknowledge-all", "POST"))["acknowledged_count"], 1)
        with SessionLocal() as db:
            self.assertEqual(db.get(m.ControlAckAlert, 2).status, "pending")

    async def test_multiple_roles_and_non_database_worker_state(self):
        for i, name in self.names.items():
            with tenant_scope(i):
                self.queue.add_waiting({"task_name": name})
                entry = self.queue.add_waiting({"task_name": name})
                self.queue.finish(entry, success=False)
        self.queue.mark_current(self.queue.add_waiting({"task_name": "unknown"}))
        groups = [{"task_ids": [1, 2], "account_id": 1, "source": "@"+self.names[1],
                   "targets": [self.names[2]]}]
        with patch.object(server, "get_registered_listener_snapshot", return_value=groups):
            data = await self.request(1, "runtime/listener-handlers")
            self.assertEqual(data["registered_groups"][0]["task_ids"], [1])
            self.assertNotIn(self.names[2], json.dumps(data))
        output = await asyncio.gather(*(self.request(i, "runtime/dashboard") for i in self.names))
        self.assertEqual(output[0]["queue"]["stats"], dict(waiting_count=1, recent_count=1,
                                                           sending_count=0, failed_count=1))
        for actor, result in enumerate(output, 1):
            self.assertEqual(result["clone_workers"]["running_task_ids"], [actor])
            self.assertNotIn("unknown", json.dumps(result))
            for i, name in self.names.items():
                if actor != i:
                    self.assertNotIn(name, json.dumps(result))
        self.assertEqual((await self.request(1, "clone-workers"))["running_task_ids"], [1])
        summary = await self.request(1, "runtime/dashboard?summary=true")
        self.assertEqual([summary[key]["total"] for key in ("clone", "listener")], [1, 1])
        for path in ("listener-tasks/2/start", "listener-tasks/2/stop", "clone-tasks/2/start",
                     "clone-tasks/2/pause", "clone-tasks/2/resume", "clone-tasks/2/reset"):
            await self.request(1, path, "POST", codes=(404,))

    async def test_bulk_actions_reject_foreign_previews_before_any_external_call(self):
        for method in ("check_edit_permission", "check_delete_permission", "bot_edit_message_text",
                       "bot_edit_message_caption", "bot_delete_message"):
            self.enterContext(patch.object(bulk_replace, method, AsyncMock(side_effect=AssertionError(method))))
        for source in ("clone", "listener"):
            for action in ("replace", "delete_message"):
                args = dict(channel_ids=[2], old_text="isolated", new_text="edit",
                            source_type=source, action_type=action)
                with tenant_scope(2):
                    foreign = bulk_replace.preview_bulk_replace(**args)["items"]
                self.assertEqual(len(foreign), 1)
                preview = await self.request(1, "bulk-replace/preview", "POST", args)
                self.assertEqual(preview["items"], [])
                result = await self.request(1, "bulk-replace/execute", "POST", dict(args, records=foreign))
                self.assertEqual(result["success_count"], 0)
                self.assertNotIn(self.names[2], json.dumps(result))
        for method in ("check_edit_permission", "check_delete_permission", "bot_edit_message_text",
                       "bot_edit_message_caption", "bot_delete_message"):
            getattr(bulk_replace, method).assert_not_awaited()

    async def test_only_management_routes_can_review_or_change_access(self):
        request = await self.request(3, "plan-requests", "POST", {"days": 30})
        rid = request["item"]["id"]
        review = f"admin/plan-requests/{rid}/review"
        for actor in (2, 3):
            for path in ("admin/users", "admin/plan-requests"):
                await self.request(actor, path, codes=(403,))
            await self.request(actor, review, "POST", {"action": "approved"}, (403,))
        self.assertEqual(len((await self.request(1, "admin/users"))["items"]), 3)
        self.assertEqual((await self.request(1, "plan-requests"))["items"], [])
        self.assertEqual((await self.request(1, "admin/plan-requests"))["items"][0]["user_id"], 3)
        await self.request(1, review, "POST", {"action": "approved"})
        await self.request(1, "admin/users/2/access", "PATCH", {"plan_tier": "free"})
        with SessionLocal() as db:
            self.assertEqual(db.get(m.UserAccount, 3).plan_tier, "paid")
            self.assertEqual(db.get(m.PlanRequest, rid).reviewer_id, 1)
            self.assertEqual(db.get(m.UserAccount, 2).plan_tier, "free")
            for model in (m.CloneTask, m.ListenerTask):
                self.assertFalse(db.get(model, 2).ai_rewrite_enabled)
                self.assertTrue(db.get(model, 1).ai_rewrite_enabled)
        with tenant_scope(1, is_admin=True), SessionLocal() as db:
            self.assertIsNone(db.query(m.PlanRequest).first())

    def test_attached_objects_aliases_and_bulk_writes(self):
        for action in ("edit", "delete", "reassign", "add"):
            with SessionLocal() as db:
                other = db.get(m.BotAccount, 2)
                with tenant_scope(1, is_admin=True), self.assertRaises(PermissionError):
                    if action == "edit":
                        other.name = "changed"
                    elif action == "delete":
                        db.delete(other)
                    elif action == "add":
                        db.add(m.ContentTemplate(owner_user_id=2, name="foreign", type="body"))
                    else:
                        other.owner_user_id = 1
                    db.flush()
        with tenant_scope(1, is_admin=True), SessionLocal() as db:
            alias = aliased(m.BotAccount)
            self.assertEqual(db.query(alias).one().id, 1)
            self.assertEqual(db.query(m.BotAccount).filter_by(id=2).delete(), 0)
            self.assertEqual(db.query(m.BotAccount).update({m.BotAccount.name: "mine"}), 1)
            with self.assertRaises(PermissionError):
                db.query(m.BotAccount).update({m.BotAccount.owner_user_id: 2})

    async def test_control_and_support_workers_use_only_bound_owner(self):
        message = {"message": {"from": {"id": 1}, "chat": {"id": 20}, "text": "/listeners"}}
        with (patch.object(control_bot, "control_config", return_value={"chat_id": "20", "commands_enabled": True,
                                                                       "admin_ids": ["1"]}),
              patch.object(control_bot, "send_control_text", AsyncMock()) as send):
            await control_bot.process_update(message)
            self.assertIn(self.names[1], send.await_args.args[0])
            self.assertNotIn(self.names[2], send.await_args.args[0])
            with patch.object(control_bot, "get_single_active_admin", return_value=None):
                await control_bot.process_update(message)
            send.assert_awaited_once()
        with patch.object(notifier, "notify_ack_alert", AsyncMock()) as notify:
            await notifier._repeat_admin_alerts()
            notify.assert_awaited_once()
            self.assertEqual(notify.await_args.args[0]["title"], self.names[1])
        observed = []
        async def read_config(config):
            observed.append(current_tenant_user_id())
            with SessionLocal() as db:
                self.assertEqual(db.query(m.SupportBot).one().id, 2)
        with patch.object(support_bot, "_poll_owned_bot", read_config):
            await support_bot.support_polling_worker({"_owner_user_id": 2})
            await support_bot.support_polling_worker({})
        self.assertEqual(observed, [2])
        self.assertIsNone(current_tenant_user_id())

    async def test_distribution_binds_the_owner_even_for_a_shared_destination(self):
        self.assertIsNone(crud_bot.get_bot_for_target("@shared"))
        with tenant_scope(1, is_admin=True):
            self.assertEqual(crud_bot.get_bot_for_target("@shared").id, 1)
            with self.assertRaises(PermissionError):
                await SendQueue().send(AsyncMock(), owner_user_id=2)
        with patch.object(bot_distributor, "bot_send_prepared",
                          AsyncMock(return_value={"ok": True, "result": {"message_id": 7}})) as send:
            for i in self.names:
                result = await SendQueue().send(bot_distributor.send_prepared_by_bot, "@shared", {},
                                                owner_user_id=i, skip_initial_delay=True)
                self.assertEqual(result["bot_id"], i)
            self.assertEqual(send.await_count, 3)
