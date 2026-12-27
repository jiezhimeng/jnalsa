"""Read visible city names once per capture and verify their coordinates."""
import cv2
import numpy as np

from module.jiangnan.assets import ALLOCATION_DESTINATION_CHECK, CITY_LIST_CHECK
from module.jiangnan.core.city_metadata import KNOWN_CITIES
from module.jiangnan.core.frame import recognize_frame
from module.jiangnan.recognition.text import read_lines
from module.logger import logger


# 城市列表固定字体在当前 PP-OCR 模型下会稳定地产生这些结果。
# 这里只收录日志中反复出现且指向唯一城市的误识别，避免放宽通用
# 相似度后把其他城市猜错。
CITY_OCR_ALIASES = {
    '山县': '江宁县',
    '山芸': '江宁县',
    '山门县': '江宁县',
    '山玄': '鸡鸣山',
    '日当琪': '白雪镇',
    '给六府': '绍兴府',
    '标影奇': '棕影岛',
}


def read_names(crops):
    allowed = set(KNOWN_CITIES).union(CITY_OCR_ALIASES)
    return [(CITY_OCR_ALIASES.get(name, name), score)
            for name, score in read_lines(crops, allowed)]


def _on_page(image, check):
    from module.jiangnan.recognition.text import locate
    x1, y1, x2, y2 = check.area
    return locate(image, check.key, (x1-3, y1-3, x2+3, y2+3)) is not None


def _overview_positions(image):
    # The two columns are fixed but rows can stop between scroll steps.
    for x in (253, 703):
        strip = cv2.cvtColor(image[157:675, x-37:x+37], cv2.COLOR_RGB2GRAY)
        rows = np.flatnonzero((strip < 92).sum(axis=1) >= 5) + 157
        for group in np.split(rows, np.flatnonzero(np.diff(rows) > 3) + 1):
            if 16 <= len(group) <= 26 and group[-1] - group[0] <= 25:
                yield x, int(group[0] + group[-1] + 1) // 2


def aligned_overview_areas(image, areas):
    """Adjust the whole grid only when rows in both columns agree."""
    if image is None or image.shape[:2] != (720, 1280):
        return areas
    offsets = []
    for x, y in _overview_positions(image):
        matches = [(t+b)//2 for l, t, r, b in areas
                   if l <= x < r and abs(y-(t+b)//2) <= 32]
        if len(matches) == 1:
            offsets.append((x, matches[0], y-matches[0]))
    if len({x for x, _, _ in offsets}) < 2 or len({y for _, y, _ in offsets}) < 2:
        return areas
    shifts = [delta for _, _, delta in offsets]
    if max(shifts) - min(shifts) > 6:
        return areas
    dy = round(float(np.median(shifts)))
    return [(l, t+dy, r, b+dy) for l, t, r, b in areas]


def _read_labels(image):
    if image.shape[:2] != (720, 1280):
        return None
    try:
        overview = _on_page(image, CITY_LIST_CHECK)
    except (RuntimeError, ValueError, OSError) as exc:
        logger.warning(f'City list title OCR unavailable: {exc}')
        return None
    if overview:
        positions = list(_overview_positions(image))
        if not positions or len(positions) > 8:
            return None
        width, scale = 42, 1.0
    else:
        try:
            if not ALLOCATION_DESTINATION_CHECK.match(image, offset=(3, 3)):
                return None
        except (RuntimeError, ValueError, OSError) as exc:
            logger.warning(f'Destination title OCR unavailable: {exc}')
            return None
        positions = [(x, y) for y in (226, 396, 566) for x in (412, 563, 714, 865, 1016)]
        width, scale = 48, 1.1
    crops = [image[y-16:y+16, x-width:x+width] for x, y in positions]
    try:
        names = read_names(crops)
    except (RuntimeError, ValueError, OSError) as exc:
        logger.warning(f'City OCR unavailable: {exc}')
        return None
    unique = {}
    for (name, score), (x, y) in zip(names, positions):
        if name:
            unique[name] = None if name in unique else (x, y, score)
    return scale, {name: pos for name, pos in unique.items() if pos}


def visible_cities(device, minimum=.90, overview=False):
    page = recognize_frame(device, _read_labels)
    if not page or (overview and page[0] != 1.0):
        return {}
    return {name: pos for name, pos in page[1].items() if pos[2] >= minimum}


def overview_origin(device, configured, columns, step):
    anchors = []
    for name, (x, y, _) in visible_cities(device, overview=True).items():
        if name not in configured:
            continue
        row, column = configured[name]
        if column not in (0, 1) or columns[column] != x:
            return None
        anchors.append((y - row * step, row))
    if len({row for _, row in anchors}) < 2:
        return None
    offsets = [offset for offset, _ in anchors]
    if max(offsets) - min(offsets) <= 15:
        return float(np.median(offsets))
    return None
