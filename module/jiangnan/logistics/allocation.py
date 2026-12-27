import re
import time
from datetime import timedelta

import cv2
import numpy as np
from scipy.optimize import linear_sum_assignment

from module.jiangnan.core import gestures
from module.base.button import Button
from module.jiangnan.recognition.icon_library import cargo_icon
from module.jiangnan.assets import (
    ALLOCATION_AMOUNT_BUTTON,
    ALLOCATION_ASSIGNEE_CHECK,
    ALLOCATION_DEPART_BUTTON,
    ALLOCATION_DESTINATION_CHECK,
    ALLOCATION_DIRECT_START_BUTTON,
    ALLOCATION_OVERVIEW_CHECK,
    ALLOCATION_RESOURCE_CHECK,
)
from module.jiangnan.core.city import JiangnanCity, KNOWN_CITIES
from module.jiangnan.core.city_metadata import CITY_KEY_TO_NAME, CITY_NAME_TO_KEY
from module.jiangnan.core.resource import (
    AUTOMATIC_EXPORT_RESOURCES,
    WAREHOUSE_OCR_ALIASES,
    WAREHOUSE_DYNAMIC_RESOURCES,
    WAREHOUSE_RESOURCES,
    WAREHOUSE_SPECIAL_RESOURCES,
)
from module.jiangnan.recognition.resource_layout import (
    ResourceLayoutManager,
    allocation_layout_page,
)
from module.logger import logger
from module.jiangnan.recognition.ocr import Ocr, RegionOcr, read_confirmed_digits
from module.jiangnan.residents.resident_selection import unarranged_assignee_cards


class _AllocationNumberOcr(RegionOcr):
    def __init__(self, area=None, lang='cnocr'):
        super().__init__(area or self.DEFAULT_AREA, self.NAME,
                         lang=lang, alphabet='0123456789')


class AllocationAmountOcr(_AllocationNumberOcr):
    """识别运输页面左侧当前填写的数量。"""

    DEFAULT_AREA = (464, 224, 544, 260)
    NAME = 'ALLOCATION_AMOUNT_OCR'


class AllocationCapacityOcr(_AllocationNumberOcr):
    """识别目的地仓库的当前剩余容量。"""

    # 只截取冒号右侧数字。把“目的地仓库剩余容量”整句送给纯数字 OCR
    # 时，中文笔画会产生 4、433 等伪候选。
    DEFAULT_AREA = (480, 116, 620, 153)
    NAME = 'ALLOCATION_CAPACITY_OCR'


class AllocationInTransitOcr(AllocationCapacityOcr):
    """读取目的地已在途的同类物资，不把它当成已入库库存。"""

    DEFAULT_AREA = (530, 150, 620, 185)


class AllocationDurationAreas:
    """出发前同一帧的完整时间和两个数字补读区域。"""

    DEFAULT_AREA = (635, 580, 875, 645)
    FIRST_NUMBER_AREA = (680, 602, 702, 642)
    SECOND_NUMBER_AREA = (752, 602, 790, 642)


