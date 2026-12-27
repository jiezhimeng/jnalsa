"""Visual confirmation of map translation shared across city routes."""
import math

import cv2
import numpy as np


def measure_pan(before, after, expected=(0, 0), tolerance=22):
    """Track translation using independent, agreeing terrain patches."""
    if (before is None or after is None or before.shape != after.shape
            or before.shape != (720, 1280, 3)):
        return None
    old = cv2.cvtColor(before, cv2.COLOR_RGB2GRAY)
    new = cv2.cvtColor(after, cv2.COLOR_RGB2GRAY)
    dx, dy = map(round, expected)
    shift = _sample_pan(old, new, dx, dy, tolerance, (218, 373, 528, 683, 838, 993),
                        (92, 188, 284, 380, 476))
    if shift is None and (dx or dy):
        # Shoreline routes can leave most samples over water. Keep patches
        # non-overlapping and require the same independent terrain consensus.
        shift = _sample_pan(old, new, dx, dy, tolerance, range(218, 999, 80), range(92, 503, 80))
    return shift


def _sample_pan(old, new, dx, dy, tolerance, xs, ys):
    entries = []
    for y in ys:
        for x in xs:
            patch = old[y:y + 56, x:x + 72]
            if patch.std() < 9 or cv2.countNonZero(cv2.Canny(patch, 50, 110)) < 65:
                continue
            left = max(210, x + dx - tolerance)
            top = max(85, y + dy - tolerance)
            right = min(1070, x + dx + tolerance + 72)
            bottom = min(558, y + dy + tolerance + 56)
            if right - left < 72 or bottom - top < 56:
                continue
            scores = cv2.matchTemplate(
                new[top:bottom, left:right], patch, cv2.TM_CCOEFF_NORMED,
            )
            _, score, _, (mx, my) = cv2.minMaxLoc(scores)
            if score < .87:
                continue
            scores[max(0, my - 5):my + 6, max(0, mx - 5):mx + 6] = -1
            if score - float(scores.max()) < .045:
                continue
            entries.append((left + mx - x, top + my - y, x, y))
    if not entries:
        return None
    consensus = max((
        [p for p in entries if math.hypot(p[0] - q[0], p[1] - q[1]) <= 4]
        for q in entries
    ), key=len)
    if (len(consensus) < 3 or len(consensus) <= len(entries) / 2
            or len({p[2] for p in consensus}) < 2 or len({p[3] for p in consensus}) < 2):
        return None
    return tuple(float(value) for value in np.median(consensus, axis=0)[:2])
