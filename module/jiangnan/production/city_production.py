import time
from collections import Counter
from datetime import datetime, timedelta

import numpy as np

from module.base.button import Button
from module.config.config import TaskEnd
from module.exception import (
    GameBugError, GameNotRunningError, GamePageUnknownError,
    GameStuckError, GameTooManyClickError, RequestHumanTakeover, ScriptError,
)
from module.jiangnan.assets import (
    BUILDING_SEARCH_CLEAR_BUTTON,
    BUILDING_SEARCH_PAGE_CHECK,
)
from module.jiangnan.support.auxiliary_schedule import record_scan_result
from module.jiangnan.core.building import BuildingResultOcr
from module.jiangnan.core.city_metadata import (
    CITY_KEY_TO_NAME, PRODUCTION_TASK_TO_CITY_KEY, production_task_for_facility,
)
from module.jiangnan.production.farm_production import JiangnanFarmProduction
from module.jiangnan.logistics.inventory_state import JiangnanInventoryState
from module.jiangnan.production.multi_product_production import (
    JiangnanMultiProductProduction,
)
from module.jiangnan.production.production import JiangnanProduction
from module.jiangnan.production.production_state import cached_production_group
from module.jiangnan.recognition.resource_layout import page_config, production_layout_page
from module.logger import logger


