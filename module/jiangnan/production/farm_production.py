import json
import re
import time
from datetime import datetime, timedelta
from module.jiangnan.production.production_state import (
    cached_production_group, production_record_pending, production_next_run,
    production_city_group, production_settings_group, production_should_yield_to_dock,
)
from pathlib import Path

import cv2
from filelock import FileLock

from module.base.button import Button
from module.jiangnan.core.city_metadata import CITY_KEY_TO_NAME, CITY_NAME_TO_KEY
from module.jiangnan.assets import (
    ALLOCATION_ASSIGNEE_CHECK,
    ALLOCATION_DIRECT_START_BUTTON,
    FARM_IDLE_CHECK,
    FARM_WORKING_CHECK,
    PRODUCTION_WORKING_CHECK,
    PRODUCTION_RESIDENT_DETAIL_CHECK,
)
from module.jiangnan.production.harvest import JiangnanHarvest
from module.jiangnan.logistics.inventory_state import JiangnanInventoryState
from module.logger import logger
from module.jiangnan.recognition.ocr import Ocr
from module.jiangnan.recognition.ocr import RegionOcr as FarmTextOcr
from module.jiangnan.residents.resident_selection import unarranged_assignee_cards
from module.jiangnan.storage.state_store import write_json


class JiangnanFarmProduction(JiangnanHarvest):
    """逐城扫描农田，并按用户配置的挡位优先级开启生产。"""

    TASK = 'JiangnanFarmProduction'
    STATE_FILE = Path('jiangnan_farm_state.json')
    RESOURCE = '蔬菜'
    RETRY = timedelta(minutes=10)
    NO_FARM_RETRY = timedelta(hours=24)
    DEFAULT_TIME = datetime(2020, 1, 1)

    # 常规负责人页第一格是“直接开始”，第一名人物在第二格；
    # 人物紧缺时“直接开始”会消失，第一格会变成人物卡。
    # Keep every randomized click inside the portrait. The previous bottom
    # y=248 overlapped the red 详情 strip and opened the resident profile.
    SPECIAL_TASK_ASSIGNEE = (735, 105, 810, 180)

    # Only click the option title. The former full-quadrant hit boxes reached
    # the ingredient row (y≈270/480), where a click opens a material tooltip
    # instead of the assignee page. This applies to every production panel.
    LEVEL_BUTTONS = {
        1: (455, 120, 585, 165),
        2: (835, 120, 965, 165),
        3: (455, 335, 585, 380),
        4: (835, 335, 965, 380),
    }
    LEVEL_AMOUNT = {1: 14, 2: 150, 3: 225, 4: 300}
    LEVEL_DURATION = {
        1: timedelta(minutes=3),
        2: timedelta(minutes=30),
        3: timedelta(hours=1),
        4: timedelta(hours=1, minutes=30),
    }
    # 配置值使用稳定的英文键，中文只交给 i18n 显示。
    # 挡位编号与游戏面板位置对应：少许=1、一些=2、许多=3、丰厚=4。
    OPTION_LEVEL = {
        'little': 1,
        'some': 2,
        'many': 3,
        'rich': 4,
    }
    OPTION_NAME = {
        'little': '少许蔬菜',
        'some': '一些蔬菜',
        'many': '许多蔬菜',
        'rich': '丰厚蔬菜',
    }
    DEFAULT_PRIORITY = ('some', 'little', 'many', 'rich')
    LEVEL_CN = {1: '一', 2: '二', 3: '三', 4: '四', 5: '五'}

    FARM_WORKING_TIME_AREA = (445, 205, 710, 255)
    FARM_NAVIGATION_AREA = (930, 150, 1200, 470)

    def __init__(self, config, device=None, task=None, path=None):
        super().__init__(config=config, device=device, task=task)
        self.path = Path(path) if path else self.STATE_FILE
        self.data = self._load_state()
        self.working_time_ocr = FarmTextOcr(
            self.FARM_WORKING_TIME_AREA, 'FARM_WORKING_TIME_OCR'
        )
        self.speed_title_ocr = FarmTextOcr(
            (405, 125, 900, 195), 'PRODUCTION_SPEED_TITLE_OCR'
        )
        self.last_insufficient_inventory = None
        self.last_priority_empty = False
        self.last_no_workers = False
        self._last_farm_target = None
        self._last_farm_map_frame = None

    def _load_state(self):
        try:
            with self.path.open('r', encoding='utf-8') as stream:
                data = json.load(stream)
            if isinstance(data, dict):
                data.setdefault('cities', {})
                return data
        except FileNotFoundError:
            pass
        except Exception as exc:
            logger.warning(f'Unable to read Jiangnan farm state: {exc}')
        return {'version': 1, 'cities': {}}

    def save(self):
        try:
            write_json(self.path, self.data, keep_temporary=True, windows_attempts=6)
        except PermissionError as exc:
            logger.error(f'Unable to save production state at {self.path}: {exc}')
            raise

    def _save_production_progress(self, city, buildings, facility=None):
        """Checkpoint only the inspected group, preserving other runners' updates."""
        with FileLock(str(self.path) + '.lock', timeout=10):
            latest = self._load_state()
            city_data = latest.setdefault('cities', {}).setdefault(city, {})
            if facility is None:
                city_data['buildings'] = buildings
            else:
                group = city_data.setdefault('facilities', {}).setdefault(facility, {})
                group.update(unavailable=False, buildings=buildings)
            self.data = latest
            self.save()

    @staticmethod
    def _parse_time(value):
        if isinstance(value, datetime):
            return value
        try:
            return datetime.fromisoformat(str(value))
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _time_text(value):
        return value.replace(microsecond=0).isoformat(sep=' ')

    @staticmethod
    def _ocr_text(reader, image):
        raw = reader.ocr(image)
        if isinstance(raw, list):
            raw = raw[0] if raw else ''
        return re.sub(r'\s+', '', str(raw))

    @classmethod
    def parse_duration(cls, text):
        text = re.sub(r'\s+', '', str(text)).translate(str.maketrans({
            'i': '1', 'I': '1', 'l': '1', '|': '1', '!': '1',
            'O': '0', 'o': '0',
        }))
        # 描边文字会在数字和单位之间夹入 t/` 等噪声，
        # 例如“26t秒”。允许最多两个非数字噪声，仍然保留到秒。
        hour = re.search(r'(\d+)\D{0,2}(?:小时|时)', text)
        minute = re.search(r'(\d+)\D{0,2}(?:分钟|分)', text)
        second = re.search(r'(\d+)\D{0,2}秒', text)
        if not any((hour, minute, second)):
            return None
        return timedelta(
            hours=int(hour.group(1)) if hour else 0,
            minutes=int(minute.group(1)) if minute else 0,
            seconds=int(second.group(1)) if second else 0,
        )

    @staticmethod
    def parse_search_result(text):
        text = re.sub(r'\s+', '', str(text))
        matched = re.search(
            r'([12345一二三四五])级农田(?:\D*(\d+)\D*)?$',
            text,
        )
        if not matched:
            return None, None
        levels = {'一': 1, '二': 2, '三': 3, '四': 4, '五': 5}
        level = levels.get(matched.group(1), matched.group(1))
        return int(level), int(matched.group(2) or 1)

    def _farm_key(self, city_key, field):
        return f'{self.TASK}.farm_{city_key}.{field}'

    def _farm_label(self, level, index, total):
        level_text = self.LEVEL_CN.get(level, str(level))
        return f'{level_text}级农田{index}/{total}'

    def _reference(self, city, level, index):
        return f'farm:{city}:{level}:{index}'

    @classmethod
    def _is_standard_farm_result(cls, result_name):
        """只接受“X级农田(数量)”，明确排除“改良农田”。"""
        if '改良农田' in str(result_name):
            return False
        level, total = cls.parse_search_result(result_name)
        return level is not None and total is not None and total > 0

    def _disable_city_without_farm(self, city, search_result=''):
        city_key = CITY_NAME_TO_KEY.get(city)
        logger.warning(
            f'No standard farm in {city}; disable farm production, '
            f'search_result={search_result or "<empty>"}'
        )
        self.data.setdefault('cities', {})[city] = {
            'buildings': {},
            'unavailable': True,
            'search_result': str(search_result),
            'updated_at': self._time_text(datetime.now()),
        }
        self.save()
        if city_key is not None:
            self.disable_city_building_feature(
                task=self.TASK,
                group_prefix='farm',
                city_key=city_key,
                city=city,
                building_name='普通农田',
                status_field='Status',
                status_text='无普通农田，已自动关闭',
                next_run_field='NextRun',
                next_run_value=self.DEFAULT_TIME,
            )

    def _find_navigation_buttons(self):
        from module.jiangnan.recognition.production_controls import selector_buttons
        return [Button(area=(), color=(), button=(x+8, y+5, right-8, bottom-5),
                       name='FARM_NAVIGATION_DYNAMIC')
                for x, y, right, bottom in selector_buttons(self.device.image, self.FARM_NAVIGATION_AREA)]

    @staticmethod
    def _farm_navigation_pair(buttons):
        """Require one aligned previous/next pair."""
        buttons = sorted(buttons, key=lambda item: item.button[1])
        pairs = []
        for position, upper_button in enumerate(buttons):
            upper = upper_button.button
            for lower_button in buttons[position + 1:]:
                lower = lower_button.button
                if (abs(upper[0] - lower[0]) <= 6
                        and abs(upper[2] - lower[2]) <= 6
                        and abs((upper[3] - upper[1]) - (lower[3] - lower[1])) <= 6
                        and 45 <= lower[1] - upper[1] <= 90
                        and 8 <= lower[1] - upper[3] <= 40):
                    pairs.append((upper_button, lower_button))
        return pairs[0] if len(pairs) == 1 else ()

    def _farm_navigation_index(self, buttons):
        """Read the live ordinal twice, above the matched previous/next pair."""
        buttons = self._farm_navigation_pair(buttons)
        if not buttons:
            return None
        left = min(button.button[0] for button in buttons)
        right = max(button.button[2] for button in buttons)
        top = min(button.button[1] for button in buttons)
        area = (max(0, left - 12), max(0, top - 49), min(1280, right + 12), top - 4)
        x1, y1, x2, y2 = area
        original = self.device.image[y1:y2, x1:x2]
        if not original.size:
            return None
        enlarged = cv2.resize(original, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
        values = Ocr([area, area], name='FARM_INSTANCE_INDEX').ocr(
            [original, enlarged], direct_ocr=True)
        parsed = []
        for text in values:
            match = re.fullmatch(r'\s*(\d{1,3})\s*[/／]\s*(\d{1,3})\s*', str(text))
            if match:
                index, total = map(int, match.groups())
                if 1 <= index <= total:
                    parsed.append((index, total))
        return parsed[0] if len(parsed) == 2 and parsed[0] == parsed[1] else None

    def _next_farm(self, *, direction=1, expected_start=None):
        from module.jiangnan.core.frame import capture_if_needed
        if expected_start is None:
            self.device.screenshot()
        else:
            capture_if_needed(self.device)
            if self.is_network_timeout_popup():
                return False
        buttons = self._farm_navigation_pair(self._find_navigation_buttons())
        if not buttons:
            logger.warning('Farm next button was not recognized')
            return False
        before = self._farm_navigation_index(buttons)
        if before is None:
            self.save_abnormal_screenshot('farm_instance_index_unreadable')
            return False
        if expected_start is not None and before != expected_start:
            return False
        found = buttons[-1 if direction == 1 else 0]
        target = Button(
            area=(), color=(), button=found.button,
            name='FARM_NEXT_DYNAMIC' if direction == 1 else 'FARM_PREV_DYNAMIC',
        )
        self.device.click(target)
        expected = ((before[0] - 1 + direction) % before[1] + 1, before[1])

        def read_index(delay):
            self.device.sleep(delay)
            self.device.screenshot()
            return self._farm_navigation_index(self._find_navigation_buttons())

        # Accept early only on two fresh, matching ordinals. Slow transitions
        # still get the original 0.8 s observation without another click.
        after = read_index(.35)
        if after == expected and after != before:
            after = read_index(.20)
            if after != expected:
                after = read_index(.25)
        else:
            after = read_index(.45)
        if after == expected and after != before:
            # Retire only verified navigation progress. A nonresponsive
            # button keeps its click history and cannot evade the guard.
            self.device.click_record_remove(target.name)
            # The counter can finish before the map and its glyphs fade in.
            self._pending_foundation_index = after
            logger.info(f'Farm instance switch confirmed: {before} -> {after}')
            return True
        logger.warning(f'Farm instance switch not confirmed: {before} -> {after}')
        self.save_abnormal_screenshot('farm_instance_switch_unconfirmed')
        return False

    def _close_panel(self):
        self.device.press_back()
        deadline = time.time() + 8
        while time.time() < deadline:
            self.device.sleep(0.3)
            self.device.screenshot()
            if self.is_in_main():
                return True
        return False

    def _refresh_live_inventory_from_production_panel(
        self, city, inventory_state, resources, required_resources=None,
        timeout=8,
    ):
        """Refresh authoritative stock via the warehouse button on a production panel."""
        from module.jiangnan.core.resource import WAREHOUSE_SPECIAL_RESOURCES
        from module.jiangnan.core.resource import SHAOXING_MERCHANT_RESOURCES
        from module.jiangnan.logistics.warehouse import JiangnanWarehouse

        resources = tuple(dict.fromkeys(
            inventory_state.normalize_resource(resource)
            for resource in resources if resource
        ))
        self._last_production_warehouse_readings = {}
        self._production_stock_fallback = set()
        if not resources:
            return True
        required = tuple(dict.fromkeys(
            inventory_state.normalize_resource(resource)
            for resource in (
                required_resources if required_resources is not None
                else resources
            )
            if resource
        ))
        merchant_targets = (
            set(resources) & set(SHAOXING_MERCHANT_RESOURCES)
            if city == '绍兴府' else set()
        )
        merchant_only = bool(required) and set(required) <= merchant_targets
        if merchant_only:
            resources = tuple(resource for resource in resources if resource in merchant_targets)

        warehouse = JiangnanWarehouse(self.config, device=self.device)
        warehouse._warehouse_baseline = inventory_state.load_inventories((city,)).get(city, {})
        warehouse._production_requested = set(resources).union(required)
        previous_merchant_capacity = None
        if merchant_only:
            previous_merchant_capacity = inventory_state.special_capacities().get(city, {}).get('绍兴商行')
            warehouse.merchant_capacity = previous_merchant_capacity
            warehouse.warehouse_capacity = previous_merchant_capacity
        elif hasattr(inventory_state, 'capacities'):
            warehouse.warehouse_capacity = inventory_state.capacities().get(city)
        self.device.screenshot()
        button = warehouse.find_build_warehouse_button(similarity=0.62)
        if button is None:
            logger.warning(
                f'Production warehouse button not recognized: {city}, '
                f'targets={resources}'
            )
            return False

        logger.info(
            f'Refresh production inventory from live warehouse: '
            f'{city}, targets={resources}'
        )
        self.device.click(button)
        from module.jiangnan.core.frame import FrameMotion, transition_delays
        opened = False
        motion = FrameMotion()
        delays = transition_delays(.25, self.device)
        deadline = time.time() + timeout
        candidate = False
        while time.time() < deadline:
            self.device.sleep(.10 if candidate else next(delays))
            self.device.screenshot()
            candidate = warehouse.is_warehouse_page()
            if motion.settled(self.device.image, candidate):
                opened = True
                break
        if not opened:
            logger.warning('Production warehouse did not open')
            return False

        readings = {}
        restored = False
        scan_success = False
        try:
            capacity = None
            if not merchant_only:
                if city == '绍兴府':
                    if not warehouse.select_shaoxing_warehouse('城市'):
                        return False
                # This entry opens the warehouse around goods related to the current
                # production panel. Read the actual visible rows; do not reset top.
                readings.update(warehouse.read_current_page(
                    verify_names=True,
                    target_resources=None,
                ))

                warehouse.check_production_positions(readings, required)

                # The panel shortcut opens near the current item. Use the
                # warehouse's row tracker only for requested products that
                # could not be read on the first page.
                missing_required = (
                    set(required) - set(WAREHOUSE_SPECIAL_RESOURCES)
                    - set(SHAOXING_MERCHANT_RESOURCES)
                ) - {
                    resource for resource, value in readings.items()
                    if value is not None and int(value) >= 0
                }
                if missing_required:
                    current = warehouse.find_warehouse_targets(missing_required)
                    if current is None:
                        return False
                    readings.update(current)
                    logger.attr(
                        'ProductionWarehouseTargetScan',
                        f'missing={sorted(missing_required - current.keys())}',
                    )

                capacity = (warehouse.read_visible_warehouse_capacity()
                            or warehouse.warehouse_capacity)
                required_special = set(required) & set(WAREHOUSE_SPECIAL_RESOURCES)
                if required_special:
                    readings.update(warehouse.find_warehouse_special_targets(required_special))

            if merchant_targets:
                merchant = warehouse.scan_shaoxing_merchant(
                    target_resources=merchant_targets,
                    prefer_current=merchant_only,
                )
                if merchant is not None:
                    readings.update(merchant)
                if warehouse.merchant_capacity and (
                    warehouse.merchant_capacity != previous_merchant_capacity
                ):
                    groups = inventory_state.data.setdefault(
                        'special_capacities', {}
                    ).setdefault(city, {})
                    groups['绍兴商行'] = int(warehouse.merchant_capacity)
                    inventory_state.save()

            valid = {
                inventory_state.normalize_resource(resource): int(value)
                for resource, value in readings.items()
                if value is not None and int(value) >= 0
            }
            # Do not use incidental observations to clear unsettled costs.
            pending = getattr(inventory_state, 'data', {}).get('production_inputs', {}).get(city, {})
            reserved = getattr(inventory_state, '_production_cost_reservations', {}).get(city, {})
            valid = {name: count for name, count in valid.items()
                     if name in warehouse._production_requested or (name not in pending and name not in reserved)}
            self._last_production_warehouse_readings = dict(valid)
            if valid:
                inventory_state.reconcile_live_inventory(
                    city,
                    valid,
                    reason='production panel live warehouse scan (all visible resources)',
                    update=False,
                )

            if capacity is not None and capacity > 0:
                self.config.modified[
                    inventory_state._capacity_key(city)
                ] = int(capacity)

            if valid or capacity:
                self.config.update()

            missing = [resource for resource in resources if resource not in valid]
            missing_required = [
                resource for resource in required if resource not in valid
            ]
            logger.attr(
                'ProductionWarehouseRefresh',
                f'city={city}, read={valid}, missing={missing}, '
                f'required_missing={missing_required}, capacity={capacity}',
            )
            scan_success = not missing_required
            # Only a scheduled warehouse scan records missing stock readings.
        finally:
            self.device.press_back()
            deadline = time.time() + timeout
            while time.time() < deadline:
                self.device.sleep(0.25)
                self.device.screenshot()
                if warehouse.is_warehouse_page():
                    continue
                state, _ = self._panel_state()
                if state is not None:
                    restored = True
                    break
            if not restored:
                logger.warning(
                    'Production panel was not restored after warehouse refresh'
                )
        # Only an OCR miss on a safely restored idle panel can use prior stock.
        # Keep the return value reserved for actual scans (harvest accounting).
        if restored and state == 'idle' and missing_required:
            stock = inventory_state.load_inventories((city,))[city]
            if all(stock.get(name, -1) >= 0 for name in missing_required):
                self._production_stock_fallback = set(missing_required)
                logger.warning(f'Production using previous stock pending retry: {city} {missing_required}')
        return scan_success and restored

    @staticmethod
    def _upgrade_portrait_frames(image):
        from module.jiangnan.recognition.production_controls import side_portraits
        return side_portraits(image)

    def _speed_popup_role(self):
        """Return working/upgrading only when the popup provides evidence."""
        if not self.appear(
            # With no video option, the two-button layout shifts the
            # same “立即完成” button 88 pixels right.
            PRODUCTION_WORKING_CHECK, offset=(96, 5), similarity=0.80
        ):
            return None
        if not self._upgrade_portrait_frames(self.device.image):
            return 'working'
        # Real production speedups can show three or four worker portraits.
        # Portrait count alone misclassified a 瓷窑加速 popup as upgrading.
        title = re.sub(r'\s+', '', self._ocr_text(
            self.speed_title_ocr, self.device.image
        ))
        logger.attr('ProductionSpeedTitle', title)
        if '升级' in title:
            return 'upgrading'
        if '加速' in title:
            return 'working'
        return 'unknown'

    def _panel_state(self):
        speed_role = self._speed_popup_role()
        if speed_role == 'unknown':
            return None, None
        if speed_role == 'upgrading':
            time_text = self._ocr_text(self.working_time_ocr, self.device.image)
            duration = self.parse_duration(time_text)
            logger.attr('FarmUpgradeTimeText', time_text)
            if duration is not None and duration > timedelta(0):
                return 'upgrading', duration
            return None, None
        if speed_role == 'working' or self.appear(
            FARM_WORKING_CHECK, offset=(4, 4), similarity=0.82
        ):
            time_text = self._ocr_text(self.working_time_ocr, self.device.image)
            duration = self.parse_duration(time_text)
            logger.attr('FarmWorkingTimeText', time_text)
            return 'working', duration
        if self.appear(FARM_IDLE_CHECK, offset=(4, 4), similarity=0.82):
            return 'idle', None
        return None, None

    def _recent_drum_start(self, label, old, now, observed_finish):
        """Correlate a new work cycle with a confirmed local drum strike."""
        city_key = CITY_NAME_TO_KEY.get(label.split(' ', 1)[0])
        if not city_key or not observed_finish or observed_finish <= now:
            return None
        record = self.config.cross_get(
            keys=f'JiangnanChaomuDrum.chaomu_drum_{city_key}', default={})
        if (not isinstance(record, dict) or record.get('Pending')
                or not str(record.get('Status', '')).startswith('敲鼓完成')):
            return None
        strike = self._parse_time(record.get('LastAttempt'))
        previous = self._parse_time(old.get('updated_at'))
        finish = self._parse_time(old.get('finish_at'))
        if (strike and previous and previous < strike <= now
                and now - strike <= timedelta(hours=2)
                and (old.get('state') != 'working' or (finish and finish <= strike))):
            return strike

    def _confirm_live_production_state(self, old, state, duration, label):
        """台账状态或完成时间与面板不符时，再读一次当前面板。"""
        self._last_production_record_drift = False
        if state not in ('idle', 'working', 'upgrading', 'overflow'):
            return state, duration
        old_state = str((old or {}).get('state') or '')
        expected = (
            old_state if old_state in ('working', 'upgrading', 'overflow')
            else 'idle' if old_state in (
                'idle', 'threshold', 'no_workers', 'no_priority'
            ) else None
        )
        now = datetime.now().replace(microsecond=0)
        old_finish = self._parse_time((old or {}).get('finish_at'))
        observed_finish = (
            now + duration if state in ('working', 'upgrading')
            and duration is not None else None
        )
        changed = expected is not None and expected != state
        drifted = (
            expected == state and old_finish is not None
            and observed_finish is not None
            and abs((observed_finish - old_finish).total_seconds()) > 120
        )
        if not changed and not drifted:
            return state, duration
        completed = (
            expected in ('working', 'upgrading') and state == 'idle'
            and old_finish is not None and old_finish <= now
        )
        strike = None
        if (state == 'working' and expected in ('idle', 'working')
                and hasattr(self, '_recent_drum_start')):
            strike = self._recent_drum_start(label, old, now, observed_finish)
        log_state = logger.info if completed or strike else logger.warning
        log_state(
            f'Production record differs from live panel: {label}, '
            f'recorded={old_state}, finish={old_finish}, '
            f'live={state}, remaining={duration}; verify again'
        )
        if not completed and not strike:
            self.save_abnormal_screenshot('production_state_mismatch')
        self.device.sleep(0.3)
        self.device.screenshot()
        if state == 'overflow':
            # The initial action belongs to the previous screenshot. A banner
            # alone confirms overflow but must also invalidate that old action.
            self._last_production_force_button = self.find_warehouse_full()
            confirmed = (
                self._last_production_force_button is not None
                or getattr(self, '_warehouse_full_banner_visible', False)
            )
            checked_state, checked_duration = (
                ('overflow', None) if confirmed else (None, None)
            )
        else:
            checked_state, checked_duration = self._panel_state()
        durations_agree = (
            state not in ('working', 'upgrading') or (
                duration is not None and checked_duration is not None
                and abs((duration - checked_duration).total_seconds()) <= 90
            )
        )
        if checked_state != state or not durations_agree:
            if strike:
                self.save_abnormal_screenshot('production_state_mismatch')
            logger.warning(
                f'Production panel reads disagree: {label}; retry soon'
            )
            self._close_panel()
            return None, None
        if strike:
            logger.info(f'{label} 朝暮鼓后发现新生产周期，敲鼓时间={strike}，按实测倒计时更新')
        logger.info(
            f'Production state correction confirmed: {label}, '
            f'{old_state} -> {checked_state}, remaining={checked_duration}'
        )
        self._last_production_record_drift = drifted
        return checked_state, checked_duration

    def _open_current_farm(self, timeout=8, farm_button=None):
        self._last_production_force_button = None
        self._harvest_complete_reference = None
        self.device.screenshot()
        navigation_buttons = self._find_navigation_buttons() if farm_button is None else ()
        if farm_button is None and len(navigation_buttons) < 2:
            # 只有一座农田或“完成”旗遮住导航时，当前搜索结果仍可能
            # 已经居中；继续以农田本体确认，避免放弃读取倒计时。
            logger.warning(
                'Farm navigation panel is missing; '
                'continue with centered-farm detection'
            )
        from module.jiangnan.recognition.foundation_trial import resolve, refresh
        if farm_button is None:
            farm_button = resolve(self, logger)
        elif getattr(farm_button, 'name', '') == 'FOUNDATION_PARCEL_DYNAMIC':
            farm_button = refresh(self.device.image, farm_button)
        if farm_button is None:
            self._production_failure = '地基定位未确认'
            return None, None
        selected_frame = self.device.image.copy()
        self._last_farm_target = farm_button
        self._last_farm_map_frame = selected_frame
        self._click_searched_building(farm_button, navigation_buttons)
        deadline = time.time() + timeout
        clicked_at = time.time()
        retried = False
        while time.time() < deadline:
            self.device.sleep(0.25)
            self.device.screenshot()
            self._last_production_force_button = self.find_warehouse_full()
            if self._last_production_force_button is not None:
                return 'overflow', None
            state, duration = self._panel_state()
            if state is not None:
                return state, duration
            # 如果第一次点到的是“完成”旗帜，库存未满时
            # 会直接收获并留在主界面。确认仍在农田导航状态后
            # 再点一次居中建筑，打开空闲生产面板。
            if (
                not retried
                and time.time() - clicked_at >= 1.5
                and self.is_in_main()
            ):
                retried = True
                if not self._map_view_unchanged(selected_frame, self.device.image):
                    return None, None
                retry_button = refresh(self.device.image, farm_button)
                if retry_button is None:
                    return None, None
                self.device.click(retry_button)
        logger.warning('Farm panel state was not recognized')
        self.save_abnormal_screenshot('farm_panel_unknown')
        return None, None

    def _use_special_task(self, city):
        city_key = CITY_NAME_TO_KEY.get(city)
        if city_key is None:
            return False
        group = production_city_group(self.TASK, city_key)
        return bool(self._facility_setting(
            'UseSpecialTask', f'{self.TASK}.{group}.UseSpecialTask', True,
        ))

    def _facility_setting(self, field, legacy_key, default):
        group = production_settings_group(self.TASK)
        value = self.config.cross_get(keys=f'{self.TASK}.{group}.{field}', default=None)
        if value is not None:
            return value
        return self.config.cross_get(keys=legacy_key, default=default)

    def _read_resource_shortage(self, expected_resources=None):
        """Return live inventory shown by a resource-shortage popup."""
        return None

    def _dismiss_resource_shortage(self):
        """Close the shortage popup without ever clicking paid replenish."""
        self.device.press_back()
        deadline = time.time() + 5
        while time.time() < deadline:
            self.device.sleep(0.25)
            self.device.screenshot()
            state, _ = self._panel_state()
            if state == 'idle' or self.is_in_main():
                return True
        logger.warning('Resource-shortage popup did not close cleanly')
        return False

    def _is_no_workers_popup(self):
        """Identify the centered 提示 dialog before treating it as a stall."""
        text = str(FarmTextOcr(
            (380, 308, 860, 380), 'PRODUCTION_NO_WORKERS_OCR',
        ).ocr(self.device.image))
        normalized = re.sub(r'\s+', '', text)
        return '工人' in normalized and (
            '没有更多' in normalized or '没有多余' in normalized
        )

    def _handle_no_workers_popup(self, city):
        if not self._is_no_workers_popup():
            return False
        self.last_no_workers = True
        logger.warning(f'No free workers in {city}; skip production start')
        self._dismiss_resource_shortage()
        return True

    def _is_no_special_worker_toast(self):
        """Recognize unavailable or task-restricted special residents."""
        text = str(FarmTextOcr(
            (375, 215, 945, 257), 'PRODUCTION_NO_SPECIAL_WORKER_OCR',
        ).ocr(self.device.image))
        normalized = re.sub(r'\s+', '', text)
        return (
            '无空闲特殊居民' in normalized and '工作' in normalized
        ) or any(text in normalized for text in (
            # The narrow toast crop often clips the trailing “任务”.
            '禁止参与此', '禁止参加此',
        ))

    def _first_worker_card_visible(self):
        from module.jiangnan.recognition.production_controls import portrait_slots
        return (334, 55) in portrait_slots(getattr(self.device, 'image', None))

    def _visible_special_worker_cards(self, direct_start_visible):
        from module.jiangnan.recognition.production_controls import portrait_slots
        return [slot for slot in portrait_slots(getattr(self.device, 'image', None))
                if not direct_start_visible or slot != (334, 55)]

    def _unreserved_production_assignee(self, direct_start_visible, policy):
        from module.jiangnan.residents.resident_selection import (
            production_name_areas, production_yield_order, rank_resident_cards, resident_is_arranged,
        )

        slots = (unarranged_assignee_cards(getattr(self.device, 'image', None))
                 if direct_start_visible
                 else self._visible_special_worker_cards(False))
        if not direct_start_visible:
            slots = [(x, y) for x, y in slots if not resident_is_arranged(self.device.image, x, y)]
        if not slots:
            return None
        slots = production_yield_order(self.device.image, slots, Ocr)
        if not policy:
            x, y = slots[0]
            return (x + 20, y + 45, x + 96, y + 110)
        cards = [(production_name_areas(self.device.image, x, y), (x + 20, y + 45, x + 96, y + 110))
                 for x, y in slots]
        ranked = rank_resident_cards(self.device.image, cards, policy, Ocr, first_only=True)
        return ranked[0][0] if ranked else None

    def _recover_production_resident_detail(self):
        """Return to assignees after a profile tap, without assigning a resident."""
        if not self.appear(
            PRODUCTION_RESIDENT_DETAIL_CHECK, offset=(12, 12), similarity=0.80,
        ):
            return None
        logger.warning('Resident details opened during production selection; return to portraits')
        self.device.press_back()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            self.device.sleep(0.25)
            self.device.screenshot()
            if self.appear(ALLOCATION_ASSIGNEE_CHECK, offset=(8, 8), similarity=0.82):
                return 'restored'
        logger.warning('Unable to return from resident details to production assignees')
        return 'failed'

    def _direct_start(
        self, city=None, timeout=12, expected_resources=None
    ):
        self.last_insufficient_inventory = None
        self.last_no_workers = False
        self.last_direct_start_at = None
        self.last_shortage_dismissed = False

        def handle_shortage():
            shortage = self._read_resource_shortage(expected_resources)
            if not shortage:
                return False
            self.last_insufficient_inventory = shortage
            logger.warning(
                f'Production resource shortage popup: city={city}, '
                f'live_inventory={shortage}'
            )
            self.last_shortage_dismissed = self._dismiss_resource_shortage()
            return True

        deadline = time.time() + timeout
        recipe_retry = getattr(self, '_retry_missed_recipe', None)
        # A transient message can leave the recipe visible but unresponsive
        # for several seconds. Keep polling for the assignee page meanwhile.
        retry_at = time.time() + 4.0 if recipe_retry else None
        main_confirmations = 0
        while time.time() < deadline:
            self.device.screenshot()
            recovered = self._recover_production_resident_detail()
            if recovered == 'failed':
                return False
            if recovered:
                continue
            if self.appear(
                ALLOCATION_ASSIGNEE_CHECK,
                offset=(8, 8),
                similarity=0.82,
            ):
                break
            # The city navigation remains visible behind the no-workers
            # dialog.  Checking only once per second can therefore accept
            # two false "main page" confirmations before reading the dialog.
            if self._handle_no_workers_popup(city):
                return False
            if handle_shortage():
                return False
            if self.is_in_main():
                main_confirmations += 1
                if main_confirmations >= 2:
                    logger.info(
                        'Production option returned directly to the city; '
                        'verify the started timer on the retained building'
                    )
                    return True
            else:
                main_confirmations = 0
                if recipe_retry and time.time() >= retry_at:
                    recipe_retry()
                    recipe_retry = None
            self.device.sleep(0.15)
        else:
            logger.warning('Farm assignee page did not appear')
            self.save_abnormal_screenshot('production_assignee_timeout')
            return False

        direct_start_visible = self.appear(
            ALLOCATION_DIRECT_START_BUTTON, offset=(8, 8), similarity=0.82,
        )
        first_worker_visible = (
            not direct_start_visible and self._first_worker_card_visible()
        )
        if not direct_start_visible and not first_worker_visible:
            logger.warning(f'{city} assignee page has no start tile or worker card')
            self.last_no_workers = True
            self._close_panel()
            return False

        from module.jiangnan.residents.resident_reservation import resident_policy

        use_special = city is not None and self._use_special_task(city)
        policy = resident_policy(getattr(self, 'config', None), city,
                                 getattr(self, 'RESIDENT_ACTIVITY', 'production'),
                                 getattr(self, 'TASK', None),
                                 getattr(self, '_active_product', None))
        selection_frame = getattr(self.device, 'image', None)
        if use_special and hasattr(selection_frame, 'copy'):
            selection_frame = selection_frame.copy()
        safe_assignee = None
        if use_special and (policy or direct_start_visible):
            safe_assignee = self._unreserved_production_assignee(
                direct_start_visible, policy
            )
            if safe_assignee is None:
                logger.info(
                    f'No usable unarranged/unreserved assignee in {city}; '
                    'use direct start'
                )
                if not direct_start_visible:
                    self.last_no_workers = True
                    self._close_panel()
                    return False

        if use_special and (safe_assignee is not None
                            or (not direct_start_visible and not policy)):
            logger.info(
                f'{city} production: choose available character'
            )
            assignee = Button(
                area=(), color=(),
                button=(safe_assignee if safe_assignee is not None
                        else (355, 105, 430, 180)),
                name='PRODUCTION_SPECIAL_TASK_ASSIGNEE',
            )
            # 人物卡存在时点击后会直接返回城市；无人可用时该位置为空，
            # 页面保持不变，短暂确认后自然回退“直接开始”。补点一次可
            # 区分偶发吞点与真正无人可用。
            special_unavailable = False
            assignee_clicked_at = None
            for attempt in range(1, 3):
                # Name/shortage OCR may take longer than the confirmation
                # window. Never reuse its old selection-page screenshot to
                # tap a portrait position on the city underneath it.
                from module.jiangnan.residents.resident_selection import same_resident, refresh_selection
                refresh_selection(self.device)
                on_assignee_page = self.appear(
                    ALLOCATION_ASSIGNEE_CHECK, offset=(8, 8), similarity=.82)
                if not on_assignee_page and attempt == 1:
                    logger.warning('Production assignee page changed before selection; defer')
                    return False
                if on_assignee_page:
                    if not same_resident(selection_frame, getattr(self.device, 'image', None),
                                              assignee.button):
                        # Let a transient highlight clear, but never transfer
                        # a previous identity check to a different card.
                        self.device.sleep(.25)
                        self.device.screenshot()
                        if (not self.appear(ALLOCATION_ASSIGNEE_CHECK, offset=(8, 8), similarity=.82)
                                or not same_resident(selection_frame, self.device.image,
                                                          assignee.button)):
                            # Only the first (not yet clicked) selection may
                            # restart. Reapply reservations to the new frame.
                            retry = None
                            if (attempt == 1 and self.appear(
                                    ALLOCATION_ASSIGNEE_CHECK, offset=(8, 8), similarity=.82)):
                                selection_frame = self.device.image.copy()
                                direct = self.appear(
                                    ALLOCATION_DIRECT_START_BUTTON, offset=(8, 8), similarity=.82)
                                retry = self._unreserved_production_assignee(direct, policy)
                            if retry is not None:
                                from module.jiangnan.recognition.production_controls import portrait_slots
                                if not any(x <= retry[0] < retry[2] <= x+116
                                           and y+30 <= retry[1] < retry[3] <= y+147
                                           for x, y in portrait_slots(selection_frame)):
                                    retry = None
                            if retry is None:
                                self._production_failure = '选人未确认'
                                logger.warning('Production portrait changed during selection, defer')
                                return False
                            assignee = Button(area=(), color=(), button=retry,
                                              name='PRODUCTION_SPECIAL_TASK_ASSIGNEE')
                            refresh_selection(self.device)
                            if (not self.appear(ALLOCATION_ASSIGNEE_CHECK, offset=(8, 8), similarity=.82)
                                    or not same_resident(selection_frame, self.device.image, retry)):
                                self._production_failure = '选人未确认'
                                return False
                            logger.info('Production portrait changed; verified new selection before click')
                    assignee_clicked_at = time.time()
                    self.device.click(assignee)
                confirm_deadline = time.time() + (6 if on_assignee_page else 0)
                left_assignee_page = not on_assignee_page
                recovered_detail = False
                main_confirmations = 0
                while time.time() < confirm_deadline:
                    self.device.sleep(.08)
                    refresh_selection(self.device, .12)
                    recovered = self._recover_production_resident_detail()
                    if recovered == 'failed':
                        return False
                    if recovered:
                        recovered_detail = True
                        break
                    if self._handle_no_workers_popup(city):
                        return False
                    if handle_shortage():
                        return False
                    if self._is_no_special_worker_toast():
                        logger.info(
                            f'{city} special resident unavailable or forbidden for this task; '
                            'use direct start'
                        )
                        special_unavailable = True
                        break
                    # Refresh after slow OCR, but reuse a recent capture whose
                    # popups were just checked before testing the transition.
                    captured = getattr(self.device, 'screenshot_captured_at', None)
                    if not isinstance(captured, (float, int)) or time.monotonic() - captured > .10:
                        self.device.screenshot()
                    elif self.appear(ALLOCATION_ASSIGNEE_CHECK, offset=(8, 8), similarity=.82):
                        main_confirmations = 0
                        continue
                    if self.is_in_main():
                        main_confirmations += 1
                        if main_confirmations >= 2:
                            self.last_direct_start_at = assignee_clicked_at
                            logger.info(
                                f'{city} production special character selected'
                            )
                            return True
                    else:
                        main_confirmations = 0
                    if not self.appear(
                        ALLOCATION_ASSIGNEE_CHECK,
                        offset=(8, 8),
                        similarity=0.82,
                    ):
                        left_assignee_page = True
                        # A stale toast OCR can take several seconds. Once the
                        # header is gone, switch to transition checks immediately.
                        break
                if recovered_detail:
                    logger.info('Retry production selection inside portrait after leaving details')
                    continue
                if special_unavailable:
                    self.device.sleep(0.6)
                    self.device.screenshot()
                    break
                if left_assignee_page:
                    # 已离开选人页说明人物点击生效，只是城市页面仍在
                    # 过渡中；此时不能在未知页面继续补点或点“直接开始”。
                    transition_deadline = time.time() + timeout
                    while time.time() < transition_deadline:
                        self.device.sleep(0.1 if main_confirmations else 0.25)
                        self.device.screenshot()
                        recovered = self._recover_production_resident_detail()
                        if recovered == 'failed':
                            return False
                        if recovered:
                            recovered_detail = True
                            break
                        if self._handle_no_workers_popup(city):
                            return False
                        if handle_shortage():
                            return False
                        if not self.is_in_main():
                            main_confirmations = 0
                            continue
                        main_confirmations += 1
                        if main_confirmations >= 2:
                            self.last_direct_start_at = assignee_clicked_at
                            logger.info(
                                f'{city} production special character '
                                'selected after transition'
                            )
                            return True
                    if recovered_detail:
                        continue
                    logger.warning(
                        'Production left assignee page but did not return '
                        'to the city'
                    )
                    self.save_abnormal_screenshot('production_assignee_transition_stuck')
                    return False
                logger.info(
                    'Special-character selection was not committed: '
                    f'{attempt}/2'
                )
            logger.warning(
                f'{city} has no usable special character; '
                'fall back to direct start'
            )

        if not direct_start_visible:
            # When workers are scarce the first tile is a portrait, so the
            # usual direct-start coordinate would click that portrait again.
            logger.warning(f'{city} direct-start tile is unavailable')
            self.last_no_workers = True
            self._close_panel()
            return False

        logger.info('Farm production: choose direct start')
        self.device.screenshot()
        if not (self.appear(ALLOCATION_ASSIGNEE_CHECK,
                            offset=(8, 8), similarity=.82)
                and self.appear(ALLOCATION_DIRECT_START_BUTTON,
                                offset=(8, 8), similarity=.82)):
            logger.warning('Production direct-start page changed; do not reuse old start tile')
            return False
        button = self.anchored_button(
            ALLOCATION_ASSIGNEE_CHECK,
            ALLOCATION_DIRECT_START_BUTTON,
            name='FARM_DIRECT_START_DYNAMIC',
            inset=8,
        )
        self.last_direct_start_at = time.time()
        self.device.click(button)
        deadline = time.time() + timeout
        main_confirmations = 0
        while time.time() < deadline:
            self.device.sleep(0.4)
            self.device.screenshot()
            if self._handle_no_workers_popup(city):
                return False
            if handle_shortage():
                return False
            if self.is_in_main():
                main_confirmations += 1
                if main_confirmations >= 2:
                    return True
            else:
                main_confirmations = 0
        logger.warning('Farm direct start was not confirmed')
        return False

    def _actual_started_duration(self, option_duration, farm_index=1):
        """开工后从加速面板读取真实倒计时，失败时保守沿用选项时间。"""
        # 开工会取消搜索箭头，但地图通常保持原位。先用刚才打开的
        # 农田位置读取加速倒计时，只有地图移动或原位重开失败才重搜。
        self.device.screenshot()
        target = getattr(self, '_last_farm_target', None)
        previous_map = getattr(self, '_last_farm_map_frame', None)
        if (target is not None and previous_map is not None
                and self.is_in_main()
                and self._map_view_unchanged(
                    previous_map, getattr(self.device, 'image', None),
                )):
            logger.info('Farm map stayed in place after start; reopen same farm')
            state, duration = self._open_current_farm(
                timeout=9, farm_button=target,
            )
            if state == 'working' and duration is not None and duration > timedelta(0):
                observed_finish = datetime.now().replace(microsecond=0) + duration
                self._close_panel()
                return max(
                    timedelta(seconds=1),
                    observed_finish - datetime.now().replace(microsecond=0),
                )
            if state is not None:
                self._close_panel()
            logger.warning('Farm time unreadable at retained location; re-search')
        if not self.search_building(
            '农田',
            result_validator=self._is_standard_farm_result,
            rejected_is_not_found=lambda value: '改良农田' in value,
        ):
            logger.warning(
                'Unable to relocate farm after start; use option duration'
            )
            return option_duration
        for _ in range(max(0, int(farm_index) - 1)):
            if not self._next_farm():
                logger.warning(
                    'Unable to select started farm; use option duration'
                )
                return option_duration
        state, duration = self._open_current_farm(timeout=9)
        if state == 'working' and duration is not None and duration > timedelta(0):
            observed_finish = datetime.now().replace(microsecond=0) + duration
            logger.info(
                f'Farm actual duration after start: {duration} '
                f'(option={option_duration})'
            )
            self._close_panel()
            # 调用方会用“返回时刻 + duration”登记完成节点，扣除关闭
            # 面板所耗时间，保持与 OCR 那一秒观察到的倒计时一致。
            return max(
                timedelta(seconds=1),
                observed_finish - datetime.now().replace(microsecond=0),
            )
        if state is not None:
            self._close_panel()
        logger.warning(
            'Unable to read actual farm duration after start; '
            f'use option duration {option_duration}'
        )
        return option_duration

    def _production_priority(self, city=None):
        """读取统一优先级；“无”和重复项都会被跳过。"""
        city_key = CITY_NAME_TO_KEY.get(city)
        priority = []
        for index in range(1, 5):
            if city_key is None:
                key = f'{self.TASK}.FarmProduction.Priority{index}'
            else:
                key = f'{self.TASK}.farm_{city_key}.Priority{index}'
            value = self._facility_setting(f'Priority{index}', key, self.DEFAULT_PRIORITY[index - 1])
            value = str(value)
            if value in self.OPTION_LEVEL and value not in priority:
                priority.append(value)
        return priority

    def _select_production_level(self, farm_level, city=None):
        available_max = min(max(int(farm_level), 1), 4)
        for option in self._production_priority(city=city):
            selected = self.OPTION_LEVEL[option]
            if selected <= available_max:
                return option, selected
        return None, None

    def _start_by_priority(self, farm_level, city=None, farm_index=1):
        self.last_priority_empty = False
        if getattr(self, 'defer_new_production', False):
            self.last_no_workers = True
            self._close_panel()
            return None, None
        option, selected = self._select_production_level(
            farm_level, city=city
        )
        self.last_priority_empty = selected is None
        if selected is None:
            logger.info(
                f'Do not start {city or "current city"} farm: '
                'all configured priorities are 无 or unavailable'
            )
            self._close_panel()
            return None, None
        target = Button(
            area=(), color=(), button=self.LEVEL_BUTTONS[selected],
            name=f'FARM_LEVEL_{selected}_DYNAMIC',
        )
        logger.info(
            f'Start farm production option by priority: '
            f'{self.OPTION_NAME[option]} (level={selected})'
        )
        self.device.click(target)
        if not self._direct_start(city=city):
            if self.last_no_workers:
                return None, None
            # 档位点击也会偶发被吞；只有仍明确停留在空闲生产面板时
            # 才安全地重点同一档一次。
            state, _ = self._panel_state()
            if state != 'idle':
                return None, None
            logger.warning('Farm option click was not committed; retry once')
            self.device.click(target)
            if not self._direct_start(city=city):
                return None, None
        duration = self._actual_started_duration(
            self.LEVEL_DURATION[selected], farm_index=farm_index
        )
        return self.LEVEL_AMOUNT[selected], duration

    def _known_amount(self, city, level, index):
        buildings = self.data.get('cities', {}).get(city, {}).get('buildings', {})
        item = buildings.get(str(index), {})
        try:
            amount = int(item.get('amount', 0))
        except (TypeError, ValueError):
            amount = 0
        # 手动开工的农田仅能从面板读到剩余时间，无法反推出选了哪一档。
        # 建筑等级不等于生产档位，不能把最高档产量当作已确认数量。
        return amount if amount > 0 else 0

    def inspect_city(self, city, inventory_state, prelocated_result=None):
        cached = cached_production_group(
            getattr(self, 'data', {}).get('cities', {}).get(city, {}).get('buildings', {}),
            inventory_state, city, (self.RESOURCE,),
        )
        if cached is not None:
            logger.info(f'Skip working farm group before finish: {city}')
            return cached
        if prelocated_result:
            self.last_search_result_name = str(prelocated_result)
            self.last_search_status = self.SEARCH_FOUND
            self.last_search_executed = True
            located = True
        elif prelocated_result == '':
            located = False
        else:
            located = self.search_building(
                '农田',
                result_validator=self._is_standard_farm_result,
                rejected_is_not_found=lambda value: '改良农田' in value,
            )
        if not located:
            # 必须已经实际点击搜索并读取过结果，才认定没有普通农田。
            # 搜索入口、输入法或界面加载失败不会误关城市。
            if self.building_search_confirmed_missing():
                self._disable_city_without_farm(
                    city, self.last_search_result_name
                )
                return {}
            return None
        level, total = self.parse_search_result(self.last_search_result_name)
        if level is None or total is None or total <= 0:
            # 已进入结果页但 OCR 结构异常不等于没有农田。只有搜索层
            # 明确认定 not_found 时才允许自动关闭，其他情况短时复查。
            if self.building_search_confirmed_missing():
                self._disable_city_without_farm(
                    city, self.last_search_result_name
                )
                return {}
            logger.warning(
                f'Farm search result cannot be parsed in {city}: '
                f'{self.last_search_result_name or "<empty>"}'
            )
            return None

        logger.attr('FarmSearchGroup', f'level={level}, count={total}')
        now = datetime.now().replace(microsecond=0)
        previous = (
            self.data.get('cities', {}).get(city, {}).get('buildings', {})
        )
        # A warehouse scan can pause the whole farm group after the first
        # inspected field. Keep the untouched records until the next live
        # inspection instead of searching the remaining fields needlessly.
        buildings = {
            str(index): dict(previous[str(index)])
            for index in range(1, total + 1)
            if str(index) in previous
        }
        inventory_refreshed = False
        workers_exhausted = False
        inspected = False
        for index in range(1, total + 1):
            self._production_failure = None
            old = previous.get(str(index), {})
            if production_record_pending(old):
                logger.info(f'Skip working farm {index}/{total} before {old.get("finish_at")}')
                continue
            if (old.get('state') == 'threshold' and not old.get('needs_live_check')
                    and inventory_state.production_below_threshold(city, self.RESOURCE) is False):
                # A later completed field still needs harvesting. Do not
                # reopen already-paused fields every time that clock is due.
                continue
            if index > 1 and production_should_yield_to_dock(inventory_state):
                logger.info(
                    f'Yield farm {index}/{total} to arrived dock shipment'
                )
                inventory_state.sync_dock_schedule()
                break
            if index > 1:
                from module.jiangnan.production.instance import select_group_instance
                if not select_group_instance(self, '农田', index, total, inspected, level):
                    logger.warning(f'Unable to select farm {index}/{total}')
                    break
            old = previous.get(str(index), {})
            inspected = True
            self._foundation_selection = ('农田', level, index)
            state, duration = self._open_current_farm()
            state, duration = self._confirm_live_production_state(
                old, state, duration, f'{city} 农田 {index}/{total}'
            )
            amount = self._known_amount(city, level, index)
            if old.get('state') == 'working' and state == 'upgrading':
                inventory_state.cancel_inventory_change(
                    self._reference(city, level, index)
                )
            if state == 'working' and (
                old.get('state') != 'working'
                or self._last_production_record_drift
            ):
                amount = 0
                inventory_state.cancel_inventory_change(
                    self._reference(city, level, index)
                )
            finish_at = None
            reconciliation = None

            if state == 'overflow':
                inventory_state.cancel_inventory_change(
                    self._reference(city, level, index),
                    rollback_credited=True,
                )
                if (self.completion_blocked_tap(
                        self._last_farm_target, self._last_farm_map_frame)
                        and self.resolve_warehouse_full(
                            force=True, force_button=self._last_production_force_button)):
                    logger.info(
                        'Force-harvest completed farm production; '
                        'reopen before threshold decision'
                    )
                    state, duration = self._open_current_farm()
                else:
                    finish_at = now

            if state == 'idle':
                use_cached = inventory_refreshed and old.get('state') not in (
                    'working', 'overflow'
                )
                if use_cached:
                    logger.info(f'Reuse farm inventory scan: {city} {self.RESOURCE}')
                refreshed = use_cached or self._refresh_live_inventory_from_production_panel(
                    city, inventory_state, (self.RESOURCE,)
                )
                inventory_refreshed = inventory_refreshed or refreshed
                if refreshed and old.get('state') in ('working', 'overflow'):
                    reconciliation = inventory_state.reconcile_production_harvest(
                        city=city,
                        resource=old.get('resource') or self.RESOURCE,
                        amount=old.get('amount') or amount,
                        reference=self._reference(
                            city, int(old.get('level') or level), index
                        ),
                        expected_at=old.get('finish_at'),
                        observed_at=datetime.now().replace(microsecond=0),
                        included_in_scan=True,
                    )
                if not refreshed and not getattr(self, '_production_stock_fallback', None):
                    logger.warning(
                        f'Unable to refresh live inventory before farm '
                        f'production: {city} {self.RESOURCE}'
                    )
                    below_threshold = None
                else:
                    below_threshold = inventory_state.production_below_threshold(
                        city, self.RESOURCE
                    )
                if getattr(self, 'critical_products', None) and self.RESOURCE not in self.urgent_now():
                    state = 'idle'
                    self._close_panel()
                elif below_threshold is False:
                    inventory_state.pause_city_resource_production(
                        city,
                        self.RESOURCE,
                        self.TASK,
                        group_prefix='farm',
                        reason='库存达到97%',
                    )
                    state = 'threshold'
                    self._close_panel()
                elif below_threshold is None:
                    state = 'unknown'
                    self._production_failure = '库存未确认'
                    logger.warning(
                        f'Unable to evaluate 97% production threshold: '
                        f'{city} {self.RESOURCE}'
                    )
                    self._close_panel()
                elif workers_exhausted:
                    state = 'no_workers'
                    self._close_panel()
                else:
                    amount, duration = self._start_by_priority(
                        level, city=city, farm_index=index
                    )
                    if amount is not None and duration is not None:
                        state = 'working'
                        finish_at = datetime.now().replace(microsecond=0) + duration
                    elif self.last_priority_empty:
                        state = 'no_priority'
                    elif self.last_no_workers:
                        state = 'no_workers'
                        workers_exhausted = True
                    else:
                        state = 'unknown'
                        self._production_failure = self._production_failure or '开工未确认'
                        self._close_panel()
            elif state == 'working':
                if duration is not None and duration > timedelta(0):
                    finish_at = datetime.now().replace(microsecond=0) + duration
                self._close_panel()
            elif state == 'upgrading':
                if duration is not None and duration > timedelta(0):
                    finish_at = datetime.now().replace(microsecond=0) + duration
                self._close_panel()

            if state == 'working' and finish_at is not None and amount > 0:
                inventory_state.schedule_inventory_change(
                    city,
                    self.RESOURCE,
                    amount,
                    finish_at,
                    reason='生产',
                    reference=self._reference(city, level, index),
                )

            buildings[str(index)] = {
                'level': level,
                'index': index,
                'total': total,
                'failure_reason': (self._production_failure or '生产状态未确认')
                if not state or state == 'unknown' else None,
                'state': state or 'unknown',
                'resource': self.RESOURCE,
                'amount': int(amount or 0),
                'finish_at': self._time_text(finish_at) if finish_at else None,
                'harvest_reconciliation': reconciliation,
                'harvest_reconciled_at': (
                    self._time_text(datetime.now()) if reconciliation else None
                ),
                'updated_at': self._time_text(datetime.now()),
            }
            # Keep confirmed clocks even if a later field fails or the task
            # is interrupted while yielding to another scheduled job.
            self._save_production_progress(city, buildings)
            if state == 'threshold':
                logger.info(
                    f'Stop searching remaining farms in {city}: '
                    f'{self.RESOURCE} reached the production threshold'
                )
                break
        self._save_production_progress(city, buildings)
        return buildings

    def _sync_city_ui(self, city_key, city, fallback):
        city_data = self.data.get('cities', {}).get(city, {})
        buildings = city_data.get('buildings', {})
        lines = []
        has_overflow = any(item.get('state') == 'overflow' for item in buildings.values())
        for item in sorted(
            buildings.values(), key=lambda value: int(value.get('index', 0))
        ):
            state = item.get('state')
            if state == 'unknown':
                label = self._farm_label(
                    int(item.get('level', 0)),
                    int(item.get('index', 0)),
                    int(item.get('total', 0)),
                )
                lines.append(f'[{label}][{item.get("failure_reason") or "状态识别失败"}][等待复查]')
                continue
            if state == 'no_workers':
                label = self._farm_label(
                    int(item.get('level', 0)),
                    int(item.get('index', 0)),
                    int(item.get('total', 0)),
                )
                lines.append(f'[{label}][人物不足][等待复查]')
                continue
            if state == 'upgrading':
                finish = self._parse_time(item.get('finish_at'))
                if finish is None:
                    lines.append('[设施升级中][倒计时识别失败][等待复查]')
                    continue
                label = self._farm_label(
                    int(item.get('level', 0)),
                    int(item.get('index', 0)),
                    int(item.get('total', 0)),
                )
                lines.append(
                    f'[{label}][升级中][{self._time_text(finish)}]'
                )
                continue
            if state == 'no_priority':
                label = self._farm_label(
                    int(item.get('level', 0)),
                    int(item.get('index', 0)),
                    int(item.get('total', 0)),
                )
                lines.append(f'[{label}][未选择生产挡位]')
                continue
            if state == 'threshold':
                label = self._farm_label(
                    int(item.get('level', 0)),
                    int(item.get('index', 0)),
                    int(item.get('total', 0)),
                )
                lines.append(f'[{label}][库存达到97%][已暂停]')
                continue
            if state == 'overflow':
                label = self._farm_label(int(item.get('level', 0)), int(item.get('index', 0)), int(item.get('total', 0)))
                lines.append(f'[{label}][仓满][保留产物]')
                continue
            if state != 'working':
                continue
            finish = self._parse_time(item.get('finish_at'))
            if finish is None:
                label = self._farm_label(
                    int(item.get('level', 0)), int(item.get('index', 0)),
                    int(item.get('total', 0)),
                )
                detail = '生产中][倒计时识别失败'
                lines.append(f'[{label}][{detail}][等待复查]')
                continue
            reason = '生产'
            label = self._farm_label(
                int(item.get('level', 0)),
                int(item.get('index', 0)),
                int(item.get('total', 0)),
            )
            amount = int(item.get('amount', 0))
            amount_text = f'+{amount}' if amount > 0 else '产量未知'
            lines.append(
                f'[{label}][{amount_text}]'
                f'[{self._time_text(finish)}][{reason}]'
            )
        now = datetime.now().replace(microsecond=0)
        paused = not bool(self.config.cross_get(
            keys=self._farm_key(city_key, 'Enable'), default=True
        )) if has_overflow else False
        idle_fallback = fallback
        if not buildings:
            configured = self._parse_time(self.config.cross_get(
                keys=self._farm_key(city_key, 'NextRun'), default=self.DEFAULT_TIME,
            ))
            if configured is not None and configured > now:
                idle_fallback = configured
        next_run = production_next_run(
            buildings, now, self.RETRY, idle_fallback, paused=paused,
        )
        if city_data.get('unavailable'):
            status_text = '无普通农田，已自动关闭'
        else:
            status_text = '\n'.join(lines) if lines else '无'
        self.config.modified[self._farm_key(city_key, 'Status')] = status_text
        self.config.modified[self._farm_key(city_key, 'NextRun')] = next_run
        return next_run

    def sync_ui(self, fallback=None, update=True):
        fallback = fallback or (
            datetime.now().replace(microsecond=0) + self.NO_FARM_RETRY
        )
        times = [
            self._sync_city_ui(city_key, city, fallback)
            for city_key, city in CITY_KEY_TO_NAME.items()
            if bool(self.config.cross_get(
                keys=self._farm_key(city_key, 'Enable'), default=True
            ))
        ]
        if update:
            self.config.update()
        return times

    def run(self):
        logger.hr('JIANGNAN FARM PRODUCTION', level=0)
        inventory_state = JiangnanInventoryState(self.config)
        now = datetime.now().replace(microsecond=0)
        inventory_state.apply_due_arrivals(now)
        future_times = []

        for city_key, city in CITY_KEY_TO_NAME.items():
            now = datetime.now().replace(microsecond=0)
            if production_should_yield_to_dock(inventory_state):
                logger.info(
                    'Yield farm production to arrived dock shipment'
                )
                inventory_state.sync_dock_schedule()
                break
            if not bool(getattr(self.config, f'farm_{city_key}_Enable')):
                continue
            next_run = self._parse_time(
                getattr(self.config, f'farm_{city_key}_NextRun')
            ) or self.DEFAULT_TIME
            if next_run > now:
                future_times.append(next_run)
                continue

            buildings = self.data.get('cities', {}).get(city, {}).get('buildings', {})
            if cached_production_group(buildings, inventory_state, city, (self.RESOURCE,), now) is not None:
                next_run = self._sync_city_ui(city_key, city, now + self.NO_FARM_RETRY)
            elif not self.switch_city(city):
                next_run = datetime.now().replace(microsecond=0) + self.RETRY
            else:
                self.handle_building_map_interference()
                buildings = self.inspect_city(city, inventory_state)
                if buildings is None:
                    next_run = datetime.now().replace(microsecond=0) + self.RETRY
                else:
                    next_run = self._sync_city_ui(
                        city_key,
                        city,
                        datetime.now().replace(microsecond=0) + self.NO_FARM_RETRY,
                    )
            self.config.modified[self._farm_key(city_key, 'NextRun')] = next_run
            self.config.update()
            if bool(self.config.cross_get(
                keys=self._farm_key(city_key, 'Enable'), default=True
            )):
                future_times.append(next_run)
            else:
                logger.info(
                    f'Farm production paused in {city}; '
                    'exclude it from task countdown'
                )
            logger.attr(f'FarmNextRun_{city}', next_run)

        # 未到期的城市也需要保持状态文本，且 UI 中始终列出全部城市。
        synced = self.sync_ui(update=True)
        future_times.extend(synced)
        if future_times:
            self.config.task_delay(target=min(future_times))
        else:
            self.config.task_delay(success=True)
        return True
