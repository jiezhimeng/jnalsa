"""Batch diners: identify each table bubble and use its readiness checkmark."""
from datetime import timedelta
from functools import lru_cache
import re

import cv2
import numpy as np

from module.base.template_peak import template_peak
from module.jiangnan.recognition.item_match import CARGO, identify
from module.jiangnan.inn.inn_controls import InnControls, match, read_lines, reward_accept, template
from module.jiangnan.inn.inn_cooking import food_god_panel
from module.jiangnan.inn.inn_food_god import InnFoodGod
from module.jiangnan.inn.inn_map import map_to_screen
from module.jiangnan.inn.inn_schedule import (
    DINERS_BATCH, DINERS_GROUP, INN_GROUP, diner_batch_due, food_god_resume, inn_now, pause_status, time_text,
)
from module.jiangnan.inn.inn_spice import InnSpice, RESERVE, REWARD_SPACE, SPICES, diner_reward_spices
from module.jiangnan.inn.inn_workflow import InnFeatureResult
from module.logger import logger


# 当前客栈布局中的六张桌子，坐标属于全景地图，不能直接用于屏幕点击。
# 每次拖动后都重新用建筑定位，再投影到当前屏幕；人物和气泡不参与地图定位。
# 如果以后玩家移动了桌子，应重新标注这里，而不是放宽气泡匹配去猜位置。
TABLES = ((1320, 1570), (1667, 1510), (1629, 1725),
          (1938, 1640), (1935, 1877), (1743, 1207))
WAITING_FOR_STOCK = 'waiting_stock'
SHORTAGE = 'resource_shortage'


@lru_cache(maxsize=8)
def _template(name):
    from module.jiangnan.recognition.icon_library import ui_icon
    return cv2.cvtColor(ui_icon(name), cv2.COLOR_RGB2GRAY)


@lru_cache(maxsize=1)
def _bubble_rim():
    # Follow the native outline, excluding the changing food and reward mark.
    gray = _template('bubble')
    rim = cv2.dilate(np.uint8(gray < 110), np.ones((7, 7), np.uint8))
    return gray, rim


def _match(image, name, region, threshold=0.91, permit_disabled=False):
    x1, y1, x2, y2 = region
    roi = cv2.cvtColor(image[y1:y2, x1:x2], cv2.COLOR_RGB2GRAY)
    from module.jiangnan.recognition import text as labels
    key = 'inn/diners/' + name
    if key in labels.LABELS:
        return labels.locate(image, key, region, permit_disabled=permit_disabled)
    template = _template(name)
    h, w = template.shape
    if roi.shape[0] < h or roi.shape[1] < w:
        return None
    score, (x, y) = template_peak(template, roi)
    if score < threshold:
        return None
    patch = roi[y:y+h, x:x+w]
    # 遮罩/转场中的按钮即使轮廓相同，也不允许点击。
    if not permit_disabled and np.abs(patch.astype(np.int16)-template.astype(np.int16)).mean() > 25:
        return None
    return x+x1, y+y1, x+x1+w, y+y1+h


def demand_panel(image):
    """同时确认竖排标题、赶走、给予，背景和奖励列表完全不参与匹配。"""
    if image is None or image.shape[:2] != (720, 1280):
        return None
    title = _match(image, 'request_title', (175, 40, 340, 420))
    if not title:
        return None
    expel = _match(image, 'expel', (455, 562, 725, 676))
    if not expel:
        return None
    give = _match(image, 'give', (695, 562, 965, 676), 0.86, permit_disabled=True)
    if not give:
        return None
    dx, dy = expel[0]-495, expel[1]-592
    if max(abs(title[0]-215-dx), abs(title[1]-76-dy) // 3,
           abs(give[0]-735-dx), abs(give[1]-592-dy)) > 6:
        return None
    # 库存来自该弹窗（可能是其他城市的仓库），不用当前城市缓存或资源账本。
    hit = identify(image[137+dy:237+dy, 366+dx:480+dx],
                   (('cargo', n) for n in CARGO), (92, 90, 94))
    return {'resource': hit.name if hit else None, 'demand': (483+dx, 176+dy, 750+dx, 218+dy),
            'stock': (374+dx, 238+dy, 482+dx, 273+dy),
            'expel': expel, 'give': give}


