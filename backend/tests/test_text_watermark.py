"""Local fixtures exercise OCR, temporal restoration, clip encoding and media isolation."""
import base64
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

import cv2
from fastapi import HTTPException
import numpy as np
from pydantic import ValidationError

from api.watermark_preview import PreviewRequest, preview_video_watermark
from bot.watermark_config import WatermarkSettings
from bot.watermark_text import Box, _key, plan_text
from bot.watermark_video import probe, run_tool, sample, transform


def setting(**fields):
    return WatermarkSettings(enabled=True, method="text", **fields)


def sample_frames(moving=False):
    original, marked = [], []
    for i in range(9):
        image = np.full((360, 640, 3), (24 + i*22, 74, 50 + i*20), np.uint8)
        ink = image.copy()
        for color, thickness in [(10, 5), (255, 2)]:
            cv2.putText(ink, "DEMO TV", (10 + i*47 if moving else 491, 40),
                        cv2.FONT_HERSHEY_DUPLEX, .78, (color,)*3, thickness, cv2.LINE_AA)
        original.append(image)
        marked.append(cv2.addWeighted(image, .5, ink, .5, 0))
    return original, marked


def jpeg(frame):
    return "data:image/jpeg;base64," + base64.b64encode(cv2.imencode(".jpg", frame)[1]).decode()


def url_frames():
    original, marked = [], []
    for i in range(9):
        scene = np.full((180, 320, 3), (30 + i*22, 64 + i*12, 185 - i*18), np.uint8)
        cv2.line(scene, (0, 62+i*6), (318, 75+i*6), (235, 232, 226), 2)
        cv2.putText(scene, "SUBTITLE", (91, 165), 0, .65, (255,)*3, 2)
        ink = scene.copy()
        for thickness, color in [(4, (255,)*3), (1, (70, 15, 45))]:
            cv2.putText(ink, "https://t.me/demosite", (56, 97), 0, .57, color, thickness, cv2.LINE_AA)
        original.append(scene)
        marked.append(cv2.addWeighted(scene, .7, ink, .3, 0))
    return original, marked


class FixedUrlTests(unittest.TestCase):
    def test_fragmented_url_preserves_moving_highlights_subtitles_and_absent_frames(self):
        original, marked = url_frames()
        readings = [
            [("itpsa//aagdemosite", Box(49, 77, 218, 28))],
            [("demosite", Box(170, 77, 89, 28))],
            [("https://t.", Box(51, 77, 94, 28)), ("me/demosite", Box(148, 77, 118, 28))],
            [],
        ]
        for lines in readings:
            lines.append(("subtitle", Box(90, 145, 120, 25)))
        with patch("bot.watermark_text._lines", side_effect=readings):
            marks, _ = plan_text(marked, setting())
        mark, = marks
        self.assertTrue(mark.fixed_url)
        self.assertLessEqual(mark.box.x, 56)
        self.assertGreaterEqual(mark.box.x + mark.box.w, 250)
        mark.apply(original[3].copy())
        self.assertEqual(mark.hits, 0)
        before = after = 0
        for clean, frame in zip(original, marked):
            before += cv2.absdiff(clean, frame).sum()
            mark.apply(frame)
            after += cv2.absdiff(clean, frame).sum()
            np.testing.assert_array_equal(clean[130:], frame[130:])
        self.assertEqual(mark.hits, len(marked))
        self.assertLess(after, .6 * before)

    def test_enhanced_pass_joins_suffix_and_rejects_wrong_target(self):
        _, frames = url_frames()
        readings = [[("demosite", Box(172, 78, 88, 26))]] * 4
        for keyword in ("https://t.me/demosite", "https://t.me/othersite"):
            enhanced = [("ttps://.ydem0site", Box(50, 20, 218, 28))]
            with patch("bot.watermark_text._lines", side_effect=[*readings, enhanced]):
                marks, _ = plan_text(frames, setting(target_text=keyword))
            self.assertEqual(len(marks), int(keyword.endswith("demosite")))

    def test_damaged_url_scheme_still_requires_an_exact_handle(self):
        from bot.watermark_text import _matches_url
        terms = ["https://t.me/demosite"]
        self.assertTrue(_matches_url(terms, ["htips://t.me/demosite"]))
        self.assertTrue(_matches_url(terms, ["ttps://t.me/demosite"]))
        self.assertFalse(_matches_url(terms, ["https://t.me/demosite2"]))
        self.assertTrue(_matches_url(terms, ["t.me/demosite"]))
        self.assertFalse(_matches_url(terms, ["ttps://t.me/demosite2"]))
        self.assertFalse(_matches_url(terms, ["ttps://t.me/notdemosite"]))

    def test_manual_suffix_respects_selection_at_render_size(self):
        _, frames = url_frames()
        area = dict(x=.15, y=.4, w=.7, h=.22)
        config = setting(mode="manual", regions=[area], target_text="demosite")
        with patch("bot.watermark_text._lines", side_effect=[[("demosite", Box(170, 78, 90, 28))]]*4+[[]]):
            marks, _ = plan_text(frames, config, (640, 360))
        mark, = marks
        self.assertTrue(mark.fixed_url)
        self.assertEqual(mark.box.x, 96)
        self.assertEqual(mark.box.w, 448)
        enlarged = cv2.resize(frames[5], (640, 360))
        src = enlarged.copy()
        mark.apply(enlarged)
        self.assertEqual(mark.hits, 1)
        outside = np.ones((360, 640), bool)
        outside[144:224, 96:544] = False
        np.testing.assert_array_equal(src[outside], enlarged[outside])



