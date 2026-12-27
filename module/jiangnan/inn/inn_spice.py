"""Read and make room in the inn spice warehouse."""
from dataclasses import dataclass
import re

import numpy as np

from module.jiangnan.inn.inn_controls import InnControls, match, read_lines
from module.logger import logger
from module.jiangnan.recognition.item_match import identify


RESERVE = 4
REWARD_SPACE = 4  # One observed diner spice reward.
SPICES = ('peppercorn', 'sesame', 'ginger', 'pepper', 'sugar', 'anise')
SPICE_NAMES = dict(zip(SPICES, ('花椒', '香油', '生姜', '胡椒', '红糖', '八角')))
SPICE_KEYS = {label: key for key, label in SPICE_NAMES.items()}
SPICE_ART = tuple(('spice', label) for label in SPICE_KEYS)


def spice_at(region, sizes, *, trim_left=0):
    hit = identify(region, SPICE_ART, sizes, minimum=.78, background=210, trim_left=trim_left)
    return SPICE_KEYS[hit.name] if hit else None


CENTERS = tuple((x, y) for y in (304, 521) for x in (508, 713, 918))


@dataclass(frozen=True)
class SpiceStock:
    used: int
    capacity: int
    amounts: tuple

    def adjust(self, changes):
        amounts = tuple(amount+changes.get(name, 0) for name, amount in zip(SPICES, self.amounts))
        if min(amounts) < 0:
            return None
        return SpiceStock(sum(amounts), self.capacity, amounts)


def diner_reward_spices(image):
    """Read the spice cards before accepting the diner reward."""
    cards = {}
    for x in (268, 361, 454, 547, 640, 733, 826, 919, 1012):
        hit = identify(image[194:338, x-70:x+70], SPICE_ART + (('bag', 'i269'),),
                       (142, 140, 144), minimum=.78, background=210)
        if hit:
            cards[x] = hit
    centers = tuple(cards)
    if not centers or max(abs(x+y-1280) for x, y in zip(centers, reversed(centers))) > 4:
        return None
    if any(right-left != 186 for left, right in zip(centers, centers[1:])):
        return None
    areas = [(x-58, 340, x+58, 379) for x in centers]
    values = read_lines(image, areas, '0123456789')
    if len(values) != len(centers):
        return None
    changes = {}
    for x, amount in zip(centers, values):
        hit = cards[x]
        if hit.name == 'i269':  # 凿子不占香料仓容量。
            continue
        name = SPICE_KEYS[hit.name]
        if not re.fullmatch(r'[1-9]\d{0,3}', amount.strip()):
            return None
        changes[name] = changes.get(name, 0)+int(amount)
    return changes


def warehouse_panel(image):
    return (match(image, 'spice_title', (194, 58, 309, 428), 0.93)
            and match(image, 'spice_capacity', (565, 54, 750, 118), 0.92))


def read_spice_stock(image):
    if not warehouse_panel(image):
        return None
    areas = [(739, 67, 838, 108)] + [(x-29, y-21, x+28, y+19) for x, y in CENTERS]
    values = read_lines(image, areas, '0123456789/')
    if len(values) != len(areas):
        return None
    capacity = re.fullmatch(r'(\d{1,4})\s*/\s*(\d{1,4})', values[0].strip())
    if not capacity:
        return None
    used, limit = map(int, capacity.groups())
    amounts = []
    for expected, text, (x, y) in zip(SPICES, values[1:], CENTERS):
        value = text.strip()
        if re.fullmatch(r'\d{1,4}', value):
            if int(value) and spice_at(image[y-110:y-28, x-55:x+55], (86, 84, 88)) != expected:
                return None
            amounts.append(int(value))
        elif not value:
            # Only the exact capacity sum below can establish all blank slots as zero.
            amounts.append(0)
        else:
            return None
    if not limit or sum(amounts) != used:
        return None
    return SpiceStock(used, limit, tuple(amounts))


def sale_controls(image):
    button = match(image, 'sell', (220, 231, 1100, 645), 0.92)
    if not button:
        return None
    x, y = button[:2]
    minus = match(image, 'sale_minus', (x-93, y-76, x-28, y-28), 0.87)
    plus = match(image, 'sale_plus', (x+109, y-81, x+184, y-23), 0.87)
    # An adjustment button is disabled at its limit. Only the direction
    # we actually need must be available, and selling at the limit is valid.
    if not minus and not plus:
        return None
    return button, minus, plus, (x+13, y-77, x+83, y-25), (x-96, y-145, x+26, y-94)


def plan_sales(stock):
    """Free the required space by leveling the largest remaining stacks."""
    needed = max(0, stock.used-stock.capacity+min(REWARD_SPACE, stock.capacity))
    if sum(max(0, amount-RESERVE) for amount in stock.amounts) < needed:
        return None
    remaining = list(stock.amounts)
    # Recompare after each unit so a formerly largest stack cannot be depleted
    # while other stacks still have more. Equal stacks follow warehouse order.
    for _ in range(needed):
        index = max(range(len(remaining)), key=remaining.__getitem__)
        remaining[index] -= 1
    order = sorted(range(len(remaining)), key=stock.amounts.__getitem__, reverse=True)
    return [(index, stock.amounts[index]-remaining[index]) for index in order
            if remaining[index] < stock.amounts[index]]


