"""Register stock plaques to the map and select clear points inside shelves."""

from dataclasses import dataclass
from functools import lru_cache
import re
from typing import Optional

import cv2
import numpy as np

from module.jiangnan.recognition.icon_library import ui_icon
from module.jiangnan.activities.shaoxing_trade_layout import project_cell
from module.jiangnan.core.resource import SHAOXING_MERCHANT_CATEGORIES, SHAOXING_MERCHANT_RESOURCES, SHAOXING_PRODUCT_ALIASES
from module.jiangnan.recognition.ocr import Ocr
from module.jiangnan.recognition.item_match import identify


SCREEN = (720, 1280)
# Reported stock lies above the tile centers, including when the goods sprite
# is rendered behind an actor or an active restocking banner.
PLAQUE_TO_FLOOR = 49
HUD = (
    (0, 0, 242, 145), (335, 0, 945, 39), (1077, 0, 1280, 152),
    (0, 398, 82, 478), (0, 487, 142, 720), (554, 605, 720, 677),
    (835, 566, 1280, 707),
)
SHORTAGE_CARDS_X = tuple(range(439, 840, 100))
RESTOCK_CARDS_X = (456, 576, 696, 816)


@dataclass(frozen=True)
class Shelf:
    plaque: tuple
    point: Optional[tuple]
    stock_area: tuple
    marked: bool
    shelf_id: str
    working: bool = False


@lru_cache(maxsize=1)
def _plaque_templates():
    templates = [ui_icon('stock_label'), ui_icon('stock_label_live')]
    template = templates[0]
    mask = np.ones(template.shape[:2], np.uint8)
    mask[4:-4, 5:-5] = 0
    return templates, mask


def _overlap(a, b):
    return a[0] < b[2] and a[2] > b[0] and a[1] < b[3] and a[3] > b[1]


def _plaque_scores(image):
    templates, mask = _plaque_templates()
    scores = np.fmin.reduce([
        cv2.matchTemplate(image, template, cv2.TM_SQDIFF_NORMED, mask=mask) for template in templates
    ])
    scores[~np.isfinite(scores)] = 1
    return scores


def _plaque_clear(x, y):
    box = (x - 31, y - 19, x + 32, y + 20)
    return not any(_overlap(box, region) for region in HUD)


def stock_plaques(image):
    if image is None or image.shape[:2] != SCREEN:
        return []
    scores = _plaque_scores(image)
    minima = (scores < .19) & (scores == cv2.erode(scores, np.ones((15, 15), np.uint8)))
    centers = []
    for y, x in np.argwhere(minima):
        x, y = int(x), int(y)
        if _plaque_clear(x + 34, y + 22):
            centers.append((x + 34, y + 22))
    return centers


def plaques_near_offset(image, projections, offset):
    """Recheck the small plaque windows in an already registered viewport."""
    if image is None or image.shape[:2] != SCREEN:
        return {}
    templates, _ = _plaque_templates()
    h, w = templates[0].shape[:2]
    dx, dy = offset
    matches = {}
    margin = 5
    for key, (px, py), _ in projections:
        x, y = round(px + dx), round(py + dy)
        left, top = x - 34 - margin, y - 22 - margin
        right, bottom = left + w + 2 * margin, top + h + 2 * margin
        if not (0 <= left and 0 <= top and right <= SCREEN[1] and bottom <= SCREEN[0]):
            continue
        if not _plaque_clear(x, y):
            continue
        score, _, (mx, my), _ = cv2.minMaxLoc(_plaque_scores(image[top:bottom, left:right]))
        if score < .19 and _plaque_clear(left + mx + 34, top + my + 22):
            matches[(left + mx + 34, top + my + 22)] = key
    return matches


