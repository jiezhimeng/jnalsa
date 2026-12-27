import cv2
import numpy as np

from module.base.button import Button
from module.jiangnan.recognition.foundation_icons import find_foundation_icon_near
from module.jiangnan.production.field_navigation import drag_start_point, in_flag_corridor


TEMPLATE_NAMES = ('level_one_card', 'level_four_card', 'anchor_bridge')


def field_offset(origin, target):
    col = target[0] + target[2] / 2 - origin[0] - origin[2] / 2
    row = target[1] + target[3] / 2 - origin[1] - origin[3] / 2
    return 80.8 * (col - row), 40.4 * (col + row)


def project_fields(origin, offsets):
    return {plot_id: (origin[0] + dx, origin[1] + dy)
            for plot_id, (dx, dy) in offsets.items()}


def align_origin(image, origin, offsets, min_matches=2):
    corrections = []
    for center_x, center_y in project_fields(origin, offsets).values():
        if not (145 < center_x < 1010 and 32 < center_y < 536):
            continue
        match = find_foundation_icon_near(image, (center_x, center_y), '改良农田', radius=16)
        if match is not None:
            corrections.append((match[0] - center_x, match[1] - center_y))
    if len(corrections) < min_matches:
        return None
    cluster = max(([other for other in corrections
                    if max(abs(value - expected) for value, expected in zip(other, shift)) <= 7]
                   for shift in corrections), key=len)
    if len(cluster) < min_matches or len(cluster) * 2 <= len(corrections):
        return None
    dx, dy = np.median(cluster, axis=0)
    return origin[0] + float(dx), origin[1] + float(dy)


def _template(name):
    from module.jiangnan.recognition.icon_library import ui_icon
    return ui_icon(name)


def load_templates():
    for name in TEMPLATE_NAMES:
        _template(name)


def confirm_search_anchor(image, arrow, offsets):
    if arrow is None:
        return None
    bridge = _template('anchor_bridge')
    # The selector arrow bobs vertically while the map and the bridge stay fixed.
    for adjustment in (0, 16, -16):
        origin = align_origin(
            image, (arrow[0], arrow[1] + 80 + adjustment), offsets, min_matches=3,
        )
        if origin is None:
            continue
        center_x, center_y = map(round, origin)
        zone = image[center_y + 10:center_y + 73, center_x + 242:center_x + 338]
        if (zone.shape[0] >= bridge.shape[0] and zone.shape[1] >= bridge.shape[1]
                and cv2.matchTemplate(zone, bridge, cv2.TM_CCOEFF_NORMED).max() >= .76):
            return origin
    return None


def farm_card_level(image, slot):
    """The two improved farm cards have identical text except for quantity."""
    if image is None or image.shape != (720, 1280, 3) or not 0 <= slot < 15:
        return None
    x, y = 399 + slot % 5 * 157, 203 + slot // 5 * 195
    zone = image[y - 48:y + 48, x - 69:x + 69]
    one, four = (cv2.matchTemplate(zone, _template(name), cv2.TM_CCOEFF_NORMED).max()
                 for name in ('level_one_card', 'level_four_card'))
    if four >= .86 and four - one >= .12:
        return '4'
    if one >= .86 and one - four >= .12:
        return '1'
    return None


def level_one_panel(image):
    from module.jiangnan.recognition.text import locate
    return (image.shape == (720, 1280, 3) and
            locate(image, 'production/songjiang_crab_field/level_one_label', (200, 596, 320, 660)) is not None)


def level_one_card(image):
    if image.shape != (720, 1280, 3):
        return None
    level_one, level_four = (_template(name) for name in ('level_one_card', 'level_four_card'))
    matches = []
    for center_y in (203, 398, 593):
        for center_x in (399, 556, 713, 870, 1027):
            zone = image[center_y - 48:center_y + 48, center_x - 69:center_x + 69]
            _, one, _, location = cv2.minMaxLoc(cv2.matchTemplate(zone, level_one, cv2.TM_CCOEFF_NORMED))
            four = cv2.matchTemplate(zone, level_four, cv2.TM_CCOEFF_NORMED).max()
            if one >= .86 and one - four >= .12:
                matches.append((center_x - 69 + location[0] + level_one.shape[1] // 2,
                                center_y - 48 + location[1] + level_one.shape[0] // 2))
    if len(matches) == 1:
        return point_button(matches[0], 'SONGJIANG_LEVEL_ONE_FARM_CARD', radius=8)
    return None


def is_small_crop_panel(image, crop="vegetables"):
    if image.shape != (720, 1280, 3):
        return False
    recipe = {
        'vegetables': ('small_rice', (425, 50, 599, 110)),
        'cotton': ('small_cotton', (804, 50, 1015, 110)),
    }.get(crop)
    if recipe is None:
        return False
    from module.jiangnan.recognition.text import locate_many
    group = 'production/songjiang_crab_field/'
    return all(locate_many(image, [(group + recipe[0], recipe[1]),
                                   (group + 'level_one_label', (200, 596, 320, 660))]))


def point_button(point, name, radius=4):
    center_x, center_y = map(round, point)
    return Button(area=(), color=(), name=name, button=(
        center_x - radius, center_y - radius, center_x + radius, center_y + radius,
    ))