class JiangnanAllocation(JiangnanCity):
    """执行一笔明确的跨城物资运输订单。"""

    OVERVIEW_REFERENCE_CITY_CENTER = (253, 264)
    IDLE_SLOT_REFERENCE = (
        # “空闲”文字区域、整张船位点击区域
        ((316, 182, 374, 218), (306, 177, 380, 286)),
        ((401, 182, 459, 218), (391, 177, 465, 286)),
        ((486, 182, 544, 218), (476, 177, 550, 286)),
        ((571, 182, 629, 218), (561, 177, 635, 286)),
    )

    RESOURCE_GRID_AREA = (624, 92, 1075, 480)
    RESOURCE_GRID_X = (683, 793, 903, 1014)
    RESOURCE_FIRST_ROW_Y = 140
    RESOURCE_ROW_HEIGHT = 110
    RESOURCE_VIEW_ROWS = 3
    RESOURCE_VIEW_STRIDE = 2
    # 全页搜索还要求与同屏次选格拉开分差。
    RESOURCE_ICON_THRESHOLD = 0.72
    # 图标达到此分数且点击格与辅助信息完全一致时，身份已经足够可靠。
    # 目的地库存可能在两次仓库扫描之间被生产、运输或税课司改变，不能
    # 再用旧库存推导出的剩余容量否决一次强图标识别。
    RESOURCE_ICON_STRONG_THRESHOLD = 0.72
    RESOURCE_ICON_CELL_MARGIN = 0.055
    # 页面定位不是靠单枚图标拍脑袋，而是使用可见格子并用辅助信息
    # 中的固定顺序共同投票。单枚图标分数可以略低，但至少四枚必须支持
    # 同一个全局行，且要明显领先第二种页面位置。
    RESOURCE_CALIBRATION_ICON_THRESHOLD = 0.72
    RESOURCE_CALIBRATION_MARGIN = 0.05

    def __init__(self, config, device=None, task=None):
        super().__init__(config=config, device=device, task=task)
        self.last_error = None
        self.last_amount = 0
        self.last_duration = None
        self.last_slot_index = None
        self.last_source_has_arrivals = False
        self._resource_drag_seq = 0
        # 快速学习时按三行视图记录经过实测的滚动位置。
        self._resource_view_start = None
        # Absolute visual scroll offset from the physical top.  This is updated
        # from what the frame actually moved, never from a nominal page count.
        self._resource_scroll_offset = None
        self.last_resource_screen = None
        self.last_resource_grid = None
        self.last_resource_icon_score = 0.0
        self._resource_identity_tentative = False
        self.last_reconciled_inventory = None
        self.last_reconciled_source_inventory = None
        self._resource_icon_templates = {}
        self._resource_icon_features = {}
        self._resource_cell_feature_frame = None
        self._resource_cell_feature_cache = {}
        self._resource_cell_content_cache = {}
        self._resource_icon_band_cache = {}
        self.resource_layout = ResourceLayoutManager(self.config)
        # 城镇和货物位置共用同一学习状态缓存，避免同一轮内分别更新
        # LayoutLearning.Status 时互相覆盖。
        self.city_layout = self.resource_layout

    # ========================================================
    # Page recognition
    # ========================================================

    def is_allocation_overview(self):
        return self.appear(
            ALLOCATION_OVERVIEW_CHECK,
            offset=(3, 3),
            similarity=0.90,
        )

    def is_destination_page(self):
        return self.appear(
            ALLOCATION_DESTINATION_CHECK,
            offset=(3, 3),
            similarity=0.90,
        )

    def is_resource_page(self):
        return self.appear(
            ALLOCATION_RESOURCE_CHECK,
            offset=(3, 3),
            similarity=0.90,
        )

    def is_assignee_page(self):
        return self.appear(
            ALLOCATION_ASSIGNEE_CHECK,
            offset=(3, 3),
            similarity=0.90,
        )

    def _wait_page(self, checker, name, timeout=10):
        from module.jiangnan.residents.resident_selection import refresh_selection
        from module.jiangnan.core.frame import transition_delays
        delays = transition_delays(.5, self.device)
        deadline = time.time() + timeout
        while time.time() < deadline:
            if name == 'assignee':
                refresh_selection(self.device, .10)
            else:
                self.device.screenshot()
            if checker():
                logger.info(f'Allocation page arrived: {name}')
                return True
            self.device.sleep(.06 if name == 'assignee' else next(delays))
        logger.warning(f'Allocation page timeout: {name}')
        return False

    # ========================================================
    # Source city and idle ship
    # ========================================================

    @staticmethod
    def _moved_area(area, dx, dy):
        x1, y1, x2, y2 = area
        return (
            int(x1 + dx),
            int(y1 + dy),
            int(x2 + dx),
            int(y2 + dy),
        )

    def _dock_unrepaired_visible(self, city_match):
        from module.jiangnan.recognition.text import locate
        x, y, _ = city_match
        return locate(self.device.image, 'logistics/allocation/dock_unrepaired',
                      (x+48, y-54, x+250, y-4)) is not None

    def _transport_slot_count(self, city_match):
        """Only count consecutive expansion slots with a readable status."""
        from module.jiangnan.recognition.text import read_lines
        x, y, _ = city_match
        ref_x, ref_y = self.OVERVIEW_REFERENCE_CITY_CENTER
        count = 2
        for _, card in self.IDLE_SLOT_REFERENCE[2:]:
            left, top, right, bottom = self._moved_area(card, x - ref_x, y - ref_y)
            line = self.device.image[max(0, top-1):top+34, left-3:right+3]
            if line.shape[0] < 20:
                break
            value = read_lines([line])[0][0]
            if not ('空闲' in value or '已抵达' in value or
                    re.search(r'[0-9]+(?:天|小时|分钟|秒)', value)):
                break
            count += 1
        return count

    def click_idle_slot(self, city_match):
        """点击指定城市右侧运输位中的第一个空闲位。"""
        self.last_source_has_arrivals = False
        if self._dock_unrepaired_visible(city_match):
            logger.warning('Source city dock is not repaired')
            self.last_error = 'dock_unrepaired'
            return False
        city_x, city_y, _ = city_match
        ref_x, ref_y = self.OVERVIEW_REFERENCE_CITY_CENTER
        dx = city_x - ref_x
        # 城镇列表可能停在两行之间。船位跟随当前画面中的城市，
        # 再在同一行的小范围内核对空闲标签。
        dy = city_y - ref_y
        logger.attr('AllocationSourceRow', f'city_y={city_y}, anchor_y={city_y}')

        from module.jiangnan.recognition.text import transport_slots
        slots = self.IDLE_SLOT_REFERENCE[:self._transport_slot_count(city_match)]
        checks = [self._moved_area(check, dx, dy) for check, _ in slots]
        results = transport_slots(self.device.image, checks)
        for index, (state, box) in enumerate(results):
            if state != 'idle':
                continue
            # Follow the label when the list stops between two rows.
            left, top, right, bottom = self._moved_area(slots[index][1], dx, dy)
            click_x = (box[0] + box[2]) // 2
            click_y = (top + bottom) // 2 + box[1] - checks[index][1]
            if not 9 <= click_y < self.device.image.shape[0] - 9:
                continue
            self.last_slot_index = index
            self.device.click(Button(
                area=(), color=(), button=(click_x-12, click_y-9, click_x+12, click_y+9),
                name=f'ALLOCATION_IDLE_SLOT_{index+1}',
            ))
            return True

        self.last_error = 'no_idle_slot'
        self.last_source_has_arrivals = any(state == 'arrived' for state, _ in results)
        if self.last_source_has_arrivals:
            logger.info('No idle transport slot; source city has arrived cargo to collect')
        else:
            logger.warning('No idle transport slot in source city')
            self.save_abnormal_screenshot('allocation_idle_slot_missing')
        return False

    def open_transport(self, source):
        logger.hr(f'ALLOCATION SOURCE: {source}')
        self.last_source_city_match = None

        if not self.goto_city_list():
            return False
        if not self.is_allocation_overview():
            logger.warning('Not in city allocation overview')
            return False

        match = self.locate_city(source)
        if match is None:
            logger.warning(f'Allocation source city not found: {source}')
            return False

        # The city name can be visible below the list header while both
        # transport labels in that same row are clipped above it.
        label_top = self.IDLE_SLOT_REFERENCE[0][0][1]
        min_city_y = self.OVERVIEW_REFERENCE_CITY_CENTER[1] + 159 - label_top
        if match[1] < min_city_y:
            self.jiangnan_drag((570, 240), (570, 350), swipe_duration=0.65,
                               name='ALLOCATION_REVEAL_SOURCE_SLOTS')
            self.device.sleep(0.4)
            self.device.screenshot()
            match = self.locate_city(source) if self.is_allocation_overview() else None
            if match is None or match[1] < min_city_y:
                self.last_error = 'source_slot_clipped'
                logger.warning(f'Allocation source slots are outside the list viewport: {source}')
                return False

        # find_city() 的最后一轮已经截过图，直接用这一帧判断空闲船位。
        self.last_source_city_match = match
        if not self.click_idle_slot(match):
            return False

        arrived = self._wait_page(
            self.is_destination_page,
            'destination',
        )
        if not arrived:
            self.last_error = 'destination_page_timeout'
            self.save_abnormal_screenshot('allocation_destination_timeout')
        return arrived

    # ========================================================
    # Destination
    # ========================================================

    def choose_destination(self, destination):
        logger.hr(f'ALLOCATION DESTINATION: {destination}')

        if not self.is_destination_page():
            logger.warning('Not in destination selection page')
            return False

        match = self.locate_city(destination)
        if match is None:
            logger.warning(
                f'Allocation destination city not found: {destination}'
            )
            return False

        self.click_city_match(match)
        arrived = self._wait_page(self.is_resource_page, 'resource')
        if arrived:
            # 游戏可能保留滚动位置，下次选货时用当前格子的图标校准。
            self._resource_view_start = None
            self._resource_scroll_offset = None
        return arrived

    # ========================================================
    # Resource selection
    # ========================================================

    def _resource_grid_image(self):
        x1, y1, x2, y2 = self.RESOURCE_GRID_AREA
        return self.device.image[y1:y2, x1:x2].copy()

    @staticmethod
    def _list_stationary(before, after):
        from module.jiangnan.recognition.registration import stationary
        return stationary(before, after)

    @staticmethod
    def _estimate_scroll_shift(before, after, expected_range=None, *, correct_period=True):
        """估算物资网格实际向上移动的像素，避免假定滑动距离。"""
        from module.jiangnan.recognition.registration import vertical_shift
        height, width = before.shape[:2]
        shift, score = vertical_shift(
            before, after, max(80, height - 145), height - 55, ((15, width - 15),),
        )
        if shift is None or not 0 <= shift <= 360 or score < 0.55:
            return None, score
        # 物资格子每 110px 重复一次，相关匹配可能返回真实位移减去一
        # 个或多个行高。根据本次受控拖动的预期范围选择同余候选，既
        # 支持远距离大步移动，也不会把短拖的 67px 错改成 177px。
        if not correct_period:
            return float(shift), float(score)
        if expected_range is not None:
            low, preferred, high = expected_range
            candidates = [
                shift + row_delta * JiangnanAllocation.RESOURCE_ROW_HEIGHT
                for row_delta in range(-3, 4)
                if 3 < shift + row_delta * JiangnanAllocation.RESOURCE_ROW_HEIGHT <= 360
            ]
            in_range = [
                value for value in candidates if low <= value <= high
            ]
            selected = min(
                in_range or candidates,
                key=lambda value: abs(value - preferred),
            )
            if selected != shift:
                logger.info(
                    f'Correct periodic resource scroll shift: '
                    f'{shift} -> {selected} (expected={low}-{high})'
                )
            shift = selected
        elif 3 < shift < 60:
            logger.info(
                f'Correct periodic resource scroll shift: '
                f'{shift} -> {shift + JiangnanAllocation.RESOURCE_ROW_HEIGHT}'
            )
            shift += JiangnanAllocation.RESOURCE_ROW_HEIGHT
        return float(shift), float(score)

    @classmethod
    def _resource_view_starts(cls, max_row):
        """返回三行可见、两行步进的所有首行。"""
        max_row = max(0, int(max_row))
        last_start = max(0, max_row - cls.RESOURCE_VIEW_ROWS + 1)
        starts = list(range(0, last_start + 1, cls.RESOURCE_VIEW_STRIDE))
        if not starts or starts[-1] != last_start:
            starts.append(last_start)
        return starts

    def _scroll_resource_page(self, start, end, label, delay, *, fast=False):
        """Use the current frame as the origin and measure only a verified new page."""
        self._resource_drag_seq += 1
        name = f'{label}_{self._resource_drag_seq:04d}'
        if fast:
            gestures.move(self.device, start, end, name=name, swipe=0.1)
        else:
            self.jiangnan_drag(start, end, hold_duration=0.2, name=name)
        gestures.settle(self.device, delay)
        if not self.is_resource_page():
            self._resource_scroll_offset = self._resource_view_start = None
            logger.warning('Left allocation resource page while scrolling')
            return None
        return self._resource_grid_image()

    def _reset_resource_top_boundary(self, max_swipes=8):
        """快速回到物资列表顶部，以连续稳定画面确认边界。"""
        logger.hr('ALLOCATION RESOURCE RESET TOP')
        self.device.screenshot()
        if not self.is_resource_page():
            return False
        stable_frames = 0
        before = self._resource_grid_image()
        for _ in range(max_swipes):
            after = self._scroll_resource_page(
                (850, 160), (850, 560), 'ALLOCATION_RESOURCE_TO_TOP', 0.4, fast=True,
            )
            if after is None:
                return False
            still = self._list_stationary(before, after)
            before = after
            stable_frames = stable_frames + 1 if still else 0
            if stable_frames >= 2:
                self._resource_view_start = 0
                self._resource_scroll_offset = 0.0
                logger.info(
                    f'Allocation resource top reached by stable boundary: '
                    f'{stable_frames} consecutive frames'
                )
                return True
        logger.warning('Unable to confirm allocation resource top')
        return False

    def _move_resource_to_view(self, target_start, max_row):
        """Move to a logical view, measuring every real scroll from pixels."""
        starts = self._resource_view_starts(max_row)
        target_start = min(
            starts, key=lambda value: abs(value - int(target_start))
        )
        if self._resource_scroll_offset is None:
            if not self._reset_resource_top_boundary():
                return False

        target_offset = float(target_start * self.RESOURCE_ROW_HEIGHT)
        before = None
        max_moves = 10
        for attempt in range(max_moves + 1):
            current = float(self._resource_scroll_offset or 0.0)
            error = target_offset - current
            if abs(error) <= 16.0:
                self._resource_view_start = target_start
                logger.attr(
                    'AllocationResourceView',
                    f'first_row={target_start}, offset={current:.1f}, '
                    f'error={error:.1f}, visual=True',
                )
                return True

            if attempt == max_moves:
                break
            downward = error > 0
            requested = min(220.0, max(28.0, abs(error)))
            if downward:
                start = (850, 445)
                end = (850, int(round(445 - requested)))
            else:
                start = (850, 205)
                end = (850, int(round(205 + requested)))

            if before is None:
                self.device.screenshot()
                if not self.is_resource_page():
                    return False
                before = self._resource_grid_image()
            after = self._scroll_resource_page(start, end, 'ALLOCATION_RESOURCE_VISUAL_MOVE', 0.65)
            if after is None:
                return False
            if self._list_stationary(before, after):
                logger.warning(
                    f'Allocation resource visual move stalled: error={error:.1f}'
                )
                return False

            expected = (
                max(4.0, requested * 0.35),
                requested,
                min(360.0, requested * 1.75 + 35.0),
            )
            first, second = (before, after) if downward else (after, before)
            shift, score = self._estimate_scroll_shift(
                first, second, expected_range=expected
            )
            if shift is None or shift <= 3.0:
                logger.warning(
                    f'Allocation resource visual move untracked: score={score:.3f}'
                )
                return False
            before = after
            signed_shift = float(shift if downward else -shift)
            self._resource_scroll_offset = max(
                0.0, current + signed_shift
            )
            logger.attr(
                'AllocationResourceVisualOffset',
                f'attempt={attempt + 1}, requested={requested:.1f}, '
                f'observed={signed_shift:.1f}, '
                f'offset={self._resource_scroll_offset:.1f}, score={score:.3f}',
            )

        logger.warning(
            f'Allocation resource visual move did not converge: '
            f'target_row={target_start}'
        )
        return False

    @staticmethod
    def normalize_resource_name(resource):
        resource = str(resource).strip()
        return WAREHOUSE_OCR_ALIASES.get(resource, resource)

    @staticmethod
    def _resource_icon_crop(image, center, search=False):
        cx, cy = (int(center[0]), int(center[1]))
        # 图标位于方格中心略偏上，底部数量文字不属于图标特征。
        left, right = ((38, 38) if search else (28, 28))
        # The grid detector can center on the quantity rail. Include the
        # top of the artwork without reaching the preceding row's icon.
        top, bottom = ((54, 28) if search else (32, 20))
        y1, y2 = max(0, cy - top), min(image.shape[0], cy + bottom)
        x1, x2 = max(0, cx - left), min(image.shape[1], cx + right)
        return image[y1:y2, x1:x2].copy()

    def _load_resource_icon_templates(self):
        """Load the entire catalog atomically so a missing rival cannot bias ranking."""
        if getattr(self, '_cargo_icons_ready', False):
            return
        names = WAREHOUSE_RESOURCES + WAREHOUSE_SPECIAL_RESOURCES + WAREHOUSE_DYNAMIC_RESOURCES
        self._resource_icon_templates = {name: cargo_icon(name) for name in names}
        self._resource_icon_features = {}
        self._resource_icon_band_cache = {}
        self._cargo_icons_ready = True

    def find_resource_cells(self):
        from module.jiangnan.recognition.cargo_grid import grid
        return grid(self.device.image, self.RESOURCE_GRID_X)

    def _yellow_resource_cells(self, cells):
        """Local eligibility is a native frame variant, independent of the goods."""
        from module.jiangnan.recognition.cargo_grid import frame_errors
        result = []
        for cell in cells:
            local, regular = min((frame_errors(self.device.image, x, y)
                                  for x in range(int(cell[0])-2, int(cell[0])+3)
                                  for y in range(int(cell[1])-3, int(cell[1])+4)),
                                 key=min)
            if local < 22 and local + 5 < regular:
                result.append(cell)
        return result

    def _compare_cell_to_template(self, cell_features, name, template):
        from module.jiangnan.recognition.cargo_grid import similarity, variants
        if name not in self._resource_icon_features:
            self._resource_icon_features[name] = variants(template)
        return similarity(cell_features, self._resource_icon_features[name])

    def _cell_icon_features(self, cell):
        frame = id(self.device.image), getattr(self.device, "screenshot_captured_at", None)
        if frame != self._resource_cell_feature_frame:
            self._resource_cell_feature_frame = frame
            self._resource_cell_frame_image = self.device.image
            self._resource_cell_feature_cache = {}
            self._resource_cell_content_cache = {}
            self._resource_cell_match_cache = {}
        key = (int(cell[0]), int(cell[1]))
        if key in self._resource_cell_feature_cache:
            return self._resource_cell_feature_cache[key]
        search = self._resource_icon_crop(
            self.device.image, cell, search=True
        )
        self._resource_cell_feature_cache[key] = search
        return search

    def _find_resource_icon(
        self, resource, cells=None, validate=True, threshold=None
    ):
        """用目标货物自己的仓库模板确认候选格。"""
        if not self._resource_icon_templates:
            self._load_resource_icon_templates()
        template = self._resource_icon_templates.get(resource)
        if template is None:
            logger.warning(f'Resource icon template is missing: {resource}')
            return None
        if cells is None:
            cells = self.find_resource_cells()
        cell_features = {
            cell: self._cell_icon_features(cell) for cell in cells
        }
        scored = sorted((
            (
                self._compare_cell_to_template(
                    features, resource, template
                )
                if features is not None else 0.0,
                cell,
            )
            for cell, features in cell_features.items()
        ), reverse=True)
        if not scored:
            return None
        best_score, best_cell = scored[0]
        second_cell_score = scored[1][0] if len(scored) > 1 else 0.0

        logger.attr(
            f'AllocationIcon_{resource}',
            f'target={best_score:.3f}, second_cell={second_cell_score:.3f}',
        )
        if validate:
            if threshold is None:
                threshold = self.RESOURCE_ICON_THRESHOLD
            if best_score < threshold:
                return None
            if best_score - second_cell_score < self.RESOURCE_ICON_CELL_MARGIN:
                logger.warning(f'Ambiguous resource icon cells: {resource}')
                return None
        return best_cell, best_score

    def _resource_cell_layout(self, cells):
        """将识别到的方框整理成画面行号和列号。"""
        rows = []
        for cell in sorted(cells, key=lambda point: (point[1], point[0])):
            row = next(
                (items for items in rows if abs(items[0][1] - cell[1]) <= 18),
                None,
            )
            if row is None:
                row = []
                rows.append(row)
            row.append(cell)
        layout = []
        for row in rows:
            # Preserve gaps when a whole intermediate row failed contour detection.
            row_index = round((row[0][1] - rows[0][0][1]) / self.RESOURCE_ROW_HEIGHT)
            for cell in sorted(row):
                column = min(
                    range(4),
                    key=lambda value: abs(cell[0] - self.RESOURCE_GRID_X[value]),
                )
                if abs(cell[0] - self.RESOURCE_GRID_X[column]) <= 35:
                    layout.append((row_index, column, cell))
        # A clipped border may leave three contours and a fully visible icon.
        # Require a second row to supply the missing column and a real yellow
        # border at the intersection. Identity still has to pass verification.
        recovered = []
        for row_index in {r for r, _, _ in layout}:
            peers = [(c, point) for r, c, point in layout if r == row_index]
            missing = set(range(4)) - {c for c, _ in peers}
            if len(peers) != 3 or len(missing) != 1:
                continue
            column = missing.pop()
            anchors = [(x, y + (row_index-r)*self.RESOURCE_ROW_HEIGHT)
                       for r, c, (x, y) in layout if c == column]
            if not anchors:
                continue
            x, y = (round(float(np.median(axis))) for axis in zip(*anchors))
            if any(abs(point[1] - y) > 9 for _, point in peers):
                continue
            # At a clipped edge, projected y can fall just outside the safe
            # area (124 vs 125). Prefer the three visible centres in that row.
            if not 125 <= y <= 415:
                y = round(float(np.median([point[1] for _, point in peers])))
            if 125 <= y <= 415 and self._yellow_resource_cells([(x, y)]):
                logger.attr('AllocationRecoveredCell', (row_index, column, x, y))
                recovered.append((row_index, column, (x, y)))
        return sorted(layout + recovered)

    def _verify_resource_cell_identity(
        self, cell, resource, threshold=0.65
    ):
        """用黄框格中的实际图标确认身份，返回目标内容分数。

        以全图库中的最高分和分差验证，避免过期的本地布局排除竞争项。
        """
        if not self._resource_icon_templates:
            self._load_resource_icon_templates()
        candidates = list(self._resource_icon_templates)
        scored = []
        for name in candidates:
            template = self._resource_icon_templates.get(name)
            if template is None:
                continue
            scored.append((
                self._resource_icon_content_score(cell, name, template),
                name,
            ))
        scored.sort(reverse=True)
        if not scored:
            return None
        best_score, best_name = scored[0]
        target_score = next((
            score for score, name in scored if name == resource
        ), 0.0)
        second_score = scored[1][0] if len(scored) > 1 else 0.0
        logger.attr(
            f'AllocationCellContent_{cell[0]}_{cell[1]}',
            f'expected={resource}:{target_score:.3f}, '
            f'best={best_name}:{best_score:.3f}, second={second_score:.3f}',
        )
        # Keep weak competitors in the ranking. A runner-up just below the
        # acceptance threshold still makes the winner ambiguous.
        if best_name == resource and target_score >= max(threshold, .65):
            if target_score >= .72 and target_score - second_score >= .025:
                self._resource_identity_tentative = False
                return float(target_score)
            self._resource_identity_tentative = True
            logger.info(
                f'Allocation icon close tie with expected resource: '
                f'{resource}={target_score:.3f}, second={second_score:.3f}; '
                'require capacity confirmation'
            )
            return float(target_score)
        logger.warning(
            f'Allocation cell identity mismatch: expected={resource}, '
            f'identified={best_name}, target={target_score:.3f}, '
            f'best={best_score:.3f}, cell={cell}'
        )
        save = getattr(self, 'save_abnormal_screenshot', None)
        if callable(save):
            names = list(dict.fromkeys([resource] + [name for _, name in scored[:3]]))
            samples = [('cell', self._resource_icon_crop(self.device.image, cell, search=True))]
            for index, name in enumerate(names):
                template = self._resource_icon_templates.get(name)
                if template is None or not template.size:
                    continue
                logger.attr(f'AllocationIdentityTemplate_{index}',
                            f'{name}: shape={template.shape}')
                samples.append((f'template {index}', template))
            samples = [(label, sample) for label, sample in samples
                       if sample is not None and sample.size]
            width = max(200, max(sample.shape[1] for _, sample in samples))
            height = sum(sample.shape[0] + 24 for _, sample in samples)
            evidence = np.full((height, width, 3), 235, dtype=np.uint8)
            top = 0
            for label, sample in samples:
                cv2.putText(evidence, label, (4, top + 17), cv2.FONT_HERSHEY_SIMPLEX,
                            .5, (0, 0, 0), 1)
                top += 24
                evidence[top:top + sample.shape[0], :sample.shape[1]] = sample
                top += sample.shape[0]
            save('allocation_identity_inputs', image=evidence)
        return None

    def _resource_cell_content(self, cell):
        patch = self._cell_icon_features(cell)
        if cell not in self._resource_cell_content_cache:
            self._resource_cell_content_cache[cell] = patch
            self._resource_cell_match_cache[cell] = {}
        return self._resource_cell_content_cache[cell]

    def _resource_icon_band_features(self, name, template):
        from module.jiangnan.recognition.cargo_grid import variants
        if name not in self._resource_icon_band_cache:
            self._resource_icon_band_cache[name] = variants(template)
        return self._resource_icon_band_cache[name]

    def _resource_icon_content_score(self, cell, name, template):
        from module.jiangnan.recognition.cargo_grid import similarity
        content = self._resource_cell_content(cell)
        cache = self._resource_cell_match_cache[cell]
        if name not in cache:
            cache[name] = similarity(content, self._resource_icon_band_features(name, template))
        return cache[name]

    def _resource_content_scores(self, cells):
        """返回每个格子对全部货物模板的实际图像匹配分数。"""
        if not self._resource_icon_templates:
            self._load_resource_icon_templates()
        return {
            cell: {
                name: self._resource_icon_content_score(cell, name, template)
                for name, template in self._resource_icon_templates.items()
            }
            for cell in cells
        }

    def _find_resource_icon_content(
        self, resource, cells, validate=True, threshold=0.25
    ):
        """在黄框候选中按实际图标内容查找目标货物。"""
        if not self._resource_icon_templates:
            self._load_resource_icon_templates()
        template = self._resource_icon_templates.get(resource)
        if template is None:
            logger.warning(f'Resource icon template is missing: {resource}')
            return None
        scored = sorted((
            (
                self._resource_icon_content_score(cell, resource, template),
                cell,
            )
            for cell in cells
        ), reverse=True)
        if not scored:
            return None
        best_score, best_cell = scored[0]
        second_score = scored[1][0] if len(scored) > 1 else 0.0
        logger.attr(
            f'AllocationContentIcon_{resource}',
            f'target={best_score:.3f}, second_cell={second_score:.3f}',
        )
        if validate and (
            best_score < threshold
            or (
                len(scored) > 1
                and best_score - second_score
                < self.RESOURCE_ICON_CELL_MARGIN
            )
        ):
            logger.warning(f'Ambiguous resource content cells: {resource}')
            return None
        return best_cell, float(best_score)

    def scan_local_resource_layout(self, source, max_pages=10):
        """两行步进遍历黄框，并逐格识别其中实际显示的货物图标。"""
        if not self.is_resource_page():
            logger.warning('Allocation resource page is not open')
            return False
        if not self._reset_resource_top_boundary():
            return False
        page = allocation_layout_page(source)
        view_start = 0
        yellow_total = 0
        seen_borders = {}
        yellow_positions = set()
        observations = {}

        for page_index in range(max_pages):
            if page_index:
                view_start = page_index * self.RESOURCE_VIEW_STRIDE
                # Reuse the measured offset, including any residual from the last page.
                if not self._move_resource_to_view(view_start, view_start + self.RESOURCE_VIEW_ROWS - 1):
                    return False
            self.device.screenshot()
            if not self.is_resource_page():
                return False
            cells = self.find_resource_cells()
            visible = self._resource_cell_layout(cells)
            # A missing contour must not turn an incomplete scan into a shorter layout.
            slots = {(r, c) for r, c, _ in visible}
            if slots != {(r, c) for r in range(self.RESOURCE_VIEW_ROWS) for c in range(4)} or len(visible) != len(slots):
                logger.warning(f'Incomplete allocation grid: {source}, row={view_start}')
                return False
            yellow_cells = set(self._yellow_resource_cells([cell for _, _, cell in visible]))
            # 同一页的黄框共享一张快照，避免为每个格子复制整帧。
            page_image = self.device.image.copy()
            yellow_total += len(yellow_cells)
            for screen_row, column, cell in visible:
                position = (view_start + screen_row, column)
                local = cell in yellow_cells
                if seen_borders.setdefault(position, local) != local:
                    logger.warning(f'Inconsistent local cargo border: {source}, cell={position}')
                    return False
                if not local:
                    continue
                yellow_positions.add(position)
                observations.setdefault(position, []).append(
                    (page_image, cell)
                )
            yellow_rows = {
                row for row, _, cell in visible if cell in yellow_cells
            }
            white_rows = {
                row for row, _, cell in visible if cell not in yellow_cells
            }
            logger.attr(
                'AllocationLayoutRecognition',
                f'city={source}, first_row={view_start}, '
                f'yellow={len(yellow_cells)}, '
                f'yellow_positions={len(yellow_positions)}',
            )
            if not yellow_rows or (
                white_rows and max(white_rows) >= max(yellow_rows)
            ):
                break
        else:
            logger.warning(f'Allocation scan ended before local boundary: {source}')
            return False

        ordered_positions = sorted(yellow_positions)
        if ordered_positions != [divmod(i, 4) for i in range(len(ordered_positions))]:
            logger.warning(f'Gap in local cargo cells: {source}')
            return False
        if not ordered_positions and seen_borders:
            # A transient loss of the yellow border must not erase a productive city.
            self.device.sleep(.3)
            self.device.screenshot()
            if not self.is_resource_page():
                return False
            fresh = self.find_resource_cells()
            if ({(r, c) for r, c, _ in self._resource_cell_layout(fresh)} != slots
                    or self._yellow_resource_cells(fresh)):
                return False
            self.resource_layout.replace_status(page, '无生产')
            logger.info(
                f'Allocation layout updated: city={source}, status=无生产'
            )
            return True
        if not self._resource_icon_templates:
            self._load_resource_icon_templates()
        resources = list(self._resource_icon_templates)
        if not ordered_positions or not resources:
            logger.warning(
                f'No local allocation resources recognized: {source}, '
                f'yellow_cells={yellow_total}'
            )
            return False

        # 第一阶段已经完整确定黄框范围。第二阶段才把保存下来的黄框格
        # 送入图标识别；白框从未进入内容分类器。
        logger.info(
            f'Allocation yellow range confirmed: city={source}, '
            f'positions={len(ordered_positions)}; start icon recognition'
        )
        scored_observations = {}
        live_image = self.device.image
        try:
            for position in ordered_positions:
                scored_observations[position] = []
                for image, cell in observations.get(position, []):
                    self.device.image = image
                    scores = self._resource_content_scores([cell])
                    scored_observations[position].append(
                        scores.get(cell, {})
                    )
        finally:
            self.device.image = live_image

        matrix = np.zeros((len(ordered_positions), len(resources)), dtype=float)
        for row, position in enumerate(ordered_positions):
            samples = scored_observations.get(position, [])
            for column, resource in enumerate(resources):
                values = [
                    float(sample.get(resource, 0.0)) for sample in samples
                ]
                matrix[row, column] = (
                    float(np.median(values)) if values else 0.0
                )

        # 每种货物在列表中只出现一次。全局唯一匹配仅用于消除形状相近
        # 图标的局部歧义，不引入仓库顺序、城市产地或预期货物列表。
        rows, columns = linear_sum_assignment(-matrix)
        recognized = {}
        weak = []
        for row, column in zip(rows, columns):
            position = ordered_positions[int(row)]
            resource = resources[int(column)]
            score = float(matrix[int(row), int(column)])
            ranked = np.sort(matrix[int(row)])[::-1]
            second = float(ranked[1]) if len(ranked) > 1 else 0.0
            logger.attr(
                f'AllocationRecognized_{position[0]}_{position[1]}',
                f'{resource}:{score:.3f}, local_second={second:.3f}',
            )
            if score < 0.25:
                weak.append((position, resource, round(score, 3)))
            recognized[resource] = position
        if weak or len(recognized) != len(ordered_positions):
            logger.warning(
                f'Allocation icon recognition incomplete: city={source}, '
                f'weak={weak}, recognized={len(recognized)}/'
                f'{len(ordered_positions)}'
            )
            return False
        self.resource_layout.replace_layout(page, recognized)
        logger.info(
            f'Allocation layout updated: city={source}, '
            f'resources={len(recognized)}'
        )
        return True

    def _infer_visible_global_row(
        self, layout, configured_layout, allowed_first_rows=None
    ):
        """一次扫描全部可见图标，按辅助信息推断画面首个完整行。

        对每个候选首行，只比较该位置在辅助信息中应出现的图标。这样每
        个可见格只裁取一次图标区域，也不用把每个格子和全部货物
        做笛卡尔积比较。返回 None 表示证据不足，调用方必须走安全兜底。
        """
        self._visible_stock_cells = {}
        if not layout or not configured_layout:
            return None
        if not self._resource_icon_templates:
            self._load_resource_icon_templates()

        reverse_layout = {
            tuple(position): name
            for name, position in configured_layout.items()
        }
        max_row = max(
            (position[0] for position in configured_layout.values()),
            default=-1,
        )
        if max_row < 0:
            return None

        sampled = list(layout)
        sample_count = len(sampled)
        cell_features = {
            cell: self._cell_icon_features(cell)
            for _, _, cell in sampled
        }
        logger.attr(
            'AllocationCalibrationSamples',
            [(row, column, cell) for row, column, cell in sampled],
        )

        if allowed_first_rows is not None:
            allowed_first_rows = set(allowed_first_rows)

        candidates = []
        minimum_matches = min(4, len(configured_layout))
        for first_row in range(max_row + 1):
            # 一次 120px 的短拖最多只会跨过约三行。物资图标中存在
            # 外形相近的纸张/布匹，若不结合上一屏的位置约束，少量弱
            # 特征可能把第 2 行误判成第 13 行，继而触发整表回顶重扫。
            if (
                allowed_first_rows is not None
                and first_row not in allowed_first_rows
            ):
                continue
            scores = []
            matches = []
            for screen_row, column, cell in sampled:
                name = reverse_layout.get((first_row + screen_row, column))
                features = cell_features.get(cell)
                template = self._resource_icon_templates.get(name)
                if name is None or features is None or template is None:
                    continue
                score = self._compare_cell_to_template(
                    features, name, template,
                )
                scores.append(score)
                if score >= self.RESOURCE_CALIBRATION_ICON_THRESHOLD:
                    matches.append((name, score))
            if len(matches) < minimum_matches:
                continue
            # Cap individual votes and reward agreement across the grid.
            quality = (sum(min(score, .8) for score in scores) / len(scores)
                       + .15 * len(matches) / sample_count)
            candidates.append((quality, len(matches), first_row, matches))

        if not candidates:
            logger.info('Allocation icon calibration has insufficient votes')
            return None
        candidates.sort(reverse=True)
        quality, votes, selected, matches = candidates[0]
        second_quality = candidates[1][0] if len(candidates) > 1 else 0.0
        if quality - second_quality < self.RESOURCE_CALIBRATION_MARGIN:
            logger.warning(
                f'Ambiguous allocation page position: row={selected}, '
                f'score={quality:.3f}, second={second_quality:.3f}'
            )
            return None
        logger.attr(
            'AllocationIconCalibrationRow',
            f'row={selected}, votes={votes}/{sample_count}, '
            f'score={quality:.3f}, anchors='
            + ','.join(f'{name}:{score:.2f}' for name, score in matches),
        )
        # Keep only strong anchors already scored during row calibration.
        # They are valid solely for this view and never authorize a click.
        if votes >= 3 and quality - second_quality >= .08:
            positions = {(r + selected, c): cell for r, c, cell in sampled}
            self._visible_stock_cells = {
                name: positions[tuple(configured_layout[name])]
                for name, score in sorted(matches, key=lambda item: -item[1])
                if score >= .96
            }
        return selected

    def _click_calibrated_resource(
        self, resource, expected_position, visible_layout, first_row,
        allow_automatic_export=False, confirmed_only=False,
    ):
        """目标位于当前画面时，按配置格定位并用图标做最终确认。"""
        expected_row, expected_column = expected_position
        screen_row = expected_row - first_row
        cell = next((
            item_cell
            for item_row, item_column, item_cell in visible_layout
            if item_row == screen_row and item_column == expected_column
        ), None)
        if cell is None:
            return None
        score = self._verify_resource_cell_identity(cell, resource)
        if not score or (confirmed_only and self._resource_identity_tentative):
            logger.warning(
                f'Configured resource cell failed icon verification: '
                f'{resource}, global_row={expected_row}, '
                f'column={expected_column}'
            )
            return None
        if (not allow_automatic_export
                and cell not in self._yellow_resource_cells([cell])):
            logger.warning(
                f'Refuse non-local calibrated allocation cell: {resource}'
            )
            self.last_error = 'resource_not_local'
            return False
        x, y = cell
        logger.info(
            f'Select allocation resource by calibrated layout: {resource}, '
            f'row={expected_row}, column={expected_column}, '
            f'center=({x}, {y}), score={score:.3f}'
        )
        self.last_resource_screen = (int(x), int(y))
        self.last_resource_grid = (int(expected_row), int(expected_column))
        self.last_resource_icon_score = float(score)
        if not getattr(self, '_resource_identity_tentative', False):
            from module.jiangnan.recognition.cargo_grid import snapshot_neighbors
            self._stock_neighbors = snapshot_neighbors(
                self.device.image, getattr(self, '_visible_stock_cells', {}), resource, cell)
        self.device.click(Button(
            area=(), color=(),
            button=(x - 32, int(y) - 28, x + 32, int(y) + 28),
            name=f'ALLOCATION_RESOURCE_CALIBRATED_{resource}',
        ))
        self.device.sleep(0.8)
        self.device.screenshot()
        return self.is_resource_page()

    def _try_visible_resource_swap(self, resource, expected, layout, visible, first_row):
        # A visible two-way swap needs no top reset. Verify both yellow cells
        # independently. Only transport() may submit evidence after selection.
        cells = {(first_row + row, col): cell for row, col, cell in visible}
        old_cell = cells.get(expected)
        if old_cell is None or len(cells) != len(visible):
            return None
        yellow = set(self._yellow_resource_cells(list(cells.values())))
        if old_cell not in yellow or len(yellow) < 2:
            return None
        candidate = self._find_resource_icon_content(resource, cells=list(yellow), validate=True)
        if candidate is None or candidate[0] == old_cell:
            return None
        observed = next((pos for pos, cell in cells.items() if cell == candidate[0]), None)
        owners = {pos: name for name, pos in layout.items()}
        displaced = owners.get(observed)
        if not displaced or len(owners) != len(layout) or owners.get(expected) != resource:
            return None
        if (not self._verify_resource_cell_identity(old_cell, displaced)
                or self._resource_identity_tentative):
            return None
        selected = self._click_calibrated_resource(
            resource, observed, visible, first_row, confirmed_only=True,
        )
        if selected:
            self._allocation_position_evidence = {resource: observed, displaced: expected}
        return selected

    def _select_resource_from_current_position(
        self, resource, expected_position, configured_layout, max_moves=20,
        allow_automatic_export=False,
    ):
        """从列表当前停留位置定位目标；无法可靠定位时返回 None。"""
        self._resource_view_start = None
        self._resource_scroll_offset = None
        self.device.screenshot()
        previous_row = None
        previous_direction = None
        measured_origin = None
        visited = set()
        for move in range(max_moves + 1):
            if not self.is_resource_page():
                return False
            cells = self.find_resource_cells()
            visible_layout = self._resource_cell_layout(cells)
            allowed_first_rows = None
            if previous_row is not None:
                if previous_direction == 'down':
                    allowed_first_rows = range(
                        previous_row, previous_row + 4
                    )
                else:
                    allowed_first_rows = range(
                        max(0, previous_row - 3), previous_row + 1
                    )
            if measured_origin is not None and visible_layout:
                # Project the old first cell into the new frame. A clipped
                # first row can disappear even after a sub-row movement.
                first_y = min(cell[1] for _, _, cell in visible_layout)
                delta = (first_y - measured_origin) / self.RESOURCE_ROW_HEIGHT
                predicted = previous_row + round(delta)
                if abs(delta - round(delta)) < .15 and predicted in allowed_first_rows:
                    allowed_first_rows = (predicted,)
            first_row = self._infer_visible_global_row(
                visible_layout,
                configured_layout,
                allowed_first_rows=allowed_first_rows,
            )
            if first_row is None and allowed_first_rows is not None:
                # The swipe may travel farther/shorter than expected.  Retry
                # against the complete configured layout instead of declaring
                # the current screen unlocatable because it left a fixed band.
                logger.warning(
                    'Allocation local row window missed; retry full-layout calibration'
                )
                first_row = self._infer_visible_global_row(
                    visible_layout,
                    configured_layout,
                    allowed_first_rows=None,
                )
            if first_row is None:
                return None

            expected_row, _ = expected_position
            visible_rows = [row for row, _, _ in visible_layout]
            if not visible_rows:
                return None
            last_row = first_row + max(visible_rows)
            if first_row <= expected_row <= last_row:
                selected = self._click_calibrated_resource(
                    resource,
                    expected_position,
                    visible_layout,
                    first_row,
                    allow_automatic_export=allow_automatic_export,
                )

                if selected is not None or allow_automatic_export:
                    return selected
                return self._try_visible_resource_swap(
                    resource, expected_position, configured_layout, visible_layout, first_row,
                )

            if first_row in visited or move == max_moves:
                logger.warning('Allocation page row calibration did not advance')
                return None
            visited.add(first_row)
            downward = expected_row > last_row
            row_gap = (
                expected_row - last_row
                if downward else first_row - expected_row
            )
            drag_distance = 115 if row_gap <= 1 else 220
            if not downward and expected_row == 0 and first_row <= 2:
                # Leave room for input slop at the physical top.
                drag_distance += 24
            start_y = 420 if downward else 300
            end_y = (
                max(170, start_y - drag_distance)
                if downward else min(550, start_y + drag_distance)
            )
            before = self._resource_grid_image()
            after = self._scroll_resource_page(
                (850, start_y), (850, end_y), 'ALLOCATION_RESOURCE_LOCATE', 0.4,
            )
            if after is None:
                return False
            if self._list_stationary(before, after):
                logger.warning('Allocation resource list stopped before target')
                return None
            measured_origin = None
            if isinstance(before, np.ndarray) and isinstance(after, np.ndarray):
                first, second = (before, after) if downward else (after, before)
                shift, score = self._estimate_scroll_shift(first, second, correct_period=False)
                if shift is not None and score >= .9 and 4 <= shift <= drag_distance + 25:
                    old_y = min(cell[1] for _, _, cell in visible_layout)
                    measured_origin = old_y + (-shift if downward else shift)
                    logger.attr('AllocationMeasuredDrag', f'shift={shift}, score={score:.3f}')
            logger.attr(
                'AllocationAdaptiveDrag',
                f'first_row={first_row}, target_row={expected_row}, '
                f'gap={row_gap}, distance={drag_distance}, '
                f'direction={"down" if downward else "up"}',
            )
            previous_row = first_row
            previous_direction = 'down' if downward else 'up'
        return None

    def _select_resource_at_position(
        self, resource, position, view_start, threshold=None,
        allow_automatic_export=False,
    ):
        """在已知分页中只验证辅助信息指定的一个格子。"""
        expected_row, expected_column = position
        screen_row = int(expected_row) - int(view_start)
        if not 0 <= screen_row < self.RESOURCE_VIEW_ROWS:
            return False

        self.device.screenshot()
        if not self.is_resource_page():
            return False
        cells = self.find_resource_cells()
        visible_layout = self._resource_cell_layout(cells)
        cell = next((
            item_cell
            for item_row, item_column, item_cell in visible_layout
            if item_row == screen_row and item_column == expected_column
        ), None)
        if cell is None:
            # 方框轮廓受缺货角标干扰时，仍只允许在指定
            # 行列的小范围内找格子，不扩大到整屏。
            logical_y = (
                self.RESOURCE_FIRST_ROW_Y
                + screen_row * self.RESOURCE_ROW_HEIGHT
            )
            cell = self.find_resource_cell(expected_column, logical_y)
        if cell is None:
            logger.warning(
                f'Allocation configured cell is missing: {resource}, '
                f'position={position}, view_start={view_start}'
            )
            return False
        if (not allow_automatic_export
                and cell not in self._yellow_resource_cells([cell])):
            logger.warning(
                f'Refuse non-local allocation resource with white border: '
                f'{resource}, position={position}'
            )
            self.last_error = 'resource_not_local'
            return False

        score = self._verify_resource_cell_identity(
            cell,
            resource,
            threshold=(0.25 if threshold is None else threshold),
        )
        if not score:
            logger.warning(
                f'Allocation configured cell icon mismatch: {resource}, '
                f'position={position}, view_start={view_start}'
            )
            self.last_error = 'resource_identity_mismatch'
            return False

        if getattr(self, 'last_error', None) == 'resource_identity_mismatch':
            self.last_error = None
        x, y = cell
        logger.info(
            f'Select allocation resource by page hint: {resource}, '
            f'row={expected_row}, column={expected_column}, '
            f'view_start={view_start}, center=({x}, {y}), '
            f'score={score:.3f}'
        )
        self.last_resource_screen = (int(x), int(y))
        self.last_resource_grid = (
            int(expected_row), int(expected_column)
        )
        self.last_resource_icon_score = float(score)
        self.device.click(Button(
            area=(), color=(),
            button=(x - 32, int(y) - 28, x + 32, int(y) + 28),
            name=f'ALLOCATION_RESOURCE_HINT_{resource}',
        ))
        self.device.sleep(0.8)
        self.device.screenshot()
        return self.is_resource_page()

    def _scan_resource_views(
        self, resource, configured_layout, layout_page=None
    ):
        """辅助格失配时，两行步进快速遍历黄边区。"""
        max_row = max(
            (position[0] for position in configured_layout.values()),
            default=0,
        )
        # The hint may omit new local goods (Ningbo's net moved from row 5
        # to row 6). Its old length cannot bound a recovery scan. Use the
        # known cargo library as a finite upper bound; the live yellow/white
        # boundary below still stops the scan as soon as local goods end.
        max_row = max(max_row, (len(getattr(self, '_resource_icon_templates', {})) - 1) // 4)
        starts = self._resource_view_starts(max_row)
        self._resource_scroll_offset = None
        self._resource_view_start = None
        best = None
        yellow_positions = set()
        self._allocation_position_evidence = None
        old_position = configured_layout.get(resource)
        old_position_frame = None

        for view_start in starts:
            if not self._move_resource_to_view(view_start, max_row):
                return False
            self.device.screenshot()
            if not self.is_resource_page():
                return False

            # 每屏只找一次所有格子和黄边框。白底格既不提取
            # SIFT 特征，也不继续向下扫描。
            cells = self.find_resource_cells()
            visible_layout = self._resource_cell_layout(cells)
            yellow_cells = set(self._yellow_resource_cells([cell for _, _, cell in visible_layout]))
            yellow_positions.update(
                (int(view_start + screen_row), int(column))
                for screen_row, column, cell in visible_layout
                if cell in yellow_cells
            )
            visible_cells = [
                cell for _, _, cell in visible_layout
                if cell in yellow_cells
            ]
            if old_position_frame is None and layout_page is not None:
                for screen_row, column, cell in visible_layout:
                    if ((view_start + screen_row, column) == old_position
                            and cell in yellow_cells):
                        old_position_frame = (self.device.image.copy(), cell)
                        break
            candidate = self._find_resource_icon_content(
                resource,
                cells=visible_cells,
                validate=True,
                threshold=0.25,
            )
            if candidate is not None:
                cell, score = candidate
                item = next((
                    (screen_row, column)
                    for screen_row, column, item_cell in visible_layout
                    if item_cell == cell
                ), None)
                if item is not None and (
                    best is None or score > best[0]
                ):
                    screen_row, column = item
                    best = (
                        float(score), int(view_start),
                        (int(view_start + screen_row), int(column)),
                    )
            logger.attr(
                'AllocationResourceFastScan',
                f'{resource}: first_row={view_start}, '
                f'yellow={len(visible_cells)}, '
                f'best={0.0 if best is None else best[0]:.3f}',
            )

            # 黄边货物从列表顶部连续排列。同一屏已出现
            # 黄边之后的白底格，说明最后一行黄边已完整展示。
            # 保留的一行重叠使这个终止判断不依赖滑动精度。
            yellow_rows = {
                screen_row
                for screen_row, _, cell in visible_layout
                if cell in yellow_cells
            }
            white_rows = {
                screen_row
                for screen_row, _, cell in visible_layout
                if cell not in yellow_cells
            }
            if not yellow_rows or (
                white_rows and max(white_rows) >= max(yellow_rows)
            ):
                logger.info(
                    f'Allocation local-resource boundary reached at '
                    f'first_row={view_start}'
                )
                break

        if best is None or best[0] < 0.25:
            logger.warning(f'Resource icon not recognized: {resource}')
            self.last_error = 'resource_icon_not_found'
            return False

        score, view_start, observed = best
        evidence = None
        if (layout_page is not None and yellow_positions
                and sorted(yellow_positions) == [divmod(i, 4) for i in range(len(yellow_positions))]):
            evidence = {resource: observed}
            displaced = next((name for name, position in configured_layout.items()
                              if name != resource and tuple(position) == observed), None)
            if displaced is not None and old_position_frame is not None:
                image, cell = old_position_frame
                current_image = self.device.image
                try:
                    self.device.image = image
                    confirmed = self._verify_resource_cell_identity(cell, displaced)
                finally:
                    self.device.image = current_image
                if confirmed and not self._resource_identity_tentative:
                    evidence[displaced] = old_position
        logger.info(
            f'Allocation fast scan located resource: {resource}, '
            f'position={observed}, view_start={view_start}, score={score:.3f}'
        )
        # 遍历结束后直接回到最佳屏，只复核已识别到的
        # 那一格，不再从顶部逐屏重放识别。
        if not self._move_resource_to_view(view_start, max_row):
            return False
        selected = self._select_resource_at_position(
            resource,
            observed,
            view_start,
            threshold=0.25,
        )
        # A click is not proof of selection. transport() checks the live
        # capacity and in-transit line before submitting this observation.
        if selected and not getattr(self, '_resource_identity_tentative', False):
            self._allocation_position_evidence = evidence
        return selected

    def select_resource(self, resource, source=None):
        """选择黄边本地货物或经明确配置的城市自动产出货物。"""
        self._allocation_position_evidence = {}
        self._visible_stock_cells = {}
        self._stock_neighbors = {}
        self._neighbor_counts = {}
        resource = self.normalize_resource_name(resource)
        self.last_resource_screen = None
        self.last_resource_grid = None
        self.last_resource_icon_score = 0.0
        self._resource_identity_tentative = False
        resources = WAREHOUSE_RESOURCES + WAREHOUSE_SPECIAL_RESOURCES
        if resource not in resources:
            logger.warning(f'Unknown allocation resource: {resource}')
            return False
        if not self.is_resource_page():
            logger.warning('Not in resource selection page')
            return False

        self._load_resource_icon_templates()
        if resource not in self._resource_icon_templates:
            logger.warning(f'Resource icon mapping is missing: {resource}')
            self.last_error = 'resource_icon_missing'
            return False

        layout_page = allocation_layout_page(source or '应天府')
        configured_layout = self.resource_layout.load(layout_page)
        expected_position = configured_layout.get(resource)
        if resource in AUTOMATIC_EXPORT_RESOURCES.get(source, ()):
            # 自动产出的菜肴没有餐馆，因此鸡鸣山的黄边辅助表为空。
            # 使用完整默认顺序定位，并通过图标确认目标。
            default_layout = {name: divmod(index, 4)
                              for index, name in enumerate(resources)}
            expected_position = default_layout[resource]
            selected = self._select_resource_from_current_position(
                resource, expected_position, default_layout,
                allow_automatic_export=True,
            )
            if selected is not None:
                return selected
            view_start = (
                expected_position[0] // self.RESOURCE_VIEW_STRIDE
            ) * self.RESOURCE_VIEW_STRIDE
            if not self._move_resource_to_view(
                view_start, expected_position[0],
            ):
                return False
            return self._select_resource_at_position(
                resource, expected_position, view_start,
                allow_automatic_export=True,
            )
        if expected_position is None:
            logger.warning(
                f'Refuse exporting non-local resource: source={source}, '
                f'resource={resource}; not present in yellow-border layout'
            )
            self.last_error = 'resource_not_local'
            return False


        # Legacy all-goods pages require a complete independent scan. Never
        # infer membership by trimming the old order to a yellow cell count.
        if (set(resources) - {'铜镜', '海月', '明瓦'}).issubset(configured_layout):
            if not self.scan_local_resource_layout(source or '应天府'):
                return False
            configured_layout = self.resource_layout.load(layout_page)
            expected_position = configured_layout.get(resource)
            if expected_position is None:
                self.last_error = 'resource_not_local'
                return False

        selected = self._select_resource_from_current_position(
            resource, expected_position, configured_layout,
        )
        if selected is not None:
            return selected

        # 辅助格失效才进入快速学习：每次滑两行、保留
        # 一行重叠，只识别黄边格，看到完整白底行即停止。
        logger.warning(
            f'Allocation yellow-layout hint mismatch; fast rescan: '
            f'{source}/{resource}'
        )
        return self._scan_resource_views(
            resource,
            configured_layout,
            layout_page=layout_page,
        )

    @staticmethod
    def _parse_inventory_text(value):
        result = {}
        for line in str(value or '').splitlines():
            matched = re.match(r'^\s*([^:：]+)\s*[:：]\s*(-?\d+)\s*$', line)
            if matched:
                result[matched.group(1).strip()] = int(matched.group(2))
        return result

    def _configured_resource_remaining(self, destination, resource):
        """返回配置库存推导的单物资剩余容量；未知时返回 None。"""
        resource = self.normalize_resource_name(resource)
        if resource not in WAREHOUSE_RESOURCES:
            # 徽州共享仓库不能用单物资 capacity-inventory 校验。
            return None
        city_key = CITY_NAME_TO_KEY.get(destination)
        if city_key is None:
            return None
        capacity = self.config.cross_get(
            keys=(
                f'JiangnanWarehouseInventory.'
                f'warehouse_{city_key}.Capacity'
            ),
            default=None,
        )
        inventory_text = self.config.cross_get(
            keys=(
                f'JiangnanWarehouseInventory.'
                f'warehouse_{city_key}.Inventory'
            ),
            default='',
        )
        try:
            capacity = int(capacity)
        except (TypeError, ValueError):
            return None
        inventory = self._parse_inventory_text(inventory_text).get(resource)
        if inventory is None or inventory < 0 or capacity <= 0:
            return None
        return max(0, capacity - inventory)

    def _allocation_ledger(self):
        from module.jiangnan.logistics.inventory_state import JiangnanInventoryState
        return (getattr(self.config, '_jiangnan_inventory_state', None)
                or JiangnanInventoryState(self.config))

    def _reconcile_inventory_from_remaining(
        self, destination, resource, actual_remaining
    ):
        """用游戏实时剩余容量反推并回写目的城市的单项库存。"""
        resource = self.normalize_resource_name(resource)
        city_key = CITY_NAME_TO_KEY.get(destination)
        if city_key is None or resource not in WAREHOUSE_RESOURCES:
            return False
        capacity_key = (
            f'JiangnanWarehouseInventory.'
            f'warehouse_{city_key}.Capacity'
        )
        try:
            capacity = int(self.config.cross_get(
                keys=capacity_key, default=None
            ))
            remaining = int(actual_remaining)
        except (TypeError, ValueError):
            return False
        if capacity <= 0 or remaining < 0 or remaining > capacity:
            logger.warning(
                f'Cannot reconcile inventory from invalid capacity: '
                f'city={destination}, resource={resource}, '
                f'capacity={capacity}, remaining={remaining}'
            )
            return False

        state = self._allocation_ledger()
        inventory = state.load_inventories((destination,))[destination]
        previous = int(inventory.get(resource, -1))
        inferred = capacity - remaining
        if remaining == 0 and previous > capacity:
            # “剩余 0”只能证明库存不低于上限，无法得知具体溢出量。
            # 保留已经扫描到的更大值，避免把真实溢出库存压回上限。
            inferred = previous
        if previous == inferred and not state.data.get('production_inputs', {}).get(destination, {}).get(resource):
            if remaining > 0:
                state.record_inventory_check(destination, (resource,))
            return False

        if not state.reconcile_live_inventory(destination, {resource: inferred}, reason='调配页剩余容量'):
            return False
        self.last_reconciled_inventory = (
            destination, resource, int(inferred), int(inferred - previous)
        )
        logger.warning(
            f'Reconcile warehouse inventory from live allocation page: '
            f'{destination} {resource} {previous} -> {inferred}, '
            f'capacity={capacity}, remaining={remaining}'
        )
        return True

    def _reconcile_source_inventory(self, source, resource, actual_stock):
        """Replace the source baseline with the stock shown on the selected tile."""
        city_key = CITY_NAME_TO_KEY.get(source)
        resource = self.normalize_resource_name(resource)
        if city_key is None or resource not in (
            WAREHOUSE_RESOURCES + WAREHOUSE_SPECIAL_RESOURCES
        ):
            return False
        try:
            actual_stock = int(actual_stock)
        except (TypeError, ValueError):
            return False
        if actual_stock < 0:
            return False
        state = self._allocation_ledger()
        inventory = state.load_inventories((source,))[source]
        previous = int(inventory.get(resource, -1))
        pending = state.data.get('production_inputs', {}).get(source, {})
        readings = {resource: actual_stock}
        # Never settle an unrelated pending expense or large discrepancy
        # from a neighboring tile. Only the selected tile is authoritative.
        for name, count in getattr(self, '_neighbor_counts', {}).items():
            old = inventory.get(name, -1)
            if (name != resource and name in WAREHOUSE_RESOURCES and name not in pending
                    and name not in getattr(state, '_production_cost_reservations', {}).get(source, {})
                    and old >= 100 and abs(old - count) <= min(500, old // 5)):
                readings[name] = count
        self._neighbor_counts = {}
        if previous == actual_stock and not pending.get(resource):
            if all(inventory.get(key) == value for key, value in readings.items()):
                state.record_inventory_check(source, tuple(readings))
            else:
                state.reconcile_live_inventory(source, readings, reason='调配页同屏库存')
            return False
        if not state.reconcile_live_inventory(source, readings, reason='调配页来源库存'):
            return False
        self.last_reconciled_source_inventory = (
            source, resource, actual_stock, actual_stock - previous
        )
        logger.warning(
            f'Reconcile source stock from live allocation tile: '
            f'{source} {resource} {previous} -> {actual_stock}'
        )
        return True

    def verify_selected_resource(
        self, destination, resource, actual_remaining, source=None
    ):
        """按配置库存校验图标识别结果。

        返回目的地剩余容量；无法可靠确认时返回 None，宁可取消
        本笔运输，也不把另一种货物错误发出。
        """
        expected = self._configured_resource_remaining(destination, resource)
        if getattr(self, '_resource_identity_tentative', False) and (
            expected is None or actual_remaining is None
        ):
            logger.warning(
                f'Allocation icon close tie lacks capacity confirmation: '
                f'{resource}; refuse departure'
            )
            return None
        if actual_remaining is None:
            return actual_remaining
        if expected is None:
            # A strong, unambiguous icon can establish identity even when the
            # prior stock is missing. Keep the live destination baseline.
            reconciled = self._reconcile_inventory_from_remaining(
                destination, resource, actual_remaining
            )
            if not reconciled and resource in WAREHOUSE_SPECIAL_RESOURCES:
                logger.info(
                    f'Destination shared capacity does not identify '
                    f'individual special-goods stock: '
                    f'{destination} {resource}'
                )
            return actual_remaining
        if abs(int(actual_remaining) - expected) <= 5:
            logger.info(
                f'Allocation resource verified by capacity: '
                f'{resource}, remaining={actual_remaining}'
            )
            self._reconcile_inventory_from_remaining(
                destination, resource, actual_remaining
            )
            return actual_remaining

        layout_page = allocation_layout_page(source or '应天府')
        configured_position = self.resource_layout.position(
            layout_page, resource
        )
        if (configured_position is None
                and source is not None
                and resource in AUTOMATIC_EXPORT_RESOURCES.get(source, ())):
            # 鸡鸣山菜肴等自动产物不在本地生产黄边表里，但选择时已
            # 按固定货物顺序定位并核对图标。目的地旧库存失准时，
            # 仍可用同一固定格位做强匹配复核。
            resources = WAREHOUSE_RESOURCES + WAREHOUSE_SPECIAL_RESOURCES
            configured_position = divmod(resources.index(resource), 4)
        strong_fixed_match = (
            not getattr(self, '_resource_identity_tentative', False)
            and configured_position is not None
            and tuple(self.last_resource_grid or ()) == tuple(configured_position)
            and float(self.last_resource_icon_score or 0.0)
            >= self.RESOURCE_ICON_STRONG_THRESHOLD
        )
        if strong_fixed_match:
            logger.warning(
                f'Configured inventory changed after its last scan: '
                f'resource={resource}, expected_remaining={expected}, '
                f'actual={actual_remaining}, '
                f'icon_score={self.last_resource_icon_score:.3f}; '
                f'accept strong fixed-cell recognition'
            )
            self._reconcile_inventory_from_remaining(
                destination, resource, actual_remaining
            )
            return actual_remaining

        logger.warning(
            f'Allocation icon verification failed: resource={resource}, '
            f'expected_remaining={expected}, actual={actual_remaining}; '
            'do not correct by row position'
        )
        return None

    def find_resource_cell(self, column, expected_y):
        """Select the nearest visible native frame in this grid column."""
        from module.jiangnan.recognition.cargo_grid import grid
        candidates = grid(self.device.image, (self.RESOURCE_GRID_X[column],))
        reference_x = self.RESOURCE_GRID_X[column]
        same_column = [
            center for center in candidates
            if abs(center[0] - reference_x) <= 35
        ]
        if not same_column:
            logger.warning(
                f'Unable to recognize resource grid column: {column}'
            )
            return None
        center = min(
            same_column,
            key=lambda point: abs(point[1] - expected_y),
        )
        if abs(center[1] - expected_y) > 65:
            logger.warning(
                f'Resource cell recognition too far from expected row: '
                f'expected={expected_y:.1f}, detected={center}'
            )
            return None
        logger.info(
            f'Resource cell recognized: column={column}, '
            f'expected_y={expected_y:.1f}, center={center}'
        )
        return center

    # ========================================================
    # Amount, departure and assignee
    # ========================================================

    @staticmethod
    def normalize_amount(amount):
        if isinstance(amount, bool):
            return None
        if isinstance(amount, float) and not amount.is_integer():
            return None
        if isinstance(amount, str) and not re.fullmatch(r'\d+', amount.strip()):
            return None
        try:
            amount = int(amount)
        except (TypeError, ValueError):
            return None
        return amount if amount > 0 else None

    def read_destination_capacity(self, max_value=100000):
        self.device.screenshot()
        area = self.anchored_area(
            ALLOCATION_RESOURCE_CHECK,
            AllocationCapacityOcr.DEFAULT_AREA,
        )
        capacity = self.read_digit_consensus(
            AllocationCapacityOcr,
            area,
            name='AllocationDestinationCapacity',
            max_value=max_value,
            allow_zero=True,
        )
        logger.attr('AllocationDestinationCapacity', capacity)
        return capacity

    def read_destination_in_transit(self, max_value=100000):
        """选中物资后，读取“正在运输的同类物资”右侧数字。"""
        self.device.screenshot()
        label_area = self.anchored_area(
            ALLOCATION_RESOURCE_CHECK, (340, 150, 530, 185),
        )
        x1, y1, x2, y2 = label_area
        image = getattr(self.device, 'image', None)
        if image is None or image.size == 0:
            return None
        label = image[y1:y2, x1:x2]
        if label.size == 0:
            return None
        from module.jiangnan.recognition.text import read_scored
        label_text, confidence = read_scored([label])[0]
        if label_text.strip() and confidence < .90:
            return None
        if not label_text:
            # Only an empty pair of lines on a confirmed resource page means no shipment.
            left, top, right, bottom = self.anchored_area(
                ALLOCATION_RESOURCE_CHECK, AllocationInTransitOcr.DEFAULT_AREA)
            line = image[top:bottom, left:right]
            if line.size and not read_scored([line])[0][0].strip() and self.is_resource_page():
                return 0
            return None
        if '运输' not in label_text:
            return None
        area = self.anchored_area(
            ALLOCATION_RESOURCE_CHECK,
            AllocationInTransitOcr.DEFAULT_AREA,
        )
        amount = self.read_digit_consensus(
            AllocationInTransitOcr, area,
            name='AllocationDestinationInTransit',
            max_value=max_value, allow_zero=True,
        )
        logger.attr('AllocationDestinationInTransit', amount)
        return amount

    def read_digit_consensus(
        self,
        ocr_type,
        area,
        name,
        max_value,
        allow_zero=False,
    ):
        """PP-OCRv6 tiny/small/medium 级联识别原始数字裁剪。"""
        raw = None
        if (getattr(self, '_stock_neighbors', None)
                and name in ('AllocationSelectedSourceStock', 'AllocationSelectedSourceStockFull')):
            from module.jiangnan.recognition.cargo_grid import read_with_neighbors
            full = name.endswith('Full')
            try:
                raw, extras = read_with_neighbors(self.device.image, area, self._stock_neighbors, full)
                if full:
                    self._neighbor_counts = {key: value for key, value in extras.items()
                                             if self._neighbor_counts.get(key) == value}
                else:
                    self._neighbor_counts = extras
            except (ValueError, OSError, RuntimeError, cv2.error) as exc:
                logger.warning(f'Skip incidental allocation readings: {exc}')
                self._neighbor_counts = {}
                self._stock_neighbors = {}
            if full:
                self._stock_neighbors = {}
        if raw is None:
            raw = ocr_type(area=area, lang='cnocr').ocr(self.device.image)
        if isinstance(raw, list):
            raw = raw[0] if len(raw) == 1 else ''
        digits = str(raw).strip()
        if not re.fullmatch(r'[0-9]+', digits):
            logger.warning(f'{name} OCR returned no digits: {raw!r}')
            return None
        value = int(digits)
        if value > max_value or (not allow_zero and value <= 0):
            logger.warning(f'{name} OCR value out of range: {value}')
            return None
        logger.info(f'{name} PP-OCRv6 result: {value}')
        return value

    def _confirm_selected_stock(self, area, candidates, retry_number_line=False):
        # The shifted crop starts two pixels lower than the normal number
        # line and can cut the top stroke of a leading 7 (7350 -> 350).
        # Confirm against the full glyph height, not another enlarged copy
        # of that clipped line. Still require consensus and a live candidate.
        height = self.device.image.shape[0]
        original_area = area
        area = (area[0], max(0, area[1] - 6), area[2], min(height, area[3] + 2))
        confirmed = read_confirmed_digits(self.device.image, area)
        if confirmed is not None and confirmed in candidates:
            logger.info(f'Allocation source stock confirmed by full-height crop consensus: {confirmed}')
            return confirmed
        if retry_number_line:
            # Paper's roll overlaps the first 7, and the old crop also cuts
            # the digit baseline. A lower, complete number line must agree
            # at original and enlarged size; history alone never restores it.
            number_line = (original_area[0], original_area[1] + 2,
                           original_area[2], min(height, original_area[3] + 4))
            confirmed = read_confirmed_digits(self.device.image, number_line)
            if confirmed is not None and confirmed in candidates:
                logger.info(f'Allocation source stock confirmed by number-line consensus: {confirmed}')
                return confirmed
        return None

    def _read_selected_source_stock(self):
        """Read the selected grid cell's live stock, not cached planner stock."""
        self._source_stock_is_lower_bound = False
        center = getattr(self, 'last_resource_screen', None)
        if center is None:
            return None
        x, y = center
        height, width = self.device.image.shape[:2]
        # The number sits at the lower right of the selected tile. The old
        # crop included the resource drawing and read a visible 0 as 20.
        area = (
            max(0, int(x) + 5), max(0, int(y) + 18),
            min(width, int(x) + 48), min(height, int(y) + 40),
        )
        if area[2] <= area[0] or area[3] <= area[1]:
            return None
        stock = self.read_digit_consensus(
            AllocationAmountOcr, area,
            name='AllocationSelectedSourceStock', max_value=100000,
            allow_zero=True,
        )
        # Even a four-digit value may look like one or two digits in the
        # narrow crop (4029 -> 29).  Always inspect the entire number line.
        full_area = (max(0, int(x) - 25), area[1], area[2], area[3])
        full_stock = self.read_digit_consensus(
            AllocationAmountOcr, full_area,
            name='AllocationSelectedSourceStockFull',
            max_value=100000, allow_zero=True,
        )
        if stock is not None and stock == full_stock and stock >= 100:
            expected = getattr(self, '_source_stock_hint', None)
            if (expected is not None and expected >= 1000
                    and len(str(expected)) > len(str(stock))
                    and str(expected).endswith(str(stock))):
                # Both crops share a vertical boundary and can drop the same
                # leading digit. Require independent evidence for the full count.
                if self._confirm_selected_stock(full_area, (expected,), retry_number_line=True) is not None:
                    return expected
                self._source_stock_is_lower_bound = True
                logger.warning(
                    f'Allocation source stock may have lost a leading digit: '
                    f'live={stock}, previous={expected}; use bound={stock}'
                )
                save = getattr(self, 'save_abnormal_screenshot', None)
                if callable(save):
                    save('allocation_source_prefix_unconfirmed')
                logger.info(f'Allocation source prefix OCR areas: '
                            f'center={center}, narrow={area}, full={full_area}, '
                            f'narrow_value={stock}, full_value={full_stock}, '
                            f'previous={expected}')
            return stock
        if full_stock is not None and full_stock >= 100:
            # The narrow crop can also lose a digit in the middle (2409 ->
            # 109).  A second full-width read with a slightly different
            # boundary must agree before that value can control departure.
            alternate_area = (
                max(0, int(x) - 31), max(0, int(y) + 20),
                area[2], min(height, int(y) + 42),
            )
            alternate = self.read_digit_consensus(
                AllocationAmountOcr, alternate_area,
                name='AllocationSelectedSourceStockAlternate',
                max_value=100000, allow_zero=True,
            )
            if full_stock != alternate and hasattr(self, '_confirm_selected_stock'):
                confirmed = self._confirm_selected_stock(alternate_area, (stock, full_stock, alternate))
                if confirmed is not None:
                    return confirmed
            expected = getattr(self, '_source_stock_hint', None)
            if (full_stock > 20000 and alternate is not None
                    and 1000 <= alternate <= 20000 and expected == alternate
                    and stock is not None and stock > 0
                    and str(alternate).endswith(str(stock))
                    and len(str(full_stock)) == len(str(alternate)) + 1
                    and any(str(full_stock)[:i] + str(full_stock)[i+1:] == str(alternate)
                            for i in (0, 1))):
                # Copper plates' dark icon stroke becomes an extra leading
                # digit (2640 -> 21640). Accept the smaller live reading only
                # when its suffix and a confirmed earlier stock agree too.
                self._source_stock_is_lower_bound = True
                logger.info(f'Allocation stock icon-stroke lower bound: narrow={stock}, '
                            f'full={full_stock}, alternate={alternate}, previous={expected}')
                return alternate
            if (alternate == full_stock and stock is not None
                    and expected is not None and expected >= 100
                    and len(str(full_stock)) == len(str(expected)) >= 4
                    and str(full_stock)[1:] == str(expected)[1:]
                    and str(full_stock).endswith(str(stock))
                    and full_stock != expected):
                # Both wide crops can include the same first glyph of the
                # resource icon: 1410 was read as 9410 in the live paper tile.
                # A previous scan agreeing on every other digit is enough to
                # bound the shipment, but not to overwrite exact inventory.
                bound = min(full_stock, expected)
                self._source_stock_is_lower_bound = True
                logger.warning(
                    'Allocation source stock first digit conflicts with '
                    f'previous scan: narrow={stock}, full={full_stock}, '
                    f'previous={expected}; use bound={bound}'
                )
                return bound
            # Both wide crops can include the same dark stroke of the icon.
            # The tea tile in the 23:14 log visibly held 3055, while both
            # crops read 23055 and the narrow crop read 55.  Per-item stock
            # cannot reach 20,000 here, so discard that shared false prefix.
            if (alternate == full_stock and full_stock > 20000
                    and stock is not None and stock > 0):
                suffix = int(str(full_stock)[1:])
                if (100 <= suffix <= 20000
                        and str(suffix).endswith(str(stock))):
                    logger.info(
                        f'Allocation stock ignored shared icon prefix: '
                        f'narrow={stock}, full={full_stock}, '
                        f'alternate={alternate}, stock={suffix}'
                    )
                    return suffix
            # A resource icon can add a false leading digit to just one wide
            # crop (4030 -> 24030 or 1887 -> 91887).  No known per-item
            # warehouse capacity approaches 20,000; keep the independently
            # supported suffix when only the prefixed reading exceeds it.
            if (stock is not None and stock > 0 and alternate is not None
                    and full_stock != alternate):
                if (full_stock <= 20000 < alternate
                        and str(full_stock).endswith(str(stock)[-2:])
                        and str(alternate).endswith(str(full_stock))):
                    logger.info(
                        f'Allocation stock ignored prefixed alternate crop: '
                        f'narrow={stock}, full={full_stock}, '
                        f'alternate={alternate}'
                    )
                    return full_stock
                # When the resource drawing overlaps the first two digits,
                # one crop can lose a repeated digit (2778 -> 278) while
                # the widest crop adds an icon prefix (2778 -> 22778).
                # Require the narrow suffix and this exact one-digit
                # deletion pattern before using the recovered count as a
                # conservative availability bound.
                if alternate > 20000 and 100 <= full_stock < 1000:
                    recovered = int(str(alternate)[1:])
                    digits = str(recovered)
                    if (1000 <= recovered <= 20000
                            and digits.endswith(str(stock))
                            and any(
                                digits[i] == digits[i + 1]
                                and digits[:i] + digits[i + 1:]
                                == str(full_stock)
                                for i in range(len(digits) - 1)
                            )):
                        self._source_stock_is_lower_bound = True
                        logger.info(
                            f'Allocation stock recovered repeated digit '
                            f'under icon: narrow={stock}, '
                            f'full={full_stock}, alternate={alternate}, '
                            f'bound={recovered}'
                        )
                        return recovered
                if (alternate <= 20000 < full_stock
                        and str(alternate).endswith(str(stock))
                        and str(full_stock).endswith(str(alternate))):
                    logger.info(
                        f'Allocation stock ignored prefixed full crop: '
                        f'narrow={stock}, full={full_stock}, '
                        f'alternate={alternate}'
                    )
                    return alternate
            plausible_extension = (
                stock is not None and stock > 0
                and str(full_stock).endswith(str(stock))
            )
            if alternate == full_stock and (
                plausible_extension or full_stock >= 1000
            ):
                logger.info(
                    f'Allocation stock recovered from full crops: '
                    f'narrow={stock}, full={full_stock}'
                )
                return full_stock
            if (
                alternate is not None
                and stock is not None
                and full_stock <= 20000
                and alternate <= 20000
                and len(str(full_stock)) == len(str(alternate)) >= 3
                and str(full_stock)[1:] == str(alternate)[1:]
                and str(full_stock).endswith(str(stock))
            ):
                # A wider left crop can turn the first 7 into 9, while
                # both views and the narrow crop agree on every remaining
                # digit. The smaller value is safe as an availability bound;
                # it must not be written back as an exact inventory reading.
                lower_bound = min(full_stock, alternate)
                self._source_stock_is_lower_bound = True
                logger.info(
                    f'Allocation source stock uses conservative bound: '
                    f'narrow={stock}, full={full_stock}, '
                    f'alternate={alternate}, bound={lower_bound}'
                )
                return lower_bound
            if (alternate is not None and stock is not None and stock > 0
                    and 100 <= full_stock <= 20000 and 100 <= alternate <= 20000
                    and str(full_stock).endswith(str(stock))
                    and str(alternate).endswith(str(stock))):
                smaller, larger = sorted((str(full_stock), str(alternate)), key=len)
                if len(larger) == len(smaller) + 1 and any(
                        larger[i] == larger[i + 1]
                        and larger[:i] + larger[i + 1:] == smaller
                        for i in range(len(larger) - 1)):
                    # 5111 can lose a repeated 1 underneath the resource icon
                    # and become 511. Use only the lower availability bound;
                    # neither reading is an authoritative inventory correction.
                    bound = min(full_stock, alternate)
                    self._source_stock_is_lower_bound = True
                    logger.info(f'Allocation stock repeated-digit lower bound: '
                                f'narrow={stock}, full={full_stock}, alternate={alternate}, bound={bound}')
                    return bound
            logger.warning(
                f'Allocation source stock full crops disagree: '
                f'full={full_stock}, alternate={alternate}'
            )
            return None
        if stock is not None and 0 < stock < 100:
            # For a one- or two-digit count, the number is right-aligned.
            # The wider crop can include a dark resource icon and turn a real
            # "0" into "50". Independently read only the number's right edge.
            right_area = (
                max(0, int(x) + 24), area[1], area[2], area[3]
            )
            right_stock = self.read_digit_consensus(
                AllocationAmountOcr, right_area,
                name='AllocationSelectedSourceStockRight',
                max_value=100, allow_zero=True,
            )
            if right_stock != stock:
                # The right-edge crop can clip the tens digit (24 -> 4).
                # Confirm the complete two-digit number with a shifted crop
                # before accepting it; a visible zero still takes priority.
                if (10 <= stock < 100 and full_stock == stock
                        and right_stock is not None and 0 < right_stock < 10
                        and stock % 10 == right_stock):
                    confirm_area = (
                        area[0], max(0, int(y) + 20),
                        area[2], min(height, int(y) + 42),
                    )
                    confirmed = self.read_digit_consensus(
                        AllocationAmountOcr, confirm_area,
                        name='AllocationSelectedSourceStockSmallConfirmed',
                        max_value=100, allow_zero=True,
                    )
                    if confirmed == stock:
                        logger.info(
                            f'Allocation stock confirmed clipped tens digit: '
                            f'stock={stock}, right={right_stock}'
                        )
                        return stock
                logger.warning(
                    f'Allocation source stock crops disagree: '
                    f'wide={stock}, right={right_stock}; '
                    'use right-aligned count only when it is zero'
                )
                return 0 if right_stock == 0 else None
        if stock is None and full_stock is not None:
            logger.warning(
                f'Allocation source stock narrow crop unreadable: '
                f'full={full_stock}'
            )
            return None
        if stock is not None and stock >= 100 and full_stock != stock:
            expected = getattr(self, '_source_stock_hint', None)
            if (full_stock is not None and full_stock > 0
                    and expected is not None and expected >= stock
                    and str(expected).endswith(str(stock))
                    and str(stock).endswith(str(full_stock))):
                # 菜肴图标压住四位数的首位时，窄/宽裁剪可能依次读成
                # 141/41，旧仓库记录则为 1141。只用窄裁剪作可运输下界，
                # 且后续输入框必须确认实际数量；不要据此改写精确库存。
                self._source_stock_is_lower_bound = True
                logger.warning(
                    f'Allocation source stock uses cropped lower bound: '
                    f'narrow={stock}, full={full_stock}, '
                    f'previous={expected}, bound={stock}'
                )
                return stock
            return None
        return stock

    def input_amount(self, amount, timeout=8):
        amount = self.normalize_amount(amount)
        if amount is None:
            logger.warning('Allocation amount must be a positive integer')
            return False

        logger.info(f'Input allocation amount: {amount}')
        # A selected resource with zero stock leaves this editor disabled.
        # The destination capacity can still be positive, so check the live
        # source cell before waiting for a keyboard that cannot open.
        if getattr(self, 'last_resource_screen', None) is not None:
            self.device.screenshot()
            source_stock = self._read_selected_source_stock()
            if source_stock == 0:
                logger.warning(
                    'Selected allocation resource has no source stock; '
                    'skip amount input'
                )
                self.last_error = 'source_empty'
                return False
        amount_button = self.anchored_button(
            ALLOCATION_RESOURCE_CHECK,
            ALLOCATION_AMOUNT_BUTTON,
            name='ALLOCATION_AMOUNT_BUTTON_DYNAMIC',
            inset=5,
        )
        x1, y1, x2, y2 = amount_button.button
        center_x, center_y = (x1 + x2) // 2, (y1 + y2) // 2
        amount_button = Button(
            area=(), color=(),
            button=(center_x - 5, center_y - 5,
                    center_x + 5, center_y + 5),
            name='ALLOCATION_AMOUNT_CENTER_DYNAMIC',
        )

        deadline = time.time() + timeout
        click_count = 0
        last_click = 0
        while time.time() < deadline:
            if click_count == 0 or (
                click_count < 2 and time.time() - last_click >= 2
            ):
                if click_count:
                    self.device.screenshot()
                    if not self.appear(
                        ALLOCATION_RESOURCE_CHECK, offset=(4, 4),
                        similarity=0.85,
                    ):
                        logger.warning(
                            'Allocation resource page left before amount retry'
                        )
                        return False
                    logger.info('Retry centered allocation amount field')
                self.device.click(amount_button)
                click_count += 1
                last_click = time.time()
            _, shown = self.device.u2.current_ime()
            if shown:
                break
            self.device.sleep(0.3)
        else:
            logger.warning('Allocation amount keyboard did not open')
            self.last_error = 'amount_keyboard_unavailable'
            self.save_abnormal_screenshot('allocation_amount_keyboard_unavailable')
            return False

        try:
            # MuMuManager input_text returns after only the first character
            # reaches this Android number editor (856 becomes 8).  Android's
            # own input command finishes synchronously for ASCII digits.
            self.device.adb_shell(['input', 'text', str(amount)])
            area = self.anchored_area(
                ALLOCATION_RESOURCE_CHECK,
                AllocationAmountOcr.DEFAULT_AREA,
            )
            source_stock = None
            editing_amount = None
            partial_amount = None
            partial_frames = 0
            suffix_retried = False
            for _ in range(max(3, min(20, int(timeout / 0.25)))):
                self.device.sleep(0.25)
                self.device.screenshot()
                editing_amount = self.read_digit_consensus(
                    AllocationAmountOcr, area,
                    name='AllocationAmountWhileEditing', max_value=100000,
                )
                if editing_amount == amount:
                    break
                if (editing_amount is not None and 0 < editing_amount < amount
                        and source_stock is None):
                    source_stock = self._read_selected_source_stock()
                if (source_stock is not None and source_stock < amount
                        and editing_amount == source_stock):
                    break
                # MuMu's number editor can consume only the first digit of
                # one `input text` command (220 -> 2). After the value stays
                # unchanged, append the missing digits as separate Android
                # key events; never press Enter on an unverified value.
                if (not suffix_retried and editing_amount is not None
                        and str(amount).startswith(str(editing_amount))
                        and editing_amount != amount):
                    if editing_amount == partial_amount:
                        partial_frames += 1
                    else:
                        partial_amount = editing_amount
                        partial_frames = 1
                    if partial_frames >= 3:
                        suffix = str(amount)[len(str(editing_amount)):]
                        logger.info(
                            f'Complete stalled allocation amount with '
                            f'key events: visible={editing_amount}, suffix={suffix}'
                        )
                        for digit in suffix:
                            self.device.adb_shell([
                                'input', 'keyevent', str(7 + int(digit))
                            ])
                            self.device.sleep(0.1)
                        suffix_retried = True
                else:
                    partial_amount = None
                    partial_frames = 0
            else:
                logger.warning(
                    f'Allocation editor did not reach requested amount: '
                    f'requested={amount}, visible={editing_amount}, '
                    f'source_stock={source_stock}'
                )
                self.last_error = 'amount_mismatch'
                self.save_abnormal_screenshot('allocation_amount_mismatch')
                self.device.adb_shell(['input', 'keyevent', '4'])
                return None
            self.device.adb_shell(['input', 'keyevent', '66'])
        except Exception as exc:
            logger.warning(f'Unable to input allocation amount: {exc}')
            return False

        deadline = time.time() + timeout
        while time.time() < deadline:
            _, shown = self.device.u2.current_ime()
            if not shown:
                break
            self.device.sleep(0.3)
        else:
            logger.warning('Allocation amount keyboard did not close')
            return False

        self.device.sleep(0.8)
        self.device.screenshot()
        if not self.is_resource_page():
            logger.warning('Resource page missing after amount input')
            return False

        area = self.anchored_area(
            ALLOCATION_RESOURCE_CHECK,
            AllocationAmountOcr.DEFAULT_AREA,
        )
        actual_amount = self.read_digit_consensus(
            AllocationAmountOcr,
            area,
            name='AllocationAmountConfirmed',
            max_value=100000,
        )
        logger.attr('AllocationAmountConfirmed', actual_amount)
        if actual_amount is None or actual_amount <= 0:
            logger.warning('Unable to confirm a positive allocation amount')
            return None
        if actual_amount > amount:
            logger.warning(
                f'Allocation amount mismatch: expected={amount}, actual={actual_amount}'
            )
            return None
        if actual_amount < amount:
            source_stock = self._read_selected_source_stock()
            if source_stock == actual_amount:
                logger.warning(
                    f'Allocation limited by live source stock: '
                    f'requested={amount}, available={source_stock}; '
                    f'depart with confirmed amount'
                )
                return actual_amount
            logger.warning(
                f'Allocation amount input mismatch: '
                f'requested={amount}, actual={actual_amount}, '
                f'source_stock={source_stock}; refuse departure'
            )
            self.last_error = 'amount_mismatch'
            self.save_abnormal_screenshot('allocation_amount_mismatch')
            return None
        return actual_amount

    def _special_worker_slot(self, direct_start_visible, source=None):
        """Locate the first visible portrait on the assignee page."""
        from module.jiangnan.residents.resident_reservation import resident_policy
        from module.jiangnan.residents.resident_selection import (
            rank_resident_cards, resident_name_areas, transport_resident_name_areas,
        )

        policy = resident_policy(getattr(self, 'config', None), source, 'allocation')
        image = getattr(self.device, 'image', None)
        if image is None or image.shape[0] < 205 or image.shape[1] < 830:
            return None
        from module.jiangnan.recognition.production_controls import portrait_slots
        slots = unarranged_assignee_cards(image) if direct_start_visible else portrait_slots(image)
        cards = []
        for x, y in slots:
            if direct_start_visible:
                click_area = (x+20, y+45, x+96, y+110)
                areas = resident_name_areas(x, y)
            else:
                if not policy and y != 55:
                    continue
                click_area = (x+20, y+50, x+95, y+125)
                areas = ((x+119, y+10, x+324, y+72), (x+123, y+19, x+291, y+52))
            if not policy:
                return click_area
            cards.append((transport_resident_name_areas(image, x, y, areas), click_area))
        ranked = rank_resident_cards(image, cards, policy, Ocr, first_only=True)
        return ranked[0][0] if ranked else None

    def _special_worker_duration(self, base_duration, slot):
        """Apply the transport-time reduction printed on the chosen card."""
        text_x = 845 if slot[0] > 600 else 465
        area = (text_x, slot[1] + 15, text_x + 230, slot[1] + 65)
        raw = str(Ocr(
            Button(area=area, color=(), button=area,
                   name='ALLOCATION_SPECIAL_TIME'),
            lang='cnocr', name='ALLOCATION_SPECIAL_TIME_OCR',
        ).ocr(self.device.image))
        match = re.search(r'(\d{1,3})\s*[%％]', raw)
        if match is None:
            logger.warning(f'Allocation special transport bonus unreadable: {raw!r}')
            return None
        reduction = int(match.group(1))
        if not 0 <= reduction < 100:
            logger.warning(f'Allocation special transport bonus invalid: {raw!r}')
            return None
        duration = base_duration * (100 - reduction) / 100
        logger.attr('AllocationSpecialTransportDuration',
                    f'{base_duration} - {reduction}% -> {duration}')
        return duration

    def depart(self, use_special=True, source=None):
        self._selected_transport_duration = None
        self.device.screenshot()
        if not self.appear(
            ALLOCATION_DEPART_BUTTON,
            offset=(4, 4),
            similarity=0.85,
        ):
            logger.warning(
                'Departure button is unavailable; check stock and destination capacity'
            )
            return False

        logger.info('Click allocation departure')
        self.device.click(ALLOCATION_DEPART_BUTTON)
        if not self._wait_page(self.is_assignee_page, 'assignee'):
            return False

        # A friend-city discovery toast can briefly cover the upper-left
        # "无人" card even though the assignee page is already recognized.
        # Wait for that overlay to clear before rejecting the dispatch.
        selection_started = time.monotonic()
        visible_deadline = time.time() + 4
        while True:
            # _wait_page already captured the selection page. Read that
            # frame first and overlap OCR with the screenshot interval.
            direct_start_visible = self.appear(
                ALLOCATION_DIRECT_START_BUTTON, offset=(18, 18), similarity=0.82)
            if direct_start_visible or time.time() >= visible_deadline:
                break
            self.device.sleep(0.15)
            self.device.screenshot()
        if use_special:
            special_slot = self._special_worker_slot(direct_start_visible, source)
            if special_slot is None and direct_start_visible:
                # The header can precede the portraits during entry.
                self.device.screenshot()
                if not self.is_assignee_page() or not self.appear(
                        ALLOCATION_DIRECT_START_BUTTON, offset=(18, 18), similarity=0.82):
                    self.last_error = 'special_dispatch_unconfirmed'
                    return False
                special_slot = self._special_worker_slot(True, source)
            if special_slot is not None:
                base_duration = getattr(self, '_base_transport_duration', None)
                from module.jiangnan.residents.resident_selection import same_resident, refresh_selection

                for attempt in range(2):
                    selected_frame = self.device.image
                    if hasattr(selected_frame, 'copy'):
                        selected_frame = selected_frame.copy()
                    adjusted_duration = (
                        self._special_worker_duration(base_duration, special_slot)
                        if base_duration is not None else None
                    )
                    refresh_selection(self.device)
                    if not self.is_assignee_page():
                        self.last_error = 'special_dispatch_unconfirmed'
                        return False
                    if same_resident(selected_frame, self.device.image, special_slot):
                        break
                    if not attempt:
                        # No dispatch tap yet. Re-evaluate the full policy on
                        # the settled cards, never reuse the stale selection.
                        self.device.sleep(.3)
                        self.device.screenshot()
                        if not self.is_assignee_page():
                            self.last_error = 'special_dispatch_unconfirmed'
                            return False
                        direct = self.appear(ALLOCATION_DIRECT_START_BUTTON, offset=(18, 18), similarity=.82)
                        special_slot = self._special_worker_slot(direct, source)
                        if special_slot is None:
                            self.last_error = 'special_dispatch_unconfirmed'
                            return False
                        logger.info('Allocation portrait changed; verified selection again before dispatch')
                else:
                    logger.warning('Allocation portrait still changing during selection, defer')
                    self.last_error = 'special_dispatch_unconfirmed'
                    return False

                # A successful tap can freeze the entire game frame for several
                # seconds. Neither a visible header nor identical pixels prove
                # that the tap was missed. Never send another order on timeout.
                logger.info(f'Choose allocation special resident '
                            f'(selection={time.monotonic()-selection_started:.3f}s)')
                self.device.click(Button(
                    area=(), color=(), button=special_slot,
                    name='ALLOCATION_SPECIAL_ASSIGNEE',
                ))
                clicked = time.monotonic()
                left_at = None
                checks = 0
                deadline = clicked + 10
                while time.monotonic() < deadline:
                    if left_at is None:
                        self.device.sleep(0.15)
                        self.device.screenshot()
                    else:
                        self.device.sleep(.05)
                        refresh_selection(self.device, .10)
                    now = time.monotonic()
                    checks += 1
                    dispatched = self.is_allocation_overview()
                    if not dispatched and self.is_assignee_page():
                        continue
                    if left_at is None:
                        left_at = now
                        deadline = max(deadline, now + 8)
                    # The overview slides into place. Check its header first
                    # instead of scanning every map on a transitional frame.
                    if not dispatched and now - left_at < .45:
                        continue
                    if dispatched or self.is_world_map() or self.is_in_main():
                        self._selected_transport_duration = adjusted_duration
                        logger.info(
                            f'Allocation special resident dispatched '
                            f'(left selection={left_at-clicked:.2f}s, '
                            f'confirmed={time.monotonic()-clicked:.2f}s, frames={checks})'
                        )
                        return True
                    if now - left_at >= 1:
                        self.handle_startup_popup()
                logger.warning('Allocation special selection not confirmed, no repeat tap')
                self.save_abnormal_screenshot('allocation_special_dispatch_unconfirmed')
                self.last_error = 'special_dispatch_unconfirmed'
                return False
            else:
                logger.info('No visible allocation special resident; try direct start')

        if not direct_start_visible:
            logger.warning('Direct-start button was not found')
            self.save_abnormal_screenshot('allocation_direct_start_missing')
            self.last_error = 'direct_start_not_found'
            return False

        def click_direct_start(retry=0):
            # 模板匹配使用左侧“无人”图标，Button.button 已映射到右侧
            # “直接开始”文字区。日志证明只点图标中心 (395, 162) 会
            # 一直留在负责人页；重试时从文字区逐步向左覆盖整块卡片。
            x1, y1, x2, y2 = ALLOCATION_DIRECT_START_BUTTON.button
            center_x = (x1 + x2) // 2
            center_y = (y1 + y2) // 2
            x_offsets = (0, -55, -105)
            click_x = center_x + x_offsets[min(retry, 2)]
            name = 'ALLOCATION_DIRECT_START_CENTER'
            if retry:
                name += f'_RETRY_{retry}'
            logger.info(
                f'Click recognized direct-start center: '
                f'anchor=({center_x}, {center_y}), '
                f'click=({click_x}, {center_y}), retry={retry}'
            )
            self.device.click(Button(
                area=(),
                color=(),
                button=(
                    click_x - 10, center_y - 10,
                    click_x + 10, center_y + 10,
                ),
                name=name,
            ))

        click_direct_start()

        deadline = time.time() + 15
        retry_count = 0
        next_retry = time.time() + 2.0
        while time.time() < deadline:
            self.device.sleep(0.6)
            self.device.screenshot()
            if (
                self.is_allocation_overview()
                or self.is_world_map()
                or self.is_in_main()
            ):
                logger.info('Allocation dispatch completed')
                return True

            if self.handle_startup_popup():
                continue

            # 页面明确仍停留在负责人选择页，说明上次点击没有生效。
            # 最多重试两次；页面已经开始切换时不会盲目重复点击。
            if (
                retry_count < 2
                and time.time() >= next_retry
                and self.is_assignee_page()
            ):
                if self.appear(
                    ALLOCATION_DIRECT_START_BUTTON,
                    offset=(18, 18),
                    similarity=0.82,
                ):
                    retry_count += 1
                    click_direct_start(retry=retry_count)
                    next_retry = time.time() + 2.0

        logger.warning('Allocation direct start was not confirmed')
        self.last_error = 'direct_start_failed'
        return False

    @staticmethod
    def parse_transport_duration(text):
        text = str(text).replace(' ', '')
        # 窄字体“小时”经常只识别成“时”或“小”，日志中真实出现过
        # “●1小8”。这里接受独立“小”作为小时单位，末尾无单位的噪声
        # 不参与分钟计算。
        hour = re.search(r'(\d+)\s*(?:小时|时|小)', text)
        minute = re.search(r'(\d+)\s*(?:分钟|分)', text)
        second = re.search(r'(\d+)\s*秒', text)
        # 倒计时常显示“23分30秒”，中文 OCR 偶尔只漏掉最后一个“秒”。
        # 已有“分”单位时，允许把末尾独立数字作为秒数恢复。
        if second is None and minute is not None:
            second = re.search(r'(\d+)$', text[minute.end():])
        if not hour and not minute and not second:
            return None
        hours = int(hour.group(1)) if hour else 0
        minutes = int(minute.group(1)) if minute else 0
        seconds = int(second.group(1)) if second else 0
        if (
            hours > 240 or minutes > 60 or seconds > 59
            or (hours == 0 and minutes == 0 and seconds == 0)
        ):
            return None
        return timedelta(hours=hours, minutes=minutes, seconds=seconds)

    def read_transport_duration(self):
        """在离开物资页之前直接读取一次运输时长。"""
        self.device.screenshot()
        area = self.anchored_area(
            ALLOCATION_RESOURCE_CHECK,
            AllocationDurationAreas.DEFAULT_AREA,
        )
        digit_areas = [
            self.anchored_area(ALLOCATION_RESOURCE_CHECK, source_area)
            for source_area in (
                AllocationDurationAreas.FIRST_NUMBER_AREA,
                AllocationDurationAreas.SECOND_NUMBER_AREA,
            )
        ]
        buttons = [
            Button(area=area, color=(), button=area,
                   name='ALLOCATION_DURATION_TEXT'),
            *[
                Button(area=item, color=(), button=item,
                       name=f'ALLOCATION_DURATION_DIGIT_{index + 1}')
                for index, item in enumerate(digit_areas)
            ],
        ]
        values = Ocr(
            buttons, lang='cnocr', name='ALLOCATION_DURATION_BATCH'
        ).ocr(self.device.image)
        if not isinstance(values, list):
            values = [values]
        values.extend([''] * (3 - len(values)))
        raw = values[0]
        parsed = self.parse_transport_duration(raw)
        logger.attr('AllocationDurationText', raw)
        digit_values = []
        for value in values[1:3]:
            digits = ''.join(re.findall(r'\d+', str(value)))
            number = int(digits) if digits else None
            digit_values.append(number if number and number > 0 else None)
        logger.attr('AllocationDurationDigitValues', digit_values)

        # 中文 OCR 可能只读到“54分钟”而漏掉前面的“9小时”。当第二段
        # 数字与已识别分钟一致时，用第一段补回小时。分秒布局的窄区域
        # 可能读到截断的分钟和完整秒数（“30分30秒” -> [3, 30]），
        # 不能据此补小时；末尾漏掉“秒”的数字也属于分秒布局。
        if parsed is not None:
            duration = parsed
            first, second = digit_values
            if (
                duration < timedelta(hours=1)
                and not re.search(r'秒|分(?:钟)?\s*\d', str(raw))
                and first is not None
                and second is not None
                and second == int(duration.total_seconds() // 60)
                and 0 < first <= 240
            ):
                duration += timedelta(hours=first)
            logger.attr('AllocationDurationConfirmed', duration)
            return duration

        first, second = digit_values
        if (
            first is not None and second is not None
            and 0 < first <= 240 and 0 <= second <= 60
        ):
            duration = timedelta(hours=first, minutes=second)
            logger.attr('AllocationDurationConfirmed', duration)
            return duration

        # A whole-hour trip renders no minute digits at all (for example,
        # 扬州府 -> 绍兴府 shows only "1小时").  OCR separates the narrow "1"
        # from the unit, so require the visible hour unit before accepting it.
        if (
            first is not None and second is None
            and 0 < first <= 240
            and re.search(r'小时|时', str(raw))
            and not re.search(r'分钟|分|秒', str(raw))
        ):
            duration = timedelta(hours=first)
            logger.attr('AllocationDurationConfirmed', duration)
            return duration

        logger.warning('Unable to recognize transport duration before departure')
        return None

    # ========================================================
    # Public entry
    # ========================================================

    @staticmethod
    def city_name(value):
        value = str(value).strip()
        return CITY_KEY_TO_NAME.get(value, value)

    def transport(self, source, destination, resource, amount):
        self.last_error = None
        self.last_amount = 0
        self.last_duration = None
        self.last_slot_index = None
        self.last_reconciled_inventory = None
        self.last_reconciled_source_inventory = None
        self.last_source_stock_lower_bound = False
        self.last_destination_in_transit = None
        self._source_stock_hint = None
        self._stock_neighbors = {}
        self._neighbor_counts = {}
        source = self.city_name(source)
        destination = self.city_name(destination)
        resource = self.normalize_resource_name(resource)
        requested_amount = self.normalize_amount(amount)

        logger.hr(
            f'JIANGNAN ALLOCATION: {source} -> {destination}, '
            f'{resource} x{amount}',
            level=0,
        )

        if source not in KNOWN_CITIES or destination not in KNOWN_CITIES:
            logger.warning('Unknown source or destination city')
            return False
        if source == destination:
            logger.warning('Source and destination cities must be different')
            return False
        if requested_amount is None:
            logger.warning('Allocation amount must be a positive integer')
            return False

        if not self.open_transport(source):
            return False
        if not self.choose_destination(destination):
            return False
        # 容量文字显示的是“当前选中物资”的可接收量。进入页面时默认是
        # 蔬菜，必须先切换到目标物资，否则运输丝绸时读到的会是蔬菜
        # 容量，造成错误限量或误报仓库已满。
        layout_page = allocation_layout_page(source)
        if not self.select_resource(resource, source=source):
            if self.last_error == 'resource_identity_mismatch':
                self.save_abnormal_screenshot('allocation_resource_identity_mismatch')
            return False
        capacity = self.read_destination_capacity()
        if capacity is None:
            logger.warning('Unable to read destination warehouse capacity')
            self.last_error = 'capacity_unknown'
            return False
        capacity = self.verify_selected_resource(
            destination,
            resource,
            capacity,
            source=source,
        )
        if capacity is None:
            logger.warning('Unable to verify selected allocation resource')
            self.last_error = 'resource_mismatch'
            return False
        in_transit = self.read_destination_in_transit()
        if in_transit is None:
            # 居民关系等短暂通知会遮住左上角的在途数字。等它消失后
            # 在同一调配页重读，避免整笔订单因一次遮挡而失败。
            for attempt in range(3):
                self.device.sleep(1.5)
                self.device.screenshot()
                if not self.is_resource_page():
                    break
                logger.info(
                    f'Retry allocation in-transit reading after overlay: '
                    f'{attempt + 1}/3'
                )
                in_transit = self.read_destination_in_transit()
                if in_transit is not None:
                    break
        if in_transit is None:
            logger.warning('Unable to read in-transit goods for destination')
            self.last_error = 'in_transit_unknown'
            self.save_abnormal_screenshot('allocation_in_transit_unknown')
            return False
        self.last_destination_in_transit = in_transit
        # The first line is current free space, while the second line is
        # goods already on the way. Existing shipments are not current stock,
        # but they must reserve room before another shipment departs.
        available_on_arrival = max(0, capacity - in_transit)
        logger.attr('AllocationDestinationFreeAfterTransit', available_on_arrival)
        # 只有库存容量变化确认“点中的确实是目标货物”后，识别到的
        # 行列才有资格参与辅助信息学习。旧逻辑在这里之前记数，导致
        # 年历等相似图标误匹配时把错误位置写入学习状态。
        evidence = getattr(self, '_allocation_position_evidence', None)
        if (self.last_resource_grid is not None and evidence is not None
                and not getattr(self, '_resource_identity_tentative', False)
                and resource not in AUTOMATIC_EXPORT_RESOURCES.get(
                    source, (),
                )):
            self.resource_layout.confirm_position(
                layout_page,
                resource,
                self.last_resource_grid, evidence=evidence,
            )
        if available_on_arrival <= 0:
            logger.warning('Destination warehouse has no remaining capacity')
            self.last_error = 'destination_full'
            return False

        city_key = CITY_NAME_TO_KEY.get(source)
        if city_key is not None:
            inventory_text = self.config.cross_get(
                keys=(f'JiangnanWarehouseInventory.'
                      f'warehouse_{city_key}.Inventory'),
                default='',
            )
            previous_stock = self._parse_inventory_text(
                inventory_text
            ).get(resource, -1)
            if previous_stock is not None and int(previous_stock) >= 0:
                self._source_stock_hint = int(previous_stock)

        # Both values must be read from the selected resource page before
        # departure. The source number is a live stock baseline, not merely
        # an editor hint; record it before the shipment is deducted.
        self.device.screenshot()
        source_stock = self._read_selected_source_stock()
        if source_stock is not None and city_key is not None:
            try:
                source_capacity = int(self.config.cross_get(
                    keys=f'JiangnanWarehouseInventory.warehouse_{city_key}.Capacity', default=0,
                ) or 0)
            except (TypeError, ValueError):
                source_capacity = 0
            if source_capacity > 0 and source_stock > source_capacity:
                x, y = self.last_resource_screen
                image_height, image_width = self.device.image.shape[:2]
                area = (max(0, int(x) - 31), max(0, int(y) + 20),
                        min(image_width, int(x) + 48), min(image_height, int(y) + 42))
                first_stock = source_stock
                source_stock = read_confirmed_digits(self.device.image, area)
                self._source_stock_is_lower_bound = False
                logger.info(f'Allocation over-capacity stock verification: '
                            f'first={first_stock}, confirmed={source_stock}')
        self.last_source_stock_lower_bound = bool(getattr(
            self, '_source_stock_is_lower_bound', False,
        ))
        if source_stock is None:
            logger.warning('Unable to read selected source resource stock')
            self.last_error = 'source_stock_unknown'
            self.save_abnormal_screenshot('allocation_source_stock_unknown')
            return False
        if source_stock <= 0:
            self.save_abnormal_screenshot('allocation_source_empty')
            self._reconcile_source_inventory(source, resource, 0)
            logger.warning('Selected source resource has no stock')
            self.last_error = 'source_empty'
            return False

        reserve = max(0, int(getattr(self, 'source_reserve', 0)))
        recalculate = getattr(self, 'recalculate_live_amount', None)
        live_amount = None
        if callable(recalculate):
            live_amount, reserve = recalculate(source_stock, capacity, in_transit)
            reserve = max(0, int(reserve))
        exportable = max(0, source_stock - reserve)
        if exportable <= 0:
            # No amount is entered on this path, so confirm the tile with
            # independent OCR before replacing the stale source baseline.
            # A conservative availability bound is not an exact stock count.
            if not self.last_source_stock_lower_bound:
                x, y = self.last_resource_screen
                height, width = self.device.image.shape[:2]
                area = (max(0, int(x) - 31), max(0, int(y) + 20),
                        min(width, int(x) + 48), min(height, int(y) + 42))
                if self._confirm_selected_stock(area, (source_stock,)) is not None:
                    self._reconcile_source_inventory(source, resource, source_stock)
            logger.warning(
                f'Refuse export below source reserve: {source} {resource}, '
                f'live_stock={source_stock}, reserve={reserve}'
            )
            self.last_error = 'source_reserve'
            return False
        actual_amount = min(requested_amount if live_amount is None else max(0, int(live_amount)),
                            available_on_arrival, exportable)
        if actual_amount <= 0:
            self.last_error = 'destination_satisfied'
            return False
        if actual_amount != requested_amount:
            logger.warning(
                f'Allocation amount recalculated from live stock/capacity: '
                f'requested={requested_amount}, source={source_stock}, '
                f'destination_free_after_transit={available_on_arrival}, '
                f'actual={actual_amount}'
            )
        confirmed_amount = self.input_amount(actual_amount)
        if not confirmed_amount:
            if self.last_error == 'source_empty':
                self._reconcile_source_inventory(source, resource, 0)
            return False
        actual_amount = confirmed_amount
        duration = self.read_transport_duration()
        if duration is None:
            self.last_error = 'duration_unknown'
            return False
        self._base_transport_duration = duration
        # An OCR candidate alone must not overwrite stock: a disabled amount
        # editor is evidence that a spurious icon glyph was read as a digit.
        # Reconcile only after the entered amount is visible and confirmed.
        if self.last_source_stock_lower_bound:
            logger.info(
                f'Source stock {source_stock} is a lower bound; '
                'defer exact inventory reconciliation to warehouse scan'
            )
        else:
            self._reconcile_source_inventory(source, resource, source_stock)
        config_reader = getattr(getattr(self, 'config', None), 'cross_get', None)
        use_special = (config_reader(
            keys='JiangnanCityAllocation.AllocationSettings.UseSpecialTask',
            default=True,
        ) if callable(config_reader) else True)
        result = self.depart(use_special=bool(use_special), source=source)
        if result:
            self.last_amount = actual_amount
            self.last_duration = (
                getattr(self, '_selected_transport_duration', None) or duration
            )
        return result
