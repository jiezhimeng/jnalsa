"""杭州商栈的独立交易时钟、档位和负责人。"""
from datetime import datetime, timedelta
import re
import time

import cv2

from module.base.button import Button
from module.jiangnan.assets import GRAND_CANAL_RESOURCE_SHORTAGE_CHECK
from module.jiangnan.core.building import JiangnanBuilding
from module.jiangnan.production.farm_production import JiangnanFarmProduction
from module.jiangnan.logistics.inventory_state import JiangnanInventoryState
from module.jiangnan.recognition.ocr import Ocr, read_confirmed_digits
from module.jiangnan.residents.resident_reservation import normalize_resident_name, resident_policy
from module.jiangnan.residents.resident_selection import rank_resident_cards, resident_is_arranged
from module.logger import logger


TRADE_POSTS = {
    'ordinary': ('普通商栈', ('小额投资', '中额投资', '大额投资', '茶叶贸易'),
                 (None, None, None, '茶叶')),
    'building': ('建材商栈', ('木板贸易', '黏土贸易', '木炭贸易', '油纸贸易'),
                 ('木板', '黏土', '木炭', '油纸')),
    'specialty': ('特产商栈', ('竹子贸易', '刺绣贸易', '折扇贸易', '团扇贸易'),
                  ('竹子', '刺绣', '折扇', '团扇')),
    'convenience': ('便民商栈', ('食品贸易', '成衣贸易', '草药贸易', '桐油贸易'),
                    ('菜肴', '成衣', '草药', '桐油')),
    'culture': ('文化商栈', ('纸贸易', '瓷器贸易', '丹丸贸易', '伞贸易'),
                 ('纸', '瓷器', '丹丸', '油纸伞')),
}

TITLE_AREA = (210, 63, 301, 362)
WORKING_AREA = (540, 131, 740, 199)
COUNTDOWN_AREA = (454, 216, 859, 257)
ASSIGNEE_AREA = (203, 60, 307, 422)
TIER_AREAS = ((450, 74, 590, 113), (829, 74, 970, 113),
              (450, 265, 590, 304), (829, 265, 970, 304))
COST_AREAS = ((604, 198, 690, 233), (989, 198, 1071, 233),
              (604, 389, 690, 425), (989, 389, 1071, 425))


def _match(image, name, area):
    from module.jiangnan.recognition.text import locate
    if image is None or image.shape[:2] != (720, 1280):
        return 0, (0, 0)
    box = locate(image, 'activities/hangzhou_trade_post/' + name, area)
    return (1., box[:2]) if box else (0., (0, 0))


def _click_area(area, name):
    return Button(area=(), color=(), button=area, name=name)


def _compact(text):
    return re.sub(r'\s+', '', str(text or ''))


def _preferred_names(text):
    names = (normalize_resident_name(name)
             for name in re.split(r'[,，、;；\s]+', str(text or '')))
    return tuple(dict.fromkeys(name for name in names if name))


def _resident_cards(image):
    """商栈负责人页左上也是居民，按屏幕阅读顺序扫描可见头像。"""
    cards = []
    for top in (80, 296, 514):
        for left in (329, 712):
            from module.jiangnan.recognition.controls import portrait_rank
            if portrait_rank(image, left, top) is None:
                continue
            if resident_is_arranged(image, left + 5, top):
                continue
            cards.append((
                (left + 125, top - 9, left + 261, top + 33),
                (left + 38, top + 37, left + 79, top + 82),
            ))
    return cards