def recover_overlapping_plaques(image, centers, offset, matches):
    """Recover a lower label only after independent, intact labels located the camera."""
    if offset is None or len(matches) < 4:
        return {}
    templates, border = _plaque_templates()
    mask = border.copy()
    # The upper neighbour covers one corner and the shortage badge the other.
    mask[:19, :19] = 0
    mask[:16, -14:] = 0
    found = {}
    for key in centers.keys() - set(matches.values()):
        x, y = (round(a + b) for a, b in zip(centers[key], offset))
        if not (37 <= x <= 1242 and 25 <= y <= 694 and _plaque_clear(x, y)):
            continue
        if not any(abs(x - px - 54) <= 3 and abs(y - py - 27) <= 3 for px, py in matches):
            continue
        area = image[y-25:y+26, x-37:x+38]
        score, (dx, dy) = min(
            cv2.minMaxLoc(cv2.matchTemplate(area, t, cv2.TM_SQDIFF_NORMED, mask=mask))[::2]
            for t in templates
        )
        point = (x + dx - 3, y + dy - 3)
        if score < .08 and _plaque_clear(*point):
            found[point] = key
    return found


def match_shelves(plaques, projections):
    """Use only a uniquely supported camera translation to assign shelf IDs."""
    if len(plaques) < 4 or len(projections) < 4:
        return {}
    ids, raw, _ = zip(*projections)
    centers = np.asarray(raw, dtype=np.float32)
    labels = np.asarray(plaques, dtype=np.float32)
    offsets = (labels[:, None, :] - centers).reshape(-1, 2)
    bins, votes = np.unique(np.rint(offsets / 4).astype(np.int32), axis=0, return_counts=True)
    hypotheses = []
    for index in np.argsort(votes)[-12:]:
        shift = bins[index] * 4
        near = offsets[np.max(np.abs(offsets - shift), axis=1) <= 5]
        shift = np.median(near, axis=0)
        if any(np.max(np.abs(shift - other)) <= 5 for _, other, _ in hypotheses):
            continue
        distance = np.max(np.abs(labels[:, None, :] - centers - shift), axis=2)
        values = distance.min(axis=1)
        matches = {
            plaque: ids[index] for plaque, error, index in zip(plaques, values, distance.argmin(axis=1))
            if error <= 5
        }
        hypotheses.append((len(set(matches.values())), shift, matches))
    hypotheses.sort(key=lambda item: item[0], reverse=True)
    support, _, matches = hypotheses[0]
    runner_up = hypotheses[1][0] if len(hypotheses) > 1 else 0
    return matches if support >= 4 and support >= runner_up + 2 else {}


def _clear_floor_point(image, plaque, projection, blocked):
    _, origin, cells = projection
    candidates = []
    for cell in cells:
        dx, dy = project_cell(*cell)
        cx = round(plaque[0] - origin[0] + dx)
        cy = round(plaque[1] - origin[1] + PLAQUE_TO_FLOOR + dy)
        left, top = max(0, cx-36), max(0, cy-24)
        right, bottom = min(1280, cx+37), min(720, cy+25)
        if right-left < 13 or bottom-top < 13:
            continue
        crop = image[top:bottom, left:right]
        y, x = np.ogrid[top:bottom, left:right]
        # Inverse of the indoor 54 x 26.87 projection. Stay in the inner
        # half of each cell, including diagonal boundaries between shelves.
        depth = abs(x-cx)/54. + abs(y-cy)/26.87
        inner = (depth <= .48) & (x >= 12) & (x < 1268) & (y >= 12) & (y < 708)
        clear = np.ones(crop.shape[:2], np.uint8)
        for l, t, r, b in blocked:
            if l < right and r > left and t < bottom and b > top:
                clear[max(t-top, 0):b-top, max(l-left, 0):r-left] = 0
        clear[[0, -1], :] = 0
        clear[:, [0, -1]] = 0
        # Require floor artwork across the entire jitter area. Reject the
        # merchant/customer even if a flat patch of clothing covers the tile.
        tiles = (ui_icon('indoor_floor'), ui_icon('wood_floor'))
        for radius, tolerance in ((7, 14), (5, 18)):
            k = 2*radius+1
            samples = [tile[16-radius:17+radius, 54-radius:55+radius] for tile in tiles]
            error = np.minimum.reduce([cv2.matchTemplate(crop, sample, cv2.TM_SQDIFF)
                                       for sample in samples]) / samples[0].size
            available = cv2.erode(clear, np.ones((k+2, k+2), np.uint8))
            safe = inner & (available > 0)
            safe[radius:-radius, radius:-radius] &= error <= tolerance**2
            if not safe.any():
                continue
            # Prefer the centre if clear, then the widest unobstructed patch.
            distance = cv2.distanceTransform(safe.astype(np.uint8), cv2.DIST_L2, 3)
            rank = np.where(safe, np.where(depth == 0, 40, distance - depth*4), -100)
            j, i = np.unravel_index(rank.argmax(), rank.shape)
            candidates.append((-radius, -rank[j, i], (left+int(i), top+int(j))))
            break
    return min(candidates)[2] if candidates else None



