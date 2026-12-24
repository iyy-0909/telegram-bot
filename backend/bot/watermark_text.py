"""Local text location, stroke tracking and matte estimation for video watermarks."""
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from threading import Lock
import re
import unicodedata

import cv2
import numpy as np

from bot.watermark_config import Region
from bot.watermark_motion import StrokeHistory
from bot.watermark_matte import FixedStrokes, fit_overlay, restore_overlay


_ocr_lock = Lock()


@lru_cache(maxsize=1)
def _engine():
    import rapidocr

    # Use the two models bundled in the wheel. Never fetch a model at runtime.
    models = Path(rapidocr.__file__).parent / "models"
    det, rec = (models / f"PP-OCRv6_{kind}_small.onnx" for kind in ("det", "rec"))
    if not (det.is_file() and rec.is_file()):
        raise RuntimeError("缺少本地文字识别模型")
    return rapidocr.RapidOCR(params={
        "Global.use_cls": False, "Global.log_level": "error",
        "Det.limit_type": "max", "Det.limit_side_len": 960, "Det.max_candidates": 64,
        "Det.model_path": str(det), "Rec.model_path": str(rec),
        "EngineConfig.onnxruntime.intra_op_num_threads": 1,
        "EngineConfig.onnxruntime.inter_op_num_threads": 1,
    })


def _key(text):
    return "".join(unicodedata.normalize("NFKC", text).casefold().split())


@dataclass(frozen=True)
class Box:
    x: int
    y: int
    w: int
    h: int

    def cut(self, frame):
        return frame[self.y:self.y+self.h, self.x:self.x+self.w]

    def expand(self, margin, bounds):
        x, y = max(bounds.x, self.x-margin), max(bounds.y, self.y-margin)
        return Box(x, y, min(bounds.x+bounds.w, self.x+self.w+margin)-x,
                   min(bounds.y+bounds.h, self.y+self.h+margin)-y)

    def scale(self, sx, sy):
        x, y = round(self.x*sx), round(self.y*sy)
        return Box(x, y, round((self.x+self.w)*sx)-x, round((self.y+self.h)*sy)-y)

    def overlaps(self, other):
        w = min(self.x+self.w, other.x+other.w)-max(self.x, other.x)
        h = min(self.y+self.h, other.y+other.h)-max(self.y, other.y)
        return w > 0 and h > 0 and w*h > 0.5*min(self.w*self.h, other.w*other.h)


def _lines(frame, bounds):
    crop = bounds.cut(frame)
    scale = min(3, max(1, 560 / max(crop.shape[:2])))
    if scale > 1:
        crop = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    with _ocr_lock:
        result = _engine()(crop)
    for i, text in enumerate(result.txts or ()):
        if result.scores[i] < .62:
            continue
        pts = result.boxes[i] / scale
        x, y = np.floor(pts.min(axis=0)).astype(int).tolist()
        r, b = np.ceil(pts.max(axis=0)).astype(int).tolist()
        box = Box(x+bounds.x, y+bounds.y, r-x, b-y).expand(0, bounds)
        if min(box.w, box.h) >= 6:
            yield _key(text), box


_URL = re.compile(r"(?::/+|//|https?[:./]|t\.me/|telegram\.me/|www\.)")
_TELEGRAM = re.compile(r"(?:(?:https?://)?(?:t\.me|telegram\.me)/|@)([a-z0-9_]{5,32})/?")


def _union(a, b):
    x, y = min(a.x, b.x), min(a.y, b.y)
    return Box(x, y, max(a.x+a.w, b.x+b.w)-x, max(a.y+a.h, b.y+b.h)-y)


def _same_row(a, b):
    common = min(a.y+a.h, b.y+b.h)-max(a.y, b.y)
    return common >= min(a.h, b.h)*.55 and max(a.h, b.h) <= min(a.h, b.h)*2.2


