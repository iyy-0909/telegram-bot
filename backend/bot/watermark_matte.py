"""Estimate a stationary translucent overlay from small, aligned video patches."""
import cv2
import numpy as np


def _background(image, known):
    # Normalized convolution fills even broad strokes from nearby uncovered
    # samples. This approximation is only used while learning the matte.
    layer = np.dstack((image * known[:, :, None], known))
    levels = [layer]
    while min(layer.shape[:2]) > 2:
        layer = cv2.pyrDown(layer)
        levels.append(layer)
    result = layer[:, :, :3] / np.maximum(1e-6, layer[:, :, 3:])
    for level in levels[-2::-1]:
        result = cv2.pyrUp(result, dstsize=(level.shape[1], level.shape[0]))
        result = result * (1 - level[:, :, 3:]) + level[:, :, :3]
    return result


def _fit(observed, background):
    """Fit I = gain * B + offset, downweighting moving edges crossing a stroke."""
    gain = np.ones((observed.shape[1], 1), np.float32)
    offset = np.median(observed - background, axis=0)
    for scale in (30, 30, 16, 16, 16):
        residual = observed - (background * gain + offset)
        weight = 1 / (1 + np.mean(residual**2, axis=2, keepdims=True) / scale**2)
        weight /= weight.sum(axis=0)
        center = (observed * weight).sum(axis=0)
        base = (background * weight).sum(axis=0)
        delta = background - base
        variance = (delta**2 * weight).sum(axis=0).mean(axis=1, keepdims=True)
        covariance = (delta * (observed - center) * weight).sum(axis=0).mean(axis=1, keepdims=True)
        # Prefer unit gain in flat backgrounds and bound noise amplification.
        gain = np.clip((covariance + 20) / (variance + 20), .42, 1)
        offset = center - base * gain
    return gain[:, 0], offset


def fit_overlay(patches, mask):
    active = mask > 0
    known = np.float32(~active)
    observed = np.float32([p[active] for p in patches])
    background = np.stack([_background(p, known)[active] for p in patches])
    gain = np.ones(mask.shape, np.float32)
    offset = np.zeros((*mask.shape, 3), np.float32)
    # Bound regression temporaries even for a near-full-width selection.
    values, colors = gain[active], offset[active]
    for start in range(0, len(values), 32768):
        part = slice(start, start + 32768)
        values[part], colors[part] = _fit(observed[:, part], background[:, part])
    gain[active], offset[active] = values, colors
    return gain, offset, active


def restore_overlay(patch, mask, gain, offset):
    restored = np.clip((patch - offset) / gain[:, :, None], 0, 255)
    # A weak residual outline is most visible on flat backgrounds. Shrink it
    # towards the local mean while preserving high-variance moving edges.
    kernel = min(19, max(5, 2 * round(patch.shape[1] / 160) + 1))
    size = (kernel, kernel)
    mean = cv2.blur(restored, size)
    variance = cv2.blur(restored**2, size) - mean**2
    energy = np.maximum(0, variance.mean(axis=2, keepdims=True))
    restored = mean + (restored - mean) * (energy / (energy + 13**2))
    cv2.copyTo(np.uint8(np.rint(restored)), mask, patch)


def _guided_detail(image, radius, noise):
    """Damp ringing around glyphs, avoiding strong edges crossing the strokes."""
    kernel = (2 * radius + 1,) * 2
    mean = cv2.blur(image, kernel)
    var = cv2.blur(image * image, kernel) - mean * mean
    energy = np.maximum(0, cv2.cvtColor(var, cv2.COLOR_BGR2GRAY))
    weight = 1 / (1 + (energy / noise**2)**2)
    weighted = cv2.multiply(mean, cv2.merge([weight] * 3))
    average = cv2.blur(weight, kernel)
    return image + cv2.blur(weighted, kernel) - cv2.multiply(image, cv2.merge([average] * 3))


def _response(observed, base, variance, core):
    # Some outlined text is composited with a brightness-dependent opacity.
    # Measure it on flat backgrounds. A constant alpha white logo would
    # brighten black pixels at least as much as it brightens midtones.
    reliable = (variance < 120) & core[None, :, None]
    lift = observed - base
    dark = reliable & (base < 6)
    mid = reliable & (base >= 30) & (base <= 130)
    if dark.sum() < 100 or mid.sum() < 100:
        return None
    peak = float(np.percentile(lift[mid], 70))
    if peak < 18 or np.median(lift[dark]) > peak * .48:
        return None
    shadow = reliable & (base >= 7) & (base <= 15)
    light = reliable & (base >= 140) & (base <= 200)
    slope = np.median(lift[shadow] / base[shadow]) if shadow.sum() >= 100 else peak / 20
    alpha = np.median(lift[light] / (255 - base[light])) if light.sum() >= 100 else peak / 150
    return float(np.clip(slope, .4, 4)), min(peak, 110), float(np.clip(alpha, .08, .55))


