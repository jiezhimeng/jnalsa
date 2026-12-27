"""Shared network dialog recognition, independent of the current game page."""
import re

import cv2

from module.jiangnan.recognition.text import locate, read_consensus


class NetworkPopupInterrupted(BaseException):
    """Unwind a task to the scheduler, including broad gameplay error handlers."""


MESSAGE_AREA = (386, 276, 875, 360)
RETRY_AREA = (546, 477, 751, 539)


def network_popup_visible(image):
    if image is None or image.shape[:2] != (720, 1280):
        return False
    x1, y1, x2, y2 = MESSAGE_AREA
    return locate(image, 'controls/network_timeout_check', (x1-4, y1-4, x2+4, y2+4)) is not None


def network_retry_ready(image):
    from module.jiangnan.recognition.controls import state
    x1, y1, x2, y2 = RETRY_AREA
    return (state(image[y1:y2, x1:x2]) is True and
            locate(image, 'controls/network_retry_button', (x1-5, y1-7, x2+5, y2+7)) is not None)


def parse_retry_countdown(text):
    match = re.fullmatch(r'\s*重[试試]\s*[(（]\s*(\d{1,3})\s*[)）]\s*', str(text))
    return int(match.group(1)) if match else None


def read_retry_countdown(image):
    x1, y1, x2, y2 = RETRY_AREA
    original = image[y1:y2, x1:x2]
    enlarged = cv2.resize(original, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
    lines = read_consensus([original, enlarged])
    values = [parse_retry_countdown(line) for line in lines]
    return values[0] if len(values) == 2 and values[0] is not None and values[0] == values[1] else None
