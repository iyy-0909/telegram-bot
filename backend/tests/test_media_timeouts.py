"""Offline transfer, video cost and progress checks."""
import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from api import watermark_source
from bot import bot_sender, sender, watermark_video
from bot.media_timeouts import MAX_RENDER, MIB, VideoTimeouts, download_seconds, upload_seconds
from bot.watermark_config import WatermarkSettings


class Timeouts(unittest.IsolatedAsyncioTestCase):
    def test_limits_follow_size_and_unknown_sizes_have_a_fallback(self):
        self.assertEqual([download_seconds(x) for x in (None, 0, 1, 10*MIB, 50*MIB, 999*MIB)],
                         [180, 180, 61, 100, 260, 4056])
        self.assertEqual([upload_seconds(x) for x in (0, 20*MIB, 50*MIB, 500*MIB)], [180, 220, 280, 1180])

    def test_video_cost_includes_duration_resolution_rate_method_and_selected_area(self):
        def cost(size=5, width=1280, height=720, duration=30, fps=30, method="text", area=.1):
            settings = WatermarkSettings(enabled=True, method=method, mode="manual",
                                         regions=[dict(x=0., y=0., w=0.5, h=area*2)])
            return VideoTimeouts.estimate(size*MIB, width, height, duration, fps, settings)

        small, large = cost(), cost(size=40)
        for stage in ("sample", "render", "stall", "mux"):
            self.assertLess(getattr(small, stage), getattr(large, stage))
        self.assertLess(cost(method="blur").render, cost(method="repair").render)
        self.assertLess(cost(method="repair").render, small.render)
        for more in (cost(width=1920, height=1080), cost(duration=90), cost(fps=60), cost(area=.3)):
            self.assertGreater(more.render, small.render)
        self.assertEqual(cost(duration=7200, fps=120).render, MAX_RENDER)

    async def test_preview_and_job_download_use_same_file_size(self):
        async def read(file):
            if isinstance(file, str):
                source = Path(file) / "local.mp4"
                source.write_bytes(b"test")
                return str(source)
            file.write(b"test")

        item = SimpleNamespace(id=5, document=SimpleNamespace(size=4, mime_type="video/mp4"),
                               download_media=AsyncMock(side_effect=read))
        with (tempfile.TemporaryDirectory() as folder,
              patch.object(watermark_source, "read_post", return_value=item),
              patch.object(asyncio, "wait_for", wraps=asyncio.wait_for) as wait):
            self.assertEqual(await watermark_source._download(1, "@sample", 5), (b"test", "video/mp4"))
            self.assertEqual(wait.await_args.args[1], download_seconds(4))
            self.assertTrue(await sender.download_media_with_timeout(item, folder))
            self.assertEqual(wait.await_args.kwargs["timeout"], download_seconds(4))

    def test_bot_upload_sums_album_sizes_without_affecting_plain_text(self):
        with (tempfile.TemporaryFile() as a, tempfile.TemporaryFile() as b,
              patch.object(bot_sender.requests, "Session") as session,
              patch("db.channel_activity.record_bot_content")):
            a.truncate(20*MIB)
            b.truncate(30*MIB)
            post = session.return_value.post
            post.return_value.json.return_value = {"ok": True}
            bot_sender.request_post("fake", "sendMediaGroup", files={"first": a, "second": b})
            self.assertEqual(post.call_args.kwargs["timeout"], upload_seconds(50*MIB))
            bot_sender.request_post("fake", "sendMessage")
            self.assertEqual(post.call_args.kwargs["timeout"], bot_sender.REQUEST_TIMEOUT)

    async def test_busy_worker_can_finish_after_estimate_but_has_a_hard_limit(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            extended = asyncio.Event()

            def progress(text):
                if "延长时限" in text:
                    extended.set()

            async def busy(args, timeout, **kwargs):
                self.assertAlmostEqual(timeout, .4)
                (root / "frames").write_text("25")
                await extended.wait()

            with patch.object(watermark_video, "run_tool", side_effect=busy):
                await asyncio.wait_for(watermark_video._run_text_worker(
                    [], root, progress, stall=1, limit=.2, interval=.01), 2)
            self.assertTrue(extended.is_set())
            with (patch.object(watermark_video, "run_tool", side_effect=busy),
                  self.assertRaisesRegex(watermark_video.VideoError, "超时")):
                extended.clear()
                await asyncio.wait_for(watermark_video._run_text_worker(
                    [], root, lambda text: None, stall=1, limit=.2, interval=.01), 2)
