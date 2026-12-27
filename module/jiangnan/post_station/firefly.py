"""Timed 流萤 challenge in the 1280x720 station view."""
import cv2
import numpy as np

from module.jiangnan.recognition.icon_library import screenshot_template


def _matches(image, name, x, y, pad=3, threshold=.85):
    ref = screenshot_template('post_station', 'firefly_' + name)
    h, w = ref.shape[:2]
    roi = image[y-pad:y+h+pad, x-pad:x+w+pad]
    score, (u, v) = cv2.minMaxLoc(cv2.matchTemplate(roi, ref, cv2.TM_CCOEFF_NORMED))[1::2]
    return score >= threshold and np.mean(cv2.absdiff(roi[v:v+h, u:u+w], ref)) < 28


def challenge_state(image):
    if not _matches(image, 'title', 213, 72):
        return None
    if _matches(image, 'start', 599, 509):
        return 'start'
    # The initial 3,2,1 countdown also covers the red button. Only tap
    # when the separate remaining-time label and a positive digit are visible.
    if not _matches(image, 'timer', 604, 165):
        return 'waiting'
    if _matches(image, 'zero', 767, 171, 1):
        return 'finished'
    red = cv2.inRange(image[410:447, 678:721], (115, 15, 10), (205, 98, 90))
    if cv2.countNonZero(red) > 850 and any(
            _matches(image, n, 767, 171, 1) for n in ('3', '2', '1')):
        return 'active'
    return 'waiting'


def firefly_reward(image):
    # The large floating reward is distinct from both the tiny bubble icon
    # and the moving green particles on the map.
    ref = screenshot_template('post_station', 'firefly_reward')
    yellow = cv2.inRange(image, (228, 207, 45), (255, 255, 159))
    for x, y, w, h, area in cv2.connectedComponentsWithStats(yellow)[2][1:]:
        if area < 800 or w < 48 or h < 48:
            continue
        roi = image[max(0, y-20):y+h+20, max(0, x-20):x+w+20]
        if min(roi.shape[:2]) < 60:
            continue
        score, (u, v) = cv2.minMaxLoc(cv2.matchTemplate(roi, ref, cv2.TM_CCOEFF_NORMED))[1::2]
        if score >= .72 and np.mean(cv2.absdiff(roi[v:v+60, u:u+60], ref)) < 22:
            return True
    return False
