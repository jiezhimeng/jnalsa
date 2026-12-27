import math
import json
import re
import time
from datetime import datetime, timedelta

import cv2
import numpy as np

from module.base.button import Button
from module.jiangnan.assets import (
    GRAND_CANAL_ASSIGNEE_CHECK,
    GRAND_CANAL_CURRENT_LOCATION_OK,
    GRAND_CANAL_DOCK_PANEL_CHECK,
    GRAND_CANAL_ENTER_BUTTON,
    GRAND_CANAL_EVENT_CHECK,
    GRAND_CANAL_BIG_ORDER_CHECK,
    GRAND_CANAL_EXIT_BUTTON,
    GRAND_CANAL_LOCATE_BUTTON,
    GRAND_CANAL_MOVE_DIALOG_CHECK,
    GRAND_CANAL_PAGE_CHECK,
    GRAND_CANAL_REWARD_CHECK,
    GRAND_CANAL_SAILING_DIALOG_CHECK,
    GRAND_CANAL_SAILING_OK,
    GRAND_CANAL_SECOND_TASK_CARD_CHECK,
    GRAND_CANAL_TASK_CARD_CHECK,
    GRAND_CANAL_WORKING_CHECK,
    GRAND_CANAL_STEPS_COUNT,
    GRAND_CANAL_SINAN_COUNT,
    GRAND_CANAL_SINAN_BUTTON,
    GRAND_CANAL_COMPASS_CHECK,
    GRAND_CANAL_COMPASS_STEPS_COUNT,
    GRAND_CANAL_COMPASS_SPIN,
    GRAND_CANAL_TASK_BUTTON,
    GRAND_CANAL_SINAN_TASK_CHECK,
    GRAND_CANAL_SINAN_OVERFLOW_CHECK,
    GRAND_CANAL_SINAN_CLAIM,
    GRAND_CANAL_SINAN_CLAIM_DONE,
    GRAND_CANAL_SINAN_REWARD,
    GRAND_CANAL_RESOURCE_SHORTAGE_CHECK,
    REWARD_TAKE_BUTTON,
)
from module.jiangnan.production.farm_production import JiangnanFarmProduction
from module.jiangnan.logistics.canal_route import (
    choose_next, custom_route_position, load_topology, locate_ship, parse_custom_route,
    map_visible_destinations, occupied_route_nodes, custom_route_destination,
    route_approach_path, blue_point_translation,
)
from module.jiangnan.logistics.inventory_state import ALL_RESOURCES, JiangnanInventoryState
from module.jiangnan.recognition.ocr import Digit, Ocr
from module.logger import logger


