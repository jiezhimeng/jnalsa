"""Recognize login controls independently of the animated title scenery."""
import time

import cv2
import numpy as np

from module.base.button import Button
from module.exception import RequestHumanTakeover
from module.jiangnan.recognition import text as labels
from module.logger import logger


def _find_control(image, name, region, similarity=0.91, color_tolerance=32):
    x1, y1, x2, y2 = region
    search = image[y1:y2, x1:x2, :3]
    key = 'daily/login/' + name
    if key in labels.LABELS:
        return labels.locate(image, key, region)
    from module.jiangnan.recognition.icon_library import ui_icon
    template = ui_icon(name)
    if search.shape[0] < template.shape[0] or search.shape[1] < template.shape[1]:
        return None
    search_gray = cv2.cvtColor(search, cv2.COLOR_RGB2GRAY)
    template_gray = cv2.cvtColor(template, cv2.COLOR_RGB2GRAY)
    scores = cv2.matchTemplate(search_gray, template_gray, cv2.TM_CCOEFF_NORMED)
    _, score, _, (x, y) = cv2.minMaxLoc(scores)
    if score < similarity:
        return None
    patch = search[y:y + template.shape[0], x:x + template.shape[1]]
    # A dimmed login form behind an authorization overlay is not clickable.
    if np.abs(patch.astype(np.int16) - template.astype(np.int16)).mean() > color_tolerance:
        return None
    return (x + x1, y + y1, x + x1 + template.shape[1], y + y1 + template.shape[0])


def restart_update_required(image):
    """Identify the in-game mandatory restart prompt, not content download."""
    if image is None or image.shape != (720, 1280, 3):
        return False
    return bool(
        _find_control(image, 'restart_update_notice', (375, 290, 895, 395))
        and _find_control(image, 'restart_update_button', (535, 465, 760, 550))
    )


def stop_for_restart_update(owner):
    message = 'Game update requires a restart; update the game before resuming tasks'
    logger.error(message)
    save = getattr(owner, 'save_abnormal_screenshot', None)
    if callable(save):
        save('game_restart_update_required')
    raise RequestHumanTakeover(message)


def detect_login_screen(image):
    """Return (state, click rectangle) in screenshot coordinates."""
    if image is None or image.ndim != 3 or image.shape[2] < 3:
        return None, None
    height, width = image.shape[:2]
    if height < 360 or width < 640:
        return None, None
    normalized = (image if (width, height) == (1280, 720)
                  else cv2.resize(image, (1280, 720), interpolation=cv2.INTER_AREA))
    if restart_update_required(normalized):
        return 'restart_update_required', None

    def scaled(rect):
        return tuple(round(value * (width / 1280 if index % 2 == 0 else height / 720))
                     for index, value in enumerate(rect))

    # Only the content-update prompt may authorize this Continue button.
    # A generic red button or an unrelated in-game confirmation is not enough.
    if (_find_control(normalized, 'update_notice', (370, 275, 810, 345))
            and _find_control(normalized, 'update_title', (570, 165, 710, 235))):
        confirm = _find_control(normalized, 'update_continue', (520, 450, 780, 550))
        if confirm:
            return 'game_update', scaled(confirm)

    if _find_control(normalized, 'auth_loading', (550, 285, 735, 440)):
        return 'auth_loading', None
    # The heading keeps its X coordinate while the login sheet expands.
    title = _find_control(normalized, 'sms_title', (436, 148, 660, 270))
    if title:
        tap = _find_control(normalized, 'taptap', (600, 530, 790, 700))
        if tap:
            return 'taptap', scaled(tap)
        # The SMS form moves upward when social login is expanded. The
        # collapsed form's title is the anchor for its "other methods" link;
        # no scenery or transparent link background participates in matching.
        x, y = title[:2]
        if y > 195:
            return 'other_methods', scaled((x + 150, y + 392, x + 249, y + 420))
        return 'login_transition', None
    if _find_control(normalized, 'customer_service', (295, 605, 390, 710)):
        return 'game_loading', None
    caption = labels.normalize(labels.LABELS['daily/login/drawing_world'][0])
    # The loading caption can also occur outside a progress track.
    from module.jiangnan.recognition.icon_library import ui_icon

    def has_track(offset):
        # Match the brushwork on both ends even during the fade to white.
        ref = ui_icon('progress_fill')[:, offset:offset+76]
        edge = cv2.resize(ref, (76, 25))
        region = normalized[645:684, 380+offset:482+offset]
        if cv2.minMaxLoc(cv2.matchTemplate(region, edge, cv2.TM_CCOEFF_NORMED))[1] >= .62:
            return True
        # Before filling, the inner strip shows the unpainted track.
        x = 430 if not offset else 750
        patch = normalized[658:671, x:x+145]
        empty = ui_icon('progress_empty')[6:19, x-395:x-250]
        return cv2.norm(patch, empty, cv2.NORM_L1) < 22 * patch.size

    if (has_track(0) and has_track(460)
            and labels.read_lines([normalized[652:674, 600:736]], {caption})[0][0]):
        return 'game_loading', None
    return None, None


