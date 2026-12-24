import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from contextlib import ExitStack
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from api import server
from auth.tenant import tenant_scope
from bot import bulk_replace as bulk
from db import crud_bot, crud_control_alerts as alerts, crud_listener, crud_my_channels
from db.database import Base
from db.operations import operations_snapshot
from db.models import (
    Account, BotAccount, CloneTask, ControlAckAlert, ListenerSendEvent,
    ListenerTask, MyChannel, TargetBotBinding, TaskChannelLink,
)


class OperationSafetyTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        temp = stack.enter_context(tempfile.TemporaryDirectory())
        engine = create_engine("sqlite:///" + (Path(temp) / "isolated.db").as_posix())
        stack.callback(engine.dispose)
        Base.metadata.create_all(engine)
        self.sessions = sessionmaker(bind=engine, expire_on_commit=False)
        for module in (bulk, alerts, crud_bot, crud_my_channels, crud_listener, server.user_store):
            stack.enter_context(patch.object(module, "SessionLocal", self.sessions))
        stack.enter_context(tenant_scope(1))
        self.permission = stack.enter_context(patch.object(bulk, "check_edit_permission", AsyncMock(return_value=(True, ""))))
        self.edit = stack.enter_context(patch.object(bulk, "bot_edit_message_text", AsyncMock()))
        self.delete = stack.enter_context(patch.object(bulk, "bot_delete_message", AsyncMock()))
        with self.sessions.begin() as db:
            db.add(Account(id=8, name="operator", session_path="TEST", is_default=True))
            db.add_all([BotAccount(id=i, name=str(i), token="TEST") for i in (1, 2)])
            db.flush()
            db.add(TargetBotBinding(target_channel="@city_daily", bot_id=1))
            db.add(MyChannel(id=1, username="@city_daily", chat_id="-10012345", bot_id=2))
            db.add(MyChannel(id=2, username="@weekend", status="disabled"))
            db.add(ListenerSendEvent(id=1, target="@city_daily", target_chat_id="-10012345",
                                     target_message_id=71, text="old text", bot_id=2))
        self.args = dict(channel_ids=[1], old_text="old", new_text="new")

    def snapshot(self, features=None):
        user = {"role": "admin"} if features is None else {"role": "user", "feature_keys": features}
        with self.sessions() as db:
            return operations_snapshot(db, user, {8: SimpleNamespace(is_connected=lambda: True)}, [], set())

    def test_operations_respects_features_and_skips_disabled_targets(self):
        with self.sessions.begin() as db:
            db.add(ListenerTask(id=9, name="watch", source_channel="@origin", enabled=True, status="running",
                                target_channels='["@city_daily", "@weekend"]', account_id=8))
            db.add(CloneTask(id=10, name="history", source_channel="@origin", status="stopped",
                             target_channels='["@missing"]', account_id=8))
            db.add(ControlAckAlert(alert_key="ops", title="private", status="pending"))
        limited = self.snapshot(["dashboard"])
        self.assertEqual(limited["items"], [])
        self.assertNotIn("pending_alerts", limited)
        report = self.snapshot()
        self.assertEqual(report["pending_alerts"], 1)
        by_kind = {row["kind"]: row for row in report["items"]}
        self.assertEqual(by_kind["listener"]["detail"], "监听未注册")
        self.assertTrue(by_kind["clone"]["archived"])
        self.assertIn("未指定分发 Bot", by_kind["clone"]["detail"])
        self.assertEqual(by_kind["channel"]["id"], 1)
        self.assertTrue(by_kind["channel"]["can_check"])
        self.assertNotIn("TEST", str(report))
        with tenant_scope(2):
            self.assertEqual(self.snapshot()["items"], [])

    def test_permission_snapshot_is_not_applied_to_another_bot(self):
        from datetime import datetime
        with self.sessions.begin() as db:
            channel = db.get(MyChannel, 1)
            channel.last_check_at = datetime.now()
            channel.channel_type = "channel"
            channel.bot_is_member = True
            channel.can_post_messages = False
            db.add(CloneTask(id=9, name="override", source_channel="@origin", bot_id=1,
                             target_channels='["@city_daily"]', account_id=8, status="running"))
        rows = self.snapshot()["items"]
        self.assertTrue(any(row["kind"] == "channel" and "无发帖权限" in row["detail"] for row in rows))
        check = next(row for row in rows if row.get("bot_id"))
        self.assertEqual(check["bot_id"], 1)
        self.assertEqual(check["target"], "@city_daily")
        self.assertNotIn("无发帖权限", check["detail"])

    async def test_delivery_check_uses_current_task_bot_and_only_its_targets(self):
        request = SimpleNamespace(state=SimpleNamespace(current_user={"id": 1, "role": "user"}))
        task = SimpleNamespace(id=14, owner_user_id=1, target_channels='["@city_daily"]', bot_id=1)
        check = server.DeliveryCheck(target="https://t.me/CITY_DAILY", bot_id=1)
        with (patch.object(server, "bot_get_me", AsyncMock(return_value={"result": {"id": 99}})) as identity,
              patch.object(server, "request_post", side_effect=[
                  {"result": {"id": -10012345, "type": "channel"}},
                  {"result": {"status": "administrator", "can_post_messages": True}},
              ]) as telegram, patch("db.channel_overview.disabled_target_keys", return_value=set()) as disabled):
            self.assertTrue((await server.check_task_delivery("clone", task, check, request))["ok"])
            self.assertEqual([call.args[1] for call in telegram.call_args_list], ["getChat", "getChatMember"])
            for target, bot_id in [("@missing", 1), ("@city_daily", 2)]:
                with self.assertRaises(HTTPException):
                    await server.check_task_delivery("clone", task, server.DeliveryCheck(target=target, bot_id=bot_id), request)
            disabled.return_value = {"@city_daily"}
            with self.assertRaises(HTTPException):
                await server.check_task_delivery("clone", task, check, request)
            identity.assert_awaited_once()
        with self.sessions() as db:
            self.assertEqual(db.get(MyChannel, 1).bot_id, 2)

    def test_channel_binding_beats_legacy_and_no_random_fallback(self):
        self.assertEqual(crud_bot.get_bot_for_target("https://t.me/CITY_daily").id, 2)
        self.assertEqual(crud_bot.get_bot_for_target("-10012345").id, 2)
        self.assertIsNone(crud_bot.get_bot_for_target("@unmatched"))
        with self.sessions.begin() as db:
            db.get(BotAccount, 2).enabled = False
        self.assertIsNone(crud_bot.get_bot_for_target("@city_daily"))
        with self.sessions.begin() as db:
            db.get(MyChannel, 1).bot_id = None
        self.assertEqual(crud_bot.get_bot_for_target("@city_daily").id, 1)
        with tenant_scope(2):
            self.assertIsNone(crud_bot.get_bot_for_target("@city_daily"))

    def test_validate_new_task_and_disabled_target(self):
        data = {"target_channels": '["@city_daily"]'}
        server.validate_delivery_changes(data)
        self.assertEqual(data["account_id"], 8)
        for target, bot in [("@weekend", 1), ("@missing", None)]:
            with self.assertRaises(HTTPException):
                server.validate_delivery_changes({"target_channels": [target], "bot_id": bot})

    def test_create_requires_usable_binding_for_each_target_and_no_override(self):
        for targets, override, expected in [
            (["@city_daily", "@missing"], None, "@missing"),
            (["@city_daily"], 1, "请勿单独指定"),
            (["@missing"], 2, "请勿单独指定"),
            (["@weekend"], None, "@weekend"),
        ]:
            with self.subTest(targets=targets, override=override), self.assertRaises(HTTPException) as error:
                server.validate_delivery_changes({"target_channels": targets, "bot_id": override})
            self.assertEqual(error.exception.status_code, 400)
            self.assertIn(expected, error.exception.detail)
        with self.sessions.begin() as db:
            db.get(BotAccount, 2).enabled = False
        with self.assertRaises(HTTPException) as error:
            server.validate_delivery_changes({"target_channels": ["-10012345"]})
        self.assertIn("-10012345", error.exception.detail)
        legacy = SimpleNamespace(bot_id=1, target_channels='["@missing"]')
        server.validate_delivery_changes({"name": "更名", "bot_id": 1}, legacy)

    def test_channel_binding_rejects_ambiguous_aliases_and_inaccessible_bots(self):
        for target, bot_id in [("https://t.me/CITY_DAILY", 2), ("@another", 777), (" ", 1)]:
            with self.assertRaises(HTTPException):
                server.api_create_bot_binding(server.BotBindingCreate(target_channel=target, bot_id=bot_id))
        saved = server.api_create_bot_binding(server.BotBindingCreate(target_channel="Another", bot_id=1))
        self.assertEqual(saved["target_channel"], "@another")
        server.validate_delivery_changes({"target_channels": ["@another", "-10012345"]})
        server.api_update_bot_binding(saved["id"], server.BotBindingUpdate(enabled=False))
        with self.assertRaises(HTTPException):
            server.validate_delivery_changes({"target_channels": ["@another"]})

    async def test_admin_binding_and_draft_do_not_use_another_owners_bot(self):
        from bot import control_bot
        with tenant_scope(2, is_admin=True):
            self.assertEqual(server.api_get_bot_bindings(), [])
            with self.assertRaises(HTTPException) as error:
                server.api_create_bot_binding(server.BotBindingCreate(target_channel="another", bot_id=1))
            self.assertEqual(error.exception.status_code, 400)
        config = {"chat_id": "20", "commands_enabled": True, "admin_ids": ["123"]}
        with (patch.object(control_bot, "_drafts", {}),
              patch.object(control_bot, "control_config", return_value=config),
              patch.object(control_bot, "get_single_active_admin", return_value={"id": 2}),
              patch.object(control_bot, "send_control_text", AsyncMock()) as send,
              patch.object(control_bot, "audit_log"),
              patch.object(control_bot, "create_clone_task") as create):
            values = dict(targets="@city_daily", account_id=8)
            foreign = control_bot.make_draft("clone", values, "123")
            with tenant_scope(2, is_admin=True):
                own = control_bot.make_draft("clone", values, "123")
            for key, expected in [(foreign, "只能确认自己创建的草稿"), (own, "@city_daily")]:
                message = {"from": {"id": 123}, "chat": {"id": 20}, "text": "/confirm " + key}
                await control_bot.process_update({"message": message})
                self.assertIn(expected, send.await_args.args[0])
                create.assert_not_called()

    def test_control_draft_checks_all_bindings_again_at_confirmation(self):
        from bot import control_bot
        with patch.object(control_bot, "_drafts", {}):
            for kind in ("clone", "listener"):
                with patch.object(control_bot, f"create_{kind}_task", return_value=SimpleNamespace(id=1, name="test")) as create:
                    values = dict(targets="@city_daily,@unbound", name="test", account_id=8, source="@origin")
                    key = control_bot.make_draft(kind, values, "user")
                    self.assertIn("@unbound", control_bot.handle_confirm(key, "user"))
                    create.assert_not_called()
                    values["targets"] = "@city_daily"
                    self.assertIn("已创建", control_bot.handle_confirm(key, "user"))
                    self.assertNotIn("bot_id", create.call_args.args[0])

    def test_handoff_skips_independent_overlap_and_preserves_manual_bot(self):
        with self.sessions.begin() as db:
            clone = CloneTask(id=3, name="history", source_channel="@origin", target_channels='["@city_daily"]',
                              enable_listener=True, status="done", bot_id=1, account_id=8)
            db.add(clone)
            db.flush()
            listener = ListenerTask(id=4, name="existing", enabled=True, source_channel="@origin",
                                    target_channels='["https://t.me/CITY_DAILY"]', account_id=8, bot_id=2)
            db.add(listener)
        self.assertEqual(crud_listener.sync_clone_task_to_listener_tasks(clone)["conflict_id"], 4)
        with self.sessions.begin() as db:
            self.assertEqual(db.query(ListenerTask).count(), 1)
            db.get(ListenerTask, 4).clone_task_id = 3
        self.assertTrue(crud_listener.sync_clone_task_to_listener_tasks(clone)["ok"])
        linked = crud_listener.get_listener_task(4)
        self.assertEqual(linked.bot_id, 2)
        self.assertIn("Bot", crud_listener.clone_handoff(clone, [linked], {})["detail"])
        self.assertEqual(server.account_impact(8)["listeners"], 1)
        with self.assertRaises(HTTPException):
            server.remove_account(8)

    def test_resuming_clone_checks_manually_changed_listener_route(self):
        with self.sessions.begin() as db:
            clone = CloneTask(id=3, name="history", source_channel="@origin", target_channels='["@city_daily"]',
                              enable_listener=True, status="done", bot_id=1, account_id=8)
            db.add(clone)
            db.flush()
            db.add(ListenerTask(id=4, name="linked", clone_task_id=3, enabled=False, status="waiting_clone",
                                source_channel="@origin", target_channels='["@updated"]', account_id=8, bot_id=2))
            db.add(ListenerTask(id=5, name="another", enabled=True, status="running", source_channel="@origin",
                                target_channels='["https://t.me/UPDATED"]', account_id=8, bot_id=1))
        result = crud_listener.sync_clone_task_to_listener_tasks(clone)
        self.assertEqual(result["conflict_id"], 5)
        self.assertFalse(crud_listener.get_listener_task(4).enabled)
        with self.sessions.begin() as db:
            listeners = db.query(ListenerTask).all()
            self.assertEqual(crud_listener.clone_handoff(clone, listeners, {})["id"], 5)
            db.get(ListenerTask, 5).enabled = False
        self.assertTrue(crud_listener.sync_clone_task_to_listener_tasks(clone)["ok"])
        linked = crud_listener.get_listener_task(4)
        self.assertTrue(linked.enabled)
        self.assertEqual(linked.target_channels, '["@updated"]')
        self.assertEqual(linked.bot_id, 2)

    def test_deletion_blocked_by_reference_including_renamed_target(self):
        with self.sessions.begin() as db:
            db.add(ListenerTask(id=4, name="ref", account_id=8, source_channel="@origin",
                                target_channels='["@city_daily"]', enabled=False))
        with self.assertRaises(ValueError):
            crud_my_channels.delete_my_channel(1)
        with self.sessions.begin() as db:
            db.get(MyChannel, 1).username = "@renamed"
            db.add(TaskChannelLink(task_type="listener", task_id=4, role="target", my_channel_id=1,
                                   channel_value="@city_daily"))
        with self.assertRaises(ValueError):
            crud_my_channels.delete_my_channel(1)

    async def test_only_selected_channels_are_checked(self):
        with self.sessions() as db:
            channels = db.query(MyChannel).all()
        with patch.object(server, "list_my_channels", return_value=channels), patch.object(
            server, "check_my_channel_permissions", AsyncMock(return_value="checked")
        ) as check:
            for ids in ([], [2], [999]):
                self.assertEqual((await server.api_batch_check_my_channels(ids))["items"], [])
            await server.api_batch_check_my_channels([1, 1, 2])
            check.assert_awaited_once()

    async def test_stale_or_out_of_scope_bulk_previews_never_send(self):
        records = bulk.preview_bulk_replace(**self.args)["items"]
        self.assertEqual(len(records), 1)
        for changes in (dict(channel_ids=[2]), dict(action_type="delete_message"), dict(new_text="other")):
            result = await bulk.execute_bulk_replace(records=records, **{**self.args, **changes})
            self.assertEqual(result["failed_count"], 1)
        with self.sessions.begin() as db:
            db.get(ListenerSendEvent, 1).text = "old changed"
        result = await bulk.execute_bulk_replace(records=records, **self.args)
        self.assertEqual(result["failed_count"], 1)
        self.permission.assert_not_awaited()
        self.edit.assert_not_awaited()
        self.delete.assert_not_awaited()

    async def test_valid_bulk_preview_sends_once(self):
        records = bulk.preview_bulk_replace(**self.args)["items"]
        result = await bulk.execute_bulk_replace(records=records * 2, **self.args)
        self.assertEqual(result["success_count"], 1)
        self.edit.assert_awaited_once_with("TEST", "-10012345", 71, "new text")

    def test_pending_groups_keep_different_targets_and_new_alerts_separate(self):
        with self.sessions.begin() as db:
            for i, target in enumerate(("@a", "@a", "@b"), 1):
                db.add(ControlAckAlert(id=i, alert_key=str(i), module="listener_health", task_id=2,
                                       target=target, title="error", repeat_count=2))
        grouped = alerts.list_control_alerts(status="pending", grouped=True)
        self.assertEqual(grouped["total"], 2)
        merged = next(row for row in grouped["items"] if row["target"] == "@a")
        self.assertEqual(merged["occurrences"], 4)
        self.assertEqual(alerts.acknowledge_all_control_alerts(alert_ids=[]), 0)
        self.assertEqual(alerts.acknowledge_all_control_alerts(alert_ids=merged["alert_ids"]), 2)
        self.assertEqual(alerts.list_control_alerts(status="pending")["total"], 1)
