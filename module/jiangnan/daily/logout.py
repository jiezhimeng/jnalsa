"""One-shot account logout, independent of scheduler and login recovery."""
import time

import cv2

from module.jiangnan.core import gestures
from module.base.button import Button
from module.exception import RequestHumanTakeover
from module.jiangnan.core.app import JiangnanApp
from module.logger import logger


def _find(image, name, region):
    from module.jiangnan.recognition import text as labels
    from module.jiangnan.recognition.icon_library import ui_icon
    key = 'daily/logout/' + name
    if key in labels.LABELS:
        return labels.locate(image, key, region)
    left, top, right, bottom = region
    pattern = cv2.cvtColor(ui_icon('menu_more' if name == 'more' else name), cv2.COLOR_RGB2GRAY)
    scores = cv2.matchTemplate(image[top:bottom, left:right], pattern, cv2.TM_CCOEFF_NORMED)
    _, score, _, (dx, dy) = cv2.minMaxLoc(scores)
    x, y = left + dx, top + dy
    if name == 'more' and score >= .90:
        return x, y, x+59, y+24
    if name == 'account' and score >= .82:
        caption = image[y+55:y+77, x-3:x+59]
        if labels.read_lines([caption], {'账户'})[0][0]:
            return x-3, y-6, x+59, y+77
    return None


def detect_logout_screen(image):
    """Return the next control and its rectangle, scaled to the input frame."""
    if image is None or image.ndim != 3 or image.shape[2] < 3:
        return None, None
    height, width = image.shape[:2]
    if height < 360 or width < 640:
        return None, None
    normalized = image if (width, height) == (1280, 720) else cv2.resize(image, (1280, 720))
    gray = cv2.cvtColor(normalized[:, :, :3], cv2.COLOR_RGB2GRAY)

    def result(state, rect):
        return state, tuple(round(value * (width / 1280 if i % 2 == 0 else height / 720))
                            for i, value in enumerate(rect)) if rect else None

    if _find(gray, 'settings_title', (190, 55, 315, 245)):
        region = (710, 245, 1080, 670)
        logout = _find(gray, 'logout', region)
        if logout:
            return result('logout', logout)
        if _find(gray, 'return', (940, 65, 1085, 130)):
            return 'scroll_account', None
        account = _find(gray, 'account', (205, 245, 300, 355))
        if account:
            return result('account', account)
        return None, None
    settings = _find(gray, 'settings', (1165, 385, 1260, 550))
    if settings:
        return result('settings', settings)
    more = _find(gray, 'more', (1170, 595, 1275, 680))
    if more:
        return result('more', more)
    return None, None


class JiangnanLogout(JiangnanApp):
    def run(self, timeout=30):
        logger.hr('JIANGNAN LOGOUT', level=0)
        self.device.screenshot()
        state, _ = detect_logout_screen(self.device.image)
        if state in (None, 'more'):
            if not self.ensure_ready():
                raise RequestHumanTakeover('Cannot reach city main page for logout')
        deadline = time.monotonic() + timeout
        attempts = {}
        while time.monotonic() < deadline:
            self.device.screenshot()
            state, rect = detect_logout_screen(self.device.image)
            if state == 'logout':
                self.device.click(Button(area=rect, color=(), button=rect, name='LOGOUT_ACCOUNT'))
                # Do not run startup handlers here: they would log back in.
                self.device.sleep(10.0)
                self.device.app_stop()
                logger.info('Jiangnan account logged out; game closed')
                return True
            if state is not None:
                attempts[state] = attempts.get(state, 0) + 1
                if attempts[state] > 3:
                    break
                if state == 'scroll_account':
                    height, width = self.device.image.shape[:2]
                    x = int(width * 0.7)
                    gestures.move(self.device, (x, int(height * 0.8)), (x, int(height * 0.35)),
                                  name='SWIPE', swipe=0.5)
                else:
                    self.device.click(Button(area=rect, color=(), button=rect,
                                             name='LOGOUT_' + state.upper()))
            self.device.sleep(1.0)
        self.save_abnormal_screenshot('logout_control_not_found')
        raise RequestHumanTakeover('Logout control not found; game left open for inspection')


def run_logout(config_name):
    return JiangnanLogout(config_name).run()
