"""Recognize the hot spring and the controls that leave its panels."""

import cv2

from module.base.button import Button
from module.jiangnan.recognition.vision import stable_feature_match


TUNING_AREA = (384, 57, 439, 162)


def pool_point(image, expected, prefer_west=False, tiles=None):
    """Pick open water near the spring entrance, away from bubbles and bathers."""
    from module.jiangnan.recognition.foundation_locator import popup_present
    if image is None or image.shape != (720, 1280, 3):
        return None
    x, y = expected
    if not (150 <= x <= 1100 and 120 <= y <= 570) or popup_present(image, x):
        return None
    from module.jiangnan.recognition.icon_library import ui_icon
    crown = ui_icon('spring_tree')[7:85, 9:143]
    left, top = x+20, y-103
    search = image[top:y+65, left:x+245]
    if search.shape[1] < crown.shape[1] or search.shape[0] < crown.shape[0]:
        return None
    _, score, _, (u, v) = cv2.minMaxLoc(cv2.matchTemplate(search, crown, cv2.TM_CCOEFF_NORMED))
    if score < .67:
        return None
    # The tree is on the eastern bank. Keep the tap west of the bather
    # and away from the completion bubble and the southern parcel.
    cx, cy = left+u-105, top+v+60
    if not (x-76 <= cx <= x-22 and abs(cy-y) <= 45):
        return None
    if tiles is not None:
        # A selected diamond must contain the entire tap jitter. Check both the
        # registered water layer and the live frame, not just the center pixel.
        layer = ui_icon('spring_pool')
        for tx, ty in tiles:
            for dx, dy in ((0, 0), (-24, 0), (24, 0), (0, -12), (0, 12), (-42, 0), (42, 0)):
                px, py = tx+dx, ty+dy
                u, v = 218+px-cx, 143+py-cy
                if not (700 <= px <= 1060 and 175 <= py <= 435
                        and 24 <= u < layer.shape[1]-24 and 24 <= v < layer.shape[0]-24):
                    continue
                water = layer[v-24:v+25, u-24:u+25]
                if cv2.norm(water, cv2.NORM_INF) > 210 or cv2.norm(
                        water, layer[119:168, 194:243], cv2.NORM_L2SQR) >= 6**2*water.size:
                    continue
                live = image[py-24:py+25, px-24:px+25]
                if cv2.norm(live, water, cv2.NORM_L2SQR) < 10**2*water.size:
                    return px, py
        return None
    # The closed spring's 调汤 banner covers the usual tap. Move west
    # within the same pool, keeping the whole clearance square on water.
    for px in ((cx - 54, cx) if prefer_west else (cx, cx - 54)):
        clearance = image[cy-24:cy+25, px-24:px+25]
        if clearance.shape[:2] != (49, 49):
            continue
        # The native pool layer is registered to the tree. Require clear
        # water across the whole jitter area, including the banner's pole.
        u, v = 218+px-cx, 143
        water = ui_icon('spring_pool')[v-24:v+25, u-24:u+25]
        if cv2.norm(clearance, water, cv2.NORM_L2SQR) < 10**2 * water.size:
            return px, cy
    return None


def match(image, name, area, similarity):
    if image is None or image.shape[:2] != (720, 1280):
        return None
    x1, y1, x2, y2 = area
    from module.jiangnan.recognition import text as labels
    key = 'activities/hot_spring/' + name
    if key in labels.LABELS:
        return labels.center(labels.locate(image, key, area))
    from module.jiangnan.recognition.icon_library import ui_icon
    template = ui_icon(name)
    score, (x, y), _, _ = stable_feature_match(
        image[y1:y2, x1:x2], template, gray_weight=.7,
    )
    if score < similarity:
        return None
    height, width = template.shape[:2]
    return x1 + x + width // 2, y1 + y + height // 2


def visible(image):
    return match(image, 'recipe_tab', (1202, 224, 1264, 406), .86) is not None


def close_control(image):
    if match(image, 'tuning', TUNING_AREA, .86) is not None:
        point = match(image, 'tuning_close', (383, 0, 438, 55), .88)
        label = 'HOT_SPRING_CLOSE_TUNING'
    else:
        point = match(image, 'close_button', (1175, 565, 1260, 705), .88)
        label = 'HOT_SPRING_CLOSE'
    if point is None:
        return None
    x, y = point
    return Button(area=(), color=(), button=(x - 4, y - 4, x + 5, y + 5), name=label)
