"""Yingtian inn navigation, cooking, diners and daily keeper clicks."""
import time

import cv2

from module.base.button import Button
from module.jiangnan.core.building import JiangnanBuilding
from module.jiangnan.inn.inn_controls import InnControls, inn_foundation_option, inn_sign
from module.jiangnan.inn.inn_map import locate_inn_view, save_map_observation
from module.jiangnan.inn.inn_workflow import InnWorkflow
from module.jiangnan.inn.inn_cooking import InnCooking
from module.jiangnan.inn.inn_schedule import INN_TASK
from module.jiangnan.inn.inn_goods import InnGoodsCollector
from module.jiangnan.inn.inn_diners import InnDiners, expel_without_duster
from module.jiangnan.inn.inn_spice import InnSpice
from module.logger import logger


class JiangnanYingtianInn(JiangnanBuilding):
    TASK = INN_TASK
    CITY = '应天府'
    BUILDING = '客栈'

    def __init__(self, config, device=None):
        super().__init__(config=config, device=device, task=self.TASK)
        self.dining_spices = InnSpice(self)

    def prepare_dining_spices(self):
        return self.dining_spices.refresh() == 'main'

    def enter_inn(self, timeout=45):
        self.device.screenshot()
        if self.is_inn_exit_confirm():
            if not self.leave_inn():
                return False
        elif self.is_in_inn():
            if not expel_without_duster(self.device.image):
                return self.ensure_inn_foundation()
            if not self.leave_inn():
                return False
        if not self.switch_city(self.CITY):
            return False
        if not self.search_building(self.BUILDING, exact=True, handle_interference=False):
            return False
        self.device.screenshot()
        if self.is_map_display_menu():
            self.handle_city_map_overlays()
            self.device.screenshot()
            if self.is_map_display_menu():
                return False
        from module.jiangnan.recognition.foundation_trial import resolve, refresh
        target = resolve(self, logger)
        if target is None:
            self.save_abnormal_screenshot('inn_entrance_missing')
            return False
        before = self.device.image.copy()
        self._click_searched_building(target)
        deadline = time.time() + timeout
        retry_after = time.time() + 4
        stable = 0
        while time.time() < deadline:
            self.device.sleep(0.4)
            self.device.screenshot()
            if self.handle_network_timeout_popup():
                return False
            stable = stable + 1 if (not self.is_inn_exit_confirm() and self.is_in_inn()) else 0
            if stable >= 2:
                logger.info('Yingtian inn entered')
                return self.ensure_inn_foundation()
            if (not stable and retry_after and time.time() >= retry_after
                    and self.is_in_main() and self._map_view_unchanged(before, self.device.image)):
                retry_after = None
                self.handle_city_map_overlays()
                self.device.screenshot()
                if self.is_in_main() and not self.is_map_display_menu():
                    fresh = refresh(self.device.image, target)
                    if fresh:
                        self._click_searched_building(fresh)
        self.save_abnormal_screenshot('inn_enter_timeout')
        return False

    def ensure_inn_foundation(self):
        """Confirm the inn's own 地基 toggle via its entrance sign panel."""
        controls = InnControls(self)
        previous = None

        def stable_option(image, selected=None):
            nonlocal previous
            current = inn_foundation_option(image)
            stable = (current is not None and previous is not None and current[0] == previous[0]
                      and max(abs(a-b) for a, b in zip(current[1], previous[1])) <= 3)
            previous = current
            return current if stable and (selected is None or current[0] == selected) else None

        if inn_foundation_option(self.device.image) is None:
            sign = inn_sign(self.device.image) if controls._main() else None
            if not sign:
                self.save_abnormal_screenshot('inn_foundation_sign_missing')
                return False
            controls._click(sign, 'INN_SIGN_OPEN')
        option = controls._wait(stable_option, frames=24)
        if option is not None:
            if not option[0]:
                controls._click(option[1], 'INN_FOUNDATION_ENABLE')
                option = controls._wait(lambda image: stable_option(image, selected=True), frames=24)
            sign = inn_sign(self.device.image) if option else None
            if sign:
                controls._click(sign, 'INN_SIGN_CLOSE')
                if (controls._wait(lambda image: True if controls._main()
                                   and inn_foundation_option(image) is None else None)
                        and controls._wait_main() and not inn_foundation_option(self.device.image)):
                    logger.info('Inn foundation mode confirmed')
                    return True
        self.save_abnormal_screenshot('inn_foundation_unconfirmed')
        logger.warning('Inn foundation mode could not be confirmed')
        return False

    def run(self):
        logger.hr('JIANGNAN YINGTIAN INN', level=0)
        return InnWorkflow(self).run()

    def run_cooking_sales(self, now):
        return InnCooking(self).run(now)

    def run_diners(self, now):
        return InnDiners(self).run(now)

    def run_goods_collection(self, now):
        return InnGoodsCollector(self).run(now)

    def click_inn_keeper(self, area):
        """仅点击两帧均确认的老板娘头上气泡，area 不是人物坐标。"""
        self.device.click(Button(area=(), color=(), button=area, name='INN_KEEPER_BUBBLE_CLICK'))

    def click_inn_reward(self, area):
        """仅供补天石奖励窗的“收下”按钮经过连续两帧确认后调用。"""
        self.device.click(Button(area=(), color=(), button=area, name='INN_KEEPER_REWARD_ACCEPT'))

    def update_map_location(self):
        """Record the last confirmed inn frame without touching the camera."""
        config_name = self.config.config_name
        location = None
        reason = ''
        try:
            self.device.screenshot()
            if self.is_inn_exit_confirm() or not self.is_in_inn():
                reason = '当前画面不是无遮挡的客栈主界面'
            else:
                location = locate_inn_view(self.device.image)
                if location is None:
                    reason = '画面特征不足，未确认地图位置'
        except (OSError, ValueError, cv2.error) as exc:
            reason = '客栈地图读取或匹配失败'
            logger.warning('Inn panorama registration failed: %s' % exc)
        try:
            save_map_observation(config_name, location, reason)
        except OSError as exc:
            # Map diagnostics are optional; never prevent the confirmed exit.
            logger.warning('Unable to save inn map observation: %s' % exc)
        if location is not None:
            logger.attr('InnMapCenter', tuple(round(v, 1) for v in location['center']))
        return location
