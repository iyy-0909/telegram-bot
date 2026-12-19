import asyncio
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from auth.runtime_access import evaluate_user_runtime_access
from notification.bark_client import BarkClient
from notification.config import NotificationConfig
from notification.formatter import (
    format_notification_body,
    message_summary,
    notification_priority,
    render_notification,
    validate_template,
)
from notification.mute import is_muted_until
from notification.ntfy_client import (
    NtfyClient,
    NtfyPublishError,
    generate_ntfy_topic,
    generate_ntfy_url,
    normalize_ntfy_topic,
    parse_ntfy_url,
)
from notification.service import NotificationService


class FakeEvent:
    def __init__(self, *, private=False, channel=False, group=False, message=None):
        self.is_private = private
        self.is_channel = channel
        self.is_group = group
        self.chat_id = 1001
        self.client = SimpleNamespace(
            get_me=AsyncMock(
                return_value=SimpleNamespace(username="collector_account")
            ),
            get_input_entity=AsyncMock(return_value="fallback-input-peer"),
        )
        self.input_chat = SimpleNamespace(user_id=1001, access_hash=2002)
        self.message = message or SimpleNamespace(
            id=7,
            date=datetime(2026, 7, 27, tzinfo=timezone.utc),
            message="hello",
            mentioned=False,
        )

    async def get_chat(self):
        return SimpleNamespace(title="测试群", username="test_group")

    async def get_sender(self):
        return SimpleNamespace(first_name="测试用户", last_name="", username="tester")

    async def get_input_chat(self):
        return self.input_chat


def make_config(*, enabled=True, only_unmuted=True):
    return NotificationConfig(
        enabled=enabled,
        server="https://ntfy.sh",
        topic="test-topic",
        only_unmuted=only_unmuted,
    )


class NotificationFormatterTests(unittest.TestCase):
    def test_variable_validation(self):
        for invalid in ("{unknown}", "{}", "{text", "{{text}}", "{account.__class__}", " ", "x" * 1001):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                validate_template(invalid)
        for invalid in ("first\nsecond", "x" * 101):
            with self.assertRaises(ValueError):
                validate_template(invalid, title=True)
        self.assertEqual(validate_template("自定义\r\n{text}"), "自定义\n{text}")
        self.assertEqual(validate_template(""), "")

    def test_private_template_and_long_title(self):
        values = dict(account="@work", chat_title="Group", sender="tester", username="@test",
                      text="secret\n" + "消息" * 2000, sent_at=datetime.now(), source="private")
        self.assertEqual(render_notification(
            {"title_template": "收到{source}", "body_template": "请打开应用查看"}, **values
        ), ("收到私聊", "请打开应用查看"))
        title, body = render_notification({"title_template": "{text}", "body_template": "{text}"}, **values)
        self.assertNotIn("\n", title)
        self.assertEqual(len(title), 100)
        self.assertLessEqual(len(body.encode()), 4000)

    def test_notification_body_uses_message_first_layout(self):
        body = format_notification_body(
            chat_title="Clindy Huang",
            username="@clindy",
            text="介绍一下？",
            sent_at=datetime(2026, 7, 27, 6, 59, 10, tzinfo=timezone.utc),
        )

        self.assertEqual(
            body,
            "消息:\n介绍一下？\n\n"
            "聊天名称:\nClindy Huang\n\n"
            "用户名:\n@clindy\n\n"
            "时间:\n2026-07-27 14:59:10",
        )

    def test_photo_with_caption(self):
        message = SimpleNamespace(
            photo=object(),
            video=None,
            video_note=None,
            voice=None,
            audio=None,
            sticker=None,
            gif=None,
            contact=None,
            geo=None,
            poll=None,
            document=None,
            action=None,
            message="图片说明",
        )
        self.assertEqual(message_summary(message), "[图片]\n图片说明")

    def test_document_includes_file_name(self):
        message = SimpleNamespace(
            photo=None,
            video=None,
            video_note=None,
            voice=None,
            audio=None,
            sticker=None,
            gif=None,
            contact=None,
            geo=None,
            poll=None,
            document=object(),
            file=SimpleNamespace(name="report.pdf"),
            action=None,
            message="",
        )
        self.assertEqual(message_summary(message), "[文件] report.pdf")

    def test_private_and_mention_are_high_priority(self):
        private_event = FakeEvent(private=True)
        mentioned_event = FakeEvent(
            group=True,
            message=SimpleNamespace(mentioned=True),
        )
        group_event = FakeEvent(group=True)
        self.assertEqual(notification_priority(private_event), "high")
        self.assertEqual(notification_priority(mentioned_event), "high")
        self.assertEqual(notification_priority(group_event), "default")


