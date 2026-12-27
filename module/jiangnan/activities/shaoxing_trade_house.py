"""绍兴府越州商行：迎客结算、地基缺货扫描与补货派工。"""
from collections import defaultdict
from datetime import datetime, timedelta
import re
from time import monotonic

import cv2
import numpy as np

from module.jiangnan.core import gestures
from module.base.button import Button
from module.jiangnan.activities.shaoxing_trade_layout import (
    DEFAULT_SHELF_LEVEL, LEVEL_BY_CAPACITY, SHELF_LEVELS, load_layout, project_cell,
    shelf_bonuses, shelf_projections, update_shelf_levels,
)
from module.jiangnan.activities.shaoxing_trade_vision import (
    HUD, PLAQUE_TO_FLOOR, locate_named_plaques, mapped_completion_points, plaque_offset, plaques_near_offset, read_restock_inventory,
    read_shelf_products, read_shortage_quantities, read_stock, register_stock_plaques, same_shelf_target,
    recover_overlapping_plaques, visible_shelves, selected_restock_product,
)
from module.jiangnan.core.building import JiangnanBuilding
from module.jiangnan.core.resource import SHAOXING_MERCHANT_CATEGORY_BY_PRODUCT
from module.jiangnan.logistics.inventory_state import JiangnanInventoryState
from module.jiangnan.production.farm_production import JiangnanFarmProduction
from module.jiangnan.recognition.ocr import Ocr
from module.jiangnan.residents.resident_selection import resident_is_arranged
from module.logger import logger


AREAS = {
    'empty_purchase_notice': (375, 290, 870, 399),
    'empty_purchase_ok': (535, 470, 765, 550),
    'empty_purchase_backdrop': (18, 566, 102, 700),
    'no_manager_notice': (375, 312, 885, 377),
    'no_manager_ok': (535, 470, 765, 550),
    'city_flag': (560, 205, 718, 408),
    'city_lot': (555, 411, 726, 550),
    'enter': (652, 434, 804, 492),
    'exit': (652, 434, 804, 492),
    'shop': (12, 493, 136, 621),
    'leave': (1197, 648, 1251, 701),
    'shop_menu': (108, 240, 360, 428),
    # The menu slides in from the left. Match the button inside its settled slot.
    'foundation_on': (372, 234, 444, 431),
    'foundation_off': (372, 234, 444, 431),
    'foundation_gear': (9, 400, 82, 478),
    'abnormal_option': (20, 242, 127, 286),
    'shortage_option': (23, 289, 126, 328),
    'decor_option': (20, 334, 127, 376),
    'shortage_arrow_closed': (607, 5, 672, 37),
    'shortage_arrow_open': (607, 190, 672, 223),
    'shortage_overview_title': (380, 10, 900, 57),
    'open': (558, 605, 720, 676),
    'confirm': (616, 607, 797, 666),
    'ready': (380, 390, 975, 447),
    'customers': (201, 65, 289, 362),
    'customers_closing': (120, 120, 300, 375),
    'customer_count': (490, 65, 905, 133),
    'receiving': (20, 569, 98, 702),
    'settlement': (220, 68, 309, 357),
    'claim': (904, 584, 1077, 646),
    'accept': (490, 516, 787, 600),
    'accept_large': (450, 593, 830, 685),
    'cooldown': (79, 46, 179, 89),
    'shelf_restock': (534, 473, 746, 540),
    'shelf_swap': (534, 473, 746, 540),
    'shelf_speedup': (556, 125, 722, 201),
    'shelf_speedup_frame': (304, 73, 398, 145),
    # The title is centered with a variable-width quantity, e.g. 上架货物(0/50).
    'stock_title': (490, 109, 720, 158),
    'stock_confirm': (552, 592, 742, 648),
    'stock_confirm_disabled': (552, 592, 742, 648),
    'manager': (209, 151, 306, 422),
}
SCAN_LIMIT = 16
STOCK_PANELS = ('manager', 'stock_title', 'shelf_restock', 'shelf_swap')
STOCK_PANEL_CLOSE = (1151, 453)
CUSTOMERS_CLOSE = (1151, 453)
RESTOCK_PANELS = (*STOCK_PANELS, 'shelf_speedup')
SHOP_PAGES = ('shop', 'receiving', 'settlement', 'accept', 'customers')
SERVING_RESULTS = {
    'empty_purchase': '本次顾客未购物，未产生收益，待备货后再迎客',
    'served': '已领取迎客收益',
    'cooldown': '下一批顾客尚未到达',
    'waiting_stock': '等待备齐顾客所需货物',
    'restock_only': '仅巡查补货',
    'rich_waiting_stock': '下一波仅1位顾客，等待备齐货物',
    'served_rich_waiting_stock': '已领取迎客收益，下一波仅1位顾客，等待备齐货物',
    'rich_count_unconfirmed': '下一波人数未确认，等待复查',
}
RICH_RESTOCK_RESULTS = ('rich_waiting_stock', 'served_rich_waiting_stock')
RESTOCK_SETTINGS = (('abnormal_option', True), ('shortage_option', True), ('decor_option', False))
SHORTAGE_OVERVIEW = ('shortage_arrow_open', 'shortage_overview_title')
GLOBAL_RESTOCK_BUFFER = timedelta(minutes=2)


