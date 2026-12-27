"""Ningbo bamboo banner recognition and isometric grid projection."""

from functools import lru_cache

import cv2

from module.jiangnan.recognition.icon_library import foundation_gray, ui_icon


@lru_cache(maxsize=1)
def _exposed_gather_icon():
    # The ridge hides the lower right of the 64×60 foundation template.
    return foundation_gray('gather')[6:38, 4:52]


def find_exposed_bamboo_icon(image, point):
    """Confirm the visible part of a mountain-side icon near a projected tile."""
    template = _exposed_gather_icon()
    if template is None:
        return None
    x, y = map(round, point)
    # The crop starts 28 px left and 24 px above the original center.
    radius = 10
    left, top = x - 28 - radius, y - 24 - radius
    h, w = template.shape
    search = image[top:top + h + 2 * radius, left:left + w + 2 * radius]
    if search.shape[:2] != (h + 2 * radius, w + 2 * radius):
        return None
    gray = cv2.cvtColor(search, cv2.COLOR_RGB2GRAY)
    _, score, _, (mx, my) = cv2.minMaxLoc(cv2.matchTemplate(gray, template, cv2.TM_CCOEFF_NORMED))
    if score >= .90:
        return x + mx - radius, y + my - radius
    return None


@lru_cache(maxsize=1)
def _bamboo_flag_template():
    return cv2.cvtColor(ui_icon('bamboo_flag'), cv2.COLOR_RGB2GRAY)


def find_bamboo_banner(image, tile_center):
    """Find the small bamboo icon at the top of this tile's banner."""
    template = _bamboo_flag_template()
    if template is None:
        return None
    x, y = (round(tile_center[0] - 7), round(tile_center[1] - 220))
    height, width = template.shape
    left, top = max(0, x - width // 2 - 20), max(0, y - height // 2 - 20)
    right, bottom = x + width // 2 + 21, y + height // 2 + 21
    search = image[top:bottom, left:right] if right > left and bottom > top else None
    if search is None or search.shape[0] < height or search.shape[1] < width:
        return None
    gray = cv2.cvtColor(search, cv2.COLOR_RGB2GRAY)
    _, score, _, (mx, my) = cv2.minMaxLoc(cv2.matchTemplate(gray, template, cv2.TM_CCOEFF_NORMED))
    if score >= .84:
        return left + mx + width // 2, top + my + height // 2
    return None


def screen_delta(current, destination):
    """Use the game projection measured from the 1280×720 Ningbo screenshots."""
    x = destination['x'] - current['x']
    y = destination['y'] - current['y']
    return 81.0 * (x + y), 40.32 * (y - x)