class NotificationMuteTests(unittest.TestCase):
    def test_future_mute_is_muted(self):
        now = datetime.now(timezone.utc)
        self.assertTrue(is_muted_until(now + timedelta(minutes=1), now))

    def test_expired_mute_is_not_muted(self):
        now = datetime.now(timezone.utc)
        self.assertFalse(is_muted_until(now - timedelta(seconds=1), now))


class NtfyClientTests(unittest.IsolatedAsyncioTestCase):
    def test_parse_full_ntfy_address(self):
        server, topic = parse_ntfy_url("https://notify.example.com/base/account_4")
        self.assertEqual(server, "https://notify.example.com/base")
        self.assertEqual(topic, "account_4")

    def test_reject_address_without_topic(self):
        with self.assertRaises(ValueError):
            parse_ntfy_url("https://ntfy.sh")

    def test_generate_account_specific_ntfy_address(self):
        address = generate_ntfy_url("https://ntfy.sh", 4)
        server, topic = parse_ntfy_url(address)
        self.assertEqual(server, "https://ntfy.sh")
        self.assertTrue(topic.startswith("telegram_4_"))
        self.assertGreaterEqual(len(topic), 24)

    def test_generate_account_specific_topic_without_server_prefix(self):
        topic = generate_ntfy_topic(4)
        self.assertTrue(topic.startswith("telegram_4_"))
        self.assertNotIn("https://", topic)

    def test_legacy_full_address_is_normalized_to_topic(self):
        self.assertEqual(
            normalize_ntfy_topic("https://ntfy.sh/legacy_topic"),
            "legacy_topic",
        )

    def test_topic_rejects_slashes_and_spaces(self):
        with self.assertRaises(ValueError):
            normalize_ntfy_topic("bad topic/name")

    @patch("notification.ntfy_client.requests.post")
    def test_priority_names_are_mapped_to_ntfy_values(self, post):
        post.return_value = SimpleNamespace(ok=True, status_code=200, text="")
        client = NtfyClient("https://ntfy.sh", "topic")

        client._publish_sync("title", "message", "high")

        self.assertEqual(post.call_args.kwargs["json"]["priority"], 4)
        self.assertEqual(post.call_args.kwargs["json"]["topic"], "topic")

    async def test_http_error_includes_status(self):
        client = NtfyClient("https://ntfy.sh", "topic")
        response = SimpleNamespace(ok=False, status_code=403, text="forbidden")
        client._publish_sync = Mock(return_value=response)

        with self.assertRaises(NtfyPublishError) as context:
            await client.publish("title", "message", "default")

        self.assertEqual(context.exception.status_code, 403)


