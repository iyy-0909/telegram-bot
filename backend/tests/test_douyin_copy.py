import asyncio
import base64
import io
import json
import unittest
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException, Response
from PIL import Image
from yarl import URL

from api import douyin_copy as api
from api import server
from auth.tenant import tenant_scope
from bot import douyin_video as dy


def jpeg():
    buf = io.BytesIO()
    Image.new("RGB", (200, 400)).save(buf, "JPEG")
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


class SourceTests(unittest.IsolatedAsyncioTestCase):
    def test_extract_one(self):
        self.assertEqual(dy.share_url("分享内容 https://v.douyin.com/demo9/?foo=123 复制"),
                         "https://v.douyin.com/demo9/")
        self.assertEqual(dy.share_url("https://www.douyin.com/video/1234567890123?track=1"),
                         "https://www.iesdouyin.com/share/video/1234567890123/")
        for text in ["无链接", "https://v.douyin.com.invalid/demo9/",
                     "https://v.douyin.com/demo9/ https://v.douyin.com/demo2/"]:
            with self.assertRaises(dy.VideoUnavailable):
                dy.share_url(text)

    def test_check_every_destination(self):
        for url in ["https://127.0.0.1/", "https://v.douyin.com.other.org/demo9/",
                    "https://v.douyin.com@host.invalid/demo9/", "http://v.douyin.com/demo9/",
                    "https://v.douyin.com:3001/demo9/", "https://aweme.snssdk.com/private"]:
            for media in (True, False):
                with self.assertRaises(dy.VideoUnavailable):
                    dy.checked_url(url, media=media)

    async def test_resolved_addresses(self):
        with patch("aiohttp.ThreadedResolver.resolve", new=AsyncMock(return_value=[{"host": "10.2.1.1"}])):
            with self.assertRaises(dy.VideoUnavailable):
                await dy.PublicResolver().resolve("v.douyin.com")

    def test_linked_item_only(self):
        url = URL("https://www.iesdouyin.com/share/video/1234567890123/")
        video = "https://aweme.snssdk.com/aweme/v1/playwm/?test=1"
        entry = {"aweme_id": "1234567890123", "video": {"play_addr": {"url_list": [video]}}}
        page = "window._ROUTER_DATA = " + json.dumps({"loaderData": {
            "layout": None, "page": {"videoInfoRes": {"item_list": [{"aweme_id": "99"}, entry]}}
        }}) + "</script>"
        self.assertEqual(dy.playback_url(page, url), video)
        with self.assertRaises(dy.VideoUnavailable):
            dy.playback_url(page, url.with_path("/share/video/1234567890124/"))

    async def test_stream_limits(self):
        class Body:
            async def iter_chunked(self, size):
                yield b"1234ftyp"
                yield b"XXXXX"

        class Result:
            content = Body()
            content_length = None
            content_type = "video/mp4"
            status = 200

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                pass

        class Client:
            def get(self, url, allow_redirects):
                self.asserted = not allow_redirects
                return Result()

        client = Client()
        with patch.object(dy, "MAX_VIDEO", 12), self.assertRaises(dy.VideoUnavailable):
            await dy._read(client, "https://cdn.douyinvod.com/file", media=True)
        self.assertTrue(client.asserted)


class CaptionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(tenant_scope(91))
        self.get_config = self.enterContext(patch.object(api, "get_ai_provider_config",
            return_value={"api_key": "offline-test", "model": "deepseek-v4-pro"}))
        self.call = self.enterContext(patch.object(api.grok_rewriter, "_request_completion",
            new=AsyncMock(return_value=(" 频道文案 ", None))))
        self.enterContext(patch.object(api, "_limits", api.SlidingWindowRateLimiter()))

    def test_require_permissions(self):
        for path in ("/api/ai/douyin/source", "/api/ai/douyin/caption"):
            self.assertEqual(server.request_required_features("POST", path), {"ai_settings"})
            self.assertTrue(server.is_content_processing_api(path))

    async def test_only_send_sheets(self):
        sheet = jpeg()
        response = Response()
        result = await api.caption(api.Caption(sheets=[sheet], transcript="仅有人声", notes="补充事实"), response)
        self.assertEqual(result, {"text": "频道文案"})
        self.get_config.assert_called_once_with("deepseek", owner_user_id=91)
        payload = self.call.await_args.args[2]
        self.assertEqual(payload["model"], "deepseek-flash")
        self.assertIn("仅有人声", payload["messages"][1]["content"][0]["text"])
        self.assertIn("补充事实", payload["messages"][1]["content"][0]["text"])
        self.assertEqual(payload["messages"][1]["content"][1]["image_url"]["url"], sheet)
        self.assertEqual(response.headers["cache-control"], "no-store")

    async def test_no_access_no_requests(self):
        with patch.object(api, "fetch_video", new=AsyncMock()) as fetch:
            for owner in (None, 9):
                with tenant_scope(owner), self.assertRaises(HTTPException):
                    self.get_config.return_value = {}
                    await api.source(api.Source(share="link"))
            fetch.assert_not_called()
        self.call.assert_not_called()

    async def test_invalid_image_never_sent(self):
        for data in ["https://example.org/img", "data:image/jpeg;base64,YWJj", "a" * 920001]:
            with self.assertRaises(HTTPException):
                await api.caption(api.Caption(sheets=[data]), Response())
        self.call.assert_not_called()

    async def test_no_fabricated_or_leaked_fallback(self):
        for result in [("", "HTTP 401"), ("[[SKIP]]", None), ("https://v.douyin.com/test/", None)]:
            self.call.return_value = result
            with self.assertRaises(HTTPException):
                await api.caption(api.Caption(sheets=[jpeg()]), Response())

    async def test_timeout(self):
        self.call.side_effect = asyncio.TimeoutError()
        with self.assertRaises(HTTPException) as err:
            await api.caption(api.Caption(sheets=[jpeg()]), Response())
        self.assertEqual(err.exception.status_code, 504)

    async def test_speech_and_no_speech(self):
        from fastapi import UploadFile
        for answer in ("这是无字幕口播", ""):
            with patch.object(api.douyin_speech, "transcribe", return_value=answer):
                result = await api.speech(UploadFile(io.BytesIO(bytes(16000))), Response())
                self.assertEqual(result["text"], answer)
        self.call.assert_not_called()

    async def test_silent_audio_requires_no_model(self):
        self.assertEqual(api.douyin_speech.transcribe(bytes(16000)), "")

    async def test_oversize_audio(self):
        from fastapi import UploadFile
        with self.assertRaises(HTTPException):
            await api.speech(UploadFile(io.BytesIO(bytes(api.douyin_speech.MAX_AUDIO + 2))), Response())

    async def test_busy_transcription(self):
        from fastapi import UploadFile
        with patch.object(api.douyin_speech, "transcribe", side_effect=BlockingIOError):
            with self.assertRaises(HTTPException) as err:
                await api.speech(UploadFile(io.BytesIO(bytes(16000))), Response())
            self.assertEqual(err.exception.status_code, 429)
