"""Run without a Telegram account, credentials or any external transport."""
import asyncio
import json
import os
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

import requests
from api import watermark_source
from bot import bot_sender, local_api as api, sender, send_queue
from bot.media_timeouts import MIB, download_seconds, upload_seconds


class LargeTasks(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.downloads = self.root / "downloads"
        self.downloads.mkdir()
        self.enterContext(patch.object(api, "DOWNLOADS", self.downloads))
        self.enterContext(patch.object(api, "ROOT", self.root / "local"))
        self.enterContext(patch.dict(os.environ, TG_LOCAL_TASK_API="1"))
        self.enterContext(patch("db.channel_activity.record_bot_content"))
        session = self.enterContext(patch.object(requests, "Session")).return_value
        session.__enter__.return_value = session
        session.get.return_value.status_code = 404
        session.post.side_effect = self.post
        self.calls = []
        self.webhook = ""
        self.fail = None
        self.token = "123456:fixture"

    def post(self, url, **kwargs):
        method = url.split("/")[-1]
        self.calls.append(method)
        self.assertTrue(url.startswith(api.CLOUD if method in ("logOut", "getWebhookInfo") else api.LOCAL))
        self.assertFalse(kwargs["allow_redirects"])
        if self.fail == method:
            raise requests.Timeout("test")
        result = {"getWebhookInfo": {"url": self.webhook}, "logOut": True, "getMe": {"id": 123456}}.get(method, {"message_id": 1})
        if method.startswith("send") and method != "sendMessage":
            self.assertIsNone(kwargs["files"])
            data = kwargs["data"]
            paths = ([item["media"] for item in json.loads(data["media"])]
                     if method == "sendMediaGroup" else [data["video"]])
            for path in paths:
                self.assertTrue(path.startswith("file:///dispatch/"))
                actual = api.ROOT / "outbox" / path.removeprefix("file:///dispatch/")
                self.assertEqual(actual.stat().st_size, api.FILE_LIMIT)
                self.assertEqual(actual.stat().st_nlink, 2)
        return SimpleNamespace(status_code=200, json=lambda: {"ok": True, "result": result})

    def file(self, name="clip.mp4", size=api.FILE_LIMIT):
        path = self.downloads / name
        with path.open("wb") as out:
            out.truncate(size)
        path.chmod(0o644)
        return str(path)

    async def test_boundary_album_keep_route_and_cleanup(self):
        self.assertEqual(api.FILE_LIMIT, 2000*MIB)
        self.assertFalse(sender.is_media_too_large(api.FILE_LIMIT))
        self.assertTrue(sender.is_media_too_large(api.FILE_LIMIT+1))
        self.assertGreater(download_seconds(api.FILE_LIMIT), 8000)
        self.assertGreater(upload_seconds(api.FILE_LIMIT), 4000)
        self.assertEqual(api.endpoint(self.token), api.CLOUD)
        paths = [self.file(), self.file("clip2.mp4")]
        await bot_sender.bot_send_single_file(self.token, "@test", paths[0])
        await bot_sender.bot_send_album(self.token, "@test", paths)
        await bot_sender.bot_send_text(self.token, "@test", "text")
        self.assertEqual(self.calls, ["getWebhookInfo", "logOut", "getMe", "sendVideo", "sendMediaGroup", "sendMessage"])
        self.assertEqual(api.endpoint("223456:fixture"), api.CLOUD)
        self.assertFalse(list((api.ROOT / "outbox").iterdir()))

    async def test_webhook_and_oversize_fail_before_logout(self):
        self.webhook = "external"
        for size, msg in ((api.FILE_LIMIT+1, "2000"), (256*MIB, "Webhook")):
            with self.assertRaisesRegex(api.LocalApiError, msg):
                await bot_sender.bot_send_single_file(self.token, "@test", self.file(size=size))
        self.assertEqual(self.calls, ["getWebhookInfo"])
        self.assertFalse(list((api.ROOT / "outbox").iterdir()))

    async def test_untrusted_local_file_rejected_before_migration(self):
        for data in [{"document": "file:///outside"}, {"media": json.dumps([{"media": "file:///outside"}])}]:
            with self.assertRaises(api.LocalApiError):
                bot_sender.request_post(self.token, "sendDocument", data)
        self.assertFalse(self.calls)

    async def test_unverified_bot_stays_blocked(self):
        self.fail = "getMe"
        for _ in range(2):
            with self.assertRaises(api.LocalApiError):
                await bot_sender.bot_send_single_file(self.token, "@test", self.file())
        self.assertEqual(self.calls, ["getWebhookInfo", "logOut", "getMe"])

    async def test_lost_logout_response_does_not_trigger_second_logout(self):
        self.fail = "logOut"
        for _ in range(2):
            with self.assertRaises(api.LocalApiError):
                await bot_sender.bot_send_single_file(self.token, "@test", self.file())
        self.assertEqual(self.calls, ["getWebhookInfo", "logOut"])

    async def test_upload_timeout_is_not_retried(self):
        self.fail = "sendVideo"
        settings = {"global_send_delay": 0, "send_retry_count": 3, "send_retry_delay": 0}
        with patch.object(send_queue, "get_send_settings", return_value=settings):
            result = await send_queue.SendQueue().send(bot_sender.bot_send_single_file, self.token,
                                                        "@test", self.file(), owner_user_id=1)
        self.assertFalse(result)
        self.assertEqual(self.calls.count("sendVideo"), 1)
        self.assertFalse(list((api.ROOT / "outbox").iterdir()))

    async def test_large_source_streams_in_bounded_chunks_and_releases_slot(self):
        size = 12 * MIB
        def write(file):
            for _ in range(12):
                file.write(b"0" * MIB)
        item = SimpleNamespace(id=2, document=SimpleNamespace(mime_type="video/mp4", size=size),
                               download_media=AsyncMock(side_effect=write))
        with (patch.object(watermark_source, "read_post", return_value=item),
              patch.object(watermark_source, "_account_id", return_value=1),
              patch.object(watermark_source, "_slots", asyncio.Semaphore(1))):
            req = watermark_source.SourceVideoRequest(source_url="https://t.me/example/2")
            res = await watermark_source.download_source_video(req, AsyncMock())
            self.assertEqual(res.headers["content-length"], str(size))
            self.assertTrue(watermark_source._slots.locked())
            received = []
            async def send(message):
                received.append(len(message.get("body", b"")))
            await res({"type": "http", "asgi": {"spec_version": "2.4"}}, None, send)
            self.assertTrue(res.file.closed)
            self.assertFalse(watermark_source._slots.locked())
            self.assertEqual(sum(received), size)
            self.assertEqual(max(received), MIB)
