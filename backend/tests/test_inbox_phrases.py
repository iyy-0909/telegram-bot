"""Account-specific saved replies, with an isolated inbox and no Telegram connection."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from telethon import types

from account_inbox import media
from account_inbox.preferences import store_phrase_file
from account_inbox.service import AccountInboxService
from api import server
from auth.tenant import tenant_scope
from db import crud_account_inbox as inbox, crud_settings
from db.models import Account, AccountPrivateMessage, AccountPrivatePeer, SystemSetting


class InboxPhraseTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        for model in (Account, AccountPrivatePeer, AccountPrivateMessage, SystemSetting):
            model.__table__.create(engine)
        sessions = sessionmaker(bind=engine)
        for module in (inbox, crud_settings):
            self.enterContext(patch.object(module, "SessionLocal", sessions))
        with sessions.begin() as db:
            db.add_all([
                Account(id=1, owner_user_id=7, name="测试", session_path="test1"),
                Account(id=2, owner_user_id=7, name="其他账号", session_path="test2"),
                AccountPrivatePeer(id=4, owner_user_id=7, account_id=1, telegram_user_id="111"),
            ])
        self.enterContext(tenant_scope(7))
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(media, "PRIVATE_MEDIA_ROOT", Path(folder)))
        self.account = inbox.get_owned_account(1, 7)
        self.photo = store_phrase_file(self.account, b"photo", "图片.jpg", "image/jpeg")
        self.video = store_phrase_file(self.account, b"video", "视频.mp4", "video/mp4")
        self.client = AsyncMock()
        service = AccountInboxService()
        self.enterContext(patch.object(service, "_get_client", return_value=self.client))
        self.enterContext(patch.object(server, "account_inbox_service", service))

    def save(self, phrases, **options):
        data = server.InboxPreferencesUpdate(phrases=phrases, **options)
        return server.api_save_inbox_preferences(1, data)

    async def send(self, attachments, text="", fmt="text", peer=4):
        data = server.AccountPrivateMessageCreate(media=attachments, text=text, format=fmt)
        return await server.api_send_account_private_message(1, peer, data)

    def history(self):
        return inbox.list_private_messages(1, 4, 7)["messages"]

    def test_pc_save_keeps_mobile_prompt_legacy_forms_and_order(self):
        legacy = ["文字", {"text": "单图", "format": "text", "media": self.photo}]
        self.save(legacy, prompt="保留的提示词")
        phrases = legacy + [{"text": "", "format": "text", "media": [self.video, self.photo]}]
        self.save(phrases)
        self.assertEqual(server.api_get_inbox_preferences(1), {"phrases": phrases, "prompt": "保留的提示词"})
        self.assertEqual(server.api_get_inbox_preferences(2), {"phrases": [], "prompt": ""})
        self.assertEqual(self.save(legacy, prompt="")["prompt"], "")

    def test_attachment_limits_and_separate_greeting_schema(self):
        self.save([{"text": "", "media": [self.photo] * 10}])
        for invalid in ([], [self.photo] * 11, [self.photo, dict(self.video, ref="../other")]):
            with self.assertRaises(ValidationError):
                self.save([{"text": "", "media": invalid}])
        with self.assertRaises(ValidationError):
            server.GreetingMessage(text="", media=[self.photo, self.video])

    async def test_all_attachments_must_belong_to_this_account_before_send_or_save(self):
        self.save(["保留原值"])
        for account in (inbox.get_owned_account(2, 7), SimpleNamespace(owner_user_id=8, id=1)):
            other = store_phrase_file(account, b"unavailable", "other.jpg", "image/jpeg")
            with self.assertRaises(HTTPException):
                self.save([{"text": "测试", "media": [self.photo, other]}])
            with self.assertRaises(HTTPException):
                await self.send([self.photo, other])
        self.assertEqual(server.api_get_inbox_preferences(1)["phrases"], ["保留原值"])
        with tenant_scope(8):
            with self.assertRaises(HTTPException):
                await self.send([self.photo, self.video])
        with self.assertRaises(HTTPException):
            await self.send([self.photo, self.video], peer=5)
        self.client.send_file.assert_not_awaited()

    async def test_caption_limit_uses_rendered_utf16_units(self):
        attachments = [self.photo, self.video]
        caption = "<b>" + "😀" * 512 + "</b>"
        self.save([{"text": caption, "format": "html", "media": attachments}])
        with self.assertRaises(HTTPException):
            self.save([{"text": caption + "x", "format": "html", "media": attachments}])
        with self.assertRaises(HTTPException):
            await self.send(attachments, caption + "x", "html")
        self.client.send_file.assert_not_awaited()

    async def test_album_sends_once_and_persists_every_receipt_with_one_caption(self):
        async def send_file(user_id, files, **kwargs):
            self.assertEqual(user_id, 111)
            self.assertEqual([(f.name, f.read()) for f in files], [("视频.mp4", b"video"), ("图片.jpg", b"photo")])
            self.assertEqual(kwargs["caption"], "介绍")
            self.assertIsNone(kwargs["parse_mode"])
            [[entity]] = kwargs["formatting_entities"]
            self.assertIsInstance(entity, types.MessageEntityBold)
            return [SimpleNamespace(id=21), SimpleNamespace(id=22)]

        self.client.send_file.side_effect = send_file
        result = await self.send([self.video, self.photo], "<b>介绍</b>", "html")
        self.client.send_file.assert_awaited_once()
        self.assertTrue(all(f.closed for f in self.client.send_file.await_args.args[1]))
        self.assertEqual(result["message"], result["messages"][-1])
        self.assertEqual([m["telegram_message_id"] for m in result["messages"]], [21, 22])
        history = self.history()
        self.assertEqual([m["text"] for m in history], ["介绍", "[媒体消息]"])
        self.assertEqual([m["media_name"] for m in history], ["视频.mp4", "图片.jpg"])
        self.assertEqual([m["media_type"] for m in history], ["video", "photo"])
        self.assertEqual([Path(m["media_path"]).read_bytes() for m in history], [b"video", b"photo"])

    async def test_one_file_in_both_shapes_and_plain_text(self):
        self.client.send_file.side_effect = [SimpleNamespace(id=1), SimpleNamespace(id=2)]
        result = await self.send(self.photo, "单图")
        self.assertEqual(result["message"]["media_type"], "photo")
        self.assertNotIn("messages", result)
        result = await self.send([self.video])
        self.assertEqual(result["messages"], [result["message"]])
        self.assertFalse(isinstance(self.client.send_file.await_args.args[1], list))
        self.client.send_message.return_value = SimpleNamespace(id=3)
        self.assertEqual((await self.send(None, "纯文字"))["message"]["text"], "纯文字")

    async def test_plain_video_and_text_bypass_default_markdown_without_breaking_html(self):
        literal = "**原话** 和 __下划线__ 及 <b>符号</b>"
        self.client.send_message.side_effect = [SimpleNamespace(id=71), SimpleNamespace(id=73)]
        self.client.send_file.return_value = SimpleNamespace(id=72)
        await self.send(None, literal)
        self.assertEqual(self.client.send_message.await_args.args[1], literal)
        self.assertIsNone(self.client.send_message.await_args.kwargs["parse_mode"])
        await self.send(self.video, literal)
        self.assertEqual(self.client.send_file.await_args.kwargs["caption"], literal)
        self.assertIsNone(self.client.send_file.await_args.kwargs["parse_mode"])
        await self.send(None, "<b>保留加粗</b>", fmt="html")
        self.assertEqual(self.client.send_message.await_args.args[1], "保留加粗")
        self.assertIsInstance(self.client.send_message.await_args.kwargs["formatting_entities"][0], types.MessageEntityBold)

    async def test_mixed_files_preserve_order_and_only_caption_the_first_album(self):
        pdf = store_phrase_file(self.account, b"pdf", "说明.pdf", "application/pdf")
        audio = store_phrase_file(self.account, b"audio", "录音.mp3", "audio/mpeg")
        receipts = [SimpleNamespace(id=i) for i in range(1, 7)]
        self.client.send_file.side_effect = [receipts[:2], receipts[2], receipts[3], receipts[4:]]
        attachments = [self.photo, self.video, pdf, audio, self.video, self.photo]
        response = await self.send(attachments, "<b>介绍</b>", "html")
        calls = self.client.send_file.await_args_list
        self.assertEqual([call.kwargs["caption"] for call in calls], ["介绍", "", "", ""])
        self.assertTrue(all(call.kwargs["formatting_entities"] is None for call in calls[1:]))
        self.assertEqual([call.args[1].name for call in calls[1:3]], ["说明.pdf", "录音.mp3"])
        self.assertEqual([f.name for f in calls[-1].args[1]], ["视频.mp4", "图片.jpg"])
        self.assertEqual([m["media_name"] for m in response["messages"]], [a["name"] for a in attachments])
        self.assertEqual([m["text"] for m in self.history()], ["介绍"] + ["[媒体消息]"] * 5)

    async def test_failure_after_album_keeps_receipts_and_stops_without_retry(self):
        pdf = store_phrase_file(self.account, b"pdf", "说明.pdf", "application/pdf")
        self.client.send_file.side_effect = [
            [SimpleNamespace(id=10), SimpleNamespace(id=11)], TimeoutError("network failure"),
        ]
        with self.assertRaises(HTTPException) as caught:
            await self.send([self.photo, self.video, pdf, self.photo], "介绍")
        self.assertIn("核对会话", caught.exception.detail)
        self.assertEqual(self.client.send_file.await_count, 2)
        self.assertEqual(self.client.send_file.await_args.args[1].name, "说明.pdf")
        self.assertEqual([m["telegram_message_id"] for m in self.history()], [10, 11])

    async def test_uncertain_receipts_do_not_resend_or_report_success(self):
        self.client.send_file.return_value = [SimpleNamespace(id=10), None]
        with self.assertRaises(HTTPException) as caught:
            await self.send([self.photo, self.video])
        self.assertIn("核对会话", caught.exception.detail)
        self.assertEqual([m["telegram_message_id"] for m in self.history()], [10])
        self.client.send_file.assert_awaited_once()
        self.client.send_file.reset_mock()
        self.client.send_file.side_effect = TimeoutError("network failure")
        with self.assertRaises(HTTPException) as caught:
            await self.send([self.photo, self.video])
        self.assertIn("核对会话", caught.exception.detail)
        self.client.send_file.assert_awaited_once()
        self.assertTrue(all(f.closed for f in self.client.send_file.await_args.args[1]))
