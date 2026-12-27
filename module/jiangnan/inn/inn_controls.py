"""Visual controls shared by the inn cooking and diner workflows."""

import cv2
import numpy as np

from module.base.button import Button
from module.base.template_peak import template_peak
from module.jiangnan.inn.inn_map import locate_inn_view, map_to_screen
from module.logger import logger


def template(name):
    from module.jiangnan.recognition.icon_library import ui_icon
    return ui_icon(name)


def match(image, name, region, threshold=0.89, scale=1):
    if image is None or image.shape[:2] != (720, 1280):
        return None
    x1, y1, x2, y2 = region
    from module.jiangnan.recognition import text as labels
    key = 'inn/gameplay/' + name
    if name == 'cook_one':
        from module.jiangnan.recognition.controls import action
        buttons = [(x+6, y+4, x+120, y+40) for x, y, _, _ in
                   action(image, region, [(125, 44), (127, 45)])]
        return labels.locate(image, key, buttons[0]) if len(buttons) == 1 else None
    if key in labels.LABELS:
        return labels.locate(image, key, region, scale)
    reference = template(name)
    if scale != 1:
        reference = cv2.resize(reference, None, fx=scale, fy=scale)
    h, w = reference.shape[:2]
    x1, y1, x2, y2 = max(0, x1), max(0, y1), min(1280, x2), min(720, y2)
    if y2-y1 < h or x2-x1 < w:
        return None
    roi = image[y1:y2, x1:x2]
    score, (x, y) = template_peak(cv2.cvtColor(reference, cv2.COLOR_RGB2GRAY),
                                  cv2.cvtColor(roi, cv2.COLOR_RGB2GRAY))
    if score < threshold or np.abs(roi[y:y+h, x:x+w].astype(np.int16)-reference).mean() > 28:
        return None
    return x+x1, y+y1, x+x1+w, y+y1+h


def inn_foundation_option(image):
    layout = match(image, 'inn_layout', (238, 248, 429, 393), 0.92)
    if not layout:
        return None
    x, y = layout[:2]
    area = (x+96, y-14, x+188, y+135)
    for selected, name in ((True, 'inn_foundation_on'), (False, 'inn_foundation_off')):
        button = match(image, name, area, 0.92)
        if button:
            return selected, button
    return None


def inn_sign(image):
    from module.jiangnan.recognition.text import read_lines
    if image is None or image.shape[:2] != (720, 1280):
        return None
    flag = image[485:632, 8:142]
    rows = read_lines([flag[:73], flag[73:]])
    return (8, 485, 142, 632) if [row[0] for row in rows] == ['金陵', '客栈'] else None


def inn_drag_path(image, dx, dy, excluded, location=None):
    """Project the interactive locations and avoid their full touch corridors."""
    distance = float(np.hypot(dx, dy))
    if distance < 1:
        return None
    obstacles = []
    if location is not None:
        from module.jiangnan.inn.inn_diners import TABLES
        from module.jiangnan.inn.inn_goods import COUNTER_MAP_POINT
        from module.jiangnan.inn.inn_cooking import CHEF_POINT
        scale = location.get('scale', 1)
        for point in (*TABLES, COUNTER_MAP_POINT, CHEF_POINT):
            x, y = map_to_screen(location, point)
            obstacles.append((x-74/scale, y-174/scale, x+74/scale, y+49/scale))
    candidates = []
    for y in (170, 225, 245, 325, 405, 485, 520, 535):
        for x in (175, 325, 475, 625, 775, 925, 1065, 1115):
            if (x, y) in excluded:
                continue
            fraction = 1.0
            if dx:
                fraction = min(fraction, ((1132 if dx > 0 else 148)-x)/dx)
            if dy:
                fraction = min(fraction, ((548 if dy > 0 else 155)-y)/dy)
            if fraction*distance < min(30, distance):
                continue
            if any(l <= x <= r and t <= y <= b for l, t, r, b in obstacles):
                continue
            patch = image[y-12:y+13, x-12:x+13]
            if patch.shape == (25, 25, 3) and patch.any():
                candidates.append((-fraction, abs(x-640)+abs(y-370), x, y))
    if not candidates:
        return None
    negative_fraction, _, x, y = min(candidates)
    return (x, y), (int(round(x-negative_fraction*dx)), int(round(y-negative_fraction*dy)))


def reward_accept(image, kind):
    button = match(image, 'accept', (476, 507, 810, 603), 0.94)
    if not button and kind in ('diner', 'cooking'):
        # Both reward types can use the wide 收下 button. Still require
        # their own title/border below and a fresh match before clicking.
        from module.jiangnan.recognition import text as labels
        area = labels.locate(image, 'controls/reward_take_button', (470, 505, 810, 605))
        if area:
            x, y, right, bottom = area
            button = (x+75, y+10, right-75, bottom-10)
    if not button:
        return None
    if kind == 'cooking':
        title = match(image, 'cook_reward', (548, 139, 739, 204), 0.93)
    elif kind == 'food_god':
        title = (food_god_final_reward(image)
                 or match(image, 'food_god_order_reward', (536, 144, 740, 204), 0.92))
    else:
        title = match(image, 'diner_reward_card', (440, 122, 840, 159), 0.87)
        if not title:
            # Single-card rewards center the card; the same parchment border applies.
            title = match(image, 'diner_reward_card', (340, 122, 940, 159), 0.83)
    return button if title else None


