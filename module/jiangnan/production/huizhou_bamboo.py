"""Collect bamboo around four user-selected map landmarks in Huizhou."""
import re
import time
from datetime import datetime, timedelta


from module.base.button import Button
from module.jiangnan.production.harvest import JiangnanHarvest
from module.jiangnan.recognition.ocr import Ocr
from module.logger import logger


class JiangnanHuizhouBamboo(JiangnanHarvest):
    TASK = 'JiangnanHuizhouBamboo'
    GROUP = TASK + '.huizhou_bamboo'
    CITY = '徽州府'
    INTERVAL = timedelta(hours=4)
    RETRY = timedelta(minutes=10)
    LANDMARK_COUNT = 4

    @classmethod
    def result_matches(cls, text, landmark):
        # search_building normalizes 小花园(4) to 小花园4 before validation.
        name = re.escape(cls.normalize_building_name(landmark))
        value = cls.normalize_building_name(text)
        return bool(name and re.fullmatch(r'(?:[1-5一二三四五]级?)?' + name + '4', value))

    @staticmethod
    def parse_counter(text):
        match = re.fullmatch(r'\s*(\d+)\s*[/／]\s*(\d+)\s*', str(text))
        if match:
            index, total = map(int, match.groups())
            if 1 <= index <= total:
                return index, total
        return None

    def _navigation_buttons(self):
        from module.jiangnan.recognition.production_controls import selector_buttons
        return selector_buttons(self.device.image, (930, 100, 1200, 700))

    def _navigation_state(self):
        areas = self._navigation_buttons()
        matches = []
        for position, upper in enumerate(areas):
            for lower in areas[position+1:]:
                if (abs(upper[0]-lower[0]) > 15 or abs(upper[2]-lower[2]) > 15
                        or not 40 <= lower[1]-upper[1] <= 100):
                    continue
                area = (upper[0], max(0, upper[1]-72), upper[2], upper[1]-7)
                text = Ocr(Button(area=area, color=(), button=area,
                                  name='BAMBOO_LANDMARK_COUNTER'),
                           lang='cnocr', name='BAMBOO_LANDMARK_COUNTER').ocr(self.device.image)
                counter = self.parse_counter(text)
                if counter and counter[1] == self.LANDMARK_COUNT:
                    x1, y1, x2, y2 = lower
                    matches.append((counter[0], counter[1], Button(
                        area=(), color=(), button=(x1+12, y1+7, x2-12, y2-7),
                        name='BAMBOO_LANDMARK_NEXT',
                    )))
        return matches[0] if len(matches) == 1 else None

    def _wait_navigation(self, index, timeout=5):
        deadline = time.monotonic() + timeout
        confirmed = False
        while time.monotonic() < deadline:
            self.device.screenshot()
            if self.is_network_timeout_popup():
                self.handle_network_timeout_popup()
                return None
            found = self._navigation_state()
            if found and found[:2] == (index, self.LANDMARK_COUNT):
                if confirmed:
                    return found
                confirmed = True
            else:
                confirmed = False
            self.device.sleep(0.3)
        return None

    def _locate(self, landmark, index):
        # Selecting a search result only centers the map. Never tap its arrow,
        # foundation icon or building, and never run generic map cleanup here.
        if not self.search_building(
            landmark, result_validator=lambda text: self.result_matches(text, landmark),
            exact=True, handle_interference=False,
        ):
            return None
        found = self._wait_navigation(1)
        for expected in range(2, index+1):
            if not found:
                return None
            self.device.click(found[2])
            self.device.sleep(0.8)
            found = self._wait_navigation(expected)
        return found

    def _clear_position(self, landmark, index):
        self._bamboo_selector_closed = False
        found = self._wait_navigation(index)
        if not found:
            found = self._locate(landmark, index)
            if not found:
                return False
        # Inspect while n/4 is still open; an empty view goes straight to next.
        complete = self.find_complete()
        if complete is None:
            logger.info(f'Bamboo landmark {index}/4: no visible completion remains')
            return True
        self._remember_harvest_complete(complete)
        self.device.click(complete)
        self.device.sleep(.12)
        self.device.screenshot()
        if self.is_network_timeout_popup():
            self.handle_network_timeout_popup()
            return False
        if self.find_warehouse_full() is not None or getattr(self, '_warehouse_full_banner_visible', False):
            self._bamboo_selector_closed = True
            self._bamboo_attempts += 1
            return True
        current = self.find_complete(target=complete)
        if current is None or max(abs(a-b) for a, b in zip(current.button, complete.button)) > 10:
            return False
        self._remember_harvest_complete(current)
        self.device.click(current)
        self._bamboo_selector_closed = True
        self._bamboo_attempts += 1
        self.device.screenshot()
        if self.is_network_timeout_popup():
            self.handle_network_timeout_popup()
            return False
        force_button = self.find_warehouse_full()
        if force_button is not None or getattr(self, '_warehouse_full_banner_visible', False):
            logger.info('徽州竹林仓满，保留产物并跳过当前位置')
            return True
        # This collection task has no production tap to unblock.
        success = self.harvest_all_visible(
            force=False, limit=64, require_one=False,
            initial_wait=1.2, require_main_for_empty=False,
        )
        self._bamboo_attempts += self.last_harvest_count
        return success

    def collect_landmarks(self, landmark):
        found = self._locate(landmark, 1)
        for index in range(1, self.LANDMARK_COUNT+1):
            if not found or not self._clear_position(landmark, index):
                return False
            if index < self.LANDMARK_COUNT:
                if self._bamboo_selector_closed:
                    # Collection intentionally closed n/4. Restore it only
                    # AFTER the entire screen is empty, then go to the next point.
                    found = self._locate(landmark, index+1)
                    continue
                # Re-read the selector after collection; its coordinates can move.
                found = self._wait_navigation(index)
                if not found:
                    return False
                self.device.click(found[2])
                self.device.sleep(0.8)
                found = self._wait_navigation(index+1)
        return True

    def run(self):
        logger.hr('JIANGNAN HUIZHOU BAMBOO', level=1)
        landmark = str(self.config.cross_get(self.GROUP + '.Landmark', default='小花园') or '').strip()
        self._bamboo_attempts = 0
        success = False
        if not landmark:
            status = '定位建筑不能为空，请填写用于定位的四座同名建筑'
        elif self.ensure_ready() and self.switch_city(self.CITY):
            success = self.collect_landmarks(landmark)
            returned = self.ui_goto_main()
            success = success and returned
            status = (f'已检查1/4至4/4，收获操作{self._bamboo_attempts}次（含强制收获）；4小时后再检查'
                      if success else '定位或收取未完成，10分钟后复查')
        else:
            status = '进入徽州府失败，10分钟后复查'
        if not success:
            logger.warning(status)
        now = datetime.now().replace(microsecond=0)
        self.config.modified[self.GROUP + '.Status'] = status
        self.config.modified[self.GROUP + '.LastRun'] = now
        self.config.update()
        self.config.task_delay(target=now + (self.INTERVAL if success else self.RETRY))
        return success