def register_stock_plaques(image, projections):
    if not projections:
        return [], {}
    plaques = stock_plaques(image)
    return plaques, match_shelves(plaques, projections)


def locate_named_plaques(image, plaques, projections, products):
    """Resolve sparse geometry with product labels on the plates themselves."""
    if len(plaques) < 2:
        return {}
    areas = [(x - 29, y - 17, x + 29, y + 1) for x, y in plaques]
    names = _read_confirmed_labels(image, areas, 'SHAOXING_TRADE_POSITION_NAMES')
    centers = {key: center for key, center, _ in projections}
    observed = [(point, name) for point, name in zip(plaques, names)
                if name and name in products.values()]
    if len(observed) < 2:
        return {}
    hypotheses = {}
    for (x, y), name in observed:
        for key, (cx, cy) in centers.items():
            if products.get(key) != name:
                continue
            dx, dy = x - cx, y - cy
            matches = tuple((point, other) for point, label in observed
                            for other, (px, py) in centers.items()
                            if label == products.get(other)
                            and max(abs(point[0] - px - dx), abs(point[1] - py - dy)) <= 5)
            hypotheses[matches] = len(matches)
    best = sorted(hypotheses, key=hypotheses.get, reverse=True)
    if not best or len(best[0]) < 2 or (len(best) > 1 and len(best[0]) == len(best[1])):
        return {}
    matches = dict(best[0])
    return matches if len(set(matches.values())) == len(best[0]) else {}


def plaque_offset(matches, projections):
    if not matches:
        return None
    centers = {key: center for key, center, _ in projections}
    return tuple(map(float, np.median([(x - centers[key][0], y - centers[key][1])
                                      for (x, y), key in matches.items()], axis=0)))


def visible_shelves(image, badges, banners, working, projections, *, include_blocked=False, shelf_ids=None, stairs=(),
                    registration=None):
    plaques, ids = (registration if registration is not None
                    else register_stock_plaques(image, projections))
    if not ids:
        return []
    by_id = {projection[0]: projection for projection in projections}
    banner_areas = []
    for x, y in banners:
        banner_areas.extend(((x - 24, y - 23, x + 27, y + 103), (x - 4, y + 103, x + 7, y + 142)))
    blocked = [*HUD, *banner_areas, *((x - 35, y - 23, x + 36, y + 24) for x, y in plaques)]
    blocked.extend((x - 10, y - 11, x + 11, y + 12) for x, y in badges)
    blocked.extend((x - 48, y - 86, x + 49, y + 87) for x, y in stairs)
    shelves = []
    for (x, y), shelf_id in ids.items():
        if shelf_ids is not None and shelf_id not in shelf_ids:
            continue
        stock = (x - 27, y + 1, x + 28, y + 19)
        is_working = any(abs(x - wx) <= 7 and 70 <= y - wy <= 87 for wx, wy in working)
        if is_working and include_blocked:
            shelves.append(Shelf((x, y), None, stock, False, shelf_id, working=True))
        # A banner crossing the digits can turn a partial count into a zero.
        if is_working or any(_overlap(stock, region) for region in banner_areas):
            continue
        point = _clear_floor_point(image, (x, y), by_id[shelf_id], blocked)
        if point is None and not include_blocked:
            continue
        marked = any(abs(bx - x - 31) <= 10 and abs(by - y + 16) <= 11 for bx, by in badges)
        shelves.append(Shelf((x, y), point, stock, marked, shelf_id))
    return sorted(shelves, key=lambda shelf: (not shelf.marked, (shelf.point or shelf.plaque)[::-1]))


