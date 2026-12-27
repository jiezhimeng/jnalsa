"""Collect, prepare, and schedule the Baixuezhen hot spring."""
from collections import Counter
from datetime import datetime, timedelta
import re
import time

from module.base.button import Button
from module.jiangnan.core.building import JiangnanBuilding
from module.jiangnan.activities import hot_spring_vision
from module.jiangnan.activities.hot_spring_recipe import PACK_NAMES, parse_recipe
from module.jiangnan.recognition.ocr import Ocr, read_confirmed_digits
from module.logger import logger


class JiangnanBaixuezhenHotSpring(JiangnanBuilding):
    TASK = 'JiangnanBaixuezhenHotSpring'
    GROUP = TASK + '.baixuezhen_hot_spring'
    CITY = '白雪镇'
    BUILDING = '汤泉山庄'
    POOL_OFFSET = (280, -150)
    COMPLETE_AREA_OFFSET = (234, -341, 331, -170)
    OPEN_STATUS_AREA = (12, 638, 107, 679)
    COUNTDOWN_AREA = (128, 646, 310, 675)
    TUNE_BUTTON_AREA = (1092, 567, 1176, 702)
    MIX_COUNTS_AREA = (613, 122, 1046, 155)
    START_BUTTON_AREA = (623, 550, 885, 651)
    PACK_CENTERS = dict(zip(
        PACK_NAMES, ((248, 80), (248, 220), (248, 360), (248, 500), (248, 640)),
    ))
    MIX_POOL = (854, 490)
    FINISH_BUFFER = timedelta(seconds=5)

    def __init__(self, config, device=None):
        super().__init__(config=config, device=device, task=self.TASK)
        self.countdown_ocr = Ocr(self.COUNTDOWN_AREA, name='HOT_SPRING_COUNTDOWN')
        self.mix_counts_ocr = Ocr(self.MIX_COUNTS_AREA, name='HOT_SPRING_MIX_COUNTS')

    def _match(self, name, area, similarity):
        return hot_spring_vision.match(self.device.image, name, area, similarity)

    def _completion(self, anchor):
        x, y = anchor
        left, top, right, bottom = self.COMPLETE_AREA_OFFSET
        return self._match('complete', (x + left, y + top, x + right, y + bottom), .82)

    def _is_spring_panel(self):
        return (
            self.hot_spring_visible()
            and self._match('tune_button', self.TUNE_BUTTON_AREA, .86) is not None
        )

    def _click(self, point, label):
        x, y = point
        self.device.click(Button(
            area=(), color=(), button=(x - 4, y - 4, x + 5, y + 5), name=label,
        ))

    def _wait_for(self, recognize, timeout=5):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.device.sleep(.3)
            self.device.screenshot()
            if self.handle_network_timeout_popup():
                break
            result = recognize()
            if result:
                return result
        return None

    def _open_spring(self, timeout=5):
        from module.jiangnan.recognition.foundation_locator import locate_foundation
        deadline = time.monotonic() + timeout
        collected = False
        clear_frames = 0
        previous = None
        while time.monotonic() < deadline:
            self.device.screenshot()
            if self.handle_network_timeout_popup():
                return False
            if self._is_spring_panel():
                return True
            arrow = self.find_building_search_arrow(report_missing=False)
            parcel = locate_foundation(self.device.image, arrow, anchor_only=True)
            anchor = parcel.center if parcel else None
            if (not anchor or not previous
                    or max(abs(a - b) for a, b in zip(anchor, previous)) > 6):
                clear_frames = 0
            previous = anchor
            if anchor is None:
                clear_frames = 0
            else:
                completion = self._completion(anchor)
                if completion is not None:
                    clear_frames = 0
                    if not collected:
                        self._click(completion, 'HOT_SPRING_COLLECT')
                        collected = True
                else:
                    clear_frames += 1
                    # 收获动画中完成牌可能短暂消失，等画面稳定再点池水。
                    if clear_frames >= 2:
                        x, y = anchor
                        dx, dy = self.POOL_OFFSET
                        expected = (x + dx, y + dy)
                        pool = hot_spring_vision.pool_point(self.device.image, expected)
                        if getattr(getattr(self, 'config', None), 'config_name', None):
                            from module.jiangnan.recognition.foundation_book import observe
                            try:
                                west_point = hot_spring_vision.pool_point(
                                    self.device.image, expected, prefer_west=True)
                                preference = observe(self, self.device.image, arrow or (x, 265, 'down'),
                                                     None, (), parcel, spring_point=pool or expected,
                                                     west_point=west_point)
                            except Exception as exc:
                                logger.warning(f'Hot spring annotation unavailable: {exc}')
                                return False
                            if preference and 'point' in preference:
                                pool = preference['point']
                                if pool is None:
                                    logger.warning('Hot spring: selected tiles have no clear water')
                                    return False
                            elif preference and preference['west'] and west_point:
                                pool = west_point
                        if pool is not None:
                            logger.info(f'Hot spring foundation: {anchor}, pool: {pool}')
                            self._click(pool, 'HOT_SPRING_ENTER')
                            break
            self.device.sleep(.3)
        else:
            return False

        return bool(self._wait_for(self._is_spring_panel, timeout=timeout))

    def _mix_counts(self):
        if self._match('tuning', hot_spring_vision.TUNING_AREA, .86) is None:
            return None
        raw = self.mix_counts_ocr.ocr(self.device.image)
        text = re.sub(r'\s+', '', raw).translate(str.maketrans('：（）／', ':()/'))
        match = re.fullmatch(r'调色浴药包:\(([0-9])/([1-9])\)效果浴药包:\(([0-9])/([1-9])\)', text)
        if match is None:
            return None
        colors, capacity, effects, effect_capacity = map(int, match.groups())
        if colors <= capacity and effects <= effect_capacity:
            return colors, capacity, effects
        return None

    def _pack_stock(self, pack):
        _, y = self.PACK_CENTERS[pack]
        # The edge of an empty wooden slot can produce a low-confidence 1.
        return read_confirmed_digits(self.device.image, (262, y+26, 312, y+54),
                                     minimum=.90)

    def _start_business(self):
        recipe = parse_recipe(self.config.cross_get(self.GROUP + '.Recipe', default='生姜'))
        if not recipe:
            return '浴药包配方无效，请填写1至5个药包名称'

        tune = self._match('tune_button', self.TUNE_BUTTON_AREA, .86)
        if tune is None:
            return '调汤入口未确认'
        self._click(tune, 'HOT_SPRING_TUNE')
        counts = self._wait_for(self._mix_counts)
        if counts is None:
            return '调汤界面或浴药包计数未确认'
        colors, capacity, effects = counts
        if colors or effects:
            return '调汤界面已有浴药包，待检查现有配方'
        if len(recipe) > capacity:
            return f'配方有{len(recipe)}包，当前温泉最多可放入{capacity}包'

        for pack, required in Counter(recipe).items():
            stock = self._pack_stock(pack)
            if stock is None:
                self.save_abnormal_screenshot('hot_spring_pack_uncertain')
                return f'{pack}浴药包库存未确认'
            if stock < required:
                return f'{pack}浴药包库存不足（{stock}/{required}）'

        for count, pack in enumerate(recipe, 1):
            self.jiangnan_drag(
                self.PACK_CENTERS[pack], self.MIX_POOL,
                name=f'HOT_SPRING_ADD_PACK_{pack}', swipe_duration=1.0,
            )
            if not self._wait_for(lambda: self._mix_counts() == (count, capacity, 0)):
                return f'第{count}包{pack}投入未确认，待检查配方'

        start = self._match('start_button', self.START_BUTTON_AREA, .86)
        if start is None:
            return '开始营业按钮未确认'
        self._click(start, 'HOT_SPRING_START_BUSINESS')
        if not self._wait_for(self._is_open_for_business):
            return '已点击开始营业，开放状态未确认'
        return None

    def _is_open_for_business(self):
        return (
            self._is_spring_panel()
            and self._match('opened', self.OPEN_STATUS_AREA, .84) is not None
        )

    def _inspect(self):
        if not self.search_building(
            self.BUILDING,
            result_validator=lambda value: value in (self.BUILDING, self.BUILDING + '待修复'),
            handle_interference=False,
        ):
            return None, '汤泉山庄定位失败'
        if not self._open_spring():
            self.save_abnormal_screenshot('hot_spring_entry_unconfirmed')
            return None, '温泉入口或收获状态未确认'

        if self._match('closed', self.OPEN_STATUS_AREA, .86) is not None:
            failure = self._start_business()
            if failure is not None:
                return None, failure

        for attempt in range(3):
            if attempt:
                self.device.sleep(.3)
                self.device.screenshot()
                if self.handle_network_timeout_popup() or not self._is_spring_panel():
                    break
            observed_at = datetime.now()
            raw = self.countdown_ocr.ocr(self.device.image)
            seconds = self.parse_tax_remaining_time(raw)
            if seconds is not None:
                remaining = timedelta(seconds=seconds)
                next_run = max(observed_at + remaining, datetime.now()) + self.FINISH_BUFFER
                return next_run, f'开放中，剩余 {remaining}'
        return None, '已打开温泉，倒计时未确认'

    def run(self):
        logger.hr('JIANGNAN BAIXUEZHEN HOT SPRING', level=0)
        if self.ensure_ready() and self.switch_city(self.CITY):
            next_run, status = self._inspect()
            if not self.ui_goto_main(max_back=2):
                status += '；返回城市未确认'
        else:
            next_run, status = None, '进入白雪镇失败'

        if next_run is None:
            logger.warning(status)
        else:
            logger.info(status)
        self.config.modified[self.GROUP + '.Status'] = status
        self.config.modified[self.GROUP + '.LastRun'] = datetime.now().replace(microsecond=0)
        if next_run is None:
            self.config.task_delay(success=False, task=self.TASK)
        else:
            self.config.task_delay(target=next_run, task=self.TASK)
        # 状态未确认时已安排复查，继续运行其他城市任务。
        return True