def food_god_final_reward(image):
    return match(image, 'food_god_final_reward', (340, 142, 944, 204), 0.92)


def read_lines(image, areas, alphabet=None):
    from module.jiangnan.recognition.text import read_consensus
    crops = [cv2.copyMakeBorder(image[y1:y2, x1:x2], 6, 6, 8, 8, cv2.BORDER_REPLICATE)
             for x1, y1, x2, y2 in areas]
    return read_consensus(crops, cand_alphabet=alphabet)


class InnControls:
    MAX_DRAGS = 6
    PAN_HOLD = 0.10
    PAN_SETTLE = 0.22
    PAN_RESPONSE = 0.75  # Observed camera displacement per pixel of touch movement.
    PAN_SPEED = 2500  # Touch pixels per second.

    @classmethod
    def pan_duration(cls, start, end):
        distance = float(np.hypot(end[0]-start[0], end[1]-start[1]))
        return round(max(distance / cls.PAN_SPEED, 0.16), 2)

    def __init__(self, inn):
        self.inn, self.config = inn, inn.config

    def _capture(self):
        self.inn.device.screenshot()
        return not self.inn.handle_network_timeout_popup()

    def _main(self):
        return (not self.inn.is_inn_exit_confirm() and self.inn.is_in_inn()
                and match(self.inn.device.image, 'main_spice', (997, 641, 1081, 707)) is not None)

    def _scene(self):
        if not self._main():
            return None
        try:
            return locate_inn_view(self.inn.device.image)
        except (OSError, ValueError, cv2.error):
            return None

    def _click(self, area, name):
        self.inn.device.click(Button(area=(), color=(), button=area, name=name))

    def _position(self, point, name, ready=None, aim=None):
        excluded = set()
        previous = None
        path = None
        stagnant = 0
        for attempt in range(self.MAX_DRAGS+1):
            if not self._capture():
                return None
            location = self._scene()
            if location is None:
                return None
            x, y = map_to_screen(location, point)
            if previous is not None:
                moved = float(np.hypot(x-previous[0], y-previous[1]))
                logger.info(f'{name}: moved={moved:.1f}px, target=({x:.0f},{y:.0f})')
                if moved < 8:
                    stagnant += 1
                    excluded.add(path[0])
                else:
                    stagnant = 0
                    excluded.clear()
            target_visible = ready(location, x, y) if ready else (160 <= x <= 1120 and 120 <= y <= 520)
            if target_visible:
                return location
            if attempt == self.MAX_DRAGS or stagnant >= 2:
                break
            if aim:
                target_x, target_y = aim(location, x, y)
            else:
                target_x, target_y = np.clip(x, 300, 980), np.clip(y, 210, 455)
            dx = round(np.clip((target_x-x)/self.PAN_RESPONSE, -750, 750))
            dy = round(np.clip((target_y-y)/self.PAN_RESPONSE, -375, 375))
            path = inn_drag_path(self.inn.device.image, dx, dy, excluded, location)
            if path is None:
                break
            previous = x, y
            duration = self.pan_duration(*path)
            self.inn.jiangnan_drag(*path, name=name, hold_duration=self.PAN_HOLD, swipe_duration=duration)
            self.inn.device.sleep(self.PAN_SETTLE)
        logger.warning(f'{name}: could not position map point {point}')
        return None

    def _wait(self, detect, frames=14, interval=0.3, *, early=False):
        # Front-load passive observations only. Keep the full sleep budget
        # and the normal spacing for subsequent confirmations.
        from module.jiangnan.core.frame import transition_delays
        delays = transition_delays(interval)
        for _ in range(frames + int(early)):
            self.inn.device.sleep(next(delays) if early else interval)
            if not self._capture():
                return None
            value = detect(self.inn.device.image)
            if value is not None:
                return value
        return None

    def _wait_main(self):
        consecutive = 0

        def detect(_):
            nonlocal consecutive
            consecutive = consecutive+1 if self._main() else 0
            return True if consecutive >= 2 else None

        return bool(self._wait(detect))

    def _close_panel(self, name):
        # The parchment panels close by tapping the clear margin beside them.
        self._click((1142, 530, 1154, 541), name)
        return self._wait_main()

    def _accept_reward(self, kind, first):
        # Reward cards can still slide after the button first becomes legible.
        # Wait for consecutive stable frames, never repeat the accept tap.
        previous = first
        attempts = {'diner': 16, 'cooking': 6}.get(kind, 1)
        for attempt in range(attempts):
            self.inn.device.sleep(0.25)
            if not self._capture():
                return False
            fresh = reward_accept(self.inn.device.image, kind)
            if fresh and previous and max(abs(a-b) for a, b in zip(previous, fresh)) <= 6:
                self._click(fresh, 'INN_'+kind.upper()+'_ACCEPT')
                return True
            logger.info(f'客栈奖励复核 {kind} 第{attempt+1}次，上一帧={previous}，当前帧={fresh}')
            previous = fresh
        return False