def _url_rows(lines):
    """OCR may split a faint URL at a person or a sharp change in illumination."""
    rows = []
    for text, box in sorted(lines, key=lambda item: item[1].x):
        if not text or box.w < box.h*.6:
            continue
        for i, (prefix, left) in enumerate(rows):
            gap = box.x - left.x - left.w
            if -.5*box.h <= gap <= 1.5*min(left.h, box.h) and _same_row(left, box):
                rows[i] = prefix+text, _union(left, box)
                break
        else:
            rows.append((text, box))
    return rows


def _outline(frame, size):
    # Limit the influence of bright highlights, people and hard scene edges.
    detail = _detail(frame, size)
    return np.clip(detail, -24, 24)


def _enhanced_rows(frames, area, manual):
    # Faint strokes are easier to read without the strong colours of the
    # background. Limit the extra OCR pass to the middle band or user area.
    h = frames[0].shape[0]
    band = area if manual else Box(0, round(.32*h), area.w, round(.35*h))
    if manual:
        # The outline is brighter than its surroundings but may be nearly
        # invisible in a dark shot. Keep contrast seen in several frames.
        sigma = max(1.25, min(h*.005, area.h*.08))
        gray = [cv2.cvtColor(area.cut(f), cv2.COLOR_BGR2GRAY).astype(np.float32) for f in frames]
        detail = np.percentile([g - cv2.GaussianBlur(g, (0, 0), sigma) for g in gray], 63, axis=0)
        contrast = np.uint8(np.clip(127 + 5*detail, 0, 255))
    else:
        detail = np.median([_detail(band.cut(frame), h*.13) for frame in frames], axis=0)
        contrast = np.uint8(np.clip(127 + 3.1*detail, 0, 255))
    image = cv2.cvtColor(contrast, cv2.COLOR_GRAY2BGR)
    for text, box in _url_rows(_lines(image, Box(0, 0, band.w, band.h))):
        yield text, Box(box.x+band.x, box.y+band.y, box.w, box.h)


def _matches_url(terms, readings):
    if not terms:
        return True
    for term in terms:
        match = _TELEGRAM.fullmatch(term)
        if not match:
            if any(term in text for text in readings):
                return True
            continue
        # Keep the account name exact, even if OCR misreads the scheme.
        handle = match[1]
        for text in readings:
            actual = _TELEGRAM.fullmatch(text)
            if actual:
                if actual[1] == handle:
                    return True
                continue
            if text == handle or re.fullmatch(r"[a-z]{1,7}[:/]{1,3}(?:t[.]me|telegram[.]me)/" + handle + r"/?", text):
                return True
            if re.fullmatch(r".{1,6}[:/]{1,3}[^/]{0,4}" + handle + r"/?", text):
                return True
    return False


def _fixed_urls(frames, readings, area, terms, manual):
    h, w = frames[0].shape[:2]
    if area.w <= .3*w or area.h < .06*h:
        return
    rows = [row for lines in readings for row in _url_rows(lines)]
    if (manual and terms) or not any(_URL.search(t) and b.w >= .52*w for t, b in rows):
        rows.extend(_enhanced_rows(frames, area, manual))
    for text, box in sorted(rows, key=lambda item: -item[1].w):
        # A tight manual selection can also recover a faint left half when
        # only the handle is readable. Never grow beyond the selected area.
        suffix = (manual and area.w >= .45*w and area.w >= area.h*4
                  and box.w >= area.w*.3 and box.x+box.w >= area.x+area.w*.85
                  and re.fullmatch(r"[a-z0-9_]{5,32}", text))
        literal = manual and terms and any(term in text for term in terms)
        if not suffix and ((not literal and not _URL.search(text)) or box.w < .3*w or box.w < box.h*3):
            continue
        if not manual and not terms and (box.y+box.h*.5)/h > .69:
            continue
        related = [(t, b) for t, b in rows if box.overlaps(b) and _same_row(box, b)]
        if not _matches_url(terms, [t for t, _ in related]):
            continue
        for t, other in related:
            if _URL.search(t) and other.w >= .5 * box.w:
                box = _union(box, other)
        if suffix or (manual and box.w >= .80*area.w):
            box = Box(area.x, box.y, area.w, box.h)
        box = box.expand(max(2, round(.18 * box.h)), area)
        if box.w*box.h <= .32*w*h:
            yield box
            break


