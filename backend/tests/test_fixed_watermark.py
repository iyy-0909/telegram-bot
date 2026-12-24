"""No Telegram calls. Use a known clean reference and independent overlay."""
from unittest import TestCase, IsolatedAsyncioTestCase
from unittest.mock import patch

import cv2
import numpy as np

from bot.watermark_config import WatermarkSettings
from bot.watermark_text import plan_text
from bot.watermark_fixed import restore_frames, coverage


def fixture():
    clear, watermarked = [], []
    for n in range(11):
        image = np.full((180, 320, 3), 34 + n*16, np.uint8)
        cv2.line(image, (n*21, 16), (n*21+16, 176), (151, 24, 211), 4)
        text = image.copy()
        cv2.putText(text, 'Text Demo', (76, 96), cv2.FONT_HERSHEY_SIMPLEX, .87,
                    (255, 255, 255), 2, cv2.LINE_AA)
        clear.append(image)
        watermarked.append(cv2.addWeighted(image, .72, text, .28, 0))
    return clear, watermarked


def config(**changes):
    return WatermarkSettings(enabled=True, method="fixed", mode="manual",
                             regions=[dict(x=.2, y=.35, w=.55, h=.26)], **changes)


class StationaryTests(TestCase):
    def test_quality_background_and_timestamps(self):
        original, frames = fixture()
        marks, regions = plan_text(frames, config())
        self.assertEqual(len(regions), 1)
        data = [x.copy() for x in frames]
        output = list(restore_frames(enumerate(data), marks))
        self.assertEqual([i for i, _ in output], list(range(len(data))))
        self.assertIn("11/11", coverage(marks))
        for n, result in output:
            self.assertTrue(np.array_equal(result[:63], frames[n][:63]))
            self.assertLess(cv2.norm(result, original[n], cv2.NORM_L1),
                            cv2.norm(frames[n], original[n], cv2.NORM_L1) * .65)

    def test_one_weak_frame_and_cut(self):
        original, frames = fixture()
        marks, _ = plan_text(frames, config())
        mark, = marks
        thumb = np.zeros((12, 32, 3), np.uint8)
        strong = (1., thumb)
        weak = (.08, thumb)
        image = frames[4].copy()
        mark.restore(image, strong, weak, strong)
        self.assertEqual((mark.bridged, mark.hits), (1, 1))
        mark.restore(image, strong, weak, (1., thumb+80))
        mark.restore(image, strong, weak, None)
        self.assertEqual(mark.hits, 1)
        blank = original[0].copy()
        list(restore_frames([(0, blank)], marks))
        np.testing.assert_array_equal(blank, original[0])

    def test_dont_process_static_or_unmatched(self):
        _, marked = fixture()
        self.assertEqual(plan_text([marked[0]]*9, config()), ([], []))
        with patch("bot.watermark_text._lines", return_value=[]), patch("bot.watermark_text._enhanced_rows", return_value=[]):
            self.assertEqual(plan_text(marked, config(target_text="different")), ([], []))

    def test_resize_and_auto_location(self):
        from bot.watermark_text import Box
        _, frames = fixture()
        settings = WatermarkSettings(enabled=True, mode="auto", method="fixed")
        box = Box(64, 63, 176, 47)
        with patch("bot.watermark_text._candidates", return_value=[(None, box, box)]*2):
            marks, regions = plan_text(frames, settings, (640, 360))
        self.assertEqual(len(regions), 1)
        self.assertEqual(marks[0].box.w, box.w*2)
        frame = cv2.resize(frames[5], (640, 360))
        self.assertEqual(len(list(restore_frames([(0, frame)], marks))), 1)
        self.assertEqual(marks[0].hits, 1)




class StationaryPreview(IsolatedAsyncioTestCase):
    async def test_preview_uses_the_correct_number_of_frames(self):
        import base64
        from fastapi import HTTPException
        from api.watermark_preview import PreviewRequest, preview_video_watermark

        def jpeg(frame):
            return "data:image/jpeg;base64," + base64.b64encode(cv2.imencode(".jpg", frame)[1]).decode()

        _, frames = fixture()
        args = dict(settings=config(), frames=[jpeg(frames[5])])
        with self.assertRaises(HTTPException):
            await preview_video_watermark(PreviewRequest(**args))
        response = await preview_video_watermark(PreviewRequest(
            **args, reference_frames=[jpeg(f) for f in frames[:9]], neighbor_frame=jpeg(frames[4])))
        self.assertEqual(len(response["regions"]), 1)
        self.assertTrue(response["image"].startswith("data:image/png"))
