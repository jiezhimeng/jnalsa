"""Visual trigger for free limited sign-in. Never select the premium row."""
import re
import time
from datetime import date

import cv2

from module.base.button import Button
from module.jiangnan.daily.task_reward_vision import task_entry, reward_take
from module.jiangnan.recognition.controls import state
from module.jiangnan.recognition.text import read_scored
from module.logger import logger


def enabled(config):
    return config.data.get('JiangnanSignin', {}).get('Scheduler', {}).get('Enable', False)


def entry(image):
    if image is None or image.shape != (720, 1280, 3):
        return None
    from module.jiangnan.recognition.icon_library import ui_icon
    # The sidebar order varies. A native tick only proposes the title crop.
    search = image[98:630, 1220:1268]
    native = ui_icon('task_tick')[2:42, 5:54]
    # The circular badge clips the corners of the tick. Match its interior
    # at native aspect ratio and align the title to the same 24px anchor.
    inner = cv2.resize(native, (21, 17), interpolation=cv2.INTER_AREA)[3:-2, 3:-3]
    candidates = []
    for size in (None, 24, 21, 27):
        tick = inner if size is None else cv2.resize(
            native, (size, size), interpolation=cv2.INTER_AREA)
        scores = cv2.matchTemplate(search, tick, cv2.TM_CCOEFF_NORMED)
        rows = (scores[:, 11:17] if size is None else scores[:, 3:14]).max(axis=1)
        for dy in (rows >= (.55 if size is None else .52)).nonzero()[0]:
            candidates.append((float(rows[dy]), int(dy) + (93 if size is None else 98)))
    if not candidates or not task_entry(image):
        return None
    # A stronger match on another activity must not hide the sign-in card.
    anchors = []
    for _, y in sorted(candidates, reverse=True):
        if all(abs(y - previous) > 8 for previous in anchors):
            anchors.append(y)
    titles = read_scored([image[y-56:y-30, 1188:1261] for y in anchors])
    for y, (word, confidence) in zip(anchors, titles):
        if word == '签到奖励' and confidence >= .94:
            return (1206, y-20, 1241, y)
    return None


def free_rows(image):
    """Locate day markers after scrolling. Gold premium cards are never actionable."""
    if image is None or image.shape != (720, 1280, 3):
        return []
    mask = cv2.inRange(image[:, 940:985], (120, 0, 0), (255, 110, 105))
    centers = []
    for x, y, width, height, _ in cv2.connectedComponentsWithStats(mask)[2][1:]:
        if not (19 <= width <= 28 and 17 <= height <= 27 and 9 <= x <= 15):
            continue
        cy = int(y + height // 2 + 36)
        if 112 <= cy <= 619:
            # Sample the blank part of the cream free card, outside its button.
            r, g, b = cv2.mean(image[cy-12:cy+12, 790:910])[:3]
            if min(r, g, b) >= 180 and max(r, g, b) - min(r, g, b) < 25:
                centers.append(cy)
    if not centers:
        return []
    crops = [image[588:641, 201:301]]
    for cy in centers:
        crops.extend([image[cy-57:cy-14, 950:1050], image[cy-22:cy+23, 933:1055]])
    tab, *labels = read_scored(crops)
    if tab[0] != '限时' or tab[1] < .93:
        return []
    rows = []
    for cy, day, button in zip(centers, labels[::2], labels[1::2]):
        if not re.fullmatch(r'第[0-9]+天', day[0]) or min(day[1], button[1]) < .93:
            continue
        active = state(image[cy-17:cy+18, 934:1054])
        if button[0] == '签到' and active is True:
            rows.append((day[0], cy, 'available'))
        elif button[0] == '已签到' and active is False:
            rows.append((day[0], cy, 'done'))
    return rows


class LimitedWatch:
    def __init__(self):
        self.pending = False
        self.next_probe = 0
        self.completed = None

    def observe(self, image):
        now = time.monotonic()
        if self.pending or self.completed == date.today() or now < self.next_probe:
            return
        self.next_probe = now + 2
        if entry(image):
            self.pending = True
            logger.info('Limited sign-in chest detected, waiting for task boundary')


def watcher(device, config):
    key = config.config_name
    if getattr(device, '_limited_profile', None) != key or not hasattr(device, '_limited_watch'):
        device._limited_profile = key
        device._limited_watch = LimitedWatch()
    return device._limited_watch


def take_area(image):
    # Boxes offer "立即打开" above "收下". Keep them unopened.
    lower = image[580:647, 498:778]
    if state(lower) is True:
        word, score = read_scored([lower])[0]
        if word == '收下' and score >= .95:
            return (580, 597, 700, 630)
    return reward_take(image)


def collect(app):
    device = app.device
    watch = watcher(device, app.config)
    watch.pending = False
    watch.next_probe = time.monotonic() + 300
    if not app.ensure_ready():
        return False
    area = entry(device.screenshot())
    if not area:
        return False
    device.click(Button(area=(), color=(), button=area, name='LIMITED_SIGNIN_ENTRY'))
    claimed_day = None
    swipes = 0
    previous = None
    for _ in range(24):
        device.sleep(.55)
        image = device.screenshot()
        take = take_area(image) if claimed_day else None
        if take:
            device.click(Button(area=(), color=(), button=take, name='LIMITED_SIGNIN_TAKE'))
            device.sleep(.6)
            continue
        rows = free_rows(image)
        if claimed_day:
            if any(day == claimed_day and status == 'done' for day, _, status in rows):
                watch.completed = date.today()
                logger.info(f'Free limited sign-in confirmed: {claimed_day}')
                device.press_back()
                device.sleep(1.2)
                return app.ui_goto_main()
            continue
        if not rows:
            continue
        # Wait for the opening animation or scroll inertia to settle.
        if rows != previous:
            previous = rows
            continue
        available = next((row for row in rows if row[2] == 'available'), None)
        if available:
            claimed_day, cy, _ = available
            device.click(Button(area=(), color=(), button=(968, cy-7, 1020, cy+8),
                                name='LIMITED_SIGNIN_FREE'))
        elif swipes < 7:
            device.swipe((700, 606), (700, 360), duration=.7, name='LIMITED_SIGNIN_SCROLL')
            swipes += 1
            previous = None
        else:
            break
    logger.warning('Limited sign-in not confirmed, defer until another prompt')
    app.save_abnormal_screenshot('limited_signin_unconfirmed')
    app.ui_goto_main()
    return False
