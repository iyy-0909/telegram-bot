"""Offline layout and migration tests. All pixel data is synthetic."""
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np
from sqlalchemy import create_engine

import init_db
from bot import chat_screenshot_filter as detector


def conversation(*, dark=False, avatars=True, side=None, count=7, text=True, equal=False):
    canvas = np.full((100 + 72 * count, 420, 3), 18 if dark else 237, dtype=np.uint8)
    for i in range(count):
        right = bool(i % 2) if side is None else side
        w = 180 if equal else (105, 214, 156, 186)[i % 4]
        gap = 65 if avatars else 14
        x = 420 - gap - w if right else gap
        y = 52 + 72 * i
        if avatars:
            cx = 390 if right else 30
            cv2.circle(canvas, (cx, y+21), 20, (170, 95, 130), -1)
        fill = ((95, 70, 40) if right else (49, 49, 49)) if dark else (
            (105, 236, 149) if right else (255, 255, 255))
        cv2.rectangle(canvas, (x, y), (x + w, y + 42), fill, -1)
        if text:
            label = "Test message" if w > 146 else "Hello"
            cv2.putText(canvas, label, (x + 11, y + 28), cv2.FONT_HERSHEY_SIMPLEX,
                        0.60, (240,)*3 if dark else (16,)*3, 2, cv2.LINE_AA)
    return canvas


class ChatScreenshotTests(unittest.TestCase):
    def test_light_dark_group_cropped_and_scrolling_chat(self):
        for image in (conversation(), conversation(dark=True, avatars=False),
                      conversation(side=False), conversation(count=48),
                      conversation()[57:-80], conversation(count=2)):
            with self.subTest(shape=image.shape):
                self.assertTrue(detector.looks_like_chat(image))

    def test_low_evidence_images_kept(self):
        for image in (None, np.zeros((350, 200, 3), dtype=np.uint8),
                      conversation(text=False), conversation(count=1),
                      conversation(side=False, avatars=False), conversation(side=False, equal=True),
                      np.random.default_rng(7).integers(0, 256, (540, 390, 3), dtype=np.uint8)):
            self.assertFalse(detector.looks_like_chat(image))

    def test_decode_compression_unicode_and_unreadable_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "测试截图.JPG"
            ok, data = cv2.imencode(".jpg", conversation(), [cv2.IMWRITE_JPEG_QUALITY, 68])
            self.assertTrue(ok)
            path.write_bytes(data.tobytes())
            broken = path.with_name("invalid.png")
            broken.write_bytes(b"invalid")
            paths = [broken, path.with_suffix(".mp4"), path.with_suffix(".pdf"), path]
            self.assertEqual(detector.find_chat_screenshot_files(paths), [str(path)])

    def test_reader_exception_does_not_skip_the_rest_or_scan_video(self):
        with patch.object(detector, "default_image_reader", side_effect=[ValueError, conversation()]) as read:
            self.assertEqual(detector.find_chat_screenshot_files(["broken.jpg", "movie.mp4", "ok.webp"]),
                             ["ok.webp"])
        self.assertEqual(read.call_count, 2)


class ImageFilterUpgradeTests(unittest.TestCase):
    def test_old_clone_and_listener_keep_settings_and_get_one_verified_backup(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "legacy.db"
            engine = create_engine(f"sqlite:///{path.as_posix()}")
            tables = ("clone_tasks", "listener_tasks")
            try:
                with engine.begin() as conn:
                    for qr, table in enumerate(tables):
                        conn.exec_driver_sql(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY, "
                                             "owner_user_id INTEGER NOT NULL, name TEXT, filter_qr_code BOOLEAN)")
                        conn.exec_driver_sql(f"INSERT INTO {table} VALUES (1, 5, 'existing', ?)", (qr,))
                with patch.object(init_db, "engine", engine), patch.object(init_db, "ensure_defaults"):
                    init_db.init_db()
                    init_db.init_db()
                backup, = path.parent.glob("legacy.db.bak_init_db_*")
                original = sqlite3.connect(backup)
                try:
                    self.assertEqual(original.execute("PRAGMA quick_check").fetchone(), ("ok",))
                    with engine.connect() as conn:
                        for qr, table in enumerate(tables):
                            self.assertNotIn("filter_chat_screenshot", {
                                col[1] for col in original.execute(f"PRAGMA table_info({table})")
                            })
                            self.assertEqual(original.execute(
                                f"SELECT id, owner_user_id, name, filter_qr_code FROM {table}"
                            ).fetchone(), (1, 5, "existing", qr))
                            row = conn.exec_driver_sql(f"SELECT name, filter_qr_code, filter_chat_screenshot "
                                                       f"FROM {table}").one()
                            self.assertEqual(row, ("existing", qr, 0))
                finally:
                    original.close()
            finally:
                engine.dispose()
