"""Conservative, local chat layout detection. No OCR, image uploads or text logs."""

from dataclasses import dataclass

from bot.logger import logger
from bot.qr_filter import default_image_reader, should_scan_file


# Work at phone UI scale so offsets are independent of the source pixel density.
_WIDTH = 420


@dataclass(frozen=True)
class _Bubble:
    top: int
    bottom: int
    width: int
    right: bool
    inset: int
    avatar: bool


def _has_avatar(gray, x, y, width, right):
    """Look for a small, distinct block immediately outside the anchored edge."""
    import numpy as np

    side = gray[:, x + width:] if right else gray[:, :x][:, ::-1]
    if not 45 <= side.shape[1] <= 96:
        return False
    # Skip the bubble tail and compare against the gap above the avatar.
    patch = side[y + 4:y + 34, 13:43]
    above = side[max(0, y - 10):y - 3, 13:43]
    if y < 10 or patch.size < 600:
        return False
    delta = np.abs(patch.astype("int16") - np.median(above))
    return bool(np.mean(delta > 26) >= 0.40)


def _bubbles(gray):
    import cv2
    import numpy as np

    # Find connected flat fills separated by edges. Text makes holes inside a
    # fill, so a solid rectangle or a panel filled with a photo will not pass.
    smooth = cv2.GaussianBlur(gray, (3, 3), 0)
    gradient = cv2.morphologyEx(smooth, cv2.MORPH_GRADIENT, None)
    flat = cv2.morphologyEx(cv2.inRange(gradient, 0, 6), cv2.MORPH_OPEN, None)
    _, labels, stats, _ = cv2.connectedComponentsWithStats(flat, connectivity=4)
    xs, ys, widths, heights, areas = stats.T
    candidates = np.flatnonzero(
        (widths >= 44) & (widths <= 352) & (heights >= 24) & (heights <= 240)
        & (widths >= heights * 0.9) & (areas > widths * heights * 0.27)
    )
    for index in candidates:
        if index == 0:
            continue
        x, y, w, h, _ = map(int, stats[index])
        left, right = x, _WIDTH - x - w
        if min(left, right) > 96:
            continue
        if min(left, right, y, len(gray) - y - h) < 3:
            continue
        region = gray[y:y+h, x:x+w]
        fill = np.median(region[labels[y:y+h, x:x+w] == index])
        # The bubble should contrast with the adjacent background on both
        # sides of the row, even for white on light-grey chat themes.
        mid = slice(x + w // 4, x + 3 * w // 4)
        if any(np.median(np.abs(row.astype("int16") - fill)) < 7 for row in (
            gray[y-3, mid], gray[y+h+2, mid],
        )):
            continue
        ink = np.abs(region[4:-4, 5:-5].astype("int16") - fill) > 35
        if not 0.025 <= ink.mean() <= 0.54:
            continue
        # Require separated strokes distributed along a line, not a border
        # around a blank card, progress bar or solid swatch.
        transitions = np.count_nonzero(ink[:, 1:] != ink[:, :-1], axis=1)
        if np.count_nonzero(transitions >= 5) < 4 or ink.any(axis=0).mean() < 0.30:
            continue
        # Long messages can be nearly centered. A single adjacent avatar
        # resolves the direction without admitting centered buttons or cards.
        on_right = right < left
        avatar = _has_avatar(gray, x, y, w, on_right)
        if abs(left - right) < 34:
            if avatar == _has_avatar(gray, x, y, w, not on_right):
                continue
            if not avatar:
                on_right = not on_right
                avatar = True
        yield _Bubble(y, y + h, w, on_right, right if on_right else left, avatar)


def _matches_conversation(rows):
    # Multiple text bubbles must share stable left/right anchors. One-sided
    # runs need repeated avatars to distinguish them from lists and articles.
    for i, first in enumerate(rows):
        group = [first]
        anchors = {first.right: first.inset}
        for row in rows[i+1:]:
            if row.top - group[-1].bottom > 185:
                break
            if row.top < group[-1].bottom - 2:
                continue
            if abs(anchors.get(row.right, row.inset) - row.inset) > 10:
                continue
            anchors[row.right] = row.inset
            group.append(row)
            avatars = sum(b.avatar for b in group)
            both_sides = len(anchors) == 2
            if len(group) == 2 and both_sides and avatars == 2:
                return True
            if len(group) >= 3 and (both_sides or avatars >= 3):
                widths = [b.width for b in group]
                if max(widths) - min(widths) >= 22:
                    return True
    return False


def looks_like_chat(image):
    import cv2

    if image is None or image.size == 0:
        return False
    height, width = image.shape[:2]
    if width < 150 or height < max(100, width * 0.42):
        return False
    # Bound work for scrolling screenshots without shrinking their bubbles.
    top = max(0, (height - 5 * width) // 2)
    crop = image[top:top + 5 * width]
    scaled = cv2.resize(crop, (_WIDTH, round(len(crop) * _WIDTH / width)),
                        interpolation=cv2.INTER_AREA if width >= _WIDTH else cv2.INTER_LINEAR)
    gray = cv2.cvtColor(scaled, cv2.COLOR_BGR2GRAY)
    return _matches_conversation(sorted(_bubbles(gray), key=lambda row: row.top))


def find_chat_screenshot_files(file_paths):
    matches = []
    for path in file_paths or ():
        if not should_scan_file(path):
            continue
        try:
            if looks_like_chat(default_image_reader(path)):
                matches.append(str(path))
        except Exception as exc:
            # One unreadable file must not prevent delivery of the other media.
            logger.warning(f"聊天截图检测失败，保留图片 | {type(exc).__name__}")
    return matches
