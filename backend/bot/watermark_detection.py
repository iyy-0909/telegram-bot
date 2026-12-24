"""Find small, persistent corner graphics from a moving sequence, without OCR."""

from bot.watermark_config import Region


def detect_regions(frames):
    """Require stable strokes across time, including the start and end of the clip."""
    import cv2
    import numpy as np

    if len(frames) < 5:
        return []
    height, width = frames[0].shape[:2]
    if min(height, width) < 64 or any(f.shape[:2] != (height, width) for f in frames):
        return []
    gray = np.stack([cv2.cvtColor(f, cv2.COLOR_BGR2GRAY) for f in frames])
    # A still photo and static scenery are not sufficient evidence of a watermark.
    if (gray.std(axis=0) > 10).mean() < 0.085:
        return []
    edges = np.stack([cv2.Canny(f, 55, 145) for f in gray])
    persistent = (edges > 0).mean(axis=0) >= 0.78
    persistent &= (cv2.dilate(edges[0], None) > 0) & (cv2.dilate(edges[-1], None) > 0)
    # Group adjacent glyphs into words, without merging rows of captions.
    gap = max(5, round(width * 0.025))
    grouped = cv2.dilate(persistent.astype("uint8"), np.ones((5, gap), np.uint8))
    _, _, stats, _ = cv2.connectedComponentsWithStats(grouped)
    hits = []
    for x, y, w, h, _ in stats[1:]:
        x, y, w, h = map(int, (x, y, w, h))
        if w < 12 or h < 7 or w > 0.47 * width or h > 0.22 * height or w < 0.65 * h:
            continue
        # Keep detections near the corners and away from centered captions.
        vertical = min(y, height - y - h) / height
        horizontal = min(x, width - x - w) / width
        if vertical > 0.16 or horizontal > 0.14 or (x < width * 0.5 < x + w):
            continue
        strokes = persistent[y:y+h, x:x+w]
        count = int(strokes.sum())
        if count < 25 or not 0.045 <= count / (w*h) <= 0.47:
            continue
        # Discard window frames, single straight lines and irregular scenery.
        if (strokes.sum(axis=1) >= 4).sum() < max(3, h * 0.24):
            continue
        if (strokes.sum(axis=0) >= 2).mean() < 0.30:
            continue
        if np.median(gray[:, y:y+h, x:x+w][:, strokes].std(axis=0)) > 24:
            continue
        pad = max(2, round(min(width, height) * 0.009))
        left, top = max(0, x - pad), max(0, y - pad)
        right, bottom = min(width, x+w+pad), min(height, y+h+pad)
        hits.append((count, Region(x=left/width, y=top/height,
                                   w=(right-left)/width, h=(bottom-top)/height)))
    # Too many small marks are usually UI, a static pattern, or a busy background.
    if len(hits) > 5:
        return []
    return [box for _, box in sorted(hits, key=lambda item: -item[0])]
