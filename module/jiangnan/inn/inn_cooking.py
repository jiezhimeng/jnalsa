"""Cook each visible dish while keeping the configured spice reserve."""
from dataclasses import dataclass
from typing import Optional

import numpy as np

from module.jiangnan.inn.inn_controls import InnControls, match, reward_accept
from module.jiangnan.inn.inn_map import map_to_screen
from module.jiangnan.inn.inn_spice import InnSpice, RESERVE, SPICES, spice_at
from module.jiangnan.inn.inn_workflow import InnFeatureResult
from module.jiangnan.recognition.icon_library import ui_icon
from module.jiangnan.recognition.text import read_lines
from module.logger import logger


CHEF_POINT = (2633, 1532)


@dataclass(frozen=True)
class Dish:
    button: tuple
    title: str
    spice: Optional[str]
    progress: float
    single_cost: bool


def find_chef(image, location):
    x, y = map_to_screen(location, CHEF_POINT)
    w, h = 55/location['scale'], 72/location['scale']
    return match(image, 'chef', tuple(map(int, (x-w, y-h, x+w, y+h))), 0.79,
                 scale=1/location['scale'])


def cooking_panel(image):
    if not (match(image, 'cook_title', (192, 61, 311, 247), 0.92)
            and match(image, 'cook_spice', (187, 583, 314, 657), 0.92)):
        return None
    return read_dishes(image)


def food_god_panel(image):
    if not (match(image, 'food_god_title', (191, 55, 316, 417), 0.94)
            and match(image, 'food_god_header', (326, 54, 578, 101), 0.91)):
        return None
    return read_dishes(image)


def cooking_progress(bar):
    """Fit a single fill/track boundary to the unobscured part of the rail."""
    if bar.shape != (20, 326, 3):
        return None
    stripe = bar[-9:].astype(np.float32)

    def error(key):
        # The card crop excludes the translucent ends and top/bottom margins.
        reference = ui_icon(key)[15:24, 3:-3]
        return np.square(stripe - reference).mean(axis=(0, 2))

    fill, track = error('cook_fill'), error('cook_track')
    # Try every split, including empty and full. Isolated dish fragments
    # to the right cannot create a second filled segment.
    costs = np.r_[0., fill.cumsum()] + np.r_[track[::-1].cumsum()[::-1], 0.]
    split = int(costs.argmin())
    if costs[split] > len(fill) * 18**2:
        return None
    return split / len(fill)


def read_dishes(image):
    dishes = []
    for area in ((329, 568, 745, 644), (735, 568, 1092, 644)):
        button = match(image, 'cook_one', area, 0.91)
        if not button:
            continue
        x, y = button[:2]
        if x < 482 or x > 975:
            continue  # A partially visible card can be read after scrolling.
        label = image[y-416:y-380, x-133:x+69]
        price = image[y+6:y+35, x-144:x-106]
        (title, _), (amount, _) = read_lines([label, price])
        cost = amount == '-1'
        sizes = (72, 66, 70, 74)
        spice = spice_at(image[y-25:y+58, x-235:x-133], sizes)
        # The parchment clips the left edge of the spice on the last page.
        # Its artwork starts about 219 px left of the button. Keep at
        # least three quarters of the icon and exclude the border itself.
        clipped = 329 - (x - 219)
        if spice is None and 0 < clipped <= 14:
            spice = spice_at(image[y-25:y+58, 329:x-133], sizes + (73,), trim_left=clipped+2)
        bar = image[y-78:y-58, x-194:x+132]
        progress = cooking_progress(bar)
        if not title or progress is None or spice not in SPICES:
            return None
        dishes.append(Dish(button, title, spice, progress, cost))
    return tuple(dishes) or None


def same_dish(a, b):
    return bool(a.title and a.title == b.title and a.spice in SPICES and a.spice == b.spice)


def same_menu(first, second, tolerance=7):
    return bool(first and second) and len(first) == len(second) and all(
        same_dish(a, b) and abs(a.button[0]-b.button[0]) <= tolerance for a, b in zip(first, second))


