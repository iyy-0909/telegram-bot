"""Borrow uncovered pixels from a recent, motion-aligned patch of the same shot."""
from collections import deque

import cv2
import numpy as np


def _maximum_channel(error):
    blue, green, red = cv2.split(error)
    return cv2.max(cv2.max(blue, green), red)


class StrokeHistory:
    def __init__(self, mask):
        self.mask = np.float32(mask)
        self.clear = np.float32(self.mask < .01)
        h, w = self.mask.shape
        scale = min(.5, 448 / max(w, h))
        self.size = max(1, round(w * scale)), max(1, round(h * scale))
        self.grid = np.indices((h, w), dtype=np.float32)[::-1].transpose(1, 2, 0).copy()
        self.frames = deque(maxlen=5)

    def reset(self):
        self.frames.clear()

    def apply(self, patch, seconds):
        if seconds is None or min(self.size) < 12:
            self.reset()
            return
        gray = cv2.cvtColor(cv2.resize(patch, self.size, interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
        if self.frames:
            last, thumbnail, _ = self.frames[-1]
            if not 0 < seconds - last <= .22 or cv2.mean(cv2.absdiff(gray, thumbnail))[0] > 30:
                self.reset()
        while self.frames and seconds - self.frames[0][0] > .18:
            self.frames.popleft()
        # A few frames of displacement can uncover a stroke. Never feed
        # previously borrowed pixels back into the next motion estimate.
        reference = self.frames[0] if self.frames else None
        if not self.frames or seconds - self.frames[-1][0] >= .03:
            self.frames.append((seconds, gray, patch.copy()))
        if reference is None:
            return
        _, old_gray, old = reference
        change = cv2.mean(cv2.absdiff(gray, old_gray))[0]
        if not 1 < change < 38:
            return
        flow = cv2.calcOpticalFlowFarneback(gray, old_gray, None, .5, 3, 13, 3, 5, 1.2, 0)
        h, w = gray.shape
        height, width = self.mask.shape
        flow *= (width / w, height / h)
        coords = self.grid + cv2.resize(flow, (width, height))
        clear = cv2.remap(self.clear, coords, None, cv2.INTER_LINEAR)
        # All four interpolation taps must be inside the frame and free of ink.
        usable = (clear > .999) & (self.mask > 0)
        if not usable.any():
            return
        aligned = cv2.remap(old, coords, None, cv2.INTER_LINEAR)
        error = cv2.absdiff(patch, aligned)
        # Reject disocclusions and ghost edges even if the global shot matches.
        local = _maximum_channel(cv2.blur(error, (5, 5)))
        usable &= (local < 24) & (_maximum_channel(error) < 38)
        # Gather only accepted pixels once. Boolean indexing each colour
        # array separately repeatedly scans the entire watermark region.
        indices = np.nonzero(usable)
        opacity = self.mask[indices] * (1 - np.float32(local[indices]) / 24) * .8
        current = patch[indices]
        patch[indices] = np.rint(current + (np.float32(aligned[indices]) - current) * opacity[:, None])
