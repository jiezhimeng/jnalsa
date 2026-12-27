"""工厂的职工宿舍。库存为本次面板实读快照，不能汇入城市仓库。"""
import re
from datetime import datetime
from module.base.button import Button
from module.logger import logger

MATERIAL = {'香粉厂': '花瓣', '印刷厂': '雕版'}


def _button(point, name):
    x, y = point
    return Button(area=(), color=(), button=(x-3, y-3, x+3, y+3), name=name)


def settled_powder_time(owner, initial):
    """The first speed panel can still show the unmodified recipe time."""
    from datetime import timedelta
    previous = initial
    for _ in range(5):
        owner.device.sleep(1.1)
        owner.device.screenshot()
        state, current = owner._panel_state()
        if state != 'working':
            break
        if current and current > timedelta(0):
            if timedelta(0) < previous - current <= timedelta(seconds=4):
                logger.info(f'香粉厂倒计时已走动 {initial} -> {current}')
                return current
            previous = current
    logger.warning('香粉厂倒计时未稳定，保留首次读数')
    owner._timer_needs_check = True
    owner.save_abnormal_screenshot('powder_timer_unsettled')
    return initial


def read_panel(owner):
    read = owner._printing_text
    material = MATERIAL[owner.facility]
    from module.jiangnan.recognition.item_match import identify
    hit = identify(owner.device.image[134:228, 343:438],
                   [('item', '花瓣'), ('item', '雕版')], (71, 69, 70), minimum=.78)
    if not hit or hit.name != material:
        return None
    stock = re.fullmatch(r'库存[:：](\d+)/(\d+)', read((887, 172, 1085, 205), 'DORM_STOCK').replace(' ', ''))
    rate = re.fullmatch(r'每小时[+＋](\d+)', read((955, 143, 1085, 174), 'DORM_RATE').replace(' ', ''))
    if not stock or not rate:
        return None
    count, capacity = map(int, stock.groups())
    if not 0 <= count <= capacity or not capacity or not int(rate[1]):
        return None
    action = read((390, 385, 620, 435), 'DORM_ACTION').strip()
    if action == '工人正在' + ('收集花瓣' if material == '花瓣' else '制作雕版'):
        state = 'working'
    elif action == '工作持续时间' and read((641, 493, 792, 537), 'DORM_START').strip() == '开始工作':
        state = 'full' if count == capacity else 'idle'
    else:
        return None
    return dict(material=material, stock=count, capacity=capacity, hourly=int(rate[1]), state=state)


def service_panel(owner, allow_start):
    result = read_panel(owner)
    if result and result['state'] == 'idle' and allow_start:
        # Applies both on arrival and after the main factory consumes stock.
        if not owner.config.cross_get(
                keys=f'{owner.TASK}.FactoryMaterialSettings.ContinueMaterials', default=True):
            return result
        owner.device.sleep(.25)
        owner.device.screenshot()
        if read_panel(owner) != result:
            return None
        owner.device.click(_button((714, 514), 'DORM_START_WORK'))
        result['state'] = 'unconfirmed'
        for _ in range(4):
            owner.device.sleep(.45)
            owner.device.screenshot()
            after = read_panel(owner)
            if after and after['state'] == 'working':
                return after
    return result


def factory_targets(owner, city, image):
    """Only labeled parcels for this selected factory can produce buttons."""
    from module.jiangnan.recognition.foundation_book import observe
    from module.jiangnan.recognition.foundation_trial import _button
    selection = getattr(owner, '_foundation_selection', None)
    if (not city or not selection or selection[0] != owner.facility
            or owner.facility not in MATERIAL):
        return None, None
    arrow = (640, 265, 'down')
    try:
        custom = observe(owner, image, arrow, None, (), None, factory_city=city) or {}
    except Exception as exc:
        logger.warning(f'厂区地基读取失败，跳过点击：{exc}')
        return None, None
    pair = [None, None]
    for index, role in enumerate(('main', 'dorm')):
        parcel, context = custom.get(role, (None, None))
        if parcel:
            target = _button(parcel, arrow, None, ())
            target.book_context = context
            pair[index] = target
    return tuple(pair)


def recheck(owner, pair):
    from module.jiangnan.recognition.foundation_trial import refresh
    return tuple(refresh(owner.device.image, button) if getattr(button, 'book_context', None)
                 else None for button in pair)


