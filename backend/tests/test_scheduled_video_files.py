import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bot import scheduled_video as video


class ScheduledVideoFileTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())) / "media"
        self.enterContext(patch.object(video, "ROOT", root))

    def test_rejects_bad_extension_fake_video_and_excess_bytes(self):
        for name, data in [("a.exe", b"file"), ("a.mp4", b""), ("a.mp4", b"0000ftypmp42bad")]:
            with self.subTest(name=name, data=data), self.assertRaises(ValueError):
                video.store_video(1, io.BytesIO(data), name)
        with patch.object(video, "CLOUD_LIMIT", 16), self.assertRaisesRegex(ValueError, "50 MB"):
            video.store_video(1, io.BytesIO(b"x" * 17), "large.mp4")
        self.assertEqual(list(video.ROOT.rglob("*.mp4")), [])

    def test_only_server_keys_in_same_owner_directory(self):
        with patch.object(video, "_check_mp4"):
            meta = video.store_video(1, io.BytesIO(b"clip"), "../test\\movie.MP4")
        path = video.video_path(1, meta)
        self.assertEqual(meta["name"], "movie.mp4")
        self.assertEqual(path.parent, video.ROOT / "1")
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        with self.assertRaises(ValueError):
            video.video_path(2, meta)
        with self.assertRaises(ValueError):
            video.video_path(2, dict(meta, key="../1/" + meta["key"]))
        with self.assertRaises(ValueError):
            video.video_path(1, dict(meta, size=5))
        other = video.ROOT / "2"
        other.symlink_to(path.parent, target_is_directory=True)
        with self.assertRaises(ValueError):
            video.remove_video(2, meta)
        self.assertTrue(path.is_file())
        video.remove_video(1, meta)
        self.assertFalse(path.exists())