class JiangnanLogin:
    LOGIN_TIMEOUT = 120
    LOGIN_CLICK_INTERVAL = 8
    LOGIN_MAX_CLICKS = 3
    LOGIN_UPDATE_TIMEOUT = 600

    def handle_login(self):
        state, rectangle = detect_login_screen(getattr(self.device, 'image', None))
        if state == 'restart_update_required':
            stop_for_restart_update(self)
        now = time.time()
        deadline = getattr(self, '_login_deadline', 0)
        if state == 'game_update' and not getattr(self, '_login_update_active', False):
            self._login_update_active = True
            deadline = now + self.LOGIN_UPDATE_TIMEOUT
            self._login_deadline = deadline
            self._login_clicks = {}
            self._login_last_click = {}
            logger.info(f'Jiangnan content update detected; bounded wait {self.LOGIN_UPDATE_TIMEOUT}s')
        if (state == 'game_loading' and getattr(self, '_city_arrival_wait_active', False)
                and not getattr(self, '_login_update_active', False)):
            # A city transfer owns its 30s + one 45s loading budget. Let it
            # wait without starting the independent 120s authorization timer.
            self._city_loading_frame = self.device.image
            clear = getattr(self.device, 'stuck_record_clear', None)
            if callable(clear):
                clear()
            return False
        if state is None:
            if not deadline:
                return False
            # A loaded game can open signin/reward/tax before its first main
            # frame. Hand those modals back to the startup dispatcher instead
            # of consuming every frame as an authorization transition.
            game_popup = False
            for name in ('is_signin_popup', 'is_reward_popup', 'is_tax_popup'):
                detector = getattr(self, name, None)
                if callable(detector) and detector():
                    game_popup = True
                    break
            if game_popup or self.is_unobstructed_main():
                self._login_deadline = 0
                self._login_clicks = {}
                self._login_last_click = {}
                self._login_state = None
                self._login_update_active = False
                logger.info('Jiangnan login finished; game page ready')
                return False
            # Authorization may briefly replace the form with a blank frame.
            # Preserve the login wait until a fresh main frame or the deadline.
            state = 'login_transition'
        if not deadline:
            deadline = now + self.LOGIN_TIMEOUT
            self._login_deadline = deadline
            self._login_clicks = {}
            self._login_last_click = {}
        if now >= deadline:
            self._login_deadline = 0
            updating = getattr(self, '_login_update_active', False)
            self._login_update_active = False
            save = getattr(self, 'save_abnormal_screenshot', None)
            if callable(save):
                save('game_update_timeout' if updating else 'taptap_login_timeout')
            raise RequestHumanTakeover(
                f'Game content update did not finish within {self.LOGIN_UPDATE_TIMEOUT} seconds'
                if updating else f'TapTap login did not finish within {self.LOGIN_TIMEOUT} seconds'
            )

        if state != getattr(self, '_login_state', None):
            logger.info(f'Jiangnan login state: {state}')
            self._login_state = state
        if rectangle is not None:
            count = self._login_clicks.get(state, 0)
            last = self._login_last_click.get(state, float('-inf'))
            if count < self.LOGIN_MAX_CLICKS and now - last >= self.LOGIN_CLICK_INTERVAL:
                name = ('LOGIN_GAME_UPDATE' if state == 'game_update' else
                        'LOGIN_TAPTAP' if state == 'taptap' else 'LOGIN_OTHER_METHODS')
                self.device.click(Button(area=rectangle, color=(), button=rectangle, name=name))
                self._login_clicks[state] = count + 1
                self._login_last_click[state] = now
        clear = getattr(self.device, 'stuck_record_clear', None)
        if callable(clear):
            clear()
        self.device.sleep(1.0)
        return True
