import time

import cv2

from module.jiangnan.core import gestures
from module.base.button import Button
from module.jiangnan.activities import hot_spring_vision
from module.jiangnan.core.base import JiangnanBase
from module.jiangnan.core.frame import recognize_frame
from module.logger import logger
from module.jiangnan.assets import (
    INN_CRAFT_CHECK,
    INN_SPICE_CHECK,
    INN_EXIT_BUTTON,
    INN_EXIT_CONFIRM_CHECK,
    INN_EXIT_CONFIRM_BUTTON,
    GRAND_CANAL_ASSIGNEE_CHECK,
    GRAND_CANAL_ASSIGNEE_DISMISS,
    GRAND_CANAL_EXIT_BUTTON,
    GRAND_CANAL_PAGE_CHECK,
    GRAND_CANAL_EVENT_CHECK,
    GRAND_CANAL_BIG_ORDER_CHECK,
    PRODUCTION_IDLE_CHECK,
    BUILD_WAREHOUSE_BUTTON,
    WAREHOUSE_TITLE_CHECK,
    MAIN_BUILD_CHECK,
    MAIN_CHAT_CHECK,
    MAIN_TASK_CHECK,
)

class JiangnanUI(JiangnanBase):

    def shaoxing_trade_navigation(self):
        # Lazy import: the activity itself inherits the shared building/UI.
        from module.jiangnan.activities.shaoxing_trade_house import trade_navigation
        return recognize_frame(self.device, trade_navigation)

    def acknowledge_shaoxing_no_manager(self, timeout=3):
        # Re-read the exact notice/label on a fresh frame before one OK tap.
        page, point = self.shaoxing_trade_navigation()
        if page != 'no_manager' or point is None:
            return False
        self.device.screenshot()
        fresh_page, fresh = self.shaoxing_trade_navigation()
        if (fresh_page != page or fresh is None
                or max(abs(a - b) for a, b in zip(point, fresh)) > 8):
            return False
        cx, cy = fresh
        self.device.click(Button(area=(), color=(), button=(cx - 1, cy - 1, cx + 1, cy + 1),
                                 name='SHAOXING_TRADE_NO_MANAGER_OK'))
        deadline = time.time() + timeout
        while time.time() < deadline:
            self.device.sleep(.25)
            self.device.screenshot()
            page, _ = self.shaoxing_trade_navigation()
            if page in ('shop', 'close_stock_title', 'close_shelf_restock'):
                logger.info('Shaoxing no idle special resident notice closed; defer restocking')
                return True
        self.save_abnormal_screenshot('shaoxing_no_manager_unconfirmed')
        return False

    def leave_shaoxing_trade_house(self, timeout=35):
        deadline = time.time() + timeout
        sent = set()
        while time.time() < deadline:
            page, point = self.shaoxing_trade_navigation()
            if page == 'empty_purchase':
                if page in sent:
                    # The one acknowledgement is already sent. Observe the
                    # close animation under the original exit deadline.
                    self.device.sleep(.35)
                    self.device.screenshot()
                    continue
                sent.add(page)
                # The exact notice and unique OK were identified by the
                # shared reader. Refresh before one click, then observe anew.
                self.device.screenshot()
                fresh_page, fresh = self.shaoxing_trade_navigation()
                if fresh_page != page or fresh is None or point is None:
                    return False
                if max(abs(a - b) for a, b in zip(point, fresh)) > 8:
                    return False
                cx, cy = fresh
                self.device.click(Button(area=(), color=(), button=(cx-1, cy-1, cx+1, cy+1),
                    name='SHAOXING_TRADE_EMPTY_PURCHASE_OK'))
                self.device.sleep(.35)
                self.device.screenshot()
                continue
            if page == 'no_manager':
                if 'no_manager' in sent or not self.acknowledge_shaoxing_no_manager():
                    return False
                sent.add('no_manager')
                continue
            if page is None:
                identify = getattr(self, 'current_navigation_page', None)
                if callable(identify) and identify() == 'main':
                    return True
            elif (point is not None and page not in sent
                  and (page in ('accept', 'shop', 'exit') or page.startswith('close_'))):
                cx, cy = point
                self.device.click(Button(area=(), color=(),
                    button=(cx - 1, cy - 1, cx + 1, cy + 1),
                    name='SHAOXING_TRADE_NAV_' + page.upper()))
                sent.add(page)
            elif page == 'panel' and 'panel' not in sent:
                # Close one foreground panel, then require a fresh known page.
                # Do not keep pressing BACK through a slow city loading screen.
                self.device.press_back()
                sent.add('panel')
            self.device.sleep(.35)
            self.device.screenshot()
            if self.handle_startup_popup():
                continue
        self.save_abnormal_screenshot('shaoxing_trade_exit_unconfirmed')
        return False

    def is_restart_update_popup(self):
        from module.jiangnan.daily.login import restart_update_required
        from module.jiangnan.core.frame import recognize_frame
        return recognize_frame(self.device, restart_update_required)

    def is_grand_canal_event(self):
        # Event cards can cover the canal's map anchor while leaving enough
        # city-like red panels visible behind them to pass the main fallback.
        return any(self.appear(button, offset=(6, 6), similarity=0.80)
                   for button in (GRAND_CANAL_EVENT_CHECK, GRAND_CANAL_BIG_ORDER_CHECK))

    def is_grand_canal_assignee(self):
        # Other activities reuse the same 负责人 panel. Require the Canal's
        # blurred Locate button behind that panel to identify its owner.
        return (
            self.appear(GRAND_CANAL_ASSIGNEE_DISMISS, offset=(5, 5), similarity=0.78)
            and self.appear(GRAND_CANAL_ASSIGNEE_CHECK, offset=(5, 5), similarity=0.74)
        )

    def close_grand_canal_assignee(self):
        # A tap outside the selector cancels it without selecting a resident.
        self.device.click(GRAND_CANAL_ASSIGNEE_DISMISS)
        for _ in range(12):
            self.device.sleep(.25)
            self.device.screenshot()
            if (not self.is_grand_canal_assignee()
                    and self.appear(GRAND_CANAL_PAGE_CHECK, offset=(6, 6), similarity=0.78)):
                return True
        logger.warning('Grand Canal assignee selector did not close')
        self.save_abnormal_screenshot('grand_canal_assignee_exit_timeout')
        return False

    def hot_spring_visible(self):
        return recognize_frame(self.device, hot_spring_vision.visible)

    def leave_hot_spring(self, timeout=8):
        """Close tuning if present, then close the spring and verify the city."""
        deadline = time.monotonic() + timeout
        last_control = None
        last_click = 0
        main_frames = 0
        while time.monotonic() < deadline:
            if self.handle_startup_popup():
                main_frames = 0
            elif self.hot_spring_visible():
                main_frames = 0
                button = hot_spring_vision.close_control(self.device.image)
                if button is not None and (
                    button.name != last_control or time.monotonic() - last_click >= 1.5
                ):
                    self.device.click(button)
                    last_control = button.name
                    last_click = time.monotonic()
            elif self.is_unobstructed_main():
                main_frames += 1
                if main_frames >= 2:
                    logger.info('Hot spring closed; city map confirmed')
                    return True
            else:
                main_frames = 0
            self.device.sleep(.25)
            self.device.screenshot()
        logger.warning('Hot spring exit timed out before the city map was confirmed')
        self.save_abnormal_screenshot('hot_spring_exit_timeout')
        return False

    def city_detail_panel(self):
        """Check the warehouse title first. Both panels have a view button."""
        image = self.device.image
        if not PRODUCTION_IDLE_CHECK.match(image, offset=(5, 5), similarity=.88):
            return None
        if WAREHOUSE_TITLE_CHECK.match(image, offset=(5, 5), similarity=.88):
            return 'warehouse'
        if BUILD_WAREHOUSE_BUTTON.match(image, offset=(5, 5), similarity=.85):
            return 'production_idle'
        return None

    def is_city_production_panel(self):
        return self.city_detail_panel() == 'production_idle'

    def post_station_page(self):
        from module.jiangnan.post_station.vision import page

        if self.city_detail_panel():
            return 'unknown'
        station = recognize_frame(self.device, page)
        if station == 'characters':
            # The 负责人 header is also used by allocation/production. The
            # station requires a character and never offers direct dispatch.
            from module.jiangnan.assets import ALLOCATION_DIRECT_START_BUTTON
            if ALLOCATION_DIRECT_START_BUTTON.match(self.device.image, offset=(18, 18), similarity=.82):
                return 'unknown'
        return station

    def leave_post_station(self, timeout=90):
        """Recover an interrupted expedition without buying stamina or using BACK."""
        from module.jiangnan.post_station.vision import page

        def click(x, y, name):
            self.device.click(Button(area=(), color=(), button=(x-3, y-3, x+3, y+3), name=name))

        deadline = time.monotonic() + timeout
        loading = False
        last_click = 0
        main_frames = 0
        unknown_since = None
        while time.monotonic() < deadline:
            self.device.screenshot()
            # Returning from an expedition can trigger offline tax income.
            # Use the shared handler so receipts are recorded before dismissal.
            handle_popup = getattr(self, 'handle_startup_popup', None)
            if callable(handle_popup) and handle_popup():
                main_frames = 0
                logger.info('Popup handled while leaving post station; recheck city')
                continue
            current = recognize_frame(self.device, page)
            if current == 'unknown':
                # Closing an allocation assignee can expose the resource
                # list. Hand it back to normal BACK navigation immediately.
                from module.jiangnan.assets import ALLOCATION_RESOURCE_CHECK
                if (self.device.image is not None
                        and ALLOCATION_RESOURCE_CHECK.match(self.device.image, offset=(3, 3), similarity=.90)):
                    logger.info('Allocation resource page confirmed after closing assignee')
                    return False
                identify = getattr(self, 'current_navigation_page', None)
                navigation_page = identify() if callable(identify) else None
                if navigation_page not in (None, 'unknown', 'main') and not (
                        navigation_page.startswith('post_station_')):
                    logger.warning(f'Post station recovery reached another page: {navigation_page}')
                    return False
                if (navigation_page == 'main'
                        or (not callable(identify) and self.is_in_main())):
                    unknown_since = None
                    main_frames += 1
                    if main_frames >= 2:
                        return True
                else:
                    main_frames = 0
                    if unknown_since is None:
                        unknown_since = time.monotonic()
                    elif not loading and time.monotonic() - unknown_since >= 5:
                        logger.warning('Post station recovery lost its page; defer safely')
                        self.save_abnormal_screenshot('post_station_recovery_unknown')
                        return False
                self.device.sleep(.5)
                continue
            unknown_since = None
            main_frames = 0
            if loading:
                self.device.sleep(.5)
                continue
            if time.monotonic() - last_click < 1:
                self.device.sleep(.25)
                continue
            if current == 'exit':
                click(816, 494, 'POST_STATION_RECOVER_RETURN_CITY')
                loading = True
            elif current == 'field':
                click(1220, 635, 'POST_STATION_RECOVER_LEAVE')
            elif current == 'exhausted':
                click(1020, 610, 'POST_STATION_RECOVER_DISMISS')
            elif current in ('list', 'characters', 'maps', 'overview', 'craft'):
                click(1145, 520, 'POST_STATION_RECOVER_CLOSE')
            last_click = time.monotonic()
            self.device.sleep(.4)
        self.save_abnormal_screenshot('post_station_recovery_timeout')
        return False

    def log_check(self, name, value, interval=2.0):
        """记录高频状态检测；变化立即写，同值按间隔限频。"""
        now = time.time()
        states = getattr(self, '_jiangnan_check_log_state', None)
        if states is None:
            states = {}
            self._jiangnan_check_log_state = states
        previous = states.get(name)
        if (
            previous is None
            or previous[0] != value
            or now - previous[1] >= interval
        ):
            logger.attr(name, value)
            states[name] = (value, now)

    def _main_navigation_panels(self):
        from module.jiangnan.recognition.controls import navigation
        image = self.device.image
        if image is None or not image.size:
            return []
        from module.jiangnan.core.frame import recognize_frame
        return list(recognize_frame(self.device, navigation))

    def _main_navigation_visible(self):
        """动态识别右下主导航，兼容不同城市导致的固定模板失配。"""
        return len(self._main_navigation_panels()) >= 3

    def find_main_build_navigation_button(self):
        """在右下导航最左侧面板核对原生营造图标。"""
        panels = self._main_navigation_panels()
        if len(panels) < 3:
            return None
        left, top, width, height = panels[0]
        from module.jiangnan.recognition.icon_library import ui_icon
        import cv2
        panel = self.device.image[top:top+height, left:left+width]
        if cv2.minMaxLoc(cv2.matchTemplate(panel, ui_icon('main_build'), cv2.TM_CCOEFF_NORMED))[1] < .80:
            return None
        return Button(
            area=(),
            color=(),
            button=(
                left + max(8, width // 5),
                top + max(18, height // 6),
                left + width - max(8, width // 5),
                top + height - max(14, height // 7),
            ),
            name='MAIN_BUILD_NAVIGATION_DYNAMIC',
        )

    def jiangnan_drag(
        self, p1, p2, name, hold_duration=0.2,
        swipe_duration=None, swipe_speed=None, swipe_min_distance=0,
        swipe_linear=True, travel_scale=1.0,
    ):
        """通用列表按距离变速直拖，显式校准的手势沿用原有速度曲线。"""
        ease = (
            swipe_duration is None and swipe_speed is None
            and swipe_linear and swipe_min_distance == 0
            and self.device.config.Emulator_ControlMethod in ('MaaTouch', 'minitouch', 'nemu_ipc')
        )
        distance = (
            (float(p2[0]) - float(p1[0])) ** 2
            + (float(p2[1]) - float(p1[1])) ** 2
        ) ** 0.5
        if swipe_duration is None:
            # 1280×720 下约一至四行。保留短拖起步时间，长拖限制平均速度。
            swipe_duration = (min(1.8, max(0.55, round((0.4 + distance / 800) * travel_scale, 2)))
                              if ease else 1.8)
        if swipe_speed is None:
            swipe_speed = max(
                0.1,
                distance / max(float(swipe_duration) * 100.0, 1.0),
            )
        logger.info(
            f'Jiangnan drag: {p1} -> {p2}, '
            f'move={swipe_duration}s/speed={swipe_speed:.3f}px-per-10ms, '
            f'min_step={swipe_min_distance}px, linear={swipe_linear}, ease={ease}, '
            f'hold={hold_duration}s, name={name}'
        )
        gestures.move(
            self.device, p1, p2,
            point_random=(0, 0, 0, 0),
            swipe_duration=swipe_duration,
            swipe_speed=swipe_speed,
            swipe_min_distance=swipe_min_distance,
            swipe_linear=swipe_linear,
            swipe_ease=ease,
            hold_duration=hold_duration,
            name=name,
        )

    @staticmethod
    def anchored_area(anchor, area):
        """把参考坐标区域移动到已识别页面锚点的实时位置。"""
        dx = int(anchor.button[0] - anchor._button[0])
        dy = int(anchor.button[1] - anchor._button[1])
        x1, y1, x2, y2 = area
        return x1 + dx, y1 + dy, x2 + dx, y2 + dy

    @staticmethod
    def anchored_button(anchor, target, name=None, inset=0):
        """按已识别锚点的实时偏移生成点击区域。"""
        dx = int(anchor.button[0] - anchor._button[0])
        dy = int(anchor.button[1] - anchor._button[1])
        x1, y1, x2, y2 = JiangnanUI.anchored_area(
            anchor, target._button,
        )
        x1 += inset
        y1 += inset
        x2 -= inset
        y2 -= inset
        if x2 <= x1 or y2 <= y1:
            raise ValueError(f'Invalid anchored button inset: {target}')
        button = Button(
            area=(),
            color=(),
            button=(x1, y1, x2, y2),
            name=name or f'{target.name}_ANCHORED',
        )
        logger.info(
            f'Anchored button: {target.name}, offset=({dx}, {dy}), '
            f'button={button.button}'
        )
        return button

    def is_inn_exit_confirm(self):
        """Require the inn-specific question and its affirmative action."""
        return (
            self.appear(INN_EXIT_CONFIRM_CHECK, offset=(12, 12), similarity=0.85)
            and self.appear(INN_EXIT_CONFIRM_BUTTON, offset=(12, 12), similarity=0.85)
        )

    def is_in_inn(self):
        """Two unique labels distinguish the inn from similar red menus."""
        return (
            self.appear(INN_CRAFT_CHECK, offset=(8, 8), similarity=0.85)
            and self.appear(INN_SPICE_CHECK, offset=(8, 8), similarity=0.85)
        )

    def leave_inn(self, timeout=45):
        """Click return once, await the question, then confirm city arrival.

        Never issue BACK during the delayed question or city loading screen.
        A timeout leaves the current screen untouched for inspection.
        """
        # Returning from the inn reloads the same city in ordinary map mode.
        from module.jiangnan.core.foundation_session import reset_foundation
        reset_foundation(self.device)
        deadline = time.time() + timeout
        requested = False
        confirmed = False
        main_frames = 0
        while time.time() < deadline:
            self.device.screenshot()
            if getattr(self, 'handle_network_timeout_popup', lambda: False)():
                return False
            if self.is_inn_exit_confirm():
                if not confirmed:
                    target = self.anchored_button(
                        INN_EXIT_CONFIRM_BUTTON, INN_EXIT_CONFIRM_BUTTON,
                        name='INN_LEAVE_CONFIRMED',
                    )
                    self.device.click(target)
                    confirmed = True
                main_frames = 0
            elif self.is_in_inn():
                if not requested and not confirmed:
                    if not self.appear(INN_EXIT_BUTTON, offset=(8, 8), similarity=0.85):
                        return False
                    self.device.click(INN_EXIT_BUTTON)
                    requested = True
                main_frames = 0
            else:
                if getattr(self, 'handle_startup_popup', lambda: False)():
                    main_frames = 0
                    self.device.sleep(0.3)
                    continue
                identify = getattr(self, 'current_navigation_page', None)
                page = identify() if callable(identify) else None
                if page == 'main' or (page is None and self.is_in_main()):
                    main_frames += 1
                    if main_frames >= 2:
                        logger.info('Returned from inn to city main')
                        return True
                else:
                    main_frames = 0
            self.device.sleep(0.4)
        logger.warning('Inn exit timed out while waiting for confirmation or city')
        self.save_abnormal_screenshot('inn_exit_timeout')
        return False

    def is_in_main(self):

        if getattr(self, 'is_restart_update_popup', lambda: False)():
            self.log_check('MainCheck', False)
            return False
        # Exclude special maps before either static or dynamic city checks.
        if (getattr(self, 'hot_spring_visible', lambda: False)()
                or getattr(self, 'is_inn_exit_confirm', lambda: False)()
                or getattr(self, 'is_in_inn', lambda: False)()
                or getattr(self, 'post_station_page', lambda: 'unknown')() != 'unknown'
                or getattr(self, 'shaoxing_trade_navigation', lambda: (None, None))()[0] is not None
                or getattr(self, 'is_grand_canal_event', lambda: False)()
                or self.appear(GRAND_CANAL_PAGE_CHECK, offset=(6, 6), similarity=0.78)):
            self.log_check('MainCheck', False)
            return False

        chat = self.appear(
            MAIN_CHAT_CHECK,
            offset=(4, 4),
            similarity=0.85
        )
        build = False
        task = False
        if chat:
            build = self.appear(
                MAIN_BUILD_CHECK,
                offset=(4, 4),
                similarity=0.85
            )
            if not build:
                task = self.appear(
                    MAIN_TASK_CHECK,
                    offset=(4, 4),
                    similarity=0.85
                )

        self.log_check('MainBuildCheck', build)
        self.log_check('MainChatCheck', chat)
        self.log_check('MainTaskCheck', task)

        if getattr(self, '_is_canal_overlay', lambda: False)():
            self.log_check('MainCheck', False)
            return False
        result = chat and (build or task)
        if not result:
            result = self._main_navigation_visible()
            if result:
                logger.info('Jiangnan main page recognized by navigation panels')

        self.log_check('MainCheck', result)

        return result

    def is_unobstructed_main(self):
        """要求主界面可操作，而非仅看到遮罩后方的导航按钮。"""
        identify = getattr(self, 'current_navigation_page', None)
        if callable(identify):
            return identify() == 'main'
        return self.is_in_main()

    def ui_goto_main(self, max_back=10, foreground_verified=False):
        """
        尝试从当前普通游戏页面返回城市主界面。

        Returns:
            bool:
                True  - 成功回到主界面
                False - 无法返回
        """

        logger.hr('JIANGNAN GOTO MAIN')

        back_count = 0
        page_checks = 0
        identify = getattr(self, 'current_navigation_page', None)
        while page_checks < max_back * 5 + 30:
            page_checks += 1

            # 每一轮只截一次图
            self.device.screenshot()

            if getattr(self, 'is_restart_update_popup', lambda: False)():
                from module.jiangnan.daily.login import stop_for_restart_update
                stop_for_restart_update(self)

            if getattr(self, 'is_grand_canal_assignee', lambda: False)():
                if not self.close_grand_canal_assignee():
                    return False
                continue

            station = getattr(self, 'post_station_page', lambda: 'unknown')()
            if station != 'unknown':
                if self.leave_post_station():
                    return True
                from module.jiangnan.assets import ALLOCATION_RESOURCE_CHECK
                if ALLOCATION_RESOURCE_CHECK.match(self.device.image, offset=(3, 3), similarity=.90):
                    continue
                if not callable(identify) or identify() != 'grand_canal':
                    return False

            # 先清理覆盖在主界面按钮之上的模态弹窗，尤其是居民事件
            # 面板；否则后方导航按钮会让 is_in_main() 误判为 True。
            if self.handle_startup_popup():
                logger.info('Popup handled while returning to main')
                login_deadline = getattr(self, '_login_deadline', 0)
                wait_main = getattr(self, 'wait_until_main', None)
                if login_deadline and callable(wait_main):
                    return wait_main(timeout=max(1, login_deadline - time.time()))
                self.device.sleep(0.2)
                continue

            if getattr(self, 'hot_spring_visible', lambda: False)():
                return self.leave_hot_spring()

            page = identify() if callable(identify) else None

            if (page is not None and page.startswith('shaoxing_trade_')):
                return self.leave_shaoxing_trade_house()

            # 已经在主界面，不做任何点击
            if page == 'main' or (
                page is None and self.is_in_main()
            ):
                logger.info(
                    f'Arrived at main, back_count={back_count}'
                )
                return True

            # Recognized game pages already prove foreground. For an unknown
            # frame, reuse ensure_ready's verification until the next BACK.
            if page in ('unknown', None) and not foreground_verified:
                if not self.app_is_running_recoverable():
                    logger.warning('Jiangnan is not running')
                    return False
                foreground_verified = True

            # 已经达到最大返回次数
            if back_count >= max_back:
                break

            if page in ('inn', 'inn_exit_confirm'):
                return self.leave_inn()

            if page == 'grand_canal' and self.appear(
                GRAND_CANAL_EXIT_BUTTON, offset=(6, 6), similarity=0.75,
            ):
                logger.info('Leave Grand Canal before returning to city main')
                self.device.click(GRAND_CANAL_EXIT_BUTTON)
                # 离开大运河会重新加载城市。加载页不响应页面识别，
                # 此时连续 BACK 会直接把游戏退出到模拟器桌面。
                for _ in range(45):
                    self.device.sleep(1.0)
                    self.device.screenshot()
                    if self.handle_startup_popup():
                        logger.info(
                            'Popup handled after leaving Grand Canal'
                        )
                        continue
                    loaded_page = identify() if callable(identify) else None
                    if loaded_page == 'main' or (
                        loaded_page is None and self.is_in_main()
                    ):
                        logger.info(
                            f'Arrived at main after Grand Canal exit, '
                            f'back_count={back_count}'
                        )
                        return True
                    if loaded_page not in ('unknown', 'grand_canal', None):
                        break
                else:
                    logger.warning(
                        'Grand Canal exit stayed on loading or unknown page; '
                        'stop before pressing BACK'
                    )
                    return False
                continue

            logger.info(
                f'Not in main, press BACK '
                f'({back_count + 1}/{max_back})'
            )

            self.device.press_back()
            back_count += 1
            foreground_verified = False
            # Observe the transition instead of sleeping 2s and then making
            # another ~5s foreground query. A known main frame finishes early.
            changed_page = None
            for _ in range(10):
                self.device.sleep(0.2)
                self.device.screenshot()
                if self.handle_startup_popup():
                    changed_page = None
                    continue
                if getattr(self, 'hot_spring_visible', lambda: False)():
                    return self.leave_hot_spring()
                following = identify() if callable(identify) else None
                if following == 'main' or (
                    following is None and self.is_in_main()
                ):
                    logger.info(f'Arrived at main, back_count={back_count}')
                    return True
                if following not in ('unknown', None, page):
                    if following == changed_page:
                        break
                    changed_page = following
                else:
                    changed_page = None

        logger.warning(
            f'Failed to goto main after {back_count} BACK presses'
        )

        return False
