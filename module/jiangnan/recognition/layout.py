"""Locate scroll rails with the same native rule at different lengths."""
from functools import lru_cache

import cv2
import numpy as np

from module.jiangnan.recognition.icon_library import ui_icon


@lru_cache(None)
def rule(width, height):
    base = cv2.cvtColor(ui_icon('worker_rule'), cv2.COLOR_RGB2GRAY).T
    return cv2.resize(base, (width, height))


def rails(gray, minimum=.53):
    """Match the horizontal stroke, leaving row spacing to the caller."""
    if not gray.size or gray.shape[0] < 7:
        return np.empty(0, dtype=np.intp)
    peaks = np.zeros(gray.shape[0], np.float32)
    w = gray.shape[1]
    for h in (7, 11, 15):
        if h > len(gray):
            continue
        scores = cv2.matchTemplate(gray, rule(w, h), cv2.TM_CCOEFF_NORMED)[:, 0]
        np.maximum(peaks[h//2:len(peaks)-h//2], scores, out=peaks[h//2:len(peaks)-h//2])
    return np.flatnonzero((peaks >= minimum) &
                          (peaks == cv2.dilate(peaks, np.ones((9, 1), np.uint8)).ravel()))


def divider(patch):
    return len(rails(cv2.cvtColor(patch, cv2.COLOR_RGB2GRAY).T, .43)) > 0


def reward_centers(image):
    """Standard 1–5 card popup. Confirm the entire symmetric series."""
    top = cv2.resize(ui_icon('worker_tax_top')[2:-2, 2:-2], (148, 17))
    scores = cv2.matchTemplate(image[123:157], top, cv2.TM_CCOEFF_NORMED)
    def visible(x):
        return scores[:, x-88:x-60].max() > .60
    xs = tuple(x for x in range(267, 1012, 93) if visible(x))
    if xs and xs[0]+xs[-1] == 1278 and all(b-a == 186 for a, b in zip(xs, xs[1:])):
        return xs
    return ()


def warehouse_rows(image, x1, x2):
    """Return immutable row bounds shared by geometry, names and quantities."""
    gray = cv2.cvtColor(image[:, x1:x2], cv2.COLOR_RGB2GRAY)
    # The upgrade footer also has separators and a vertical stroke.
    # Never let its cost become an inventory number, even during zoom.
    separators = [int(y) for y in rails(gray) if 15 < y <= min(595, len(gray)-15)]

    # Only intervals bounded by two detected separators are rows.
    # Do not synthesize image-edge bounds: 580..720 happens to be close to
    # one row high but belongs to the upgrade/footer area.
    bounds = separators

    rows = []

    for top, bottom in zip(
        bounds[:-1],
        bounds[1:]
    ):

        height = (
            bottom - top
        )

        # 正常资源行约 120 px。
        #
        # 顶部或底部只显示一半的行
        # 会被排除。
        # At the top edge the fixed frame can replace a clipped row's
        # separator. Reject offsets beyond the tracker's 18 px limit.
        if top <= 50 and height < 120 - 18:
            continue
        if 90 <= height <= 145:
            # A real warehouse resource row is split by the long vertical
            # divider shared by the left/right columns.  The footer happens
            # to be row-height too, but has no such divider.
            divider_x = x2 if x1 < image.shape[1] // 2 else x1
            strip = image[
                top + 8:bottom - 8,
                max(0, divider_x - 12):min(image.shape[1], divider_x + 12),
            ]
            if not divider(strip):
                continue
            rows.append((top, bottom))
    return tuple(rows)


def warehouse_special_dividers(image):
    """Find both special group boundaries in the same captured table."""
    from module.logger import logger
    if image is None or image.shape[0] < 580:
        return None
    gray = cv2.cvtColor(image, cv2.COLOR_RGB2GRAY)
    # The updated warehouse has two aligned special groups. Locate both
    # real title labels before accepting their lower separators, so an
    # ordinary resource row cannot masquerade as a special group.
    from module.jiangnan.recognition.text import locate_many
    boxes = locate_many(image, [('logistics/warehouse/special_header', (x, 270, x+200, 580))
                                 for x in (330, 710)])
    headers = [box[1] for box in boxes if box]
    if any(header + 85 >= 595 for header in headers):
        # A clipped title at the bottom is not a legacy pair of goods.
        return None
    if len(headers) == 2 and abs(headers[0] - headers[1]) <= 6:
        aligned = []
        for x, header in zip((340, 720), headers):
            y1, y2 = header + 85, min(header + 125, 595)
            lines = rails(gray[y1:y2, x:x+360], .44)
            if not len(lines):
                return None
            # First row below the thin separator, before the outer frame.
            aligned.append(y1 + int(lines[0]) + 1)
        if abs(aligned[0] - aligned[1]) <= 6:
            logger.attr('WarehouseSpecialAlignedDividers', aligned)
            # Return tea/wine then carving, consistent with legacy callers.
            return tuple(aligned)
        return None
    candidates = []
    for x1, x2, y1, y2 in (
        (720, 1080, 340, 475),
        (340, 700, 460, 580),
    ):
        lines = rails(gray[y1:y2, x1:x2], .44)
        if not len(lines):
            return None
        # A resampled line can peak one pixel off its darkest row.
        rows = set()
        for line in lines:
            y = y1 + int(line)
            rows.add(y - 1 + int(gray[y-1:y+2, x1:x2].mean(axis=1).argmin()))
        candidates.append(sorted(rows))
    # A lower decorative rule can obscure the correct pair. Never
    # infer an aligned layout without the two headers checked above.
    pairs = [(r, l) for r in candidates[0] for l in candidates[1] if 115 <= l-r <= 125]
    if len(pairs) != 1:
        logger.warning(f'Warehouse special row spacing uncertain: {candidates}')
        return None
    right, left = pairs[0]
    logger.attr('WarehouseSpecialDividers', f'right={right}, left={left}')
    return right, left