class JiangnanYangzhouGrandCanal(JiangnanFarmProduction):
    """扬州府漕运码头及大运河自动航行、运输和收获。"""

    TASK = 'JiangnanYangzhouGrandCanal'
    GROUP = 'yangzhou_grand_canal'
    CITY = '扬州府'
    BUILDING = '漕运码头'
    RETRY = timedelta(minutes=10)
    DEFAULT_TIME = datetime(2020, 1, 1)
    MAX_ROUTE_STEPS = 16
    SHIP_CENTER = (640, 360)

    REWARD_CARD_CENTERS = (393, 555, 718, 880)

    def __init__(self, config, device=None):
        super().__init__(config=config, device=device, task=self.TASK)
        self.working_time_ocr = Ocr(
            Button(
                area=(1160, 225, 1278, 272), color=(),
                button=(1160, 225, 1278, 272),
                name='GRAND_CANAL_WORKING_TIME',
            ),
            lang='cnocr',
            name='GRAND_CANAL_WORKING_TIME_OCR',
        )
        self.second_working_time_ocr = Ocr(
            Button(
                area=(1160, 343, 1278, 390), color=(),
                button=(1160, 343, 1278, 390),
                name='GRAND_CANAL_SECOND_WORKING_TIME',
            ),
            lang='cnocr', name='GRAND_CANAL_SECOND_WORKING_TIME_OCR',
        )
        # Read each title together with its own timer. The generic card frame
        # also surrounds unrelated jobs and cannot identify ship transport.
        self.transport_task_ocr = Ocr([
            Button(area=area, color=(), button=area, name=f'CANAL_TRANSPORT_{index}')
            for index, area in enumerate((
                (1180, 159, 1278, 192), (1180, 233, 1278, 261),
                (1180, 277, 1278, 310), (1180, 351, 1278, 379),
            ))
        ], lang='cnocr', name='GRAND_CANAL_TRANSPORT_CARDS')
        self.ship_working_time_ocr = Ocr(
            Button(area=(410, 575, 780, 635), color=(), button=(410, 575, 780, 635),
                   name='GRAND_CANAL_SHIP_WORKING_TIME'),
            lang='cnocr', name='GRAND_CANAL_SHIP_WORKING_TIME_OCR',
        )
        self.ship_repair_title_ocr = Ocr(
            Button(area=(450, 165, 825, 230), color=(), button=(450, 165, 825, 230),
                   name='GRAND_CANAL_SHIP_REPAIR_TITLE'),
            lang='cnocr', name='GRAND_CANAL_SHIP_REPAIR_TITLE_OCR',
        )
        self.ship_repair_time_ocr = Ocr(
            Button(area=(400, 360, 650, 410), color=(), button=(400, 360, 650, 410),
                   name='GRAND_CANAL_SHIP_REPAIR_TIME'),
            lang='cnocr', name='GRAND_CANAL_SHIP_REPAIR_TIME_OCR',
        )
        self.canal_resources_ocr = Digit(
            [GRAND_CANAL_STEPS_COUNT, GRAND_CANAL_SINAN_COUNT], lang='cnocr',
            name='GRAND_CANAL_RESOURCES_OCR',
        )
        self.compass_steps_ocr = Digit(
            GRAND_CANAL_COMPASS_STEPS_COUNT, lang='cnocr',
            name='GRAND_CANAL_COMPASS_STEPS_OCR',
        )

    def _key(self, field):
        return f'{self.TASK}.{self.GROUP}.{field}'

    def _get(self, field, default=None):
        return self.config.cross_get(self._key(field), default=default)

    def _set(self, field, value):
        self.config.modified[self._key(field)] = value

    def _set_schedule(self, next_run, status):
        next_run = next_run.replace(microsecond=0)
        self._set('NextRun', next_run)
        self._set('Status', status)
        self.config.update()
        claim_due = self._next_sinan_claim_due()
        if claim_due <= datetime.now() and getattr(self, '_sinan_claim_failed', False):
            claim_due = datetime.now().replace(microsecond=0) + self.RETRY
        self.config.task_delay(target=min(next_run, claim_due))
        logger.attr('GrandCanalNextRun', next_run)
        logger.attr('GrandCanalStatus', status)

    def _next_sinan_claim_due(self, now=None):
        now = now or datetime.now().replace(microsecond=0)
        raw = str(self._get('SinanClaimTime', '11:00'))
        try:
            hour, minute = map(int, raw.split(':'))
            if not (0 <= hour <= 23 and 0 <= minute <= 59):
                raise ValueError(raw)
        except (TypeError, ValueError):
            logger.warning(f'Invalid Sinan claim time {raw!r}; use 11:00')
            hour, minute = 11, 0
        due = now.replace(hour=hour, minute=minute, second=0)
        claimed = self._get('LastSinanClaimDate', '')
        if isinstance(claimed, datetime):
            claimed = claimed.date().isoformat()
        if claimed == now.date().isoformat():
            return due + timedelta(days=1)
        return due if due > now else now

    def _read_canal_resources(self):
        """Read both changing numbers from the visible map, never infer from a status board."""
        if not self._is_canal_page():
            logger.warning('Grand Canal resource read attempted off the map')
            self.save_abnormal_screenshot('grand_canal_resources_off_map')
            return None
        readings = []
        for attempt in range(2):
            if attempt:
                self.device.sleep(0.25)
                self.device.screenshot()
                # A voyage event can cover the counters between the reads.
                if not self._is_canal_page() or self._is_event_dialog():
                    return None
            steps, sinan = self.canal_resources_ocr.ocr(self.device.image)
            if not (isinstance(steps, int) and isinstance(sinan, int)
                    and 0 <= steps <= 9999 and 0 <= sinan <= 9999):
                logger.warning(f'Grand Canal resource OCR invalid: {steps}, {sinan}')
                return None
            readings.append((steps, sinan))
        if readings[0] != readings[1]:
            logger.warning(f'Grand Canal resource OCR disagreed: {readings}')
            return None
        logger.attr('GrandCanalResources', f'steps={steps}, sinan={sinan}')
        return readings[0]

    def _is_sinan_task_page(self):
        return self.appear(GRAND_CANAL_SINAN_TASK_CHECK,
                           offset=(5, 5), similarity=0.76)

    def _is_compass_panel(self):
        return self.appear(GRAND_CANAL_COMPASS_CHECK,
                           offset=(5, 5), similarity=0.76)

    def _wait_sinan_task_page(self, timeout=8):
        deadline = time.time() + timeout
        while time.time() < deadline:
            self.device.sleep(0.35)
            self.device.screenshot()
            if self._is_sinan_task_page():
                return True
        return False

    def _return_from_sinan_tasks(self):
        """Close task/reward panels and confirm the unobstructed canal map."""
        for _ in range(2):
            if self._wait_canal_page(timeout=2) is True:
                return True
            self.device.press_back()
        return self._wait_canal_page(timeout=8) is True

    def _claim_daily_sinan(self):
        """Claim once after the configured time; retry later on an uncertain UI."""
        now = datetime.now().replace(microsecond=0)
        self._sinan_claim_deferred = False
        if self._next_sinan_claim_due(now) > now:
            return True
        if not self._is_canal_page():
            return False
        self.device.click(GRAND_CANAL_TASK_BUTTON)
        if not self._wait_sinan_task_page():
            logger.warning('Grand Canal Sinan task page not confirmed')
            self.save_abnormal_screenshot('grand_canal_sinan_task_unconfirmed')
            self._return_from_sinan_tasks()
            return False
        done = self._sinan_claim_button_state() == 'done'
        if not done:
            if self._sinan_claim_button_state() != 'ready':
                logger.warning('Grand Canal claim button state unknown')
                self.save_abnormal_screenshot('grand_canal_sinan_claim_unknown')
                self._return_from_sinan_tasks()
                return False
            self.device.click(GRAND_CANAL_SINAN_CLAIM)
            reward_deadline = time.time() + 8
            while time.time() < reward_deadline:
                self.device.sleep(0.35)
                self.device.screenshot()
                if self.appear(GRAND_CANAL_SINAN_OVERFLOW_CHECK,
                               offset=(5, 5), similarity=0.80):
                    # Cancel the warning instead of accepting a lossy claim.
                    # Leave the claim date unset so it can be retried after
                    # navigation has consumed enough Sinan.
                    self._sinan_claim_deferred = True
                    logger.info('Grand Canal Sinan claim deferred: would overflow')
                    self.device.press_back()
                    self._return_from_sinan_tasks()
                    return False
                if self.appear(GRAND_CANAL_SINAN_REWARD,
                               offset=(5, 5), similarity=0.80):
                    break
            else:
                logger.warning('Grand Canal Sinan reward popup not confirmed')
                self.save_abnormal_screenshot('grand_canal_sinan_reward_unconfirmed')
                self._return_from_sinan_tasks()
                return False
            self.device.click(GRAND_CANAL_SINAN_REWARD)
            done_deadline = time.time() + 8
            while time.time() < done_deadline:
                self.device.sleep(0.35)
                self.device.screenshot()
                if (self._is_sinan_task_page()
                        and self._sinan_claim_button_state() == 'done'):
                    done = True
                    break
        if done:
            self._set('LastSinanClaimDate', now.date().isoformat())
            logger.info('Grand Canal daily Sinan claim checked')
        map_ready = self._return_from_sinan_tasks()
        return bool(done and map_ready)

    def _sinan_claim_button_state(self):
        from module.jiangnan.recognition.controls import state
        patch = self.device.image[593:661, 1002:1069]
        if patch.shape[:2] != (68, 67):
            return 'unknown'
        enabled = state(patch, square=True)
        return 'unknown' if enabled is None else ('ready' if enabled else 'done')

    def _compass_step_count(self):
        value = self.compass_steps_ocr.ocr(self.device.image)
        if isinstance(value, int) and 0 <= value <= 9999:
            return value
        logger.warning(f'Grand Canal compass step OCR invalid: {value!r}')
        return None

    def _wait_compass_step_gain(self, before, timeout=40):
        """The top counter advances only after the compass has finished."""
        deadline = time.time() + timeout
        last = None
        stable = 0
        while time.time() < deadline:
            self.device.sleep(0.5)
            self.device.screenshot()
            if not self.appear(GRAND_CANAL_COMPASS_CHECK,
                               offset=(5, 5), similarity=0.78):
                logger.warning('Grand Canal compass panel closed before step gain')
                return None
            current = self._compass_step_count()
            if current is None or not before < current <= before + 20:
                last, stable = None, 0
                continue
            stable = stable + 1 if current == last else 1
            last = current
            if stable >= 2:
                logger.attr('GrandCanalCompassSteps', f'{before} -> {current}')
                return current
        logger.warning(f'Grand Canal compass steps did not change within {timeout}s')
        return None

    def _close_compass_panel(self):
        if self.appear(GRAND_CANAL_COMPASS_CHECK,
                       offset=(5, 5), similarity=0.78):
            self.device.press_back()
        deadline = time.time() + 5
        while time.time() < deadline:
            self.device.sleep(0.3)
            self.device.screenshot()
            if (not self.appear(GRAND_CANAL_COMPASS_CHECK,
                                offset=(5, 5), similarity=0.78)
                    and self._is_canal_page()):
                return True
        logger.warning('Grand Canal compass panel did not return to map')
        return False

    def _open_compass_panel(self, timeout=3):
        """Allow the opening animation to settle before confirming the panel."""
        self.device.click(GRAND_CANAL_SINAN_BUTTON)
        deadline = time.monotonic() + timeout
        stable = 0
        grace_used = False
        while time.monotonic() < deadline:
            self.device.sleep(.2)
            started = time.monotonic()
            self.device.screenshot()
            elapsed = time.monotonic() - started
            if elapsed > .8 and not grace_used:
                deadline += min(elapsed, 2.)
                grace_used = True
            if self.handle_network_timeout_popup():
                return False
            visible = self.appear(
                GRAND_CANAL_COMPASS_CHECK, offset=(5, 5), similarity=.78,
            )
            stable = stable + 1 if visible else 0
            if stable >= 2:
                return True
        # Preserve the actual failed frame, before exit/back hides a delayed
        # panel. A failed open must never authorize a spin or clear history.
        self.save_abnormal_screenshot('grand_canal_compass_open_timeout')
        return False

    def _prepare_route_action(self):
        resources = self._read_canal_resources()
        if resources is None:
            return False, '[司南或通航步数识别失败][等待复查]'
        steps, sinan = resources
        threshold = max(0, int(self._get('MinNavigationSteps', 30)))
        reserve = max(0, int(self._get('SinanReserve', 30)))
        refill_target = 70
        if threshold and steps < threshold and steps < refill_target and sinan > reserve:
            # One spin at a time. Re-read the map after each spin so the
            # actual cost and added steps govern the next decision. The
            # threshold starts refilling; 70 steps stops it.
            for _ in range(24):
                if steps >= refill_target or sinan <= reserve:
                    break
                if not self._open_compass_panel():
                    logger.warning('Grand Canal compass panel not confirmed')
                    return False, '[司南面板识别失败][等待复查]'
                panel_steps = self._compass_step_count()
                if panel_steps != steps:
                    logger.warning(
                        f'Grand Canal step counts disagree: map={steps}, '
                        f'compass={panel_steps}'
                    )
                    self._close_compass_panel()
                    return False, '[司南面板步数识别失败][等待复查]'
                self.device.click(GRAND_CANAL_COMPASS_SPIN)
                gained_steps = self._wait_compass_step_gain(steps)
                if not self._close_compass_panel():
                    return False, '[司南面板未返回航道][等待复查]'
                if gained_steps is None:
                    return False, '[司南转动未完成][等待复查]'
                refreshed = self._read_canal_resources()
                if (refreshed is None or refreshed[1] >= sinan
                        or refreshed[0] < gained_steps):
                    logger.warning(f'Grand Canal spin not confirmed: {resources} -> {refreshed}')
                    return False, '[司南转动结果未确认][等待复查]'
                steps, sinan = refreshed
                # Repeated refills legitimately alternate these two buttons.
                # Retire their click history only after both counters prove
                # progress; unsuccessful spins must retain stuck protection.
                if hasattr(self.device, 'click_record_remove'):
                    self.device.click_record_remove(GRAND_CANAL_SINAN_BUTTON)
                    self.device.click_record_remove(GRAND_CANAL_COMPASS_SPIN)
        if steps <= 0:
            return False, '[通航步数不足][等待复查]'
        self._route_steps_before_action = steps
        return True, ''

    def _is_event_dialog(self, similarity=0.76):
        """Ordinary events and large orders use the same dispatch lifecycle."""
        return (self.appear(GRAND_CANAL_EVENT_CHECK, offset=(6, 6), similarity=similarity)
                or self.appear(GRAND_CANAL_BIG_ORDER_CHECK, offset=(6, 6), similarity=similarity))

    def _is_canal_page(self):
        return self.appear(
            GRAND_CANAL_PAGE_CHECK, offset=(6, 6), similarity=0.78
        )

    def _is_current_location_dialog(self):
        # 地点名称和说明会变化（例如“漕运码头”与“驶向该处”），
        # 但无事件提示的“知道了”按钮固定；不要拿可变正文做模板。
        return self.appear(
            GRAND_CANAL_CURRENT_LOCATION_OK,
            offset=(6, 6), similarity=0.80,
        )

    def _is_sailing_dialog(self):
        return self.appear(
            GRAND_CANAL_SAILING_DIALOG_CHECK,
            offset=(6, 6), similarity=0.78,
        )

    def _is_step_shortage(self):
        image = self.device.image
        if not isinstance(image, np.ndarray) or image.shape != (720, 1280, 3):
            return False
        # The dimmed map still matches the navigation controls. Require both
        # the acknowledgement button and the specific two-line message.
        from module.jiangnan.recognition.controls import state
        if state(image[480:538, 546:750]) is not True:
            return False
        from module.jiangnan.recognition.text import locate
        return locate(image, 'logistics/grand_canal/steps_shortage', (379, 294, 880, 396)) is not None

    def _departure_exceeds_steps(self, text):
        steps = getattr(self, '_route_steps_before_action', None)
        cost = re.fullmatch(r'[-−－]([1-9][0-9]?)出发', text)
        return steps is not None and cost is not None and int(cost[1]) > steps

    def _defer_step_shortage(self, *, preview=False):
        if preview:
            logger.info('Grand Canal departure costs more steps than available; cancel preview')
            self.device.press_back()
        else:
            self.device.screenshot()
            if not self._is_step_shortage():
                return None, '[通航步数不足提示已变化][等待复查]'
            self.device.click(Button(area=(545, 479, 750, 538), color=(),
                                     button=(620, 495, 677, 520), name='GRAND_CANAL_STEPS_OK'))
        if self._wait_canal_page(timeout=5) is not True:
            return None, '[通航步数不足未返回航道][等待复查]'
        # Preserve the route cursor and the configured Sinan reserve. Normal
        # route preflight handles refills when the next claim becomes available.
        now = datetime.now().replace(microsecond=0)
        due = self._next_sinan_claim_due(now)
        retry = now + timedelta(hours=1)
        if due > now:
            retry = min(retry, due)
        return retry, '[通航步数不足][等待复查]'

    def _is_resource_shortage(self):
        return self.appear(
            GRAND_CANAL_RESOURCE_SHORTAGE_CHECK,
            offset=(5, 5), similarity=0.78,
        )

    def _dismiss_resource_shortage(self):
        """Close the shortage notice without touching its paid refill button."""
        if not self._is_resource_shortage():
            return False
        logger.info('Grand Canal destination lacks resources; close without refill')
        self.device.press_back()
        deadline = time.time() + 4
        while time.time() < deadline:
            self.device.sleep(0.3)
            self.device.screenshot()
            if not self._is_resource_shortage():
                break
        else:
            logger.warning('Grand Canal resource shortage notice remained open')
            return False
        return self._wait_canal_page(timeout=5) is True

    def _dismiss_sailing_dialog(self):
        if not self._is_sailing_dialog():
            return False
        logger.info('Grand Canal is still sailing; acknowledge and retry later')
        self.device.click(GRAND_CANAL_SAILING_OK)
        self.device.sleep(0.4)
        self.device.screenshot()
        return not self._is_sailing_dialog()

    def _dismiss_current_location_dialog(self, timeout=4):
        """Close the dock's no-event notice before selecting a route node."""
        if not self._is_current_location_dialog():
            return False
        # Returning from a transport job can move the ship back to its home
        # dock. The old route fix must not veto a fresh map fix there.
        if getattr(self, '_last_ship_notice_title', '') in ('漕运码头', '漕運碼頭'):
            self._canal_position_may_change = True
            logger.info('Grand Canal home dock confirmed; reacquire position from live map')
        logger.info('Current Grand Canal location has no event; close notice')
        self.device.click(GRAND_CANAL_CURRENT_LOCATION_OK)
        deadline = time.time() + timeout
        while time.time() < deadline:
            self.device.sleep(0.25)
            self.device.screenshot()
            if not self._is_current_location_dialog() and self._is_canal_page():
                return True
        logger.warning('Grand Canal current-location notice did not close')
        return False

    def _open_dock_panel(self, timeout=10):
        """打开漕运码头；点击失配后重新搜索码头再试，绝不复用旧坐标。"""
        from module.jiangnan.recognition.foundation_trial import resolve
        target = None
        for attempt in range(1, 3):
            self.device.screenshot()
            if attempt == 1:
                target = resolve(self, logger)
            else:
                # Re-search once after a missed click and require the same
                # visual dock icon at the new camera position.
                if not self.is_in_main():
                    self.device.press_back()
                    self.device.sleep(0.5)
                    self.device.screenshot()
                if not self.search_building(
                    self.BUILDING,
                    result_validator=lambda value: self.BUILDING in str(value),
                    exact=False,
                    handle_interference=False,
                ):
                    logger.warning(
                        f'Unable to reposition Grand Canal dock: {attempt}/2'
                    )
                    target = None
                else:
                    self.device.screenshot()
                    target = resolve(self, logger)
            if target is None:
                break
            logger.info(f'Open Grand Canal dock attempt: {attempt}/2')
            self._click_searched_building(target)
            attempt_deadline = time.time() + min(float(timeout), 3.0)
            while time.time() < attempt_deadline:
                self.device.sleep(0.3)
                self.device.screenshot()
                if self.handle_network_timeout_popup():
                    return False
                if self.appear(
                    GRAND_CANAL_DOCK_PANEL_CHECK,
                    offset=(5, 5), similarity=0.80,
                ):
                    return True
                # If this icon opens a different modal, its identity is no
                # longer trustworthy in this frame. Stop without trying
                # nearby map coordinates.
                if time.time() - (attempt_deadline - min(float(timeout), 3.0)) >= 0.7 and not self.is_in_main():
                    logger.warning(
                        'Grand Canal dock icon opened another modal; '
                        'stop rather than click neighboring buildings'
                    )
                    self.save_abnormal_screenshot(
                        'grand_canal_dock_wrong_modal'
                    )
                    return False
        logger.warning('Grand Canal dock panel did not appear')
        try:
            self.device.image_save('jiangnan_grand_canal_dock_open_failed.png')
        except Exception as exc:
            logger.warning(f'Unable to save Grand Canal debug image: {exc}')
        return False

    def _enter_canal(self):
        if not self.switch_city(self.CITY):
            return False
        if not self.search_building(
            self.BUILDING,
            result_validator=lambda value: self.BUILDING in str(value),
            exact=False,
        ):
            return False
        if not self._open_dock_panel():
            return False
        self.device.click(GRAND_CANAL_ENTER_BUTTON)
        deadline = time.time() + 45
        reward_clicks = 0
        last_reward_click = 0
        while time.time() < deadline:
            self.device.sleep(0.5)
            self.device.screenshot()
            if self.handle_network_timeout_popup():
                return False
            # Entering the canal can immediately show a Sinan reward over
            # the map. It must be collected before map checks can succeed.
            if self.appear(GRAND_CANAL_SINAN_REWARD,
                           offset=(5, 5), similarity=0.80):
                if reward_clicks < 2 and time.time() - last_reward_click >= 2:
                    self.device.click(GRAND_CANAL_SINAN_REWARD)
                    reward_clicks += 1
                    last_reward_click = time.time()
                continue
            if self._is_canal_page():
                logger.info('Grand Canal map arrived')
                return True
        logger.warning('Grand Canal loading timeout')
        return False

    def _leave_canal(self):
        self.device.screenshot()
        if (getattr(self, 'is_grand_canal_assignee', lambda: False)()
                and not self.close_grand_canal_assignee()):
            return False
        if self._is_sailing_dialog():
            if not self._dismiss_sailing_dialog():
                return False
            self.device.screenshot()
        if self._is_current_location_dialog():
            if not self._dismiss_current_location_dialog():
                return False
            self.device.screenshot()
        elif self._is_event_dialog(similarity=0.76) or self.appear(
            GRAND_CANAL_MOVE_DIALOG_CHECK, offset=(6, 6), similarity=0.75,
        ):
            logger.info('Close Grand Canal route dialog before leaving')
            self.device.press_back()
            self.device.sleep(0.5)
            self.device.screenshot()
        if self.appear(
            GRAND_CANAL_EXIT_BUTTON, offset=(6, 6), similarity=0.75
        ):
            self.device.click(GRAND_CANAL_EXIT_BUTTON)
        else:
            logger.warning('Grand Canal exit button was not recognized')
            return False
        deadline = time.time() + 45
        exit_clicks = 1
        last_exit_click = time.time()
        while time.time() < deadline:
            self.device.sleep(0.4)
            self.device.screenshot()
            if self.handle_startup_popup():
                logger.info('Popup handled after leaving Grand Canal')
                continue
            if self.is_unobstructed_main():
                return True
            if self._is_current_location_dialog():
                if not self._dismiss_current_location_dialog():
                    return False
                continue
            if (exit_clicks < 4
                    and time.time() - last_exit_click >= 2
                    and self.appear(
                        GRAND_CANAL_EXIT_BUTTON,
                        offset=(6, 6), similarity=0.75,
                    )):
                exit_clicks += 1
                last_exit_click = time.time()
                logger.info(f'Retry Grand Canal exit: {exit_clicks}/4')
                self.device.click(GRAND_CANAL_EXIT_BUTTON)
        logger.warning('Unable to leave Grand Canal normally')
        return False

    def _center_ship_on_map(self):
        """Center the live ship without reopening its pending event."""
        self.device.screenshot()
        if not self.appear(
            GRAND_CANAL_LOCATE_BUTTON, offset=(6, 6), similarity=0.75
        ):
            logger.warning('Grand Canal locate button was not recognized')
            return False
        self.device.click(GRAND_CANAL_LOCATE_BUTTON)
        self.device.sleep(1.2)
        self.device.screenshot()
        # The game's locate action centers our ship. Its nameplate is not
        # needed to confirm the position and can be obscured by map terrain.
        return self._is_canal_page()

    def _is_canal_warehouse_full_notice(self):
        """Recognize the sentence independently of buttons during animation."""
        from module.jiangnan.recognition.text import locate
        return locate(self.device.image, 'logistics/grand_canal/warehouse_full_notice',
                      (375, 285, 555, 360)) is not None

    def _canal_warehouse_full_buttons(self):
        """Require the warehouse-full sentence as well as two modal actions."""
        if not self._is_canal_warehouse_full_notice():
            return None
        return self.find_discard_prompt_buttons()

    def _dismiss_canal_warehouse_full(self):
        """Click only a live, labelled discard action; never the ad action."""
        buttons = self._canal_warehouse_full_buttons()
        if buttons is None:
            return False
        # The ordinary modal has discard on the right, this reward modal
        # has discard on the left. Identify the text rather than the side.
        targets = [button for button in buttons if self._is_discard_action(button)]
        if len(targets) != 1:
            return False
        self.device.sleep(.3)
        self.device.screenshot()
        fresh = self._canal_warehouse_full_buttons()
        if fresh is None:
            return False
        targets = [button for button in fresh if self._is_discard_action(button)]
        if len(targets) != 1:
            return False
        logger.info('Grand Canal warehouse full; discard overflow without ads')
        self.device.click(targets[0])
        deadline = time.time() + 5
        absent = 0
        while time.time() < deadline:
            self.device.sleep(.25)
            self.device.screenshot()
            if self.handle_network_timeout_popup():
                return False
            absent = absent + 1 if not self._is_canal_warehouse_full_notice() else 0
            if absent >= 2 and (self._is_canal_page() or self._is_event_dialog()
                    or self._is_current_location_dialog() or self._canal_reward_layout()):
                logger.info('Grand Canal warehouse-full dialog closed; resume ship inspection')
                return True
        self.save_abnormal_screenshot('grand_canal_warehouse_full_unconfirmed')
        return False

    @staticmethod
    def _ship_complete_flag(image):
        """Only the centered ship's vertical 完成 pennant, never a nearby dock."""
        if getattr(image, 'shape', ()) != (720, 1280, 3):
            return None
        from module.jiangnan.recognition.icon_library import ui_icon
        from module.jiangnan.recognition.text import horizontal_line, read_lines

        # Keep the hammer and both upright characters in the ship's narrow ROI.
        scores = cv2.matchTemplate(image[238:277, 620:658], ui_icon('ship_hammer'),
                                   cv2.TM_CCOEFF_NORMED)
        _, score, _, (dx, dy) = cv2.minMaxLoc(scores)
        if score < .90:
            return None
        left, top = 620 + dx, 238 + dy
        line = horizontal_line(image[top+17:top+40, left:left+14], 2)
        if read_lines([line], {'完成'}, minimum=.94)[0][0]:
            x, y = left + 7, top + 20
            return Button(area=(), color=(), button=(x-3, y-5, x+3, y+5),
                          name='GRAND_CANAL_SHIP_COMPLETE')
        return None

    def _locate_and_click_ship(self):
        self._last_ship_dialog = None
        self._last_ship_notice_title = ''
        self._work_cards_before_ship = None
        if not self._center_ship_on_map():
            return False
        # The event modal dims/occludes the sidebar. An empty reading on that
        # modal is not evidence that the cards did not exist before the click.
        if (hasattr(self, 'working_time_ocr')
                and hasattr(self, 'second_working_time_ocr')):
            card_checks = ((1, GRAND_CANAL_TASK_CARD_CHECK),
                           (2, GRAND_CANAL_SECOND_TASK_CARD_CHECK))
            first_slots = {slot for slot, check in card_checks
                           if self.appear(check, offset=(5, 5), similarity=.80)}
            first = dict(self._read_task_card_durations())
            self.device.sleep(.25)
            self.device.screenshot()
            second_slots = {slot for slot, check in card_checks
                            if self.appear(check, offset=(5, 5), similarity=.80)}
            second = dict(self._read_task_card_durations())
            if (self._is_canal_page() and first.keys() == first_slots
                    and first_slots == second_slots and second.keys() == second_slots
                    and all(abs((first[key]-second[key]).total_seconds()) <= 10
                            for key in first)):
                self._work_cards_before_ship = second
        centered_map = self.device.image.copy()
        # “定位”保证漕船落在屏幕正中；这里只使用这个游戏提供的定位
        # 约束，不依赖船在大地图中的绝对坐标。
        cx, cy = self.SHIP_CENTER
        # The waterline can miss a pending reward even with the ship centered.
        # Aim inside the sail, above the map's (640, 360) navigation origin.
        detect_flag = getattr(self, '_ship_complete_flag', lambda image: None)
        flag = detect_flag(centered_map)
        if flag:
            self.device.sleep(.2)
            self.device.screenshot()
            flag = detect_flag(self.device.image)
            if not flag or not self._is_canal_page():
                return False
        self.device.click(flag or Button(
            area=(), color=(), button=(cx - 5, cy - 46, cx + 5, cy - 38),
            name='GRAND_CANAL_CENTERED_SHIP',
        ))
        deadline = time.time() + 5
        warehouse_cleared = False
        retry_ship_at = deadline - 3 if flag else None
        while time.time() < deadline:
            self.device.sleep(0.25)
            self.device.screenshot()
            if self.handle_network_timeout_popup():
                return False
            if (getattr(self, '_canal_warehouse_full_buttons', lambda: None)()
                    is not None):
                if warehouse_cleared or not self._dismiss_canal_warehouse_full():
                    return False
                warehouse_cleared = True
                deadline = time.time() + 5
                # Discarding a reward may return directly to the map. Inspect
                # the centered ship once more, without recording route credit.
                if not self._canal_reward_layout() and self._is_canal_page():
                    self.device.click(Button(area=(), color=(),
                        button=(cx - 8, cy - 8, cx + 8, cy + 8),
                        name='GRAND_CANAL_SHIP_AFTER_OVERFLOW'))
                continue
            if self._is_sailing_dialog():
                self._last_ship_dialog = 'sailing'
                return True
            if hasattr(self, '_read_ship_repair_duration'):
                self._read_ship_repair_duration()
                if getattr(self, '_last_ship_dialog', None) == 'repair':
                    return True
            if self._is_current_location_dialog():
                self._last_ship_dialog = 'current'
                return True
            if self._canal_reward_layout():
                self._last_ship_dialog = 'reward'
                return True
            if self._is_event_dialog(similarity=0.76):
                self._last_ship_dialog = 'event'
                return True
            if self.appear(GRAND_CANAL_MOVE_DIALOG_CHECK, offset=(6, 6), similarity=.75):
                # The centered ship can open a dock's departure prompt even
                # though the route has not selected a destination yet.
                logger.info('Close the dock departure prompt opened by the centered ship')
                self.device.press_back()
                if self._wait_canal_page(timeout=4) is not True:
                    return False
                if flag and detect_flag(self.device.image):
                    self.save_abnormal_screenshot('grand_canal_completion_unconfirmed')
                    return False
                if self._last_ship_notice_title in ('漕运码头', '漕運碼頭'):
                    self._canal_position_may_change = True
                self._last_ship_dialog = 'map'
                return True
            if (retry_ship_at is not None and time.time() >= retry_ship_at
                    and self._is_canal_page() and detect_flag(self.device.image)
                    and self._map_view_unchanged(centered_map, self.device.image)):
                # Some completion flags pass the click through. The upper sail
                # is a second hit target on the same stationary ship.
                retry_ship_at = None
                self.device.click(Button(area=(), color=(),
                    button=(cx-1, cy-42, cx+1, cy-40),
                    name='GRAND_CANAL_COMPLETED_SHIP_SAIL'))
        # A completion marker overrides the empty-map heuristic. A failed
        # reward click must never send us on to the next blue destination.
        if flag or detect_flag(self.device.image):
            self.save_abnormal_screenshot('grand_canal_completion_unconfirmed')
            return False
        # Some ordinary river nodes have no ship popup. A confirmed,
        # unchanged map with visible route nodes can use normal destination
        # selection; an unrecognized modal must still stop this operation.
        if (self._is_canal_page()
                and self._map_view_unchanged(centered_map, self.device.image)
                and self._detect_blue_destinations()):
            self._last_ship_dialog = 'map'
            logger.info('Grand Canal ship has no popup on the unchanged map; select a route destination')
            return True
        logger.warning(
            'Grand Canal ship click did not open a recognized location, '
            'reward, or event dialog; do not select a destination through it'
        )
        self.save_abnormal_screenshot('grand_canal_ship_dialog_missing')
        return False

    @staticmethod
    def _find_red_action_button(image):
        """动态定位普通出发、事件出发、运输货物或收下按钮。"""
        from module.jiangnan.recognition.controls import action
        hits = action(image, (330, 420, 950, 705), (
            (204, 58), (230, 46), (257, 45), (345, 71), (290, 65),
            (285, 69), (205, 62), (165, 48), (240, 54), (290, 80)))
        if not hits:
            return None
        x1, y1, x2, y2 = min(hits, key=lambda v: abs(v[0]+v[2]-1280))
        return Button(
            area=(), color=(),
            button=(
                x1 + 10, y1 + 6, x2 - 10, y2 - 6,
            ),
            name='GRAND_CANAL_ACTION_DYNAMIC',
        )

    def _read_action_text(self, button):
        reader = Ocr(
            Button(
                area=button.button, color=(), button=button.button,
                name='GRAND_CANAL_ACTION_TEXT',
            ),
            lang='cnocr',
            name='GRAND_CANAL_ACTION_TEXT_OCR',
        )
        return str(reader.ocr(self.device.image)).replace(' ', '')

    def _departure_click_button(self, action):
        """Click the visible departure label, clear of the left cost/icon."""
        area = getattr(action, 'button', None)
        if not isinstance(area, tuple) or len(area) != 4:
            return action
        x1, y1, x2, y2 = area
        # This helper is used only after OCR has confirmed "出发". The label
        # is on the right half of the dynamically detected red action button.
        # Use its actual ivory glyph bounds, not a fixed screen coordinate.
        cx, cy = round(x1 + (x2-x1)*.70), (y1+y2)//2
        box = (max(x1, cx-3), max(y1, cy-3), min(x2, cx+3), min(y2, cy+3))
        logger.attr('GrandCanalDepartureTextTarget', box)
        return Button(area=area, color=(), button=box, name='GRAND_CANAL_DEPARTURE_TEXT')

    def _parse_working_duration(self, raw):
        # An orphan unit such as "飞分22秒" must not silently become 22 seconds.
        unmatched = re.sub(r'\d+\D{0,2}(?:小时|分钟|分|秒)', '', str(raw))
        if re.search(r'小时|分钟|分|秒', unmatched):
            return None
        return self.parse_duration(raw)

    def _read_ship_repair_duration(self):
        """The grounded-ship modal has its own title and countdown layout."""
        self._ship_repair_notice = False
        title = str(self.ship_repair_title_ocr.ocr(self.device.image)).replace(' ', '')
        self._last_ship_notice_title = title
        if '触礁' not in title:
            return None
        self._last_ship_dialog = 'repair'
        self._ship_repair_notice = True
        self._ship_working_notice = True
        raw = str(self.ship_repair_time_ocr.ocr(self.device.image))
        duration = self._parse_working_duration(raw)
        logger.attr('GrandCanalShipRepairTime', f'{raw!r} -> {duration}')
        return duration

    def _read_ship_working_duration(self):
        if hasattr(self, '_read_ship_repair_duration'):
            duration = self._read_ship_repair_duration()
            if getattr(self, '_ship_repair_notice', False):
                return duration
        if not self._is_event_dialog(similarity=0.76):
            return None
        raw = str(self.ship_working_time_ocr.ocr(self.device.image))
        if not re.search(r'还剩|剩余|正在', raw):
            return None
        self._ship_working_notice = True
        duration = self._parse_working_duration(raw)
        logger.attr('GrandCanalShipWorkingTime', f'{raw!r} -> {duration}')
        return duration

    def _read_transport_task_cards(self):
        """Return named transport cards only; a large-order timer is unrelated."""
        values = self.transport_task_ocr.ocr(self.device.image)
        if not isinstance(values, (tuple, list)) or len(values) != 4:
            return {}
        cards = {}
        for slot, title, raw in ((1, values[0], values[1]),
                                 (2, values[2], values[3])):
            title = re.sub(r'\s+', '', str(title))
            if title not in ('转运货物', '轉運貨物', '运输货物', '運輸貨物'):
                continue
            raw = str(raw).replace('小時', '小时').replace('分鐘', '分钟')
            if (not re.search(r'小时|分钟|分|秒', raw)
                    or re.search(r'完成|收获|领取|領取', raw)):
                continue
            duration = self._parse_working_duration(raw)
            if duration is not None and duration <= timedelta(0):
                continue
            cards[slot] = (title, duration)
        return cards

    def _confirm_transport_task(self):
        """Recover visible work without turning a sidebar OCR into hours of delay."""
        self._transport_task_confirmed = False
        if not self._is_canal_page():
            return None
        first = self._read_transport_task_cards()
        if not first:
            return None
        self.device.sleep(.3)
        self.device.screenshot()
        if self.handle_network_timeout_popup() or not self._is_canal_page():
            return None
        second = self._read_transport_task_cards()
        stable = [(first[slot][1], value[1]) for slot, value in second.items()
                  if slot in first and first[slot][0] == value[0]]
        if not stable:
            return None
        # A readable title on two map frames proves an active task even when
        # its timer is clipped. Keep that uncertainty distinct from an idle ship.
        self._transport_task_confirmed = True
        self._ship_working_notice = True
        durations = [b for a, b in stable if a is not None and b is not None
                     and abs((a - b).total_seconds()) <= 15]
        if not durations:
            logger.info('Grand Canal transport card confirmed; timer uncertain, recheck shortly')
            return None
        duration = min(min(durations) + timedelta(seconds=3), self.RETRY)
        logger.info(f'Grand Canal transport card confirmed; bounded recheck in {duration}')
        return duration

    def _read_working_duration(self, open_ship=False):
        self._ship_working_notice = False
        self.device.screenshot()
        duration = self._read_ship_working_duration()
        if duration is not None or self._ship_working_notice:
            return duration
        if hasattr(self, 'transport_task_ocr'):
            duration = self._confirm_transport_task()
            if getattr(self, '_transport_task_confirmed', False):
                return duration
        if not open_ship and not self.appear(
            GRAND_CANAL_WORKING_CHECK, offset=(5, 5), similarity=0.72
        ):
            return None
        # Open our own ship's large countdown rather than trusting the small
        # task card, whose leading minute/hour digits may be clipped by OCR.
        if self._locate_and_click_ship():
            if getattr(self, '_last_ship_dialog', None) == 'map':
                return None
            duration = self._read_ship_working_duration()
            if duration is not None or self._ship_working_notice:
                return duration
            self.device.press_back()
            self.device.sleep(0.3)
            self.device.screenshot()
        else:
            return None
        if open_ship:
            # No own-ship countdown was confirmed. The sidebar may describe
            # another event or a timed facility, so it cannot supply this time.
            return None
        raw = str(self.working_time_ocr.ocr(self.device.image))
        duration = self._parse_working_duration(raw)
        logger.attr('GrandCanalWorkingTime', f'{raw!r} -> {duration}')
        return duration

    def _read_task_card_durations(self):
        """读取右侧任务卡；只用于比较事件前后新增的卡片。"""
        visible_cards = []
        areas = []
        for slot, card, reader in (
            (1, GRAND_CANAL_TASK_CARD_CHECK, self.working_time_ocr),
            (2, GRAND_CANAL_SECOND_TASK_CARD_CHECK,
             self.second_working_time_ocr),
        ):
            if self.appear(card, offset=(5, 5), similarity=0.80):
                visible_cards.append((slot, card))
                areas.extend(reader.buttons)
        if not areas:
            return []
        texts = Ocr(areas, lang='cnocr', name='GRAND_CANAL_TASK_CARD_DURATIONS').ocr(self.device.image)
        if not isinstance(texts, list):
            texts = [texts]
        durations = []
        for (slot, card), raw in zip(visible_cards, texts):
            duration = self._parse_working_duration(raw)
            logger.attr(
                'GrandCanalWorkingTime', f'{card.name}: {raw!r} -> {duration}'
            )
            if duration:
                durations.append((slot, duration))
        return durations

    def _detect_blue_destinations(self, full=False):
        """提取航道圆点；角度从正北开始顺时针计算。"""
        image = self.device.image
        from module.jiangnan.recognition.canal_markers import destinations
        cx0, cy0 = self.SHIP_CENTER
        points = []
        for cx, cy in destinations(image):
            distance_from_ship = math.hypot(cx - cx0, cy - cy0)
            angle = (
                math.degrees(math.atan2(cx - cx0, -(cy - cy0))) + 360
            ) % 360
            points.append((angle, distance_from_ship, cx, cy))

        # 合并同一航点的相邻峰值。
        deduplicated = []
        for item in sorted(points, key=lambda value: (value[1], value[0])):
            if any(
                math.hypot(item[2] - old[2], item[3] - old[3]) < 24
                for old in deduplicated
            ):
                continue
            deduplicated.append(item)
        if full:
            return deduplicated
        # 虚线可能被建筑遮挡，不能要求像素连通。船居中后，同一
        # 屏幕方向的圆点视作同一航道，按距离只保留近点，再对各
        # 航道顺时针排序，避免直接越过相邻站点。
        nearby = []
        for item in deduplicated:
            if any(
                abs((item[0] - old[0] + 180) % 360 - 180) < 32
                and item[1] >= old[1] * 1.35
                for old in nearby
            ):
                continue
            nearby.append(item)
        logger.attr(
            'GrandCanalBlueDestinations',
            [
                f'({round(x)},{round(y)})@{angle:.1f}°'
                for angle, _, x, y in nearby
            ],
        )
        return nearby

    @staticmethod
    def _destination_clickable(x, y):
        """Keep circles clear of screen edges and the actual map controls."""
        # The tap is randomized within a two-pixel radius of the center.
        margin = 2
        return (100 + margin <= x <= 1180 - margin and 85 + margin <= y <= 680 - margin
                and not (x + margin >= 1040 and y - margin <= 180)
                and not (x + margin >= 900 and y + margin >= 565)
                and not (x - margin <= 205 and y + margin >= 560))

    def _click_first_destination(self, excluded=()):
        # A previous target must never be credited to a later screen click.
        self._last_destination_node = None
        self._map_position_unconfirmed = False
        self.device.screenshot()
        # 船上的当前地点提示有时比点击动画晚一帧出现。选蓝点前
        # 再复核一次，避免隔着模态弹窗点到地图并空等目的地弹窗。
        if self._is_current_location_dialog():
            if not self._dismiss_current_location_dialog():
                return False
            self.device.screenshot()
        points = [
            point for point in self._detect_blue_destinations()
            if self._destination_clickable(point[2], point[3])
            if not any(math.hypot(point[2] - x, point[3] - y) < 30
                       for x, y in excluded)
        ]
        if not points and not getattr(self, '_map_routing_active', False):
            logger.warning('No clickable Grand Canal blue destination found')
            return False
        if getattr(self, '_map_routing_active', False):
            if self._click_map_destination(points, excluded):
                return True
            if str(self._get('CustomRoute', '') or '').strip():
                logger.warning('Grand Canal custom route unavailable; do not choose another route')
                return False
            logger.info('Grand Canal map is inconclusive; use visible blue destinations')
        if not points:
            return False
        # 航点相对居中的船分布在固定方向。记录上次所走的八方向，
        # 排除其反方向；不同距离的同向航点都属于回头路。只有该
        # 方向之外无点可走时才允许折返，其他点仍按屏幕顺时针排序。
        heading = getattr(self, '_route_heading', None)
        if heading is not None:
            reverse_sector = (int((heading + 22.5) // 45) + 4) % 8
            forward = [
                point for point in points
                if int((point[0] + 22.5) // 45) % 8 != reverse_sector
            ]
            if not forward:
                logger.info(
                    f'Grand Canal has no other destination; allow '
                    f'backtracking in direction {reverse_sector}'
                )
            elif len(forward) != len(points):
                logger.info(
                    f'Skip {len(points) - len(forward)} Grand Canal '
                    f'backtracking destination(s) in direction '
                    f'{reverse_sector}'
                )
                points = forward
        points.sort(key=lambda point: (point[0], point[1]))
        angle, distance, cx, cy = points[0]
        self._last_destination_center = (cx, cy)
        self._last_destination_angle = angle
        logger.info(
            f'Click clockwise Grand Canal destination: '
            f'({cx:.0f}, {cy:.0f}), distance={distance:.0f}, '
            f'angle={angle:.1f}°'
        )
        self.device.click(Button(
            area=(), color=(),
            button=(round(cx) - 2, round(cy) - 2, round(cx) + 2, round(cy) + 2),
            name='GRAND_CANAL_BLUE_DESTINATION',
        ))
        return True

    @staticmethod
    def _measure_route_pan(before, after):
        """Measure map translation from agreeing terrain patches, not touch travel."""
        from module.jiangnan.recognition.vision import map_template_peaks

        if before is None or after is None or before.shape != after.shape:
            return None
        old = cv2.cvtColor(before, cv2.COLOR_RGB2GRAY)
        new = cv2.cvtColor(after, cv2.COLOR_RGB2GRAY)
        search = new[85:565, 100:1100]
        patches = []
        for y in (105, 190, 275, 360, 445):
            for x in (150, 330, 510, 750, 930):
                # Exclude our ship and its animated nameplate.
                if x == 510 and y in (190, 275, 360):
                    continue
                patch = old[y:y+60, x:x+80]
                if patch.std() < 10 or cv2.countNonZero(cv2.Canny(patch, 60, 130)) < 80:
                    continue
                patches.append((x, y, patch))
        peaks = map_template_peaks(search, (patch for _, _, patch in patches))
        matches = [(100+left-x, 85+top-y, x, y, score)
                   for (x, y, _), (score, (left, top)) in zip(patches, peaks) if score >= .88]
        if len(matches) < 3:
            inliers = []
        else:
            inliers = max((
                [other for other in matches if math.hypot(
                    other[0]-candidate[0], other[1]-candidate[1]) <= 6]
                for candidate in matches
            ), key=len)
        # Repeated roof/water textures must not establish the translation alone.
        if (len(inliers) < 3 or len(inliers) <= len(matches)/2
                or len({item[2] for item in inliers}) < 2
                or len({item[3] for item in inliers}) < 2):
            # A large vertical pan can clip every full 60px terrain patch.
            # Local features still register the remaining coastline fragments.
            mask = np.zeros(old.shape, np.uint8)
            mask[85:565, 100:1100] = 255
            sift = cv2.SIFT_create(nfeatures=3000)
            old_keys, old_desc = sift.detectAndCompute(old, mask)
            new_keys, new_desc = sift.detectAndCompute(new, mask)
            if old_desc is None or new_desc is None or len(new_desc) < 2:
                return None
            good = [pair[0] for pair in cv2.BFMatcher().knnMatch(old_desc, new_desc, k=2)
                    if len(pair) == 2 and pair[0].distance < .68*pair[1].distance]
            if len(good) < 8:
                return None
            source = np.float32([old_keys[m.queryIdx].pt for m in good])
            destination = np.float32([new_keys[m.trainIdx].pt for m in good])
            matrix, selected = cv2.estimateAffinePartial2D(
                source, destination, method=cv2.RANSAC, ransacReprojThreshold=3)
            if matrix is None or selected is None:
                return None
            valid = selected.ravel().astype(bool)
            if (np.count_nonzero(valid) < 8 or valid.mean() < .30
                    or not .99 <= matrix[0, 0] <= 1.01 or abs(matrix[0, 1]) > .01
                    or np.ptp(source[valid, 0]) < 60 or np.ptp(source[valid, 1]) < 30):
                return None
            delta = np.median(destination[valid]-source[valid], axis=0)
            logger.attr('GrandCanalPanFeatures', f'shift={delta.tolist()}, inliers={valid.sum()}/{len(good)}')
            return tuple(float(value) for value in delta)
        shift = tuple(float(np.median([item[axis] for item in inliers])) for axis in (0, 1))
        logger.attr('GrandCanalPanMeasured', f'shift={shift}, terrain={len(inliers)}/{len(matches)}')
        return shift

    def _reveal_blocked_route_destination(self, current, route, index, occupied, mapped=()):
        """Reveal a route point outside the map touch area or behind controls."""
        cycle = route[:-1]
        target = None
        skipped = []
        for offset in range(1, len(cycle)):
            node = cycle[(index + offset) % len(cycle)]
            if node in occupied:
                skipped.append(node)
                continue
            target = node
            break
        if target is None:
            return False
        map_points, _, work_points = load_topology()
        ox, oy = map_points[current]
        tx, ty = map_points[target]
        predicted = (640 + tx - ox, 360 - ty + oy)
        # Use the same measured center as the click filter. At P38 the P42
        # circle is at y=84.65 while the topology predicts y=85.10.
        predicted = next((point for point, node in mapped if node == target), predicted)
        # This recovery is only for a point outside the safe map touch area.
        # A missing in-view point still needs its original retry path.
        if self._destination_clickable(*predicted):
            return False
        # Move only far enough to reveal the target, avoiding an unnecessary
        # diagonal pan that throws most existing terrain/blue anchors offscreen.
        dx = int(max(-220, min(220, max(250, min(1000, predicted[0])) - predicted[0])))
        dy = int(max(-220, min(220, max(180, min(430, predicted[1])) - predicted[1])))
        if abs(dx) + abs(dy) < 40:
            return False
        before = self.device.image.copy()
        before_points = [(p[2], p[3]) for p in self._detect_blue_destinations(full=True)]
        clicked = False
        try:
            logger.info(f'Reveal Grand Canal offscreen route target: {target}; occupied={skipped}')
            # Keep the whole gesture inside the map and start away from our ship.
            # MaaTouch swipe ignores duration and can fling the map; a linear drag
            # followed by a hold brakes the camera before releasing the finger.
            # The centered ship and its "我的漕船" bubble consume drags in
            # the middle column. Keep the entire gesture in a side corridor,
            # including horizontal pans, outside the fixed UI and ship label.
            corridor_x = 380 if dx >= 0 else 900
            start = (int(corridor_x-dx/2), int(340-dy/2))
            end = (start[0]+dx, start[1]+dy)
            logger.attr('GrandCanalPanRequested',
                        f'target={target}, predicted={predicted}, shift=({dx}, {dy}), '
                        f'gesture={start}->{end}')
            self.save_abnormal_screenshot('grand_canal_pan_before')
            self.jiangnan_drag(start, end, swipe_duration=.45, hold_duration=.4,
                               swipe_min_distance=0, name='GRAND_CANAL_REVEAL_ROUTE')
            self.device.sleep(.4)
            self.device.screenshot()
            self.save_abnormal_screenshot('grand_canal_pan_after')
            if not self._is_canal_page() or self.is_network_timeout_popup():
                logger.warning('Grand Canal pan interrupted by another page or network popup')
                return False
            blue_points = [(p[2], p[3]) for p in self._detect_blue_destinations(full=True)]
            logger.attr('GrandCanalPanBluePoints', blue_points)
            blue_shift = blue_point_translation(before_points, blue_points)
            shift = self._measure_route_pan(before, self.device.image)
            if blue_shift is not None:
                if shift is not None and math.hypot(shift[0]-blue_shift[0], shift[1]-blue_shift[1]) > 6:
                    logger.warning(f'Grand Canal pan blue/terrain disagreement: {blue_shift}, {shift}')
                    return False
                shift = blue_shift
            if shift is None:
                logger.warning('Grand Canal pan has no confirmed terrain or blue-point translation')
                return False
            # A correct displacement on one frame can still be camera inertia.
            # Click only once a second fresh frame confirms the same translation.
            self.device.sleep(.2)
            self.device.screenshot()
            if not self._is_canal_page() or self.is_network_timeout_popup():
                return False
            blue_points = [(p[2], p[3]) for p in self._detect_blue_destinations(full=True)]
            settled_shift = blue_point_translation(before_points, blue_points)
            if settled_shift is None:
                settled_shift = self._measure_route_pan(before, self.device.image)
            if settled_shift is None or math.hypot(
                    settled_shift[0]-shift[0], settled_shift[1]-shift[1]) > 3:
                logger.warning(f'Grand Canal pan is still moving: first={shift}, second={settled_shift}')
                self.save_abnormal_screenshot('grand_canal_pan_unsettled')
                return False
            shift = settled_shift
            actual_dx, actual_dy = shift
            if math.hypot(actual_dx, actual_dy) < 20:
                logger.warning('Grand Canal reveal gesture did not move the map')
                return False
            # The touch direction/distance is only a request. Actual blue
            # circles and the measured map position decide whether to click.
            observed = [(x-actual_dx, y-actual_dy) for x, y in blue_points]
            mapped = map_visible_destinations(current, observed)
            occupied = occupied_route_nodes(current, self.device.image, screen_offset=shift)
            logger.attr('GrandCanalPanOccupied', sorted(occupied))
            clickable = {node for (x, y), node in mapped
                         if self._destination_clickable(x+actual_dx, y+actual_dy)}
            node, target_index, _ = custom_route_destination(
                route, index, clickable, occupied,
                dock_nodes=work_points,
            )
            if node is None:
                logger.warning(f'Grand Canal pan target not revealed: expected={target}, '
                               f'mapped={mapped}, actual={shift}')
                return False
            virtual_x, virtual_y = next(point for point, mapped_node in mapped
                                        if mapped_node == node)
            cx, cy = virtual_x + actual_dx, virtual_y + actual_dy
            if not self._destination_clickable(cx, cy):
                return False
            self._last_destination_center = (cx, cy)
            self._last_destination_angle = (
                math.degrees(math.atan2(virtual_x - 640, -(virtual_y - 360))) + 360
            ) % 360
            self._last_destination_node = node
            self._last_custom_route_move = (route, index, target_index)
            self.device.click(Button(
                area=(), color=(), button=(round(cx)-2, round(cy)-2, round(cx)+2, round(cy)+2),
                name='GRAND_CANAL_REVEALED_DESTINATION',
            ))
            clicked = True
            return True
        finally:
            if not clicked:
                # Later routing assumes a centered ship, even after failure.
                self._center_ship_on_map()

    def _click_map_destination(self, points, excluded):
        """Locate the ship from visible blue points, then follow the map graph."""
        self._last_custom_route_move = None
        self._last_approach_move = None
        self._map_position_unconfirmed = False
        observed = [
            (point[2], point[3])
            for point in self._detect_blue_destinations(full=True)
        ]
        previous_fix = str(self._get('LastPoint', '') or '').strip().upper()
        point_source = str(self._get('LastPointSource', 'unknown') or 'unknown')
        hint = (
            previous_fix if len(observed) >= 2
            or point_source in ('detected', 'computed') else None
        )
        may_change = getattr(self, '_canal_position_may_change', False)
        trusted_previous = point_source in ('detected', 'computed') and not may_change
        match = locate_ship(observed, previous=hint, trusted_previous=trusted_previous)
        if match is None and (may_change or (not hint and len(observed) == 1)):
            match = locate_ship(observed, previous=hint, terrain_frame=getattr(self.device, 'image', None))
            if match is not None:
                logger.info(f'Grand Canal home dock confirmed against map terrain: {match[0]}')
        elif (match is None and trusted_previous and observed
              and getattr(self.device, 'image', None) is not None):
            match = locate_ship(observed, previous=hint, trusted_previous=True, terrain_frame=self.device.image)
            if match is not None:
                logger.info(f'Grand Canal position reacquired against map terrain: {hint} -> {match[0]}')
        if match is None:
            self._map_position_unconfirmed = True
            self._unconfirmed_map_points = sorted((round(x), round(y)) for x, y in observed)
            logger.warning(
                f'Grand Canal map position is ambiguous; hint={hint}, '
                f'source={point_source}, blue_points={observed}; wait for a clearer view'
            )
            if hasattr(self, 'save_abnormal_screenshot'):
                self.save_abnormal_screenshot('grand_canal_position_unconfirmed')
            return False
        current, mapped = match
        self._canal_position_may_change = False
        logger.attr('GrandCanalFullScreenPositionMatch',
                    f'center={self.SHIP_CENTER}->{current}, blue_points={observed}, matches={mapped}')
        map_points, neighbors, work_points = load_topology()
        now = datetime.now().replace(microsecond=0)
        try:
            saved = json.loads(self._get('RecentDocks', '[]') or '[]')
            recent = [
                (node, datetime.fromisoformat(when))
                for node, when in saved
                if node in work_points
            ]
        except (TypeError, ValueError):
            recent = []
        recent = [(node, when) for node, when in recent
                  if now - timedelta(minutes=30) < when <= now]
        prior = previous_fix if previous_fix in map_points else None
        if current != prior or point_source != 'detected':
            if current == prior and point_source == 'computed':
                previous = str(self._get('PreviousPoint', '') or '')
            else:
                previous = (
                    prior if point_source == 'detected'
                    and prior in neighbors[current] else ''
                )
            self._set('PreviousPoint', previous)
            self._set('LastPoint', current)
            self._set('LastPointSource', 'detected')
            if current in work_points and (current != prior or point_source != 'detected'):
                recent = [(node, when) for node, when in recent if node != current]
                recent.append((current, now))
        self._set('RecentDocks', json.dumps(
            [(node, when.isoformat()) for node, when in recent],
            ensure_ascii=False,
        ))
        self.config.update()
        logger.attr('GrandCanalMapPosition', current)
        try:
            custom = parse_custom_route(self._get('CustomRoute', ''))
        except ValueError as exc:
            logger.warning(f'Invalid Grand Canal custom route: {exc}')
            return False
        route_index = None
        if custom:
            route_index, progress = custom_route_position(
                custom, current, str(self._get('PreviousPoint', '') or ''),
                self._get('RouteProgress', ''),
            )
            if route_index is not None:
                self._set('RouteProgress', progress)
                self.config.update()
                logger.attr('GrandCanalRouteIndex', route_index)
        available = [
            node for (x, y), node in mapped
            if self._destination_clickable(x, y)
            if any(math.hypot(x - point[2], y - point[3]) < 24
                   for point in points)
            if not any(math.hypot(x - ex, y - ey) < 30 for ex, ey in excluded)
        ]
        target_index = None
        if custom:
            # Near-point angular pruning must not hide a farther route node.
            mapped = map_visible_destinations(current, observed)
            available = [node for (x, y), node in mapped
                         if self._destination_clickable(x, y)
                         if not any(math.hypot(x-ex, y-ey) < 30 for ex, ey in excluded)]
            occupied = occupied_route_nodes(current, getattr(self.device, 'image', None))
            # Topology includes virtual branch intersections (e.g. P185)
            # with no clickable circle. Confirm their geometry from at least
            # two visible adjacent endpoints, then sail through to the next
            # route point. A dock is never treated as a virtual intersection.
            visible_nodes = set(available)
            detected_nodes = {node for _, node in mapped}
            transit = {node for node in neighbors[current]
                       if node not in work_points and len(neighbors[node]) >= 3
                       and node not in detected_nodes and node not in occupied
                       and len(neighbors[node] & (visible_nodes | {current})) >= 2}
            if route_index is not None:
                next_node, target_index, skipped = custom_route_destination(
                    custom, route_index, visible_nodes, occupied, transit, work_points,
                )
            else:
                approach = route_approach_path(current, custom, set(available) - occupied)
                next_node, approach_index, skipped = custom_route_destination(
                    approach + (current,), 0, visible_nodes, occupied, transit, work_points,
                ) if len(approach) > 1 else (None, None, [])
                if next_node:
                    self._last_approach_move = approach[:approach_index+1]
                    logger.info(
                        f'Grand Canal approach configured route: {current} -> {next_node}; '
                        f'nearest route point={approach[-1]}, distance={len(approach)-1}'
                    )
            if skipped:
                logger.info(f'Grand Canal pass intermediate nodes: {skipped}; '
                            f'occupied={sorted(occupied)}, junctions={sorted(transit)}; target={next_node}')
            # Full-screen points are position evidence, not necessarily safe
            # touch targets. Let the existing measured pan reveal edge nodes.
            points = [(0, 0, x, y) for (x, y), _ in mapped
                      if self._destination_clickable(x, y)]
        else:
            next_node = choose_next(
                current, available, recent_docks=[node for node, _ in recent],
                previous=str(self._get('PreviousPoint', '') or ''),
                custom_route=custom,
                route_index=route_index,
            )
        if next_node is None:
            if (custom and route_index is not None and not excluded
                    and hasattr(self, '_reveal_blocked_route_destination')
                    and self._reveal_blocked_route_destination(
                        current, custom, route_index, occupied, mapped=mapped)):
                return True
            logger.warning(f'No mapped Grand Canal destination from {current}')
            if custom:
                expected = (custom[(route_index + 1) % (len(custom) - 1)]
                            if route_index is not None else None)
                logger.warning(
                    f'Grand Canal route destination diagnostic: expected={expected}, '
                    f'index={route_index}, visible={sorted(set(available))}, '
                    f'occupied={sorted(occupied)}, excluded={excluded}'
                )
                if hasattr(self, 'save_abnormal_screenshot'):
                    self.save_abnormal_screenshot('grand_canal_route_destination_missing')
            return False
        selected = next(((x, y) for (x, y), node in mapped
                         if node == next_node and any(
                             math.hypot(x - point[2], y - point[3]) < 24
                             for point in points) and not any(
                             math.hypot(x - ex, y - ey) < 30
                             for ex, ey in excluded)), None)
        if selected is None:
            return False
        cx, cy = selected
        angle = (math.degrees(math.atan2(cx - self.SHIP_CENTER[0],
                                         -(cy - self.SHIP_CENTER[1]))) + 360) % 360
        self._last_destination_center = selected
        self._last_destination_angle = angle
        self._last_destination_node = next_node
        if target_index is not None:
            self._last_custom_route_move = (custom, route_index, target_index)
        logger.info(f'Grand Canal map route: {current} -> {next_node}')
        self.device.click(Button(
            area=(), color=(),
            button=(round(cx) - 2, round(cy) - 2, round(cx) + 2, round(cy) + 2),
            name='GRAND_CANAL_BLUE_DESTINATION',
        ))
        return True

    def _standard_reward_card_centers(self):
        from module.jiangnan.recognition.layout import reward_centers
        return reward_centers(self.device.image)

    def _canal_reward_layout(self, similarity=.76):
        if self.appear(GRAND_CANAL_REWARD_CHECK, offset=(8, 8), similarity=similarity):
            return 'canal'
        if (self.appear(REWARD_TAKE_BUTTON, offset=(8, 8), similarity=.85)
                and self._standard_reward_card_centers()):
            return 'standard'
        return None

    def _reward_readings(self, layout):
        name_buttons = []
        amount_buttons = []
        if layout == 'standard':
            centers = self._standard_reward_card_centers()
            name_y, amount_y = (149, 191), (336, 376)
        else:
            centers = self.REWARD_CARD_CENTERS
            name_y, amount_y = (120, 174), (275, 320)
        for slot, center_x in enumerate(centers, start=1):
            name_area = (center_x - 58, name_y[0], center_x + 58, name_y[1])
            amount_area = (center_x - 55, amount_y[0], center_x + 55, amount_y[1])
            name_buttons.append(Button(
                area=name_area, color=(), button=name_area,
                name=f'GRAND_CANAL_REWARD_NAME_{slot}',
            ))
            amount_buttons.append(Button(
                area=amount_area, color=(), button=amount_area,
                name=f'GRAND_CANAL_REWARD_AMOUNT_{slot}',
            ))

        image = self.device.image
        values = Ocr(
            name_buttons + amount_buttons,
            lang='cnocr', name='GRAND_CANAL_REWARDS_BATCH',
        ).ocr(image)
        if not isinstance(values, list):
            values = [values]
        values.extend([''] * (len(name_buttons) + len(amount_buttons) - len(values)))
        names = values[:len(name_buttons)]
        amounts = values[len(name_buttons):]

        readings = {}
        for raw_name, amount_raw in zip(names, amounts):
            name = str(raw_name).strip()
            name = JiangnanInventoryState.normalize_resource(name)
            try:
                digits = ''.join(
                    character for character in str(amount_raw)
                    if character.isdigit()
                )
                amount = int(digits)
            except (TypeError, ValueError):
                amount = 0
            if name in ALL_RESOURCES and amount > 0:
                readings[name] = readings.get(name, 0) + amount
        logger.attr('GrandCanalWarehouseRewards', readings)
        return readings

    def _apply_rewards(self, readings, state):
        if not readings:
            return
        for resource, amount in readings.items():
            state._credit_inventory(self.CITY, resource, amount, reason='大运河奖励')
        state.config.update()
        state.save()
        state.request_allocation((self.CITY,))

    def _collect_reward(self, state):
        self.device.screenshot()
        layout = self._canal_reward_layout()
        if layout is None:
            return False
        readings = self._reward_readings(layout)
        # Both layout checks already matched the take button. Use that
        # same validated region even while the red contour is animating.
        action = REWARD_TAKE_BUTTON if layout == 'standard' else GRAND_CANAL_REWARD_CHECK
        self.device.click(action)
        deadline = time.time() + 12
        while time.time() < deadline:
            self.device.sleep(0.4)
            self.device.screenshot()
            if self.handle_network_timeout_popup():
                return False
            if self._is_canal_page() and not self._canal_reward_layout():
                self._apply_rewards(readings, state)
                logger.info('Grand Canal reward collected')
                return True
        logger.warning('Grand Canal reward did not close after clicking take')
        return False

    def _canal_toast(self, name):
        """Read a transient message without treating it as a clickable dialog."""
        image = self.device.image
        if getattr(image, 'shape', ())[:2] != (720, 1280):
            return False

        from module.jiangnan.recognition.text import locate
        area = (527, 270, 754, 405) if name == 'wait_sailing' else (350, 270, 920, 405)
        return locate(image, f'logistics/grand_canal/{name}_toast', area) is not None

    def _wait_route_dialog(self, timeout=10):
        deadline = time.time() + timeout
        retried = False
        retry_at = time.time() + min(3, timeout / 2)
        stable_target = None
        while time.time() < deadline:
            self.device.sleep(0.3)
            self.device.screenshot()
            if self.handle_network_timeout_popup():
                return None
            if self._is_sailing_dialog():
                return 'sailing'
            if self._is_current_location_dialog():
                return 'current'
            if self._is_event_dialog(similarity=0.76):
                return 'event'
            if self.appear(
                GRAND_CANAL_MOVE_DIALOG_CHECK, offset=(6, 6), similarity=0.75
            ):
                return 'move'
            if hasattr(self, '_canal_toast') and self._canal_toast('pending_event') and self._is_canal_page():
                logger.info('Grand Canal destination blocked by pending ship event')
                return 'pending_ship'
            # A circle is only about 20x14px. Retry its freshly detected centre
            # once, on two stable map frames, rather than repeating a stale tap.
            if not retried and time.time() >= retry_at and self._is_canal_page():
                previous = getattr(self, '_last_destination_center', None)
                points = self._detect_blue_destinations()
                matches = [(p[2], p[3]) for p in points if previous is not None
                           and math.hypot(p[2]-previous[0], p[3]-previous[1]) <= 6
                           and self._destination_clickable(p[2], p[3])]
                target = matches[0] if len(matches) == 1 else None
                if (target is not None and stable_target is not None
                        and math.hypot(target[0]-stable_target[0], target[1]-stable_target[1]) <= 2):
                    cx, cy = map(round, target)
                    logger.info('Grand Canal destination still on map; retry centre once')
                    self.device.click(Button(area=(), color=(),
                        button=(cx-2, cy-2, cx+2, cy+2),
                        name='GRAND_CANAL_BLUE_DESTINATION_RETRY'))
                    retried = True
                stable_target = target
            else:
                stable_target = None
            # The red button is visible while the dialog slides in from the
            # bottom. Its coordinates are still moving, so it cannot prove
            # that the departure action is ready to click.
        logger.warning(
            f'Grand Canal destination dialog timed out: '
            f'target={getattr(self, "_last_destination_node", None)}, '
            f'click={getattr(self, "_last_destination_center", None)}'
        )
        if hasattr(self, 'save_abnormal_screenshot'):
            self.save_abnormal_screenshot('grand_canal_destination_dialog_timeout')
        return None

    def _wait_canal_page(self, timeout=12):
        deadline = time.time() + timeout
        stable_since = None
        while time.time() < deadline:
            self.device.sleep(0.35)
            self.device.screenshot()
            if self.handle_network_timeout_popup():
                return False
            if hasattr(self, '_is_step_shortage') and self._is_step_shortage():
                return 'step_shortage'
            if hasattr(self, '_is_resource_shortage') and self._is_resource_shortage():
                return 'shortage'
            if self._is_sailing_dialog():
                return 'sailing'
            # 弹窗覆盖在大运河地图上时，左侧“定位”仍可能透过蒙层
            # 命中模板。必须同时确认各弹窗已经消失。不要在地图上
            # 全局寻找红色矩形：岸边装饰偶尔会形成同样尺寸的色块，
            # 导致已返回地图却一直等待到超时。
            if (
                self._is_canal_page()
                and not self._is_current_location_dialog()
                and not (
                    hasattr(self, '_is_sinan_task_page')
                    and self._is_sinan_task_page()
                )
                and not (
                    hasattr(self, '_is_compass_panel')
                    and self._is_compass_panel()
                )
                and not self.appear(
                    GRAND_CANAL_MOVE_DIALOG_CHECK,
                    offset=(6, 6), similarity=0.72,
                )
                and not self._is_event_dialog(similarity=0.72)
                and not self.appear(
                    GRAND_CANAL_ASSIGNEE_CHECK, offset=(5, 5), similarity=0.74
                )
                and not self._canal_reward_layout(similarity=.72)
            ):
                if stable_since is None:
                    stable_since = time.time()
                elif time.time() - stable_since >= 1.0:
                    return True
            else:
                stable_since = None
        return False

    def _wait_navigation_step_spent(self, timeout=7):
        """Confirm a voyage on the map; closing a dialog alone is not departure."""
        self._departure_at_origin = False
        before = getattr(self, '_route_steps_before_action', None)
        if before is None:
            return False
        deadline = time.time() + timeout
        while time.time() < deadline:
            self.device.screenshot()
            if getattr(self, '_is_event_dialog', lambda **kwargs: False)(similarity=0.80):
                # Arrival may open work before a bare map/step counter can
                # be sampled. Hand the live modal back without crediting a
                # route move or clicking the ship behind it.
                self._event_at_current_ship = True
                logger.info('Grand Canal event opened during departure confirmation')
                return 'event'
            if self._is_canal_page():
                resources = self._read_canal_resources()
                if resources is not None and resources[0] < before:
                    logger.info(
                        f'Grand Canal departure confirmed: steps {before} -> '
                        f'{resources[0]}'
                    )
                    return True
            self.device.sleep(0.4)
        # Some voyages spend their navigation step only after the sailing
        # animation. Ask the centered ship for its explicit sailing notice
        # before treating an unchanged counter as a failed departure.
        if self._locate_and_click_ship():
            if getattr(self, '_last_ship_dialog', None) == 'sailing':
                self._dismiss_sailing_dialog()
                return 'sailing'
            if getattr(self, '_last_ship_dialog', None) == 'event':
                # Clicking the centered ship has opened its current event.
                # This is a work-state transition, not proof that the selected
                # route node was reached or that a navigation step was spent.
                logger.info('Grand Canal current ship opened an event while confirming departure')
                return 'event'
            if getattr(self, '_last_ship_dialog', None) == 'current':
                if (self._dismiss_current_location_dialog()
                        and self._wait_canal_page(timeout=4) is True):
                    resources = self._read_canal_resources()
                    if resources is not None and resources[0] < before:
                        return True
                    # A voyage may finish without a visible counter change.
                    # Only a live fix at the selected node can prove arrival;
                    # neither the saved point nor closing a notice suffices.
                    destination = getattr(self, '_last_destination_node', None)
                    if destination:
                        observed = [
                            (point[2], point[3]) for point in
                            self._detect_blue_destinations(full=True)
                        ]
                        match = locate_ship(observed, previous=destination)
                        if match is not None and match[0] == destination:
                            self._arrival_step_pending = True
                            logger.info(
                                f'Grand Canal arrival confirmed by live map: {destination}'
                            )
                            return True
        # Final map refresh after the ship notice fades. Never repeat a
        # departure click on ambiguous evidence.
        if timeout > 0 and self._is_canal_page():
            self.device.sleep(.8)
            self.device.screenshot()
            if self._is_canal_page():
                resources = self._read_canal_resources()
                if resources is not None and resources[0] < before:
                    return True
                if (resources is not None and resources[0] == before
                        and getattr(self, '_last_ship_dialog', None) == 'current'
                        and getattr(self, '_last_destination_node', None)):
                    observed = [(p[2], p[3]) for p in self._detect_blue_destinations(full=True)]
                    live = locate_ship(observed) if len(observed) >= 2 else None
                    if live and live[0] == self._last_destination_node:
                        self._arrival_step_pending = True
                        return True
                    self._departure_at_origin = bool(live and live[0] == self._get('LastPoint'))
        logger.warning(f'Grand Canal departure unconfirmed: steps remain {before}')
        self.save_abnormal_screenshot('grand_canal_departure_unconfirmed')
        return False

    @staticmethod
    def _new_event_card_duration(cards, before, expected=None):
        """Accept one new slot only, from a known pre-modal map snapshot."""
        if before is None:
            return None
        candidates = [duration for slot, duration in cards if slot not in before]
        if len(candidates) != 1:
            return None
        duration = candidates[0]
        if duration <= timedelta(0):
            return None
        # Acceleration can shorten the preview, but a 15-minute event cannot
        # become a four-hour job. Allow a minute for coarse UI/OCR rounding.
        if expected is not None and duration > expected + timedelta(minutes=1):
            return None
        return duration

    def _is_cargo_transfer_dialog(self):
        from module.jiangnan.recognition.text import locate
        return locate(self.device.image, 'logistics/grand_canal/cargo_transfer_event_title',
                      (540, 56, 740, 116)) is not None

    def _open_cargo_transfer_card(self):
        from module.jiangnan.recognition.text import locate
        if not self._is_canal_page():
            return None
        box = locate(self.device.image, 'logistics/grand_canal/cargo_transfer_card_title',
                     (1184, 163, 1266, 310))
        if box is None:
            return None
        cx = (box[0] + box[2]) // 2
        cy = box[1] + 40
        self.device.click(Button(area=(), color=(), button=(cx-5, cy-5, cx+5, cy+5),
                                 name='GRAND_CANAL_CARGO_TRANSFER_CARD'))
        deadline = time.time() + 6
        while time.time() < deadline:
            self.device.sleep(.35)
            self.device.screenshot()
            if self.handle_network_timeout_popup():
                return False
            if self._is_sailing_dialog():
                return 'sailing'
            if self._is_cargo_transfer_dialog():
                return 'event'
            if self._canal_reward_layout():
                return 'reward'
        logger.warning('Grand Canal cargo transfer card did not open')
        self.save_abnormal_screenshot('grand_canal_cargo_transfer_card_timeout')
        return False

    def _wait_event_departure(self, timeout=8):
        """A departure can expose work immediately, without a bare-map frame."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            self.device.sleep(.35)
            self.device.screenshot()
            if self.handle_network_timeout_popup():
                return False
            if hasattr(self, '_is_step_shortage') and self._is_step_shortage():
                return 'step_shortage'
            if self._is_resource_shortage():
                return 'shortage'
            if self._is_sailing_dialog():
                return 'sailing'
            if hasattr(self, '_canal_toast') and self._canal_toast('wait_sailing'):
                return 'sailing'
            if self._is_event_dialog(similarity=.76):
                action = self._find_red_action_button(self.device.image)
                if action is not None:
                    text = self._read_action_text(action)
                    if text in ('运输货物', '装载货物', '转运货物', '转交货物', '开始工作', '完成大单子'):
                        return 'event'
            elif self._is_canal_page():
                return self._wait_canal_page(timeout=max(.1, deadline - time.time()))
        return False

    def _handle_event_transport(self, cargo_transfer=False):
        """Advance either the event work page or its subsequent departure prompt."""
        # The rejection toast can vanish before the event panel settles.
        # Inspect it during the existing delay, before any second departure.
        self.device.sleep(.5)
        if hasattr(self, '_canal_toast'):
            self.device.screenshot()
            if self.handle_network_timeout_popup():
                return False
            if self._canal_toast('wait_sailing'):
                logger.info('Grand Canal departure blocked by sailing toast; skip retry')
                return 'sailing'
        self.device.sleep(1.0)
        deadline = time.time() + 15
        next_action = None
        departure_retries = 0
        transfer_departure_at = None
        transfer_card_reopened = False
        self._event_at_current_ship = cargo_transfer
        if cargo_transfer:
            self._last_event_action = '转运货物'
        while time.time() < deadline:
            self.device.screenshot()
            if self.handle_network_timeout_popup():
                return False
            if hasattr(self, '_is_step_shortage') and self._is_step_shortage():
                return 'step_shortage'
            if hasattr(self, '_is_resource_shortage') and self._is_resource_shortage():
                return 'transfer_shortage' if cargo_transfer else 'shortage'
            if cargo_transfer and self._is_sailing_dialog():
                self._dismiss_sailing_dialog()
                if transfer_departure_at is None:
                    return 'sailing'
                transfer_card_reopened = False
                self.device.sleep(1)
                continue
            if hasattr(self, '_canal_toast') and self._canal_toast('wait_sailing'):
                if cargo_transfer and transfer_departure_at is not None:
                    self.device.sleep(.5)
                    continue
                return 'sailing'
            action = self._find_red_action_button(self.device.image)
            event_visible = (action is not None and self._is_event_dialog(similarity=.72)
                             and (not cargo_transfer or self._is_cargo_transfer_dialog()))
            # Shore buildings can form a red rectangle of the same size as
            # a work button. Only a confirmed event modal makes it an action;
            # a map decoration must not suppress spent-step confirmation.
            if (not cargo_transfer and not event_visible and hasattr(self, '_read_canal_resources')
                    and self._is_canal_page()
                    and getattr(self, '_route_steps_before_action', None) is not None):
                resources = self._read_canal_resources()
                if resources is not None and resources[0] < self._route_steps_before_action:
                    logger.info('Grand Canal event departure returned directly to map; step spent')
                    return 'departed'
                if resources is not None and hasattr(self, '_wait_navigation_step_spent'):
                    # A voyage may still be animating before its steps are
                    # charged. Reuse the map/ship sailing confirmation instead
                    # of waiting for a work modal over the moving map.
                    spent = self._wait_navigation_step_spent()
                    if spent == 'event':
                        if not self._event_at_current_ship:
                            deadline = time.time() + 15
                        self._event_at_current_ship = True
                        continue
                    return 'sailing' if spent == 'sailing' else ('departed' if spent else False)
            if (cargo_transfer and not event_visible and transfer_departure_at is not None
                    and not transfer_card_reopened and time.time() - transfer_departure_at >= 3):
                reopened = self._open_cargo_transfer_card()
                if reopened == 'sailing':
                    self._dismiss_sailing_dialog()
                    self.device.sleep(1)
                    continue
                transfer_card_reopened = reopened is not None
                if reopened == 'event':
                    continue
            if event_visible:
                text = self._read_action_text(action)
                logger.attr('GrandCanalEventAction', text)
                # Some event destinations show their work preview first.
                # Clicking its action opens a separate "-1 出发" prompt.
                # Waiting only for another work button leaves that prompt
                # untouched indefinitely.
                if '出发' in text:
                    # A dock behind the centered ship can open another
                    # destination's preview. Only the route-selected node
                    # or an explicit transfer card may authorize departure.
                    if not cargo_transfer and (self._event_at_current_ship
                                               or getattr(self, '_last_ship_dialog', None) == 'event'):
                        logger.warning('Cancel unselected Grand Canal departure from ship inspection')
                        self.device.press_back()
                        if self._wait_canal_page(timeout=5) is not True:
                            return False
                        return 'reselect_route'
                    if cargo_transfer and transfer_departure_at is not None:
                        # A slow card can still display the paid departure.
                        # Never submit a second voyage while awaiting delivery.
                        self.device.sleep(.35)
                        continue
                    if (not cargo_transfer and hasattr(self, '_departure_exceeds_steps')
                            and self._departure_exceeds_steps(text)):
                        return 'step_preview'
                    if departure_retries >= 2:
                        break
                    departure_retries += 1
                    logger.info(
                        f'Grand Canal confirm event departure '
                        f'({departure_retries}/2)'
                    )
                    self.device.click(self._departure_click_button(action))
                    if cargo_transfer:
                        transfer_departure_at = time.time()
                        # The sidebar voyage can end outside the selected route node.
                        self._set('LastPoint', '')
                        self._set('LastPointSource', 'unknown')
                        self._set('PreviousPoint', '')
                        self.config.update()
                        self.device.sleep(.5)
                        continue
                    wait_departure = getattr(self, '_wait_event_departure', self._wait_canal_page)
                    page_result = wait_departure(timeout=8)
                    if page_result in ('shortage', 'step_shortage'):
                        return page_result
                    if page_result == 'sailing':
                        return 'sailing'
                    if page_result == 'event':
                        # Work is visible but neither a job nor route move is
                        # confirmed. Let the next frame identify its action.
                        continue
                    if page_result is True:
                        spent = self._wait_navigation_step_spent()
                        if spent == 'event':
                            if not self._event_at_current_ship:
                                deadline = time.time() + 15
                            self._event_at_current_ship = True
                            continue
                        return 'sailing' if spent == 'sailing' else ('departed' if spent else False)
                    self.device.sleep(0.5)
                    continue
                if (text == '转交货物' or (not cargo_transfer and (
                        '运输' in text or '转运' in text or '货物' in text
                        or '开始工作' in text or '完成大单子' in text))):
                    next_action = action
                    self._last_event_action = text
                    break
            self.device.sleep(0.35)
        if next_action is None:
            if cargo_transfer and transfer_departure_at is not None:
                self.save_abnormal_screenshot('grand_canal_transfer_arrival_pending')
                return 'sailing'
            if departure_retries:
                logger.warning('Grand Canal departure prompt remained after bounded confirmation attempts')
                self.save_abnormal_screenshot('grand_canal_departure_not_committed')
            else:
                logger.warning('Grand Canal event work button was not recognized')
                self.save_abnormal_screenshot('grand_canal_event_action_missing')
            return False
        existing_cards = getattr(self, '_work_cards_before_ship', None)
        visible_cards = dict(self._read_task_card_durations())
        if existing_cards is not None:
            existing_cards = dict(existing_cards)
            existing_cards.update(visible_cards)
        expected_duration = None
        if hasattr(self, 'ship_working_time_ocr'):
            preview = str(self.ship_working_time_ocr.ocr(self.device.image))
            if '预计' in preview:
                expected_duration = self.parse_duration(preview)
                logger.attr('GrandCanalEventPreviewDuration', expected_duration)
        self._last_event_duration = None
        cargo_loading = any(label in self._last_event_action
                            for label in ('装载货物', '转运货物', '运输货物'))
        cargo_pickup = (cargo_loading and hasattr(self, '_is_cargo_transfer_dialog')
                        and self._is_cargo_transfer_dialog())
        cargo_delivery = self._last_event_action == '转交货物'
        guarded_work = cargo_loading or cargo_delivery or '开始工作' in self._last_event_action

        def settled_cargo_button(action):
            # Work previews can still slide while the event header already
            # matches. Re-read both the label and the actual rectangle.
            self.device.sleep(.3)
            self.device.screenshot()
            if (self.handle_network_timeout_popup()
                    or not self._is_event_dialog(similarity=.76)):
                return None
            fresh = self._find_red_action_button(self.device.image)
            if fresh is None or any(abs(a-b) > 3 for a, b in
                                    zip(action.button, fresh.button)):
                return None
            if self._read_action_text(fresh) != self._last_event_action:
                return None
            x1, y1, x2, y2 = fresh.button
            cx, cy = (x1+x2)//2, (y1+y2)//2
            return Button(area=(), color=(), button=(cx-4, cy-4, cx+4, cy+4),
                          name=('GRAND_CANAL_CARGO_LOAD' if cargo_loading
                                else 'GRAND_CANAL_CARGO_DELIVER' if cargo_delivery
                                else 'GRAND_CANAL_START_WORK'))

        work_evidence = []
        if guarded_work:
            next_action = settled_cargo_button(next_action)
            if next_action is None:
                logger.warning('Grand Canal work action is not stable; defer')
                return False
            work_evidence.append(('grand_canal_work_before_click', self.device.image))
        self.device.click(next_action)

        deadline = time.time() + 18
        cargo_retry_at = time.time() + 3
        cargo_retried = False
        waiting_for_arrival = False
        while time.time() < deadline:
            self.device.sleep(0.35)
            self.device.screenshot()
            if self.handle_network_timeout_popup():
                return False
            if hasattr(self, '_is_resource_shortage') and self._is_resource_shortage():
                return 'transfer_shortage' if cargo_delivery else 'shortage'
            if self._is_sailing_dialog():
                self._dismiss_sailing_dialog()
                if cargo_delivery and not cargo_retried:
                    self.device.sleep(1)
                    continue
                return 'sailing'
            if hasattr(self, '_canal_toast') and self._canal_toast('wait_sailing'):
                if cargo_delivery and not cargo_retried:
                    if not waiting_for_arrival:
                        logger.info('Grand Canal delivery pending arrival; recheck before retry')
                        waiting_for_arrival = True
                    # The transfer card can show 转交货物 before the ship
                    # arrives. Wait out the toast on this panel, then let
                    # the guarded one-shot retry below revalidate the label.
                    cargo_retry_at = time.time() + 2
                    continue
                logger.info('Grand Canal work blocked by sailing toast; defer without dispatch credit')
                return 'sailing'
            if self.appear(
                GRAND_CANAL_ASSIGNEE_CHECK, offset=(5, 5), similarity=0.78
            ):
                break
            if (guarded_work and not cargo_retried and time.time() >= cargo_retry_at
                    and self._is_event_dialog(similarity=.76)):
                if cargo_delivery and not self._is_cargo_transfer_dialog():
                    return False
                action = self._find_red_action_button(self.device.image)
                if action is not None and self._read_action_text(action) == self._last_event_action:
                    retry = settled_cargo_button(action)
                    if retry is not None:
                        logger.info('Grand Canal work action unchanged and confirmed; retry once')
                        work_evidence.append(('grand_canal_work_before_retry', self.device.image))
                        self.device.click(retry)
                        cargo_retried = True
            # “开始工作”可直接开始倒计时，不一定经过选人页面。
            if not self._is_event_dialog(similarity=0.72) and self._is_canal_page():
                if cargo_pickup or cargo_delivery:
                    opened = self._open_cargo_transfer_card()
                    if opened == 'event':
                        if cargo_pickup:
                            return self._handle_event_transport(cargo_transfer=True)
                        self._ship_working_notice = False
                        self._last_event_duration = self._read_ship_working_duration()
                        if self._last_event_duration is not None or self._ship_working_notice:
                            return True
                        # Reopening an in-transit card can expose delivery
                        # again. Only the guarded retry may submit that job.
                        if not cargo_retried:
                            continue
                        return False
                    if opened == 'sailing':
                        self._dismiss_sailing_dialog()
                        if not cargo_retried:
                            self.device.sleep(1)
                            continue
                        return 'sailing'
                    if opened is None:
                        # The map can appear a frame before the transfer card.
                        continue
                    return False
                duration = self._new_event_card_duration(
                    self._read_task_card_durations(), existing_cards, expected_duration)
                if duration is not None:
                    self._last_event_duration = duration
                    logger.info(
                        f'Grand Canal event work started directly: '
                        f'{self._last_event_duration}'
                    )
                    return True
                if cargo_loading and hasattr(self, 'transport_task_ocr'):
                    duration = self._confirm_transport_task()
                    if getattr(self, '_transport_task_confirmed', False):
                        # This can be an existing transport card or a timer
                        # differing from the preview. Do not credit a new job
                        # or a route move, and do not retry its work button.
                        self._last_event_duration = duration
                        return 'transport_pending'
        else:
            logger.warning('Grand Canal work neither started nor opened assignee panel')
            # Persist exact action frames only after the attempt has failed,
            # not between the stable-position check and a time-sensitive tap.
            for reason, frame in work_evidence:
                self.save_abnormal_screenshot(reason, image=frame)
            self.save_abnormal_screenshot('grand_canal_work_transition_timeout')
            return False

        # The full first row includes a Details control below the portrait.
        # Tap only the portrait; a row-wide random click can leave this page
        # open without assigning anyone.
        from module.jiangnan.residents.resident_selection import guarded_resident_choices

        choices = guarded_resident_choices(getattr(self, 'config', None), '扬州府', 'canal',
                                           getattr(self.device, 'image', None))
        if choices == []:
            logger.warning('No verified resident eligible for Grand Canal')
            self.save_abnormal_screenshot('grand_canal_resident_unconfirmed')
            return False
        assignee_portrait = Button(
            area=(), color=(), button=choices[0][0] if choices else (360, 105, 420, 175),
            name='GRAND_CANAL_FIRST_ASSIGNEE_PORTRAIT',
        )
        for attempt in range(3):
            self.device.click(assignee_portrait)
            page_result = self._wait_canal_page(timeout=8)
            if page_result == 'step_shortage':
                return page_result
            if page_result == 'shortage':
                return 'transfer_shortage' if cargo_delivery else 'shortage'
            if page_result == 'sailing':
                return 'sailing'
            if page_result is True:
                break
            self.device.screenshot()
            if not self.appear(
                GRAND_CANAL_ASSIGNEE_CHECK, offset=(5, 5), similarity=0.74
            ):
                logger.warning('Grand Canal assignee page changed unexpectedly')
                return False
            logger.warning(
                f'Grand Canal assignee portrait did not respond '
                f'({attempt + 1}/3)'
            )
        else:
            logger.warning('Grand Canal did not return after assigning person')
            self.save_abnormal_screenshot('grand_canal_assignee_stuck')
            return False
        if cargo_delivery:
            self._last_event_duration = None
            # The sidebar can lag the return from resident selection.
            for _ in range(4):
                opened = self._open_cargo_transfer_card()
                if opened is not None:
                    break
                self.device.sleep(.4)
                self.device.screenshot()
            if opened == 'event':
                self._last_event_duration = self._read_ship_working_duration()
            if self._last_event_duration is None:
                self.save_abnormal_screenshot('grand_canal_transfer_timer_missing')
        else:
            self._last_event_duration = self._new_event_card_duration(
                self._read_task_card_durations(), existing_cards, expected_duration)
        return True

    def _record_route_departure(self):
        """Advance the displayed point from a confirmed map move, not OCR."""
        destination = getattr(self, '_last_destination_node', None)
        origin = str(self._get('LastPoint', '') or '').strip().upper()
        _, neighbors, _ = load_topology()
        pending = getattr(self, '_last_custom_route_move', None)
        approach = getattr(self, '_last_approach_move', None)
        approach_move = bool(
            approach and approach[0] == origin and approach[-1] == destination
            and all(b in neighbors.get(a, ()) for a, b in zip(approach, approach[1:]))
        )
        route_move = False
        if pending:
            route, start_index, target_index = pending
            try:
                route_move = (route == parse_custom_route(self._get('CustomRoute', ''))
                              and route[start_index] == origin
                              and route[target_index] == destination)
            except ValueError:
                pass
        if not destination or (destination not in neighbors.get(origin, ())
                               and not route_move and not approach_move):
            # The screen click may succeed even when the overview map cannot
            # identify its node. Do not present the old node as the arrival.
            self._set('LastPoint', '')
            self._set('LastPointSource', 'unknown')
            self._set('PreviousPoint', '')
            self.config.update()
            logger.warning('Grand Canal arrived at an unmapped blue destination')
            return
        self._set('PreviousPoint', origin)
        self._set('LastPoint', destination)
        self._set('LastPointSource', 'computed')
        if route_move:
            _, progress = custom_route_position(route, destination, progress=json.dumps({
                'route': json.loads(self._get('RouteProgress', '{}') or '{}').get('route'),
                'index': target_index,
            }))
            self._set('RouteProgress', progress)
        self.config.update()
        logger.attr('GrandCanalComputedPosition', destination)

    def _advance_route(self, state):
        harvested = False
        retried_pending_ship = False
        retried_origins = set()

        def retry_unmoved_ship():
            if not getattr(self, '_departure_at_origin', False):
                return False
            self._departure_at_origin = False
            origin = self._get('LastPoint')
            if not origin or origin in retried_origins:
                return False
            retried_origins.add(origin)
            logger.info(f'Grand Canal ship still at {origin}, steps unchanged; recheck route once')
            return True

        self._map_routing_active = True
        move_shortage_retries = {}
        bypass_current_event = False
        self._route_heading = None
        try:
            self._route_heading = float(self._get('LastRouteHeading')) % 360
            logger.info(
                f'Resume Grand Canal direction '
                f'{int((self._route_heading + 22.5) // 45) % 8}'
            )
        except (TypeError, ValueError):
            pass
        for step in range(1, self.MAX_ROUTE_STEPS + 1):
            logger.hr(f'GRAND CANAL ROUTE STEP {step}', level=2)
            self._departure_at_origin = False
            self._arrival_step_pending = False
            card_dialog = None
            if hasattr(self, '_open_cargo_transfer_card'):
                self.device.screenshot()
                card_dialog = self._open_cargo_transfer_card()
            if card_dialog == 'sailing':
                self._dismiss_sailing_dialog()
                return (datetime.now().replace(microsecond=0) + timedelta(minutes=1),
                        '[航行中][等待结束]')
            if card_dialog == 'reward' and self._collect_reward(state):
                harvested = True
                continue
            if card_dialog is False or card_dialog == 'reward':
                return (datetime.now().replace(microsecond=0) + timedelta(minutes=1),
                        '[转运货物卡片未确认][等待复查]')

            sidebar_event = card_dialog == 'event'
            if not sidebar_event:
                duration = self._read_working_duration()
                if duration:
                    finish = datetime.now().replace(microsecond=0) + duration
                    return finish, f'[大运河任务][{finish}][进行中]'
                if getattr(self, '_ship_working_notice', False):
                    return datetime.now().replace(microsecond=0) + timedelta(minutes=1), '[任务计时未识别][等待复查]'

            # Test fixtures load only selected methods; a real task always
            # has the resource preflight and checks both counters every step.
            local_only = False
            if not sidebar_event and hasattr(self, '_prepare_route_action'):
                ready, reason = self._prepare_route_action()
                if not ready:
                    if reason != '[通航步数不足][等待复查]' or bypass_current_event:
                        return None, reason
                    # The ship may already be at a reward or an unassigned
                    # job. Zero steps forbid sailing, not local work.
                    local_only = True
                    self._route_steps_before_action = 0

            if sidebar_event:
                self._last_ship_dialog = 'event'
                self._ship_working_notice = False
            elif bypass_current_event:
                # A resource-starved event can be attached to the ship's
                # current position. Clicking the ship again would reopen it.
                # Arrival does not recenter the camera. Locate the ship again
                # without clicking it, then select a blue destination.
                bypass_current_event = False
                self.device.screenshot()
                if not self._is_canal_page():
                    return None, '[跳过缺材料事件后航道未确认][等待复查]'
                if not self._center_ship_on_map():
                    return None, '[跳过缺材料事件后定位失败][等待复查]'
                self._last_ship_dialog = 'current'
                logger.info('Recheck live map before selecting a route destination')
            else:
                if not self._locate_and_click_ship():
                    return None, '[定位漕船失败][等待复查]'
                if getattr(self, '_last_ship_dialog', None) == 'sailing':
                    self._dismiss_sailing_dialog()
                    return (datetime.now().replace(microsecond=0)
                            + timedelta(minutes=1)), '[航行中][等待结束]'

            # An active event may use a different task-card portrait. Check
            # the centered ship's popup before treating its red button as work.
            if (getattr(self, '_last_ship_dialog', None) in ('event', 'repair')
                    and hasattr(self, '_read_ship_working_duration')):
                remaining = self._read_ship_working_duration()
                if remaining is not None:
                    finish = datetime.now().replace(microsecond=0) + remaining + timedelta(seconds=3)
                    return finish, f'[大运河任务][{finish}][进行中]'
                if getattr(self, '_ship_working_notice', False):
                    return datetime.now().replace(microsecond=0) + timedelta(minutes=1), '[任务计时未识别][等待复查]'

            if self._collect_reward(state):
                harvested = True
                retried_pending_ship = False
                # 收下后立即继续同一轮航行，寻找下一次运输事件。
                continue
            if getattr(self, '_last_ship_dialog', None) == 'reward':
                return None, '[漕船奖励未确认关闭][等待复查]'

            if self._is_current_location_dialog():
                if not self._dismiss_current_location_dialog():
                    return None, '[当前地点提示未关闭][等待复查]'

            direct_event = getattr(self, '_last_ship_dialog', None) == 'event'
            if local_only:
                action = self._find_red_action_button(self.device.image) if direct_event else None
                local_label = self._read_action_text(action) if action is not None else ''
                if local_label == '装载货物':
                    return None, '[转运待装载][通航步数不足]'
                if local_label not in (
                        '运输货物', '转交货物', '开始工作', '完成大单子'):
                    return None, reason
            if direct_event:
                # A pending event at the ship's current position opens its
                # final work dialog directly. There is no destination or
                # departure button to click before "开始工作".
                dialog = 'event'
                logger.info('Grand Canal ship opened pending event work')
            else:
                # The centered ship may open a no-event notice. Never
                # interpret "知道了" as the route's "出发" action.
                excluded = []
                for _ in range(8):
                    if not self._click_first_destination(excluded=excluded):
                        if getattr(self, '_map_position_unconfirmed', False):
                            return None, '[地图位置未确认][等待复查]'
                        return None, '[未识别到蓝色目的地][等待复查]'
                    dialog = self._wait_route_dialog()
                    if dialog == 'sailing':
                        self._dismiss_sailing_dialog()
                        return (datetime.now().replace(microsecond=0)
                                + timedelta(minutes=1)), '[航行中][等待结束]'
                    if dialog != 'current':
                        break
                    excluded.append(self._last_destination_center)
                    logger.warning(
                        f'Grand Canal node {self._last_destination_center} '
                        'opened the current location; try another destination'
                    )
                    if not self._dismiss_current_location_dialog():
                        return None, '[当前地点提示未关闭][等待复查]'
                else:
                    return None, '[蓝色目的地均指向当前地点][等待复查]'
            if dialog == 'pending_ship':
                if retried_pending_ship:
                    self.save_abnormal_screenshot('grand_canal_pending_ship_event')
                    return None, '[当前漕船事件未处理][等待复查]'
                retried_pending_ship = True
                # Re-enter normal resource, ship and reward checks without
                # committing a departure or advancing the configured route.
                continue
            if dialog is None:
                return None, '[目的地弹窗识别失败][等待复查]'
            self.device.sleep(0.3)
            self.device.screenshot()
            dialog_stable = (self._is_event_dialog(similarity=0.75) if dialog == 'event'
                             else self.appear(GRAND_CANAL_MOVE_DIALOG_CHECK,
                                              offset=(6, 6), similarity=0.75))
            if not dialog_stable:
                logger.warning(
                    'Grand Canal destination dialog moved before departure; '
                    'retry on next run'
                )
                return None, '[目的地弹窗未稳定][等待复查]'
            if not direct_event:
                action = self._find_red_action_button(self.device.image)
                if action is None:
                    return None, '[出发按钮识别失败][等待复查]'
                logger.info(f'Grand Canal destination dialog: {dialog}')
                action_text = (getattr(self, '_read_action_text', lambda button: '出发')(action)
                               if dialog == 'event' else '出发')
                # A final work action belongs to the work handler. Clicking it
                # here would start work and leave that handler waiting on a map.
                if dialog != 'event' or '出发' in action_text:
                    if (dialog == 'event' and not sidebar_event and hasattr(self, '_departure_exceeds_steps')
                            and self._departure_exceeds_steps(action_text)):
                        return self._defer_step_shortage(preview=True)
                    target = action
                    if dialog == 'event':
                        target = self._departure_click_button(action)
                    elif dialog == 'move' and hasattr(action, 'button') and hasattr(self, '_read_action_text'):
                        # The left icon/cost region is not a reliable touch
                        # target on a dock with no active event.
                        label = self._read_action_text(action)
                        if '出发' in label:
                            cost = re.search(r'[-−－][1-9][0-9]?出发$', label)
                            if cost and self._departure_exceeds_steps(cost.group()):
                                return self._defer_step_shortage(preview=True)
                            target = self._departure_click_button(action)
                    self.device.click(target)

            if dialog == 'event':
                event_result = (self._handle_event_transport(cargo_transfer=True)
                                if sidebar_event else self._handle_event_transport())
                # A confirmation fallback can discover work at the ship's
                # current node. Process it without advancing a guessed route.
                direct_event = direct_event or getattr(self, '_event_at_current_ship', False)
                if event_result in ('step_shortage', 'step_preview'):
                    return self._defer_step_shortage(preview=event_result == 'step_preview')
                if event_result == 'reselect_route':
                    bypass_current_event = True
                    self._canal_position_may_change = True
                    continue
                if event_result == 'departed':
                    if not direct_event and hasattr(self, '_record_route_departure'):
                        self._record_route_departure()
                    self._route_heading = getattr(
                        self, '_last_destination_angle', None
                    )
                    if self._route_heading is not None:
                        self._set('LastRouteHeading', self._route_heading)
                    move_shortage_retries.clear()
                    if self._arrival_step_pending:
                        return (datetime.now().replace(microsecond=0) + timedelta(minutes=1),
                                '[船位已更新][等待航行结算]')
                    # Arrival can reveal another event. Inspect that node
                    # on the next iteration instead of assuming work started.
                    continue
                if event_result == 'transfer_shortage':
                    if not self._dismiss_resource_shortage():
                        return None, '[资源不足弹窗未关闭][等待复查]'
                    return (datetime.now().replace(microsecond=0) + self.RETRY,
                            '[转运货物资源不足][等待复查]')
                if event_result == 'shortage':
                    if not self._dismiss_resource_shortage():
                        return None, '[资源不足弹窗未关闭][等待复查]'
                    if not direct_event:
                        before = getattr(self, '_route_steps_before_action', None)
                        if before is not None and hasattr(self, '_read_canal_resources'):
                            after = self._read_canal_resources()
                            if after is None:
                                return None, '[资源不足后通航步数未确认][等待复查]'
                            if after[0] >= before:
                                destination = getattr(
                                    self, '_last_destination_center', None
                                )
                                attempts = move_shortage_retries.get(destination, 0) + 1
                                move_shortage_retries[destination] = attempts
                                if attempts >= 2:
                                    return None, '[缺材料且未能出发][等待复查]'
                                logger.info(
                                    'Grand Canal event cargo is short before '
                                    'departure; retry sailing to the same node'
                                )
                                continue
                    # Cargo short after arrival only blocks work at this node.
                    if not direct_event:
                        if hasattr(self, '_record_route_departure'):
                            self._record_route_departure()
                        self._route_heading = getattr(
                            self, '_last_destination_angle', None
                        )
                        if self._route_heading is not None:
                            self._set('LastRouteHeading', self._route_heading)
                        move_shortage_retries.clear()
                    bypass_current_event = True
                    logger.info('Skip cargo-starved event at arrived node; continue voyage')
                    continue
                if event_result == 'sailing':
                    self._route_heading = getattr(self, '_last_destination_angle', None)
                    if self._route_heading is not None and not direct_event:
                        self._set('LastRouteHeading', self._route_heading)
                    return (datetime.now().replace(microsecond=0)
                            + timedelta(minutes=1)), '[航行中][等待结束]'
                if event_result == 'transport_pending':
                    duration = (getattr(self, '_last_event_duration', None)
                                or timedelta(minutes=1))
                    return (datetime.now().replace(microsecond=0) + duration,
                            '[转运任务已显示][归属或时长待复查]')
                if not event_result:
                    if not direct_event and retry_unmoved_ship():
                        continue
                    return None, '[码头运输派遣失败][等待复查]'
                if not direct_event:
                    if hasattr(self, '_record_route_departure'):
                        self._record_route_departure()
                    self._route_heading = getattr(
                        self, '_last_destination_angle', None
                    )
                    if self._route_heading is not None:
                        self._set('LastRouteHeading', self._route_heading)
                    move_shortage_retries.clear()
                work_type = (
                    '大单子运输' if '完成大单子' in getattr(self, '_last_event_action', '')
                    else '事件工作'
                    if '开始工作' in getattr(self, '_last_event_action', '')
                    else '转运货物'
                    if any(label in getattr(self, '_last_event_action', '')
                           for label in ('装载货物', '转运货物', '转交货物'))
                    else '运输货物'
                )
                if getattr(self, '_last_event_action', '') == '转交货物':
                    duration = self._last_event_duration
                    if duration is None:
                        return (datetime.now().replace(microsecond=0) + timedelta(minutes=1),
                                '[转运货物倒计时未确认][等待复查]')
                else:
                    duration = self._read_working_duration(open_ship=True)
                    if (duration is None and not getattr(self, '_ship_working_notice', False)
                            and getattr(self, '_last_ship_dialog', None) != 'map'):
                        duration = getattr(self, '_last_event_duration', None)
                if duration is None:
                    return None, '[运输倒计时识别失败][等待复查]'
                # 右上角任务卡是人物加速后的准确时间，只留三秒页面误差。
                finish = (
                    datetime.now().replace(microsecond=0)
                    + duration + timedelta(seconds=3)
                )
                prefix = '[已收获]' if harvested else ''
                return finish, (
                    f'{prefix}[{work_type}][{finish}][进行中]'
                )

            page_result = self._wait_canal_page()
            if page_result == 'step_shortage':
                return self._defer_step_shortage()
            if page_result == 'shortage':
                if not self._dismiss_resource_shortage():
                    return None, '[资源不足弹窗未关闭][等待复查]'
                destination = getattr(self, '_last_destination_center', None)
                before = getattr(self, '_route_steps_before_action', None)
                after = (self._read_canal_resources()
                         if hasattr(self, '_read_canal_resources') else None)
                if after is not None and before is not None and after[0] < before:
                    # A navigation step was spent, so departure succeeded;
                    # only the destination's task was short of cargo.
                    if hasattr(self, '_record_route_departure'):
                        self._record_route_departure()
                    self._route_heading = getattr(
                        self, '_last_destination_angle', None
                    )
                    if self._route_heading is not None:
                        self._set('LastRouteHeading', self._route_heading)
                    bypass_current_event = True
                    logger.info('Grand Canal sailed despite cargo shortage; skip node task')
                    continue
                attempts = move_shortage_retries.get(destination, 0) + 1
                move_shortage_retries[destination] = attempts
                if attempts >= 2:
                    logger.warning('Grand Canal departure still blocked after retry')
                    return None, '[出发未完成且缺材料][等待复查]'
                logger.info('Grand Canal departure not confirmed; retry same route once')
                continue
            if page_result == 'sailing':
                self._route_heading = getattr(self, '_last_destination_angle', None)
                if self._route_heading is not None:
                    self._set('LastRouteHeading', self._route_heading)
                self._dismiss_sailing_dialog()
                return (datetime.now().replace(microsecond=0)
                        + timedelta(minutes=1)), '[航行中][等待结束]'
            if not page_result:
                if hasattr(self, '_read_ship_repair_duration'):
                    repair = self._read_ship_repair_duration()
                    if repair:
                        finish = datetime.now().replace(microsecond=0) + repair + timedelta(seconds=3)
                        return finish, f'[漕船触礁][{finish}][维修中]'
                self.save_abnormal_screenshot('grand_canal_move_not_returned')
                return None, '[普通航行未返回地图][等待复查]'
            if hasattr(self, '_wait_navigation_step_spent'):
                spent = self._wait_navigation_step_spent()
                if spent == 'event':
                    # Close this verified modal before the next iteration
                    # centers the ship and handles its pending event directly.
                    self.device.press_back()
                    if self._wait_canal_page(timeout=4) is not True:
                        return None, '[当前事件弹窗未关闭][等待复查]'
                    continue
                if spent == 'sailing':
                    self._route_heading = getattr(self, '_last_destination_angle', None)
                    if self._route_heading is not None:
                        self._set('LastRouteHeading', self._route_heading)
                    return (datetime.now().replace(microsecond=0)
                            + timedelta(minutes=1)), '[航行中][等待结束]'
                if not spent:
                    if retry_unmoved_ship():
                        continue
                    return None, '[出发后通航步数未变化][等待复查]'
            if hasattr(self, '_record_route_departure'):
                self._record_route_departure()
            self._route_heading = getattr(self, '_last_destination_angle', None)
            if self._route_heading is not None:
                self._set('LastRouteHeading', self._route_heading)
            move_shortage_retries.clear()
            if self._arrival_step_pending:
                return (datetime.now().replace(microsecond=0) + timedelta(minutes=1),
                        '[船位已更新][等待航行结算]')

        return None, '[连续航行达到安全上限][等待复查]'

    def _dispatch_retry_minutes(self, status):
        """Persist bounded backoff for unchanged dispatch or route failures."""
        key = f'{self.TASK}.Storage.Storage'
        raw = self.config.cross_get(key, default={})
        storage = dict(raw) if isinstance(raw, dict) else {}
        if status in ('[转运待装载][通航步数不足]', '[通航步数不足][等待复查]'):
            # Do not reserve cargo before we can sail. Keep the daily
            # compass claim as an independent earlier wake-up.
            previous = storage.get('transfer_wait')
            current = str(self._get('LastPoint', ''))
            count = 1
            if (isinstance(previous, dict) and previous.get('node') == current
                    and previous.get('status') == status):
                if type(previous.get('count')) is int:
                    count = min(4, max(1, previous['count'] + 1))
            storage['transfer_wait'] = {'node': current, 'status': status, 'count': count}
            self.config.modified[key] = storage
            return min(60, 10 * 2 ** (count - 1))
        if 'transfer_wait' in storage:
            del storage['transfer_wait']
            self.config.modified[key] = storage
        position_failed = status == '[地图位置未确认][等待复查]'
        route_failed = ((position_failed or status == '[未识别到蓝色目的地][等待复查]')
                        and bool(str(self._get('CustomRoute', '') or '').strip()))
        dispatch_failed = status == '[码头运输派遣失败][等待复查]'
        if not (route_failed or dispatch_failed):
            cleared = False
            for field in ('canal_dispatch_failure', 'canal_route_failure'):
                confirmed = ('[进行中]' in status
                             or (field == 'canal_route_failure' and '[航行中]' in status))
                if confirmed and field in storage:
                    del storage[field]
                    cleared = True
            if cleared:
                self.config.modified[key] = storage
            return None
        field = 'canal_route_failure' if route_failed else 'canal_dispatch_failure'
        previous = storage.get(field, {})
        identity = [str(self._get('LastPoint', '') or ''),
                    str(self._get('RouteProgress', '') or '') if route_failed
                    else str(getattr(self, '_last_event_action', '') or '')]
        observed = []
        if position_failed and route_failed:
            identity.append(status)
            observed = [list(point) for point in getattr(self, '_unconfirmed_map_points', ())]
        count = 1
        same_view = True
        if position_failed and route_failed:
            old_points = previous.get('observed', []) if isinstance(previous, dict) else []
            try:
                same_view = (len(old_points) == len(observed) and all(
                    len(old) == len(new) == 2
                    and all(abs(a-b) <= 12 for a, b in zip(old, new))
                    for old, new in zip(old_points, observed)))
            except (TypeError, ValueError):
                same_view = False
        if same_view and isinstance(previous, dict) and previous.get('event') == identity:
            try:
                count = max(1, min(4, int(previous.get('count', 0)) + 1))
            except (ValueError, TypeError, OverflowError):
                pass
        storage[field] = {'event': identity, 'count': count}
        if position_failed and route_failed:
            storage[field]['observed'] = observed
        self.config.modified[key] = storage
        minutes = min(60, 10 * 2 ** (count - 1))
        kind = 'position' if position_failed and route_failed else 'route' if route_failed else 'dispatch'
        logger.warning(f'Grand Canal {kind} failure backoff: event={identity}, '
                       f'streak={count}, retry_minutes={minutes}')
        return minutes

    def run(self):
        logger.hr('JIANGNAN YANGZHOU GRAND CANAL', level=0)
        now = datetime.now().replace(microsecond=0)
        if not bool(self._get('Enable', True)):
            self.config.task_delay(success=True)
            return True
        configured = self._parse_time(self._get('NextRun')) or self.DEFAULT_TIME
        claim_due = self._next_sinan_claim_due(now)
        if configured > now and claim_due > now:
            self.config.task_delay(target=min(configured, claim_due))
            return True

        state = JiangnanInventoryState(self.config)
        if not self._enter_canal():
            self._sinan_claim_failed = True
            retry = now + self.RETRY
            self._set_schedule(retry, '[进入扬州大运河失败][等待复查]')
            return False

        claim_ok = self._claim_daily_sinan()
        self._sinan_claim_failed = not claim_ok
        if not claim_ok:
            if getattr(self, '_sinan_claim_deferred', False):
                logger.info('Grand Canal daily claim postponed to avoid overflow')
            else:
                logger.warning('Grand Canal daily claim check incomplete; will retry')
            if self._wait_canal_page(timeout=5) is not True:
                self._leave_canal()
                self._set_schedule(
                    datetime.now().replace(microsecond=0) + self.RETRY,
                    '[司南任务界面未返回航道][等待复查]',
                )
                return False
        # An earlier daily claim can replenish a ship in a long zero-step wait.
        if configured <= now or (claim_due <= now and claim_ok and
                                 '[通航步数不足]' in str(self._get('Status', ''))):
            self._last_event_action = ''
            next_run, status = self._advance_route(state)
        else:
            next_run = configured
            status = ('[司南任务领取检查]' if claim_ok
                      else '[司南任务领取检查失败][等待复查]')
        self._leave_canal()
        dispatch_retry = self._dispatch_retry_minutes(status)
        if next_run is None:
            next_run = datetime.now().replace(microsecond=0) + (
                timedelta(minutes=dispatch_retry) if dispatch_retry else self.RETRY
            )
            if dispatch_retry:
                reason = ('等待通航步数' if '[通航步数不足]' in status
                          else '连续定位未确认' if status == '[地图位置未确认][等待复查]'
                          else '连续路线不可用' if status == '[未识别到蓝色目的地][等待复查]'
                          else '连续派遣失败')
                status += f'[{reason}，{dispatch_retry}分钟后复查]'
        self._set_schedule(next_run, status)
        return True
