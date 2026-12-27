"""Read-only navigation and overlap-checked capture of both bag lists."""
from datetime import date, datetime, timedelta
import re

import cv2
import numpy as np

from module.jiangnan.core import gestures
from module.base.button import Button
from module.jiangnan.core.app import JiangnanApp
from module.jiangnan.recognition.bag import recognize
from module.jiangnan.storage import bag
from module.logger import logger


def read_balances(image):
    """Require matching results from tight and padded crops of each HUD counter."""
    from module.jiangnan.recognition.text import read_scored
    if image is None or image.shape != (720, 1280, 3):
        return {}
    crops = [image[y-pad:y+32+pad, x-pad:right+pad]
             for x, y, right in ((1127, 24, 1269), (1126, 71, 1229)) for pad in (0, 2)]
    lines = read_scored(crops)
    values = {}
    for key, pair in zip(bag.BALANCES, (lines[:2], lines[2:])):
        digits = [s.strip().replace('，', ',') for s, score in pair if score >= .95]
        if (len(digits) == 2 and digits[0] == digits[1]
                and re.fullmatch(r'(?:0|[1-9][0-9]{0,2}(?:,[0-9]{3})*)', digits[0])):
            values[key] = int(digits[0].replace(',', ''))
    return values


class BagNavigationError(ValueError):
    """An unconfirmed daily menu can be revisited without restarting the game."""


def locate(gray, name, box):
    x, y, right, bottom = box
    from module.jiangnan.recognition import text as labels
    if name == 'entry' and gray.shape == (720, 1280):
        # All seven menu strips have similar ink density. Check the entire
        # row and verify a neighbour before accepting the unique 行囊 label.
        starts = (749, 821, 894, 966, 1037, 1108, 1180)
        strips = [labels.horizontal_line(gray[403:535, left:left+62], 2)
                  for left in starts]
        words = [word for word, _ in labels.read_lines(strips, minimum=.93)]
        if words.count('行囊') == 1:
            i = words.index('行囊')
            if ((i and words[i-1] == '闲人') or
                    (i+1 < len(words) and words[i+1] == '图鉴')):
                return starts[i]+31, 469
    key = 'daily/bag/' + name
    if key in labels.LABELS:
        return labels.center(labels.locate(gray, key, box))
    from module.jiangnan.recognition.icon_library import ui_icon
    pattern = cv2.cvtColor(ui_icon('menu_more'), cv2.COLOR_RGB2GRAY)
    scores = cv2.matchTemplate(gray[y:bottom, x:right], pattern, cv2.TM_CCOEFF_NORMED)
    _, score, _, (dx, dy) = cv2.minMaxLoc(scores)
    if score > .84:
        return x + dx + pattern.shape[1] // 2, y + dy + pattern.shape[0] // 2


def shift(previous, current, minimum=.80):
    # The whole width prevents similar card borders from matching another row.
    scores = cv2.matchTemplate(previous, current[:100], cv2.TM_CCOEFF_NORMED)
    _, score, _, (_, delta) = cv2.minMaxLoc(scores)
    if score < minimum:
        raise ValueError('Bag scroll lost overlap (%.3f)' % score)
    return delta