class JiangnanCityProduction(JiangnanFarmProduction):
    """进入一座城市一次，并连续处理该城全部已启用生产设施。"""

    RETRY = timedelta(minutes=10)
    IDLE_RETRY = timedelta(hours=24)
    TASK_TO_CITY_KEY = PRODUCTION_TASK_TO_CITY_KEY
    PRODUCTION_FILTER_BUTTON = (884, 620, 934, 661)
    PRODUCTION_FILTER_CHECKBOX = (499, 180, 536, 216)
    PRODUCTION_FILTER_RESET = (439, 588, 617, 641)
    PRODUCTION_FILTER_CONFIRM = (660, 588, 837, 641)
    PRODUCTION_GRID_X = (400, 555, 712, 868, 1025)

    def __init__(self, config, device=None, task_name=None):
        self.city_task = task_name or getattr(config, 'command', None)
        self.city_key = self.TASK_TO_CITY_KEY.get(self.city_task)
        if self.city_key is None:
            raise ValueError(
                f'Unknown Jiangnan city production task: {self.city_task!r}'
            )
        self.city = CITY_KEY_TO_NAME[self.city_key]
        self._production_city_empty = False
        self._production_visual_unreliable = False
        super().__init__(config=config, device=device)
        # JiangnanCity already owns the shared auxiliary-layout manager under
        # city_layout.  Keep the resource-oriented alias used by this module.
        self.resource_layout = self.city_layout

    @staticmethod
    def _facility_definitions():
        yield '农田', JiangnanFarmProduction.TASK, JiangnanFarmProduction
        for task, facility in JiangnanProduction.TASK_FACILITIES.items():
            yield facility, task, JiangnanProduction
        for task, facility in JiangnanMultiProductProduction.TASK_FACILITIES.items():
            yield facility, task, JiangnanMultiProductProduction

    @classmethod
    def facilities_for_task(cls, city_task):
        city_key = cls.TASK_TO_CITY_KEY[city_task]
        for definition in cls._facility_definitions():
            if production_task_for_facility(city_key, definition[1]) == city_task:
                yield definition

    def _facility_enabled(self, task):
        return bool(self.config.cross_get(
            keys=f'{task}.ProductionFacilitySettings.Enable',
            default=False,
        ))

    def _current_config(self, key, default=None):
        """读取本轮尚未提交的配置，避免设施扫描与到期判断使用不同状态。"""
        if key in self.config.modified:
            return self.config.modified[key]
        return self.config.cross_get(keys=key, default=default)

    def _record_layout_scan(self, enable_city_task):
        scanned_at = datetime.now().replace(microsecond=0)
        record_scan_result(self.config.modified, 'production', self.city_key, True, scanned_at)
        if enable_city_task:
            self.config.modified[f'{self.city_task}.Scheduler.Enable'] = True

    def _layout_has_confirmed_no_facilities(self):
        key, _ = page_config(production_layout_page(self.city))
        return self._current_config(key) == '无生产设施'

    @staticmethod
    def _facility_group(task):
        return f'city_facility_{task}'

    def _city_paths(self, runner, task):
        if isinstance(runner, JiangnanMultiProductProduction):
            key = runner._production_key
        elif isinstance(runner, JiangnanProduction):
            key = runner._production_key
        else:
            key = runner._farm_key
        legacy_status = key(self.city_key, 'Status')
        legacy_next_run = key(self.city_key, 'NextRun')
        base = f'{self.city_task}.{self._facility_group(task)}'
        return (
            f'{base}.Enable',
            f'{base}.Status',
            f'{base}.NextRun',
            legacy_status,
            legacy_next_run,
        )

    def _sync_facility_switches(self, layout, previous_layout=None):
        """共享新扫描结果，读取缓存时只更新当前任务的设施。"""
        facilities = {self._facility_from_label(label) for label in layout}
        previous = {
            self._facility_from_label(label) for label in previous_layout or ()
        }
        discovered = {}
        now = datetime.now().replace(microsecond=0)
        for facility, task, _ in self._facility_definitions():
            value = facility in facilities
            city_task = production_task_for_facility(self.city_key, task)
            if city_task != self.city_task and previous_layout is None:
                continue
            base = f'{city_task}.{self._facility_group(task)}'
            if bool(self._current_config(f'{base}.Enable', False)) != value:
                self.config.modified[f'{base}.Enable'] = value
            if (previous_layout is not None and value and facility not in previous
                    and self._facility_enabled(task)):
                self.config.modified[f'{base}.NextRun'] = now
                discovered.setdefault(city_task, []).append(facility)
        for city_task, names in discovered.items():
            if self._current_config(f'{city_task}.Scheduler.Enable', False):
                key = f'{city_task}.Scheduler.NextRun'
                current = self._parse_time(self._current_config(key))
                self.config.modified[key] = min(current, now) if current else now
            logger.attr('ProductionFacilitiesDiscovered', f'{city_task}: {names}')

    def _new_runner(self, task, facility, runner_class):
        if runner_class is JiangnanFarmProduction:
            runner = runner_class(config=self.config, device=self.device)
        else:
            runner = runner_class(
                config=self.config,
                device=self.device,
                facility=facility,
                task_name=task,
            )
        return runner

    def _sync_facility_inventory(self, inventory_state, runner, facility, task, enable_key):
        """Skip the entire facility while maintained output stock is at 97%."""
        marker = self._auto_pause_marker(inventory_state, task)
        if marker is not None:
            self.config.modified[enable_key] = False
            status_key = enable_key.rsplit('.', 1)[0] + '.Status'
            self.config.modified[status_key] = (
                f'[{"/".join(marker.get("resources") or ())}][库存达到97%][已自动暂停]'
            )
            return
        if not bool(self._current_config(enable_key, default=True)):
            return
        products = getattr(runner, 'enabled_products', None)
        if products is None:
            products = getattr(runner, 'products', None) or (
                getattr(runner, 'resource', None) or getattr(runner, 'RESOURCE', None),
            )
        products = tuple(resource for resource in products if resource)
        if not products:
            return
        states = inventory_state.production_threshold_states(self.city, products)
        # Unknown quantities do not justify closing a facility. Multi-product
        # facilities remain runnable while any product still needs production.
        if len(states) != len(products) or not all(state is False for state in states.values()):
            return
        if inventory_state._pause_production_target(
                self.city, products, task, 'farm' if facility == '农田' else 'production',
                self.city_key, reason='库存达到97%'):
            self.config.modified[enable_key] = False
            self.config.modified[enable_key.rsplit('.', 1)[0] + '.Status'] = (
                f'[{"/".join(products)}][库存达到97%][已自动暂停]'
            )
            inventory_state.save()

    @staticmethod
    def _button(rect, name):
        return Button(area=(), color=(), button=rect, name=name)

    def _production_filter_active(self):
        """复用公共建筑搜索层的筛选状态识别。"""
        return self.building_search_filter_active(
            log_name='ProductionFilterState'
        )

    def _production_filter_dialog_open(self, require_reset=True):
        """Recognize dialog actions; reset can flash white after a click."""
        image = self.device.image
        if image is None or image.size == 0:
            return False
        from module.jiangnan.recognition.production_controls import filter_dialog
        return filter_dialog(image, require_reset)

    def _clear_production_filter(self):
        """复用公共建筑搜索层，保证生产筛选也从默认状态开始。"""
        return self.ensure_building_search_unfiltered(
            log_name='ProductionFilterState'
        )

    def _clear_production_search_text(self):
        for attempt in range(3):
            # 清除 X 时输入法可能仍盖住底部漏斗。先关输入法，避免
            # 后续筛选点击落在输入法上而脚本误以为弹窗没打开。
            try:
                _, keyboard_shown = self.device.u2.current_ime()
            except Exception:
                keyboard_shown = False
            if keyboard_shown:
                logger.info('Close keyboard before production search cleanup')
                self.device.press_back()
                self.device.sleep(0.3)
            if keyboard_shown or attempt:
                self.device.screenshot()
            else:
                from module.jiangnan.core.frame import capture_if_needed
                capture_if_needed(self.device)
            if not self.is_building_search_page():
                logger.warning('Production search page closed during text cleanup')
                return False
            if not self.appear(
                BUILDING_SEARCH_CLEAR_BUTTON, offset=(4, 4), similarity=0.82
            ):
                return True
            logger.info(
                f'Clear retained production building search text: '
                f'{attempt + 1}/3'
            )
            self.device.click(self.anchored_button(
                BUILDING_SEARCH_PAGE_CHECK,
                BUILDING_SEARCH_CLEAR_BUTTON,
                name='PRODUCTION_SEARCH_CLEAR',
            ))
            self.device.sleep(0.35)
        self.device.screenshot()
        cleared = not self.appear(
            BUILDING_SEARCH_CLEAR_BUTTON, offset=(4, 4), similarity=0.82
        )
        if not cleared:
            logger.warning('Production search text remains after clear retries')
        return cleared

    def _restore_unfiltered_search(self):
        """把搜索页恢复为无筛选、无搜索文字的默认状态。"""
        self.device.screenshot()
        # “没有满足当前筛选条件的建筑”出现时筛选弹窗不会自动关闭，
        # 此时先返回一次，才能回到没有 X 的普通搜索页。
        if self._production_city_empty:
            logger.info('Close empty production filter dialog')
            self.device.press_back()
            if not self._wait_search_page(timeout=5):
                logger.warning('Unable to close empty production filter dialog')
                return False
            self._production_city_empty = False
        if not self.is_building_search_page() and not self.goto_building_search():
            logger.warning('Unable to reopen search page for filter cleanup')
            return False
        if not self._clear_production_filter():
            return False
        if not self._clear_production_search_text():
            return False
        self.device.screenshot()
        clean = (
            self.is_building_search_page()
            and not self._production_filter_active()
        )
        logger.info(f'Production search page restored: clean={clean}')
        return clean

    def _open_production_results(self):
        """打开空搜索页，通过漏斗只显示当前城市的生产设施。"""
        self._production_empty_by_timeout = False
        if not self.goto_building_search():
            return False
        # goto_building_search verifies the filter on both new and reused pages.
        # 搜索页可能保留上一设施的文字。这里只清空，不打开输入法。
        if not self._clear_production_search_text():
            return False
        # The bottom edge of the funnel's old click box sometimes misses;
        # then the reset click closes search and the rest runs on the map.
        for attempt in range(3):
            self.device.click(self._button(
                (896, 626, 919, 649), 'PRODUCTION_FILTER_BUTTON'
            ))
            self.device.sleep(0.45)
            self.device.screenshot()
            if self._production_filter_dialog_open():
                break
            logger.warning(f'Production filter dialog did not open: {attempt + 1}/3')
            if not self.is_building_search_page():
                return False
        else:
            return False
        # 每次先重置，保证不会把上一次保留的“生产”反向取消，也不会
        # 混入功能/商业等其他类型。
        self.device.click(self._button(
            self.PRODUCTION_FILTER_RESET, 'PRODUCTION_FILTER_RESET'
        ))
        self.device.sleep(0.2)
        self.device.screenshot()
        # The reset button flashes white while pressed. The confirm button
        # remains red and identifies the dialog during that animation.
        if not self._production_filter_dialog_open(require_reset=False):
            logger.warning('Production filter dialog disappeared after reset')
            return False
        self.device.click(self._button(
            self.PRODUCTION_FILTER_CHECKBOX,
            'PRODUCTION_FILTER_CHECKBOX',
        ))
        self.device.sleep(0.25)
        self.device.click(self._button(
            self.PRODUCTION_FILTER_CONFIRM, 'PRODUCTION_FILTER_CONFIRM'
        ))
        confirmed_at = time.monotonic()
        deadline = confirmed_at + 8
        confirm_retried = False
        while time.monotonic() < deadline:
            self.device.sleep(0.2)
            self.device.screenshot()
            # 没有任何生产设施时游戏停留在筛选弹窗，并显示一条会移动
            # 后消失的浮动提示。优先用图片匹配，不再依赖短时文字 OCR。
            if self.is_building_search_no_result():
                self._production_city_empty = True
                logger.info(
                    f'No production facilities in city: {self.city}'
                )
                return None
            if self.is_building_search_page():
                logger.info('Production-only building list opened')
                return True
            # 无结果时筛选弹窗会保持打开；确认点击偶尔也会落空，
            # 因此复点一次，随后仍停留在弹窗才认定为空列表。
            if self._production_filter_dialog_open(require_reset=False):
                elapsed = time.monotonic() - confirmed_at
                if not confirm_retried and elapsed >= 1.0:
                    logger.info('Production filter remains open; retry confirm')
                    self.device.click(self._button(
                        self.PRODUCTION_FILTER_CONFIRM,
                        'PRODUCTION_FILTER_CONFIRM_RETRY',
                    ))
                    confirmed_at = time.monotonic()
                    confirm_retried = True
                elif confirm_retried and elapsed >= 1.25:
                    self._production_empty_by_timeout = True
                    self._production_city_empty = True
                    logger.info(
                        f'No production facilities in city: {self.city}; '
                        'filter dialog remained after confirm retry'
                    )
                    return None
        logger.warning('Production-only building list did not open')
        return False

    @classmethod
    def _visible_production_cells(cls, image, ys):
        from module.jiangnan.recognition.production_controls import production_labels
        hits = production_labels(image, cls.PRODUCTION_GRID_X)
        return sorted((row, column) for row, y in enumerate(ys)
                      for top, column in hits if abs(y-top) <= 10)

    def _read_production_rows(self, ys):
        """一次 OCR 当前页有名称条的格子，不逐个重新截图。"""
        cells = self._visible_production_cells(self.device.image, ys)
        rows = [[''] * len(self.PRODUCTION_GRID_X) for _ in ys]
        if not cells:
            return [[] for _ in ys]
        areas = [
            (self.PRODUCTION_GRID_X[column] - 70, ys[row],
             self.PRODUCTION_GRID_X[column] + 70, ys[row] + 35)
            for row, column in cells
        ]
        ocr = BuildingResultOcr()
        ocr.buttons = [
            Button(
                area=area, color=(), button=area,
                name=f'PRODUCTION_GRID_LABEL_{index + 1}',
            )
            for index, area in enumerate(areas)
        ]
        raw = ocr.ocr(self.device.image)
        if not isinstance(raw, list):
            raw = [raw]
        for (row, column), value in zip(cells, raw):
            label = self.normalize_building_name(value)
            # 绍兴的“珍馐”在浅色名称条上偶尔被 OCR 读成“珍体”。
            rows[row][column] = label.replace('珍体食肆', '珍馐食肆')
        for row in rows:
            while row and not row[-1]:
                row.pop()
        logger.attr('ProductionGridRows', rows)
        return rows

    @classmethod
    def _visible_production_label_ys(cls, image):
        from module.jiangnan.recognition.production_controls import production_labels
        groups = []
        for y, column in production_labels(image, cls.PRODUCTION_GRID_X):
            if not groups or y - groups[-1][0][0] > 10:
                groups.append([])
            groups[-1].append((y, column))
        # A single result can occupy the first column of the last row.
        return [int(np.median([y for y, _ in group])) for group in groups
                if len(group) > 1 or group[0][1] == 0]

    def _read_visible_production_rows(self):
        ys = self._visible_production_label_ys(self.device.image)
        if not ys:
            logger.warning('Production label rows not visible on current page')
            return [], []
        return ys, self._read_production_rows(ys=ys)

    def _production_row_offset(self, known_rows, visible):
        """用相同列的设施名匹配新旧画面的重叠行。"""
        scores = {}
        for current_index, current in enumerate(visible):
            for known_index, known in enumerate(known_rows):
                score = 0
                for column, actual in enumerate(current):
                    expected = known[column] if column < len(known) else ''
                    if not actual or not expected:
                        continue
                    if actual == expected:
                        score += 3
                    elif (self._facility_from_label(actual) is not None
                          and self._facility_from_label(actual)
                          == self._facility_from_label(expected)):
                        score += 1
                if score:
                    offset = known_index - current_index
                    scores[offset] = scores.get(offset, 0) + score
        if not scores:
            return None
        ranking = sorted(scores.items(), key=lambda item: item[1], reverse=True)
        if len(ranking) > 1 and ranking[0][1] == ranking[1][1]:
            logger.warning(f'Ambiguous production row overlap: {ranking}')
            return None
        return ranking[0][0]

    def _production_drag_x(self, visible=None):
        """Pick an actually occupied card column for the scroll gesture."""
        for values in reversed(list(visible or [])):
            for column, label in enumerate(values):
                if self._facility_from_label(label) is not None:
                    return self.PRODUCTION_GRID_X[column]
        return self.PRODUCTION_GRID_X[0]

    def _scroll_production_results(self, visible=None, upward=False):
        """短距离翻页；手势位移不参与行号或点击坐标计算。"""
        self._city_list_search_seq += 1
        drag_x = self._production_drag_x(visible)
        logger.attr(
            'ProductionVisualDrag',
            f'x={drag_x}, upward={upward}, re-detect rows after gesture',
        )
        # 设施行间距约 195px。175px 的手势可减少重复翻页，同时
        # 保留至少一行名称重叠；行号仍由画面内容而非位移计算。
        start, end = ((375, 550) if upward else (550, 375))
        self.jiangnan_drag(
            (drag_x, start), (drag_x, end),
            name=(
                f'PRODUCTION_GRID_SCROLL_'
                f'{self._city_list_search_seq:04d}'
            ),
        )
        self.device.sleep(0.65)

    def _scan_production_layout(self, enable_city_task=False):
        """按画面可见名称条逐页建立本城市设施辅助表。"""
        opened = self._open_production_results()
        if opened is None and self._production_city_empty:
            page = production_layout_page(self.city)
            if getattr(self, '_production_empty_by_timeout', False) and self.resource_layout.load(page):
                logger.warning('Production filter did not close, retaining known facilities')
                self._production_city_empty = False
                self._production_visual_unreliable = True
                return None
            self._sync_facility_switches({}, previous_layout={})
            self._record_layout_scan(enable_city_task)
            self.resource_layout.replace_status(page, '无生产设施')
            logger.info(f'Production layout is empty: city={self.city}')
            return {}
        if not opened:
            return None
        self.device.screenshot()
        visible_ys, visible = self._read_visible_production_rows()
        if not visible or not any(visible):
            self.save_abnormal_screenshot('production_rows_missing')
            self._production_visual_unreliable = True
            return None
        rows = list(visible)
        stalled_pages = 0
        # A short drag is only a page-turn request. All row positions and
        # global indices come from the next screenshot and name overlap.
        for page_index in range(24):
            last_row = rows[-1]
            visible_cells = self._visible_production_cells(
                self.device.image, visible_ys
            )
            occupied_columns = [
                column for visual_row, column in visible_cells
                if visual_row == len(visible) - 1
            ]
            if not occupied_columns:
                logger.warning('Production last row has no visible name bars')
                self.save_abnormal_screenshot('production_last_row_missing')
                self._production_visual_unreliable = True
                return None
            if any(column >= len(last_row) or not last_row[column]
                   for column in occupied_columns):
                logger.warning('Production last row has unreadable building names')
                self.save_abnormal_screenshot('production_names_unreadable')
                self._production_visual_unreliable = True
                return None
            # 底部刚露出的短行可能只有左侧名称条进入检测区域。
            # 先将这一行翻到画面中部，再据完整可见的名称条判断结尾。
            if max(occupied_columns) < 4 and visible_ys[-1] <= 460:
                break
            previous_ys = visible_ys
            self._scroll_production_results(visible=visible)
            self.device.screenshot()
            visible_ys, visible = self._read_visible_production_rows()
            if not visible:
                logger.warning('Lost production labels after page turn')
                self.save_abnormal_screenshot('production_labels_lost')
                self._production_visual_unreliable = True
                return None
            offset = self._production_row_offset(rows, visible)
            if offset is None or offset < 0 or offset > len(rows):
                logger.warning('Unable to anchor production page; discard partial scan')
                self.save_abnormal_screenshot('production_page_anchor_failed')
                self._production_visual_unreliable = True
                return None
            changed = False
            for index, values in enumerate(visible):
                target_row = offset + index
                if target_row >= len(rows):
                    if target_row != len(rows):
                        logger.warning('Production page has an unobserved row')
                        return None
                    rows.append(values)
                    changed = True
                else:
                    merged = list(rows[target_row])
                    if len(merged) < len(values):
                        merged.extend([''] * (len(values) - len(merged)))
                    for column, value in enumerate(values):
                        if value and merged[column] and merged[column] != value:
                            logger.warning(f'Conflicting production labels at {target_row}, {column}')
                            self._production_visual_unreliable = True
                            return None
                        if value and not merged[column]:
                            merged[column] = value
                            changed = True
                    while merged and not merged[-1]:
                        merged.pop()
                    rows[target_row] = merged
            logger.attr('ProductionGridAnchor',
                        f'offset={offset}, changed={changed}, page={page_index + 1}')
            stalled_pages = 0 if changed else stalled_pages + 1
            if stalled_pages >= 2 and visible_ys == previous_ys:
                # 列表滑到底时，最后一行可能固定在 y≈533，无法再被
                # 拖到 460 以上。两次翻页后名称和位置都不再变化，就以
                # 已验证可读的最后一行结束扫描并保存。
                break
        else:
            logger.warning('Production grid did not reach the end within 24 turns')
            return None

        # 筛选结果按从左到右连续排布。中间行或末行的非尾部出现
        # 空格，说明有名称条/OCR 漏读；不能据此关闭本城设施开关。
        for row_index, names in enumerate(rows):
            if (row_index < len(rows) - 1 and len(names) != 5) or \
                    any(not name for name in names):
                logger.warning(
                    f'Production row {row_index + 1} has unreadable cells; '
                    'keep existing layout'
                )
                self.save_abnormal_screenshot('production_row_incomplete')
                self._production_visual_unreliable = True
                return None

        unhandled = sorted({
            name
            for names in rows
            for name in names
            if name and self._facility_from_label(name) is None
        })
        if unhandled:
            logger.attr('ProductionFacilitiesWithoutAutomation', unhandled)
        entries = [
            (name, (row, column))
            for row, names in enumerate(rows)
            for column, name in enumerate(names)
            if name
        ]
        counts = Counter(name for name, _ in entries)
        seen = Counter()
        layout = {}
        for name, position in entries:
            seen[name] += 1
            # 未标等级的同名建筑会占多格，例如两个“印刷厂”。
            # 不能用原名作为字典键，否则后一个会覆盖前一个。
            label = (f'{name}第{seen[name]}座'
                     if counts[name] > 1 else name)
            layout[label] = position
        if not layout:
            logger.warning(f'No production buildings recognized in {self.city}')
            return None
        layout_page = production_layout_page(self.city)
        self._record_layout_scan(enable_city_task)
        self._sync_facility_switches(
            layout, previous_layout=self.resource_layout.load(layout_page),
        )
        self.resource_layout.replace_layout(layout_page, layout)
        logger.info(
            f'Production layout scanned: city={self.city}, '
            f'rows={len(rows)}, buildings={len(layout)}'
        )
        self._production_visual_unreliable = False
        return layout

    @staticmethod
    def _label_matches_facility(label, facility):
        label = str(label or '')
        if not label or facility not in label:
            return False
        # OCR 垃圾页经常把单个汉字、数字或残缺字符误拼成设施名片段。
        # 只有包含完整设施关键词，并且周围仍有中文/等级信息时才认为
        # 是有效建筑，避免滚动到底部后把空白页当成生产列表继续恢复。
        if not any('一' <= char <= '鿿' for char in label):
            return False
        if facility == '农田':
            return '农田' in label and '改良农田' not in label
        # 特产铺、雕刻行等搜索结果没有等级前缀或数量后缀；
        # 完整设施名本身就是有效标签。
        if label == facility:
            return True
        return len(label) >= len(facility) + 1

    def _production_layout_target(self, facility):
        layout = self.resource_layout.load(production_layout_page(self.city))
        candidates = [
            (position, label)
            for label, position in layout.items()
            if self._label_matches_facility(label, facility)
        ]
        return min(candidates, default=None)

    @classmethod
    def _facility_from_label(cls, label):
        facilities = sorted(
            (item[0] for item in cls._facility_definitions()),
            key=len,
            reverse=True,
        )
        return next(
            (name for name in facilities
             if cls._label_matches_facility(label, name)),
            None,
        )

    def _locate_production_facility(
        self, facility, handle_interference=True,
    ):
        """Find each facility by name; filtering is only for the initial scan."""
        self._manual_production_city = getattr(self, 'city', None)
        self._production_cleanup_blocked = False
        if facility == '农田':
            validator = self._is_standard_farm_result
            rejected = lambda value: '改良农田' in value
        else:
            validator = lambda value: self._label_matches_facility(value, facility)
            rejected = None
        if not self.search_building(
            facility,
            result_validator=validator,
            rejected_is_not_found=rejected,
            exact=True,
            handle_interference=handle_interference,
        ):
            self._production_cleanup_blocked = bool(
                getattr(self, 'last_harvest_blocked_reason', None)
            )
            return None
        return self.last_search_result_name

    def _transfer_centered_building_anchor(self, runner):
        """Pass the current map anchor to a facility runner sharing this device."""
        runner._retained_search_arrow = self._retained_search_arrow
        runner._retained_search_arrow_size = self._retained_search_arrow_size
        frame = self._retained_search_frame
        runner._retained_search_frame = (
            frame.copy() if frame is not None else None
        )

    def _inspect_facility(
        self, runner, inventory_state, now,
        status_key, next_run_key, legacy_status_key,
        prelocated_result=None,
    ):
        if prelocated_result:
            # 搜索与设施检查使用不同的实例，但共享同一张地图和设备。
            # 居民事件处理完后箭头往往已过期，必须把已验证的锚点交给
            # 设施实例，否则它会误判定位丢失并重新搜索。
            self._transfer_centered_building_anchor(runner)
        elif prelocated_result == '':
            # This round already searched. Only a confirmed miss may disable a facility.
            runner.last_search_status = self.last_search_status
            runner.last_search_result_name = self.last_search_result_name
            runner.last_search_executed = self.last_search_executed
        if isinstance(runner, JiangnanProduction):
            complete = runner.inspect_city(
                self.city_key, self.city, inventory_state,
                prelocated_result=prelocated_result,
            )
            retry_after = (
                runner.NO_FARM_RETRY if complete else runner.RETRY
            )
        else:
            complete = runner.inspect_city(
                self.city, inventory_state,
                prelocated_result=prelocated_result,
            )
            retry_after = (
                runner.NO_FARM_RETRY
                if complete is not None else runner.RETRY
            )
        fallback = datetime.now().replace(microsecond=0) + retry_after
        next_run = runner._sync_city_ui(
            self.city_key, self.city, fallback
        )
        status = self.config.modified.get(
            legacy_status_key,
            self.config.cross_get(keys=legacy_status_key, default='无'),
        )
        self.config.modified[status_key] = status
        self.config.modified[next_run_key] = next_run
        return next_run

    def _set_city_status(self, next_run, now):
        base = f'{self.city_task}.CityProductionStatus'
        layout = self.resource_layout.load(production_layout_page(self.city))
        detected = {self._facility_from_label(label) for label in layout}
        facilities = [
            (name, task) for name, task, _ in self.facilities_for_task(self.city_task)
            if name in detected
        ]
        enabled = sum(
            self._facility_enabled(task)
            and self._current_config(
                f'{self.city_task}.{self._facility_group(task)}.Enable', False
            )
            for _, task in facilities
        )
        if layout:
            status = f'识别到 {len(facilities)} 类可管理设施，{enabled} 类当前参与生产'
        elif self._production_city_empty:
            status = '该城市暂无生产设施'
        else:
            status = '等待确认生产设施分布'
        self.config.modified[f'{base}.Status'] = status
        self.config.modified[f'{base}.LastRun'] = now
        self.config.modified[f'{self.city_task}.Scheduler.NextRun'] = next_run

    def _runner_buildings(self, runner, facility):
        city_data = getattr(runner, 'data', {}).get('cities', {}).get(
            self.city, {}
        )
        if facility == '农田':
            return city_data.get('buildings', {})
        from module.jiangnan.production.manual_groups import normal_records
        return normal_records(self.city, facility, city_data.get('facilities', {})
                              .get(facility, {}).get('buildings', {}))

    def _runner_has_active_work(self, runner, facility):
        return any(
            item.get('state') in ('working', 'upgrading')
            for item in self._runner_buildings(runner, facility).values()
        )

    def _reuse_pending_facility_clock(
        self, runner, facility, status_key, next_run_key, legacy_status_key, inventory_state,
    ):
        """Repair stale scheduler clocks before any city/search navigation."""
        resources = getattr(runner, 'products', None) or (
            getattr(runner, 'resource', None) or getattr(runner, 'RESOURCE', None),
        )
        if cached_production_group(
            self._runner_buildings(runner, facility), inventory_state, self.city, resources,
        ) is None:
            return False
        next_run = runner._sync_city_ui(
            self.city_key, self.city,
            datetime.now().replace(microsecond=0) + self.RETRY,
        )
        self.config.modified[status_key] = self._current_config(
            legacy_status_key, default='无',
        )
        self.config.modified[next_run_key] = next_run
        logger.info(f'Reuse working facility clock without search: {self.city} {facility}')
        return True

    def _auto_pause_marker(self, inventory_state, task):
        return next((
            marker for marker in inventory_state.data.get(
                'overflow_paused_production', []
            )
            if marker.get('city') == self.city
            and marker.get('task') == task
        ), None)

    def _defer_auto_paused_facility(
        self, marker, status_key, next_run_key, now,
    ):
        resources = '/'.join(marker.get('resources') or ())
        status = f'[{resources}][库存达到97%][已自动暂停]'
        next_run = now + self.IDLE_RETRY
        self.config.modified[status_key] = status
        self.config.modified[next_run_key] = next_run
        return status, next_run

    def _next_worker_release(self, inventory_state, records, now):
        """Earliest known completion that may release a city worker."""
        candidates = []
        data = getattr(inventory_state, 'data', {})
        for item in data.get('scheduled_changes', []):
            if (item.get('city') != self.city
                    or item.get('credited_at')
                    or item.get('reason') != '生产'):
                continue
            finish = self._parse_time(item.get('execute_at'))
            if finish is not None and finish > now:
                candidates.append(finish)
        for item in data.get('shipments', []):
            if (item.get('source') != self.city
                    or item.get('status') != 'transporting'):
                continue
            finish = self._parse_time(item.get('finish_at'))
            if finish is not None and finish > now:
                candidates.append(finish)
        for facility, runner, *_ in records:
            if runner is None:
                continue
            for item in self._runner_buildings(runner, facility).values():
                if item.get('state') not in ('working', 'upgrading'):
                    continue
                finish = self._parse_time(item.get('finish_at'))
                if finish is not None and finish > now:
                    candidates.append(finish)
        # Merchant and canal jobs also occupy characters, but are scheduled
        # outside the city-production runner. Only use clocks whose status
        # explicitly says the job is in progress.
        external = {
            '徽州府': (
                'JiangnanHuizhouMerchantSale',
                tuple(f'huizhou_merchant_hall_{i}' for i in range(1, 5)),
                '销售中',
            ),
            '扬州府': (
                'JiangnanYangzhouGrandCanal',
                ('yangzhou_grand_canal',),
                '进行中',
            ),
            '宁波府': (
                'JiangnanNingboMerchantShip',
                tuple(f'ningbo_merchant_ship_{i}' for i in range(1, 5)),
                '探索中',
            ),
        }.get(self.city)
        if external and getattr(self, 'config', None) is not None:
            task, groups, marker = external
            if self._current_config(f'{task}.Scheduler.Enable', False):
                for group in groups:
                    prefix = f'{task}.{group}'
                    if not self._current_config(f'{prefix}.Enable', True):
                        continue
                    status = str(self._current_config(
                        f'{prefix}.Status', ''
                    ))
                    if marker not in status:
                        continue
                    finish = self._parse_time(self._current_config(
                        f'{prefix}.NextRun', None
                    ))
                    if finish is not None and finish > now:
                        candidates.append(finish)
        return min(candidates) if candidates else now + self.RETRY

    def _batch_harvests(self, records, future_times, first):
        """Walk away once and return when nearby confirmed harvests are ready."""
        from module.jiangnan.support.dispatch_policy import policy
        limit = first + timedelta(seconds=policy(getattr(self.config, 'data', {})).merge)
        groups = []
        for facility, runner, enabled, _, clock, _, _, legacy in records:
            due = self._parse_time(self._current_config(clock))
            if not due or not first <= due <= limit or not self._current_config(enabled, False):
                continue
            buildings = self._runner_buildings(runner, facility)
            if not buildings or any(
                row.get('state') != 'working' or row.get('needs_live_check')
                for row in buildings.values()
            ):
                continue
            finishes = [self._parse_time(row.get('finish_at')) for row in buildings.values()]
            if None in finishes or min(finishes) != due:
                continue
            groups.append((clock, legacy, due, max(t for t in finishes if t <= limit)))
        if not groups or min(row[2] for row in groups) != first:
            return first
        target = max(row[3] for row in groups)
        remaining = list(future_times)
        for _, _, due, _ in groups:
            if due not in remaining:
                return first
            remaining.remove(due)
        target = min([target] + remaining)
        if target <= first:
            return first
        for clock, legacy, due, _ in groups:
            if due < target:
                self.config.modified[clock] = target
                if legacy:
                    self.config.modified[legacy] = target
        logger.info(f'Batch nearby harvests in {self.city}: {first} -> {target}')
        return target

    def _prioritize_city_supply(self, records, state, now):
        from module.jiangnan.production.city_supply import prioritize_facilities
        prioritize_facilities(self, records, state, now)

    def run(self):
        logger.hr(f'JIANGNAN CITY PRODUCTION: {self.city}', level=0)
        self._production_city_empty = False
        now = datetime.now().replace(microsecond=0)
        inventory_state = JiangnanInventoryState(self.config)
        inventory_state.apply_due_arrivals(now)
        tier, selected = getattr(self.config, '_jiangnan_band', None) or (None, {})
        finish_local = getattr(self.config, '_jiangnan_visit_key', None) == self.city_key
        from module.jiangnan.support.dispatch_policy import policy
        limits = policy(getattr(self.config, 'data', {}))
        if tier is not None:
            from module.jiangnan.support.task_tiers import effective_tiers
            from module.jiangnan.production.city_supply import supply_plan

            def still_urgent():
                support = supply_plan(self.config, inventory_state, datetime.now())[0]
                bands = effective_tiers(inventory_state, self.city, self.config.data, support)
                return {product for products in selected.values() for product in products
                        if bands.get(product, 5) == tier}

        if hasattr(self, '_sync_facility_inventory'):
            inventory_state.resume_overflow_production(
                inventory_state.load_inventories((self.city,)),
                inventory_state.load_capacities((self.city,)),
                inventory_state.special_capacities(), now=now, update=False,
            )
        worker_shortages = inventory_state.data.setdefault(
            'worker_shortages', {}
        )
        workers_blocked_until = self._parse_time(
            worker_shortages.get(self.city)
        )
        activity = getattr(self.config, '_jiangnan_activity', None)
        check_workers = activity is not None and activity.check_workers(self.city_key)
        if workers_blocked_until is not None and (workers_blocked_until <= now or check_workers):
            worker_shortages.pop(self.city, None)
            inventory_state.save()
            workers_blocked_until = None

        future_times = []
        records = []
        has_due_facility = False
        extra_checks = set()
        dock_yield_until = None
        due_dock = [] if finish_local else inventory_state.due_dock_shipments()
        if due_dock and inventory_state.request_dock_harvest(shipments=due_dock):
            dock_yield_until = datetime.now().replace(microsecond=0) + timedelta(minutes=1)
            logger.info('Dock shipment already arrived; defer city navigation')

        layout_page = production_layout_page(self.city)
        configured_layout = self.resource_layout.load(layout_page)
        switch_ok = True
        city_ready = False
        scanned_layout = False
        if configured_layout:
            self._sync_facility_switches(configured_layout)
        elif self._layout_has_confirmed_no_facilities():
            self._production_city_empty = True
        elif workers_blocked_until is None and dock_yield_until is None:
            # 缺少布局时先建立清单，供本轮生产任务使用。
            switch_ok = self.switch_city(self.city)
            city_ready = switch_ok
            if switch_ok:
                self.handle_building_map_interference()
                scanned_layout = True
                configured_layout = self._scan_production_layout()

        if tier is not None:
            if not selected and configured_layout:
                # Newly discovered facilities may have different stock levels.
                from module.jiangnan.support.task_tiers import production_plan
                tier, selected = production_plan(
                    self.config, [self.city_task], datetime.now())[self.city_task]
            logger.attr('ProductionTier', (tier, selected))
        present_facilities = {
            self._facility_from_label(label) for label in configured_layout or ()
        }

        other_tier_clocks = {}
        # 每类设施独立计时，其他设施到期时无需重扫仍在生产的设施。
        for facility, task, runner_class in self.facilities_for_task(self.city_task):
            base = f'{self.city_task}.{self._facility_group(task)}'
            if selected and task not in selected:
                if self._facility_enabled(task) and self._current_config(base + '.Enable', False):
                    due = self._parse_time(self._current_config(base + '.NextRun')) or now
                    other_tier_clocks[facility] = due
                    future_times.append(due)
                continue
            if not self._facility_enabled(task):
                if self._current_config(f'{base}.Status') != '设施总开关关闭':
                    self.config.modified[f'{base}.Status'] = '设施总开关关闭'
                continue
            if self._production_city_empty or (
                configured_layout and facility not in present_facilities
            ):
                continue
            runner = self._new_runner(task, facility, runner_class)
            if selected:
                runner.critical_products = selected[task]
                runner.urgent_now = still_urgent
            (
                enable_key, status_key, next_run_key,
                legacy_status_key, legacy_next_run_key,
            ) = self._city_paths(runner, task)
            record = (
                facility, runner, enable_key, status_key, next_run_key, task,
                legacy_status_key, legacy_next_run_key,
            )
            records.append(record)
            if hasattr(self, '_sync_facility_inventory'):
                self._sync_facility_inventory(inventory_state, runner, facility, task, enable_key)
            if not bool(self._current_config(enable_key, default=True)):
                continue
            self._reuse_pending_facility_clock(
                runner, facility, status_key, next_run_key, legacy_status_key, inventory_state,
            )
            facility_next = self._parse_time(self._current_config(
                next_run_key,
                default=self.DEFAULT_TIME,
            )) or self.DEFAULT_TIME
            if (facility_next <= now
                    and self._auto_pause_marker(inventory_state, task) is None):
                has_due_facility = True

        if (has_due_facility and workers_blocked_until is None
                and dock_yield_until is None):
            if not city_ready:
                switch_ok = self.switch_city(self.city)
                city_ready = switch_ok
                if switch_ok:
                    self.handle_building_map_interference()
            if (switch_ok and not self._production_city_empty
                    and not configured_layout
                    and not scanned_layout):
                scanned_layout = True
                self._scan_production_layout()

        if (city_ready and has_due_facility and hasattr(self, '_prioritize_city_supply')
                and workers_blocked_until is None and dock_yield_until is None):
            self._prioritize_city_supply(records, inventory_state, now)
            if activity is not None:
                visit = activity.visit
                allow_extra = (not finish_local or
                               (len(visit.done) < limits.tasks
                                and now - visit.started < timedelta(minutes=limits.minutes)))
                # Check old clocks only as part of a real visit. Never advance
                # an optional group's scheduler clock to make a separate trip.
                for facility, runner, enable, _, clock, *_ in records:
                    if not self._current_config(enable, False):
                        continue
                    due = self._parse_time(self._current_config(clock)) or self.DEFAULT_TIME
                    if due > now and (selected or extra_checks or not allow_extra):
                        continue
                    if activity.mark(self.city_key, self._runner_buildings(runner, facility), clock):
                        if due > now:
                            extra_checks.add(clock)
                        logger.info(f'Check production after restart: {self.city} {facility}')
        if extra_checks:
            records.sort(key=lambda record: record[4] in extra_checks)
        # Visit due groups first. Allow a longer stay in crowded cities.
        slice_start = datetime.now()
        due_records = [record for record in records
                       if self._current_config(record[2], True)
                       and (self._parse_time(self._current_config(record[4])) or self.DEFAULT_TIME) <= now]
        due_count = len(due_records)
        # Keep the scheduler's time budget independent of the visible queue.
        due_facilities = [record[0] for record in due_records
                          if self._auto_pause_marker(inventory_state, record[5]) is None]
        from module.base.task_status import report_facilities
        report_facilities(self.city_task, tier, None, due_facilities)
        budget = limits.seconds
        if tier == 1:
            budget = min(budget, 90)
        visit_seconds = min(budget, max(120, 45 * due_count))
        attempted_facilities = 0
        inventory_may_have_changed = city_ready and getattr(
            self, 'last_interference_attempted', False,
        )
        for (
            facility, runner, enable_key, status_key, next_run_key, task,
            legacy_status_key, legacy_next_run_key,
        ) in records:
            # Earlier facilities can take several minutes. Retry clocks and
            # due checks must use this facility's actual start, not city entry.
            if facility in due_facilities:
                due_facilities.remove(facility)
            now = datetime.now().replace(microsecond=0)
            city_enabled = bool(self.config.modified.get(
                enable_key,
                self.config.cross_get(keys=enable_key, default=True),
            ))
            if not city_enabled:
                continue

            pause_marker = self._auto_pause_marker(inventory_state, task)
            if pause_marker is not None:
                _, facility_next = self._defer_auto_paused_facility(
                    pause_marker, status_key, next_run_key, now,
                )
                future_times.append(facility_next)
                continue

            facility_next = self._parse_time(self.config.modified.get(
                next_run_key,
                self.config.cross_get(
                    keys=next_run_key,
                    default=self.DEFAULT_TIME,
                ),
            )) or self.DEFAULT_TIME
            if workers_blocked_until is not None:
                active_work = self._runner_has_active_work(runner, facility)
                facility_next = max(facility_next, workers_blocked_until)
                if not active_work:
                    status = '人物不足，等待该城任务结束'
                    self.config.modified[status_key] = status
                self.config.modified[next_run_key] = facility_next
                if legacy_next_run_key is not None:
                    self.config.modified[legacy_next_run_key] = facility_next
                future_times.append(facility_next)
                continue
            if facility_next > now and (
                    next_run_key not in extra_checks or dock_yield_until is not None
                    or (datetime.now() - slice_start).total_seconds() >= visit_seconds):
                future_times.append(facility_next)
                continue

            if not finish_local and dock_yield_until is None:
                due_dock = inventory_state.due_dock_shipments()
                if due_dock and inventory_state.request_dock_harvest(shipments=due_dock):
                    dock_yield_until = datetime.now().replace(microsecond=0) + timedelta(minutes=1)
                    logger.info('Yield remaining city production to arrived dock shipment')
            if dock_yield_until is not None:
                if facility_next > now:
                    future_times.append(facility_next)
                    continue
                # The facility runner can already yield between buildings.
                # Do not then search every remaining facility before letting
                # the scheduler run the dock task. Advance all due clocks so
                # config migration cannot immediately requeue this city.
                facility_next = dock_yield_until
                self.config.modified[next_run_key] = facility_next
                if legacy_next_run_key is not None:
                    self.config.modified[legacy_next_run_key] = facility_next
                future_times.append(facility_next)
                continue

            # Yield at a facility boundary, never in a building interaction.
            # Preserve the original due clock so deferred facilities keep aging.
            if selected:
                runner.critical_products = selected[task] & still_urgent()
                if not runner.critical_products:
                    future_times.append(facility_next)
                    continue
            if (not finish_local and attempted_facilities
                    and (datetime.now() - slice_start).total_seconds() >= visit_seconds):
                future_times.append(facility_next if selected else now + timedelta(minutes=1))
                logger.info(f'Yield city production after {visit_seconds}s, pending: {facility}')
                continue

            # Live work can change the maintained inventory after the first pass.
            if inventory_may_have_changed and hasattr(self, '_sync_facility_inventory'):
                self._sync_facility_inventory(inventory_state, runner, facility, task, enable_key)
                if not self._current_config(enable_key, default=True):
                    continue

            # A clock that was pending at entry can become due during this run.
            if not city_ready and switch_ok:
                switch_ok = self.switch_city(self.city)
                city_ready = switch_ok
                if switch_ok:
                    self.handle_building_map_interference()
            if not switch_ok:
                facility_next = now + self.RETRY
                status = '城市切换失败，等待重试'
                self.config.modified[next_run_key] = facility_next
                self.config.modified[status_key] = status
                future_times.append(facility_next)
                continue

            if self._production_city_empty:
                facility_next = now + self.IDLE_RETRY
                status = '该城市没有生产设施'
                self.config.modified[next_run_key] = facility_next
                self.config.modified[status_key] = status
                future_times.append(facility_next)
                continue

            attempted_facilities += 1
            report_facilities(self.city_task, tier, facility, due_facilities)
            logger.hr(f'{self.city} - {facility}', level=1)
            try:
                self._production_cleanup_blocked = False
                inventory_may_have_changed = True
                prelocated_result = self._locate_production_facility(facility)
                if prelocated_result:
                    # A successful named search already cleared the discovery
                    # filter. Do not reopen search on the way out of the city.
                    scanned_layout = False
                if self._production_cleanup_blocked:
                    facility_next = datetime.now().replace(microsecond=0) + self.RETRY
                    status = '仓满收获未完成，稍后复查'
                    self.config.modified[next_run_key] = facility_next
                    self.config.modified[status_key] = status
                    future_times.append(facility_next)
                    continue
                # Initial facility discovery can disable missing facilities.
                # Subsequent facility navigation only searches by name.
                if not bool(self.config.modified.get(
                    enable_key,
                    self.config.cross_get(keys=enable_key, default=False),
                )):
                    facility_next = now + self.IDLE_RETRY
                    status = '辅助信息更新后未发现该设施'
                    self.config.modified[next_run_key] = facility_next
                    self.config.modified[status_key] = status
                    continue
                facility_next = self._inspect_facility(
                    runner, inventory_state, now,
                    status_key, next_run_key, legacy_status_key,
                    prelocated_result=prelocated_result or '',
                )
                if activity is not None:
                    activity.attempted(self.city_key, next_run_key)
                if getattr(runner, 'last_no_workers', False):
                    release_at = self._next_worker_release(
                        inventory_state, records,
                        datetime.now().replace(microsecond=0),
                    )
                    workers_blocked_until = release_at
                    worker_shortages[self.city] = self._time_text(release_at)
                    inventory_state.save()
                    facility_next = release_at
                    self.config.modified[next_run_key] = release_at
                    if legacy_next_run_key is not None:
                        self.config.modified[legacy_next_run_key] = release_at
                    logger.warning(
                        f'{self.city} workers unavailable; defer remaining '
                        f'production until {release_at}'
                    )
            except (
                TaskEnd, GameBugError, GameNotRunningError,
                GamePageUnknownError, GameStuckError, GameTooManyClickError,
                RequestHumanTakeover, ScriptError,
            ):
                # 交给顶层调度器处理重启、停止和人工接管，不能继续点击。
                raise
            except Exception as exc:
                logger.exception(
                    f'Failed to process {facility} in {self.city}: {exc}'
                )
                facility_next = datetime.now().replace(microsecond=0) + self.RETRY
                self.config.modified[next_run_key] = facility_next
                self.config.modified[status_key] = '处理异常，等待重试'

            pause_marker = self._auto_pause_marker(inventory_state, task)
            if pause_marker is not None:
                self._defer_auto_paused_facility(
                    pause_marker, status_key, next_run_key, now,
                )
                facility_next = now + self.IDLE_RETRY

            # 仓满或确认无建筑会关闭该城市设施，不应继续参与倒计时。
            city_enabled = self.config.modified.get(
                enable_key,
                self.config.cross_get(keys=enable_key, default=True),
            )
            if bool(city_enabled):
                future_times.append(facility_next)

        report_facilities(self.city_task, tier, None, [])
        if scanned_layout and switch_ok:
            # Only layout discovery opens the production filter.
            city_empty = self._production_city_empty
            self._restore_unfiltered_search()
            self._production_city_empty = city_empty

        now = datetime.now().replace(microsecond=0)
        next_run = min(future_times, default=now + self.IDLE_RETRY)
        if workers_blocked_until is not None:
            # Earlier facilities may have appended a shorter retry before the
            # shortage was confirmed. Do not wake this city just to skip them.
            next_run = max(next_run, workers_blocked_until)
        elif (switch_ok and dock_yield_until is None and next_run > now
              and hasattr(self, '_batch_harvests')):
            next_run = self._batch_harvests(records, future_times, next_run)
        # Preserve each facility's due time, but date the city queue entry
        # from the pass that left work pending.
        next_run = max(now, next_run)
        if next_run == now and other_tier_clocks:
            pending = [name for name, due in other_tier_clocks.items() if due <= now]
            if pending:
                logger.info(f'{self.city} 第{tier}档检查结束，其他档位仍到期：{"、".join(pending)}')
        self._set_city_status(next_run, now)
        self.config.task_delay(target=next_run)
        logger.attr(f'CityProductionNextRun_{self.city}', next_run)
        return bool(switch_ok)