def _learn_coverage(patches, support, core, sigma):
    # Approximate the clean colours using only pixels clear of the outline.
    # Give little weight to a sample when a subject crosses that location.
    active = support > 0
    known = np.float32(~active)
    denom = np.maximum(1e-4, cv2.GaussianBlur(known, (0, 0), sigma)[active, None])
    observed = np.float32([p[active] for p in patches])
    base, variance = np.empty_like(observed), np.empty_like(observed)
    for i, patch in enumerate(patches):
        clean = patch * known[..., None]
        base[i] = cv2.GaussianBlur(clean, (0, 0), sigma)[active] / denom
        second = cv2.GaussianBlur(clean * clean, (0, 0), sigma)[active] / denom
        variance[i] = np.maximum(0, second - base[i]**2)
    response = _response(observed, base, variance, core[active])
    if response is None:
        return None
    slope, peak, alpha = response
    coverage = np.zeros((*support.shape, 3), np.float32)
    values = coverage[active]
    for start in range(0, len(values), 24576):
        part = slice(start, start + 24576)
        bg = base[:, part]
        lift = np.clip(np.minimum(slope * bg, alpha * (255 - bg)), 8, peak)
        weight = lift**2 / (variance[:, part] + 100)
        ratios = (observed[:, part] - bg) / lift
        fit = (weight * ratios).sum(0) / (weight.sum(0) + 1)
        for _ in range(2):
            robust = weight / (1 + ((ratios - fit) / .17)**2)
            fit = (robust * ratios).sum(0) / (robust.sum(0) + .12)
        values[part] = np.clip(fit, -.2, 1.16)
    coverage[active] = values
    return coverage, response


class FixedStrokes:
    """Inverse compositing for a bright outline that fades on dark backgrounds."""

    def __init__(self, patches, height):
        self.valid = False
        self.sigma = max(1.25, min(height / 180, patches[0].shape[0] * .08))
        details = np.empty((len(patches), *patches[0].shape), np.float32)
        for i, p in enumerate(patches):
            frame = np.float32(p)
            details[i] = frame - cv2.GaussianBlur(frame, (0, 0), self.sigma)
        template = np.percentile(details, 66, axis=0, overwrite_input=True).astype(np.float32)
        strength = template.max(axis=2)
        ink = np.uint8(strength > 10)
        support = cv2.dilate(ink, None, iterations=max(1, round(self.sigma / 2)))
        if ink.mean() < .01 or support.mean() > .78:
            return
        model = _learn_coverage(patches, support, strength > 15, self.sigma * 1.25)
        if model is None:
            return
        self.coverage, self.response = model
        self.template = template * ink[..., None]
        self.support = support
        self.valid = True
        self._prepare()

    def resize(self, size):
        self.sigma *= size[0] / self.support.shape[1]
        self.coverage = cv2.resize(self.coverage, size)
        self.template = cv2.resize(self.template, size)
        self.support = cv2.resize(self.support, size, interpolation=cv2.INTER_NEAREST)
        self._prepare()

    def _prepare(self):
        self.energy = float(np.sum(self.template**2))
        self.mask = cv2.GaussianBlur(np.float32(self.support), (0, 0), max(.5, self.sigma * .16))
        fringe = cv2.dilate(np.float32(self.support), None, iterations=max(1, round(self.sigma * .75)))
        self.fringe = cv2.GaussianBlur(fringe, (0, 0), max(.6, self.sigma * .42))
        # Reuse the expanded weights for all frames, avoiding strided
        # per-pixel broadcasting in the two full-colour blending passes.
        self.blend = cv2.merge([self.mask] * 3)
        self.fringe = cv2.merge([self.fringe] * 3)
        # Invert I = B + coverage * min(slope*B, peak, alpha*(255-B)).
        # All three branches are monotone. Their maximum inverse picks the
        # right exposure per colour channel without guessing a scene label.
        slope, peak, alpha = self.response
        self.shadow = 1 / (1 + slope * np.maximum(0, self.coverage))
        self.middle = np.where(self.coverage < 0, .7 * self.coverage, self.coverage) * peak
        self.highlight = 1 / (1 - np.maximum(0, self.coverage) * alpha)

    def apply(self, patch):
        src = np.float32(patch)
        detail = src - cv2.GaussianBlur(src, (0, 0), self.sigma)
        if self.energy < 1 or np.sum(detail * self.template) < .075 * self.energy:
            return False
        restored = np.maximum(src * self.shadow, src - self.middle)
        restored = np.maximum(restored, 255 - (255 - src) * self.highlight)
        restored = src + (restored - src) * self.blend
        restored = _guided_detail(restored, max(1, round(self.sigma * .75)), 17)
        restored = _guided_detail(restored, max(2, round(self.sigma * 1.75)), 16)
        cv2.add(src, (restored - src) * self.fringe, dst=patch, dtype=cv2.CV_8U)
        return True