def _candidates(frames, settings):
    h, w = frames[0].shape[:2]
    manual = settings.mode == "manual"
    terms = [_key(t) for t in settings.target_text.splitlines() if t.strip()]
    areas = [Box(0, 0, w, h)]
    if manual:
        areas = [Box(round(r.x*w), round(r.y*h), round((r.x+r.w)*w)-round(r.x*w),
                     round((r.y+r.h)*h)-round(r.y*h)) for r in settings.regions]
    if not manual and not terms:
        # Repetition alone is weak evidence on still title cards and screen captures.
        small = [cv2.resize(f, (96, 54), interpolation=cv2.INTER_AREA) for f in frames]
        if (np.std(small, axis=0) > 8).mean() < .04:
            return
    indices = np.linspace(0, len(frames)-1, min(len(frames), 4), dtype=int)
    for area in areas:
        if min(area.w, area.h) < 6:
            continue
        groups = []
        # OCR on the full frame for automatic mode, and only inside the selected areas otherwise.
        readings = [list(_lines(frames[index], area)) for index in indices]
        if len(frames) >= 4:
            for box in _fixed_urls(frames, readings, area, terms, manual):
                yield None, box, area
        # A broad hand-drawn box must not fall back to inpainting the
        # whole line from a single frame when the fixed strokes are uncertain.
        if manual and terms and area.w > .3*w and area.h >= .06*h and area.w >= 3*area.h:
            continue
        for index, lines in zip(indices, readings):
            for text, box in lines:
                if not text or (terms and not _matches_url(terms, [text])):
                    continue
                if not manual and not terms:
                    cx, cy = (box.x+box.w/2)/w, (box.y+box.h/2)/h
                    if len(text) < 2 or (cy > .69 and .18 < cx < .82):
                        continue  # lower central captions
                if box.w*box.h > .25*w*h:
                    continue
                matching = [g for g in groups if g[0][0] == text and g[-1][1] != index]
                if matching:
                    group = min(matching, key=lambda g: abs(g[-1][2].x-box.x)+abs(g[-1][2].y-box.y))
                else:
                    group = []
                    groups.append(group)
                group.append((text, index, box))
        for group in sorted(groups, key=len, reverse=True):
            if not terms and not manual and len(group) < 3:
                continue
            _, index, box = group[0]
            yield index, box.expand(max(2, round(min(box.h, box.w)*.17)), area), area
        # Stylised text sometimes cannot be read. Require an explicit area and
        # no keyword before attempting stroke extraction from the selection itself.
        if manual and not groups and not terms:
            yield 0, area, area


def _detail(frame, size):
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY).astype(np.float32)
    # Round away floating-point noise. Normalized matching can otherwise report
    # perfect correlation on flat, textureless areas of a frame.
    return np.rint(gray - cv2.GaussianBlur(gray, (0, 0), max(1.2, min(6, size*.085))))


def _locate(frame, pattern, area):
    h, w = pattern.shape
    detail = _detail(area.cut(frame), min(h, w))
    if detail.shape[0] < h or detail.shape[1] < w:
        return 0, None
    score = cv2.matchTemplate(detail, pattern, cv2.TM_CCOEFF_NORMED)
    _, best, _, (x, y) = cv2.minMaxLoc(score)
    return best, Box(x+area.x, y+area.y, w, h)