class NotificationServiceTests(unittest.IsolatedAsyncioTestCase):
    @patch("notification.ntfy_client.requests.post")
    async def test_per_account_templates_in_live_path(self, post):
        post.return_value = Mock(ok=True, status_code=200)
        setting = dict(has_setting=True, configured=True, enabled=True, account_enabled=True,
                       ntfy_url="work", account_name="工作号", title_template="{account} · {source}",
                       body_template="{account_name} {chat_title} {sender} {username}\n{text} {time}")
        paid_user = self.runtime_user(plan_tier="paid")
        service = NotificationService(make_config(only_unmuted=False), setting_loader=lambda _: setting,
                                      access_loader=lambda _: evaluate_user_runtime_access(paid_user, "notifications"))
        event = FakeEvent(private=True)
        event.message.message = "{username}"
        event.message.photo = object()
        await service.handle_event(3, event)
        data = post.call_args.kwargs["json"]
        self.assertEqual(data["title"], "@collector_account · 私聊")
        self.assertEqual(data["priority"], 4)
        self.assertIn("工作号 测试群 测试用户 @tester\n[图片]\n{username} ", data["message"])
        setting["body_template"] = "有新消息"
        await service.handle_event(3, event)
        self.assertEqual(post.call_args.kwargs["json"]["message"], "有新消息")

    def make_service(self, config, ntfy, *, access_loader=None):
        service = NotificationService(
            config,
            ntfy,
            setting_loader=lambda _account_id: None,
            access_loader=access_loader
            or (
                lambda _account_id: SimpleNamespace(
                    allowed=True,
                    reason="allowed",
                )
            ),
        )
        service.resolve_push_client = AsyncMock(return_value=(ntfy, "", {}))
        return service

    @staticmethod
    def runtime_user(**overrides):
        values = {
            "id": 1,
            "role": "user",
            "status": "active",
            "plan_tier": "free",
            "feature_keys_json": "[]",
            "access_expires_at": None,
        }
        values.update(overrides)
        return SimpleNamespace(**values)

    async def test_sync_registers_admin_but_denies_free_disabled_and_expired(self):
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        denied_users = {
            "free": self.runtime_user(plan_tier="free"),
            "disabled_paid": self.runtime_user(plan_tier="paid", status="disabled"),
            "disabled": self.runtime_user(role="admin", status="disabled"),
            "expired": self.runtime_user(
                plan_tier="paid",
                access_expires_at=now - timedelta(seconds=1),
            ),
        }

        for label, user in denied_users.items():
            with self.subTest(label=label):
                client = SimpleNamespace(
                    add_event_handler=Mock(),
                    remove_event_handler=Mock(),
                )
                service = NotificationService(
                    make_config(),
                    setting_loader=lambda _account_id: {
                        "has_setting": True,
                        "enabled": True,
                    },
                    access_loader=lambda _account_id, current_user=user: (
                        evaluate_user_runtime_access(
                            current_user,
                            "notifications",
                            now=now,
                        )
                    ),
                )
                service.account_manager = SimpleNamespace(clients={3: client})

                service.sync_clients()

                client.add_event_handler.assert_not_called()
                self.assertNotIn(3, service.registrations)

        admin_client = SimpleNamespace(
            add_event_handler=Mock(),
            remove_event_handler=Mock(),
        )
        admin = self.runtime_user(role="admin", plan_tier="paid")
        service = NotificationService(
            make_config(),
            access_loader=lambda _account_id: evaluate_user_runtime_access(
                admin,
                "notifications",
                now=now,
            ),
        )
        service.account_manager = SimpleNamespace(clients={3: admin_client})

        service.sync_clients()

        admin_client.add_event_handler.assert_called_once()
        self.assertIn(3, service.registrations)

    async def test_paid_downgrade_removes_registered_handler_and_blocks_event(self):
        ntfy = SimpleNamespace(publish=AsyncMock())
        current = {
            "user": self.runtime_user(plan_tier="paid"),
        }
        service = self.make_service(
            make_config(),
            ntfy,
            access_loader=lambda _account_id: evaluate_user_runtime_access(
                current["user"],
                "notifications",
            ),
        )
        client = SimpleNamespace(
            add_event_handler=Mock(),
            remove_event_handler=Mock(),
        )
        service.account_manager = SimpleNamespace(clients={3: client})
        service.sync_clients()
        handler = service.registrations[3][1]
        current["user"] = self.runtime_user(plan_tier="free")
        event = FakeEvent(private=True)
        event.client = client

        await handler(event)

        ntfy.publish.assert_not_awaited()
        client.remove_event_handler.assert_called_once()
        self.assertNotIn(3, service.registrations)

    async def test_access_is_rechecked_immediately_before_publish(self):
        ntfy = SimpleNamespace(publish=AsyncMock())
        allowed = evaluate_user_runtime_access(
            self.runtime_user(role="admin"),
            "notifications",
        )
        denied = evaluate_user_runtime_access(
            self.runtime_user(plan_tier="free"),
            "notifications",
        )
        access_loader = Mock(side_effect=[allowed, denied])
        service = self.make_service(
            make_config(only_unmuted=False),
            ntfy,
            access_loader=access_loader,
        )
        event = FakeEvent(private=True)
        event.client.remove_event_handler = Mock()
        handler = AsyncMock()
        builder = object()
        service.registrations[3] = (event.client, handler, builder)

        await service.handle_event(3, event)

        self.assertEqual(access_loader.call_count, 2)
        ntfy.publish.assert_not_awaited()
        event.client.remove_event_handler.assert_called_once_with(handler, builder)
        self.assertNotIn(3, service.registrations)

    async def test_only_private_bot_messages_are_filtered_by_default(self):
        for provider in (NtfyClient, BarkClient):
            for source in ("private", "group", "channel"):
                with self.subTest(provider=provider.__name__, source=source):
                    client = Mock(spec=provider)
                    service = self.make_service(make_config(only_unmuted=False), client)
                    event = FakeEvent(**{source: True})
                    event.get_sender = AsyncMock(return_value=SimpleNamespace(bot=True))
                    await service.handle_event(3, event)
                    self.assertEqual(client.publish.await_count, int(source != "private"))

    async def test_selected_bot_filters_apply_before_membership_and_mute_checks(self):
        for provider in (NtfyClient, BarkClient):
            for source in ("private", "group", "channel"):
                with self.subTest(provider=provider.__name__, source=source):
                    client = Mock(spec=provider)
                    service = self.make_service(make_config(), client)
                    service.resolve_push_client.return_value = (client, "", {"filters": {source: "bots"}})
                    event = FakeEvent(**{source: True})
                    event.get_sender = AsyncMock(return_value=SimpleNamespace(bot=True))
                    event.message.mentioned = True
                    with (
                        patch("notification.service.is_chat_member", return_value=True) as member,
                        patch("notification.service.is_chat_muted", return_value=False) as muted,
                    ):
                        await service.handle_event(3, event)
                    member.assert_not_awaited()
                    muted.assert_not_awaited()
                    client.publish.assert_not_awaited()

    async def test_private_bot_peer_without_sender_is_not_published(self):
        client = Mock(spec=NtfyClient)
        service = self.make_service(make_config(only_unmuted=False), client)
        event = FakeEvent(private=True)
        event.get_chat = AsyncMock(return_value=SimpleNamespace(bot=True))
        event.get_sender = AsyncMock(return_value=None)
        await service.handle_event(3, event)
        client.publish.assert_not_awaited()

    async def test_per_account_filters_check_original_content_and_chat_type(self):
        client = Mock(spec=NtfyClient)
        service = self.make_service(make_config(only_unmuted=False), client)
        rules = {"private": "none", "group": "bots", "channel": "all",
                 "forwarded": True, "via_bot": True, "keywords": "  AdVeRt  \n\n优惠"}
        service.resolve_push_client.return_value = (client, "", {"filters": rules, "body_template": "新消息"})
        private = FakeEvent(private=True)
        private.get_chat = AsyncMock(return_value=SimpleNamespace(bot=True))
        await service.handle_event(3, private)
        # Telegram supergroups may set both flags. Use the group rule first.
        group = FakeEvent(group=True, channel=True)
        await service.handle_event(3, group)
        self.assertEqual(client.publish.await_count, 2)
        group.get_sender = AsyncMock(return_value=SimpleNamespace(bot=True))
        await service.handle_event(3, group)
        await service.handle_event(3, FakeEvent(channel=True))
        for fields in ({"via_bot_id": 7}, {"fwd_from": SimpleNamespace(from_id=7)},
                       {"message": "An ADVERT here"}, {"message": "领取优惠", "photo": object()}):
            event = FakeEvent(group=True)
            vars(event.message).update(fields)
            await service.handle_event(3, event)
        self.assertEqual(client.publish.await_count, 2)
        service.resolve_push_client.return_value = (client, "", {"filters": {}})
        await service.handle_event(4, group)
        self.assertEqual(client.publish.await_count, 3)

    async def test_human_messages_with_bot_references_still_notify(self):
        client = Mock(spec=NtfyClient)
        service = self.make_service(make_config(only_unmuted=False), client)
        event = FakeEvent(group=True)
        event.get_sender = AsyncMock(return_value=SimpleNamespace(bot=False, username="robot"))
        event.message.via_bot_id = 123
        await service.handle_event(3, event)
        event.message.via_bot_id = None
        event.message.fwd_from = SimpleNamespace(from_id=123)
        await service.handle_event(3, event)
        self.assertEqual(client.publish.await_count, 2)

    async def test_muted_chat_is_not_published(self):
        ntfy = SimpleNamespace(publish=AsyncMock())
        service = self.make_service(make_config(), ntfy)

        with patch("notification.service.is_chat_muted", AsyncMock(return_value=True)):
            await service.handle_event(3, FakeEvent(group=True))

        ntfy.publish.assert_not_awaited()

    async def test_unjoined_group_is_not_published(self):
        ntfy = SimpleNamespace(publish=AsyncMock())
        service = self.make_service(make_config(), ntfy)

        with (
            patch(
                "notification.service.is_chat_member",
                AsyncMock(return_value=False),
            ),
            patch("notification.service.is_chat_muted", AsyncMock()) as mute_check,
        ):
            await service.handle_event(3, FakeEvent(group=True))

        mute_check.assert_not_awaited()
        ntfy.publish.assert_not_awaited()

    async def test_membership_check_error_fails_closed(self):
        ntfy = SimpleNamespace(publish=AsyncMock())
        service = self.make_service(make_config(), ntfy)

        with patch(
            "notification.service.is_chat_member",
            AsyncMock(side_effect=RuntimeError("Telegram unavailable")),
        ):
            await service.handle_event(3, FakeEvent(channel=True))

        ntfy.publish.assert_not_awaited()

    async def test_unmuted_private_message_is_published_as_high(self):
        ntfy = SimpleNamespace(publish=AsyncMock(return_value=200))
        service = self.make_service(make_config(), ntfy)
        event = FakeEvent(private=True)

        with patch(
            "notification.service.is_chat_muted",
            AsyncMock(return_value=False),
        ) as mute_check:
            await service.handle_event(3, event)

        ntfy.publish.assert_awaited_once()
        self.assertIs(
            mute_check.await_args.kwargs["input_peer"],
            event.input_chat,
        )
        kwargs = ntfy.publish.await_args.kwargs
        self.assertEqual(kwargs["title"], "@collector_account")
        self.assertEqual(kwargs["priority"], "high")
        self.assertIn("测试群", kwargs["message"])
        self.assertIn("@tester", kwargs["message"])
        self.assertIn("hello", kwargs["message"])

    async def test_per_account_listener_starts_when_legacy_global_switch_is_disabled(self):
        config = make_config(enabled=False)
        service = NotificationService(config, setting_loader=lambda _account_id: None)

        service.start(SimpleNamespace(clients={}))
        await asyncio.sleep(0)

        self.assertIsNotNone(service.sync_task)
        await service.stop()

    async def test_notify_setting_error_fails_closed(self):
        ntfy = SimpleNamespace(publish=AsyncMock())
        service = self.make_service(make_config(), ntfy)

        with patch(
            "notification.service.is_chat_muted",
            AsyncMock(side_effect=RuntimeError("Telegram unavailable")),
        ):
            await service.handle_event(3, FakeEvent(channel=True))

        ntfy.publish.assert_not_awaited()

    async def test_mute_check_can_be_disabled(self):
        ntfy = SimpleNamespace(publish=AsyncMock(return_value=200))
        service = self.make_service(make_config(only_unmuted=False), ntfy)

        with patch("notification.service.is_chat_muted", AsyncMock()) as mute_check:
            await service.handle_event(3, FakeEvent(group=True))

        mute_check.assert_not_awaited()
        ntfy.publish.assert_awaited_once()

    async def test_account_address_overrides_global_client(self):
        account_client = SimpleNamespace(publish=AsyncMock())
        setting = {
            "has_setting": True,
            "configured": True,
            "enabled": True,
            "account_enabled": True,
            "ntfy_url": "account_3",
        }
        service = NotificationService(
            make_config(),
            SimpleNamespace(publish=AsyncMock()),
            setting_loader=lambda _account_id: setting,
        )

        with patch("notification.client.NtfyClient.from_topic", return_value=account_client):
            resolved, reason, resolved_setting = await service.resolve_push_client(3)

        self.assertIs(resolved, account_client)
        self.assertIs(resolved_setting, setting)
        self.assertEqual(reason, "")

    async def test_disabled_account_setting_does_not_fall_back_to_global(self):
        setting = {
            "has_setting": True,
            "configured": True,
            "enabled": False,
            "account_enabled": True,
            "ntfy_url": "account_3",
        }
        service = NotificationService(
            make_config(),
            SimpleNamespace(publish=AsyncMock()),
            setting_loader=lambda _account_id: setting,
        )

        resolved, reason, _ = await service.resolve_push_client(3)

        self.assertIsNone(resolved)
        self.assertEqual(reason, "account_notification_disabled")


if __name__ == "__main__":
    unittest.main()
