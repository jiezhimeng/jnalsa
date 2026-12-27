import re
import time
import json
from collections import Counter
from pathlib import Path

import cv2
import numpy as np

from module.jiangnan.core import gestures
from module.base.button import Button
from module.base.utils import crop
from module.jiangnan.core.city import JiangnanCity, KNOWN_CITIES
from module.jiangnan.core.app import JiangnanApp
from module.jiangnan.assets import (
    MAIN_BUILD_CHECK,
    BUILD_TITLE_CHECK,
    WAREHOUSE_TITLE_CHECK,
    WAREHOUSE_SPECIAL_COUNT_SLOTS,
    WAREHOUSE_SPECIAL_CAPACITY_SLOTS,
)
from module.jiangnan.core.resource import (
    WAREHOUSE_RESOURCE_ROWS,
    WAREHOUSE_RESOURCES,
    WAREHOUSE_DYNAMIC_RESOURCES,
    SHAOXING_MERCHANT_RESOURCES,
    WAREHOUSE_SPECIAL_RESOURCES,
    WAREHOUSE_OCR_ALIASES,
)
from module.jiangnan.recognition.resource_layout import (
    PAGE_MERCHANT_WAREHOUSE,
    PAGE_WAREHOUSE,
    ResourceLayoutManager,
)
from module.jiangnan.recognition.ocr import Ocr, Digit, read_confirmed_digits
from module.jiangnan.recognition.digit_recognition import read_special_digits
from module.jiangnan.recognition.text import read_scored
from module.jiangnan.recognition.vision import stable_feature_match
from module.logger import logger


# ============================================================
# 已知普通仓库资源
#
# 作用：
# OCR 可能识别成：
#
#   原木应天府苏州府
#
# 我们只需要：
#
#   原木
#
# 对未知的新资源不会强行猜测，而是保留 OCR 原始中文。
# ============================================================


# ============================================================
# OCR
# ============================================================

class WarehouseNameOcr(Ocr):

    def __init__(self, buttons):
        super().__init__(
            buttons=buttons,
            lang='cnocr',
            name='WAREHOUSE_NAME_OCR'
        )


class WarehouseCountDigitOcr(Digit):

    def __init__(
        self,
        buttons,
        lang='azur_lane',
        threshold=128,
    ):
        super().__init__(
            buttons=buttons,
            lang=lang,
            letter=(54, 47, 43),
            threshold=threshold,
            name=f'WAREHOUSE_COUNT_{lang.upper()}'
        )

class WarehouseCountOcr(Ocr):

    def __init__(self, buttons):
        super().__init__(
            buttons=buttons,
            lang='cnocr',

            # 只允许识别数字
            alphabet='0123456789',

            name='WAREHOUSE_COUNT_OCR'
        )

    def pre_process(self, image):
        """
        仓库当前库存数量 OCR。

        这里只识别上面的当前数量：
            8948
        而不是下面的：
            /3600
        """

        gray = cv2.cvtColor(
            image,
            cv2.COLOR_RGB2GRAY
        )

        binary = cv2.inRange(
            gray,
            0,
            120
        )

        binary = cv2.resize(
            binary,
            None,
            fx=3,
            fy=3,
            interpolation=cv2.INTER_CUBIC
        )

        return binary

# ============================================================
# Warehouse
# ============================================================