def _matte(patches, mask, radius):
    """Fit I = gain * background + offset per pixel, sharing gain across BGR."""
    if len(patches) < 4:
        return None
    obs = np.float32(patches)
    bg = np.float32([cv2.inpaint(p, mask, radius, cv2.INPAINT_NS) for p in patches])
    bm, im = bg.mean(axis=0), obs.mean(axis=0)
    bg -= bm
    obs -= im
    energy = (bg*bg).mean(axis=(0, 3))
    gain = (bg*obs).mean(axis=(0, 3))/np.maximum(energy, 1)
    # With opaque lettering, chroma subsampling makes the compressed fringe
    # look translucent. Inverting only that fringe leaves a coloured outline.
    opaque = (mask > 0) & (energy > 100) & (gain < .24)
    if np.count_nonzero(opaque) > .15 * cv2.countNonZero(mask):
        return None
    error = np.mean((obs-bg*gain[None, :, :, None])**2, axis=(0, 3))
    # Little background variation, near-opaque ink and a poor linear fit are
    # unsafe to invert. Fill those strokes from the surroundings instead.
    reliable = ((mask > 0) & (energy > 100) & (gain > .30) & (gain < 1.10)
                & (error < np.minimum(150, energy*.12)))
    return gain, im - bm*gain[:, :, None], reliable


