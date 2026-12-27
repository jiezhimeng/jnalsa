import time
import re
import cv2
import numpy as np

from module.jiangnan.core import gestures
from module.jiangnan.core.app import JiangnanApp
from module.jiangnan.core.city_metadata import KNOWN_CITIES
from module.jiangnan.assets import (
    CITY_MAP_BUTTON,
    CITY_OVERVIEW_BUTTON,
    CITY_LIST_CHECK,
    CITY_TYPE_ALL_BUTTON,
    CITY_LIST_SLOTS,
    CITY_PANEL_CHECK,
    CITY_SEAL_BUTTON,
    MAP_DISPLAY_MENU_CHECK,
    FARM_IDLE_CHECK,
    FARM_WORKING_CHECK,
    PRODUCTION_IDLE_CHECK,
    PRODUCTION_WORKING_CHECK,
    WAREHOUSE_TITLE_CHECK,
    BUILD_TITLE_CHECK,
    GRAND_CANAL_PAGE_CHECK,
    GRAND_CANAL_SINAN_TASK_CHECK,
    GRAND_CANAL_COMPASS_CHECK,
    GRAND_CANAL_SINAN_REWARD,
    GRAND_CANAL_SINAN_OVERFLOW_CHECK,
    TRANSPORT_ARRIVAL_PROMPT_CHECK,
    TRANSPORT_GO_LABEL_CHECK,
    TRANSPORT_GO_BUTTON,
)
from module.jiangnan.recognition.ocr import Ocr
from module.jiangnan.recognition.resource_layout import (
    PAGE_CITY,
    ResourceLayoutManager,
)
from module.logger import logger

from module.base.button import Button
from module.base.utils import crop


# 府印与城市的明确对应关系由用户提供；只接受四字完整匹配。
CITY_SEAL_TO_CITY = {
    '应天府印': '应天府',
    '苏州府印': '苏州府',
    '杭州府印': '杭州府',
    '松江府印': '松江府',
    '鸡鸣山印': '鸡鸣山',
    '徽州府印': '徽州府',
    '扬州府印': '扬州府',
    '绍兴府印': '绍兴府',
    '宁波府印': '宁波府',
    '江宁县印': '江宁县',
    '白雪镇印': '白雪镇',
    '棕影岛印': '棕影岛',
    '龙宫之印': '龙宫',
    '椰子岛印': '椰子岛',
}

CITY_SEAL_CHARACTER_AREAS = (
    (15, 496, 69, 551), (73, 496, 128, 551),
    (15, 553, 69, 609), (73, 553, 128, 609),
)

CITY_LIST_COLUMN_X = (253, 703)
CITY_LIST_ROW_STEP = 130
CITY_LIST_SAFE_Y = (226, 667)