def inspect_dorm(owner, city, index, total, allow_start=True, pair=None):
    """Return an up-to-date main building target only on the same map."""
    owner.device.screenshot()
    if total > 1 and owner._farm_navigation_index(owner._find_navigation_buttons()) != (index, total):
        logger.warning(f'{city} {owner.facility} {index}/{total} 选择器编号未确认')
        return None, None
    before = owner.device.image.copy()
    pair = recheck(owner, pair) if pair else factory_targets(owner, city, before)
    if not pair:
        return None, None
    if not pair[1]:
        return None, pair[0]
    return _visit(owner, city, index, total, before, pair, allow_start)


def refresh_after_start(owner, city, index, total, dorm):
    """Recheck consumption on the same map, including full dorms now below capacity."""
    before = getattr(owner, '_last_production_map_frame', None)
    if not dorm or before is None:
        return
    owner.device.sleep(.4)
    owner.device.screenshot()
    if not owner.is_in_main() or not owner._map_view_unchanged(before, owner.device.image):
        return
    # This is still the same selected factory. A new working flag may hide
    # landmarks after dispatch; recheck its buttons without adding a layout.
    visit = getattr(owner, '_factory_visit', None)
    if not visit or visit[:3] != (city, owner.facility, index):
        return
    pair = recheck(owner, visit[3])
    if pair and pair[1]:
        fresh, _ = _visit(owner, city, index, total, owner.device.image.copy(), pair,
                          dorm['state'] == 'full')
        if fresh:
            dorm.update(fresh)


def _visit(owner, city, index, total, before, pair, allow_start):
    owner._click_searched_building(pair[1])
    owner.device.sleep(1.15)
    owner.device.screenshot()
    result = service_panel(owner, allow_start and not getattr(owner, 'defer_new_production', False))
    if result:
        result['checked_at'] = owner._time_text(datetime.now())
        logger.info(f'{city} {owner.facility} {index}/{total} 职工宿舍 {result}')
    else:
        owner.save_abnormal_screenshot('factory_dorm_unconfirmed', interval=60)
    if not owner.is_in_main() and not owner._close_panel():
        return result, None
    # 主界面按钮有时在退场动画结束前已经可见。
    for _ in range(3):
        owner.device.sleep(.3)
        owner.device.screenshot()
        if owner._map_view_unchanged(before, owner.device.image):
            current = recheck(owner, pair)
            if current[0]:
                return result, current[0]
    return result, None


def material_short(image, slot, dorm):
    """Compare this visit's confirmed stock with the cost after the native icon."""
    from module.jiangnan.production.item_icons import material_hits
    from module.jiangnan.recognition import text

    if (not isinstance(dorm, dict) or dorm.get('material') not in MATERIAL.values()
            or not isinstance(dorm.get('stock'), int) or dorm['stock'] < 0
            or getattr(image, 'shape', ()) != (720, 1280, 3)):
        return False
    x = 330 if slot in (1, 3) else 715
    y = 372 if slot in (1, 2) else 594
    row = image[y:y+38, x:x+380]
    hits = material_hits(row, [dorm['material']])
    if len(hits) != 1:
        return False
    left = hits[0].box[2]
    if row.shape[1]-left < 16:
        return False
    value, confidence = text.read_scored([row[:, left:left+90]])[0]
    return confidence >= .90 and value.isdecimal() and int(value) > dorm['stock']


def powder_cost(owner, slot):
    """只读粟米与花瓣图标之间的城市物资数量。"""
    x = 330 if slot in (1, 3) else 715
    y = 372 if slot in (1, 2) else 594
    previous = None
    for _ in range(2):
        row = owner.device.image[y:y+38, x:x+380]
        from module.jiangnan.production.item_icons import material_hits
        hits = material_hits(row, ('粟米', '花瓣'))
        if [h.name for h in hits] != ['粟米', '花瓣']:
            return None
        left, right = x + hits[0].box[2], x + hits[1].box[0]
        if not 20 <= right-left <= 92:
            return None
        value = owner._printing_text((left+1, y, right-1, y+38), 'POWDER_MILLET').strip()
        if not value.isdecimal() or not int(value) or abs(right-left - 16*len(value) - 18) > 8:
            return None
        if previous == value:
            return {'粟米': int(value)}
        previous = value
        owner.device.sleep(.2)
        owner.device.screenshot()
    return None