def demand_shortage(image, panel):
    from module.jiangnan.recognition.text import read_lines as read_text
    if 'demand' not in panel:
        return False
    if 'stock' not in panel or getattr(image, 'shape', ())[:2] != (720, 1280):
        return None
    demand, stock = read_text([image[t:b, l:r] for l, t, r, b in
                               (panel['demand'], panel['stock'])])
    need = re.fullmatch(r'[^0-9]+([0-9]+)个', demand[0])
    held = re.fullmatch(r'[(（]([0-9]+)[)）]', stock[0])
    if not need or not held or int(need[1]) <= 0:
        return None
    return int(held[1]) < int(need[1])


def refill_popup(image):
    from module.jiangnan.recognition.controls import state
    from module.jiangnan.assets import GRAND_CANAL_RESOURCE_SHORTAGE_CHECK
    return (getattr(image, 'shape', ())[:2] == (720, 1280)
            and GRAND_CANAL_RESOURCE_SHORTAGE_CHECK.match(image, offset=(5, 5), similarity=.88)
            and state(image[536:649, 493:784]) is True)


def can_give(image, panel):
    if getattr(image, 'shape', ())[:2] != (720, 1280):
        return False
    if demand_shortage(image, panel) is not False:
        return False
    button = _match(image, 'give', (695, 562, 965, 676))
    return button is not None and max(abs(a-b) for a, b in zip(panel['give'], button)) <= 6


def expel_duster_control(image):
    """Confirm the expulsion dialog and locate its chicken-feather duster."""
    if image is None or image.shape[:2] != (720, 1280):
        return None
    title = _match(image, 'expel_confirm_title', (520, 185, 763, 270))
    if title is None:
        return None
    dx, dy = title[0] - 553, title[1] - 207
    item = identify(image[392+dy:455+dy, 650+dx:722+dx],
                    [('bag', 'i207')], (40, 39, 41), minimum=.90, background=(164, 57, 48))
    if not item or max(abs(item.box[0]-21), abs(item.box[1]-14)) > 5:
        return None
    x, y = 666+dx, 402+dy
    from module.jiangnan.recognition.controls import reference
    button = reference('harvest_button', 225, 106)
    region = image[y+50:y+70, x+12:x+34]
    if cv2.norm(region, button[56:76, 18:40], cv2.NORM_L1) / region.size > 25:
        return None
    return (x+92, y+57, x+116, y+75), (x+152, y+6, x+215, y+46)


def expel_without_duster(image):
    if getattr(image, 'shape', ())[:2] != (720, 1280):
        return False
    title = _match(image, 'expel_confirm_title', (520, 185, 763, 270))
    if title is None:
        return False
    dx, dy = title[0] - 553, title[1] - 207
    return _match(image, 'expel_ad_icon', (749+dx, 402+dy, 798+dx, 450+dy)) is not None