class JiangnanHangzhouTradePost(JiangnanBuilding):
    TASK = 'JiangnanHangzhouTradePost'
    CITY = '杭州府'
    DEFAULT_TIME = datetime(2020, 1, 1)
    RETRY = timedelta(minutes=10)
    SHORTAGE_RETRY = timedelta(hours=12)

    def __init__(self, config, device=None):
        super().__init__(config=config, device=device, task=self.TASK)

    @classmethod
    def _key(cls, group, field):
        return f'{cls.TASK}.hangzhou_trade_post_{group}.{field}'

    def _get(self, group, field, default=None):
        return self.config.cross_get(self._key(group, field), default=default)

    def _page(self, key):
        image = self.device.image
        for page, asset, area in (
            ('working', 'working', WORKING_AREA),
            ('assignee', 'assignee', ASSIGNEE_AREA),
            ('idle', key, TITLE_AREA),
        ):
            if _match(image, asset, area)[0] >= .88:
                return page
        return None

    def _is_resource_shortage(self):
        # The canal and city buildings use the same 资源不足 dialog.
        return self.appear(
            GRAND_CANAL_RESOURCE_SHORTAGE_CHECK, offset=(5, 5), similarity=.85,
        )

    def _wait_page(self, key, pages, timeout=4):
        deadline = time.monotonic() + timeout
        map_frames = 0
        while time.monotonic() < deadline:
            self.device.sleep(.25)
            self.device.screenshot()
            if self.handle_network_timeout_popup():
                return None
            if 'shortage' in pages and self._is_resource_shortage():
                return 'shortage'
            page = self._page(key)
            if page in pages:
                return page
            if 'map' in pages and page is None and self.current_navigation_page() == 'main':
                map_frames += 1
                if map_frames >= 2:
                    return 'map'
            else:
                map_frames = 0
        return None

    def _open_post(self, key, name):
        if not self.search_building(
            '商栈', result_validator=lambda value: value == name,
            handle_interference=False, retry_stale_result=False,
        ):
            return None
        # All five posts use the same query; the task selected a specific card.
        self._foundation_query = name
        from module.jiangnan.recognition.foundation_trial import resolve
        target = resolve(self, logger, footprint=(3, 3))
        if target is None:
            return None
        self._click_searched_building(target)
        return self._wait_page(key, ('idle', 'working'))

    def _return_to_map(self, key):
        # Back can unwind the shortage dialog, assignees, and the trade menu.
        for attempt in range(4):
            self.device.screenshot()
            if self._page(key) is None and not self._is_resource_shortage():
                if self.current_navigation_page() == 'main':
                    return True
                return self.ui_goto_main(max_back=2)
            if attempt == 3:
                break
            self.device.press_back()
            self.device.sleep(.5)
        return False

    def _read_remaining(self):
        raw = Ocr(COUNTDOWN_AREA, name='HANGZHOU_TRADE_POST_COUNTDOWN').ocr(self.device.image)
        duration = JiangnanFarmProduction.parse_duration(raw)
        if duration is not None and timedelta(0) <= duration <= timedelta(days=1):
            return duration
        return None

    def _working_result(self, *details):
        remaining = self._read_remaining()
        status = '交易中' if remaining is not None else '交易中，倒计时待复查'
        delay = remaining + timedelta(seconds=5) if remaining is not None else None
        return delay, ' · '.join(filter(None, (status,) + details))

    def _pick_resident(self, preferred):
        cards = _resident_cards(self.device.image)
        if not cards:
            return None, ''
        policy = resident_policy(getattr(self, 'config', None), self.CITY, 'trade_post')
        if policy:
            checks = [(area, (area[0] + 4, area[1] + 3, area[2] - 5, area[3] - 3))
                      for area, _ in cards]
            ranked = rank_resident_cards(
                self.device.image,
                [(areas, card[1]) for areas, card in zip(checks, cards)],
                policy, Ocr, preferred, first_only=True,
            )
            return ranked[0] if ranked else (None, '')
        if preferred:
            raw = Ocr([area for area, _ in cards], name='HANGZHOU_TRADE_POST_RESIDENTS').ocr(
                self.device.image,
            )
            names = [normalize_resident_name(name)
                     for name in (raw if isinstance(raw, list) else [raw])]
            for name in preferred:
                if name in names:
                    return cards[names.index(name)][1], name
        return cards[0][1], '首位可用负责人'

    def _start_trade(self, key, tier, preferred):
        name, titles, materials = TRADE_POSTS[key]
        title, material = titles[tier], materials[tier]
        title_area = TIER_AREAS[tier]
        raw_title = Ocr(title_area, name='HANGZHOU_TRADE_POST_TIER').ocr(self.device.image)
        if _compact(raw_title).replace('粘土', '黏土') != title:
            return None, f'{title}档位未确认'
        amount = read_confirmed_digits(self.device.image, COST_AREAS[tier]) if material else None

        self.device.click(_click_area(title_area, 'HANGZHOU_TRADE_POST_TIER'))
        page = self._wait_page(key, ('shortage', 'assignee', 'working', 'map'))
        resident = ''
        if page == 'assignee':
            area, resident = self._pick_resident(preferred)
            if area is None:
                return None, '无可用负责人'
            self.device.click(_click_area(area, 'HANGZHOU_TRADE_POST_RESIDENT'))
            page = self._wait_page(key, ('shortage', 'working', 'map'), timeout=6)

        if page == 'shortage':
            return self.SHORTAGE_RETRY, f'物资不足，12 小时后重试 · {title}'

        if page == 'map':
            # Some trades return to the same map after dispatch. Confirm the
            # actual countdown by reopening the searched lot.
            page = self._open_post(key, name)
        if page != 'working':
            return None, f'{title}未确认开始'

        result = self._working_result(title, resident)
        # Working UI independently confirms the transaction even if the
        # timer OCR failed. The next inspection only re-reads that timer.
        if material is not None:
            inventory = JiangnanInventoryState(self.config)
            if not amount or not inventory.consume_inventory(
                self.CITY, {material: amount}, event_type='trade_post_consumption',
                reason=f'{name} {title}',
            ):
                inventory.request_scan(f'{name} {title}消耗待核对', cities={self.CITY})
        return result

    def _inspect(self, key, preferred):
        name = TRADE_POSTS[key][0]
        page = self._open_post(key, name)
        if page == 'working':
            return self._working_result()
        if page != 'idle':
            return None, '商栈定位或状态未确认'
        tier = self._get(key, 'Tier', 1)
        if type(tier) is not int or not 1 <= tier <= 4:
            return None, '售卖档位无效'
        return self._start_trade(key, tier - 1, preferred)

    def run(self):
        logger.hr('JIANGNAN HANGZHOU TRADE POST', level=0)
        now = datetime.now().replace(microsecond=0)
        clocks = {
            key: JiangnanFarmProduction._parse_time(
                self._get(key, 'NextRun'),
            ) or self.DEFAULT_TIME
            for key in TRADE_POSTS if self._get(key, 'Enable', False)
        }
        due = [key for key, clock in clocks.items() if clock <= now]
        if due:
            entered = self.switch_city(self.CITY)
            preferred = _preferred_names(self._get('settings', 'PreferredResidents'))
            for key in due:
                if entered:
                    delay, status = self._inspect(key, preferred)
                else:
                    delay, status = None, '杭州府未就绪'
                now = datetime.now().replace(microsecond=0)
                clocks[key] = now + (delay if delay is not None else self.RETRY)
                self.config.modified[self._key(key, 'NextRun')] = clocks[key]
                self.config.modified[self._key(key, 'Status')] = status
                logger.info(f'{TRADE_POSTS[key][0]}: {status}, next run {clocks[key]}')
                # Preserve each result even if the next trade is interrupted.
                self.config.update()
                if entered:
                    entered = self._return_to_map(key)
        if clocks:
            self.config.task_delay(target=min(clocks.values()))
        else:
            self.config.task_delay(success=True)
        return True