class JiangnanWarehouse(JiangnanApp):
    def __init__(self, config, device=None, task=None):
        super().__init__(
            config=config,
            device=device,
            task=task
        )

        # ========================================
        # 仓库固定顺序定位状态
        # ========================================

        # 是否已经确认仓库顶部
        self._warehouse_tracker_ready = False

        # 当前相对于仓库顶部累计向下滚动了多少像素
        self._warehouse_scroll_offset = 0.0

        # 仓库第 1 行在顶部状态下的 Y
        self._warehouse_row_origin = None

        # 正常每一资源行高度，实际约 120 px
        self._warehouse_row_height = 120.0

        self._warehouse_drag_seq = 0

        # 四行滑动闭环控制：58 是实机标定的基准终点，之后根据
        # 图像匹配得到的真实位移修正下一次终点。
        self._warehouse_drag_end_y = 58.0
        self._warehouse_scroll_step_count = 0

        # 是否已经确认到达仓库底部
        self._warehouse_bottom_confirmed = False

        # 当前城市普通物资的单项库存上限，以及最近一次逐城扫描结果。
        self.warehouse_capacity = None
        self.warehouse_capacity_by_city = {}
        self.warehouse_special_capacity_by_city = {}
        self.warehouse_special_capacity = {}
        self.merchant_capacity = None
        # “查看仓库”跟随当前仓库建筑卡片上下移动。不同城市的第一张
        # 仓库卡片高度不同，不能只在 assets.py 的固定坐标处识别。
        MAIN_BUILD_CHECK.ensure_template()
        self._main_build_template = MAIN_BUILD_CHECK.image
        self.resource_layout = ResourceLayoutManager(self.config)
        self.city_layout = self.resource_layout

    # 仓库滚动区域
    LIST_X1 = 330
    LIST_Y1 = 55
    LIST_X2 = 1090
    LIST_Y2 = 580

    SHAOXING_WAREHOUSE_TABS = {
        '城市': (91, 82, 151, 163),
        '商行': (91, 222, 151, 302),
    }

    def _shaoxing_tab_selected(self, warehouse_type):
        """Confirm the actual stock list even when a tab changes during animation."""
        from module.jiangnan.core.resource import SHAOXING_MERCHANT_RESOURCES, WAREHOUSE_RESOURCES
        from module.jiangnan.recognition.layout import rails
        from module.jiangnan.recognition.text import read_lines
        import cv2
        image = self.device.image
        if image is None or image.shape[:2] != (720, 1280):
            return False
        rows = rails(cv2.cvtColor(image[:, 330:710], cv2.COLOR_RGB2GRAY))
        starts = [y for y, b in zip(rows, rows[1:]) if 90 <= b-y <= 145 and b <= 590]
        words = {word for word, _ in read_lines([image[y+10:y+40, x:x+202]
                 for y in starts[:3] for x in (338, 718)])}
        merchants, city = set(SHAOXING_MERCHANT_RESOURCES), set(WAREHOUSE_RESOURCES)
        target, rival = (city, merchants) if warehouse_type == '城市' else (merchants, city)
        return bool(words & (target-rival)) and not words & (rival-target)

    def select_shaoxing_warehouse(self, warehouse_type):
        """绍兴两种仓库共用窗口，按左侧标签切换并核实页面仍在。"""
        area = self.SHAOXING_WAREHOUSE_TABS[warehouse_type]
        self.device.click(Button(
            area=(), color=(), button=area,
            name=f'SHAOXING_{warehouse_type}_WAREHOUSE_TAB',
        ))
        for _ in range(12):
            self.device.sleep(0.25)
            self.device.screenshot()
            if (self.is_warehouse_page()
                    and self._shaoxing_tab_selected(warehouse_type)):
                return True
        logger.warning(f'Shaoxing {warehouse_type} warehouse tab did not open')
        return False

    def _shaoxing_merchant_top_visible(self):
        from module.jiangnan.recognition.item_match import merchant_row
        buttons, rows_to_check = [], []
        for x1, x2, side in ((330, 710, 'left'), (710, 1090, 'right')):
            rows = self._detect_column_rows(x1, x2, side)
            if not rows or not 40 <= rows[0][0] <= 65 or not 171 <= rows[0][1] <= 190:
                continue
            name_buttons, _ = self._create_row_buttons(rows[:1], side)
            buttons.extend(name_buttons)
            rows_to_check.append((side, rows[0][1]))
        if not buttons:
            return False
        labels = self._as_list(WarehouseNameOcr(buttons).ocr(self.device.image))
        names = [merchant_row(self.device.image, side, bottom, self.normalize_resource_name(label))
                 for (side, bottom), label in zip(rows_to_check, labels)]
        logger.attr('ShaoxingMerchantTopNames', names)
        return bool({'白醪酒', '元红酒'} & set(names))

    def scan_shaoxing_merchant(self, target_resources=None, max_pages=16,
                               prefer_current=False, seek_targets=True):
        """按画面货名读取商行仓库，单查商品时优先使用当前列表位置。"""
        targets = set(target_resources or SHAOXING_MERCHANT_RESOURCES)
        targets &= set(SHAOXING_MERCHANT_RESOURCES)
        if not targets:
            return {}
        layout = None
        if (seek_targets and targets != set(SHAOXING_MERCHANT_RESOURCES)
                and getattr(self, 'resource_layout', None) is not None):
            layout = self.resource_layout.load(PAGE_MERCHANT_WAREHOUSE)
        already_selected = (prefer_current or layout is not None) and self._shaoxing_tab_selected('商行')
        if not already_selected and not self.select_shaoxing_warehouse('商行'):
            return None
        self._warehouse_tracker_ready = False
        self._warehouse_bottom_confirmed = False

        readings = {}
        if prefer_current or layout is not None:
            if self.is_network_timeout_popup():
                logger.warning('Network popup interrupted Shaoxing merchant scan')
                return None
            if layout is not None:
                readings, located = self._seek_warehouse_targets(targets, layout, merchant=True)
                if readings is None:
                    return None
            else:
                current = self.read_current_page(target_resources=targets)
                readings.update({name: value for name, value in current.items()
                                 if name in targets and int(value) >= 0})
                located = targets <= readings.keys()
            logger.attr('ShaoxingMerchantShortcut',
                        f'read={sorted(readings)}, missing={sorted(targets - readings.keys())}')
            if located:
                if readings and not self.merchant_capacity:
                    # Production opens on a different item, with the same header
                    # and two aligned capacity fields when the row is complete.
                    rows = [self._detect_column_rows(left, right, side)
                            for left, right, side in ((330, 710, 'left'), (710, 1090, 'right'))]
                    if all(column and 40 <= column[0][0] <= 65
                           and 171 <= column[0][1] <= 185 for column in rows):
                        capacity = self.read_warehouse_capacity()
                        if capacity and capacity >= max(map(int, readings.values())):
                            self.merchant_capacity = capacity
                if self.merchant_capacity or layout is not None:
                    return readings

        # 动态背景和边界回弹会令整幅图持续变化；只用首行货名确认顶部。
        self.device.screenshot()
        if self.is_network_timeout_popup():
            logger.warning('Network popup interrupted Shaoxing merchant scan')
            return None
        top_visible = self._shaoxing_merchant_top_visible()
        for _ in range(12):
            if top_visible:
                break
            self._warehouse_fast_swipe(
                (650, 100), (650, 550), name='SHAOXING_MERCHANT_TO_TOP'
            )
            self.device.sleep(0.4)
            self.device.screenshot()
            if self.is_network_timeout_popup():
                logger.warning('Network popup interrupted Shaoxing merchant scan')
                return None
            top_visible = self._shaoxing_merchant_top_visible()
        if not top_visible:
            logger.warning('Shaoxing merchant warehouse top not confirmed')
            self.save_abnormal_screenshot('shaoxing_merchant_top_unconfirmed')
            return readings or None
        capacity = self.read_warehouse_capacity()
        if capacity or not prefer_current:
            self.merchant_capacity = capacity
        if prefer_current and capacity:
            self.warehouse_capacity = capacity
        if targets <= readings.keys():
            return readings
        if layout is not None:
            self._warehouse_row_origin = None
            self._warehouse_row_height = 120.0
            recovered = self._learn_warehouse_target_positions(
                PAGE_MERCHANT_WAREHOUSE, targets - readings.keys(), layout, max_pages,
            )
            return None if recovered is None else dict(readings, **recovered)
        seen_visible = set()
        repeated_visible = 0
        for page in range(max_pages):
            # Top confirmation captured the first frame; the previous drag
            # captured every later one. Read those frames before acquiring
            # another screenshot that repeats the same page.
            if self.is_network_timeout_popup():
                logger.warning('Network popup interrupted Shaoxing merchant scan')
                return None
            # Read every merchant label even in a targeted supplemental scan.
            # Otherwise an unreadable target yields {} on every page and we
            # cannot tell that the list has stopped moving.
            current = self.read_current_page(
                target_resources=set(SHAOXING_MERCHANT_RESOURCES)
            )
            visible = frozenset(current)
            repeated_visible = (
                repeated_visible + 1 if visible and visible <= seen_visible
                else 0
            )
            # Bottom bounce can alternate three/four visible labels. Requiring
            # identical consecutive sets kept dragging an already exhausted
            # list while looking for an unreadable item near the top.
            seen_visible.update(visible)
            readings.update({
                name: value for name, value in current.items()
                if name in targets and int(value) >= 0
            })
            logger.attr(
                'ShaoxingMerchantPage',
                f'page={page + 1}, read={sorted(readings)}, '
                f'missing={sorted(targets - readings.keys())}',
            )
            if targets <= readings.keys():
                break
            if repeated_visible >= 2:
                logger.info(
                    'Shaoxing merchant warehouse stopped on repeated '
                    'resource rows without newly visible items'
                )
                break
            before = self._warehouse_list_image()
            self._warehouse_drag(
                (650, 550), (650, 130), name='SHAOXING_MERCHANT_DOWN'
            )
            self.device.screenshot()
            if self.is_network_timeout_popup():
                logger.warning('Network popup interrupted Shaoxing merchant scan')
                return None
            if self._list_stationary(before, self._warehouse_list_image()):
                logger.info('Shaoxing merchant warehouse bottom confirmed')
                break
        else:
            logger.warning('Shaoxing merchant warehouse scan reached page limit')
        if targets - readings.keys():
            logger.warning(
                'Shaoxing merchant scan ended with unreadable or missing items: '
                f'{sorted(targets - readings.keys())}'
            )
        return readings

    def find_main_build_button(self, similarity=0.63):
        """在右下营造入口附近匹配图标，适配不同城市按钮上下偏移。"""
        self.device.screenshot()
        template = self._main_build_template
        search = self.device.image
        score, loc, gray_score, edge_score = stable_feature_match(
            search, template, gray_weight=0.35
        )
        logger.attr(
            'MainBuildDynamicScore',
            f'stable={score:.3f}, gray={gray_score:.3f}, '
            f'edge={edge_score:.3f}',
        )
        if score < similarity:
            return None
        left, top = loc
        return Button(
            area=(), color=(),
            # 匹配到的图标本身就在可点击区域内。只点识别框内部，避免
            # 扩展后的随机落点越过窄版城市按钮（江宁县会点到右侧空白）。
            button=(left, top, left + template.shape[1],
                    top + template.shape[0]),
            name='MAIN_BUILD_BUTTON_DYNAMIC',
        )

    # 仓库回到顶部后，第一行左右两侧的“/库存上限”数字区域。
    CAPACITY_BUTTONS = [
        Button(
            area=(620, 130, 710, 170),
            color=(),
            button=(620, 130, 710, 170),
            name='WAREHOUSE_CAPACITY_LEFT',
        ),
        Button(
            area=(1000, 130, 1090, 170),
            color=(),
            button=(1000, 130, 1090, 170),
            name='WAREHOUSE_CAPACITY_RIGHT',
        ),
    ]

    def read_warehouse_capacity(self):
        """读取第一页两列重复显示的“/库存上限”，用重复结果防 OCR 误判。"""
        candidates = []
        raw = WarehouseCountDigitOcr(
            self.CAPACITY_BUTTONS,
            lang='cnocr',
        ).ocr(self.device.image)
        for value in self._as_list(raw):
            value = self.normalize_count(value)
            if value is not None and 0 < value <= 100000:
                candidates.append(value)

        counts = Counter(candidates)
        if not counts:
            logger.warning('Unable to read warehouse capacity')
            return None

        capacity, repeats = counts.most_common(1)[0]
        logger.attr('WarehouseCapacityCandidates', candidates)
        if repeats < 2 or repeats * 2 <= len(candidates):
            logger.warning(
                f'Warehouse capacity OCR has no majority: {candidates}'
            )
            return None

        logger.attr('WarehouseCapacity', capacity)
        return capacity

    def read_visible_warehouse_capacity(self):
        """Only read the fixed capacity labels when the first row is visible."""
        if not self._warehouse_top_visible():
            logger.info('Warehouse capacity skipped: first row is not visible')
            return None
        return self.read_warehouse_capacity()

    def _visual_zero_confirmed(self, button):
        from module.jiangnan.recognition.ocr import read_confirmed_digits
        x, y, r, b = button.area
        return read_confirmed_digits(self.device.image, (x, y, r, max(y+1, b-10))) == 0

    def _consensus_digit_batch(self, buttons, names, verify_over_capacity=True):
        """一次批量识别当前页的所有普通物资数字。"""
        reader = WarehouseCountDigitOcr(buttons, lang='cnocr')
        raw_values = self._as_list(reader.ocr(self.device.image))
        result = []
        for i, name in enumerate(names):
            raw = raw_values[i] if i < len(raw_values) else None
            try:
                value = int(raw)
            except (TypeError, ValueError):
                result.append(None)
                continue
            if value < 0:
                result.append(None)
                continue
            logger.info(f'Warehouse PP-OCRv6 batch: {name}, result={value}')
            result.append(value)

        # Incidental rows participate in the existing batch only. Never
        # spend another screenshot, OCR retry or schedule on a bystander.
        requested = getattr(self, '_production_requested', None)
        optional = {i for i, name in enumerate(names)
                    if requested is not None and name not in requested}

        # PP-OCRv6 偶尔会漏掉清晰数字并返回 -1（实测茶叶、竹子）。
        # 只对失败格使用另一套纯数字 OCR 重读，不重复整页，也不把
        # 第一次失败直接写入库存。
        missing = [i for i, value in enumerate(result) if value is None and i not in optional]
        if missing:
            retry_buttons = [buttons[index] for index in missing]
            # ``_DirectPPOcrMixin`` 默认把原始 RGB 裁剪直接交给模型，
            # 因而仅换一个 OCR 类并不会执行 WarehouseCountOcr 的二值化
            # 预处理，旧“fallback”实际上仍在重读同一张缓存图。这里显式
            # 生成紧凑的黑底白字放大图，专门处理页面首行偶发漏掉的单个
            # 0（江宁县茶叶/竹子会同时遇到）。
            fallback_reader = WarehouseCountOcr(retry_buttons)
            retry_images = [
                fallback_reader.pre_process(
                    crop(self.device.image, button.area)
                )
                for button in retry_buttons
            ]
            retry_raw = self._as_list(
                fallback_reader.ocr(retry_images, direct_ocr=True)
            )
            for retry_index, result_index in enumerate(missing):
                raw = (
                    retry_raw[retry_index]
                    if retry_index < len(retry_raw) else None
                )
                value = self.normalize_count(raw)
                if value is None or value < 0:
                    continue
                result[result_index] = value
                logger.info(
                    f'Warehouse binary digit fallback: '
                    f'{names[result_index]}, result={value}'
                )

        # 第一种重读仍失败时，再把数量框向上扩展。四行滑动后的首行
        # 分隔线可能被顶部裁掉几像素，名称仍可读，但数字基线会落在
        # 常规框边缘。扩展框只覆盖名称与“当前数量”，不触及下方容量。
        missing = [i for i, value in enumerate(result) if value is None and i not in optional]
        if missing:
            expanded_buttons = []
            for result_index in missing:
                x1, y1, x2, y2 = buttons[result_index].area
                area = (
                    max(0, x1 - 12),
                    max(self.LIST_Y1, y1 - 20),
                    x2,
                    max(y1 + 20, y2 - 8),
                )
                expanded_buttons.append(Button(
                    area=area,
                    color=(),
                    button=area,
                    name=f'WAREHOUSE_COUNT_EXPANDED_{result_index}',
                ))
            expanded_reader = WarehouseCountOcr(expanded_buttons)
            expanded_images = [
                expanded_reader.pre_process(
                    crop(self.device.image, button.area)
                )
                for button in expanded_buttons
            ]
            expanded_raw = self._as_list(
                expanded_reader.ocr(expanded_images, direct_ocr=True)
            )
            for retry_index, result_index in enumerate(missing):
                raw = (
                    expanded_raw[retry_index]
                    if retry_index < len(expanded_raw) else None
                )
                value = self.normalize_count(raw)
                if value is None or value < 0:
                    continue
                result[result_index] = value
                logger.info(
                    f'Warehouse expanded digit fallback: '
                    f'{names[result_index]}, result={value}'
                )
        # 零值也是有效 OCR 结果，但首行裁剪不完整时，3600 曾被误读成
        # 0 并直接覆盖真实库存。用不同预处理复核零值；有分歧就留作未读，
        # 不把一次可疑识别传给库存和调配。
        for i in optional:
            if result[i] == 0:
                result[i] = None
        zero_indices = [index for index, value in enumerate(result) if value == 0]
        if zero_indices:
            zero_disagreed = False
            zero_buttons = [buttons[index] for index in zero_indices]
            zero_reader = WarehouseCountOcr(zero_buttons)
            zero_images = [
                zero_reader.pre_process(crop(self.device.image, button.area))
                for button in zero_buttons
            ]
            zero_raw = self._as_list(
                zero_reader.ocr(zero_images, direct_ocr=True)
            )
            for retry_index, result_index in enumerate(zero_indices):
                raw = zero_raw[retry_index] if retry_index < len(zero_raw) else None
                confirmed = self.normalize_count(raw)
                if confirmed != 0:
                    if self._visual_zero_confirmed(buttons[result_index]):
                        logger.info(
                            f'Warehouse zero confirmed by repeated OCR: '
                            f'{names[result_index]}, second_read={confirmed}'
                        )
                        continue
                    zero_disagreed = True
                    result[result_index] = None
                    logger.warning(
                        f'Warehouse zero OCR not confirmed: '
                        f'{names[result_index]}, second_read={confirmed}'
                    )
            if zero_disagreed:
                self.save_abnormal_screenshot('warehouse_zero_unconfirmed')
        capacity = getattr(self, 'warehouse_capacity', None)
        baseline = getattr(self, '_warehouse_baseline', {})
        verify = []
        for index, value in enumerate(result):
            if not verify_over_capacity or value is None:
                continue
            old = baseline.get(names[index], -1)
            # A missing or extra digit often still yields a plausible value
            # within capacity. Re-read only large jumps and positive overflow.
            if (capacity and value > capacity) or (
                    old >= 0 and abs(old - value) >= max(100, old // 3)):
                if index in optional:
                    result[index] = None
                else:
                    verify.append(index)
        if verify:
            # Retain label pixels even on backends reusing one screenshot
            # buffer. A moved list cannot verify the previous row by number.
            def label_patch(index, dy=0):
                x, y, _, bottom = buttons[index].area
                return self.device.image[max(0, y-35+dy):bottom+dy, max(0, x-275):x-55]
            labels = {i: label_patch(i).copy() for i in verify} if isinstance(self.device.image, np.ndarray) else {}
            self.device.screenshot()
            from module.jiangnan.recognition.registration import same_label
            for index in verify:
                area = buttons[index].area
                if index in labels and not same_label(labels[index], label_patch(index)):
                    # A settling list can still drift 1-2 pixels. Require a
                    # unique full label match and move the digit crop with it.
                    offsets = [dy for dy in (-2, -1, 1, 2)
                               if same_label(labels[index], label_patch(index, dy))]
                    if len(offsets) != 1:
                        logger.warning(f'Warehouse row moved during verification: {names[index]}')
                        result[index] = None
                        continue
                    x, y, right, bottom = area
                    dy = offsets[0]
                    area = (x, y + dy, right, bottom + dy)
                    logger.info(f'Warehouse verification aligned: {names[index]} dy={dy}')
                confirmed = read_confirmed_digits(self.device.image, area)
                logger.info(f'Warehouse stock verification: {names[index]}, old={baseline.get(names[index])}, '
                            f'first={result[index]}, confirmed={confirmed}')
                # Over-capacity is a verification trigger, never an upper bound.
                if capacity and result[index] > capacity:
                    # The two independent crops can correct an extra leading digit.
                    result[index] = confirmed
                elif confirmed != result[index]:
                    result[index] = None
        for index, value in enumerate(result):
            if value is None and index not in optional:
                logger.warning(f'Warehouse OCR unreadable: {names[index]}')
        return result

    def _warehouse_drag(self, p1, p2, name):
        self._warehouse_drag_seq += 1
        # Calibrated full-page pass only. Keep end hold, short seeks and retries.
        fast = (name == 'WAREHOUSE_DOWN' and 420 <= p1[1] - p2[1] <= 525
                and self.device.config.Emulator_ControlMethod == 'MaaTouch')
        self.jiangnan_drag(p1, p2, name=f'{name}_{self._warehouse_drag_seq:04d}',
                           hold_duration=0.2, travel_scale=.68 if fast else 1.)

    def _warehouse_fast_swipe(self, p1, p2, name, *, linear_speed=None):
        """回边界或远距离定位，调用方负责确认落点。"""
        self._warehouse_drag_seq += 1
        label = f'{name}_{self._warehouse_drag_seq:04d}'
        if linear_speed is not None and self.device.config.Emulator_ControlMethod == 'MaaTouch':
            self.device.handle_control_check(label)
            self.device.swipe_maatouch(p1, p2, linear_speed=linear_speed)
        else:
            gestures.move(self.device, p1, p2, name=label, swipe=0.1)

    def _warehouse_top_visible(self):
        """Confirm the first warehouse row by its two fixed resource labels."""
        left_rows = self._detect_column_rows(330, 710, 'TOP_CHECK_LEFT')
        right_rows = self._detect_column_rows(710, 1090, 'TOP_CHECK_RIGHT')
        buttons = []
        for rows, side in ((left_rows, 'left'), (right_rows, 'right')):
            if not rows:
                continue
            name_buttons, _ = self._create_row_buttons(rows[:1], side)
            buttons.extend(name_buttons)
        if not buttons:
            return False
        raw_names = self._as_list(WarehouseNameOcr(buttons).ocr(self.device.image))
        names = {
            self.normalize_resource_name(value)
            for value in raw_names
        }
        names.discard('')
        is_top = bool({'蔬菜', '肉类'} & names)
        logger.attr('WarehouseTopNames', sorted(names))
        logger.attr('WarehouseTopVisible', is_top)
        return is_top

    # --------------------------------------------------------
    # 页面识别
    # --------------------------------------------------------

    def _is_warehouse_inventory_layout(self):
        """用仓库资源表的双列行结构识别新版仓库页。

        新版界面不再显示旧版 ``WAREHOUSE_TITLE_CHECK`` 对应的标题，
        但仓库右列始终会显示至少三行约 120px 高的资源行，左右两列的
        分隔线也会对齐。营造建筑列表虽然也有横线，却不具备这个结构。
        """
        left_rows = self._detect_column_rows(330, 710, 'PAGE_LEFT')
        right_rows = self._detect_column_rows(710, 1090, 'PAGE_RIGHT')

        aligned = 0
        for left_top, left_bottom in left_rows:
            if any(
                abs(left_top - right_top) <= 4
                and abs(left_bottom - right_bottom) <= 4
                for right_top, right_bottom in right_rows
            ):
                aligned += 1

        result = len(right_rows) >= 3 and aligned >= 2
        logger.attr(
            'WarehouseInventoryLayout',
            f'{result} (left={len(left_rows)}, right={len(right_rows)}, '
            f'aligned={aligned})',
        )
        return result

    def is_build_page(self):

        # “查看仓库”在新版仓库页本身也存在。先排除已经进入仓库的
        # 情况，否则会把仓库误判成营造页并不断重复点击该按钮。
        if self._is_warehouse_inventory_layout():
            logger.attr('BuildTitleCheck', False)
            logger.attr('BuildWarehouseEntryCheck', False)
            return False

        title = self.appear(
            BUILD_TITLE_CHECK,
            offset=(5, 5),
            similarity=0.88
        )

        logger.attr(
            'BuildTitleCheck',
            title
        )

        # 新版营造页左上会被玩家经验区域覆盖，旧版“营造”标题模板可能
        # 消失；右上“查看仓库”是该页稳定且可动态定位的专属控件。
        warehouse_entry = self.find_build_warehouse_button()
        logger.attr(
            'BuildWarehouseEntryCheck',
            warehouse_entry is not None,
        )
        return title or warehouse_entry is not None

    def find_build_warehouse_button(self, similarity=0.66):
        """在营造页右上区域动态定位“查看仓库”按钮。"""
        from module.jiangnan.recognition.text import locate, center
        point = center(locate(self.device.image, 'logistics/warehouse/view', (990, 48, 1280, 700)))
        if point is None:
            return None
        x, y = point
        return Button(area=(), color=(), button=(x-10, y-10, x+10, y+10),
                      name='BUILD_WAREHOUSE_BUTTON_DYNAMIC')

    def is_warehouse_page(self):

        result = self.appear(
            WAREHOUSE_TITLE_CHECK,
            offset=(5, 5),
            similarity=0.88
        )

        if not result:
            result = self._is_warehouse_inventory_layout()

        logger.attr('WarehousePageCheck', result)
        return result

    # --------------------------------------------------------
    # 主界面 -> 营造
    # --------------------------------------------------------

    def goto_build(self, timeout=8):

        logger.hr(
            'JIANGNAN GOTO BUILD'
        )

        if not self.ensure_ready():

            logger.warning(
                'Unable to prepare main page'
            )

            return False

        logger.info(
            'Click build'
        )

        build_button = self.find_main_build_button()
        if build_button is None:
            build_button = self.find_main_build_navigation_button()
        if build_button is None:
            # A delayed city popup can arrive after ensure_ready() has checked
            # the main page. Give it a short window to appear and be dismissed.
            recovery_deadline = time.time() + 2
            while build_button is None and time.time() < recovery_deadline:
                self.device.screenshot()
                if self.handle_startup_popup():
                    logger.info('Popup appeared while opening build; retry')
                    self.device.sleep(0.5)
                    self.device.screenshot()
                build_button = self.find_main_build_button()
                if build_button is None:
                    build_button = self.find_main_build_navigation_button()
                if build_button is None:
                    self.device.sleep(0.3)
            if build_button is None:
                logger.warning('Main build button was not recognized')
                return False
        self.device.click(build_button)
        click_count = 1
        last_click = time.time()

        from module.jiangnan.core.frame import transition_delays
        delays = transition_delays(0.4, self.device)
        deadline = time.time() + timeout
        popup_recoveries = 0

        while time.time() < deadline:

            self.device.screenshot()

            # 城市刚切换完成时，税课司等弹窗可能在点击“营造”之后才到达。
            # 先清掉遮挡，再按当前画面重新找按钮，避免整段等待都停在弹窗上。
            if self.handle_startup_popup():
                # Tax receipt handling can itself take longer than timeout.
                # Give the resumed navigation its own bounded window, instead
                # of clicking build and immediately declaring the scan failed.
                popup_recoveries += 1
                # A normal city-entry chain can contain sign-in, its reward,
                # and the tax receipt. Allow all three before aborting a loop.
                if popup_recoveries > 3:
                    logger.warning('Build navigation repeatedly interrupted by popups')
                    return False
                deadline = time.time() + timeout
                self.device.sleep(0.3)
                self.device.screenshot()
                build_button = self.find_main_build_button()
                if build_button is None:
                    build_button = self.find_main_build_navigation_button()
                if build_button is not None:
                    self.device.click(build_button)
                    click_count += 1
                    last_click = time.time()
                continue

            if self.is_build_page():

                logger.info(
                    'Build page arrived'
                )

                return True

            if click_count < 3 and time.time() - last_click >= 2:
                build_button = self.find_main_build_button()
                if build_button is None:
                    build_button = self.find_main_build_navigation_button()
                if build_button is not None:
                    click_count += 1
                    last_click = time.time()
                    logger.info(
                        f'Retry recognized build button: {click_count}/3'
                    )
                    self.device.click(build_button)

            self.device.sleep(next(delays))

        logger.warning(
            'Build page timeout'
        )

        return False

    # --------------------------------------------------------
    # 营造 -> 仓库
    # --------------------------------------------------------

    def goto_warehouse(self, timeout=8):

        logger.hr(
            'JIANGNAN GOTO WAREHOUSE'
        )

        self.device.screenshot()

        if self.is_warehouse_page():

            logger.info(
                'Already in warehouse'
            )

            return True

        if not self.is_build_page():
            if not self.goto_build():
                return False
        else:
            logger.info('Already in build page')

        # 不同城市的仓库建筑卡片高度不同，“查看仓库”会随卡片下移。
        # 在右上区域动态匹配，点击本次截图中的实际位置。
        warehouse_button = self.find_build_warehouse_button()
        if warehouse_button is None:
            self.device.screenshot()
            if self.is_build_page():
                warehouse_button = self.find_build_warehouse_button()
        if warehouse_button is None:

            logger.warning(
                'Warehouse button not found'
            )

            return False

        logger.info(
            'Click view warehouse'
        )

        self.device.click(
            warehouse_button
        )
        click_count = 1
        last_click = time.time()

        from module.jiangnan.core.frame import FrameMotion, transition_delays
        delays = transition_delays(0.4, self.device)
        motion = FrameMotion()
        deadline = time.time() + timeout

        while time.time() < deadline:
            self.device.screenshot()
            visible = self.is_warehouse_page()
            if motion.settled(self.device.image, visible):
                logger.info('Warehouse page arrived')
                return True
            if visible:
                self.device.sleep(.10)
                continue

            if click_count < 3 and time.time() - last_click >= 2:
                warehouse_button = self.find_build_warehouse_button()
                if warehouse_button is not None:
                    click_count += 1
                    last_click = time.time()
                    logger.info(
                        f'Retry recognized warehouse button: {click_count}/3'
                    )
                    self.device.click(warehouse_button)

            self.device.sleep(next(delays))

        logger.warning(
            'Warehouse page timeout'
        )

        return False

    # ========================================================
    # OCR normalization
    # ========================================================

    @staticmethod
    def normalize_resource_name(name):
        """
        OCR 名称只作为辅助校验。

        正式资源身份由：
            仓库顶部位置
            + 固定资源顺序
        决定。
        """

        if name is None:
            return ''

        name = ''.join(
            re.findall(
                r'[\u3400-\u9fff]+',
                str(name)
            )
        )

        if not name:
            return ''

        if name in WAREHOUSE_RESOURCES or name in WAREHOUSE_DYNAMIC_RESOURCES:
            return name

        if name in WAREHOUSE_OCR_ALIASES:

            corrected = WAREHOUSE_OCR_ALIASES[
                name
            ]

            logger.info(
                f'Warehouse OCR alias: '
                f'{name} -> {corrected}'
            )

            return corrected

        # 正确资源名称位于 OCR 开头
        for resource in sorted(
            WAREHOUSE_RESOURCES + WAREHOUSE_DYNAMIC_RESOURCES,
            key=len,
            reverse=True
        ):

            if name.startswith(resource):
                return resource

        # 已知错误别名位于 OCR 开头
        for alias, resource in sorted(
            WAREHOUSE_OCR_ALIASES.items(),
            key=lambda x: len(x[0]),
            reverse=True
        ):

            if name.startswith(alias):
                return resource

        return ''

    @staticmethod
    def normalize_count(value):

        if value is None:
            return None

        text = str(value).strip()
        # A sentinel (-1), fraction or mixed crop must never become a
        # plausible positive stock by concatenating its digit fragments.
        return int(text) if re.fullmatch(r'[0-9]+', text) else None

    @staticmethod
    def _as_list(result):

        if isinstance(result, list):
            return result

        return [result]

    # ========================================================
    # 自动检测资源行
    # ========================================================

    def _detect_column_rows(
        self,
        x1,
        x2,
        name
    ):
        """
        使用原生分隔线定位两列物资，排除滚动时不完整的行。
        """
        from module.jiangnan.core.frame import recognize_frame
        from module.jiangnan.recognition.layout import warehouse_rows
        rows = list(recognize_frame(self.device, warehouse_rows, x1, x2))

        # Native rows are 120 px apart. During panel opening, the
        # translucent scaled table can briefly pass the ordinary row checks.
        if len(rows) >= 3 and abs(float(np.median([b-a for a, b in rows])) - 120) > 3:
            logger.info(f'Warehouse still transitioning: {name}, {rows}')
            return []
        logger.attr(
            f'WarehouseRows_{name}',
            rows
        )

        return rows

    def _initialize_position_tracker(self):
        """
        当前画面必须已经位于仓库最顶部。

        根据顶部第一页自动得到：

            第 1 行起始 Y
            正常资源行高度

        并将累计滚动距离清零。
        """

        logger.hr(
            'WAREHOUSE INIT POSITION TRACKER'
        )

        # Use the same frame that confirmed the top row in reset_warehouse_top.
        left_rows = self._detect_column_rows(
            330,
            710,
            'LEFT'
        )

        right_rows = self._detect_column_rows(
            710,
            1090,
            'RIGHT'
        )

        row_sets = [rows for rows in (left_rows, right_rows) if rows]
        if not row_sets:
            logger.warning(
                'Unable to initialize warehouse position tracker: no rows'
            )
            self._warehouse_tracker_ready = False
            return False

        # ========================================
        # 第一行顶部
        # ========================================

        origins = [rows[0][0] for rows in row_sets]

        self._warehouse_row_origin = float(
            np.median(origins)
        )

        # ========================================
        # 自动计算正常行高
        # ========================================

        heights = []

        for top, bottom in [row for rows in row_sets for row in rows]:

            height = bottom - top

            if 100 <= height <= 135:
                heights.append(height)

        if heights:

            self._warehouse_row_height = float(
                np.median(heights)
            )

        else:

            self._warehouse_row_height = 120.0

        # The decorative top border can be detected a few pixels before the
        # first true row separator.  Use all top-page rows to solve the common
        # row origin instead of trusting only the first boundary.
        aligned_origins = []
        for rows in row_sets:
            for index, (top, _) in enumerate(rows[:4]):
                aligned_origins.append(
                    float(top) - index * self._warehouse_row_height
                )
        if aligned_origins:
            self._warehouse_row_origin = float(np.median(aligned_origins))

        # The top two rows can be hidden by the warehouse header while the
        # fixed top labels still prove that the list is at absolute row 0.
        # In that state the detector starts at row 2 (around y=297), which
        # previously dropped the first eight ordinary resources forever.
        if (self._warehouse_row_origin >= 2 * self._warehouse_row_height - 20
                and self._warehouse_top_visible()):
            hidden_rows = max(1, int(round(
                (self._warehouse_row_origin - 57.0)
                / self._warehouse_row_height
            )))
            self._warehouse_row_origin -= hidden_rows * self._warehouse_row_height
            logger.info(
                f'Warehouse top rows hidden by header; infer '
                f'{hidden_rows} row(s), origin={self._warehouse_row_origin:.1f}'
            )

        # 当前已经明确在顶部
        self._warehouse_scroll_offset = 0.0

        # 每次重新确认顶部都重新开始闭环，不能沿用上一座城市或
        # 上一次仓库扫描留下的修正值。
        self._warehouse_drag_end_y = 58.0
        self._warehouse_scroll_step_count = 0

        self._warehouse_tracker_ready = True

        logger.attr(
            'WarehouseRowOrigin',
            self._warehouse_row_origin
        )

        logger.attr(
            'WarehouseRowHeight',
            self._warehouse_row_height
        )

        logger.attr(
            'WarehouseScrollOffset',
            self._warehouse_scroll_offset
        )

        return True

    def _update_warehouse_position_from_names(
        self, entries, raw_names, update=True
    ):
        """Use recognized ordinary resources as absolute scroll anchors."""
        if not self._warehouse_tracker_ready or self._warehouse_row_origin is None:
            return None
        layout = self.resource_layout.load(PAGE_WAREHOUSE)
        anchors = []
        for entry, raw_name in zip(entries, raw_names):
            resource = self.normalize_resource_name(raw_name)
            position = layout.get(resource)
            if position is None:
                continue
            row_index, column = position
            # Special resources use a different bottom layout and cannot share
            # the ordinary 120px-row coordinate system.
            if row_index >= len(WAREHOUSE_RESOURCE_ROWS):
                continue
            expected_column = 0 if entry['side'] == 'left' else 1
            if column != expected_column:
                continue
            top = float(entry['row'][0])
            offset = (
                self._warehouse_row_origin
                + row_index * self._warehouse_row_height
                - top
            )
            anchors.append((float(offset), resource, row_index, top))
        if not anchors:
            logger.info('Warehouse position anchors not recognized on current frame')
            return None
        values = np.array([item[0] for item in anchors], dtype=np.float32)
        center = float(np.median(values))
        tolerance = max(18.0, self._warehouse_row_height * 0.22)
        inliers = [
            item for item in anchors
            if abs(item[0] - center) <= tolerance
        ]
        # 底部普通货物只剩最后一行时，画面上可能只有最后一行的一个
        # 货物（当前为海月）
        # 可用锚点。两组徽州特产分隔线同时可见时已经能独立确认底部，
        # 此时接受这个单锚点，避免退回到重复纹理的图像位移估计。
        final_row_anchor = (
            len(inliers) == 1
            and inliers[0][1] == WAREHOUSE_RESOURCE_ROWS[-1][0]
            and self._special_group_dividers() is not None
        )
        if len(inliers) < 2 and not final_row_anchor:
            logger.warning(
                f'Warehouse position anchors disagree: anchors={anchors}'
            )
            return None
        observed = max(0.0, float(np.median([
            item[0] for item in inliers
        ])))
        residual = max(
            abs(item[0] - observed) for item in inliers
        ) if inliers else 0.0
        logger.attr(
            'WarehouseVisualPosition',
            f'offset={observed:.1f}, anchors={len(inliers)}/{len(anchors)}, '
            f'residual={residual:.1f}, names='
            + ','.join(item[1] for item in inliers),
        )
        if update:
            self._warehouse_scroll_offset = observed
        return observed

    def _visible_warehouse_row_offset(self, entries, raw_names):
        """Infer list position from several recognized names without scroll pixels."""
        canonical = {
            resource: (row, column)
            for row, pair in enumerate(WAREHOUSE_RESOURCE_ROWS)
            for column, resource in enumerate(pair)
            if resource is not None
        }
        screen_rows = {'left': 0, 'right': 0}
        offsets = []
        for entry, raw_name in zip(entries, raw_names):
            side = entry['side']
            screen_row = screen_rows[side]
            screen_rows[side] += 1
            resource = self.normalize_resource_name(raw_name)
            position = canonical.get(resource)
            column = 0 if side == 'left' else 1
            if position is not None and position[1] == column:
                offsets.append(position[0] - screen_row)
        if len(offsets) < 3:
            return None
        offset = max(set(offsets), key=offsets.count)
        if offset < 0 or offsets.count(offset) < max(3, len(offsets) - 1):
            return None
        logger.attr(
            'WarehouseVisibleRowOffset',
            f'row={offset}, anchors={offsets.count(offset)}/{len(offsets)}',
        )
        return offset

    def _warehouse_page_context(self):
        """Share geometry and raw names on an exactly unchanged screenshot.

        Never cache quantities or inferred row offsets: they must still be
        read/reconciled by their callers. The copied frame also detects image
        buffers changed in place by a screenshot backend.
        """
        image = self.device.image
        cached = getattr(self, '_warehouse_context_cache', None)
        if (isinstance(image, np.ndarray) and cached is not None
                and np.array_equal(image, cached[0])):
            return [dict(entry) for entry in cached[1]], list(cached[2])
        entries = []
        row_origin = getattr(self, '_warehouse_row_origin', None)
        row_height = getattr(self, '_warehouse_row_height', 120.0)
        expected = []
        if (getattr(self, '_warehouse_scroll_offset', 0) == 0
                and row_origin is not None and row_origin <= 90
                and self._warehouse_top_visible()):
            expected = [
                (round(row_origin + index * row_height),
                 round(row_origin + (index + 1) * row_height))
                for index in range(min(4, len(WAREHOUSE_RESOURCE_ROWS)))
            ]
        for side, x1, x2 in (('left', 330, 710), ('right', 710, 1090)):
            rows = self._detect_column_rows(x1, x2, side.upper())
            if expected:
                # A header can shift the first detected top from 57 to 43/46.
                # Its unchanged bottom still identifies the same physical row.
                missing = [row for row in expected if not any(
                    abs(row[1] - detected[1]) <= row_height * .2
                    for detected in rows
                )]
                rows = sorted({tuple(row) for row in rows + missing})
                logger.info(
                    f'Warehouse top rows reconstructed: side={side}, rows={rows}'
                )
            # Currency counters obscure the right header rule. Recover only
            # the missing partner of a fully visible, aligned left row.
            paired_top = None
            if side == 'right' and len(rows) >= 2 and len(entries) == len(rows) + 1:
                left = [entry['row'] for entry in entries]
                top, bottom = left[0]
                if (38 <= top <= 65 and 164 <= bottom <= 185
                        and abs(rows[0][0] - bottom) <= 3
                        and all(abs(a-b) <= 3 for a, b in zip(
                            [r[1] for r in left[1:]], [r[1] for r in rows]))):
                    paired_top = (bottom - 120, bottom)
                    rows = [paired_top] + rows
            name_buttons, count_buttons = self._create_row_buttons(rows, side)
            for row, name_button, count_button in zip(rows, name_buttons, count_buttons):
                entries.append({
                    'side': side, 'row': row, 'name_button': name_button,
                    'paired_top': row == paired_top,
                    'count_button': count_button,
                })
        if not entries:
            return [], []
        raw_names = self._as_list(WarehouseNameOcr(
            [entry['name_button'] for entry in entries]
        ).ocr(image))[:len(entries)]
        raw_names.extend([None] * (len(entries) - len(raw_names)))
        from module.jiangnan.core.resource import SHAOXING_MERCHANT_RESOURCES
        from module.jiangnan.recognition.item_match import merchant_row
        if isinstance(image, np.ndarray) and image.shape[:2] == (720, 1280):
            for i, (entry, text) in enumerate(zip(entries, raw_names)):
                label = self.normalize_resource_name(text)
                if label in SHAOXING_MERCHANT_RESOURCES:
                    entry['merchant'] = True
                    raw_names[i] = merchant_row(image, entry['side'], entry['row'][1], label)
        if isinstance(image, np.ndarray):
            self._warehouse_context_cache = (
                image.copy(), [dict(entry) for entry in entries], list(raw_names),
            )
        return entries, raw_names

    def _observe_warehouse_position(self, update=True):
        """Re-anchor from the current frame's shared visible resource names."""
        entries, raw_names = self._warehouse_page_context()
        if not entries:
            return None
        return self._update_warehouse_position_from_names(
            entries, raw_names, update=update
        )

    def _get_resource_row_index(
        self,
        screen_top
    ):
        """
        根据当前完整资源行的顶部 Y，
        计算它在整个仓库固定顺序中的行号。

        返回 0-based index。

        例如：
            0 -> 蔬菜 / 肉类
            1 -> 菜肴 / 原木
            2 -> 木板 / 纸
            ...
        """

        if not self._warehouse_tracker_ready:
            return None

        global_y = (
            self._warehouse_scroll_offset
            + screen_top
        )

        relative = (
            global_y
            - self._warehouse_row_origin
        )

        index_float = (
            relative
            / self._warehouse_row_height
        )

        index = int(
            round(index_float)
        )

        # ========================================
        # 检查误差
        # ========================================

        expected_y = (
            self._warehouse_row_origin
            + index
            * self._warehouse_row_height
        )

        error = abs(
            global_y
            - expected_y
        )

        logger.info(
            f'Warehouse row locate: '
            f'screen_y={screen_top}, '
            f'global_y={global_y:.1f}, '
            f'row={index + 1}, '
            f'error={error:.1f}'
        )

        # 正常不应该偏离一个资源行中心太多
        # 滚动后顶部经常只露出半行。它的数量区会同时包含
        # 当前值和“/库存上限”，必须排除，等下一页的完整行再读。
        # 顶部第一行的分隔线会被窗口裁掉少量，实机日志中该行会有
        # 13~14px 偏差，而其余三行仍只有 1~2px。18px 仍远小于
        # 半行距离，不会把相邻货物行混淆。
        if error > 18:

            logger.warning(
                f'Warehouse row position uncertain: '
                f'error={error:.1f}'
            )
            self.save_abnormal_screenshot('warehouse_row_uncertain')

            return None

        if (
            index < 0
            or
            index >= len(
                WAREHOUSE_RESOURCE_ROWS
            )
        ):

            return None

        return index

    def _get_expected_resource(
        self,
        row_index,
        side
    ):
        """
        根据固定资源顺序得到资源名称。
        """

        if (
            row_index is None
            or
            row_index < 0
            or
            row_index >= len(
                WAREHOUSE_RESOURCE_ROWS
            )
        ):
            return None

        column = 0 if side == 'left' else 1 if side == 'right' else None
        if column is None:
            return None
        return self.resource_layout.resource_at(
            PAGE_WAREHOUSE,
            row_index,
            column,
        )

    @staticmethod
    def _estimate_scroll_shift(before, after, minimum_shift=0.0):
        """四行上滑后只剩底部文字尾部重叠，按两列名称核对实际位移。"""
        from module.jiangnan.recognition.registration import vertical_shift
        height = len(before)
        shift, score = vertical_shift(
            before, after, max(0, height - 15), height - 3, ((8, 210), (388, 640)),
            min_shift=minimum_shift, max_shift=540,
        )
        if shift is None or not 0 <= shift <= 540 or score < 0.60:
            return None, score
        return float(shift), score

    # ========================================================
    # 动态建立 OCR 区域
    # ========================================================

    def _create_row_buttons(
        self,
        rows,
        side
    ):

        name_buttons = []
        count_buttons = []

        if side == 'left':

            name_x1 = 338
            name_x2 = 540

            # 只包含右侧数字，避开资源图标和进度条。
            count_x1 = 610
            count_x2 = 710

        else:

            name_x1 = 718
            name_x2 = 970

            count_x1 = 990
            count_x2 = 1090

        for index, (top, bottom) in enumerate(rows):

            # -----------------------------
            # 资源名称位于一行上方
            # -----------------------------

            name_area = (
                name_x1,
                top + 10,
                name_x2,
                min(
                    top + 40,
                    bottom - 5
                )
            )

            name_buttons.append(
                Button(
                    area=name_area,
                    color=(),
                    button=name_area,
                    name=(
                        f'WAREHOUSE_{side.upper()}_'
                        f'NAME_{index}'
                    ),
                )
            )

            # -----------------------------
            # 当前库存数字
            #
            # 特意不包含下面的 /3600
            # -----------------------------

            # 顶部被窗口裁掉的短行，当前数量位置更靠上；
            # 完整行则位于 top+35 左右。分开处理可避免读到下方分母。
            row_height = bottom - top
            # A 120px row after scrolling has a normal separator even at
            # y=70. Moving that crop down reads the denominator (e.g. 1800).
            if top < 80 and row_height > 125:
                # 仓库首行上沿被标题遮住，实际数字比普通完整行低约
                # 25px。旧框 (top+25, top+75) 只截到 3600 的末尾。
                count_y1 = top + 40
                count_y2 = top + 92
            elif row_height < 110:
                count_y1 = top + 10
                count_y2 = top + 60
            else:
                count_y1 = top + 25
                count_y2 = top + 75

            count_area = (
                count_x1,
                count_y1,
                count_x2,
                min(
                    count_y2,
                    bottom - 5
                )
            )

            count_buttons.append(
                Button(
                    area=count_area,
                    color=(),
                    button=count_area,
                    name=(
                        f'WAREHOUSE_{side.upper()}_'
                        f'COUNT_{index}'
                    ),
                )
            )

        return (
            name_buttons,
            count_buttons
        )

    # ========================================================
    # 识别当前屏幕所有完整普通资源
    # ========================================================

    def read_current_page(
        self,
        verify_names=False,
        target_resources=None,
        observed_layout=None,
        allow_position_correction=True,
    ):
        """按当前画面 OCR 名称和库存，不依赖页码或累计滑动位置。"""
        logger.hr('READ WAREHOUSE PAGE')

        self._warehouse_read_position = None
        entries, raw_names = self._warehouse_page_context()
        if not entries:
            logger.warning('No complete warehouse rows are visible')
            return {}

        # Reconstruct absolute list offset from all recognized resource names
        # before using position as an OCR correction source.
        observed_position = self._update_warehouse_position_from_names(
            entries, raw_names, update=True
        )
        if observed_position is not None:
            self._warehouse_read_position = (
                self.device.image, observed_position,
                ([dict(entry) for entry in entries], list(raw_names)),
                getattr(self.device, 'screenshot_captured_at', None),
            )
        visible_offset = (self._visible_warehouse_row_offset(entries, raw_names)
                          if allow_position_correction else None)

        targets = set(target_resources) if target_resources is not None else None
        ordinary_names = {
            name for pair in WAREHOUSE_RESOURCE_ROWS for name in pair
            if name is not None
        }
        selected = []
        requested = getattr(self, '_production_requested', None)
        screen_rows = {'left': 0, 'right': 0}
        for entry, raw_name in zip(entries, raw_names):
            screen_row = screen_rows[entry['side']]
            screen_rows[entry['side']] += 1
            recognized = self.normalize_resource_name(raw_name)
            # The special four-item groups have ordinary-row separators too.
            # Never infer an ordinary resource from one of these group rows.
            if '特产' in str(raw_name):
                continue
            # Several recognized names give a stronger page anchor than a
            # single separator at the clipped top edge of the list.
            row_index = None
            expected = None
            if visible_offset is not None:
                inferred_row = visible_offset + screen_row
                if 0 <= inferred_row < len(WAREHOUSE_RESOURCE_ROWS):
                    column = 0 if entry['side'] == 'left' else 1
                    expected = WAREHOUSE_RESOURCE_ROWS[inferred_row][column]
                    row_index = inferred_row
            if expected is None and allow_position_correction:
                row_index = self._get_resource_row_index(entry['row'][0])
                expected = self._get_expected_resource(
                    row_index, entry['side']
                )
            if entry.get('paired_top') and (
                    not recognized or recognized not in ordinary_names
                    or not str(raw_name).strip().startswith(recognized)
                    or (expected and expected != recognized)):
                continue
            resource = recognized
            if (expected and recognized != expected and recognized not in ordinary_names
                    and not entry.get('merchant')):
                # 仓库普通货物的顺序在所有城市完全一致。滑动跟踪
                # 已把行定位误差限制在 10px 内时，固定位置比单次
                # 名称 OCR 更可靠，可修正“黏土 -> 黏十”、
                # “油墨 -> 油黑”等偶发错字或空结果。
                resource = expected
                logger.info(
                    f'Warehouse OCR corrected by position: '
                    f'row={row_index + 1}, side={entry["side"]}, '
                    f'raw={raw_name}, recognized={recognized or "<empty>"}, '
                    f'expected={expected}'
                )
            if not resource:
                logger.warning(
                    f'Warehouse row name unreadable: '
                    f'side={entry["side"]}, row={entry["row"]}, raw={raw_name}'
                )
                continue
            if targets is not None and resource not in targets:
                continue
            if requested is not None and resource not in requested:
                # Many labels include the origin city after the resource.
                # Require an exact prefix AND a multi-row positional vote.
                if (visible_offset is None or expected != resource
                        or not str(raw_name).strip().startswith(resource)):
                    continue
            entry['raw_name'] = raw_name
            entry['resource'] = resource
            entry['observed_row'] = row_index
            selected.append(entry)

        if not selected:
            if targets is not None and any(
                self.normalize_resource_name(name) for name in raw_names
            ):
                logger.info('No targeted warehouse resource on current view')
            else:
                logger.warning(
                    'No warehouse resource names recognized on current view'
                )
            return {}

        counts = self._consensus_digit_batch(
            [entry['count_button'] for entry in selected],
            [entry['resource'] for entry in selected],
        )

        canonical_positions = {
            resource: (row_index, column)
            for row_index, pair in enumerate(WAREHOUSE_RESOURCE_ROWS)
            for column, resource in enumerate(pair)
            if resource is not None
        }
        result = {}
        from collections import Counter
        occurrences = Counter(row['resource'] for row in selected)
        for index, entry in enumerate(selected):
            resource = entry['resource']
            if occurrences[resource] > 1:
                if resource not in result:
                    logger.warning(f'Ambiguous duplicate warehouse row: {resource}')
                    result[resource] = -1
                continue
            count = counts[index] if index < len(counts) else None
            if (observed_layout is not None and resource in canonical_positions
                    and self.normalize_resource_name(entry['raw_name']) == resource
                    and entry['observed_row'] is not None
                    and 0 <= entry['observed_row'] < len(WAREHOUSE_RESOURCE_ROWS)):
                observed_layout[resource] = (entry['observed_row'], 0 if entry['side'] == 'left' else 1)
            logger.info(
                f'Warehouse resource OCR: side={entry["side"]}, '
                f'raw={entry["raw_name"]}, {resource}={count}'
            )
            if count is not None or requested is None or resource in requested:
                result[resource] = -1 if count is None else count

        logger.attr('WarehousePageInventory', result)
        return result

    # ========================================================
    # 仓库列表画面比较
    # ========================================================

    def _warehouse_list_image(self):

        return self.device.image[
            self.LIST_Y1:self.LIST_Y2,
            self.LIST_X1:self.LIST_X2
        ].copy()

    @staticmethod
    def _list_stationary(before, after):
        from module.jiangnan.recognition.registration import stationary
        return stationary(before, after)

    # ========================================================
    # 回顶部
    # ========================================================

    def reset_warehouse_top(self, max_swipes=15):
        """以首行名称确认仓库顶部，回弹结束后再建立行坐标。"""
        self._warehouse_bottom_confirmed = False
        self._warehouse_context_cache = None
        self._warehouse_page_frame = None
        self._warehouse_read_position = None
        self._warehouse_tracker_ready = False
        logger.hr('WAREHOUSE RESET TOP')

        from module.jiangnan.core.frame import capture_if_needed
        capture_if_needed(self.device)
        if self._warehouse_top_visible():
            return self._initialize_position_tracker()

        for attempt in range(max_swipes):
            if self.is_network_timeout_popup() or not self.is_warehouse_page():
                return False
            # Short swipes can be swallowed during inertia. Increase touch
            # samples on retries, then revert to the normal swipe path.
            speed = 48 if attempt < 3 else 32 if attempt < 5 else None
            self._warehouse_fast_swipe((650, 95), (650, 550),
                                       name='WAREHOUSE_TO_TOP', linear_speed=speed)
            gestures.settle(self.device, .42)
            if self._warehouse_top_visible():
                # During the rebound the first divider can still be at y=236.
                # Confirm two stationary list frames and the top names again.
                if not self._wait_warehouse_stable():
                    return False
                if self._warehouse_top_visible():
                    return self._initialize_position_tracker()

        logger.warning('Warehouse reset top reached max swipes')
        return False

    # ========================================================
    # 向后浏览一段
    # ========================================================

    def _warehouse_bottom_visible(self, page_context=None):
        """Confirm the final ordinary row and both special rows on this frame."""
        if self._special_group_dividers() is None:
            return False
        entries, raw_names = (page_context if page_context is not None
                              else self._warehouse_page_context())
        bottom = any(
            entry['side'] == 'left' and self.normalize_resource_name(name) == '铜板'
            for entry, name in zip(entries, raw_names)
        )
        logger.attr('WarehouseBottomVisible', bottom)
        return bottom

    def scroll_warehouse_down(
        self,
        target_rows=4,
        max_swipes=2
    ):
        """Scroll down, using recognized resources as the position truth."""
        # A page read has just established this frame's absolute offset.
        # Consume once. Capture time also distinguishes reused backend buffers.
        read_position = getattr(self, '_warehouse_read_position', None)
        self._warehouse_read_position = None
        reuse_position = (read_position is not None
                          and read_position[0] is self.device.image
                          and read_position[3] == getattr(self.device, 'screenshot_captured_at', None))
        if not self._warehouse_tracker_ready:
            logger.warning('Warehouse tracker is not ready')
            return None
        if self._warehouse_bottom_confirmed:
            logger.info('Warehouse bottom already confirmed')
            return False
        if reuse_position:
            from module.jiangnan.core.frame import capture_if_needed
            capture_if_needed(self.device)
        else:
            self.device.screenshot()
        if self.is_network_timeout_popup():
            self._warehouse_tracker_ready = False
            return None
        bottom_visible = (self._warehouse_bottom_visible(page_context=read_position[2])
                          if reuse_position else self._warehouse_bottom_visible())
        if bottom_visible:
            self._warehouse_bottom_confirmed = True
            self._warehouse_page_frame = self.device.image
            logger.info('Warehouse bottom confirmed by final row and special groups')
            return False

        target_shift = self._warehouse_row_height * target_rows
        stall_shift_threshold = 5.0
        logger.info(
            f'Warehouse scroll target: {target_shift:.1f}px '
            f'({target_rows} rows)'
        )

        # No gesture occurred since the page read. Reuse its confirmed offset,
        # retaining the popup check above and the post-drag visual anchors
        # below. Independent/retried scrolling still obtains its own anchors.
        if reuse_position:
            observed_before = read_position[1]
            logger.attr('WarehousePreDragPositionReused', observed_before)
        else:
            observed_before = self._observe_warehouse_position(update=True)
        before_offset = (
            observed_before
            if observed_before is not None
            else self._warehouse_scroll_offset
        )
        near_bottom_offset = (
            max(0, len(WAREHOUSE_RESOURCE_ROWS) - 5)
            * self._warehouse_row_height
            - self._warehouse_row_height * 0.5
        )
        near_bottom = before_offset >= near_bottom_offset
        attempts = max(1, int(max_swipes))

        for attempt in range(attempts):
            if attempt:
                self.device.screenshot()
                if self.is_network_timeout_popup():
                    self._warehouse_tracker_ready = False
                    return None
            before = self._warehouse_list_image()
            drag_end_y = int(round(max(
                25.0,
                min(130.0, self._warehouse_drag_end_y - attempt * 8.0),
            )))
            logger.attr(
                'WarehouseAdaptiveDrag',
                f'end_y={drag_end_y}, attempt={attempt + 1}/{attempts}',
            )
            self._warehouse_drag(
                (650, 550),
                (650, drag_end_y),
                name='WAREHOUSE_DOWN_RETRY' if attempt else 'WAREHOUSE_DOWN'
            )
            self.device.screenshot()
            after = self._warehouse_list_image()
            if self.is_network_timeout_popup():
                logger.warning('Network popup appeared during warehouse swipe')
                self._warehouse_tracker_ready = False
                return None
            if self._warehouse_bottom_visible():
                self._warehouse_bottom_confirmed = True
                self._warehouse_page_frame = self.device.image
                logger.info('Warehouse bottom confirmed after swipe')
                return False
            if self._list_stationary(before, after):
                if near_bottom:
                    self._warehouse_bottom_confirmed = True
                    self._warehouse_page_frame = self.device.image
                    logger.info('Warehouse bottom reached')
                    return False
                logger.warning(
                    f'Warehouse drag did not move away from bottom: '
                    f'retry={attempt + 1}/{attempts}'
                )
                continue

            # First try absolute visual anchors from all currently visible rows.
            # Only if that fails do we fall back to image-translation matching.
            observed_after = self._observe_warehouse_position(update=False)
            source = 'visual_anchors'
            score = 1.0
            if observed_after is not None:
                shift = observed_after - before_offset
            else:
                source = 'image_match_fallback'
                minimum_shift = (
                    0.0 if near_bottom else max(
                        0.0,
                        target_shift - self._warehouse_row_height * 1.5,
                    )
                )
                shift, score = self._estimate_scroll_shift(
                    before,
                    after,
                    minimum_shift=minimum_shift,
                )

            logger.attr(
                'WarehouseScrollPositionSource',
                f'{source}, score={score:.3f}'
            )
            if shift is None:
                logger.warning('Unable to determine warehouse scroll distance')
                self._warehouse_tracker_ready = False
                return None
            if shift <= stall_shift_threshold:
                if near_bottom:
                    logger.info(f'Warehouse bottom stall: shift={shift:.1f}px')
                    self._warehouse_bottom_confirmed = True
                    self._warehouse_page_frame = self.device.image
                    return False
                logger.warning(
                    f'Warehouse zero-shift before bottom: '
                    f'shift={shift:.1f}px, retry={attempt + 1}/{attempts}'
                )
                continue

            if observed_after is not None:
                self._warehouse_scroll_offset = max(0.0, observed_after)
            else:
                self._warehouse_scroll_offset = max(
                    0.0, before_offset + float(shift)
                )

            # Correct the next gesture from what the screen actually moved,
            # instead of from an accumulated nominal page counter.
            error = target_shift - float(shift)
            correction = max(-40.0, min(40.0, error * 0.70))
            self._warehouse_drag_end_y = max(
                25.0,
                min(130.0, self._warehouse_drag_end_y - correction),
            )
            logger.attr(
                'WarehouseScrollCorrection',
                f'observed_shift={shift:.1f}px, error={error:.1f}px, '
                f'next_end_y={self._warehouse_drag_end_y:.1f}',
            )
            logger.attr('WarehouseScrollStep', f'{shift:.1f}')
            logger.attr(
                'WarehouseScrollOffset',
                f'{self._warehouse_scroll_offset:.1f}'
            )

            logger.info(
                f'Warehouse scroll complete: {shift:.1f}px '
                f'(target={target_shift:.1f}px, source={source})'
            )
            self._warehouse_page_frame = self.device.image
            return True

        logger.warning('Warehouse did not move before expected bottom')
        self._warehouse_tracker_ready = False
        return None

    def read_special_items(self, target_resources=None):

        logger.hr(
            'READ WAREHOUSE SPECIAL ITEMS'
        )

        result = {}
        dividers = self._special_group_dividers()
        if dividers is None:
            logger.warning('Warehouse special rows not located; skip uncertain counts')
            self.save_abnormal_screenshot('warehouse_special_rows_missing')
            return result
        right_divider, left_divider = dividers
        aligned = abs(right_divider - left_divider) <= 6
        count_buttons = {}
        slot_dividers = {}
        for name, reference in WAREHOUSE_SPECIAL_COUNT_SLOTS.items():
            x1, _, x2, _ = reference.area
            divider = right_divider if x1 >= 710 else left_divider
            if aligned:
                # Copper mirrors complete the final ordinary row. Tea/wine
                # now occupy the left group, carvings the right, on one row.
                shift = -380 if x1 >= 710 else 380
                x1, x2 = x1 + shift, x2 + shift
            slot_dividers[name] = divider
            area = (x1, divider - 29, x2, divider - 5)
            count_buttons[name] = Button(
                area=area, color=(), button=area,
                name=f'WAREHOUSE_SPECIAL_COUNT_{name}',
            )
        selected = [
            (name, button)
            for name, button in count_buttons.items()
            if target_resources is None or name in target_resources
        ]

        for name, button in selected:

            logger.info(
                f'Warehouse special count area: '
                f'{name}={button.area}'
            )

        slots = [
            (name, button.area[0], slot_dividers[name])
            for name, button in selected
        ]
        try:
            result, diagnostics = read_special_digits(
                self.device.image, slots,
                read_scored,
            )
        except (RuntimeError, ValueError, OSError, TimeoutError) as exc:
            logger.warning(f'Warehouse special digit recognition failed: {exc}')
            result, diagnostics = {}, {'error': str(exc)}
        missing = [name for name, _ in selected if name not in result]
        if missing:
            logger.warning(f'Unable to confirm special items: {missing}; reads={diagnostics}')
            # Keep a full screenshot and exact crop/read metadata at failure,
            # so future -1 values can be checked against the actual frame.
            path = self.save_abnormal_screenshot('warehouse_special_unreadable')
            if isinstance(path, (str, Path)):
                try:
                    Path(path).with_suffix('.json').write_text(json.dumps({
                        'missing': missing, 'slots': slots, 'readings': diagnostics,
                    }, ensure_ascii=False, indent=2), encoding='utf-8')
                except OSError as exc:
                    logger.warning(f'Unable to save warehouse digit diagnostics: {exc}')

        logger.attr(
            'WarehouseSpecialInventory',
            result
        )

        return result

    def _special_group_dividers(self):
        """Locate tea/wine then carving separators in either warehouse layout."""
        from module.jiangnan.core.frame import recognize_frame
        from module.jiangnan.recognition.layout import warehouse_special_dividers
        return recognize_frame(self.device, warehouse_special_dividers)

    def read_special_capacities(self):
        """两组特产各自合计占用容量，上限与同城普通货物一致。"""
        capacity = self.warehouse_capacity
        if not capacity or capacity <= 0:
            return {}
        return {group: capacity for group in WAREHOUSE_SPECIAL_CAPACITY_SLOTS}

    # ========================================================
    # 合并库存
    # ========================================================
    @staticmethod
    def _merge_inventory(
        inventory,
        new_data,
        capacity=None,
        conflicts=None,
    ):

        for name, count in new_data.items():

            if conflicts is not None and name in conflicts:
                continue

            # 第一次识别
            if name not in inventory:

                inventory[name] = count
                continue

            old_count = inventory[name]

            # 两次结果一样
            if old_count == count:
                continue

            # Neither capacity nor read order establishes which OCR value is
            # correct. Keep conflicting valid readings unknown for this scan;
            # otherwise a later overlapping page can silently revive a bad 0.
            if int(old_count) >= 0 and int(count) >= 0:
                final_count = -1
                if conflicts is not None:
                    conflicts.add(name)
            elif int(count) >= 0:
                final_count = int(count)
            else:
                final_count = int(old_count)

            logger.warning(
                f'Warehouse inventory OCR differs: '
                f'{name}, '
                f'old={old_count}, '
                f'new={count}, '
                f'resolved={final_count}'
            )

            inventory[name] = final_count

    # ========================================================
    # 完整扫描
    # ========================================================

    def _warehouse_target_rows(self, known_names):
        """Read names once and use the lower divider of each complete card."""
        entries, raw_names = self._warehouse_page_context()
        rows = []
        for entry, raw_name in zip(entries, raw_names):
            name = self.normalize_resource_name(raw_name)
            top, bottom = entry['row']
            if name in known_names and 100 <= bottom - top <= 142:
                column = 0 if entry['side'] == 'left' else 1
                rows.append((name, column, bottom))
        return rows

    @staticmethod
    def _warehouse_target_origin(rows, positions, row_height):
        """Project several visible dividers back to the first row's divider."""
        anchors = [
            bottom - positions[name][0] * row_height
            for name, column, bottom in rows
            if name in positions and positions[name][1] == column
        ]
        if len(anchors) < 2:
            return None
        middle = float(np.median(anchors))
        inliers = [y for y in anchors if abs(y - middle) <= 18]
        if len(inliers) < max(2, len(anchors) - 1):
            return None
        return float(np.median(inliers))

    def _drag_warehouse_toward(self, delta):
        # Seek up to four rows per gesture, then re-anchor on visible labels.
        distance = round(min(480, max(70, abs(delta))))
        start_y = 550 if delta > 0 else 70
        end_y = start_y - distance if delta > 0 else start_y + distance
        self._warehouse_drag(
            (650, start_y), (650, end_y),
            name='WAREHOUSE_TARGET_DOWN' if delta > 0 else 'WAREHOUSE_TARGET_UP',
        )
        self.device.sleep(0.4)
        self.device.screenshot()

    def _warehouse_long_seek(self, downward):
        """Wait for inertia to stop before trusting names or quantities."""
        start, end = ((550, 100) if downward else (100, 550))
        self._warehouse_fast_swipe((650, start), (650, end), name='WAREHOUSE_TARGET_FAR')
        self.device.sleep(.65)
        return self._wait_warehouse_stable()

    def _wait_warehouse_stable(self):
        """Check motion on the list itself before accepting a fast swipe."""
        previous = None
        for _ in range(20):
            self.device.screenshot()
            if self.is_network_timeout_popup() or not self.is_warehouse_page():
                return False
            frame = self._warehouse_list_image()
            if previous is not None:
                # High-contrast text changes many pixels even at 1px drift.
                # Compare the centre strip with the same rows in the next frame.
                band = previous[150:300, 20:-20]
                scores = cv2.matchTemplate(frame[146:304, 20:-20], band, cv2.TM_CCOEFF_NORMED)
                _, score, _, (_, y) = cv2.minMaxLoc(scores)
                if score >= .95 and abs(y - 4) <= 2:
                    logger.attr('WarehouseSeekDrift', y - 4)
                    return True
            previous = frame
            self.device.sleep(.18)
        logger.warning('Warehouse fast seek did not settle')
        return False

    def check_production_positions(self, readings, required):
        # The production shortcut reads the whole view, but only requested
        # goods with a valid count may initiate a correction.
        names = {name for name in required if readings.get(name) is not None
                 and int(readings[name]) >= 0}
        if names:
            layout = self.resource_layout.load(PAGE_WAREHOUSE)
            self._check_visible_positions(
                PAGE_WAREHOUSE, self._warehouse_target_rows(layout), layout, names,
            )

    def _check_visible_positions(self, page, rows, layout, names, row_height=120.0):
        # Production can open on any row. Require a strict majority of known
        # cards across multiple rows before trusting an absolute position.
        anchors = [bottom - layout[name][0] * row_height
                   for name, column, bottom in rows if layout[name][1] == column]
        if len(anchors) < 3 or len({name for name, _, _ in rows}) != len(rows):
            return
        origin = float(np.median(anchors))
        if sum(abs(y - origin) <= 18 for y in anchors) < max(3, len(rows) // 2 + 1):
            return
        observed = {}
        last_row = max(row for row, _ in layout.values())
        for name, column, bottom in rows:
            row = round((bottom - origin) / row_height)
            if not 0 <= row <= last_row or abs(bottom - origin - row * row_height) > 18:
                return
            observed[name] = (row, column)
        if len(set(observed.values())) != len(observed):
            return
        for name in sorted(names.intersection(observed)):
            self.resource_layout.confirm_position(
                page, name, observed[name], evidence=observed,
            )

    def _seek_warehouse_targets(self, targets, layout, max_moves=16, *, merchant=False):
        """Check the open frame, then use OCR anchors to move toward missing goods."""
        readings = {}
        if not targets:
            return readings, True
        visited = set()
        repositioned = set()
        fast_direction = None
        reset_used = False
        row_height = 120.0
        for move in range(max_moves + 1):
            if self.is_network_timeout_popup():
                return None, False
            current = self.read_current_page(
                target_resources=targets - readings.keys(),
                allow_position_correction=False,
            )
            found = {name: value for name, value in current.items() if value >= 0}
            newly_read = targets.intersection(found) - readings.keys()
            readings.update(found)
            complete = targets <= readings.keys()
            rows = self._warehouse_target_rows(layout)
            if newly_read:
                page = PAGE_MERCHANT_WAREHOUSE if merchant else PAGE_WAREHOUSE
                self._check_visible_positions(page, rows, layout, newly_read, row_height)
            if complete:
                return readings, True
            visible = {name for name, _, _ in rows} | current.keys()
            pending = targets - readings.keys()
            missing = pending - visible
            # Retry an unreadable edge card before leaving this view, even
            # when another requested resource is several pages away.
            retry = next(((name, bottom) for name, _, bottom in rows
                          if name in pending and name not in repositioned
                          and abs(bottom - 350) >= 70), None)
            if retry and move < max_moves:
                name, bottom = retry
                repositioned.add(name)
                self._drag_warehouse_toward(bottom - 350)
                continue
            if not missing:
                # A name without a quantity cannot complete the lookup.
                break
            if move == max_moves or not missing <= layout.keys():
                break
            origin = self._warehouse_target_origin(rows, layout, row_height)
            if origin is None:
                break
            deltas = {
                name: origin + layout[name][0] * row_height - 350
                for name in missing
            }
            target = min(deltas, key=lambda name: (abs(deltas[name]), name))
            delta = deltas[target]
            state = (target, round(origin / 24))
            # A complete card at the configured location would be readable
            # here. Its absence indicates a stale position or unclear frame.
            expected_divider = delta + 350
            if (self.LIST_Y1 + row_height - 18 <= expected_divider <= self.LIST_Y2 - 20
                    or state in visited):
                break
            visited.add(state)
            logger.attr('WarehouseTargetPosition',
                        f'{target}, first_divider={origin:.0f}, delta={delta:.0f}')
            # Only accelerate long jumps. After overshoot use held drags to
            # prevent bouncing between the two sides of the same target.
            fast = (abs(delta) >= 10 * row_height and fast_direction in (None, delta > 0)
                    and getattr(getattr(self, 'config', None), 'Emulator_ControlMethod', None) == 'MaaTouch')
            if (fast and delta < 0 and not reset_used and layout[target][0] <= 2
                    and layout.get('蔬菜') == (0, 0) and layout.get('肉类') == (0, 1)):
                reset_used = True
                if not self.reset_warehouse_top():
                    return None, False
            elif fast:
                fast_direction = delta > 0
                if not self._warehouse_long_seek(fast_direction):
                    return None, False
            else:
                self._drag_warehouse_toward(delta)
        return readings, False

    def _learn_warehouse_target_positions(self, page, targets, layout, max_pages):
        """Scan from a confirmed top and correct positions using overlapping names."""
        readings = {}
        observed = {}
        row_height = getattr(self, '_warehouse_row_height', 120.0)
        origin = getattr(self, '_warehouse_row_origin', None)
        origin = (57.0 if origin is None else origin) + row_height
        last_row = max((row for row, _ in layout.values()), default=-1)
        for page_index in range(max_pages):
            if self.is_network_timeout_popup():
                return None
            current = self.read_current_page(
                target_resources=targets - readings.keys(),
                allow_position_correction=False,
            )
            readings.update({name: value for name, value in current.items() if value >= 0})
            rows = self._warehouse_target_rows(layout)
            if observed:
                anchored = self._warehouse_target_origin(rows, observed, row_height)
                if anchored is None or anchored >= origin - 12:
                    break
                origin = anchored
            for name, column, bottom in rows:
                row = round((bottom - origin) / row_height)
                if (0 <= row <= last_row
                        and abs(bottom - origin - row * row_height) <= 18):
                    observed[name] = (row, column)
            revised = {**layout, **observed}
            consistent = len(set(revised.values())) == len(revised)
            if consistent and targets <= readings.keys():
                # Give each observed target at most one vote per lookup.
                # Never move unrelated labels on the strength of one OCR pass.
                for name in sorted(targets.intersection(observed)):
                    self.resource_layout.confirm_position(page, name, observed[name], evidence=observed)
                break
            if page_index + 1 < max_pages:
                self._drag_warehouse_toward(220)
        return readings

    def find_warehouse_targets(self, target_resources, max_pages=20):
        """Read specified ordinary goods from the current position."""
        targets = set(target_resources)
        if not targets:
            return {}
        layout = self.resource_layout.load(PAGE_WAREHOUSE)
        readings, located = self._seek_warehouse_targets(targets, layout)
        if readings is None or located:
            return readings
        logger.info(f'Warehouse target layout mismatch: {sorted(targets - readings.keys())}')
        if not self.reset_warehouse_top():
            return readings
        if self.warehouse_capacity is None:
            self.warehouse_capacity = self.read_warehouse_capacity()
        recovered = self._learn_warehouse_target_positions(
            PAGE_WAREHOUSE, targets - readings.keys(), layout, max_pages,
        )
        return None if recovered is None else dict(readings, **recovered)

    def find_warehouse_special_targets(self, target_resources, max_swipes=15):
        """Seek the shared-stock rows from the already open warehouse."""
        for attempt in range(max_swipes + 1):
            if self.is_network_timeout_popup() or not self.is_warehouse_page():
                break
            dividers = self._special_group_dividers()
            # Ordinary rows can have the same spacing as the legacy staggered
            # groups. For that layout require the last ordinary row as well.
            if dividers is not None and (
                abs(dividers[0] - dividers[1]) <= 6 or self._warehouse_bottom_visible()
            ):
                if attempt:
                    # The shared rows may still bounce after a flick. Refresh
                    # their dividers on the settled frame before reading stock.
                    if not self._wait_warehouse_stable():
                        return {}
                    fresh = self._special_group_dividers()
                    if fresh is None or (abs(fresh[0] - fresh[1]) > 6
                                         and not self._warehouse_bottom_visible()):
                        continue
                return self.read_special_items(target_resources=target_resources)
            if attempt == max_swipes:
                break
            self._warehouse_fast_swipe((650, 550), (650, 100), name='WAREHOUSE_TO_SPECIAL')
            self.device.sleep(0.4)
            self.device.screenshot()
        logger.warning(f'Warehouse special rows not reached: {sorted(target_resources)}')
        return {}

    def _recover_clipped_warehouse_row(self, inventory, target_resources, attempted, observed_layout):
        position = getattr(self, '_warehouse_read_position', None)
        if position is None or position[0] is not self.device.image:
            return {}
        offset = position[1]
        row_height = self._warehouse_row_height
        row = round((offset + self.LIST_Y1 - self._warehouse_row_origin) / row_height)
        if not 0 < row < len(WAREHOUSE_RESOURCE_ROWS):
            return {}
        top = self._warehouse_row_origin + row * row_height - offset
        if abs(top - self.LIST_Y1) > row_height / 4:
            return {}
        pair = WAREHOUSE_RESOURCE_ROWS[row]
        visible = {self.normalize_resource_name(name) for name in position[2][1]}
        # A recognized item in the opposite column is evidence that the row
        # is at this edge. Move it fully onscreen before retrying the other cell.
        missing = {
            name for name, other in (pair, pair[::-1])
            if name and other in visible and inventory.get(name, -1) < 0
            and name not in attempted and (target_resources is None or name in target_resources)
        }
        if not missing:
            return {}
        attempted.update(missing)
        logger.info(f'Warehouse recheck clipped top row: row={row + 1}, items={sorted(missing)}')
        self._warehouse_drag((650, 320), (650, 320 + round(row_height / 2)),
                             name='WAREHOUSE_RECHECK_TOP_ROW')
        self.device.screenshot()
        if self.is_network_timeout_popup():
            logger.warning('Network popup interrupted warehouse row recheck')
            return None
        return self.read_current_page(
            verify_names=True, target_resources=missing, observed_layout=observed_layout,
        )

    def _recheck_warehouse_missing_columns(self, inventory, conflicts):
        # A full pass can skip consecutive rows, even at the top. Only
        # seek named ordinary cards. A conflict still needs an independent scan.
        missing = set(name for pair in WAREHOUSE_RESOURCE_ROWS for name in pair
                       if name and inventory.get(name, -1) < 0 and name not in conflicts)
        if not missing:
            return
        logger.info(f'Warehouse recheck missing columns: {sorted(missing)}')
        # A clipped first row can leave both names unreadable. Re-anchor
        # at the verified top before using the ordinary position correction.
        if all(name in missing for name in WAREHOUSE_RESOURCE_ROWS[0]):
            if not self.reset_warehouse_top():
                return
            first = self.read_current_page(target_resources=missing)
            self._merge_inventory(inventory, {k: v for k, v in first.items()
                                               if k in missing and v >= 0},
                                  capacity=self.warehouse_capacity, conflicts=conflicts)
            missing = {k for k in missing if inventory.get(k, -1) < 0}
            if not missing:
                return
        layout = self.resource_layout.load(PAGE_WAREHOUSE)
        recovered, _ = self._seek_warehouse_targets(missing, layout, max_moves=10)
        if recovered:
            self._merge_inventory(
                inventory, {name: recovered[name] for name in missing & recovered.keys()},
                capacity=self.warehouse_capacity, conflicts=conflicts,
            )

    def scan_inventory(
        self,
        max_pages=30,
        return_main=True,
        target_resources=None,
        learn_layout=False,
        city_name=None,
    ):
        """
        完整读取仓库库存。

        流程：

            主界面
            -> 营造
            -> 查看仓库
            -> 回到列表顶部
            -> 逐屏读取普通资源
            -> 滚动
            -> 判断到底
            -> 读取徽州特产
            -> 返回主界面

        Returns:
            dict:
                {
                    '蔬菜': 8948,
                    '肉类': 2465,
                    ...
                }

            None:
                扫描未完整完成
        """

        logger.hr(
            'JIANGNAN WAREHOUSE SCAN',
            level=0
        )


        # 防止切换城市后沿用上一座城市的容量。
        self.warehouse_capacity = None
        self.warehouse_special_capacity = {}
        self.merchant_capacity = None
        self.warehouse_layout_saved = False
        state = getattr(getattr(self, 'config', None), '_jiangnan_inventory_state', None)
        self._warehouse_baseline = state.load_inventories((city_name,))[city_name] if state and city_name else {}

        if not self.goto_warehouse():

            logger.warning(
                'Unable to open warehouse'
            )

            return None

        target_resources = (
            set(target_resources) if target_resources is not None else None
        )
        inventory = {}
        conflicts = set()
        rechecked = set()
        observed_layout = {} if learn_layout else None
        complete = False
        reached_bottom = False

        try:

            if city_name == '绍兴府' and not self.select_shaoxing_warehouse('城市'):
                return None

            if not self.reset_warehouse_top():

                logger.warning(
                    'Unable to reset warehouse top'
                )

                return None

            # 第一页每一项都显示“当前数量/库存上限”。左右两列读取四次
            # （两列 x 两个 OCR 模型），得到当前城市真实的单项库存上限。
            from module.jiangnan.core.frame import capture_if_needed
            capture_if_needed(self.device)
            self.warehouse_capacity = self.read_warehouse_capacity()

            for page in range(max_pages):

                logger.hr(
                    f'WAREHOUSE PAGE {page + 1}'
                )

                # Scrolling has just captured and located this exact frame.
                # Reuse it before another operation can replace device.image.
                if page == 0:
                    capture_if_needed(self.device)
                elif getattr(self, '_warehouse_page_frame', None) is not self.device.image:
                    self.device.screenshot()
                if self.is_network_timeout_popup():
                    logger.warning('Network popup interrupted warehouse scan')
                    return None

                captured = getattr(self.device, 'screenshot_captured_at', None)
                current = self.read_current_page(
                    verify_names=(
                        target_resources is not None or learn_layout
                    ),
                    target_resources=target_resources,
                    observed_layout=observed_layout,
                )
                # A verification shot may show the same goods at their settled
                # coordinates. Re-anchor once now, before a costly reverse seek.
                if captured is not None and captured != self.device.screenshot_captured_at:
                    missed = {key for key, value in current.items() if value == -1}
                    if missed:
                        if self.is_network_timeout_popup() or not self.is_warehouse_page():
                            return None
                        retry = self.read_current_page(
                            verify_names=True, target_resources=missed,
                            allow_position_correction=False,
                        )
                        for key in missed:
                            if retry.get(key, -1) >= 0:
                                current[key] = retry[key]
                                logger.info(f'Warehouse verified on settled row: {key}={retry[key]}')

                self._merge_inventory(
                    inventory,
                    current,
                    capacity=self.warehouse_capacity,
                    conflicts=conflicts,
                )
                rechecked.update(conflicts)
                recovered = self._recover_clipped_warehouse_row(
                    inventory, target_resources, rechecked, observed_layout,
                )
                if recovered is None:
                    return None
                if recovered:
                    self._merge_inventory(inventory, recovered, conflicts=conflicts)

                logger.attr(
                    'WarehouseItemCount',
                    len(inventory)
                )

                # 滚动一次。
                #
                # False = 已经到底。
                scroll_result = (
                    self.scroll_warehouse_down()
                )

                # ========================================
                # 已到底
                # ========================================

                if scroll_result is False:
                    # 到达底部证明普通货物的行列已经完整遍历。容量 OCR
                    # 是库存数据的完整性检查，不能阻止独立的辅助位置表
                    # 写入；否则“货物已识别、容量偶发 OCR 失败”会表现
                    # 为辅助信息没有自动保存。
                    reached_bottom = True

                    if getattr(self, '_warehouse_page_frame', None) is not self.device.image:
                        self.device.screenshot()
                    if self.is_network_timeout_popup():
                        logger.warning('Network popup interrupted warehouse scan')
                        return None

                    # A drag may reveal the final ordinary row and report
                    # bottom in the same step.  The pre-drag page did not
                    # contain that final ordinary row, so read this frame
                    # before collecting the special groups below it.
                    final_normal = self.read_current_page(
                        verify_names=(
                            target_resources is not None or learn_layout
                        ),
                        target_resources=target_resources,
                        observed_layout=observed_layout,
                    )
                    self._merge_inventory(
                        inventory, final_normal,
                        capacity=self.warehouse_capacity,
                        conflicts=conflicts,
                    )

                    special = self.read_special_items(
                        target_resources=target_resources,
                    )

                    self._merge_inventory(
                        inventory,
                        special,
                        conflicts=conflicts,
                    )
                    self.warehouse_special_capacity = (
                        self.read_special_capacities()
                    )

                    # Shaoxing is still on the normal goods tab at this point.
                    # Recover its missing columns before switching to merchant goods.
                    if city_name is not None and not learn_layout and target_resources is None:
                        self._recheck_warehouse_missing_columns(inventory, conflicts)

                    expected_normal = [
                        name for name in WAREHOUSE_RESOURCES
                        if target_resources is None or name in target_resources
                    ]
                    expected_special = [
                        name for name in WAREHOUSE_SPECIAL_RESOURCES
                        if target_resources is None or name in target_resources
                    ]
                    missing = [
                        name for name in expected_normal + expected_special
                        if name not in inventory
                    ]
                    missing_capacity_groups = [
                        name for name in WAREHOUSE_SPECIAL_CAPACITY_SLOTS
                        if name not in self.warehouse_special_capacity
                    ]
                    if missing:
                        logger.warning(
                            f'Warehouse resources unreadable, fill -1: '
                            f'{missing}'
                        )
                        inventory.update({name: -1 for name in missing})
                    if self.warehouse_capacity is None:
                        logger.warning(
                            'Warehouse scan incomplete, capacity is missing'
                        )
                    if missing_capacity_groups:
                        logger.warning(
                            f'Warehouse scan incomplete, missing shared '
                            f'capacities: {missing_capacity_groups}'
                        )
                    complete = not (
                        self.warehouse_capacity is None
                        or missing_capacity_groups
                    )

                    if learn_layout and reached_bottom:
                        # 特产固定在普通货物之后。旧表可能还没有新增的
                        # 普通货物行，不能复制旧特产行号造成格位重叠。
                        for column, resources in enumerate((
                            WAREHOUSE_SPECIAL_RESOURCES[4:],
                            WAREHOUSE_SPECIAL_RESOURCES[:4],
                        )):
                            for offset, resource in enumerate(resources):
                                observed_layout[resource] = (
                                    len(WAREHOUSE_RESOURCE_ROWS) + offset,
                                    column,
                                )
                        # 只有完整遍历得到的全部固定货物才允许替换，
                        # 避免中途退出时用半张页面覆盖已有布局。
                        expected_layout = set(
                            WAREHOUSE_RESOURCES + WAREHOUSE_SPECIAL_RESOURCES
                        )
                        if (expected_layout.issubset(observed_layout)
                                and len(set(observed_layout.values())) == len(observed_layout)):
                            self.resource_layout.replace_layout(
                                PAGE_WAREHOUSE, observed_layout
                            )
                            self.warehouse_layout_saved = True
                        else:
                            logger.warning(
                                'Warehouse auxiliary layout not replaced: '
                                f'complete rows={len(observed_layout)}/'
                                f'{len(expected_layout)}'
                            )

                    break


                # ========================================
                # 滚动定位失败
                #
                # 宁可停止，也不能把资源数量
                # 记到错误的资源名下面。
                # ========================================

                if scroll_result is None:

                    logger.warning(
                        'Warehouse position tracking lost, '
                        'stop inventory scan'
                    )

                    complete = False

                    break

            if not reached_bottom:

                logger.warning(
                    'Warehouse scan stopped before bottom '
                    '(page limit or position tracking lost)'
                )

            if complete and city_name == '绍兴府':
                merchant_targets = (
                    set(SHAOXING_MERCHANT_RESOURCES)
                    if target_resources is None else
                    set(target_resources) & set(SHAOXING_MERCHANT_RESOURCES)
                )
                if merchant_targets:
                    merchant = self.scan_shaoxing_merchant(
                        target_resources=merchant_targets,
                        seek_targets=False,
                    )
                    if merchant is None:
                        complete = False
                    else:
                        inventory.update(merchant)
                    if self.merchant_capacity:
                        self.warehouse_special_capacity['绍兴商行'] = (
                            self.merchant_capacity
                        )

        finally:

            if return_main:

                logger.hr(
                    'WAREHOUSE RETURN MAIN'
                )

                result = self.ui_goto_main()

                logger.attr(
                    'WarehouseReturnMain',
                    result
                )

        if not complete:

            return None

        self.warehouse_inventory = inventory

        logger.hr(
            'WAREHOUSE INVENTORY RESULT'
        )

        # ============================================================
        # 按仓库固定顺序输出普通资源
        # ============================================================

        logger.info(
            '========== NORMAL RESOURCES =========='
        )

        for row_index, (left, right) in enumerate(
            WAREHOUSE_RESOURCE_ROWS,
            start=1
        ):

            left_value = (
                inventory.get(left, 'MISSING')
                if left is not None
                else '-'
            )

            right_value = (
                inventory.get(right, 'MISSING')
                if right is not None
                else '-'
            )

            logger.info(
                f'{row_index:02d}  '
                f'{left or "-":<8} {left_value!s:<8} | '
                f'{right or "-":<8} {right_value}'
            )


        # ============================================================
        # 输出特殊资源
        # ============================================================

        logger.info(
            '========== SPECIAL RESOURCES =========='
        )

        for name in WAREHOUSE_SPECIAL_RESOURCES:

            value = inventory.get(
                name,
                'MISSING'
            )

            logger.info(
                f'{name}: {value}'
            )


        logger.attr(
            'WarehouseTotalItems',
            len(inventory)
        )

        return inventory

    def scan_inventory_by_city(
        self,
        cities=None,
        output_file='jiangnan_warehouse_inventory_by_city.json',
        max_pages=30,
        max_attempts=2,
        target_resources_by_city=None,
        on_city_scanned=None,
    ):
        """
        逐个城市切换并导出仓库库存。

        Returns:
            dict[str, dict[str, int] | None]
        """

        logger.hr(
            'JIANGNAN WAREHOUSE SCAN BY CITY',
            level=0
        )

        if cities is None:
            cities = list(KNOWN_CITIES)

        output_path = Path(output_file)
        if not output_path.is_absolute():
            output_path = Path.cwd() / output_path

        def save_partial_results():
            """每扫完一城就落盘，长时间全量扫描中途也不会丢数据。"""
            try:
                output_path.parent.mkdir(parents=True, exist_ok=True)
                with output_path.open('w', encoding='utf-8') as f:
                    json.dump(results, f, ensure_ascii=False, indent=2)
                logger.info(
                    f'Warehouse inventory export saved: {output_path}'
                )
            except Exception as e:
                logger.warning(
                    f'Unable to save warehouse inventory export: {e}'
                )

        results = {}
        capacities = {}
        special_capacities = {}
        expected_by_city = {}

        city_helper = JiangnanCity(
            config=self.config,
            device=self.device,
            task=getattr(self, 'task', None)
        )

        target_resources_by_city = target_resources_by_city or {}

        # 第一阶段：每座城市只进行一次正常扫描。不要在城市之间穿插
        # OCR 重试，否则一次全量任务看起来会把同一座城市连续扫多遍，
        # 也无法在补扫前得到完整的 -1 汇总。
        for city_name in cities:
            logger.hr(
                f'WAREHOUSE CITY: {city_name}'
            )

            requested = target_resources_by_city.get(city_name)
            requested = set(requested) if requested is not None else None
            logger.info(
                f'Warehouse city full scan: {city_name}, '
                f'targets={"all" if requested is None else sorted(requested)}'
            )
            scanned = None
            if city_helper.switch_city(city_name):
                scanned = self.scan_inventory(
                    max_pages=max_pages,
                    return_main=True,
                    target_resources=requested,
                    city_name=city_name,
                )
            else:
                logger.warning(f'Unable to switch city: {city_name}')

            # 记录本城应识别的货物集合，供唯一一次补扫复用。整城导航
            # 失败用 None 表示；只有已经进入仓库但个别货物读不到时，
            # 才允许对应货物保留 -1。
            expected = (
                set(requested)
                if requested is not None
                else set(WAREHOUSE_RESOURCES + WAREHOUSE_SPECIAL_RESOURCES)
                | (set(SHAOXING_MERCHANT_RESOURCES)
                   if city_name == '绍兴府' else set())
            )
            expected_by_city[city_name] = expected
            if scanned is None:
                # 切城或进仓库失败不是一整仓货物都“无法识别”。保留明确
                # 的失败状态供补扫使用，但绝不能用 65 个 -1 覆盖 GUI
                # 中该城市上一次成功扫描的库存。
                results[city_name] = None
                capacities[city_name] = None
                special_capacities[city_name] = {}
                logger.warning(
                    f'Warehouse scan failed in city: {city_name}'
                )
                save_partial_results()
                continue

            inventory = dict(scanned or {})
            for name in expected:
                inventory.setdefault(name, -1)
            results[city_name] = inventory
            capacities[city_name] = (
                self.warehouse_capacity if scanned is not None else None
            )
            special_capacities[city_name] = (
                dict(self.warehouse_special_capacity)
                if scanned is not None else {}
            )

            unknown = sorted(
                name for name, value in inventory.items()
                if int(value) < 0
            )
            if unknown:
                if max_attempts > 1:
                    logger.warning(
                        f'Warehouse unreadable resources queued for one '
                        f'supplemental scan in {city_name}: {unknown}'
                    )
                else:
                    logger.info(
                        f'Warehouse unreadable resources pending retry in {city_name}: {unknown}'
                    )

            save_partial_results()
            if on_city_scanned is not None:
                try:
                    on_city_scanned(
                        city_name,
                        inventory,
                        capacities[city_name],
                        special_capacities[city_name],
                    )
                except Exception as e:
                    logger.exception(
                        f'Unable to persist warehouse city result: '
                        f'{city_name}, {e}'
                    )

        # 第二阶段：完整城市轮次结束后，只访问仍含 -1 的城市，并且只
        # 请求这些 -1 项。无论结果如何都不再进行第三轮。
        if max_attempts > 1:
            retry_cities = [
                city_name for city_name in cities
                if results.get(city_name) is None
                or any(
                    int(value) < 0
                    for value in results.get(city_name, {}).values()
                )
            ]
            logger.hr('WAREHOUSE SUPPLEMENTAL UNKNOWN SCAN')
            logger.attr('WarehouseSupplementalCities', retry_cities)
            for city_name in retry_cities:
                if results.get(city_name) is None:
                    unknown = set(expected_by_city.get(city_name, ()))
                else:
                    unknown = {
                        name for name, value in results[city_name].items()
                        if int(value) < 0
                    }
                if not unknown:
                    continue
                logger.info(
                    f'Warehouse supplemental scan: {city_name}, '
                    f'targets={sorted(unknown)}'
                )
                if not city_helper.switch_city(city_name):
                    logger.warning(
                        f'Unable to switch city for supplemental scan: '
                        f'{city_name}'
                    )
                    continue
                scanned = self.scan_inventory(
                    max_pages=max_pages,
                    return_main=True,
                    target_resources=unknown,
                    city_name=city_name,
                )
                if scanned is not None:
                    if results.get(city_name) is None:
                        results[city_name] = {
                            name: -1 for name in expected_by_city.get(
                                city_name,
                                (),
                            )
                        }
                    for name, value in scanned.items():
                        if name in unknown and int(value) >= 0:
                            results[city_name][name] = int(value)
                    if self.warehouse_capacity is not None:
                        capacities[city_name] = self.warehouse_capacity
                    if self.warehouse_special_capacity:
                        special_capacities[city_name] = dict(
                            self.warehouse_special_capacity
                        )
                remaining = (
                    sorted(expected_by_city.get(city_name, ()))
                    if results.get(city_name) is None
                    else sorted(
                        name for name, value in results[city_name].items()
                        if int(value) < 0
                    )
                )
                logger.attr(
                    f'WarehouseUnknownAfterSupplement_{city_name}',
                    remaining,
                )
                save_partial_results()
                if on_city_scanned is not None and results.get(city_name) is not None:
                    try:
                        on_city_scanned(
                            city_name,
                            results[city_name],
                            capacities[city_name],
                            special_capacities[city_name],
                        )
                    except Exception as e:
                        logger.exception(
                            f'Unable to persist supplemental warehouse '
                            f'result: {city_name}, {e}'
                        )

        self.warehouse_capacity_by_city = capacities
        self.warehouse_special_capacity_by_city = special_capacities
        logger.attr('WarehouseCapacityByCity', capacities)
        logger.attr('WarehouseSpecialCapacityByCity', special_capacities)

        return results