def find_table_bubble(image, location, table):
    """只找指定桌子上方的完整气泡。对号、物资图标均不作为判断依据。

    mask 只保留奶白色气泡的外框，遮掉中央图案，故无需为每种物资制作模板。
    搜索区域来自实时地图投影；老板娘的矩形提示及底部菜单不在目标区域。
    """
    if image is None or image.shape[:2] != (720, 1280) or location is None:
        return None
    x, y = map_to_screen(location, table)
    scale = 1 / location['scale']
    left, top = max(100, int(x-85*scale)), max(25, int(y-195*scale))
    right, bottom = min(1175, int(x+85*scale)), min(695, int(y-50*scale))
    if right <= left or bottom <= top:
        return None
    gray = cv2.cvtColor(image[top:bottom, left:right], cv2.COLOR_RGB2GRAY)
    template, mask = _bubble_rim()
    best = None
    for adjustment in (1.0, 0.97, 1.03):
        size = scale*adjustment
        ref = cv2.resize(template, None, fx=size, fy=size)
        weights = cv2.resize(mask, (ref.shape[1], ref.shape[0]), interpolation=cv2.INTER_NEAREST)
        h, w = ref.shape
        if gray.shape[0] < h or gray.shape[1] < w:
            continue
        scores = cv2.matchTemplate(gray, ref, cv2.TM_SQDIFF_NORMED, mask=weights)
        scores[~np.isfinite(scores)] = 1
        # Reject bubbles covered by the fixed controls, keeping the strip directly above them.
        scores[max(0, 574-top-h+1):, max(0, 913-left-w+1):] = 1
        if top < 150 and left < 385 and match(image, 'diner_timer', (177, 38, 316, 91), 0.94):
            scores[:150-top, :385-left] = 1
        score, _, (bx, by), _ = cv2.minMaxLoc(scores)
        if score <= 0.075 and (best is None or score < best[0]):
            # 点击气泡中心小区域，避免触碰桌子/客人/气泡外的其他控件。
            cx, cy = left+bx+w//2, top+by+h//2
            best = score, (cx-7, cy-7, cx+7, cy+7)
    return best[1] if best else None



def bubble_checkmark(image, bubble, scale):
    """Match the red tick in its position within a previously confirmed bubble."""
    x, y = (bubble[0]+bubble[2])//2, (bubble[1]+bubble[3])//2
    left, top = x-round(8*scale), y-round(13*scale)
    right, bottom = x+round(28*scale), y+round(23*scale)
    if left < 0 or top < 0 or right > 1280 or bottom > 720:
        return None
    patch = cv2.resize(image[top:bottom, left:right], (36, 36))
    # Use the same native tick and channel projection on both inputs.
    def feature(rgb):
        return cv2.subtract(rgb[:, :, 0], rgb[:, :, 1])
    score = float(cv2.matchTemplate(feature(patch), feature(template('diner_mark')),
                                    cv2.TM_CCOEFF_NORMED).max())
    if score >= 0.72:
        return True
    return None if score >= 0.54 else False


def read_diner_countdown(image):
    if not match(image, 'diner_timer', (177, 38, 316, 91), 0.94):
        return None
    values = read_lines(image, [(132, 91, 357, 127)])
    if not values:
        return None
    text = re.sub(r'\s+', '', values[0])
    value = re.fullmatch(r'(\d{1,2})分(\d{2})秒后到达', text)
    if value:
        minutes, seconds = map(int, value.groups())
        if seconds < 60 and minutes*60+seconds <= 300:
            return minutes*60+seconds
    return None


