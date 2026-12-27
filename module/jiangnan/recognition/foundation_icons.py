"""Refine calibrated route coordinates for bamboo and crab fields."""

from functools import lru_cache

import cv2

from module.jiangnan.recognition.icon_library import foundation_gray


def _strokes(gray):
    """Keep locally dark line work and discard slowly changing ground colour."""
    local_background = cv2.GaussianBlur(gray, (0, 0), 7)
    return cv2.threshold(
        cv2.subtract(local_background, gray), 22, 255, cv2.THRESH_BINARY,
    )[1]


@lru_cache(maxsize=1)
def _gather_template():
    return _strokes(foundation_gray('gather'))


def find_foundation_icon_near(image, center, facility, radius=23, threshold=0.74):
    """Match within a small neighborhood of a registered map coordinate."""
    if facility not in ('竹林', '改良农田'):
        return None
    template = _gather_template()
    if template is None:
        return None
    x, y = map(round, center)
    height, width = image.shape[:2]
    h, w = template.shape[:2]
    left, top = max(0, x - radius - w // 2), max(0, y - radius - h // 2)
    right = min(width, x + radius + (w + 1) // 2)
    bottom = min(height, y + radius + (h + 1) // 2)
    if right - left < w or bottom - top < h:
        return None
    search = _strokes(cv2.cvtColor(image[top:bottom, left:right], cv2.COLOR_RGB2GRAY))
    _, score, _, (mx, my) = cv2.minMaxLoc(
        cv2.matchTemplate(search, template, cv2.TM_CCOEFF_NORMED)
    )
    mx, my = left + mx + w // 2, top + my + h // 2
    if score >= threshold and (mx - x) ** 2 + (my - y) ** 2 <= radius ** 2:
        return mx, my, score, 'gather'
    return None