class InnCooking(InnControls):
    MAX_SWIPES = 8
    read_menu = staticmethod(cooking_panel)
    reward_kind = 'cooking'

    def __init__(self, inn):
        super().__init__(inn)
        self.spices = getattr(inn, 'dining_spices', None) or InnSpice(inn)

    def _open(self):
        # The notice above the spice button can cover the chef before he reaches the HUD.
        def visible(location, x, y):
            if not (160 <= x <= 1110 and 150 <= y <= 500):
                return False
            if x < 410 and y < 195:
                return False
            if y > 410 and x > 925:
                return bool(find_chef(self.inn.device.image, location))
            return True

        def aim(location, x, y):
            return np.clip(x, 280, 870), np.clip(y, 220, 350)

        location = self._position(CHEF_POINT, 'INN_CHEF_POSITION', ready=visible, aim=aim)
        if location is None:
            return None
        previous = find_chef(self.inn.device.image, location)

        def stable_chef(image):
            nonlocal previous
            if not self._main():
                previous = None
                return None
            fresh = find_chef(image, location)
            stable = (fresh is not None and previous is not None
                      and max(abs(a-b) for a, b in zip(previous, fresh)) <= 8)
            previous = fresh
            return fresh if stable else None

        fresh = self._wait(stable_chef, frames=5)
        if fresh is None:
            x, y = map_to_screen(location, CHEF_POINT)
            logger.warning(f'Inn chef not visible at confirmed map projection ({x:.0f}, {y:.0f})')
            return None
        x, y = (fresh[0]+fresh[2])//2, (fresh[1]+fresh[3])//2
        self._click((x-5, y-5, x+5, y+5), 'INN_CHEF_OPEN')
        menu = self._wait(self.read_menu)
        if menu is None:
            logger.warning('Inn chef clicked, but the cooking menu did not open')
        return menu

    def _swipe(self, direction):
        left, right = (527, 983) if direction > 0 else (983, 527)
        self.inn.jiangnan_drag((left, 434), (right, 434), 'INN_COOK_MENU_SCROLL',
                              hold_duration=0.12, swipe_duration=0.6)
        self.inn.device.sleep(0.45)
        # Titles and buttons can already be readable while the page springs back.
        previous = None

        def settled(image):
            nonlocal previous
            menu = self.read_menu(image)
            stable = same_menu(previous, menu, tolerance=2)
            previous = menu
            return menu if stable else None

        return self._wait(settled)

    def _start_of_menu(self, menu):
        for _ in range(self.MAX_SWIPES):
            fresh = self._swipe(1)
            if fresh is None or same_menu(menu, fresh):
                return fresh
            menu = fresh
        return None

    def _resume_menu(self, swipes, reopen, frames):
        menu = self._wait(self.read_menu, frames=frames)
        if menu is not None:
            self.inn.device.click_record_remove('INN_'+self.reward_kind.upper()+'_ACCEPT')
            # A completed card is removed. If we stayed on the first page,
            # the remaining cards are already in order.
            return self._start_of_menu(menu) if swipes else menu
        if self._wait_main():
            self.inn.device.click_record_remove('INN_'+self.reward_kind.upper()+'_ACCEPT')
            menu = reopen()
            if menu is not None:
                return self._start_of_menu(menu)
        return None

    def _cook_one(self, dish):
        stock = self.spices.stock
        if (stock is None or not dish.single_cost or dish.spice not in SPICES
                or stock.amounts[SPICES.index(dish.spice)] < 1):
            return None
        self._click(dish.button, 'INN_COOK_ONE')
        self.spices.adjust({dish.spice: -1})

        def detect(image):
            accept = reward_accept(image, self.reward_kind)
            if accept:
                return 'reward', accept
            menu = self.read_menu(image)
            if menu is None:
                return None
            current = next((card for card in menu if same_dish(dish, card)), None)
            if current is None:
                return None
            if current.progress > dish.progress+0.025 and current.progress < 0.97:
                return 'progress', menu
            return None

        outcome = self._wait(detect, frames=23)
        if outcome and outcome[0] in ('progress', 'reward'):
            # This tap advanced the game. Keep the guard for unconfirmed input.
            self.inn.device.click_record_remove('INN_COOK_ONE')
        elif not outcome:
            # A stale balance must be read again before another portion.
            self.spices.stock = None
        return outcome

    def _retry(self, status, close_menu=False):
        self.inn.save_abnormal_screenshot('inn_cooking_unconfirmed')
        if close_menu and self.read_menu(self.inn.device.image) is not None:
            self._close_panel('INN_COOK_CLOSE')
        return InnFeatureResult('retry', status, keep_open=not self._main())

    def run(self, now):
        menu = self._open()
        if menu is None:
            return self._retry('[未确认烹饪界面]')
        if self.spices.stock is None:
            back = self.spices.refresh(from_cooking=True)
            if back is None:
                return self._retry('[未确认香料库存或出售结果]')
            menu = self._open() if back == 'main' else self.read_menu(self.inn.device.image)
        first = self._start_of_menu(menu) if menu is not None else None
        if first is None:
            return self._retry('[未确认菜单起点]')
        cooked = rewarded = swipes = 0
        uncertain = False
        blocked = set()
        menu = first
        while True:
            remaining = dict(zip(SPICES, self.spices.stock.amounts))
            dish = next((card for card in menu if card.single_cost and card.progress < 0.97
                         and remaining.get(card.spice, 0) > RESERVE), None)
            if dish is None:
                uncertain |= any(not card.single_cost or card.spice is None for card in menu)
                blocked.update(card.spice for card in menu if card.spice and card.progress < 0.97
                               and remaining[card.spice] <= RESERVE)
                if swipes >= self.MAX_SWIPES:
                    return self._retry('[未确认菜单末页]')
                fresh = self._swipe(-1)
                swipes += 1
                if fresh is None:
                    return self._retry('[滑动后未确认烹饪界面]')
                if not same_menu(menu, fresh):
                    menu = fresh
                    continue
                if not self._close_panel('INN_COOK_CLOSE'):
                    return self._retry('[烹饪结束后未确认返回客栈]')
                status = '[烧菜%d份，收下%d次好评空碟]' % (cooked, rewarded)
                if uncertain:
                    return InnFeatureResult('retry', status+'[有菜品香料未识别]')
                if blocked:
                    return InnFeatureResult('done', status+'[缺料，等待食客补充香料]',
                                            blocked_spices=tuple(name for name in SPICES if name in blocked))
                return InnFeatureResult('done', status+'[已检查菜单，每种香料保留至少4个]', blocked_spices=())

            outcome = self._cook_one(dish)
            if outcome is None:
                self.spices.stock = None
                return self._retry('[烧菜结果未确认，未重复点击]', close_menu=True)
            state, result = outcome
            cooked += 1
            if state != 'reward':
                menu = result
                continue
            if not self._accept_reward('cooking', result):
                return self._retry('[好评空碟未确认收下]')
            rewarded += 1
            menu = self._resume_menu(swipes, self._open, frames=5)
            if menu is None:
                return self._retry('[收下好评空碟后未恢复菜单]')
            swipes = 0
