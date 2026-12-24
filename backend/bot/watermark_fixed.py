"""Stationary translucent lettering. Fit once, keep the frame's own texture."""
import cv2
import numpy as np

from bot.watermark_config import Region
from bot.watermark_matte import FixedStrokes, fit_overlay


def _detail(bgr, radius):
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    return np.float32(gray) - cv2.blur(gray, (radius, radius))


def _continuous(a, b):
    return a is not None and b is not None and cv2.norm(a[1], b[1], cv2.NORM_L1) < 32 * a[1].size


class FixedMark:
    def __init__(self, box, patches, height):
        self.box = box
        self.valid = False
        self.hits = self.total = self.bridged = self.residual = 0
        self.radius = 2 * max(2, round(height / 120)) + 1
        # Reject static cards and text that only appears in one scene.
        if np.mean([cv2.mean(cv2.absdiff(patches[0], p))[:3] for p in patches[1:]]) < 4:
            return
        details = np.stack([_detail(p, self.radius) for p in patches])
        pattern = np.median(details, axis=0)
        stable = np.abs(pattern) > 6
        if stable.mean() < .008 or (stable.sum(0) > 1).mean() < .14:
            return
        self.template = pattern * stable
        scores = (details * self.template).sum((1, 2)) / np.sum(self.template**2)
        matches = [p for p, score in zip(patches, scores) if score > .14]
        if len(matches) < max(4, len(patches) * .55):
            return
        # Do not treat opaque title graphics as invertible overlays.
        variation = np.var([cv2.cvtColor(p, cv2.COLOR_BGR2GRAY) for p in matches], axis=0, dtype=np.float32)
        if np.median(variation) > 100 and (variation[stable] < 9).mean() > .35:
            return
        del details
        model = FixedStrokes(matches, height)
        if model.valid:
            self.model = model
            self.mask = model.mask
            self.trim = self._learn_outline(matches)
        else:
            self.model = None
            ink = cv2.dilate(np.uint8(stable), None, iterations=max(1, round(height / 480)))
            if ink.mean() > .83:
                return
            gain, offset, _ = fit_overlay(matches, ink)
            self.gain = 1 / cv2.merge([gain] * 3)
            self.offset = offset
            self.mask = np.float32(ink)
        self.valid = True

    def _inverse(self, src):
        m = self.model
        if m is None:
            return (src - self.offset) * self.gain
        corrected = np.maximum(src * m.shadow, src - m.middle)
        return np.maximum(corrected, 255 - (255 - src) * m.highlight)

    def _learn_outline(self, patches):
        # A dark rim can be encoded just outside the bright lettering. Learn
        # a bounded residual from flat, well-exposed examples, once per clip.
        # Never copy a neighbouring frame's RGB into a moving subject.
        kernel = (self.radius, self.radius)
        total = np.zeros_like(self.model.blend)
        weight = np.zeros_like(total)
        for patch in patches:
            src = np.float32(patch)
            corrected = src + (self._inverse(src) - src) * self.model.blend
            mean = cv2.blur(corrected, kernel)
            var = np.maximum(0, cv2.blur(corrected**2, kernel) - mean**2)
            exposure = np.clip(np.minimum(mean, 255 - mean) / 35, 0, 1)
            reliable = exposure / (1 + (var/95)**2)
            total += np.clip(mean - corrected, -22, 22) * reliable
            weight += reliable
        residual = total / (weight + .75)
        # Do not expand the smoothing mask. Correct the learned offset only.
        return residual * self.model.fringe

    def prepare(self, sx, sy):
        self.box = self.box.scale(sx, sy)
        size = (self.box.w, self.box.h)
        if sx != 1 or sy != 1:
            self.radius = 2 * round(self.radius // 2 * sx) + 1
            self.template = cv2.resize(self.template, size)
            if self.model is not None:
                self.model.resize(size)
                self.trim = cv2.resize(self.trim, size)
                self.mask = self.model.mask
            else:
                self.mask = cv2.resize(self.mask, size)
                self.gain = cv2.resize(self.gain, size)
                self.offset = cv2.resize(self.offset, size)
        self.template *= self.mask
        self.norm = max(1., cv2.norm(self.template, cv2.NORM_L2SQR))
        self.blend = cv2.merge([self.mask] * 3)

    def score(self, patch):
        return float(np.sum(_detail(patch, self.radius) * self.template)) / self.norm

    def measure(self, frame):
        patch = self.box.cut(frame)
        return self.score(patch), cv2.resize(patch, (32, 12), interpolation=cv2.INTER_AREA)

    def restore(self, frame, prev, now, after):
        self.total += 1
        score = now[0]
        # Bridge an isolated weak detection, never a cut, missing section or
        # sustained gap. Use neighbours as evidence only, not as replacement pixels.
        if score < .14:
            if not (score > .015 and _continuous(prev, now) and _continuous(now, after)
                    and min(prev[0], after[0]) >= .18):
                return
            self.bridged += 1
        patch = self.box.cut(frame)
        src = np.float32(patch)
        correction = (self._inverse(src) - src) * self.blend
        if self.model is not None:
            correction += self.trim * np.clip(np.minimum(src, 255 - src) / 35, 0, 1)
        result = src + correction * min(1., score / .16)
        np.clip(result, 0, 255, out=result)
        # Suppress ringing only under the drawn strokes in locally flat areas.
        gray = cv2.cvtColor(result, cv2.COLOR_BGR2GRAY)
        kernel = (self.radius, self.radius)
        mean = cv2.blur(gray, kernel)
        variance = np.maximum(0, cv2.blur(gray * gray, kernel) - mean * mean)
        weight = .88 / (1 + (variance / 180)**2)
        weight *= self.mask
        result += (cv2.blur(result, kernel) - result) * cv2.merge([weight]*3)
        cv2.add(result, 0, dst=patch, dtype=cv2.CV_8U)
        self.hits += 1
        if abs(self.score(patch)) > max(.14, .36 * score):
            self.residual += 1


def plan_fixed(frames, boxes, output_size=None):
    h, w = frames[0].shape[:2]
    marks, regions = [], []
    if len(frames) < 5:
        return marks, regions
    ow, oh = output_size or (w, h)
    for box in boxes:
        area = box.w * box.h
        if min(box.w, box.h) < 6 or area > w*h*.35 or any(box.overlaps(m.box) for m in marks):
            continue
        # Cap fit workspace independent of source resolution. Full-size patches
        # are retained for normal 720p and 1080p letter bands.
        n = min(len(frames), max(5, 3_200_000 // area))
        patches = [box.cut(frames[i]) for i in np.linspace(0, len(frames)-1, n, dtype=int)]
        mark = FixedMark(box, patches, h)
        if mark.valid:
            marks.append(mark)
            regions.append(Region(x=box.x/w, y=box.y/h, w=box.w/w, h=box.h/h))
        if len(marks) == 5:
            break
    for mark in marks:
        mark.prepare(ow/w, oh/h)
    return marks, regions


def restore_frames(frames, marks, previous=None):
    """One-frame lookahead, retaining original timestamps including the last frame."""
    def observe(frame):
        return [m.measure(frame) for m in marks] if frame is not None else [None]*len(marks)
    prev = observe(previous)
    pending = None
    for stamp, pixels in frames:
        nxt = observe(pixels)
        if pending is not None:
            for i, mark in enumerate(marks):
                mark.restore(pending[1], prev[i], now[i], nxt[i])
            yield pending
            prev = now
        pending, now = (stamp, pixels), nxt
    if pending is not None:
        for i, mark in enumerate(marks):
            mark.restore(pending[1], prev[i], now[i], None)
        yield pending


def coverage(marks):
    if not marks:
        return ""
    return "，".join(f"处理 {m.hits}/{m.total} 帧，邻帧补判 {m.bridged} 帧，疑似残留 {m.residual} 帧"
                    for m in marks)
