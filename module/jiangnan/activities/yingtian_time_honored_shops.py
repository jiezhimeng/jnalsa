"""应天老字号供货、领奖，以及逐店安排下一次检查。"""
from datetime import datetime, timedelta
import re
from time import monotonic

import cv2

from module.base.button import Button
from module.jiangnan.assets import GRAND_CANAL_RESOURCE_SHORTAGE_CHECK
from module.jiangnan.core.building import JiangnanBuilding
from module.jiangnan.logistics.inventory_state import JiangnanInventoryState
from module.jiangnan.recognition.ocr import RegionOcr
from module.jiangnan.recognition.text import read_consensus
from module.logger import logger


SHOPS = {
    'yabizhai': '雅笔斋',
    'dianmohang': '点墨行',
    'chengxinzhige': '澄心纸阁',
    'zhenyantang': '枕砚堂',
}
PRODUCT_FIELDS = {
    '茶油': 'TeaOil',
    '竹编': 'BambooWeaving',
    '甲酒': 'JiaWine',
    '盆景': 'Bonsai',
    '木雕': 'WoodCarving',
    '竹雕': 'BambooCarving',
    '砖雕': 'BrickCarving',
    '石雕': 'StoneCarving',
}
PRODUCT_GROUP = 'yingtian_shop_products'
TITLE_AREA = (205, 64, 302, 371)
SUPPLY_AREA = (373, 521, 543, 576)
ARRIVAL_LABEL_AREA = (385, 234, 525, 273)
ARRIVAL_TIME_AREA = (375, 202, 537, 239)
DEPARTURE_TIME_AREA = (369, 108, 567, 145)
DEMAND_AREA = (430, 376, 563, 406)
# 升级后向右开放订单栏，每栏单独读取，锁定栏没有供货或到达标记。
SLOT_OFFSETS = (0, 253, 505)


def _find(image, name, area):
    from module.jiangnan.recognition.text import locate
    if image is None or image.shape[:2] != (720, 1280):
        return None
    box = locate(image, 'activities/yingtian_time_honored_shops/' + name, area)
    if box:
        a, b, c, d = box
        return Button(area=(), color=(), name=f'YINGTIAN_SHOP_{name.upper()}', button=(a+2, b+2, c-2, d-2))


def _slot_area(area, slot):
    x1, y1, x2, y2 = area
    offset = SLOT_OFFSETS[slot]
    return x1 + offset, y1, x2 + offset, y2


def shop_panel(image):
    return next((key for key in SHOPS if _find(image, key, TITLE_AREA)), None)


def shop_search_result(text, name):
    return bool(re.fullmatch(rf'(?:[1-3一二三]级)?{re.escape(name)}', text))