class InnDiners(InnControls):
    def __init__(self, inn, clock=inn_now):
        super().__init__(inn)
        self.clock = clock
        self.spices = getattr(inn, 'dining_spices', None) or InnSpice(inn)

    def _get(self, field, default=None):
        return self.config.cross_get('%s.%s.%s' % (self.inn.TASK, DINERS_GROUP, field), default=default)

    def _set_follow_up(self, value):
        self.config.modified['%s.%s.FollowUp' % (self.inn.TASK, DINERS_GROUP)] = value

    @staticmethod
    def _table_in_view(location, x, y):
        scale = 1/location['scale']
        top = 150 if x <= 425 else 30
        return 160 <= x <= 1130 and top+195*scale <= y <= 570+50*scale

    def _position(self, table):
        def visible(location, x, y):
            if not 160 <= x <= 1130:
                return False
            return (self._table_in_view(location, x, y)
                    or bool(find_table_bubble(self.inn.device.image, location, table)))

        def aim(location, x, y):
            scale = 1/location['scale']
            top = 150 if x <= 425 else 30
            target_y = np.clip(y, top+225*scale, 535+50*scale)
            target_x = x if 160 <= x <= 1130 else np.clip(x, 255, 1035)
            return target_x, target_y

        return super()._position(table, 'INN_DINER_TABLE_POSITION', ready=visible, aim=aim)

    def _inspect(self, table, location=None):
        """A just-positioned map is observation one. Always refresh observation two."""
        first = None
        for frame in range(2):
            if frame or location is None:
                if not self._capture():
                    return False, None, None
                location = self._scene()
            if location is None:
                return False, None, None
            image = self.inn.device.image
            bubble = find_table_bubble(image, location, table)
            checked = bubble_checkmark(image, bubble, 1/location['scale']) if bubble else None
            if frame:
                if first[0] is None or bubble is None:
                    return first[0] is bubble, bubble, checked
                stable = max(abs(a-b) for a, b in zip(first[0], bubble)) <= 6
                return stable, bubble, checked if first[1] == checked else None
            first = (bubble, checked)
            self.inn.device.sleep(0.25)

    def _open_request(self, bubble):
        self._click(bubble, 'INN_DINER_BUBBLE')
        map_frames = 0
        still_on_map = object()

        def detect(image):
            nonlocal map_frames
            special = food_god_panel(image)
            if special is not None:
                return 'food_god', special
            ordinary = demand_panel(image)
            if ordinary is not None:
                return 'diner', ordinary
            map_frames = map_frames+1 if self._main() else 0
            return still_on_map if map_frames >= 6 else None

        result = self._wait(detect, early=True)
        return None if result is still_on_map else result

    def _request_for_table(self, table, bubble, checked):
        request = self._open_request(bubble)
        if request is not None or not self._main():
            return request, checked
        # If the tap left the map open, verify the same table again before retrying.
        stable, fresh, fresh_checked = self._inspect(table)
        if not stable or not fresh:
            return None, None
        logger.info(f'Inn diner table {table}: retrying the bubble on a fresh frame')
        return self._open_request(fresh), checked if checked == fresh_checked else None

    def _expel_with_duster(self, table):
        def confirm_options(image):
            if expel_without_duster(image):
                return WAITING_FOR_STOCK
            return expel_duster_control(image)

        control = self._wait(confirm_options)
        if control is None:
            return None
        if control == WAITING_FOR_STOCK:
            if self._capture() and expel_without_duster(self.inn.device.image):
                return WAITING_FOR_STOCK
            return None
        button, amount_area = control
        values = read_lines(self.inn.device.image, [amount_area], '0123456789()')
        amount = re.fullmatch(r'\(?([0-9]{1,5})\)?', ''.join(values[0].split())) if values else None
        if not amount:
            logger.warning('Inn diner: no confirmed chicken-feather duster available')
            return None
        if int(amount[1]) == 0:
            return WAITING_FOR_STOCK
        if not self._capture() or expel_duster_control(self.inn.device.image) != control:
            return None
        self._click(button, 'INN_DINER_EXPEL_DUSTER')
        if not self._wait_main():
            return None
        stable, bubble, _ = self._inspect(table)
        return 'expel' if stable and bubble is None else None

    def _dismiss_expel_for_stock(self, refill=False):
        # This is the same clear margin used to dismiss other diner panels.
        self._click((1142, 530, 1154, 541), 'INN_DINER_CLOSE_EXPEL_WAITING')

        def page(image):
            if refill and refill_popup(image):
                return None
            if demand_panel(image) is not None:
                return 'request'
            if self._main() and not expel_without_duster(image) and not expel_duster_control(image):
                return 'main'
            return None

        view = self._wait(page, frames=6)
        if view == 'request':
            return self._close_panel('INN_DINER_CLOSE_WAITING_STOCK')
        return view == 'main' and self._wait_main()

    def _serve(self, checked, first, table):
        if checked is None or not self._capture():
            return None
        fresh = demand_panel(self.inn.device.image)
        action = 'give' if checked else 'expel'
        if fresh is None or max(abs(a-b) for a,b in zip(first[action], fresh[action])) > 6:
            return None
        if 'resource' in first and (not first['resource'] or first['resource'] != fresh.get('resource')):
            return None
        if checked and demand_shortage(self.inn.device.image, fresh):
            return SHORTAGE if self._close_panel('INN_DINER_CLOSE_WAITING_STOCK') else None
        if checked and not can_give(self.inn.device.image, fresh):
            return None
        self._click(fresh[action], 'INN_DINER_'+action.upper())
        if checked:
            accept = self._wait(lambda image: SHORTAGE if refill_popup(image)
                                else reward_accept(image, 'diner'), frames=24, early=True)
            if accept == SHORTAGE:
                if not self._capture() or not refill_popup(self.inn.device.image):
                    return None
                logger.warning('Inn diner: resource shortage after give, dismiss without payment')
                return SHORTAGE if self._dismiss_expel_for_stock(refill=True) else None
            if accept is None:
                return None
            changes = diner_reward_spices(self.inn.device.image)
            if changes is None and self._capture() and reward_accept(self.inn.device.image, 'diner') is not None:
                changes = diner_reward_spices(self.inn.device.image)
            if not self._accept_reward('diner', accept) or not self._wait_main():
                return None
            if self.spices.adjust(changes):
                logger.info(f'Inn diner spices received: {changes}; stock={self.spices.stock.used}')
            else:
                logger.warning('Inn diner reward spices unreadable; refresh the warehouse before using the balance')
            return action
        return self._expel_with_duster(table)

    def _manage_spices(self, for_reward=False):
        if self.spices.stock is None:
            if self.spices.refresh(for_reward=for_reward) != 'main':
                return None
        elif for_reward and not self.spices.ensure_reward_space():
            return None
        return self.spices.stock

    def _unconfirmed(self, message):
        self.inn.save_abnormal_screenshot('inn_diner_unconfirmed')
        return InnFeatureResult('retry', message, self.clock()+timedelta(minutes=5),
                                keep_open=not self._main())

    def _scan(self):
        """Count seated guests from the map without opening their requests."""
        def observations(location, tables):
            image = self.inn.device.image
            visible = {}
            for table in tables:
                x, y = map_to_screen(location, table)
                if 160 <= x <= 1130:
                    bubble = find_table_bubble(image, location, table)
                    if bubble is not None or self._table_in_view(location, x, y):
                        visible[table] = bubble
            return visible

        remaining = list(TABLES)
        occupied = set()
        while remaining:
            anchor = remaining[0]
            location = self._position(anchor)
            if location is None:
                return self._unconfirmed('[食客桌位未确认]')
            first = observations(location, remaining)
            # A bubble can appear or bob during the first pair after a pan.
            # Require two consecutive stable observations before counting it.
            for _ in range(3):
                self.inn.device.sleep(0.25)
                location = self._scene() if self._capture() else None
                if location is None:
                    return self._unconfirmed('[食客桌位未确认]')
                second = observations(location, remaining)
                stable = {table for table, bubble in second.items() if table in first
                          and (first[table] == bubble or (first[table] is not None and bubble is not None
                               and max(abs(a-b) for a, b in zip(first[table], bubble)) <= 6))}
                if anchor in stable:
                    break
                first = second
            else:
                return self._unconfirmed('[食客气泡未确认]')
            occupied.update(table for table in stable if second[table] is not None)
            remaining = [table for table in remaining if table not in stable]
        # Service pops from the end. Start with occupied tables still visible
        # after scanning the last row, then pan back for the remaining ones.
        visible = observations(location, occupied)
        return sorted((table for table in TABLES if table in occupied),
                      key=lambda table: visible.get(table) is not None)

    def _request_at(self, table):
        location = self._position(table)
        if not location:
            return None
        stable, bubble, checked = self._inspect(table, location)
        return self._request_for_table(table, bubble, checked)[0] if stable and bubble else None

    def _serve_food_god(self, table, panel):
        def reopen():
            request = self._request_at(table)
            return request[1] if request and request[0] == 'food_god' else None

        outcome = InnFoodGod(self.inn, reopen, self.clock).run_order(panel)
        if outcome.state != 'done':
            return outcome
        completed = self.clock()
        group = '%s.%s' % (self.inn.TASK, INN_GROUP)
        resume = food_god_resume(self.config.cross_get(group+'.Strategy'), completed, completed)
        self.config.modified[group+'.LastFoodGodCompleted'] = time_text(completed)
        self.config.modified[group+'.FoodGodResumeAt'] = time_text(resume)
        self.config.update()
        if resume:
            return InnFeatureResult('done', outcome.status+pause_status(resume), resume, pause_dining=True)
        return outcome

    def _next_batch(self, seated):
        seconds = read_diner_countdown(self.inn.device.image)
        return diner_batch_due(self.clock(), seated, seconds)

    def _late_tables(self, visited):
        """Catch a guest who took a previously empty visible table during service."""
        if not self._capture():
            return []
        location = self._scene()
        if location is None:
            return []
        image = self.inn.device.image
        return [table for table in TABLES if table not in visited
                and find_table_bubble(image, location, table) is not None]

    def run(self, now):
        if self._get('Enable', False) is not True:
            return InnFeatureResult('pending', '[食客未启用]')
        occupied = self._scan()
        if isinstance(occupied, InnFeatureResult):
            return occupied
        use_duster = self._get('UseDuster', True) is True
        skipped = 0
        logger.info(f'Inn diner bubbles scanned: occupied={len(occupied)}, tables={occupied}')
        batch_ready = bool(occupied) and (len(occupied) >= DINERS_BATCH or self._get('FollowUp', False))
        if batch_ready:
            self._set_follow_up(True)  # Keep the remaining tables eligible if this batch stops partway.

        given = expelled = special = 0
        unresolved, pending, deferred = [], [], []
        work = list(reversed(occupied))  # The scan ends near these tables. Avoid returning across the inn.
        seated = set(occupied)
        check_late = bool(batch_ready)
        while work or check_late or (pending and deferred):
            if not work:
                if check_late:
                    check_late = False
                    work = self._late_tables(set(occupied))
                    seated.update(work)
                else:
                    work, deferred = deferred, []
                    # A food god needs spices. Revisit only earlier checked diners.
                if not work:
                    continue
            table = work.pop(0)
            location = self._position(table)
            if not location:
                return self._unconfirmed('[未能重新定位食客桌位]')
            stable, bubble, checked = self._inspect(table, location)
            if not stable:
                if not self._main():
                    return self._unconfirmed('[食客气泡未确认]')
                unresolved.append(table)
                continue
            if not bubble:
                seated.discard(table)
                continue
            request, checked = self._request_for_table(table, bubble, checked)
            if request is None:
                if self._scene() is not None:
                    unresolved.append(table)
                    continue
                return self._unconfirmed('[未确认食客需求]')
            kind, panel = request
            if kind == 'food_god':
                outcome = self._serve_food_god(table, panel)
                if outcome.keep_open or outcome.pause_dining or outcome.state == 'retry':
                    return outcome
                if outcome.state == 'done':
                    special += 1
                    seated.discard(table)
                else:
                    pending.append((table, outcome))
                continue
            shortage = demand_shortage(self.inn.device.image, panel)
            if shortage is None:
                return self._unconfirmed('[未确认食客需求及库存]')
            if shortage:
                logger.info(f'Inn diner table {table}: stock insufficient')
                # A conflicting tick is not permission to expel a guest.
                if checked is not False:
                    if not self._close_panel('INN_DINER_CLOSE_WAITING_STOCK'):
                        return self._unconfirmed('[未确认关闭待补货的食客需求]')
                    skipped += int(batch_ready)
                    continue
            elif checked is not True and can_give(self.inn.device.image, panel):
                checked = True
            if not batch_ready and not (pending and checked is True):
                if not self._close_panel('INN_DINER_CLOSE_WAITING_BATCH'):
                    return self._unconfirmed('[未确认关闭食客需求]')
                if checked is True:
                    deferred.append(table)
                continue
            if checked is None:
                if not self._close_panel('INN_DINER_CLOSE_UNCERTAIN'):
                    return self._unconfirmed('[未确认关闭食客需求]')
                unresolved.append(table)
                continue
            if not checked and not use_duster:
                if not self._close_panel('INN_DINER_CLOSE_WAITING_STOCK'):
                    return self._unconfirmed('[未确认关闭待补货的食客需求]')
                skipped += 1
                continue
            stock = self.spices.stock
            if checked and (stock is None or stock.capacity-stock.used < REWARD_SPACE):
                if not self._close_panel('INN_DINER_CLOSE_FOR_SPICES'):
                    return self._unconfirmed('[未确认关闭食客需求]')
                stock = self._manage_spices(for_reward=True)
                if stock is None or stock.capacity-stock.used < REWARD_SPACE:
                    return self._unconfirmed('[食客给予前未确认香料仓库容量]')
                work.insert(0, table)
                continue
            result = self._serve(checked, panel, table)
            if result is None:
                return self._unconfirmed('[食客操作或奖励未确认]')
            if result == SHORTAGE:
                skipped += 1
                continue
            if result == WAITING_FOR_STOCK:
                use_duster = False  # Recheck availability on the next visit.
                skipped += 1
                logger.info(f'Inn diner table {table}: no duster option; wait for requested stock')
                if not self._dismiss_expel_for_stock():
                    return InnFeatureResult('pending', '[食客等待调运补货]',
                                            self.clock()+timedelta(minutes=5), return_to_city=True)
                continue
            given += result == 'give'
            expelled += result == 'expel'
            seated.discard(table)
            logger.info(f'Inn diner table {table}: {result} confirmed')

        if given and pending:
            for index, (table, _) in enumerate(pending):
                request = self._request_at(table)
                if request is None:
                    continue
                if request[0] != 'food_god':
                    if not self._close_panel('INN_DINER_CLOSE_CHANGED_REQUEST'):
                        return self._unconfirmed('[未确认关闭食客需求]')
                    continue
                outcome = self._serve_food_god(table, request[1])
                if outcome.keep_open or outcome.pause_dining or outcome.state == 'retry':
                    return outcome
                if outcome.state == 'done':
                    special += 1
                    seated.discard(table)
                pending[index] = (table, outcome)

        available = ()
        if given:
            stock_after_rewards = self.spices.stock or self._manage_spices()
            if stock_after_rewards is None:
                return self._unconfirmed('[食客奖励后未确认香料仓库]')
            available = tuple(name for name, amount in zip(SPICES, stock_after_rewards.amounts)
                              if amount > RESERVE)
        next_run = self._next_batch(len(seated))
        status = '[食客已处理][给予%d，赶走%d][完成食神%d]' % (given, expelled, special)
        outstanding = [result.next_run for _, result in pending if result.state == 'pending']
        self._set_follow_up(bool(skipped or (unresolved and batch_ready)))
        if unresolved:
            logger.warning(f'Inn diner tables not confirmed: {unresolved}')
            retry_at = min([next_run, self.clock()+timedelta(seconds=60), *outstanding])
            return InnFeatureResult('pending', status+'[有%d桌待确认，提前复查]' % len(unresolved), retry_at,
                                    reward_spices_available=available)
        if outstanding:
            return InnFeatureResult('pending', status+'[食神缺料，提前复查]', min(next_run, *outstanding),
                                    reward_spices_available=available)
        if skipped:
            return InnFeatureResult('pending', status+'[跳过%d桌，等待补货]' % skipped,
                                    min(next_run, self.clock()+timedelta(minutes=5)),
                                    reward_spices_available=available)
        if not batch_ready and not given:
            special_status = '[已完成食神%d位]' % special if special else ''
            return InnFeatureResult('pending', special_status+'[已有%d位食客][等待凑齐4位]' % len(seated),
                                    next_run, reward_spices_available=available)
        return InnFeatureResult('done', status, next_run, reward_spices_available=available)