class JiangnanCity(JiangnanApp):

    def __init__(self, config, device=None, task=None):

        super().__init__(
            config=config,
            device=device,
            task=task
        )

        from module.jiangnan.core.foundation_session import foundation_session
        self._building_search_session = foundation_session(self.device)
        self.city_layout = ResourceLayoutManager(config)
        self._city_list_reset_seq = 0
        self._city_list_search_seq = 0
        self.city_seal_ocr = Ocr(
            [Button(area=area, color=(), button=area,
                    name=f'CITY_SEAL_CHARACTER_{index}')
             for index, area in enumerate(CITY_SEAL_CHARACTER_AREAS)],
            lang='cnocr', name='CITY_SEAL_CHARACTERS',
        )

    # ========================================================
    # Page recognition
    # ========================================================

    def find_city_map_button(self):
        """
        在城市菜单中搜索“大地图”按钮。

        按钮数量变化时，大地图可能左右移动，
        所以使用较大的横向 offset。
        """

        result = self.appear(
            CITY_MAP_BUTTON,
            offset=(80, 12),
            similarity=0.85
        )

        self.log_check(
            'CityMapButtonCheck',
            result
        )

        return result

    def is_city_panel(self):
        result = self.appear(
            CITY_PANEL_CHECK,
            offset=(5, 5),
            similarity=0.85
        )

        self.log_check(
            'CityPanelCheck',
            result
        )

        return result

    def is_map_display_menu(self):
        # 匹配菜单内固定文字，避开右侧随选项状态变化的勾选标记。
        # 左栏增加入口时，菜单与齿轮一同下移，按钮沿用菜单文字的实测偏移。
        return self.appear(MAP_DISPLAY_MENU_CHECK, offset=(-6, -6, 6, 100), similarity=0.87)

    def handle_city_map_overlays(self, *, keep_city_panel=False):
        """准备操作地图时，收起遮挡地图的左侧面板。"""
        if self.is_map_display_menu():
            logger.info('Close map display menu using the gear button')
            self.device.click(MAP_DISPLAY_MENU_CHECK)
        elif not keep_city_panel and self.is_city_panel():
            now = time.monotonic()
            if now - getattr(self, '_city_panel_close_time', float('-inf')) < 1.2:
                # The seal is a toggle. Do not turn the panel back on
                # while the last click is still taking effect.
                self.device.sleep(0.35)
                return True
            logger.info('Close city panel using the city seal')
            self.device.click(self.find_city_seal_button() or CITY_SEAL_BUTTON)
            self._city_panel_close_time = now
        else:
            self._city_panel_close_time = float('-inf')
            return False
        self.device.sleep(0.35)
        return True

    def is_world_map(self):
        """
        是否在大地图。
        """

        result = self.appear(
            CITY_OVERVIEW_BUTTON,
            offset=(5, 5),
            similarity=0.90
        )

        self.log_check(
            'WorldMapCheck',
            result
        )

        return result

    def is_city_list(self):
        """
        是否在“城镇与运输”列表。
        """

        result = self.appear(
            CITY_LIST_CHECK,
            offset=(3, 3),
            similarity=0.90
        )

        self.log_check(
            'CityListCheck',
            result
        )

        return result

    def _is_canal_overlay(self):
        if getattr(self, 'is_grand_canal_event', lambda: False)():
            return True
        return any(self.appear(button, offset=(5, 5), similarity=0.80)
                   for button in (GRAND_CANAL_SINAN_TASK_CHECK,
                                  GRAND_CANAL_COMPASS_CHECK,
                                  GRAND_CANAL_SINAN_REWARD,
                                  GRAND_CANAL_SINAN_OVERFLOW_CHECK))

    def current_navigation_page(self):
        """识别当前导航页面；调用者负责先更新截图和处理弹窗。"""
        def identified(page):
            self.log_check('JiangnanNavigationPage', page)
            return page

        for check, page in (
            ('is_network_timeout_popup', 'network_popup'),
            ('is_restart_update_popup', 'restart_update_required'),
            ('hot_spring_visible', 'hot_spring'),
            ('is_grand_canal_assignee', 'grand_canal_assignee'),
        ):
            detect = getattr(self, check, None)
            if detect and detect():
                return identified(page)
        detail = getattr(self, 'city_detail_panel', lambda: None)()
        if detail:
            return identified(detail)
        station = getattr(self, 'post_station_page', lambda: 'unknown')()
        if station != 'unknown':
            return identified('post_station_' + station)
        trade = getattr(self, 'shaoxing_trade_navigation', lambda: (None, None))()[0]
        if trade is not None:
            return identified('shaoxing_trade_' + trade)
        if getattr(self, 'is_inn_exit_confirm', lambda: False)():
            page = 'inn_exit_confirm'
        elif getattr(self, 'is_in_inn', lambda: False)():
            page = 'inn'
        elif getattr(self, '_is_canal_overlay', lambda: False)():
            page = 'grand_canal_overlay'
        elif self.is_city_list():
            page = 'city_list'
        elif self.is_world_map():
            page = 'world_map'
        elif self.is_city_panel():
            page = 'city_panel'
        elif self.is_map_display_menu():
            page = 'map_display_menu'
        elif self.appear(
            GRAND_CANAL_PAGE_CHECK, offset=(6, 6), similarity=0.78,
        ):
            page = 'grand_canal'
        elif self.is_in_main():
            # 生产弹窗等页面后方仍能看到主导航，不能因此认为主界面
            # 已可操作。只在主导航命中时检查这些遮挡它的面板。
            panel_checks = (
                ('production_working', PRODUCTION_WORKING_CHECK),
                ('farm_working', FARM_WORKING_CHECK),
                ('warehouse', WAREHOUSE_TITLE_CHECK),
                ('production_idle', PRODUCTION_IDLE_CHECK),
                ('farm_idle', FARM_IDLE_CHECK),
                ('build', BUILD_TITLE_CHECK),
            )
            page = next((name for name, button in panel_checks
                         if self.appear(button, offset=(96 if button is PRODUCTION_WORKING_CHECK else 4, 4),
                                        similarity=0.88)),
                        'main')
        else:
            page = 'unknown'
        return identified(page)

    # ========================================================
    # Utility
    # ========================================================

    @staticmethod
    def normalize_city_name(name):
        """
        去掉 OCR 中可能出现的空格、符号等。
        只保留中文字符。
        """

        if not name:
            return ''

        return ''.join(
            re.findall(
                r'[\u4e00-\u9fff]+',
                str(name)
            )
        )

    def read_city_names(self, areas=None):
        """
        OCR 当前列表中的地点名称，
        并使用合法地点词典进行纠错。
        """

        # 一次处理当前截图的全部名称格；滑动中的单城核对可传入实测区域。
        if areas is None:
            from module.jiangnan.recognition.city_labels import aligned_overview_areas
            areas = aligned_overview_areas(self.device.image, [slot.area for slot in CITY_LIST_SLOTS])
        city_images = [crop(self.device.image, area) for area in areas]

        from module.jiangnan.recognition.city_labels import read_names
        names = [name for name, _ in read_names(city_images)]
        logger.attr('CityNames', names)
        return names

    def match_city_ocr(self, target):
        """在当前城镇列表截图中一次 OCR 定位目标城市。"""
        match = self._city_match_from_names(self.normalize_city_name(target), self.read_city_names())
        logger.attr('CityOcrMatch', f'{target}: {None if match is None else match[:2]}')
        return match

    @staticmethod
    def _city_match_from_names(target, names):
        indices = [i for i, name in enumerate(names[:len(CITY_LIST_SLOTS)]) if name == target]
        if len(indices) != 1:
            return None
        x1, y1, x2, y2 = CITY_LIST_SLOTS[indices[0]].area
        return (x1 + x2) // 2, (y1 + y2) // 2, 1.0

    def goto_city_panel(self, timeout=8, *, _from_main=False):
        """
        主界面 -> 城市菜单。
        """

        logger.hr(
            'JIANGNAN CITY PANEL'
        )

        # Only propagate a main page just checked by the enclosing route.
        # The fresh panel and seal checks before clicking still run below.
        page = 'main' if _from_main else None
        if not _from_main:
            self.device.screenshot()
            if not self.handle_startup_popup(keep_city_panel=True):
                page = self.current_navigation_page()
        if page == 'city_panel':
            logger.info('City panel is already open')
            return True

        # A fresh, recognized city map already proves the game is ready.
        # Avoid the slow foreground/package probe on every building search.
        if page != 'main' and not self.ensure_ready():

            logger.warning(
                'Unable to prepare main page'
            )

            return False

        # 城市面板不会遮住主界面识别锚点，因此 ensure_ready() 在面板已
        # 打开时也会成功。这里必须先判断当前状态；旧逻辑会再次点击城市
        # 印章把面板关掉，随后世界地图、地基等入口便会连锁识别失败。
        self.device.screenshot()
        if _from_main and self.handle_startup_popup(keep_city_panel=True):
            # This action invalidates the outer page check. Re-enter once
            # through the ordinary readiness path, without the shortcut.
            return self.goto_city_panel(timeout=timeout)
        if self.is_city_panel():
            logger.info('City panel is already open')
            return True

        logger.info(
            'Click current city seal'
        )

        seal = self.find_city_seal_button()
        if seal is None:
            # ensure_ready 已确认处于主界面；部分城市印章被红点、文字
            # 或边缘裁切拆成多个连通域时，使用主界面的校准入口兜底。
            logger.warning(
                'Current city seal was not recognized; use calibrated fallback'
            )
            seal = Button(
                area=(), color=(), button=(62, 570, 92, 625),
                name='CITY_SEAL_BUTTON_FALLBACK',
            )
        self.device.click(seal)
        click_count = 1
        last_click = time.time()

        from module.jiangnan.core.frame import transition_delays
        delays = transition_delays(0.4, self.device)
        deadline = time.time() + timeout

        while time.time() < deadline:

            self.device.screenshot()

            # 网络故障可以在点击府印后才弹出，遮住城市面板的识别区。
            # 此时继续重点击府印只会耗尽本轮重试。
            if self.handle_startup_popup(keep_city_panel=True):
                logger.info('Popup handled while opening city panel')
                deadline = time.time() + timeout
                click_count = 0
                last_click = 0
                continue

            if self.is_city_panel():

                logger.info(
                    'City panel arrived'
                )

                return True

            if click_count < 3 and time.time() - last_click >= 2:
                seal = self.find_city_seal_button()
                # A tax popup can swallow the initial click. The gear may
                # obscure the seal border while all four characters remain.
                if (seal is None and click_count == 0 and self.is_unobstructed_main()
                        and self.read_current_city_from_seal()):
                    seal = Button(area=(), color=(), button=(62, 570, 92, 625),
                                  name='CITY_SEAL_AFTER_POPUP')
                if seal is not None:
                    click_count += 1
                    last_click = time.time()
                    logger.info(
                        f'Retry recognized city seal: {click_count}/3'
                    )
                    self.device.click(seal)

            self.device.sleep(next(delays))

        logger.warning(
            'City panel timeout'
        )
        self.save_abnormal_screenshot('city_panel_timeout')

        return False

    def find_city_seal_button(self):
        from module.jiangnan.recognition.controls import boxes, fit
        image = self.device.image
        matches = boxes(image, (0, 450, 180, 720), [(126, 214), (120, 190), (120, 172)],
                        'city_seal', 52)
        for x, y, r, b in matches:
            patch = image[y:b, x:r]
            if x < 32 and fit(patch, 'city_seal') + 10 < fit(patch, 'wide_off'):
                center_x, center_y = (x+r)//2, (y+b)//2
                break
        else:
            # An overlay may cover the top left corner. Verify the remaining
            # native rim and require the seal suffix at its registered position.
            from module.jiangnan.recognition.icon_library import ui_icon
            from module.jiangnan.recognition.text import read_lines, seal_glyph
            ref = ui_icon('city_seal')
            mask = np.zeros(ref.shape[:2], np.uint8)
            mask[30:-10, :7] = mask[30:-10, -7:] = 1
            mask[-7:] = mask[:7, 68:110] = 1
            roi = image[483:714, 4:145]
            if any(a < b for a, b in zip(roi.shape, ref.shape)):
                return None
            error, _, (dx, dy), _ = cv2.minMaxLoc(cv2.matchTemplate(
                roi, ref, cv2.TM_SQDIFF, mask=mask))
            if error > 36**2 * 3 * mask.sum():
                return None
            x, y = 4+dx, 483+dy
            glyph = image[y+61:y+117, x+62:x+117]
            if read_lines([seal_glyph(glyph)], {'印'})[0][0] != '印':
                return None
            center_x, center_y = x+62, y+107
        return Button(
            area=(), color=(),
            button=(center_x - 10, center_y - 10,
                    center_x + 10, center_y + 10),
            name='CITY_SEAL_BUTTON_DYNAMIC',
        )

    def read_current_city_from_seal(self, *, defer_unknown=False):
        """Read the complete four-character seal and map it to a city."""
        image = self.device.image
        from module.jiangnan.core.foundation_session import note_city
        if image is None or image.shape[0] < 610 or image.shape[1] < 130:
            if not defer_unknown:
                note_city(self.device, None)
            return None
        from module.jiangnan.recognition.text import seal_glyph
        crops = []
        for x1, y1, x2, y2 in CITY_SEAL_CHARACTER_AREAS:
            patch = image[y1:y2, x1:x2]
            crops.append(seal_glyph(patch))
        raw = self.city_seal_ocr.ocr(crops, direct_ocr=True)
        if not isinstance(raw, list) or len(raw) != 4:
            if not defer_unknown:
                note_city(self.device, None)
            return None
        chars = [self.normalize_city_name(value) for value in raw]
        simplified = str.maketrans('寧應蘇雞鳴揚興縣鎮島龍宮', '宁应苏鸡鸣扬兴县镇岛龙宫')
        if (chars[0].translate(simplified) not in {seal[0] for seal in CITY_SEAL_TO_CITY}
                and all(len(ch) == 1 for ch in chars[1:])
                and ''.join(chars[1:]).translate(simplified) in {seal[1:] for seal in CITY_SEAL_TO_CITY}):
            # The foundation gear overlaps the first seal character. Require
            # two reads of its visible part, never infer it from the suffix.
            from module.jiangnan.recognition.text import read_scored
            import cv2
            face = crops[0][::2, ::2]
            variants = [cv2.copyMakeBorder(face[cut:], 5, 5, 4, 4,
                                           cv2.BORDER_CONSTANT, value=255)
                        for cut in ((10, 14) if chars[0] else (16, 18))]
            (a, sa), (b, sb) = read_scored(variants)
            if len(a) == 1 and a == b and max(sa, sb) >= .90 and min(sa, sb) >= .80:
                chars[0] = a
        if any(len(value) != 1 for value in chars):
            if not defer_unknown:
                note_city(self.device, None)
            logger.attr('CitySealCharacters', f'{raw!r} -> uncertain')
            return None
        # OCR may return traditional characters even for simplified seals.
        # Preserve the exact four-character match after script normalization.
        seal_text = ''.join(chars).translate(simplified)
        # Observed repeatedly after entering 棕影岛 from its verified city card.
        if seal_text == '标影岛印':
            seal_text = '棕影岛印'
        city = CITY_SEAL_TO_CITY.get(seal_text)
        if not city and defer_unknown:
            return None
        note_city(self.device, city)
        activity = getattr(getattr(self, 'config', None), '_jiangnan_activity', None)
        if activity is not None:
            activity.note_city(city)
        logger.attr('CitySealCharacters', f'{raw!r} -> {city or "uncertain"}')
        return city

    def goto_world_map(self, timeout=10, retry_route=True, *, _from_main=False):
        """
        城市菜单 -> 大地图。
        """

        from module.jiangnan.core.foundation_session import reset_foundation
        reset_foundation(self.device)
        logger.hr(
            'JIANGNAN WORLD MAP'
        )

        def retry_from_main():
            if not retry_route:
                return False
            logger.warning('Retry complete world-map route once')
            return self.ui_goto_main() and self.goto_world_map(
                timeout=timeout, retry_route=False,
            )

        page = 'main' if _from_main else None
        if not _from_main:
            self.device.screenshot()
            if not self.handle_startup_popup(keep_city_panel=True):
                page = self.current_navigation_page()
        if page == 'world_map':
            logger.info('Already on world map')
            return True
        if page == 'city_list':
            # Back from the overview normally reveals the map directly.
            # Verify the resulting frame before accepting this shortcut.
            self.device.press_back()
            self.device.sleep(0.4)
            self.device.screenshot()
            if self.current_navigation_page() == 'world_map':
                logger.info('Returned directly from city list to world map')
                return True

        if not self.goto_city_panel(_from_main=page == 'main'):
            return False

        logger.info(
            'Find world map button'
        )

        for attempt in range(2):
            if attempt:
                self.device.sleep(0.35)
            self.device.screenshot()
            if self.handle_startup_popup(keep_city_panel=True):
                self.device.screenshot()
            if self.is_world_map():
                return True
            if self.is_city_panel() and self.find_city_map_button():
                break
        else:
            logger.warning('World map button not found after resampling city panel')
            self.save_abnormal_screenshot('world_map_button_missing', interval=60)
            return retry_from_main()

        logger.info(
            'Click world map'
        )

        # appear() 已把模板的实时偏移写入 CITY_MAP_BUTTON。把点击区域
        # 收窄到识别结果中心，避免在竖向长按钮的透明边缘随机落点。
        def click_recognized_map_button():
            x1, y1, x2, y2 = CITY_MAP_BUTTON.button
            center_x = (x1 + x2) // 2
            center_y = (y1 + y2) // 2
            self.device.click(Button(
                area=(), color=(),
                button=(center_x - 10, center_y - 10,
                        center_x + 10, center_y + 10),
                name='CITY_MAP_BUTTON_DYNAMIC',
            ))

        click_recognized_map_button()
        click_count = 1
        last_click = time.time()

        from module.jiangnan.core.frame import transition_delays
        delays = transition_delays(0.5, self.device)
        deadline = time.time() + timeout

        while time.time() < deadline:

            self.device.screenshot()

            # Verify the page again after handling the popup. Keep the
            # original deadline and retry budget even if popups recur.
            if self.handle_startup_popup(keep_city_panel=True):
                logger.info('Popup handled while opening world map; recheck page')
                continue

            if self.is_world_map():

                logger.info(
                    'World map arrived'
                )

                return True

            # 游戏偶尔吞掉第一次点击。只有城市面板仍在时才重新识别并
            # 点击，防止加载过程中误触大地图上的其他区域。
            if click_count < 3 and time.time() - last_click >= 2:
                if self.is_city_panel() and self.find_city_map_button():
                    click_count += 1
                    last_click = time.time()
                    logger.info(
                        f'Retry recognized world map button: {click_count}/3'
                    )
                    click_recognized_map_button()

            self.device.sleep(next(delays))

        logger.warning(
            'World map timeout'
        )
        # 点击大地图后城市面板偶尔直接关闭，却没有进入地图，原来的
        # “仅当城市面板仍在”重试无法恢复。完整回主界面重走一次。
        return retry_from_main()

    def _select_all_city_types_if_needed(self):
        # The selected tab has a pale background and red text. The other
        # two have solid red backgrounds. Avoid reselecting an active tab.
        from module.jiangnan.recognition.controls import fit
        def selected(x):
            patch = self.device.image[74:113, x:x+86]
            return fit(patch, 'tab_outline') < fit(patch, 'tab_off')
        if selected(803) and not selected(895) and not selected(988):
            return
        logger.info('Set city type to ALL')
        self.device.click(self.anchored_button(
            CITY_LIST_CHECK, CITY_TYPE_ALL_BUTTON,
            name='CITY_TYPE_ALL_BUTTON_DYNAMIC', inset=5,
        ))
        self.device.sleep(0.8)
        self.device.screenshot()

    def goto_city_list(self, timeout=10):
        """
        大地图 -> 城镇总览。
        """

        logger.hr(
            'JIANGNAN CITY LIST'
        )

        # 运输状态会连续读取多个城市/船位。已经在城镇列表时直接复用，
        # 不能先退回主界面再重新走一遍大地图。
        self.device.screenshot()
        page = 'unknown'
        if not self.handle_startup_popup(keep_city_panel=True):
            page = self.current_navigation_page()
        if page == 'city_list':
            logger.info('Already in city list')
            self._select_all_city_types_if_needed()
            return True

        if page != 'world_map' and not self.goto_world_map(_from_main=page == 'main'):
            return False

        logger.info(
            'Click city overview'
        )

        self.device.screenshot()
        if not self.appear(
            CITY_OVERVIEW_BUTTON,
            offset=(24, 24),
            similarity=0.82,
        ):
            logger.warning('City overview button not found')
            return False

        self.device.click(
            CITY_OVERVIEW_BUTTON
        )

        from module.jiangnan.core.frame import transition_delays
        delays = transition_delays(0.5, self.device)
        deadline = time.time() + timeout

        while time.time() < deadline:

            self.device.screenshot()

            if self.is_city_list():

                logger.info(
                    'City list arrived'
                )

                self._select_all_city_types_if_needed()
                return True

            self.device.sleep(next(delays))

        logger.warning(
            'City list timeout'
        )

        return False

    def city_list_reset_top(self):
        """快速向下划四行；从列表任意位置一次必定到达顶部。"""
        logger.hr('CITY LIST RESET TOP')
        self._city_list_reset_seq += 1
        control_name = f'CITY_LIST_TO_TOP_{self._city_list_reset_seq:04d}'
        gestures.move(self.device, (570, 190), (570, 630), name=control_name, swipe=0.1, delay=0.4)
        return True

    def city_list_reset_bottom(self):
        """向上拖四行；从列表任意位置一次必定到达底部。"""
        logger.hr('CITY LIST RESET BOTTOM')
        self._city_list_reset_seq += 1
        control_name = f'CITY_LIST_TO_BOTTOM_{self._city_list_reset_seq:04d}'
        self.jiangnan_drag(
            (570, 630),
            (570, 190),
            name=control_name,
        )
        self.device.sleep(0.8)
        return True

    def match_visible_city(self, target, similarity=.82):
        from module.jiangnan.recognition.city_labels import visible_cities
        return visible_cities(self.device, similarity).get(self.normalize_city_name(target))

    def click_city_match(self, match):
        """
        根据城市名称识别位置，
        点击对应的城市卡片。
        """

        x, y, score = match

        # 城市名称上方约 45 px 是城市卡片主体
        click_x = int(x)
        click_y = int(y - 45)

        logger.info(
            f'Click matched city ({click_x}, {click_y})'
        )

        # ALAS Device.click() 需要 Button 对象，
        # 不能直接传 (x, y) tuple
        click_button = Button(
            area=(),
            color=(),
            button=(
                click_x - 10,
                click_y - 10,
                click_x + 10,
                click_y + 10,
            ),
            name='CITY_MATCH_CLICK',
        )

        self.device.click(
            click_button
        )

    def refresh_city_list_layout(self):
        """Read both ends of the overview and save a layout with a verified overlap."""
        if not self.is_city_list() or not self.city_list_reset_top():
            return None, []
        self.device.screenshot()
        if not self.is_city_list():
            return None, []
        top = self.read_city_names()
        if not self.city_list_reset_bottom():
            return None, top
        self.device.screenshot()
        if not self.is_city_list():
            return None, []
        bottom = self.read_city_names()
        top_positions = {name: divmod(i, 2) for i, name in enumerate(top) if name in KNOWN_CITIES}
        bottom_positions = {name: divmod(i, 2) for i, name in enumerate(bottom) if name in KNOWN_CITIES}
        if (sum(name in KNOWN_CITIES for name in top) != len(top_positions)
                or sum(name in KNOWN_CITIES for name in bottom) != len(bottom_positions)):
            logger.warning('City names are ambiguous; keep saved positions')
            return None, bottom

        overlap = top_positions.keys() & bottom_positions.keys()
        shifts = {top_positions[name][0] - bottom_positions[name][0] for name in overlap}
        if not overlap and set(KNOWN_CITIES) <= (top_positions.keys() | bottom_positions.keys()):
            # An event card can push the four-row boundary views apart.
            # Calibrate both against the same intermediate screenshot.
            shift = self._bridge_city_list_boundaries(top_positions, bottom_positions)
            if shift is None:
                return None, []
        elif (len(overlap) < 2 or len(shifts) != 1
                or any(top_positions[name][1] != bottom_positions[name][1] for name in overlap)):
            logger.warning('City list overlap unconfirmed; keep saved positions')
            return None, bottom
        else:
            shift = shifts.pop()
            if not 0 < shift < len(CITY_LIST_SLOTS) // 2:
                logger.warning(f'City list boundary did not move as expected: rows={shift}')
                return None, bottom
        observed = {
            **top_positions,
            **{name: (row + shift, column) for name, (row, column) in bottom_positions.items()},
        }
        # A profile that has yet to unlock Coconut Island can still relearn
        # the original city layout.
        required_cities = set(KNOWN_CITIES) - {'椰子岛'}
        if (not required_cities.issubset(observed)
                or len(set(observed.values())) != len(observed)):
            logger.warning('City names are incomplete or ambiguous; keep saved positions')
            return None, bottom
        if observed != self.city_layout.load(PAGE_CITY):
            self.city_layout.replace_layout(PAGE_CITY, observed)
        return observed, bottom

    def _bridge_city_list_boundaries(self, top_positions, bottom_positions):
        bottom_before = self._city_list_origin(bottom_positions)
        if bottom_before is None:
            return None
        self.jiangnan_drag(
            (570, 300), (570, 570), swipe_duration=0.65,
            name='CITY_LIST_VERIFY_BOUNDARY_OVERLAP',
        )
        self.device.sleep(0.5)
        self.device.screenshot()
        top_y = self._city_list_origin(top_positions)
        bottom_y = self._city_list_origin(bottom_positions)
        if not self.city_list_reset_bottom():
            return None
        self.device.screenshot()
        bottom_after = self._city_list_origin(bottom_positions)
        rows_in_view = len(CITY_LIST_SLOTS) // 2
        if (None in (top_y, bottom_y, bottom_after)
                or abs(bottom_after - bottom_before) > 15
                or abs(bottom_y - top_y - rows_in_view * CITY_LIST_ROW_STEP) > 15):
            logger.warning('City list boundary distance unconfirmed; keep saved positions')
            return None
        return rows_in_view

    def find_city(self, target, max_swipes=10):
        """Recover from a stale city table and verify the target on the final frame."""
        target = self.normalize_city_name(target)
        observed, names = self.refresh_city_list_layout()
        match = self._city_match_from_names(target, names)
        if match is not None:
            return match
        if observed is not None:
            match = self.find_city_by_layout(target)
            if match is not None:
                return match
        if not self.is_city_list():
            return None
        match = self.match_visible_city(target, similarity=0.90)
        if self._is_clickable_city_match(match):
            return match
        if not self.city_list_reset_top():
            return None
        self.device.screenshot()
        if self.is_city_list():
            return self.match_city_ocr(target)
        return None

    def _city_list_origin(self, configured):
        """Infer the on-screen Y of global row zero from visible city names."""
        from module.jiangnan.recognition.city_labels import overview_origin
        return overview_origin(self.device, configured, CITY_LIST_COLUMN_X, CITY_LIST_ROW_STEP)

    @staticmethod
    def _is_clickable_city_match(match):
        return (match is not None and CITY_LIST_SAFE_Y[0] <= match[1] <= CITY_LIST_SAFE_Y[1]
                and min(abs(match[0] - x) for x in CITY_LIST_COLUMN_X) <= 32)

    def find_city_by_layout(self, target, max_moves=8):
        """From the current viewport, move only as far as the target row."""
        target = self.normalize_city_name(target)
        layout = self.city_layout.load(PAGE_CITY)
        position = layout.get(target)
        if position is None:
            return None

        row, column = position
        visited = {}
        for move in range(max_moves + 1):
            if not self.is_city_list():
                return None
            origin = self._city_list_origin(layout)
            if origin is None and move:
                self.device.sleep(0.25)
                self.device.screenshot()
                if self.is_city_list():
                    origin = self._city_list_origin(layout)
            if origin is None:
                return None
            target_y = round(origin + row * CITY_LIST_ROW_STEP)
            x = CITY_LIST_COLUMN_X[column]
            if CITY_LIST_SAFE_Y[0] <= target_y <= CITY_LIST_SAFE_Y[1]:
                match = self.match_visible_city(target)
                if (self._is_clickable_city_match(match)
                        and abs(match[0] - x) <= 32 and abs(match[1] - target_y) <= 16):
                    return match
                area = (x - 47, target_y - 18, x + 47, target_y + 18)
                if self.read_city_names([area]) == [target]:
                    return x, target_y, 1.0
                return None

            state = round(origin / 20)
            if move == max_moves or visited.get(state, 0) >= 2:
                break
            visited[state] = visited.get(state, 0) + 1
            delta = target_y - 435
            start_y = 610 if delta > 0 else 195
            distance = min(390, abs(delta))
            end_y = start_y - distance if delta > 0 else start_y + distance
            logger.attr('CityListTargetOffset', f'{target}, center_y={target_y}, drag={start_y}->{end_y}')
            self.jiangnan_drag(
                (570, start_y), (570, end_y), swipe_duration=0.65,
                name='CITY_LIST_TOWARD_TARGET',
            )
            self.device.sleep(0.4)
            self.device.screenshot()
        return None

    def locate_city(self, target):
        """直接选取可见城市；需要滑动时先校准当前视图。"""
        target = self.normalize_city_name(target)

        # 五列目的地页无需按两列总览布局滚动。
        if not self.is_city_list():
            match = self.match_visible_city(target)
            if match is not None:
                logger.info(
                    f'City found directly on non-overview page: {target}'
                )
                return match
            logger.warning(
                f'City not found on non-overview page: {target}'
            )
            return None

        match = self.match_visible_city(target, similarity=0.90)
        if self._is_clickable_city_match(match):
            logger.info(f'City visible on current list: {target}')
            return match

        match = self.find_city_by_layout(target)
        if match is not None:
            return match

        logger.warning(f'City list position could not be verified: {target}; relearn layout')
        return self.find_city(target)

    def _retry_city_entry_from_list(self, target):
        """Retry only when the same city card remains visible in the overview."""
        if not self.is_city_list():
            return False
        match = self.match_visible_city(target)
        if match is None and hasattr(self, 'locate_city'):
            # A tap during list inertia may leave a different set of cities
            # visible. Reacquire the named card instead of reusing coordinates.
            match = self.locate_city(target)
        if match is None:
            return False
        if hasattr(self, '_is_clickable_city_match'):
            if not self._is_clickable_city_match(match):
                return False
            self.device.sleep(.25)
            self.device.screenshot()
            if not self.is_city_list():
                return False
            fresh = self.match_visible_city(target)
            if (not self._is_clickable_city_match(fresh)
                    or abs(fresh[1] - match[1]) > 10 or abs(fresh[0] - match[0]) > 10):
                return False
            # Try the lower half of this same card, just above its name.
            match = (fresh[0], fresh[1] + 23, fresh[2])
        logger.info(f'Retry unresponsive city card: {target}')
        self.click_city_match(match)
        return True

    def wait_city_arrival(self, timeout=30, go_clicked_at=None, city_target=None):
        """
        点击目标城市以后等待新城市加载。

        注意：
        加载阶段不允许使用 BACK。

        可能出现：
            税课司
            其他已知奖励弹窗

        统一交给 handle_startup_popup()。
        """

        # Also covers direct transport jumps and returns from the trade house.
        from module.base.task_status import report_city
        report_city(None)
        from module.jiangnan.core.foundation_session import reset_foundation
        reset_foundation(self.device)
        logger.hr(
            'WAIT CITY ARRIVAL'
        )

        deadline = time.time() + timeout
        go_retries = 0
        last_go_retry = go_clicked_at or 0
        go_prompt_frames = 0
        city_retries = 0
        last_city_retry = time.time()
        next_foreground_check = time.time() + 5.0
        from module.jiangnan.core.frame import FrameMotion
        motion = FrameMotion()
        main_frames = 0
        grace_used = False
        last_loading_at = None
        popup_rounds = 0

        while True:
            if time.time() >= deadline:
                if grace_used:
                    break
                from module.jiangnan.daily.login import detect_login_screen
                state, _ = detect_login_screen(getattr(self.device, 'image', None))
                # The progress bar can fade to a blank frame just before
                # the city or its tax popup appears at the deadline.
                if state == 'game_loading':
                    grace = 45
                elif state is None and last_loading_at is not None and time.time() - last_loading_at <= 5:
                    grace = 8
                else:
                    break
                # Extend time only. Never reset click limits or foreground checks.
                logger.info(f'City loading transition; allow one bounded {grace}s grace')
                grace_used = True
                deadline = time.time() + grace

            self.device.screenshot()

            changing = motion.changed(getattr(self.device, 'image', None))

            # 运输提示框的首次“前往”点击偶尔被游戏吞掉。只在标题和
            # 按钮文字同时可见时重试，避免把其他“提示”框当作运输框。
            if (self.appear(
                TRANSPORT_ARRIVAL_PROMPT_CHECK,
                offset=(3, 3), similarity=0.88,
            ) and self.appear(
                TRANSPORT_GO_LABEL_CHECK,
                offset=(4, 4), similarity=0.88,
            )):
                go_prompt_frames += 1
                main_frames = 0
                # Allow the same transition window after every click, including
                # the last retry, before judging the prompt to be stuck.
                if go_prompt_frames >= 2 and time.time() - last_go_retry >= 1.5:
                    if go_retries >= 3:
                        logger.warning('Transport go prompt remained after three retries')
                        return False
                    button = self.anchored_button(
                        TRANSPORT_ARRIVAL_PROMPT_CHECK,
                        TRANSPORT_GO_BUTTON,
                        name='TRANSPORT_GO_BUTTON_RETRY', inset=12,
                    )
                    logger.info(f'Retry transport go button: {go_retries + 1}/3')
                    self.device.click(button)
                    go_retries += 1
                    go_prompt_frames = 0
                    last_go_retry = time.time()
                self.device.sleep(0.4)
                continue
            go_prompt_frames = 0

            # 弹窗后方可能仍满足主界面检测条件，所以先处理弹窗。
            self._tax_popup_city_hint = city_target
            popup_started = time.time()
            previous_city_wait = getattr(self, '_city_arrival_wait_active', False)
            self._city_arrival_wait_active = True
            self._city_loading_frame = None
            try:
                popup_handled = self.handle_startup_popup()
                loading = (self._city_loading_frame is not None
                           and self._city_loading_frame is self.device.image)
                if loading:
                    last_loading_at = time.time()
            finally:
                self._city_loading_frame = None
                self._tax_popup_city_hint = None
                self._city_arrival_wait_active = previous_city_wait
            if popup_handled:
                main_frames = 0
                # Login and content updates have independent deadlines. A
                # stuck ordinary popup must not extend the city wait forever.
                if not getattr(self, '_login_deadline', 0):
                    popup_rounds += 1
                    if popup_rounds >= 10:
                        logger.warning('City switching blocked by repeated popups')
                        self.save_abnormal_screenshot('city_switch_popup_limit')
                        return False

                logger.info(
                    'Popup handled during '
                    'city switching'
                )

                self.device.sleep(0.5)

                # Receipt OCR and ledger persistence can take longer than the
                # loading timeout. Charge only loading time to this deadline.
                popup_elapsed = max(0.0, time.time() - popup_started)
                deadline += popup_elapsed
                last_city_retry += popup_elapsed
                next_foreground_check += popup_elapsed

                continue

            # ========================================
            # 新城市已经进入
            # ========================================
            if not loading and self.is_unobstructed_main():
                # Without the former slow package query, the first frame can
                # still be transitioning. Confirm the new city on two frames.
                main_frames = 1 if changing else main_frames + 1
                if main_frames < 2:
                    self.device.sleep(0.2)
                    continue

                logger.info(
                    'New city main page arrived'
                )

                return True
            main_frames = 0

            if (not loading and city_target is not None and city_retries < 2
                    and time.time() - last_city_retry >= 4.0
                    and self._retry_city_entry_from_list(city_target)):
                city_retries += 1
                last_city_retry = time.time()
                self.device.sleep(0.4)
                continue

            # ========================================
            # 其余状态视为加载中
            # 不按 BACK，不乱点
            # ========================================
            if time.time() >= next_foreground_check:
                if not self.app_is_running_recoverable():
                    logger.warning('Jiangnan left foreground during city switching')
                    return False
                next_foreground_check = time.time() + 10.0
            # Probe loading frames more often without shortening the two
            # clear-main confirmations or changing retry deadlines.
            self.device.sleep(.10 if changing else (.2 if loading else .3))

        logger.warning(
            'City switching timeout'
        )

        self.save_abnormal_screenshot('city_switch_timeout')

        return False

    def switch_city(self, target):
        """
        切换到指定城市。
        """

        target = self.normalize_city_name(
            target
        )

        def on_arrival():
            from module.jiangnan.core.foundation_session import note_city
            note_city(self.device, target)
            config = getattr(self, 'config', None)
            if getattr(config, '_jiangnan_visit_key', None):
                from module.jiangnan.logistics.unknown_inventory import retry_on_visit
                return retry_on_visit(self, target)
            return True

        logger.hr(
            f'JIANGNAN SWITCH CITY: {target}',
            level=0
        )

        from module.jiangnan.core.frame import capture_if_needed
        capture_if_needed(self.device)
        main = self.is_in_main()
        if main and getattr(self, 'is_map_display_menu', lambda: False)():
            if self.handle_city_map_overlays(keep_city_panel=True):
                self.device.screenshot()
                main = self.is_unobstructed_main()
        returning = getattr(self.device, '_jiangnan_foundation_city', None) == target
        if not main and returning:
            # After closing a selector the city controls slide in late.
            # Only retry unknown frames. A cached city never proves arrival.
            for _ in range(2):
                if self.current_navigation_page() != 'unknown':
                    break
                self.device.sleep(.20)
                self.device.screenshot()
                main = self.is_unobstructed_main()
                if main:
                    break
        if main:
            current = (self.read_current_city_from_seal(defer_unknown=True)
                       if returning else self.read_current_city_from_seal())
            if returning and not current:
                # Main controls can reappear before the seal stops sliding.
                self.device.sleep(.28)
                self.device.screenshot()
                if self.is_unobstructed_main():
                    current = self.read_current_city_from_seal()
                else:
                    from module.jiangnan.core.foundation_session import reset_foundation
                    reset_foundation(self.device)
            if current == target:
                logger.info(f'Already in {target}; skip city navigation')
                return on_arrival()
            if current and getattr(getattr(self, 'config', None), '_jiangnan_visit_key', None):
                # 借用离城前已识别的城印，补扫后继续原定行程。
                from module.jiangnan.logistics.unknown_inventory import retry_in_current_city
                if not retry_in_current_city(self, current):
                    return False

        # ========================================
        # 1. 主界面 -> 城镇列表
        # ========================================

        from module.jiangnan.core.foundation_session import reset_foundation
        reset_foundation(self.device)
        if not self.goto_city_list():

            logger.warning(
                'Unable to open city list'
            )

            return False

        # 先用辅助信息从列表当前停留位置确定方向和距离。只有页面位置
        # 无法校准或配置位置失效时，才回顶部执行完整兜底搜索。
        match = self.locate_city(target)

        if match is None:

            try:
                self.device.image_save(
                    'jiangnan_city_not_found.png'
                )
            except Exception:
                pass

            return False

        logger.info(
            f'Switch to city: {target}'
        )

        self.click_city_match(
            match
        )

        # ========================================
        # 5. 等待城市加载
        # ========================================

        if not self.wait_city_arrival(city_target=target):

            logger.warning(
                f'Failed to enter city: {target}'
            )

            return False

        logger.info(
            f'City switching completed: {target}'
        )

        activity = getattr(getattr(self, 'config', None), '_jiangnan_activity', None)
        if activity is not None:
            activity.note_city(target)
        # The selected list entry and completed arrival establish the city.
        # Seal OCR is only an aid before navigation, never an arrival gate.
        return on_arrival()