class JiangnanYingtianTimeHonoredShops(JiangnanBuilding):
    TASK = 'JiangnanYingtianTimeHonoredShops'
    CITY = '应天府'
    DEFAULT_TIME = datetime(2020, 1, 1)
    RETRY = timedelta(minutes=10)
    TIMER_RETRY = timedelta(minutes=2)

    def __init__(self, config, device=None):
        super().__init__(config=config, device=device, task=self.TASK)

    @classmethod
    def _key(cls, shop, field):
        return f'{cls.TASK}.yingtian_shop_{shop}.{field}'

    def current_navigation_page(self):
        if shop_panel(self.device.image):
            if self.is_network_timeout_popup():
                return 'network_popup'
            return 'yingtian_time_honored_shop'
        return super().current_navigation_page()

    def _shortage(self):
        return self.appear(GRAND_CANAL_RESOURCE_SHORTAGE_CHECK, offset=(5, 5), similarity=.85)

    def _slot_button(self, name, area, slot):
        return _find(self.device.image, name, _slot_area(area, slot))

    def _wait_for_shop(self, key, timeout=3):
        deadline = monotonic() + timeout
        while monotonic() < deadline:
            self.device.sleep(.25)
            self.device.screenshot()
            if self.handle_network_timeout_popup():
                return False
            panel = shop_panel(self.device.image)
            if panel:
                return panel == key
        return False

    def _open_shop(self, key):
        name = SHOPS[key]
        if not self.search_building(
            name, result_validator=lambda text: shop_search_result(text, name),
            handle_interference=False,
        ):
            return False
        from module.jiangnan.recognition.foundation_locator import popup_present
        # A transient resident notice can overlap the search arrow. Wait for
        # a fresh map frame without bypassing the normal panel and tap checks.
        for attempt in range(11):
            if attempt:
                self.device.sleep(.3)
            self.device.screenshot()
            panel = shop_panel(self.device.image)
            if panel:
                return panel == key
            if not popup_present(self.device.image, 640):
                break
        from module.jiangnan.recognition.foundation_trial import resolve
        target = resolve(self, logger)
        if target is None:
            return False
        self._click_searched_building(target)
        return self._wait_for_shop(key)

    def _timer(self, slot, *, arrival):
        captured = datetime.now().replace(microsecond=0)
        area = ARRIVAL_TIME_AREA if arrival else DEPARTURE_TIME_AREA
        raw = RegionOcr(_slot_area(area, slot), 'YINGTIAN_SHOP_TIMER').ocr(self.device.image)
        time_text = re.sub(r'\s+', '', raw).rstrip('。')
        time_text = re.sub(r'后(?:离开)?$', '', time_text)
        seconds = self.parse_tax_remaining_time(time_text)
        if seconds is None or seconds > 24 * 3600:
            # Re-read the same slot without changing the frame used for demand.
            x1, y1, x2, y2 = _slot_area(area, slot)
            crop = self.device.image[y1:y2, x1:x2]
            if not crop.size:
                return None
            crops = [cv2.resize(crop, None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC)
                     for k in (2, 3)]
            texts = read_consensus(crops)
            if len(texts) != 2 or not texts[0] or texts[0] != texts[1]:
                return None
            clean = re.sub(r'\s+', '', texts[0]).rstrip('。')
            seconds = self.parse_tax_remaining_time(re.sub(r'后(?:离开)?$', '', clean))
            if seconds is None or seconds > 24 * 3600:
                return None
        return captured + timedelta(seconds=seconds + 5)

    def _demand_crop(self, slot):
        x1, y1, x2, y2 = _slot_area(DEMAND_AREA, slot)
        return self.device.image[y1:y2, x1:x2]

    @staticmethod
    def _demand(original):
        enlarged = cv2.resize(original, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
        texts = read_consensus([original, enlarged])
        lines = [re.sub(r'\s+', '', text) for text in texts]
        if len(lines) == 2 and lines[0] == lines[1]:
            match = re.fullmatch(r'([\u4e00-\u9fff]+)[×x]?([1-9][0-9]*)', lines[0])
            if match and match[1] in PRODUCT_FIELDS:
                return match[1], int(match[2])
        logger.warning(f'应天老字号：商贾需求未确认，OCR={texts!r}')
        return None

    def _supply(self, key, slot, button):
        self.device.click(button)
        deadline = monotonic() + 6
        while monotonic() < deadline:
            self.device.sleep(.3)
            self.device.screenshot()
            if self.handle_network_timeout_popup():
                break
            if self.handle_reward_popup():
                if self._wait_for_shop(key):
                    return 'claimed'
                if self.is_unobstructed_main() and self._open_shop(key):
                    return 'claimed'
                return 'claim_reopen_failed'
            if self._shortage():
                self.device.press_back()
                return 'shortage' if self._wait_for_shop(key) else 'shortage_reopen_failed'
            if shop_panel(self.device.image) == key and self._slot_button(
                'arrival', ARRIVAL_LABEL_AREA, slot,
            ):
                return 'waiting'
        return 'unconfirmed'

    def _record_supply(self, shop, resource, amount):
        inventory = JiangnanInventoryState(self.config)
        reason = f'{SHOPS[shop]}供货'
        if not inventory.consume_inventory(
            self.CITY, {resource: amount}, event_type='time_honored_shop_consumption', reason=reason,
            confirmed=True,
        ):
            inventory.request_scan(f'{reason}扣账待核对', cities={self.CITY})

    def _inspect(self, key):
        if not self._open_shop(key):
            return None, '设施定位或面板未确认'
        next_checks = []
        statuses = []
        for slot in range(len(SLOT_OFFSETS)):
            supply = self._slot_button('supply', SUPPLY_AREA, slot)
            if supply is not None:
                # 先保存商贾离开时间。供货成功后改读下一位到达时间。
                departure = self._timer(slot, arrival=False)
                demand_crop = self._demand_crop(slot).copy()
                demand = self._demand(demand_crop)
                if demand is None:
                    retry = datetime.now() + self.TIMER_RETRY
                    next_checks.append(min(departure, retry) if departure is not None else retry)
                    statuses.append('所需产物未确认')
                    continue
                resource, amount = demand
                # 使用点击前保存的勾选状态，避免整轮执行时沿用旧名单。
                self.config.load()
                allowed = self.config.cross_get(
                    f'{self.TASK}.{PRODUCT_GROUP}.{PRODUCT_FIELDS[resource]}', default=False,
                )
                if allowed is not True:
                    next_checks.append(departure or datetime.now() + self.TIMER_RETRY)
                    statuses.append(f'未勾选{resource}')
                    continue
                self.device.screenshot()
                supply = self._slot_button('supply', SUPPLY_AREA, slot)
                if (
                    supply is None or shop_panel(self.device.image) != key
                    or self._demand(self._demand_crop(slot)) != demand
                ):
                    next_checks.append(datetime.now() + self.TIMER_RETRY)
                    statuses.append('供货前订单已变化')
                    break
                logger.info(f'{SHOPS[key]}：供货 {resource} × {amount}')
                outcome = self._supply(key, slot, supply)
                if outcome in ('claimed', 'claim_reopen_failed'):
                    self._record_supply(key, resource, amount)
                if outcome in ('shortage', 'shortage_reopen_failed'):
                    retry = datetime.now() + self.RETRY
                    next_checks.append(min(departure, retry) if departure is not None else retry)
                    statuses.append('物资不足')
                    if outcome == 'shortage':
                        continue
                    break
                if outcome == 'claimed':
                    statuses.append('已供货领奖')
                elif outcome == 'claim_reopen_failed':
                    statuses.append('已领奖，设施待复查')
                    next_checks.append(datetime.now() + self.TIMER_RETRY)
                    break
                elif outcome == 'unconfirmed':
                    statuses.append('供货结果待复查')
                    next_checks.append(datetime.now() + self.TIMER_RETRY)
                    break
            if self._slot_button('arrival', ARRIVAL_LABEL_AREA, slot) is not None:
                arrival = self._timer(slot, arrival=True)
                if arrival is not None:
                    next_checks.append(arrival)
                    statuses.append('等待新商贾')
                    continue
            elif supply is None:
                continue
            next_checks.append(datetime.now() + self.TIMER_RETRY)
            statuses.append('到达倒计时待复查')
        if not next_checks:
            return None, '未识别到可供货或等待中的订单'
        return min(next_checks), '，'.join(dict.fromkeys(statuses))

    def _clocks(self):
        clocks = {}
        for shop in SHOPS:
            if not self.config.cross_get(self._key(shop, 'Enable'), default=True):
                continue
            clock = self.config.cross_get(self._key(shop, 'NextRun'), default=self.DEFAULT_TIME)
            try:
                clocks[shop] = datetime.fromisoformat(str(clock))
            except ValueError:
                clocks[shop] = self.DEFAULT_TIME
        return clocks

    def run(self):
        logger.hr('JIANGNAN YINGTIAN TIME HONORED SHOPS', level=0)
        clocks = self._clocks()
        now = datetime.now()
        due = sorted(
            (shop for shop, clock in clocks.items() if clock <= now),
            key=clocks.get,
        )
        if not due:
            if clocks:
                self.config.task_delay(target=min(clocks.values()))
            else:
                self.config.task_delay(success=True)
            return True

        entered = self.ui_goto_main(max_back=3) and self.switch_city(self.CITY)
        for shop in due:
            clocks = self._clocks()
            if shop not in clocks or clocks[shop] > datetime.now():
                continue
            if entered:
                next_run, status = self._inspect(shop)
            else:
                next_run, status = None, '应天府未就绪'
            clocks[shop] = next_run if next_run is not None else datetime.now() + self.RETRY
            self.config.modified[self._key(shop, 'NextRun')] = clocks[shop].replace(microsecond=0)
            self.config.modified[self._key(shop, 'Status')] = status
            logger.info(f'{SHOPS[shop]}：{status}，下次检查 {clocks[shop]:%Y-%m-%d %H:%M:%S}')
            self.config.task_delay(target=min(clocks.values()))
            if entered:
                entered = self.ui_goto_main(max_back=3)
        return True