def mapped_completion_points(image, points, projections, shelf_ids, *, registration=None):
    if not points or not shelf_ids:
        return []
    _, matches = (registration if registration is not None
                  else register_stock_plaques(image, projections))
    if not matches:
        return []
    centers = {key: center for key, center, _ in projections}
    dx, dy = plaque_offset(matches, projections)
    anchors = [(x + dx, y + dy) for key, (x, y) in centers.items() if key in shelf_ids]
    return [(x, y) for x, y in points
            if any(abs(x - px) <= 8 and 69 <= py - y <= 87 for px, py in anchors)]


def same_shelf_target(before, after, first, second):
    x0, y0 = first.point
    x1, y1 = second.point
    if (first.shelf_id != second.shelf_id or first.plaque != second.plaque
            or max(abs(x0 - x1), abs(y0 - y1)) > 4):
        return False
    # Recheck the new tap footprint against the native floor, even if
    # shelf registration still agrees while a visitor walks over the tile.
    patch = after[y1-5:y1+6, x1-5:x1+6]
    return patch.shape == (11, 11, 3) and any(
        cv2.norm(patch, ui_icon(key)[11:22, 49:60], cv2.NORM_L2SQR) <= patch.size * 18**2
        for key in ('indoor_floor', 'wood_floor'))


def _read_confirmed_labels(image, areas, name, alphabet=None):
    crops = [image[top:bottom, left:right] for left, top, right, bottom in areas]
    if not crops:
        return []
    enlarged = [cv2.resize(crop, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC) for crop in crops]
    reader = Ocr([(0, 0, 1, 1)] * (2 * len(crops)), alphabet=alphabet, name=name)
    results = [''.join(text.split()) for text in reader.ocr(crops + enlarged, direct_ocr=True)]
    if alphabet is None:
        results = [SHAOXING_PRODUCT_ALIASES.get(text, text) for text in results]
    return [first if first == second else ''
            for first, second in zip(results[:len(crops)], results[len(crops):])]


TRADE_GOODS = tuple(('cargo', n) for n in SHAOXING_MERCHANT_RESOURCES)
TRADE_DEMAND = TRADE_GOODS + tuple(('category', n) for n in SHAOXING_MERCHANT_CATEGORIES)


def _shortage_counts(image):
    """Confirm overprinted quantities without stripping letters from OCR."""
    from module.jiangnan.recognition.text import read_scored
    views = []
    for x in SHORTAGE_CARDS_X:
        raw = image[124:149, x+1:x+40]
        # Lamp artwork intersects the 1 in 10. Isolate the warm dark ink
        # for an independent reading, keeping room for leading digits.
        crop = image[125:148, x-4:x+40]
        rgb = crop.astype(np.int16)
        ink = (np.abs(np.diff(rgb, axis=2) + (8, 3)) <= 4).all(axis=2)
        clean = np.where((ink & (rgb.max(axis=2) < 125))[:, :, None], crop, 170)
        for view in (raw, clean):
            views.extend((view, cv2.resize(view, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)))
    readings = read_scored(views)
    counts = []
    for i in range(0, len(readings), 4):
        votes = [s for s, score in readings[i:i+4]
                 if score >= .95 and re.fullmatch(r'[1-9][0-9]{0,3}', s)]
        counts.append(votes[0] if len(votes) >= 2 and len(set(votes)) == 1 else '')
    return counts