class AdaptiveStrokesTests(unittest.TestCase):
    def test_fading_outline_is_inverted_on_dark_and_light_backgrounds(self):
        from bot.watermark_matte import FixedStrokes
        mask = np.zeros((80, 480), np.uint8)
        cv2.putText(mask, "DEMO CHANNEL", (22, 57), 0, 1.55, 255, 3, cv2.LINE_AA)
        def overlay(level):
            lift = min(2.6 * level, 56, .39 * (255 - level))
            return cv2.cvtColor(np.uint8(level + mask / 255 * lift), cv2.COLOR_GRAY2BGR)

        model = FixedStrokes([overlay(t) for t in (1, 3, 9, 14, 45, 75, 104, 157, 192)], 540)
        self.assertTrue(model.valid)
        for level in (11, 58, 89, 180):
            image = overlay(level)
            original = image.copy()
            self.assertTrue(model.apply(image))
            self.assertLess(np.abs(image.astype(float) - level).sum(),
                            np.abs(original.astype(float) - level).sum() * .35)
            np.testing.assert_array_equal(image[model.fringe == 0], original[model.fringe == 0])
        absent = np.full_like(image, 67)
        self.assertFalse(model.apply(absent))
        self.assertTrue((absent == 67).all())

    def test_history_excludes_ink_occlusions_and_reused_repairs(self):
        from bot.watermark_motion import StrokeHistory
        mask = np.zeros((60, 140), np.float32)
        mask[:, 40:50] = mask[:, 70:100] = 1
        history = StrokeHistory(mask)
        # Controlled 12px movement. A source stroke remains under the
        # second region. One subject is inconsistent with the prior frame.
        past = np.full((60, 140, 3), 100, np.uint8)
        present = np.full_like(past, 112)
        present[:15, 40:50] = 175
        history.apply(past, 0)
        flow = np.zeros((30, 70, 2), np.float32)
        flow[..., 0] = 6
        with patch("cv2.calcOpticalFlowFarneback", return_value=flow):
            history.apply(present, .1)
        self.assertLess(present[35, 45, 0], 112)
        self.assertEqual(history.frames[-1][-1][35, 45, 0], 112)
        self.assertEqual(present[35, 75, 0], 112)
        self.assertEqual(present[5, 45, 0], 175)
        self.assertTrue((present[mask == 0] == 112).all())

    def test_history_resets_at_cut_seek_or_time_gap(self):
        from bot.watermark_motion import StrokeHistory
        history = StrokeHistory(np.ones((60, 140), np.float32))
        with patch("cv2.calcOpticalFlowFarneback") as flow:
            for seconds, level in [(0, 25), (.1, 184), (2, 190), (1.9, 185)]:
                image = np.full((60, 140, 3), level, np.uint8)
                history.apply(image, seconds)
                self.assertTrue((image == level).all())
                self.assertEqual(len(history.frames), 1)
            flow.assert_not_called()
        history.reset()
        self.assertFalse(history.frames)


