"""Daily task controls from native UI sprites and recognized text."""
import cv2
import numpy as np

from module.jiangnan.recognition import text
from module.jiangnan.recognition.icon_library import ui_icon


TASK_ENTRY = (932, 588, 983, 644)
PANEL = (335, 72, 369, 252)
DAILY_TITLE = (677, 69, 805, 103)
CLAIM = (1010, 570, 1077, 632)


def _valid(image):
    return image is not None and image.shape == (720, 1280, 3)


def _match(image, name, search):
    if not _valid(image):
        return None
    left, top, right, bottom = search
    icon = ui_icon(name)
    h, w = icon.shape[:2]
    scores = cv2.matchTemplate(image[top:bottom, left:right], icon, cv2.TM_CCOEFF_NORMED)
    _, score, _, (dx, dy) = cv2.minMaxLoc(scores)
    x, y = left + dx, top + dy
    if score >= .90 and cv2.absdiff(image[y:y+h, x:x+w], icon).mean() < 25:
        return x, y, x+w, y+h


def _near(area, margin=5):
    x1, y1, x2, y2 = area
    return x1-margin, y1-margin, x2+margin, y2+margin


def task_entry(image):
    """Find the book icon in the main navigation; exclude dimmed modal pages."""
    found = _match(image, 'main_task', (780, 550, 1190, 710))
    if found:
        x, y = found[:2]
        return x-8, y+4, x+43, y+60
    return None


def reward_prompt(image):
    """Yan's portrait and red marker above a visible task entry."""
    entry = task_entry(image)
    if entry is None:
        return None
    face = _match(image, 'task_face', (790, 390, 1190, 575))
    if face is None:
        return None
    x1, y1, x2, y2 = face
    if _marker(image, x1, y1) is None:
        return None
    if abs((entry[0]+entry[2])/2 - (x1+x2)/2) > 95:
        return None
    return entry


def prompt_kind(image):
    """Notice the same portrait changing from a red 'new' label to a tick."""
    face = _match(image, 'task_face', (790, 390, 1190, 575))
    if face is None:
        return None
    return _marker(image, *face[:2])


def _marker(image, x, y):
    actual = image[y+40:y+88, x+20:x+74]
    expected = ui_icon('task_tick')
    if actual.shape != expected.shape:
        return None
    if cv2.matchTemplate(actual, expected, cv2.TM_CCOEFF_NORMED)[0, 0] >= .40:
        return 'claim'
    label = text.read_lines([actual[:, 11:]], {'新'})[0][0]
    return 'new' if label else None


def task_panel(image):
    if _valid(image):
        rail = text.horizontal_line(image[72:224, 335:369], 4)
        if text.read_lines([rail])[0][0] == '任务列表':
            return PANEL
    return None


def _claim_slot(image):
    if task_panel(image) is None:
        return None
    # The group title may show progress instead of 每日任务. Check both
    # lines of the button at the two known vertical positions.
    lines = [image[69:103, 677:805]]
    lines.extend(image[y:y+31, 1010:1077] for y in (570, 601, 632))
    title, first, second, third = [word for word, _ in text.read_lines(lines)]
    if not title or (title != '每日任务' and '/' not in title):
        return None
    if (first, second) == ('一键', '领取'):
        return image[568:635, 1008:1080]
    if (second, third) == ('一键', '领取'):
        return image[594:661, 1013:1079]
    return None


def daily_page(image):
    return _claim_slot(image) is not None


def claim_state(image):
    slot = _claim_slot(image)
    if slot is not None:
        from module.jiangnan.recognition.controls import state
        enabled = state(slot, square=True)
        if enabled is not None:
            return 'available' if enabled else 'done'
    return 'unknown'


def reward_take(image):
    if _valid(image):
        found = text.locate(image, 'controls/reward_take_button', (498, 513, 782, 602))
        if found:
            x1, y1, x2, y2 = found
            from module.jiangnan.recognition.controls import state
            if state(image[y1:y2, x1:x2]) is True:
                return found
    return None
