"""Offline watermark tests. No Telegram, live media or production database."""
import asyncio
import base64
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import cv2
import numpy as np
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import create_engine

import init_db
from api.watermark_preview import PreviewRequest, preview_video_watermark
from bot import media_policy, video_policy
from bot.runtime_queue import runtime_queue_state
from bot.sender import cleanup_prepared
from bot.watermark_config import WatermarkSettings
from bot.watermark_detection import detect_regions
from bot.watermark_video import VideoError, probe, run_tool, sample, transform


BOX = dict(x=0.75, y=0.04, w=0.20, h=0.10)


def png(frame):
    return "data:image/png;base64," + base64.b64encode(cv2.imencode(".png", frame)[1]).decode()


def frames(mark="fixed"):
    for i in range(9):
        frame = np.full((360, 640, 3), (24 + i*22, 74, 50 + i*20), np.uint8)
        if mark:
            xy = {"fixed": (491, 40), "caption": (255, 340), "moving": (42*i + 10, 40)}[mark]
            for color, thickness in [(10, 5), (255, 2)]:
                cv2.putText(frame, "DEMO TV", xy, cv2.FONT_HERSHEY_DUPLEX, .78,
                            (color,)*3, thickness, cv2.LINE_AA)
        yield frame


class VideoConfigTests(unittest.TestCase):
    def test_invalid_options(self):
        self.assertFalse(WatermarkSettings().enabled)
        for options in [dict(regions=[]), dict(method="replace"), dict(regions=[BOX]*6),
                        dict(regions=[dict(BOX, x=.98)]), dict(regions=[dict(BOX, h=.001)]),
                        dict(method="crop", regions=[dict(BOX, x=.4, y=.5)]),
                        dict(replacement="https://example.invalid"), dict(method="custom")]:
            with self.subTest(fields=options), self.assertRaises(ValidationError):
                WatermarkSettings(**dict({"enabled": True, "mode": "manual", "regions": [BOX]}, **options))

    def test_fixed_corner_only(self):
        for mark in ("caption", "moving", None):
            self.assertEqual(detect_regions(list(frames(mark))), [])
        self.assertEqual(detect_regions([next(frames())]*9), [])
        hit, = detect_regions(list(frames()))
        self.assertLess(hit.x, .77)
        self.assertGreater(hit.x + hit.w, .92)
        self.assertLess(hit.y, .07)
        self.assertGreater(hit.y + hit.h, .11)

    def test_migrate_legacy_tasks_twice_backup_and_retain_video_settings(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "legacy.db"
            engine = create_engine(f"sqlite:///{path.as_posix()}")
            tables = ("clone_tasks", "listener_tasks")
            try:
                with engine.begin() as conn:
                    for table in tables:
                        conn.exec_driver_sql(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY, "
                                             "owner_user_id INTEGER NOT NULL, name TEXT, filter_chat_screenshot BOOLEAN)")
                        conn.exec_driver_sql(f"INSERT INTO {table} VALUES (7, 5, 'existing', 1)")
                with patch.object(init_db, "engine", engine), patch.object(init_db, "ensure_defaults"):
                    init_db.init_db()
                    settings = WatermarkSettings(enabled=True, mode="manual", regions=[BOX]).model_dump_json()
                    with engine.begin() as conn:
                        for table in tables:
                            row = conn.exec_driver_sql(f"SELECT filter_chat_screenshot, video_watermark FROM {table}").one()
                            self.assertEqual(row, (1, None))
                            conn.exec_driver_sql(f"UPDATE {table} SET video_watermark = ?", (settings,))
                    init_db.init_db()
                backup, = path.parent.glob("legacy.db.bak_init_db_*")
                original = sqlite3.connect(backup)
                try:
                    self.assertEqual(original.execute("PRAGMA quick_check").fetchone(), ("ok",))
                    with engine.connect() as conn:
                        for table in tables:
                            self.assertNotIn("video_watermark", {row[1] for row in original.execute(f"PRAGMA table_info({table})")})
                            self.assertEqual(original.execute(
                                f"SELECT id, owner_user_id, name, filter_chat_screenshot FROM {table}"
                            ).fetchone(), (7, 5, "existing", 1))
                            row = conn.exec_driver_sql(f"SELECT owner_user_id, name, video_watermark FROM {table}").one()
                            self.assertEqual(row, (5, "existing", settings))
                finally:
                    original.close()
            finally:
                engine.dispose()


class WorkerProgressTests(unittest.IsolatedAsyncioTestCase):
    async def test_frames_renew_the_idle_limit_until_completion(self):
        from bot import watermark_video
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            next_frame = asyncio.Event()
            updates = []

            async def busy(*args, **kwargs):
                for i in (1, 25, 49):
                    (root / "frames").write_text(str(i))
                    await next_frame.wait()
                    next_frame.clear()
                (root / "count").write_text("1")

            def progress(message):
                updates.append(message)
                next_frame.set()

            with patch.object(watermark_video, "run_tool", side_effect=busy):
                await asyncio.wait_for(watermark_video._run_text_worker(
                    [], root, progress, stall=1, interval=.005), 3)
            self.assertEqual(len(updates), 3)
            self.assertIn("49 帧", updates[-1])

    async def test_stalled_worker_stopped_and_reported_by_stage(self):
        from bot import watermark_video
        for frame, expected in ((0, "首批画面"), (25, "已处理 25 帧")):
            with tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                stopped = asyncio.Event()

                async def stuck(*args, **kwargs):
                    if frame:
                        (root / "frames").write_text(str(frame))
                    try:
                        await asyncio.Event().wait()
                    finally:
                        stopped.set()

                with patch.object(watermark_video, "run_tool", side_effect=stuck):
                    with self.assertRaisesRegex(VideoError, expected):
                        await watermark_video._run_text_worker(
                            [], root, lambda msg: None, stall=.05, interval=.01)
                self.assertTrue(stopped.is_set())

    async def test_expired_video_budget_releases_queue_and_respects_policy(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "source.mp4"
            source.write_bytes(b"demo")
            task = SimpleNamespace(owner_user_id=1, scheduled_id=5, filter_qr_code=False)
            waiting = set(runtime_queue_state.waiting)
            for failure in ("skip", "original"):
                task.video_watermark = {"enabled": True, "method": "text", "failure": failure}
                task.video_deadline = asyncio.get_running_loop().time() - 1
                prepared = {"files": [str(source)], "text": "caption"}
                with patch.object(video_policy, "_worker", asyncio.Semaphore(1)), \
                        patch.object(video_policy, "transform") as process:
                    await media_policy.scan_task_media(prepared, task)
                    process.assert_not_awaited()
                view = media_policy.filter_task_media(prepared, task)
                self.assertEqual(view["files"], [] if failure == "skip" else [str(source)])
                self.assertIn("超时", view["_media_filter_message"])
                self.assertEqual(set(runtime_queue_state.waiting), waiting)

    async def test_deadline_identifies_queue_or_active_frame_and_releases_slot(self):
        async def blocked(path, output, settings, progress):
            progress("正在修复文字水印，已处理 97 帧")
            await asyncio.Event().wait()

        task = SimpleNamespace(owner_user_id=1, scheduled_id=5, filter_qr_code=False,
                               video_watermark={"enabled": True, "method": "text", "failure": "skip"})
        for slots, expected in ((0, "等待视频处理"), (1, "已处理 97 帧")):
            prepared = {"files": ["demo.mp4"], "text": "caption"}
            worker = asyncio.Semaphore(slots)
            with patch.object(video_policy, "_worker", worker), patch.object(video_policy, "transform", blocked):
                task.video_deadline = asyncio.get_running_loop().time() + .05
                await asyncio.wait_for(media_policy.scan_task_media(prepared, task), 2)
            view = media_policy.filter_task_media(prepared, task)
            self.assertIn(expected, view["_media_filter_message"])
            self.assertIn("为发送预留时间", view["_media_filter_message"])
            self.assertEqual(worker.locked(), slots == 0)
            self.assertEqual(view["files"], [])


class VideoPolicyTests(unittest.IsolatedAsyncioTestCase):
    async def test_failures_cleanup_cancel_and_isolation(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "source.mp4"
            source.write_bytes(b"source")
            prepared = {"files": [str(source)], "text": "", "temp_dir": None}
            task = SimpleNamespace(owner_user_id=1, filter_qr_code=False, video_watermark={"enabled": True})
            waiting = set(runtime_queue_state.waiting)
            async def process(path, output, cfg, progress):
                output.write_bytes(b"partial")
                progress("处理视频")
                raise asyncio.CancelledError
            with patch.object(video_policy, "transform", side_effect=process):
                with self.assertRaises(asyncio.CancelledError):
                    await media_policy.scan_task_media(prepared, task)
            self.assertEqual(list(Path(folder).iterdir()), [source])
            self.assertEqual(set(runtime_queue_state.waiting), waiting)
            with patch.object(video_policy, "transform", side_effect=VideoError("超时")) as worker:
                self.assertTrue(await media_policy.scan_task_media(prepared, task))
                self.assertFalse(await media_policy.scan_task_media(prepared, task))
                self.assertTrue(media_policy.filter_task_media(prepared, task)["_media_filter_blocked"])
                task.owner_user_id = 2
                self.assertTrue(await media_policy.scan_task_media(prepared, task))
                task.video_watermark["enabled"] = False
                self.assertFalse(await media_policy.scan_task_media(prepared, task))
                self.assertEqual(worker.await_count, 2)
                self.assertEqual(media_policy.filter_task_media(prepared, task)["files"], [str(source)])
                self.assertEqual(source.read_bytes(), b"source")

    async def test_preview_rejects_invalid_input_and_no_match(self):
        cfg = WatermarkSettings(enabled=True)
        static = png(next(frames()))
        for data in [[static], ["bad"]*5, ["a"*110000]*9]:
            with self.assertRaises(HTTPException):
                await preview_video_watermark(PreviewRequest(settings=cfg, frames=data))
        out = await preview_video_watermark(PreviewRequest(settings=cfg, frames=[static]*5))
        self.assertFalse(out["regions"])
        self.assertFalse(out["image"])


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "requires local FFmpeg")
class VideoCodecTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.source = self.root / "source.mp4"
        for i, frame in enumerate(frames()):
            cv2.imwrite(str(self.root / f"{i}.png"), frame)
        await run_tool(["ffmpeg", "-loglevel", "error", "-threads", "1", "-framerate", "3",
                        "-i", str(self.root / "%d.png"), "-f", "lavfi", "-i", "sine=duration=3",
                        "-c:v", "libx264", "-threads", "1", "-pix_fmt", "yuv420p",
                        "-c:a", "aac", str(self.source)], 20)

    async def test_auto_repair_changes_mark_preserves_duration_audio_and_cleans_up(self):
        meta = await probe(self.source)
        self.assertEqual(meta, (640, 360, 3, ["aac"]))
        source = await sample(self.source, *meta[:3])
        prepared = {"files": [str(self.source)], "text": ""}
        task = SimpleNamespace(video_watermark={"enabled": True}, filter_qr_code=False)
        await media_policy.scan_task_media(prepared, task)
        result = media_policy.filter_task_media(prepared, task)
        self.assertIn("已处理 1 处", result["_media_filter_message"])
        output = Path(result["files"][0])
        self.assertEqual(await probe(output), meta)
        after = await sample(output, *meta[:3])
        self.assertLess(after[0, 20:42, 493:591].std(), source[0, 20:42, 493:591].std() * .5)
        self.assertTrue(self.source.exists())
        cleanup_prepared(prepared)
        self.assertFalse(output.exists())

    async def test_rotate_and_silent_tracks(self):
        source = self.root / "portrait.mp4"
        # Recent FFmpeg versions require the input display matrix option. Older
        # versions support writing the rotate tag on the remuxed output only.
        options = await run_tool(["ffmpeg", "-hide_banner", "-h", "full"], 15)
        matrix = b"-display_rotation" in options
        await run_tool(["ffmpeg", "-v", "error", *(["-display_rotation:v:0", "90"] if matrix else []),
                        "-i", str(self.source), "-an", "-c:v", "copy",
                        *([] if matrix else ["-metadata:s:v:0", "rotate=90"]), str(source)], 15)
        self.assertEqual(await probe(source), (360, 640, 3, []))
        settings = WatermarkSettings(enabled=True, mode="manual", regions=[BOX])
        output = self.root / "rotated.mp4"
        self.assertEqual(await transform(source, output, settings, lambda _: None), 1)
        self.assertEqual(await probe(output), (360, 640, 3, []))

    async def test_all_methods_multiple_boxes_and_preview(self):
        logo = png(np.full((32, 100, 3), (30, 120, 190), np.uint8))
        for method in ("repair", "blur", "crop", "replace"):
            settings = WatermarkSettings(enabled=True, mode="manual", method=method,
                                         replacement=logo, regions=[BOX, dict(BOX, x=0, y=0)])
            result = await preview_video_watermark(PreviewRequest(settings=settings, frames=[png(next(frames()))]))
            self.assertTrue(result["image"].startswith("data:image/png"))
            output = self.root / (method + ".mp4")
            self.assertEqual(await transform(self.source, output, settings, lambda _: None), 2)
            w, h, seconds, tracks = await probe(output)
            self.assertEqual((seconds, tracks), (3, ["aac"]))
            self.assertEqual((w, h), (640, 308) if method == "crop" else (640, 360))
