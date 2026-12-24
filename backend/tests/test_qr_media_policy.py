import unittest
from copy import deepcopy
from pathlib import Path

from bot.media_policy import filter_media


def filter_qr_media(prepared, enabled=True, qr_files=None):
    if qr_files is not None:
        prepared = {**prepared, "_qr_code_files": qr_files}
    return filter_media(prepared, qr_enabled=enabled)


class QrMediaPolicyTests(unittest.TestCase):
    def prepared(self, files):
        return {"ok": True, "type": "album" if len(files) > 1 else "single",
                "files": files, "text": "原始说明", "entities": [{"type": "bold"}],
                "message_ids": [11, 12, 13], "temp_dir": "downloads/batch"}

    def test_mixed_photo_video_removes_qr_only_and_keeps_order_caption(self):
        source = self.prepared(["cover.jpg", "qr.png", "clip.mp4", "detail.jpg"])
        original = deepcopy(source)
        result = filter_qr_media(source, qr_files=["qr.png"])
        self.assertFalse(result["_media_filter_blocked"])
        self.assertEqual(result["files"], ["cover.jpg", "clip.mp4", "detail.jpg"])
        self.assertEqual(result["type"], "album")
        for key in ("text", "entities", "message_ids", "temp_dir"):
            self.assertEqual(result[key], source[key])
        self.assertEqual(source, original)

    def test_three_media_can_become_one_video(self):
        result = filter_qr_media(self.prepared(["qr1.png", "clip.mp4", "qr2.jpg"]),
                                 qr_files=["qr1.png", "qr2.jpg"])
        self.assertEqual(result["files"], ["clip.mp4"])
        self.assertEqual(result["type"], "single")
        self.assertFalse(result["_media_filter_blocked"])

    def test_all_qr_becomes_text_when_caption_present(self):
        for count in (1, 2, 3, 5):
            with self.subTest(count=count):
                files = [f"qr{i}.png" for i in range(count)]
                source = self.prepared(files)
                result = filter_qr_media(source, qr_files=files)
                self.assertFalse(result["_media_filter_blocked"])
                self.assertEqual(result["files"], [])
                self.assertEqual(result["type"], "text")
                self.assertEqual(result["text"], source["text"])
                self.assertEqual(result["entities"], source["entities"])

    def test_all_qr_without_caption_skips_empty_delivery(self):
        source = self.prepared(["qr.png", "qr2.jpg"])
        for caption in (None, "", "   \n"):
            result = filter_qr_media({**source, "text": caption}, qr_files=source["files"])
            self.assertTrue(result["_media_filter_blocked"])
            self.assertIn("没有剩余内容", result["_media_filter_message"])

    def test_two_media_keep_non_qr_video(self):
        result = filter_qr_media(self.prepared(["qr.png", "clip.mp4"]), qr_files=["qr.png"])
        self.assertFalse(result["_media_filter_blocked"])
        self.assertEqual(result["files"], ["clip.mp4"])
        self.assertEqual(result["type"], "single")

    def test_documents_and_audio_are_retained(self):
        result = filter_qr_media(self.prepared(["qr.png", "clip.mp4", "a.pdf", "b.mp3"]),
                                 qr_files=["qr.png"])
        self.assertFalse(result["_media_filter_blocked"])
        self.assertEqual(result["files"], ["clip.mp4", "a.pdf", "b.mp3"])

    def test_disabled_filter_restores_source_for_other_tasks_and_runtime_changes(self):
        source = self.prepared(["a.jpg", "qr.png", "v.mp4"])
        enabled = filter_qr_media(source, qr_files=["qr.png"])
        disabled = filter_qr_media(enabled, enabled=False)
        self.assertEqual(disabled["files"], source["files"])
        self.assertEqual(disabled["type"], "album")
        self.assertFalse(disabled["_media_filter_blocked"])
        self.assertEqual(disabled["_media_removed_files"], [])
        self.assertEqual(filter_qr_media(disabled)["files"], enabled["files"])
        disabled["files"].clear()
        self.assertEqual(len(source["files"]), 3)

    def test_no_qr_and_text_messages_keep_their_type_and_files(self):
        for files in ([], ["cover.jpg"], ["a.jpg", "b.mp4"]):
            with self.subTest(files=files):
                source = self.prepared(files)
                result = filter_qr_media(source, qr_files=[])
                self.assertFalse(result["_media_filter_blocked"])
                self.assertEqual(result["files"], files)
                self.assertEqual(result["type"], source["type"])

    def test_disabled_unscanned_media_does_not_create_an_empty_scan_cache(self):
        source = self.prepared(["qr.png", "a.jpg", "v.mp4"])
        disabled = filter_qr_media(source, enabled=False)
        self.assertNotIn("_qr_code_files", disabled)
        enabled = filter_qr_media(disabled, qr_files=["qr.png"])
        self.assertEqual(enabled["files"], ["a.jpg", "v.mp4"])

    def test_scanner_string_paths_match_path_objects_and_ignore_non_images(self):
        source = self.prepared([Path("qr.png"), Path("a.jpg"), Path("v.mp4")])
        result = filter_qr_media(source, qr_files=["qr.png", "v.mp4", "missing.jpg"])
        self.assertEqual(result["files"], [Path("a.jpg"), Path("v.mp4")])
        self.assertEqual(result["_media_removed_files"], [Path("qr.png")])


if __name__ == "__main__":
    unittest.main()