class TextMark:
    """A single, possibly moving text line. One instance per video, never shared."""
    def __init__(self, frames, index, box, area):
        self.area, self.box = area, box
        size = min(box.w, box.h)
        self.valid = False
        self.strokes = self.history = None
        self.fixed_url = index is None
        if self.fixed_url:
            self.moving = False
            patches = [box.cut(f) for f in frames]
            details = np.float32([_outline(p, size) for p in patches])
            self.pattern = np.median(details, axis=0)
            # Require persistent strokes spread over the line, not an isolated
            # OCR hit from one frame or a single vertical feature.
            strokes = np.abs(self.pattern) >= 5
            if (strokes.sum(axis=0) >= 2).mean() < .3:
                return
            patches = [p for p, d in zip(patches, details) if self._present(d)]
            if len(patches) < max(3, len(frames)*.6):
                return
            # Opaque ink stays constant while its surroundings change. Leave
            # such text to the existing inpainting path below.
            variation = np.var(patches, axis=0, dtype=np.float32).mean(axis=2)
            if np.median(variation) > 100 and (variation[strokes] < 9).mean() > .25:
                return
            model = FixedStrokes(patches, frames[0].shape[0])
            if model.valid:
                self.strokes = model
                self.valid = True
                self.hits = 0
            else:
                self._prepare(patches, size)
            return
        pattern = _detail(box.cut(frames[index]), size)
        if pattern.std() < 1:
            return
        patches = []
        self.moving = False
        for frame in frames:
            score, match = _locate(frame, pattern, box.expand(3, area))
            if score < .48 and area != box:
                score, match = _locate(frame, pattern, area)
            if score >= .42:
                self.moving |= abs(match.x-box.x)+abs(match.y-box.y) > 3
                patches.append(match.cut(frame))
        if not patches:
            return
        self.pattern = np.median([_detail(p, size) for p in patches], axis=0).astype(np.float32)
        self._prepare(patches, size)

    def _present(self, detail):
        stable = np.abs(self.pattern) >= 5
        if not stable.any():
            return False
        expected, actual = self.pattern[stable], detail[stable]
        return np.mean(np.sign(expected)*actual) > max(2.5, .26*np.abs(expected).mean())

    def _prepare(self, patches, size):
        strength = np.abs(self.pattern)
        cutoff = 7 if self.fixed_url else max(6, float(np.percentile(strength, 99))*.16)
        mask = np.uint8(strength >= cutoff)*255
        if cv2.countNonZero(mask) < max(10, mask.size*.007):
            return
        # Join the sides of thick strokes and include anti-aliased edges and shadows.
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
        close = 1 if self.fixed_url else max(1, round(size*.035))
        expand = 1 if self.fixed_url else max(1, round(size*.026))
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel, iterations=close)
        self.mask = cv2.dilate(mask, kernel, iterations=expand)
        if cv2.countNonZero(self.mask) == self.mask.size:
            return  # no surrounding pixels available to estimate the background
        self.radius = min(6, max(2, round(size*.10)))
        if self.fixed_url:
            self.matte = fit_overlay(patches, self.mask)
        else:
            self.matte = _matte(patches, self.mask, self.radius)
        self.hits = self.misses = 0
        self.valid = True

    def resize(self, sx, sy):
        self.area, self.box = self.area.scale(sx, sy), self.box.scale(sx, sy)
        size = self.box.w, self.box.h
        if self.strokes is not None:
            self.strokes.resize(size)
            return
        self.pattern = cv2.resize(self.pattern, size)
        self.mask = cv2.resize(self.mask, size, interpolation=cv2.INTER_NEAREST)
        if self.matte is not None:
            gain, offset, ok = self.matte
            self.matte = (cv2.resize(gain, size), cv2.resize(offset, size),
                          cv2.resize(np.float32(ok), size) > .98)

    def apply(self, frame, seconds=None):
        if self.fixed_url:
            patch = self.box.cut(frame)
            before = self.hits
            if self.strokes is not None:
                self.hits += int(self.strokes.apply(patch))
            elif self._present(_outline(patch, min(self.box.w, self.box.h))):
                self._restore(patch)
            if self.hits == before or seconds is None:
                if self.history is not None:
                    self.history.reset()
                return
            if self.history is None:
                mask = self.strokes.mask if self.strokes is not None else self.mask / np.float32(255)
                self.history = StrokeHistory(mask)
            self.history.apply(patch, seconds)
            return
        # Search locally on each frame, reacquiring moving marks after cuts.
        margin = max(8, self.box.h) if self.moving else 0
        score, match = _locate(frame, self.pattern, self.box.expand(margin, self.area))
        if score < .38 and self.moving and self.misses % 6 == 0:
            score, match = _locate(frame, self.pattern, self.area)
        if score < .38:
            self.misses += 1
            return
        self.box = match
        self.misses = 0
        self._restore(match.cut(frame))

    def _restore(self, patch):
        self.hits += 1
        if self.fixed_url:
            gain, offset, _ = self.matte
            restore_overlay(patch, self.mask, gain, offset)
            return
        filled = cv2.inpaint(patch, self.mask, self.radius, cv2.INPAINT_NS)
        if self.matte is not None:
            gain, offset, ok = self.matte
            restored = (patch[ok]-offset[ok])/gain[ok, None]
            # Abrupt changes in the overlay can invalidate a previously reliable estimate.
            good = np.max(np.abs(restored-filled[ok]), axis=1) < 60
            restored[~good] = filled[ok][~good]
            filled[ok] = np.clip(restored, 0, 255).astype(np.uint8)
            # Inversion magnifies isolated compression artefacts along a stroke.
            # Suppress colour spikes without smoothing the surrounding picture.
            smooth = cv2.medianBlur(filled, 3)
            outliers = ok & (cv2.absdiff(smooth, filled).max(axis=2) > 12)
            filled[outliers] = smooth[outliers]
        patch[:] = filled


def plan_text(frames, settings, output_size=None):
    h, w = frames[0].shape[:2]
    if settings.method == "fixed":
        from bot.watermark_fixed import plan_fixed
        if settings.mode == "manual" and not settings.target_text:
            boxes = (Box(round(r.x*w), round(r.y*h), round((r.x+r.w)*w)-round(r.x*w),
                         round((r.y+r.h)*h)-round(r.y*h)) for r in settings.regions)
        else:
            boxes = (box for _, box, _ in _candidates(frames, settings))
        return plan_fixed(frames, boxes, output_size)
    marks, regions = [], []
    for index, box, area in _candidates(frames, settings):
        if box.w*box.h > .35*w*h or min(box.w/w, box.h/h) < .01:
            continue
        if any(box.overlaps(mark.box) for mark in marks):
            continue
        mark = TextMark(frames, index, box, area)
        if mark.valid:
            marks.append(mark)
            regions.append(Region(x=box.x/w, y=box.y/h, w=box.w/w, h=box.h/h))
        if len(marks) == 5:
            break
    if output_size and output_size != (w, h):
        for mark in marks:
            mark.resize(output_size[0]/w, output_size[1]/h)
    return marks, regions