class JiangnanBagScan(JiangnanApp):
    tabs = {'tasks': 492, 'items': 632}

    def frame(self, delay=.45):
        self.device.sleep(delay)
        self.device.screenshot()
        return cv2.cvtColor(self.device.image, cv2.COLOR_RGB2GRAY)

    def tap(self, name, x, y):
        area = (x-5, y-5, x+5, y+5)
        self.device.click(Button(area=area, color=(), button=area, name='BAG_' + name))

    @staticmethod
    def opened(gray):
        return locate(gray, 'title', (182, 52, 322, 265))

    def _wait_open(self, gray=None):
        previous = None
        for _ in range(16):
            if gray is None:
                gray = self.frame(.25)
            if self.opened(gray):
                from module.jiangnan.recognition.registration import stationary
                cards = gray[118:664, 340:1085]
                if stationary(previous, cards):
                    return
                previous = cards.copy()
            else:
                previous = None
            gray = None
        raise BagNavigationError('Bag did not settle after opening')

    def _capture_balances(self):
        try:
            values = read_balances(self.device.image)
            bag.save_balances(self.config.config_name, values)
            logger.attr('BagBalances', values)
            if len(values) != len(bag.BALANCES):
                logger.warning('Bag balances incomplete, leaving uncertain values unchanged')
                self.save_abnormal_screenshot('bag_balance_uncertain')
            return len(values) == len(bag.BALANCES)
        except (ValueError, RuntimeError, OSError, cv2.error) as exc:
            logger.warning(f'Bag balance scan failed: {exc}')
            return False

    def open_bag(self):
        initial = self.frame(0)
        if self.opened(initial):
            return self._wait_open(initial)
        if not self.ensure_ready():
            raise ValueError('City not ready')
        gray = self.frame()
        self._balances_done = self._capture_balances()
        box = (760, 335, 1270, 565)
        entry = locate(gray, 'entry', box)
        if not entry:
            more = locate(gray, 'more', (1060, 510, 1280, 720))
            if not more:
                raise BagNavigationError('More menu missing')
            self.tap('MORE', *more)
            for _ in range(8):
                entry = locate(self.frame(.25), 'entry', box)
                if entry:
                    break
        if not entry:
            raise BagNavigationError('Bag entry missing')
        self.tap('OPEN', *entry)
        self._wait_open()

    def _page_views(self, key, gray):
        y = self.tabs[key]
        if not (self.opened(gray) and locate(gray, key, (190, y-40, 322, y+40))
                and locate(gray, 'all', (985, 54, 1096, 115))):
            raise ValueError('Expected unfiltered bag tab ' + key)
        # frame() already converted this screenshot. Keep the RGB view only
        # until the next input, copying just the new rows for the final mosaic.
        return self.device.image[118:664, 340:1085], gray[118:664, 340:1085]

    def _scroll_frame(self, previous):
        # The bag drifts by 1-2 px even after release. Compare the actual
        # displacement on both frames, then stitch using the newest offset.
        first = self.frame(.18)[118:664, 340:1085]
        if np.array_equal(first, previous):
            return self.frame(.30), None
        gray = self.frame(.10)
        current = gray[118:664, 340:1085]
        try:
            delta = shift(previous, current, minimum=.93)
            if delta > 2:
                early = delta if np.array_equal(first, current) else shift(previous, first, minimum=.93)
                if early > 2 and 0 <= delta - early <= 2:
                    return gray, delta
        except ValueError:
            pass  # A transitional frame cannot authorize a new drag.
        return self.frame(.20), None

    def _read_scroll(self, key, previous):
        gray, delta = self._scroll_frame(previous)
        try:
            page, current = self._page_views(key, gray)
            return page, current, delta if delta is not None else shift(previous, current)
        except ValueError:
            # Never drag again on a broken seam. Give the current animation
            # one more chance to settle and verify the same tab and overlap.
            page, current = self._page_views(key, self.frame(.25))
            return page, current, shift(previous, current)

    def capture(self, key):
        self.tap(key, 255, self.tabs[key])
        # Cycling the type selector resets the remembered position to row 1.
        for step in range(9):
            gray = self.frame(.55)
            y = self.tabs[key]
            if not (self.opened(gray) and locate(gray, key, (190, y-40, 322, y+40))):
                raise ValueError('Bag tab missing')
            if step and locate(gray, 'all', (985, 54, 1096, 115)):
                break
            self.tap('TYPE', 1041, 89)
        else:
            raise ValueError('Cannot select all')
        page, previous = self._page_views(key, self.frame(.48))
        parts = [page.copy()]
        idle = 0
        for i in range(100):
            # Alternate reliable lanes. A stalled drag still probes both
            # other columns at different heights before declaring bottom.
            x = 861 if idle == 2 else (417, 562)[i % 2]
            y = (553, 481, 609)[idle]
            gestures.move(self.device, (x, y), (x, max(146, y - 363)), name='BAG_SCROLL',
                          swipe_linear=True, point_random=(0, 0, 0, 0))
            page, previous, delta = self._read_scroll(key, previous)
            if delta <= 2:
                idle += 1
                if idle >= 3:
                    logger.info('Bag %s bottom after %d drags' % (key, i+1))
                    return np.vstack(parts)
            else:
                idle = 0
                self.device.click_record_remove('BAG_SCROLL')
                parts.append(page[-delta:].copy())
        raise ValueError('Bag bottom not reached')

    def collect(self):
        self._balances_done = False
        try:
            self.open_bag()
            return {key: self.capture(key) for key in self.tabs}
        finally:
            if self.opened(self.frame()):
                self.tap('CLOSE', 1164, 405)
                self.frame()
                if not self._balances_done and self.is_in_main():
                    self._capture_balances()

    def run(self):
        profile = self.config.config_name
        try:
            if date.today().isoformat() not in bag.history(profile):
                images = self.collect()
                sections = {}
                for key, image in images.items():
                    try:
                        sections[key] = recognize(image, key)
                    except (ValueError, RuntimeError, OSError, cv2.error) as exc:
                        # Both lists have already been captured and closed.
                        # A failed local decode must not stop unrelated tasks.
                        logger.warning(f'Bag {key} recognition deferred: {exc}')
                        self.save_abnormal_screenshot('bag_' + key, image=image)
                        self.config.task_delay(success=False)
                        return True
                    logger.info('Bag %s: %d cards' % (key, len(sections[key])))
                try:
                    bag.save(profile, sections)
                except (TypeError, ValueError, OSError) as exc:
                    # Saving is local. Reloading the game cannot repair an
                    # invalid field, so defer only this task with no success stamp.
                    logger.exception('Bag snapshot save failed: %s' % exc)
                    self.config.task_delay(success=False)
                    return True
        except (ValueError, RuntimeError, OSError, cv2.error) as exc:
            logger.warning('Bag scan failed: %s' % exc)
            self.save_abnormal_screenshot('bag_scan_failed')
            self.config.task_delay(success=False)
            # Keep the retry clock and leave history empty. An unavailable
            # menu should not count towards the scheduler's fatal streak.
            return isinstance(exc, BagNavigationError)
        tomorrow = date.today() + timedelta(days=1)
        self.config.task_delay(target=datetime.combine(
            tomorrow, datetime.strptime(self.config.Scheduler_ServerUpdate, '%H:%M').time()))
        return True