def read_shortage_quantities(image):
    labels = [identify(image[68:150, x-42:x+42], TRADE_DEMAND, (70, 68, 72))
              for x in SHORTAGE_CARDS_X]
    counts = _shortage_counts(image)
    needed = {}
    unresolved = len(counts) != len(labels)
    for x, hit, count in zip(SHORTAGE_CARDS_X, labels, counts):
        if hit and re.fullmatch(r'[1-9][0-9]{0,3}', count):
            needed[hit.name] = needed.get(hit.name, 0) + int(count)
        elif hit or count.strip() or identify(
                image[68:150, x-42:x+42], TRADE_DEMAND, (70, 68, 72), minimum=.65, margin=0):
            # An ambiguous icon may still be an occupied demand card.
            unresolved = True
    return {name: amount for name, amount in needed.items() if amount}, bool(needed) and not unresolved


def read_shelf_products(image, shelves):
    areas = [(x - 29, y - 17, x + 29, y + 1) for x, y in (shelf.plaque for shelf in shelves)]
    names = _read_confirmed_labels(image, areas, 'SHAOXING_TRADE_SHELF_NAMES')
    return [name if name in SHAOXING_MERCHANT_RESOURCES else '' for name in names]


def selected_restock_product(image):
    from module.jiangnan.recognition.icon_library import ui_icon
    frame = ui_icon('stock_selected')
    selected = []
    for x in RESTOCK_CARDS_X:
        patch = image[178:306, x-59:x+59]
        rim = np.ones(frame.shape[:2], np.uint8)
        rim[6:-6, 6:-6] = 0
        score = cv2.matchTemplate(patch, frame, cv2.TM_SQDIFF_NORMED, mask=rim)
        if cv2.minMaxLoc(score)[0] < .116:
            selected.append(x)
    if len(selected) != 1:
        return None
    x = selected[0]
    hit = identify(image[182:303, x-57:x+57], TRADE_GOODS, (116, 114, 118))
    return hit.name if hit else None


def read_restock_inventory(image):
    """Read merchant warehouse counts under the goods on the 上架货物 panel."""
    icons = [identify(image[182:303, x-57:x+57], TRADE_GOODS, (116, 114, 118))
             for x in RESTOCK_CARDS_X]
    names = [hit.name if hit else '' for hit in icons]
    counts = _read_confirmed_labels(
        image, [(x - 43, 334, x + 43, 362) for x in RESTOCK_CARDS_X],
        'SHAOXING_RESTOCK_WAREHOUSE_COUNTS', alphabet='0123456789',
    )
    return {name: int(count) for name, count in zip(names, counts)
            if name in SHAOXING_MERCHANT_RESOURCES and names.count(name) == 1
            and re.fullmatch(r'[0-9]{1,5}', count)}


def read_stock(image, shelves, cache=None):
    if not shelves:
        return []
    if cache is None:
        cache = {}
    crops = [image[y0:y1, x0:x1] for x0, y0, x1, y1 in (shelf.stock_area for shelf in shelves)]
    keys = [crop.tobytes() for crop in crops]
    pending = {key: crop for key, crop in zip(keys, crops) if key not in cache}
    if not pending:
        return [cache[key] for key in keys]
    copies = [cv2.resize(crop, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC) for crop in pending.values()]
    reader = Ocr([(0, 0, 1, 1)] * (2 * len(pending)), alphabet='0123456789/', name='SHAOXING_TRADE_STOCK')
    values = reader.ocr(list(pending.values()) + copies, direct_ocr=True)
    for key, first, second in zip(pending, values[:len(pending)], values[len(pending):]):
        match = re.fullmatch(r'(\d{1,4})/(\d{1,4})', first.strip())
        if not match or first.strip() != second.strip():
            cache[key] = None
            continue
        count, capacity = map(int, match.groups())
        cache[key] = (count, capacity) if 0 <= count <= capacity and capacity else None
    return [cache.get(key) for key in keys]