class TextTests(unittest.TestCase):
    def test_keywords(self):
        self.assertEqual(_key("DEmo ＴＶ 水印"), "demotv水印")
        for value in ["   ", "x"*81, ("x\n"*9), ["abc"], "1234\n"*55]:
            with self.assertRaises(ValidationError):
                setting(target_text=value)
        self.assertEqual(WatermarkSettings(enabled=True).method, "repair")

    def test_motion_tracking_preserves_absent_frames_and_limits_manual_area(self):
        original, marked = sample_frames(moving=True)
        with patch("bot.watermark_text._lines", return_value=[("demotv", Box(5, 15, 115, 31))]):
            marks, _ = plan_text(marked, setting(target_text="demo tv"))
        mark, = marks
        self.assertTrue(mark.moving)
        mark.apply(original[0])
        self.assertEqual(mark.hits, 0)
        for src, frame in zip(original, marked):
            before = cv2.absdiff(src, frame).sum()
            mark.apply(frame)
            self.assertLess(cv2.absdiff(src, frame).sum(), .2*before)
        self.assertEqual(mark.hits, 9)
        with patch("bot.watermark_text._lines", return_value=[]):
            area = dict(x=0, y=.02, w=.21, h=.13)
            cfg = setting(mode="manual", regions=[area], target_text="not present")
            self.assertEqual(plan_text(marked, cfg), ([], []))

    def test_auto_ignores_static_title_cards_and_manual_respects_bounds(self):
        _, marked = sample_frames()
        with patch("bot.watermark_text._lines", return_value=[]) as ocr:
            self.assertEqual(plan_text([marked[0]] * 9, setting()), ([], []))
            ocr.assert_not_called()
            area = dict(x=.1, y=.1, w=.3, h=.1)
            self.assertEqual(plan_text(marked, setting(mode="manual", regions=[area])), ([], []))
            self.assertTrue(all(call.args[1] == Box(64, 36, 192, 36) for call in ocr.call_args_list))

    def test_subtitles_changing_captions_and_unmatched_keywords_are_preserved(self):
        _, frames = sample_frames()
        with patch("bot.watermark_text._lines", return_value=[("字幕", Box(200, 315, 240, 30))]):
            self.assertEqual(plan_text(frames, setting()), ([], []))
        lines = [[(f"变动字幕{i}", Box(480, 12, 140, 35))] for i in range(4)]
        with patch("bot.watermark_text._lines", side_effect=[*lines, []]):
            self.assertEqual(plan_text(frames, setting()), ([], []))
        with patch("bot.watermark_text._lines", return_value=[("其他", Box(480, 12, 140, 35))]):
            self.assertEqual(plan_text(frames, setting(target_text="指定")), ([], []))

    def test_opaque_strokes_do_not_invert_compression_fringes(self):
        original, _ = sample_frames()
        marked = [p.copy() for p in original]
        for image in marked:
            cv2.putText(image, "DEMO TV", (491, 40), cv2.FONT_HERSHEY_DUPLEX,
                        .78, (255, 255, 255), 3, cv2.LINE_AA)
        with patch("bot.watermark_text._lines", return_value=[("demotv", Box(487, 16, 108, 28))]):
            marks, _ = plan_text(marked, setting())
        mark, = marks
        self.assertIsNone(mark.matte)
        before = cv2.absdiff(original[0], marked[0]).sum()
        mark.apply(marked[0])
        self.assertLess(cv2.absdiff(original[0], marked[0]).sum(), .12*before)

    def test_translucent_strokes_restore_pixels_without_touching_gaps(self):
        original, marked = sample_frames()
        with patch("bot.watermark_text._lines", return_value=[("demotv", Box(480, 12, 140, 36))]):
            marks, _ = plan_text(marked, setting(target_text="频道\nDemo TV"))
        mark, = marks
        self.assertTrue(mark.matte[2].any())
        self.assertLess(mark.mask.mean(), 200)
        for src, frame in zip(original, marked):
            before = cv2.absdiff(src, frame).sum()
            mark.apply(frame)
            self.assertLess(cv2.absdiff(src, frame).sum(), .12*before)
            np.testing.assert_array_equal(src[60:], frame[60:])


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "requires FFmpeg")
class ClipTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.frames = sample_frames()[1]

    async def test_preview_respects_keyword_and_browser_codecs(self):
        payload = [jpeg(f) for f in self.frames]
        cfg = setting(mode="manual", regions=[dict(x=.73, y=.02, w=.25, h=.14)], target_text="Demo TV")
        for fmt in ("mp4", "webm"):
            with patch("bot.watermark_text._lines", return_value=[("demotv", Box(485, 11, 115, 35))]):
                out = await preview_video_watermark(PreviewRequest(settings=cfg, frames=payload, format=fmt))
            self.assertTrue(out["video"].startswith("data:video/"+fmt+";base64,"))
            self.assertEqual(len(out["regions"]), 1)
            dest = self.root / ("preview."+fmt)
            dest.write_bytes(base64.b64decode(out["video"].split(",")[1]))
            self.assertEqual((await probe(dest))[:2], (640, 360))
            self.assertAlmostEqual((await probe(dest))[2], 9/8, places=2)
        with patch("bot.watermark_text._lines", return_value=[]):
            out = await preview_video_watermark(PreviewRequest(settings=cfg, frames=payload, format="mp4"))
            self.assertFalse(out["video"])
            self.assertIn("未匹配指定文字", out["message"])

    async def test_manual_preview_uses_references_without_showing_them(self):
        from api.watermark_preview import _prepare
        original, marked = url_frames()
        cfg = setting(mode="manual", regions=[dict(x=.15, y=.4, w=.7, h=.22)], target_text="demosite")
        for fmt, count in (("image", 1), ("mp4", 5)):
            req = PreviewRequest(settings=cfg, frames=[jpeg(marked[4])]*count,
                                 reference_frames=list(map(jpeg, marked)), format=fmt)
            with patch("bot.watermark_text._lines",
                       side_effect=[[], [], [], [], [("https://t.me/demosite", Box(3, 2, 218, 30))]]):
                frames, regions = _prepare(req)
            self.assertEqual(len(frames), count)
            self.assertEqual(len(regions), 1)
            source = cv2.imdecode(cv2.imencode(".jpg", marked[4])[1], 1)
            np.testing.assert_array_equal(frames[0][:72], source[:72])
            np.testing.assert_array_equal(frames[0][112:], source[112:])
            self.assertLess(cv2.absdiff(frames[0], original[4]).sum(), cv2.absdiff(source, original[4]).sum())
        with patch("bot.watermark_text._lines", return_value=[("other", Box(50, 78, 210, 27))]):
            self.assertEqual(_prepare(req)[1], [])
        req.reference_frames[0] = "x"*940000
        with self.assertRaises(HTTPException) as error:
            await preview_video_watermark(req)
        self.assertEqual(error.exception.status_code, 413)

    async def test_motion_neighbor_is_not_previewed_or_counted_as_a_hit(self):
        from api.watermark_preview import _prepare
        clean, marked = url_frames()
        cfg = setting(mode="manual", regions=[dict(x=.15, y=.4, w=.7, h=.22)], target_text="demosite")
        req = PreviewRequest(settings=cfg, frames=[jpeg(clean[4])], neighbor_frame=jpeg(marked[3]),
                             reference_frames=list(map(jpeg, marked)))
        with patch("bot.watermark_text._lines",
                   side_effect=[[], [], [], [], [("https://t.me/demosite", Box(3, 2, 218, 30))]]):
            frames, regions = _prepare(req)
        self.assertEqual(len(frames), 1)
        self.assertFalse(regions)
        np.testing.assert_array_equal(frames[0], cv2.imdecode(cv2.imencode(".jpg", clean[4])[1], 1))
        req.neighbor_frame = "x" * 940000
        with self.assertRaises(HTTPException) as error:
            await preview_video_watermark(req)
        self.assertEqual(error.exception.status_code, 413)
        req.reference_frames = None
        with self.assertRaises(HTTPException) as error:
            await preview_video_watermark(req)
        self.assertEqual(error.exception.status_code, 400)

    async def test_single_frame_never_inpaints_an_entire_fixed_url(self):
        _, marked = url_frames()
        cfg = setting(mode="manual", regions=[dict(x=.15, y=.4, w=.7, h=.22)], target_text="demosite")
        with patch("bot.watermark_text._lines", return_value=[("demosite", Box(50, 78, 211, 29))]):
            self.assertEqual(plan_text([marked[0]], cfg), ([], []))

    async def test_invalid_clip_frames(self):
        frames = [jpeg(f) for f in self.frames]
        for data in [frames[:4], ["bad"]*6, [jpeg(np.zeros((64, 641, 3), np.uint8))]*5,
                     frames[:5]+[jpeg(self.frames[0][:50])]]:
            with self.assertRaises(HTTPException):
                await preview_video_watermark(PreviewRequest(settings=setting(), frames=data, format="mp4"))
        with self.assertRaises(ValidationError):
            PreviewRequest(settings=setting(), frames=frames, format="other")

    async def test_real_ocr_worker_automatic_and_manual_preserve_audio(self):
        source = self.root / "source.mp4"
        for i, frame in enumerate(self.frames):
            cv2.imwrite(str(self.root / f"{i}.png"), frame)
        await run_tool(["ffmpeg", "-loglevel", "error", "-threads", "1", "-framerate", "3",
                        "-i", str(self.root / "%d.png"), "-f", "lavfi", "-i", "sine=duration=3",
                        "-c:v", "libx264", "-threads", "1", "-pix_fmt", "yuv420p",
                        "-c:a", "aac", str(source)], 20)
        area = dict(x=.73, y=.02, w=.25, h=.14)
        for cfg in (setting(), setting(mode="manual", regions=[area], target_text="Demo TV")):
            output = self.root / (cfg.mode + ".mp4")
            self.assertEqual(await transform(source, output, cfg, lambda msg: None), 1)
            self.assertEqual(await probe(output), (640, 360, 3, ["aac"]))
            after = await sample(output, 640, 360, 3)
            self.assertLess(after[0, 20:42, 493:591].std(axis=(0, 1)).mean(), 8)
        out = self.root / "miss.mp4"
        self.assertEqual(await transform(source, out, setting(target_text="not here"), lambda msg: None), 0)
        self.assertFalse(out.exists())
        self.assertFalse(any(p.is_dir() for p in self.root.iterdir()))