class InnSpice(InnControls):
    def __init__(self, inn):
        super().__init__(inn)
        self.stock = None

    def refresh(self, from_cooking=False, for_reward=False):
        self.stock = None
        if not self.open(from_cooking=from_cooking):
            return None
        stock = read_spice_stock(self.inn.device.image)
        if stock is None:
            stock = self._wait(read_spice_stock, frames=5)
        if stock is not None and for_reward:
            stock = self.make_space(for_reward=True, stock=stock)
        back = self.return_from_warehouse()
        if stock is not None and back is not None:
            self.stock = stock
        return back if self.stock is not None else None

    def ensure_reward_space(self):
        if self.stock is None:
            return False
        if self.stock.capacity-self.stock.used >= REWARD_SPACE:
            return True
        if not self.open():
            return False
        self.stock = self.make_space(for_reward=True, stock=self.stock)
        return self.return_from_warehouse() == 'main' and self.stock is not None

    def adjust(self, changes):
        if self.stock is None:
            return False
        self.stock = self.stock.adjust(changes) if changes is not None else None
        return self.stock is not None

    def open(self, from_cooking=False):
        image = self.inn.device.image
        if from_cooking:
            anchor = match(image, 'cook_title', (192, 62, 311, 243), 0.93)
            button = anchor and match(image, 'cook_spice', (189, 586, 310, 654), 0.92)
        else:
            button = match(image, 'main_spice', (997, 641, 1081, 707)) if self._main() else None
        if not button:
            return False
        self._click(button, 'INN_SPICE_OPEN')
        return bool(self._wait(warehouse_panel))

    def _wait_sale_selection(self, name, available):
        readings = []

        def confirm(image):
            controls = sale_controls(image)
            if controls is None:
                return None
            values = read_lines(image, list(controls[3:]))
            readings.append(values)
            if len(values) != 2 or values[1].strip() != name:
                return None
            quantity = values[0].strip()
            if not re.fullmatch(r'\d{1,4}', quantity) or not 1 <= int(quantity) <= available:
                return None
            return controls, int(quantity)

        result = self._wait(confirm, frames=8)
        if result is None:
            logger.warning(f'Inn spice sale selection unconfirmed: {name}, available={available}, readings={readings}')
            self.inn.save_abnormal_screenshot('inn_spice_sale_selection', interval=60)
        return result

    def _wait_sale_quantity(self, name, expected, target):
        readings = []

        def confirm(image):
            controls = sale_controls(image)
            if controls is None:
                return None
            _, minus, plus, quantity_area, _ = controls
            values = read_lines(image, [quantity_area], '0123456789')
            value = values[0].strip() if len(values) == 1 else ''
            readings.append((value, bool(minus), bool(plus)))
            ready = (expected <= target or minus is not None) and (expected >= target or plus is not None)
            return controls if value == str(expected) and ready else None

        # The number and the next adjustment button can settle on different frames.
        controls = self._wait(confirm, frames=12, interval=0.15)
        if controls is None:
            logger.warning(f'Inn spice sale adjustment unconfirmed: {name}, expected={expected}, target={target}, '
                           f'frames (quantity, minus, plus)={readings}')
            self.inn.save_abnormal_screenshot('inn_spice_sale_quantity', interval=60)
        return controls

    def _sell(self, index, stock, amount):
        x, y = CENTERS[index]
        self._click((x-14, y-77, x+14, y-48), 'INN_SPICE_SELECT')
        name = SPICE_NAMES[SPICES[index]]
        selection = self._wait_sale_selection(name, stock.amounts[index])
        if selection is None:
            return None
        (sell, minus, plus, _, _), current = selection
        if (current > amount and minus is None) or (current < amount and plus is None):
            controls = self._wait_sale_quantity(name, current, amount)
            if controls is None:
                return None
            sell, minus, plus, _, _ = controls
        while current != amount:
            step = 1 if current < amount else -1
            adjust = plus if step > 0 else minus
            self._click(adjust, 'INN_SPICE_ADJUST_SALE')
            controls = self._wait_sale_quantity(name, current+step, amount)
            if controls is None:
                return None
            sell, minus, plus, _, _ = controls
            current += step
            self.inn.device.click_record_remove('INN_SPICE_ADJUST_SALE')
        self._click(sell, 'INN_SPICE_SELL')
        if self._wait(lambda image: warehouse_panel(image) if not sale_controls(image) else None) is None:
            return None
        updated = read_spice_stock(self.inn.device.image)
        expected = list(stock.amounts)
        expected[index] -= amount
        if updated is None or updated.amounts != tuple(expected) or updated.used != stock.used-amount:
            return None
        logger.info(f'Inn spice sale confirmed: {name} x{amount}, stock={updated.used}/{updated.capacity}')
        return updated

    def make_space(self, for_reward=False, stock=None):
        """On a full warehouse panel, clear enough room for the next reward."""
        if stock is None:
            stock = read_spice_stock(self.inn.device.image)
        if stock is None or (stock.used < stock.capacity and not for_reward):
            return stock
        plan = plan_sales(stock)
        if plan is None:
            return None
        for index, amount in plan:
            stock = self._sell(index, stock, amount)
            if stock is None:
                return None
        return stock

    def return_from_warehouse(self):
        self._click((1142, 530, 1154, 541), 'INN_SPICE_CLOSE')

        def detect(image):
            if match(image, 'cook_title', (192, 62, 311, 243), 0.93):
                return 'cooking'
            return 'main' if self._main() else None

        return self._wait(detect)