def added_sellable_units(placed, added, bonus=0, *, level=DEFAULT_SHELF_LEVEL):
    capacity, base_sale = SHELF_LEVELS[level]

    def sellable(stock):
        return min(stock, min(stock, capacity) * base_sale // capacity + bonus)
    return sellable(placed + added) - sellable(placed)


def observe_shelf_level(observations, key, amount):
    """Reuse the stock reader's two matching OCR passes. Conflicts stay unresolved for this scan."""
    if observations is None or amount is None:
        return
    count, capacity = amount
    level = LEVEL_BY_CAPACITY.get(capacity)
    if level and 0 <= count <= capacity:
        if observations.setdefault(key, level) != level:
            observations[key] = None


def credit_restock_quantity(remaining, product, sellable):
    """Allocate sellable units to specific goods before category demand."""
    for demand in (product, SHAOXING_MERCHANT_CATEGORY_BY_PRODUCT.get(product)):
        if demand in remaining and sellable:
            used = min(remaining[demand], sellable)
            sellable -= used
            remaining[demand] -= used
            if not remaining[demand]:
                del remaining[demand]
STOCK_SHORTAGE_MESSAGES = ('库存不足', '仓库库存不足', '货物不足', '物资不足', '库存不够', '货物不够')


def customer_count(text):
    text = re.sub(r'\s+', '', text).rstrip('。')
    match = re.fullmatch(r'即[将將]抵[达達]([0-9]{1,2}|[一二两兩三四五六七八九十])位[顾顧]客的[采採][购購]需求',
                         text)
    if not match:
        return None
    raw = match.group(1)
    if raw.isdigit():
        return int(raw)
    return dict(zip('一二两兩三四五六七八九十', (1, 2, 2, 2, 3, 4, 5, 6, 7, 8, 9, 10)))[raw]


def _template(name):
    from module.jiangnan.recognition.icon_library import ui_icon
    return ui_icon(name)


def _yes_buttons(image, area, name):
    from module.jiangnan.recognition.controls import action
    from module.jiangnan.recognition.text import read_lines
    l, t, r, b = area
    # Smaller button candidates can split the wide acknowledgement into
    # two blank halves and suppress the real center containing 是.
    sizes = [(204, 58)]
    if name != 'empty_purchase_ok':
        sizes.extend([(118, 52), (88, 42), (137, 48), (164, 53), (72, 67)])
    boxes = action(image, (l-55, t-28, r+55, b+28), sizes)
    points = [((x+right)//2, (y+bottom)//2) for x, y, right, bottom in boxes
              if 2*l <= x+right <= 2*r and 2*t <= y+bottom <= 2*b]
    lines = [image[y-17:y+17, x-17:x+17] for x, y in points]
    return [point for point, (word, _) in zip(points, read_lines(lines, {'是'})) if word]


def _matches(image, name, area, threshold):
    if image is None or image.shape[:2] != (720, 1280):
        return []
    left, top, right, bottom = area
    from module.jiangnan.recognition import text as labels
    key = 'activities/shaoxing_trade_house/' + name
    if name == 'ready':
        # The status is one continuous sentence, not a standalone label.
        # The button below also says 开门迎客 when goods are missing.
        rows = [image[top:bottom, left:right], image[top+9:bottom-6, left+10:right-10]]
        expected = '大人已为完美接待准备充分可开门迎客'
        readings = labels.read_lines(rows, {expected}, minimum=.95)
        if all(word == expected for word, _ in readings):
            return [((left + right) // 2, (top + bottom) // 2)]
        return []
    if name == 'shop':
        rows = [image[493:557, 12:136], image[557:621, 12:136]]
        words = [word for word, _ in labels.read_lines(rows)]
        return [(74, 557)] if words == ['越州', '商行'] else []
    if name == 'empty_purchase_backdrop':
        return [(60, 666)] if labels.read_lines([image[633:700, 18:102]], {'加速'})[0][0] else []
    if name in ('empty_purchase_ok', 'no_manager_ok'):
        return _yes_buttons(image, area, name)
    if name in ('stairs_up', 'stairs_down'):
        return _stair_points(image, name, area)
    if key in labels.LABELS:
        point = labels.center(labels.locate(image, key, area))
        return [point] if point else []
    template = _template(name)
    height, width = template.shape[:2]
    scores = cv2.matchTemplate(image[top:bottom, left:right], template, cv2.TM_CCOEFF_NORMED)
    points = []
    while True:
        _, score, _, (col, row) = cv2.minMaxLoc(scores)
        if score < threshold:
            return points
        points.append((left + col + width // 2, top + row + height // 2))
        scores[max(0, row - height // 2):row + height // 2 + 1,
               max(0, col - width // 2):col + width // 2 + 1] = -1


def _stair_points(image, name, area):
    # Locate the stair pictogram, then confirm the direction printed below.
    from module.jiangnan.recognition.icon_library import ui_icon
    from module.jiangnan.recognition.text import horizontal_line, read_lines
    left, top, right, bottom = area
    reference = ui_icon(name)
    if right-left < 40 or bottom-top < 107:
        return []
    scores = cv2.matchTemplate(image[top:bottom, left:right], reference, cv2.TM_CCOEFF_NORMED)
    ys, xs = np.where((scores >= .79) & (scores == cv2.dilate(scores, np.ones((17, 17), np.uint8))))
    positions = [(left+int(x), top+int(y)) for x, y in zip(xs, ys) if top+y+107 <= bottom]
    # A customer panel can leave the stairs legible behind a dim layer.
    positions = [(x, y) for x, y in positions if cv2.norm(
        image[y:y+37, x:x+40], reference, cv2.NORM_L1) / reference.size < 26]
    lines = [horizontal_line(image[y+34:y+107, x:x+40], 2) for x, y in positions]
    expected = '上楼' if name == 'stairs_up' else '下楼'
    return [(x+20, y+53) for (x, y), (word, _) in zip(positions, read_lines(lines, {expected})) if word]


def _stair_signs(image):
    """Locate all signs once for the whole frame, even near the HUD."""
    if image is None or image.shape[:2] != (720, 1280):
        return
    for floor, name in ((1, 'stairs_up'), (2, 'stairs_down')):
        for point in _matches(image, name, (0, 0, 1280, 720), .85):
            yield floor, point


def trade_stairs(image):
    """Prefer the upper sign even when the two downstairs scores swap order."""
    candidates = {}
    for floor, (cx, cy) in _stair_signs(image):
        if any(l - 8 <= cx <= r + 8 and t - 8 <= cy <= b + 8 for l, t, r, b in HUD):
            continue
        if floor not in candidates or cy < candidates[floor][1]:
            candidates[floor] = (cx, cy)
    return next(iter(candidates.items())) if len(candidates) == 1 else None


def upstairs_plaque_origin(image):
    """Resolve the identical stair signs using the adjacent fixed building icon."""
    stairs = trade_stairs(image)
    if not stairs or stairs[0] != 2:
        return None
    x, y = stairs[1]
    origins = []
    for dx, dy, cell in ((54, 49, (0, 0)), (1, 76, (14, 1))):
        cx, cy = x + dx, y + dy
        if not (20 <= cx <= 1260 and 19 <= cy <= 701):
            continue
        icons = _matches(image, 'upstairs_fixed', (cx - 20, cy - 19, cx + 20, cy + 19), .73)
        if len(icons) == 1:
            px, py = project_cell(*cell)
            origins.append((icons[0][0] - px, icons[0][1] - py - PLAQUE_TO_FLOOR))
    return origins[0] if len(origins) == 1 else None


def _near_plaques(image, name, plaques, bounds, threshold):
    from module.jiangnan.recognition.text import LABELS
    key = 'activities/shaoxing_trade_house/' + name
    if key in LABELS:
        width, height = LABELS[key][1:3]
    else:
        height, width = _template(name).shape[:2]
    left, top, right, bottom = bounds
    points = set()
    for x, y in plaques:
        area = (max(0, x + left), max(0, y + top), min(1280, x + right), min(720, y + bottom))
        if area[2] - area[0] >= width and area[3] - area[1] >= height:
            points.update(_matches(image, name, area, threshold))
    return sorted(points)


def _shelf_status(image, hammers, expected):
    # Both labels have the same hammer and origin. Read the two characters
    # directly instead of searching for a particular ink colour.
    from module.jiangnan.recognition.text import horizontal_line, read_lines
    points = [(x+2, y+65) for x, y in hammers if 15 <= x <= 1260 and y+97 <= 720]
    lines = [horizontal_line(image[y-32:y+32, x-17:x+18], 2) for x, y in points]
    words = read_lines(lines, {'补货', '完成'})
    return [point for point, (word, _) in zip(points, words) if word == expected]


def shelf_candidates(image, projections, *, include_blocked=False, shelf_ids=None, registration=None):
    if registration is None:
        registration = register_stock_plaques(image, projections)
    plaques = [point for point, key in registration[1].items() if shelf_ids is None or key in shelf_ids]
    if not plaques:
        return []
    banners = _near_plaques(image, 'restocking_status', plaques, (-145, -195, 145, 75), .86)
    working = _shelf_status(image, banners, '补货')
    badges = _near_plaques(image, 'shortage', plaques, (-110, -115, 145, 120), .88)
    stairs = [point for _, point in _stair_signs(image)]
    return visible_shelves(image, badges, banners, working, projections,
                           include_blocked=include_blocked, shelf_ids=shelf_ids, registration=registration,
                           stairs=stairs)


def completion_targets(image, plaques=None):
    """Read 完成 on a hammer banner, excluding screen controls."""
    area = (0, 0, 1280, 720)
    hammers = (_matches(image, 'restocking_status', area, .86) if plaques is None
               else _near_plaques(image, 'restocking_status', plaques, (-45, -178, 45, -104), .86))
    labels = _shelf_status(image, hammers, '完成')
    return sorted((point for point in labels
                   if not any(l - 5 <= point[0] <= r + 5 and t - 5 <= point[1] <= b + 5
                               for l, t, r, b in HUD)),
                  key=lambda point: (point[1], point[0]))


class ShelfCamera:
    """Locate the viewport from stock plaques and aim at outstanding shelf IDs."""

    def __init__(self, projections, products, *, upstairs=False):
        self.upstairs = upstairs
        self.projections = projections
        self.products = products
        self.centers = {key: center for key, center, _ in projections}
        self.offset = None
        self.image = None
        self.registration = ([], {})

    def locate(self, image):
        if image is self.image:
            return self.registration
        matches = plaques_near_offset(image, self.projections, self.offset) if self.offset is not None else {}
        old_keys = set(self.registration[1].values())
        if len(old_keys.intersection(matches.values())) >= 2:
            plaques = list(matches)
        else:
            plaques, matches = register_stock_plaques(image, self.projections)
            # A newly furnished upstairs may have only one shelf. Use the
            # stairs to find it, but still require a real stock plaque.
            origin = upstairs_plaque_origin(image) if self.upstairs and self.projections else None
            if origin is not None:
                matches = plaques_near_offset(image, self.projections, origin)
            if not matches:
                matches = locate_named_plaques(image, plaques, self.projections, self.products)
        self.offset = plaque_offset(matches, self.projections)
        recovered = recover_overlapping_plaques(image, self.centers, self.offset, matches)
        if recovered:
            matches.update(recovered)
            plaques = list(dict.fromkeys([*plaques, *recovered]))
        self.image = image
        self.registration = plaques, matches
        return self.registration

    def drag_start(self, image, swipe, used):
        # The stairs can absorb a gesture at the old fixed start (620, 330).
        # Check both signs upstairs, even when only one is used for navigation.
        signs = _matches(image, 'stairs_down' if self.upstairs else 'stairs_up',
                         (320, 100, 950, 565), .85)
        dx, dy = swipe
        for y in (330, 410, 260):
            for x in (620, 470, 790, 550, 710):
                if (x, y) in used or not (40 <= x + dx <= 1240 and 60 <= y + dy <= 665):
                    continue
                if any(abs(x - sx) < 48 and abs(y - sy) < 86 for sx, sy in signs):
                    continue
                if any(abs(x - px) < 48 and -32 <= y - py <= 32 for px, py in self.registration[0]):
                    continue
                return x, y
        return None

    def next_swipe(self, unchecked, tried):
        offset = self.offset
        if offset is None and self.upstairs:
            offset = upstairs_plaque_origin(self.image)
        if offset is None:
            # Short, overlapping views near the current shop viewport are
            # enough to look for an initial group of recognizable plaques.
            for swipe in ((0, -160), (0, 160), (240, 0), (-240, 0)):
                if (None, swipe) not in tried:
                    tried.append((None, swipe))
                    return swipe
            return None

        targets = [self.centers[key] for key in sorted(unchecked) if key in self.centers]
        options = []
        for x, y in targets:
            for focus_x, focus_y in ((640, 320), (440, 320), (840, 320), (640, 235), (640, 420)):
                dx = round(max(-420, min(420, (focus_x - x - offset[0]) / .75)))
                dy = round(max(-230, min(230, (focus_y - y - offset[1]) / .75)))
                if max(abs(dx), abs(dy)) < 45:
                    continue
                pose = offset[0] + .75 * dx, offset[1] + .75 * dy
                if any(old is not None and max(abs(pose[0] - old[0]), abs(pose[1] - old[1])) < 55
                       for old, _ in tried):
                    continue
                distances = [max(160 - px - pose[0], px + pose[0] - 1150, 150 - py - pose[1],
                                 py + pose[1] - 515, 0) for px, py in targets]
                options.append((-distances.count(0), min(distances), abs(dx) + abs(dy), pose, (dx, dy)))
        if not options:
            return None
        _, _, _, pose, swipe = min(options)
        tried.append((pose, swipe))
        return swipe


def no_manager_point(image):
    """Require the full shortage sentence, its sole OK label and shop backdrop."""
    if (not _matches(image, 'no_manager_notice', AREAS['no_manager_notice'], .90)
            or not _matches(image, 'shop', AREAS['shop'], .87)):
        return None
    from module.jiangnan.recognition.controls import notice_yes
    button = notice_yes(image)
    if button:
        x, y, r, b = button
        return (x+r)//2 + 1, (y+b)//2 - 1


def empty_purchase_point(image):
    """Identify the specific no-purchase notice, not a generic yes button."""
    if not _matches(image, 'empty_purchase_notice', AREAS['empty_purchase_notice'], .90):
        return None
    # The speed control behind the modal changes shade during settlement.
    if not _matches(image, 'empty_purchase_backdrop', AREAS['empty_purchase_backdrop'], .74):
        return None
    points = _matches(image, 'empty_purchase_ok', AREAS['empty_purchase_ok'], .90)
    return points[0] if len(points) == 1 else None


def trade_navigation(image):
    """Read trade-house navigation without creating a task or changing state."""
    point = empty_purchase_point(image)
    if point is not None:
        return 'empty_purchase', point
    point = no_manager_point(image)
    if point is not None:
        return 'no_manager', point
    if _matches(image, 'customers_closing', AREAS['customers_closing'], .87):
        return 'blocked', None
    # This uniquely labelled confirmation can be recognized while the shop
    # flag behind its dimmed modal no longer matches.
    exits = _matches(image, 'exit', AREAS['exit'], .90)
    if len(exits) == 1:
        return 'exit', exits[0]
    accept = reward_accept_point(image)
    if accept is not None:
        return 'accept', accept
    if shelf_speedup_visible(image):
        return 'panel', None
    if _matches(image, 'customers', AREAS['customers'], .87):
        # The settled foreground title can remain visible after the dimmed
        # shop flag stops matching. Use the usual outside-panel dismissal.
        return 'close_customers', CUSTOMERS_CLOSE
    if not _matches(image, 'shop', AREAS['shop'], .87):
        return None, None
    # Never click a background exit through a stock/customer dialog.
    for name in ('settlement', *STOCK_PANELS, 'receiving'):
        if _matches(image, name, AREAS[name], .87):
            if name in ('stock_title', 'shelf_restock'):
                return 'close_' + name, STOCK_PANEL_CLOSE
            return 'panel', None
    leaves = _matches(image, 'leave', AREAS['leave'], .87)
    return ('shop', leaves[0]) if len(leaves) == 1 else ('blocked', None)


def reward_accept_point(image):
    """Match the reward button together with its shop backdrop."""
    for button in ('accept', 'accept_large'):
        matches = _matches(image, button, AREAS[button], .87)
        if len(matches) == 1 and _matches(image, 'shop', AREAS['shop'], .87):
            return matches[0]
    return None


def shelf_speedup_visible(image):
    return bool(_matches(image, 'shelf_speedup', AREAS['shelf_speedup'], .88)
                and _matches(image, 'shelf_speedup_frame', AREAS['shelf_speedup_frame'], .87)
                and _matches(image, 'shop', AREAS['shop'], .87))


class JiangnanShaoxingTradeHouse(JiangnanBuilding):
    TASK = 'JiangnanShaoxingTradeHouse'
    FLOOR = 1
    CITY = '绍兴府'
    NAME = '越州商行'

    def __init__(self, config, device=None):
        super().__init__(config=config, device=device, task=self.TASK)

    @classmethod
    def _key(cls, field):
        return f'{cls.TASK}.shaoxing_trade_house.{field}'

    def _find(self, name):
        if name == 'accept':
            return reward_accept_point(self.device.image)
        threshold = .95 if name == 'stock_confirm_disabled' else .87
        variants = {
            'cooldown': (name, 'cooldown_notice'),
            'foundation_gear': (name, 'foundation_gear_open'),
            'foundation_off': ('foundation_off_shop', name),
        }
        for template in variants.get(name, (name,)):
            matches = _matches(self.device.image, template, AREAS[name], threshold)
            if matches:
                return matches[0]
        return None

    def _tap(self, point, name):
        pos_x, pos_y = point
        self.device.click(Button(area=(), color=(), name='SHAOXING_TRADE_' + name.upper(),
                                 button=(pos_x - 1, pos_y - 1, pos_x + 1, pos_y + 1)))

    def _tap_if(self, name):
        point = self._find(name)
        if point is None:
            return False
        self._tap(point, name)
        return True

    def _page(self):
        if empty_purchase_point(self.device.image) is not None:
            return 'empty_purchase'
        if no_manager_point(self.device.image) is not None:
            return 'no_manager'
        if self._find('customers_closing'):
            return 'customers_closing'
        if shelf_speedup_visible(self.device.image):
            return 'shelf_speedup'
        for name in ('enter', 'exit', 'settlement', 'accept', 'customers',
                     *STOCK_PANELS, 'receiving'):
            if self._find(name):
                return name
        if self._find('shop') and self._find('leave'):
            return 'shop'
        return None

    def _wait(self, *pages, timeout=7, closing=None):
        deadline = monotonic() + timeout
        while monotonic() < deadline:
            self.device.screenshot()
            page = self._page()
            if closing is not None and page == closing:
                # One acknowledged modal can remain visible during its close
                # animation. Observe it within the existing deadline; do not
                # return it as a newly blocking modal or click it again.
                self.device.sleep(.35)
                continue
            # This modal blocks every requested page. Return it immediately
            # to its caller instead of waiting for a panel behind it.
            if page in ('no_manager', 'empty_purchase'):
                return page
            if ('stock_shortage' in pages and page in ('stock_title', 'manager', 'shop', None)
                    and self._stock_shortage_visible()):
                return 'stock_shortage'
            if page in pages:
                return page
            self.device.sleep(.35)
        return None

    def _stock_shortage_visible(self):
        areas = [(400, top, 880, top + 42) for top in (248, 282, 316, 350, 384, 418, 603)]
        values = Ocr(areas, name='SHAOXING_TRADE_STOCK_SHORTAGE').ocr(self.device.image)
        for value in values:
            text = re.sub(r'[\W_]', '', value)
            if text in STOCK_SHORTAGE_MESSAGES or all(word in text for word in ('不足', '绍兴府', '生产')):
                return True
        return False

    def _wait_control(self, *names, without=(), timeout=2.5):
        deadline = monotonic() + timeout
        while monotonic() < deadline:
            self.device.sleep(.25)
            self.device.screenshot()
            if any(self._find(name) for name in without):
                continue
            for name in names:
                if self._find(name):
                    return name
        return None

    def _close_restock_panels(self, page):
        for _ in RESTOCK_PANELS:
            if page not in RESTOCK_PANELS:
                break
            if page == 'shelf_speedup':
                logger.info('越州商行：货架正在补货，返回关闭加速面板')
                self.device.press_back()
            else:
                self._tap(STOCK_PANEL_CLOSE, 'close_' + page)
            page = self._wait('shop', *(panel for panel in RESTOCK_PANELS if panel != page))
        return page == 'shop'

    def _enter_shop(self):
        self.device.screenshot()
        page = self._page()
        if page == 'customers_closing':
            return self._wait(*SHOP_PAGES)
        if page == 'enter':
            if self._tap_if('enter'):
                return self._wait_for_shop_load()
            return None
        if page == 'exit':
            self._tap((562, 461), 'cancel_exit')
            return self._wait('shop')
        if page in RESTOCK_PANELS:
            return 'shop' if self._close_restock_panels(page) else None
        if page:
            return page
        if not self.switch_city(self.CITY) or not self.search_building(self.NAME, exact=True):
            return None
        self.device.screenshot()
        from module.jiangnan.recognition.foundation_trial import resolve
        anchor = self.find_building_search_arrow(allow_retained=False, report_missing=False)
        target = resolve(self, logger)
        if target is None and anchor is not None:
            # The map can still be settling after the search. Refit once on a
            # live arrow, never click a parcel from a superseded frame.
            self.device.sleep(.4)
            self.device.screenshot()
            fresh = self.find_building_search_arrow(allow_retained=False, report_missing=False)
            if fresh is not None and abs(fresh[0]-anchor[0]) <= 3 and abs(fresh[1]-anchor[1]) <= 48:
                target = resolve(self, logger)
        if target is None:
            self.save_abnormal_screenshot('shaoxing_trade_parcel_unconfirmed')
            return None
        self._click_searched_building(target)
        page = self._wait('enter', *SHOP_PAGES)
        if page == 'enter' and self._tap_if('enter'):
            return self._wait_for_shop_load()
        if page == 'shop':
            return self._wait_for_shop_load()
        if page and page != 'enter':
            return page
        self.save_abnormal_screenshot('shaoxing_trade_entrance_missing')
        return None

    def _wait_for_shop_load(self):
        page = self._wait(*SHOP_PAGES, timeout=35)
        if not page:
            self.save_abnormal_screenshot('shaoxing_trade_entry_timeout')
            return None
        if page != 'shop':
            return page
        from module.jiangnan.activities.shaoxing_trade_vision import stock_plaques
        previous = None
        for _ in range(20):
            self.device.sleep(.3)
            self.device.screenshot()
            page = self._page()
            if not page:
                # A single blank frame must not bypass the stability check.
                previous = None
                continue
            if page != 'shop':
                return page
            current = trade_stairs(self.device.image)
            # In the furnished shop the stairs can be offscreen and shelf
            # plaques only appear after _prepare_floor_view enables foundation.
            # _page already verified the shop flag and exit. The shortage
            # panel survives customer cooldown, when the open button vanishes.
            if not current:
                expanded = self._find('shortage_arrow_open')
                if expanded and self._find('shortage_overview_title'):
                    current = ('expanded', expanded)
                elif not expanded:
                    folded = self._find('shortage_arrow_closed')
                    if not self._find('shortage_overview_title'):
                        if folded:
                            current = ('folded', folded)
                        else:
                            # The upper controls can be hidden on a furnished
                            # floor. _page() already verified both shop and exit.
                            opening = self._find('open')
                            if opening:
                                current = ('open', opening)
            if not current:
                current = sorted(stock_plaques(self.device.image))
            if current and current == previous:
                logger.info('越州商行：店内画面已稳定，依据=%s',
                            '货架牌' if isinstance(current, list) else
                            {'expanded': '缺货清单展开', 'folded': '缺货清单收起',
                             'open': '开门迎客'}.get(current[0], '楼梯'))
                return page
            previous = current
        logger.warning('越州商行：已进入店内，但缺货面板、开门迎客、楼梯和货架牌均未稳定')
        self.save_abnormal_screenshot('shaoxing_trade_load_unconfirmed')
        return None

    def _find_stairs(self, *, after_switch=False):
        # Pull the upper corner into view, then cover both sides of a panned shop.
        # A stale source frame after a tap must never cause a second stair tap.
        swipes = [(0, 310)] * 4 + [(380, 0)] * 3 + [(-380, 0)] * 6
        for index in range(len(swipes) + 1):
            if self._page() != 'shop':
                return None
            found = trade_stairs(self.device.image)
            if found and (not after_switch or found[0] == self.FLOOR):
                self.device.sleep(.3)
                self.device.screenshot()
                if self._page() != 'shop':
                    return None
                fresh = trade_stairs(self.device.image)
                if fresh and fresh[0] == found[0] and max(
                        abs(a - b) for a, b in zip(found[1], fresh[1])) <= 10:
                    return fresh
            if index == len(swipes):
                break
            dx, dy = swipes[index]
            x = (620, 490, 750)[index % 3]
            gestures.move(self.device, (x, 235), (x + dx, 235 + dy),
                          name=f'SHAOXING_TRADE_STAIRS_{index}', swipe=(0.55, 0.65), delay=.7,
                          capture=True)
        return None

    def _prepare_floor_view(self):
        # The entrance animation can expose the shortage arrow before taps
        # take effect. Re-read it after the timeout instead of toggling blindly.
        if not self._close_shortage_overview():
            self.device.sleep(.5)
            self.device.screenshot()
            if self._page() != 'shop' or not self._close_shortage_overview():
                return False
        if not self._foundation():
            return False
        if self._find('shortage_option'):
            if not self._tap_if('foundation_gear') or not self._wait_control(
                    'foundation_gear', without=('shortage_option',)):
                return False
        return True

    def _select_floor(self):
        if not self._prepare_floor_view():
            return False
        found = self._find_stairs()
        if not found:
            return False
        floor, point = found
        if floor != self.FLOOR:
            logger.info(f'越州商行：从{floor}楼切换至{self.FLOOR}楼')
            self._tap(point, 'stairs_up' if floor == 1 else 'stairs_down')
            self.device.sleep(1)
            if self._wait('shop', timeout=15) != 'shop' or not self._prepare_floor_view():
                return False
            if not self._find_stairs(after_switch=True):
                return False
        if self.FLOOR == 2:
            # Entering from the top of 1F can leave only sky above the stairs.
            # Frame the open aisle and counter before looking for stock plaques.
            origin = upstairs_plaque_origin(self.device.image)
            if origin is not None:
                # Inertia carries the map roughly 1.5 times the MaaTouch drag.
                dx = round(max(-400, min(400, (350 - origin[0]) / 1.5)))
                dy = round(max(-360, min(270, (140 - origin[1]) / 1.5)))
                if abs(dx) > 115 or abs(dy) > 75:
                    y = 490 if dy < 0 else 260
                    gestures.move(self.device, (620, y), (620 + dx, y + dy),
                                  name='SHAOXING_TRADE_FRAME_UPSTAIRS', swipe=(0.55, 0.65), delay=.8,
                                  capture=True)
                    if self._page() != 'shop':
                        return False
        return True

    def _enter(self):
        page = self._enter_shop()
        if not page:
            return None
        # A previous visit may have left an in-flight settlement. Clear only that
        # modal before navigation; its result and timer do not belong to this run.
        if page == 'customers':
            page = self._close_customers()
        elif page in ('receiving', 'settlement', 'accept', 'empty_purchase'):
            if self._serve(page, open_new=False):
                page = self._page()
        if page == 'shop' and self._select_floor():
            logger.info(f'越州商行：已确认{self.FLOOR}楼')
            return 'shop'
        logger.warning(f'越州商行：未确认{self.FLOOR}楼，跳过本轮迎客与补货')
        self.save_abnormal_screenshot(f'shaoxing_trade_floor_{self.FLOOR}_unconfirmed')
        return 'floor_unconfirmed'

    def _rich_wave_needs_stock(self):
        if self._find('ready'):
            logger.info(f'越州商行{self.FLOOR}楼：顾客详情已确认完美接待准备充分')
            return False
        # The number is in the header, independently of requested quantities
        # in the body of the customer details panel.
        x0, y0, x1, y1 = AREAS['customer_count']
        row = self.device.image[y0:y1, x0:x1]
        zoomed = cv2.resize(row, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
        reader = Ocr([AREAS['customer_count']] * 2, name='SHAOXING_TRADE_CUSTOMER_COUNT')
        counts = [customer_count(text) for text in reader.ocr([row, zoomed], direct_ocr=True)]
        if counts[0] is None or counts[0] != counts[1]:
            logger.warning(f'越州商行：未确认下一波人数，OCR人数={counts}')
            return None
        return counts[0] == 1

    def _peek_next_wave(self, *, timer_confirmed=False):
        # The top-left arrival notice opens the forecast even during cooldown.
        if not self._tap_if('cooldown'):
            if not timer_confirmed:
                return None
            self._tap((128, 76), 'next_wave_notice')
        page = self._wait('customers', timeout=6)
        if page is None:
            # A timed-out forecast click leaves its real foreground unknown.
            # Keep evidence for the exit handler rather than assuming shop.
            self.save_abnormal_screenshot('shaoxing_trade_forecast_unconfirmed')
        return page

    def _close_customers(self):
        self._tap(CUSTOMERS_CLOSE, 'close_customers')
        self.device.sleep(.45)
        return self._wait('shop')

    def _dismiss_empty_purchase(self):
        point = empty_purchase_point(self.device.image)
        if point is None:
            return None
        self.device.screenshot()
        fresh = empty_purchase_point(self.device.image)
        if fresh is None or max(abs(a - b) for a, b in zip(point, fresh)) > 8:
            return None
        self._tap(fresh, 'empty_purchase_ok')
        page = self._wait('shop', 'customers', 'receiving', 'exit', timeout=3, closing='empty_purchase')
        if page == 'receiving':
            # The notice can close before the game restores the shop controls.
            page = self._wait('shop', 'customers', 'exit', timeout=20, closing='empty_purchase')
        if page == 'customers':
            page = self._close_customers()
        if page in ('shop', 'exit'):
            return 'empty_purchase'
        self.save_abnormal_screenshot('shaoxing_trade_empty_purchase_unconfirmed')
        return None

    def _serve(self, page, *, open_new=True, only_when_ready=False, rich_only=False):
        if page == 'empty_purchase':
            return self._dismiss_empty_purchase()
        if page == 'shop':
            if not open_new:
                return 'restock_only'
            if self._tap_if('open'):
                page = self._wait('customers', 'receiving', 'settlement')
            else:
                # Loading can expose the map and exit controls before the
                # customer controls. Wait for them before reading the timer.
                control = 'cooldown' if self._find('cooldown') else self._wait_control('open', 'cooldown')
                if control == 'open' and self._tap_if('open'):
                    page = self._wait('customers', 'receiving', 'settlement')
                elif control == 'cooldown':
                    page = self._peek_next_wave() if rich_only else None
                    if page is None:
                        return 'cooldown'
                else:
                    self._customer_due_at = self._next_customer()
                    if self._customer_due_at is None:
                        return None
                    page = self._peek_next_wave(timer_confirmed=True) if rich_only else None
                    if page is None:
                        return 'cooldown'
        if page == 'customers':
            confirm = self._find('confirm')
            rich_waiting = rich_only and self._rich_wave_needs_stock()
            if (not open_new or not confirm or rich_waiting or rich_waiting is None
                    or (only_when_ready and not rich_only and not self._find('ready'))):
                if not self._close_customers():
                    return None
                if not open_new:
                    return 'restock_only'
                self._customer_due_at = self._next_customer() or self._customer_due_at
                if rich_waiting:
                    return 'rich_waiting_stock'
                if confirm and rich_waiting is None:
                    return 'rich_count_unconfirmed'
                if self._customer_due_at is not None:
                    return 'cooldown'
                return 'waiting_stock' if confirm else None
            self._tap(confirm, 'confirm')
            page = self._wait('receiving', 'settlement', timeout=15)
        if page == 'receiving':
            page = self._wait('settlement', timeout=120)
        if page == 'settlement':
            if not self._tap_if('claim'):
                return None
            page = self._wait('accept')
        if page == 'empty_purchase':
            return self._dismiss_empty_purchase()
        if page != 'accept' or not self._tap_if('accept'):
            return None
        page = self._wait('customers', 'shop')
        if rich_only and page == 'shop' and self._find('cooldown'):
            page = self._peek_next_wave() or self._page()
        rich_waiting = False
        if page == 'customers':
            rich_waiting = rich_only and self._rich_wave_needs_stock()
            page = self._close_customers()
        if page == 'shop' and rich_waiting:
            return 'served_rich_waiting_stock'
        return 'served' if page == 'shop' else None

    def _next_customer(self):
        if self._page() != 'shop':
            return None
        captured = datetime.now()
        raw = Ocr((43, 88, 220, 118), name='SHAOXING_TRADE_COOLDOWN').ocr(self.device.image)
        text = re.sub(r'\s+', '', raw).rstrip('。')
        # Anchor the timer to the arrival text when the 新顾客 artwork is missing.
        if not self._find('cooldown') and not text.endswith('后到达'):
            return None
        remaining = JiangnanFarmProduction.parse_duration(text)
        hours_text = re.fullmatch(
            r'\d{1,2}(?:小时|时)(?:(?:[0-5]?\d)(?:分钟|分))?(?:(?:[0-5]?\d)秒)?后到达', text)
        if remaining is not None and (timedelta(0) <= remaining <= timedelta(hours=1) or hours_text):
            return captured + remaining + timedelta(seconds=5)
        logger.warning(f'越州商行：未读到有效的顾客倒计时，OCR={raw!r}')
        return None

    def _foundation(self):
        menu_controls = ('foundation_on', 'foundation_off')
        control = next((name for name in menu_controls if self._find(name)), None)
        if control is None and self._find('foundation_gear') and not self._find('shop_menu'):
            return self._page() == 'shop'
        if control is None and not self._find('shop_menu'):
            self._tap_if('shop')
        if control is None:
            control = self._wait_control(*menu_controls)
        if control == 'foundation_off' and self._tap_if('foundation_off'):
            control = self._wait_control('foundation_on', 'foundation_gear')
            if control is None and self._find('shop_menu') and not self._find('foundation_off'):
                # Some shop screens change the appearance of the selected button.
                # Closing the menu exposes the gear, which confirms foundation mode.
                control = 'shop_menu'
        if (control in ('foundation_on', 'shop_menu')
                or (control == 'foundation_gear' and self._find('shop_menu'))):
            if not self._tap_if('shop'):
                return False
            control = self._wait_control('foundation_gear', without=(*menu_controls, 'shop_menu'))
        return control == 'foundation_gear' and self._page() == 'shop'

    def _read_restock_setting(self, y):
        from module.jiangnan.recognition.icon_library import ui_icon
        roi = self.device.image[y-14:y+14, 120:155]
        scores = [cv2.minMaxLoc(cv2.matchTemplate(roi, ui_icon(key), cv2.TM_CCOEFF_NORMED))[1]
                  for key in ('setting_yes', 'setting_no')]
        return scores[0] > scores[1] if max(scores) > .64 and abs(scores[0]-scores[1]) > .12 else None

    def _configure_restock_display(self):
        names = tuple(name for name, _ in RESTOCK_SETTINGS)
        if not any(self._find(name) for name in names):
            if not self._tap_if('foundation_gear') or not self._wait_control(*names):
                return False
        verified = True
        for name, desired in RESTOCK_SETTINGS:
            point = self._find(name)
            if not point and self._wait_control(name, timeout=1.5):
                point = self._find(name)
            state = self._read_restock_setting(point[1]) if point else None
            if state is not None and state != desired:
                self._tap(point, 'set_' + name)
                self.device.sleep(.3)
                self.device.screenshot()
                point = self._find(name)
                state = self._read_restock_setting(point[1]) if point else None
            if state != desired:
                verified = False
                logger.warning(f'越州商行：未确认地基设置 {name}')
        closed = self._tap_if('foundation_gear') and self._wait_control('foundation_gear', without=names)
        return bool(verified and closed and self._page() == 'shop')

    def _close_shortage_overview(self):
        if not any(self._find(name) for name in SHORTAGE_OVERVIEW):
            return True
        if not self._find('shortage_arrow_open'):
            state = self._wait_control('shortage_arrow_open', 'shortage_arrow_closed',
                                       without=('customers', 'customers_closing'))
            if state != 'shortage_arrow_open':
                return state == 'shortage_arrow_closed' and not self._find('shortage_overview_title')
        return bool(self._tap_if('shortage_arrow_open')
                    and self._wait_control('shortage_arrow_closed', without=SHORTAGE_OVERVIEW))

    def _next_shortage_products(self):
        if self._page() != 'shop' and not self._wait('shop', timeout=3):
            return {}, False
        if not any(self._find(name) for name in SHORTAGE_OVERVIEW):
            if not self._tap_if('shortage_arrow_closed'):
                return {}, self._page() == 'shop'
        if not self._find('shortage_arrow_open') and not self._wait_control('shortage_arrow_open', timeout=2):
            return {}, False
        if not self._find('shortage_overview_title') and not self._wait_control('shortage_overview_title'):
            banner = Ocr((380, 12, 900, 58), name='SHAOXING_TRADE_SHORTAGE_HEADER').ocr(self.device.image)
            return {}, '已备齐' in re.sub(r'\s+', '', banner)
        # The arrow and title become readable while the cards still slide.
        # Re-read a complete frame; never merge quantities across captures.
        needed, confirmed = read_shortage_quantities(self.device.image)
        if confirmed:
            return needed, True
        self.device.sleep(.4)
        self.device.screenshot()
        if self._page() != 'shop' or not all(self._find(key) for key in SHORTAGE_OVERVIEW):
            return {}, False
        return read_shortage_quantities(self.device.image)

    def _can_scan_shelves(self):
        return (self._page() == 'shop' and self._find('foundation_gear')
                and not any(self._find(name) for name in (*SHORTAGE_OVERVIEW, 'shortage_option')))

    def _claim_completed_shelves(self, attempted=None, *, camera=None, shelf_ids=None):
        if attempted is None:
            attempted = []
        failed = False
        if camera is None:
            try:
                layout = load_layout(upstairs=self.FLOOR == 2)
            except (OSError, ValueError):
                return False
            projections = tuple(shelf_projections(layout, products_only=True))
            products = {key: layout['points'][key]['product'] for key, _, _ in projections}
            camera = ShelfCamera(projections, products, upstairs=self.FLOOR == 2)
            shelf_ids = products

        def visible_targets():
            image = self.device.image
            registration = camera.locate(image)
            if camera.offset is None:
                return []
            dx, dy = camera.offset
            plaques = [(round(x + dx), round(y + dy)) for key, (x, y) in camera.centers.items()
                       if key in shelf_ids]
            return mapped_completion_points(image, completion_targets(image, plaques), camera.projections,
                                            shelf_ids, registration=registration)

        targets = visible_targets()
        for _ in range(36):
            point = next((point for point in targets if not any(
                max(abs(point[0] - x), abs(point[1] - y)) <= 8 for x, y in attempted)), None)
            if point is None:
                return not failed
            if self._page() != 'shop' or any(
                    self._find(name) for name in (*SHORTAGE_OVERVIEW, 'shortage_option', 'shop_menu')):
                return False
            attempted.append(point)
            self._tap(point, 'claim_shelf_complete')
            for delay in (.35, .45, .6):
                self.device.sleep(delay)
                self.device.screenshot()
                if self._page() != 'shop':
                    return False
                visible = visible_targets()
                if not any(max(abs(point[0] - x), abs(point[1] - y)) <= 8 for x, y in visible):
                    logger.info(f'越州商行：已领取货架补货完成 {point}')
                    targets = visible
                    break
            else:
                logger.warning(f'越州商行：完成标注点击后仍可见 {point}')
                failed = True
                targets = visible
        return False

    def _restock_no_manager(self):
        if self.acknowledge_shaoxing_no_manager():
            self._restock_note = '当前无空闲特殊居民，补货待复查'
            page = self._page()
            if page in RESTOCK_PANELS and not self._close_restock_panels(page):
                logger.warning('越州商行：无可用负责人提示已关闭，补货面板仍待退出')
            return 'no_manager'
        return 'retry'

    def _submit_restock(self, point, *, product=None, reconcile=None):
        self._tap(point, 'mapped_shelf_{}_{}'.format(*point))
        page = self._wait('shelf_restock', 'stock_title', 'shelf_swap', 'shelf_speedup', timeout=3)
        if page in ('shelf_swap', 'shelf_speedup'):
            if not self._close_restock_panels(page):
                return 'retry'
            return 'in_progress' if page == 'shelf_speedup' else 'skipped'
        if page == 'shelf_restock' and self._tap_if(page):
            page = self._wait('stock_title')
        if page == 'stock_title':
            readings = read_restock_inventory(self.device.image) if reconcile is not None else {}
            if readings:
                reconcile(readings)
            if product and selected_restock_product(self.device.image) != product:
                logger.warning(f'越州商行：上架选中商品与目标 {product} 未确认一致，取消本次补货')
                return 'skipped' if self._close_restock_panels(page) else 'retry'
            if readings.get(product) == 0 or self._find('stock_confirm_disabled'):
                page = 'stock_shortage'
            elif self._tap_if('stock_confirm'):
                page = self._wait('manager', 'shop', 'stock_shortage')
            elif self._stock_shortage_visible():
                page = 'stock_shortage'
        if page == 'no_manager':
            return self._restock_no_manager()
        if page == 'stock_shortage':
            return 'stock_shortage' if self._close_restock_panels(self._page()) else 'retry'
        if page in ('manager', 'shop'):
            if page == 'manager':
                for left, top in ((329, 80), (712, 80), (329, 296), (712, 296),
                                  (329, 514), (712, 514)):
                    from module.jiangnan.recognition.controls import portrait_rank
                    if portrait_rank(self.device.image, left, top) is None or resident_is_arranged(
                            self.device.image, left + 5, top):
                        continue
                    self._tap((left + 60, top + 62), 'manager_portrait')
                    page = self._wait('shop', 'stock_shortage')
                    if page == 'no_manager':
                        return self._restock_no_manager()
                    if page == 'shop':
                        return 'submitted'
                    if page == 'stock_shortage':
                        return 'stock_shortage' if self._close_restock_panels(self._page()) else 'retry'
                    break
                else:
                    self._close_restock_panels(page)
                    return 'no_manager'
            elif page == 'shop':
                return 'submitted'
        self._close_restock_panels(self._page())
        return 'retry'

    def _restock(self):
        self._restock_note = ''
        self._restock_inventory_pending = set()
        try:
            layout = load_layout(upstairs=self.FLOOR == 2)
            projections = tuple(shelf_projections(layout, products_only=True))
        except (OSError, ValueError) as exc:
            logger.warning(f'越州商行：未能加载地图，暂缓补货：{exc}')
            return 0, False
        products = {key: layout['points'][key]['product'] for key, _, _ in projections}
        self._shelf_bonuses = shelf_bonuses(layout)
        needed, confirmed = self._next_shortage_products()
        if needed:
            logger.info('越州商行：下一批缺货量 ' + '、'.join(f'{name} {amount}' for name, amount in needed.items()))
        if not confirmed:
            logger.warning('越州商行：下一批缺货量未完全确认')
        global_restock = confirmed and self.config.cross_get(self._key('GlobalRestock'), default=False)
        if not self._close_shortage_overview():
            logger.warning('越州商行：切换地基前未确认上方缺货面板已收起')
            self.save_abnormal_screenshot('shaoxing_trade_shortage_overview_unconfirmed')
            return 0, False
        if not needed and not global_restock:
            return 0, confirmed
        if not products:
            self._restock_note = f'{self.FLOOR}楼地图没有标注商品的可用货架'
            logger.warning('越州商行：' + self._restock_note)
            return 0, not needed and confirmed
        if global_restock and self._customer_due_at is None and self._find('cooldown'):
            self._customer_due_at = self._next_customer()
        if not self._foundation():
            logger.warning('越州商行：地基模式未确认')
            self.save_abnormal_screenshot('shaoxing_trade_foundation_unconfirmed')
            return 0, False
        if not self._configure_restock_display():
            logger.warning('越州商行：地基显示设置未确认')
            self.save_abnormal_screenshot('shaoxing_trade_shortage_setting_unconfirmed')
            return 0, False
        inventory = self._read_merchant_inventory()
        levels = {}
        try:
            submitted, complete = self._scan_restock(
                projections, products, needed, inventory, global_restock,
                pending_inventory=self._restock_inventory_pending, levels=levels,
            )
        finally:
            try:
                updated = update_shelf_levels(layout, levels, upstairs=self.FLOOR == 2)
                if updated:
                    logger.info(f'越州商行：{self.FLOOR}楼补货顺路更新货架等级 ' +
                                '、'.join(f'{key} {level}级' for key, level in updated.items()))
            except (OSError, ValueError, TimeoutError) as exc:
                logger.warning(f'越州商行：本轮货架等级未保存：{exc}')
        return submitted, complete and confirmed

    def _read_merchant_inventory(self):
        key = JiangnanInventoryState._merchant_inventory_key()
        raw = self.config.modified[key] if key in self.config.modified else self.config.cross_get(key, default='')
        return JiangnanInventoryState.parse_inventory(raw)

    def _update_merchant_inventory(self, readings, reason):
        known = self._read_merchant_inventory()
        changes = {name: count for name, count in readings.items() if known.get(name) != count}
        if changes:
            state = getattr(self.config, '_jiangnan_inventory_state', None) or JiangnanInventoryState(self.config)
            state.reconcile_live_inventory(self.CITY, changes, reason=reason)

    def _verify_restock_inventory(self):
        from module.jiangnan.logistics.warehouse import JiangnanWarehouse

        pending = self._restock_inventory_pending
        warehouse = JiangnanWarehouse(config=self.config, device=self.device)
        try:
            if warehouse.goto_warehouse():
                scanned = warehouse.scan_shaoxing_merchant(target_resources=pending, prefer_current=True) or {}
                readings = {name: count for name, count in scanned.items() if name in pending and count >= 0}
                self._update_merchant_inventory(readings, '越州商行派工后核对仓库')
                pending.difference_update(readings)
        finally:
            left = warehouse.ui_goto_main()
        return left

    def _refresh_remaining_demand(self, remaining):
        if any(self._find(name) for name in ('shortage_arrow_closed', *SHORTAGE_OVERVIEW)):
            refreshed, confirmed = self._next_shortage_products()
            if not self._close_shortage_overview():
                self._restock_note = '未能收起缺货面板'
                return None
            if confirmed:
                remaining = {name: min(amount, refreshed[name]) for name, amount in remaining.items()
                             if refreshed.get(name)}
        return remaining

    def _report_remaining_demand(self, remaining, reasons):
        self._restock_note = '。'.join(f'{name}仍缺{amount}，{reasons.get(name, "货架待复查")}'
                                        for name, amount in remaining.items())
        logger.info(f'越州商行：{self._restock_note}')

    def _scan_restock(self, projections, products, needed, inventory, global_restock, *,
                      extra_only=False, pending_inventory=None, camera=None, levels=None):
        if camera is None:
            camera = ShelfCamera(projections, products, upstairs=self.FLOOR == 2)
        submitted = 0
        remaining = dict(needed)
        handled_shelves = set()
        blocked_shelves = set()
        book_skipped_shelves = set()
        unknown_stock_shelves = set()
        active_shelves = set()
        full_shelves = set()
        demand_shelves = {}
        reasons = {}
        shelves_by_demand = defaultdict(set)
        for key, product in products.items():
            shelves_by_demand[product].add(key)
            shelves_by_demand[SHAOXING_MERCHANT_CATEGORY_BY_PRODUCT.get(product)].add(key)
        mapped = False
        stock_cache = {}
        failed = False

        def finish_priority():
            remaining_demand = self._refresh_remaining_demand(remaining)
            if remaining_demand is None:
                return submitted, False
            if remaining_demand:
                self._report_remaining_demand(remaining_demand, reasons)
            if not global_restock:
                return submitted, not remaining_demand and not failed
            extra_products = {key: product for key, product in products.items()
                              if key not in handled_shelves and key not in full_shelves}
            if not extra_products:
                return submitted, not remaining_demand and not failed
            logger.info('越州商行：第一顺位巡查结束，继续全局补货')
            extra, complete = self._scan_restock(projections, extra_products, {}, inventory, True,
                                                 extra_only=True, pending_inventory=pending_inventory,
                                                 camera=camera, levels=levels)
            return submitted + extra, complete and not remaining_demand and not failed

        def reconcile(readings):
            self._update_merchant_inventory(readings, '越州商行上架货物面板')
            inventory.update(readings)
            pending_inventory.difference_update(readings)
            restored = {key for key in book_skipped_shelves if readings.get(products[key], 0) > 0}
            for shelves in (handled_shelves, blocked_shelves, book_skipped_shelves, unknown_stock_shelves):
                shelves.difference_update(restored)

        tried = []
        previous_offset = previous_targets = previous_swipe = None
        used_starts = set()
        for view in range(SCAN_LIMIT + 1):
            attempted = set()
            attempted_flags = []
            for _ in range(36):
                due = self._customer_due_at
                if due is not None and due <= datetime.now():
                    logger.info('越州商行：已到迎客时间，暂停补货派工')
                    return submitted, not remaining and not failed
                if not remaining:
                    if not global_restock:
                        return submitted, not failed
                    if due is not None and due - datetime.now() <= GLOBAL_RESTOCK_BUFFER:
                        logger.info('越州商行：下一批顾客即将到达，暂停全局补货')
                        return submitted, not failed
                self.device.screenshot()
                if not self._can_scan_shelves():
                    return submitted, False
                previous_attempts = len(attempted_flags)
                if not self._claim_completed_shelves(attempted_flags, camera=camera, shelf_ids=products):
                    failed = True
                    if not self._can_scan_shelves():
                        return submitted, False
                elif not extra_only and not submitted and len(attempted_flags) > previous_attempts:
                    refreshed, confirmed = self._next_shortage_products()
                    if not self._close_shortage_overview() or not confirmed or not self._can_scan_shelves():
                        logger.warning('越州商行：领取完成后未确认下一批缺货量')
                        return submitted, False
                    remaining = refreshed
                    demand_shelves.clear()
                    logger.info('越州商行：领取完成后重新确认缺货量 ' +
                                ('、'.join(f'{name} {amount}' for name, amount in remaining.items()) or '无'))
                    if not remaining:
                        continue
                image = self.device.image
                scope = set.union(*(shelves_by_demand[name] for name in remaining)) if remaining else set(products)
                unchecked = scope - handled_shelves - full_shelves
                candidates = shelf_candidates(
                    image, projections, include_blocked=True, shelf_ids=unchecked,
                    registration=camera.locate(image),
                )
                mapped |= bool(candidates)
                shelves = [shelf for shelf in candidates
                           if shelf.shelf_id in unchecked
                           and shelf.shelf_id not in attempted]
                working = {shelf.shelf_id for shelf in shelves if shelf.working}
                active_shelves.update(working)
                handled_shelves.update(working)
                shelves = [shelf for shelf in shelves if not shelf.working]
                stock = read_stock(image, shelves, stock_cache)
                short = []
                for shelf, amount in zip(shelves, stock):
                    observe_shelf_level(levels, shelf.shelf_id, amount)
                    name = products[shelf.shelf_id]
                    category = SHAOXING_MERCHANT_CATEGORY_BY_PRODUCT.get(name)
                    sellable_needed = remaining.get(name, 0) + remaining.get(category, 0)
                    if remaining and not sellable_needed:
                        continue
                    if sellable_needed:
                        demand_shelves[shelf.shelf_id] = (name, amount, shelf.point is not None)
                    if amount and amount[0] == amount[1]:
                        full_shelves.add(shelf.shelf_id)
                    else:
                        full_shelves.discard(shelf.shelf_id)
                        available = inventory.get(name, -1)
                        if available <= 0:
                            handled_shelves.add(shelf.shelf_id)
                            book_skipped_shelves.add(shelf.shelf_id)
                            (blocked_shelves if available == 0 else unknown_stock_shelves).add(shelf.shelf_id)
                            reason = '账面仓库库存为0' if available == 0 else '账面仓库库存未确认'
                            logger.info(f'越州商行：{name}货架 {shelf.shelf_id} {reason}，跳过派工')
                            if not remaining:
                                self._restock_note = '。'.join(filter(None, (
                                    self._restock_note, f'{name}货架 {shelf.shelf_id} {reason}',
                                )))
                            continue
                        if amount and shelf.point is not None:
                            placed, capacity = amount
                            placement_gap = capacity - placed
                            sellable_gain = added_sellable_units(
                                placed, min(placement_gap, available),
                                getattr(self, '_shelf_bonuses', {}).get(shelf.shelf_id, 0),
                                level=LEVEL_BY_CAPACITY.get(capacity, DEFAULT_SHELF_LEVEL))
                            rank = (available < placement_gap,
                                    name not in remaining if sellable_needed else not shelf.marked,
                                    abs(sellable_needed - sellable_gain) if sellable_needed else placement_gap,
                                    bool(sellable_needed and sellable_gain > sellable_needed))
                            short.append((rank, shelf))
                if not short:
                    if remaining:
                        reasons = {}
                        for name in remaining:
                            ids = shelves_by_demand[name]
                            if not ids:
                                reasons[name] = '地图无对应标注货架'
                                continue
                            available_ids = ids - blocked_shelves - unknown_stock_shelves - active_shelves
                            if available_ids <= full_shelves:
                                details = []
                                if ids & active_shelves:
                                    details.append('货架正在补货')
                                if ids & blocked_shelves:
                                    details.append('仓库库存不足')
                                if ids & unknown_stock_shelves:
                                    details.append('仓库库存未确认')
                                if available_ids:
                                    details.append('其余货架均已满' if details else '标注货架均已满')
                                reasons[name] = '、'.join(details)
                        if len(reasons) == len(remaining):
                            return finish_priority()
                    elif products.keys() <= (handled_shelves | full_shelves):
                        return submitted, not failed
                    break
                _, shelf = min(short, key=lambda target: target[0])
                attempted.add(shelf.shelf_id)
                self.device.screenshot()
                if not self._can_scan_shelves():
                    return submitted, False
                current = next((candidate for candidate in shelf_candidates(
                    self.device.image, projections, shelf_ids={shelf.shelf_id},
                    registration=camera.locate(self.device.image),
                ) if same_shelf_target(image, self.device.image, shelf, candidate)), None)
                if current is None:
                    continue
                confirmed = read_stock(self.device.image, [current], stock_cache)[0]
                observe_shelf_level(levels, current.shelf_id, confirmed)
                if confirmed is None:
                    continue
                if confirmed[0] == confirmed[1]:
                    full_shelves.add(shelf.shelf_id)
                    continue
                name = products[shelf.shelf_id]
                observed_name = next(iter(read_shelf_products(self.device.image, [current])), '')
                if observed_name and name != observed_name:
                    if levels is not None:
                        levels[shelf.shelf_id] = None
                    logger.warning(f'越州商行：货架 {shelf.shelf_id} 地图标注为{name}，屏幕读到{observed_name}，跳过')
                    continue
                quantity = inventory[name]
                logger.info(f'越州商行：补货架 {current.shelf_id} {name} {confirmed[0]}/{confirmed[1]}'
                            f'，仓库账面剩 {quantity}，落点={current.point}')
                result = (self._submit_restock(current.point, product=name, reconcile=reconcile)
                          if pending_inventory is not None else self._submit_restock(current.point))
                if result == 'stock_shortage' and global_restock:
                    if not self._can_scan_shelves():
                        return submitted, False
                    blocked_shelves.add(shelf.shelf_id)
                    handled_shelves.add(shelf.shelf_id)
                    logger.info(f'越州商行：货架 {shelf.shelf_id} {name} 仓库库存不足，本轮跳过该货架')
                    if not remaining:
                        note = f'{name}货架 {shelf.shelf_id} 仓库库存不足'
                        self._restock_note = '。'.join(filter(None, (self._restock_note, note)))
                        failed = True
                    continue
                if result in ('stock_shortage', 'no_manager'):
                    reason = '库存不足' if result == 'stock_shortage' else '当前列表无可用补货负责人'
                    if result == 'stock_shortage':
                        self._restock_note = f'{name}货架 {shelf.shelf_id} 仓库库存不足'
                    logger.warning(f'越州商行：{reason}，在货架 {shelf.shelf_id} 停止派工，已提交 {submitted} 处')
                    return submitted, False
                if result == 'in_progress':
                    active_shelves.add(shelf.shelf_id)
                if result in ('submitted', 'skipped', 'in_progress'):
                    handled_shelves.add(shelf.shelf_id)
                if result == 'submitted':
                    submitted += 1
                    if pending_inventory is not None:
                        pending_inventory.add(name)
                    placed, capacity = confirmed
                    added = min(capacity - placed, inventory[name])
                    inventory[name] -= added
                    if remaining:
                        sellable_gain = added_sellable_units(
                            placed, added, getattr(self, '_shelf_bonuses', {}).get(shelf.shelf_id, 0),
                            level=LEVEL_BY_CAPACITY.get(capacity, DEFAULT_SHELF_LEVEL))
                        credit_restock_quantity(remaining, name, sellable_gain)
                        logger.info(f'越州商行：按已派工货架估算，{name}可售卖量增加 {sellable_gain}，下一批待补 ' +
                                    ('、'.join(f'{goods} {amount}' for goods, amount in remaining.items()) or '无'))
                    self.device.sleep(1.2)
            else:
                failed = True
            scope = set.union(*(shelves_by_demand[name] for name in remaining)) if remaining else set(products)
            unchecked = scope - handled_shelves - full_shelves
            due = self._customer_due_at
            if (not unchecked or view == SCAN_LIMIT or (due is not None and
                    (due <= datetime.now() or (not remaining and due - datetime.now() <= GLOBAL_RESTOCK_BUFFER)))):
                break
            stalled = (previous_offset is not None and camera.offset is not None
                       and max(abs(a - b) for a, b in zip(previous_offset, camera.offset)) <= 8
                       and previous_targets == unchecked)
            if not stalled:
                used_starts.clear()
            elif len(used_starts) >= 3:
                logger.warning(f'越州商行：更换滑动起点后视野仍未移动，货架定位 {camera.offset}')
                self.save_abnormal_screenshot('shaoxing_trade_camera_stalled')
                break
            else:
                logger.info('越州商行：货架位置未变化，更换滑动起点')
            # Retry the original target once before trying a different direction at a map edge.
            swipe = previous_swipe if stalled and len(used_starts) == 1 else camera.next_swipe(unchecked, tried)
            if swipe is None:
                break
            start = camera.drag_start(self.device.image, swipe, used_starts)
            if start is None:
                logger.warning('越州商行：没有可用的滑动起点')
                break
            used_starts.add(start)
            previous_offset, previous_targets, previous_swipe = camera.offset, unchecked, swipe
            delta_x, delta_y = swipe
            logger.info(f'越州商行：移动视野查剩余货架 {len(unchecked)} 个，定位 {camera.offset}，起点 {start}，滑动 {swipe}')
            gestures.move(self.device, start, (start[0] + delta_x, start[1] + delta_y),
                          name=f'SHAOXING_TRADE_SCAN_{delta_x}_{delta_y}', swipe=(0.55, 0.65))
            camera.offset = None
            camera.image = None
            self.device.sleep(.7)
        if not mapped:
            logger.warning('越州商行：巡查未定位到地图货架')
        if remaining:
            logger.warning('越州商行：下一批仍待补 ' + '、'.join(f'{name} {amount}' for name, amount in remaining.items()))
            logger.info(f'越州商行：对应货架巡查记录 {demand_shelves}')
            if global_restock:
                return finish_priority()
        unchecked = scope - handled_shelves - full_shelves
        if unchecked:
            logger.warning('越州商行：仍待复查的货架 ' + '、'.join(sorted(unchecked)))
        return submitted, mapped and not remaining and not unchecked and not failed

    def _leave(self):
        self.device.screenshot()
        page = self._page()
        for _ in range(3):
            if page == 'empty_purchase':
                if self._dismiss_empty_purchase() is None:
                    return False
                page = self._page()
            if page is None or page == 'customers_closing':
                page = self._wait('shop', 'customers', 'exit', *RESTOCK_PANELS, timeout=3)
            if page == 'customers':
                page = self._close_customers()
            if page == 'no_manager':
                if not self.acknowledge_shaoxing_no_manager():
                    return False
                page = self._page()
            if page in RESTOCK_PANELS and self._close_restock_panels(page):
                page = 'shop'
            if page != 'shop' or not self._tap_if('leave'):
                break
            # An earlier forecast tap can finish opening after the leave tap.
            # Recover that panel before trying to leave again.
            page = self._wait('exit', 'customers', 'customers_closing')
            if page is None:
                # The transition can become visible just after the deadline.
                # Read a final frame before giving up or sending another tap.
                self.device.screenshot()
                page = self._page()
            if page not in ('customers', 'customers_closing'):
                break
        left = (page == 'exit'
                and self._tap_if('exit') and self.wait_city_arrival(timeout=35, city_target=self.CITY))
        if not left:
            logger.warning(f'Shaoxing trade exit not confirmed from page={page!r}')
            self.save_abnormal_screenshot('shaoxing_trade_task_exit_failed')
        return left

    def run(self):
        logger.hr('JIANGNAN SHAOXING TRADE HOUSE', level=0)
        mode = self.config.cross_get(self._key('Mode'), default='serve_and_restock')
        only_when_ready = self.config.cross_get(self._key('OnlyWhenReady'), default=False)
        logger.info(f'越州商行{self.FLOOR}楼：运行模式 {mode}，备齐开门={only_when_ready}')
        open_new = mode != 'restock_only'
        rich_only = mode == 'rich_only'
        rich_global = rich_only and self.config.cross_get(self._key('GlobalRestock'), default=False)
        self._customer_due_at = None
        self._restock_note = ''
        self._restock_inventory_pending = set()
        page = self._enter()
        if page == 'shop' and not self._claim_completed_shelves():
            page = self._page()
        serving_options = dict(open_new=open_new, only_when_ready=only_when_ready)
        if rich_only:
            serving_options['rich_only'] = True
        floor_failed = page == 'floor_unconfirmed'
        outcome = self._serve(page, **serving_options) if page and not floor_failed else None
        target = self._customer_due_at
        if target is None and open_new and outcome in ('served', 'cooldown', 'served_rich_waiting_stock'):
            target = self._next_customer()
        self._customer_due_at = target
        if page and not floor_failed and outcome is None:
            self.save_abnormal_screenshot('shaoxing_trade_serving_unconfirmed')
        completed = outcome in SERVING_RESULTS
        failure = f'未确认{self.FLOOR}楼，跳过迎客与补货' if floor_failed else '迎客状态未确认'
        status = [SERVING_RESULTS.get(outcome, failure if page else '未能进入越州商行')]
        restock = rich_global or (outcome in RICH_RESTOCK_RESULTS if rich_only else mode != 'serve_only')
        if page and not floor_failed and restock and (completed or (rich_global and self._page() == 'shop')):
            submitted, restocked = self._restock()
            completed = completed and restocked
            status.append(f'提交补货 {submitted} 处')
            status.append(self._restock_note or ('巡查完成' if restocked else '补货巡查有待复查'))
            target = self._customer_due_at
            if rich_global and target is not None and target <= datetime.now() and self._page() == 'shop':
                self._customer_due_at = None
                outcome = self._serve('shop', **serving_options)
                status.append(SERVING_RESULTS.get(outcome, '迎客状态未确认'))
                completed = restocked and outcome in SERVING_RESULTS
                target = self._customer_due_at
                if target is None and outcome in ('served', 'cooldown', 'served_rich_waiting_stock'):
                    target = self._next_customer()
        elif completed and self._page() == 'shop' and not self._claim_completed_shelves():
            completed = False
            status.append('货架完成标注有待复查')
        left = bool(self._leave()) if page else False
        if (left and self._restock_inventory_pending
                and (target is None or target - datetime.now() > GLOBAL_RESTOCK_BUFFER)):
            left = self._verify_restock_inventory()
        if self._restock_inventory_pending:
            status.append('仓库库存待复查 ' + '、'.join(sorted(self._restock_inventory_pending)))
        if page and not left:
            status.append('未确认返回绍兴府')
        status = '，'.join(status)
        logger.info(f'越州商行{self.FLOOR}楼：{status}')
        self.config.modified[self._key('Status')] = status
        success = completed and left
        if target is None:
            self.config.task_delay(success=success and (outcome == 'served' or not open_new))
        elif success:
            if rich_global:
                self.config.task_delay(success=True, target=target)
            else:
                self.config.task_delay(target=target)
        else:
            self.config.task_delay(success=False, target=target)
        if left:
            return True
        # A local failure with the city already visible is a scheduled retry,
        # including failed entry and a warehouse recheck after successful exit.
        self.device.screenshot()
        if self.current_navigation_page() in ('main', 'city_panel'):
            logger.info('Shaoxing trade retry scheduled; city page confirmed')
            return True
        return False


class JiangnanShaoxingTradeHouseUpstairs(JiangnanShaoxingTradeHouse):
    TASK = 'JiangnanShaoxingTradeHouseUpstairs'
    FLOOR = 2
