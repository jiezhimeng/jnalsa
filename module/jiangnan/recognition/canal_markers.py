"""Projected native canal markers and sails at the map camera scale."""
from functools import lru_cache

import cv2
import numpy as np

from module.jiangnan.recognition.icon_library import screenshot_template, sprite, ui_icon


def destinations(image):
    ref = ui_icon('canal_point')
    # Shores can occlude the lower arc. Score each visible half independently.
    roi = cv2.copyMakeBorder(image, 15, 15, 22, 22, cv2.BORDER_REPLICATE)
    def match(y1, y2):
        return cv2.matchTemplate(roi[y1:len(image)+y2, 4:-4],
                                 ref[y1:y2, 4:-4], cv2.TM_CCOEFF_NORMED)
    scores = np.maximum(match(3, 15), match(15, 27))
    peaks = (scores >= .73) & (scores == cv2.dilate(scores, np.ones((13, 23), np.uint8)))
    for y, x in zip(*np.where(peaks)):
        if y >= len(image) or x >= image.shape[1]:
            continue
        patch = roi[y:y+30, x:x+44]
        # Require a coherent mark at its centre. A strongly matching entire
        # pictogram may be rendered at a different map exposure.
        if min(cv2.norm(patch[i:i+9, 6:-6], ref[i:i+9, 6:-6], cv2.NORM_L1)
               for i in (6, 15)) / (9*32*3) <= 12:
            yield int(x), int(y)


@lru_cache(None)
def sails():
    result = []
    for key in ('sail_left', 'sail_right'):
        # Preserve the atlas origin through resizing before trimming transparent margins.
        rgba = cv2.resize(sprite('ui', key), None, fx=.2455, fy=.2455, interpolation=cv2.INTER_AREA)
        x, y, w, h = cv2.boundingRect(np.uint8(rgba[:, :, 3] > 80))
        patch = rgba[y:y+h, x:x+w].astype(np.float32)
        water = np.float32((109, 158, 150))
        ref = np.uint8((patch[:, :, :3]-water)*patch[:, :, 3:]/255+water)
        result.extend((ref, cv2.flip(ref, 1)))
        if key == 'sail_right':
            # A furled sail has a narrower projection above the same hull.
            narrow = cv2.resize(ref, (22, 55))
            result.extend((narrow, cv2.flip(narrow, 1)))
    return result


@lru_cache(None)
def cargo_hulls():
    # The loaded ship's rigging overlaps the dock. Only the hull and
    # stacked cargo are reliably visible, even with the sails furled.
    hull = screenshot_template('logistics/grand_canal', 'occupied_cargo_hull')
    return hull, cv2.flip(hull, 1)


def _wooden_hull_at(image, cx, cy):
    """Secondary check only after a registered partial sail match."""
    hull = image[max(0, cy-6):cy+7, max(0, cx-30):cx+30]
    if hull.shape[:2] != (13, 60):
        return False
    contrast = np.subtract(hull[:, :, 0], hull[:, :, 2], dtype=np.int16)
    return np.count_nonzero(contrast > 32) >= 468  # 60% of 13 x 60


def covered(image, cx, cy):
    for ref in sails():
        h, w = ref.shape[:2]
        x, y = max(0, cx-w//2-22), max(0, cy-h-25)
        roi = image[y:cy+9, x:cx+w//2+22]
        if roi.shape[0] < h or roi.shape[1] < w:
            continue
        threshold = .48 if w == 22 else .425
        _, score, _, (u, v) = cv2.minMaxLoc(cv2.matchTemplate(roi, ref, cv2.TM_CCOEFF_NORMED))
        if score < threshold:
            # A dock crossing the lower rigging can spoil the whole-sail
            # match. Require the upper sail at the same registered position.
            if w != 36 or score < .37 or abs(x+u+w//2-cx) > 14 or abs(y+v+h-cy) > 10:
                continue
            top = roi[max(0, v-2):v+52, max(0, u-2):u+w+2]
            if cv2.minMaxLoc(cv2.matchTemplate(top, ref[:50], cv2.TM_CCOEFF_NORMED))[1] < .44:
                continue
            # Also require a broad wooden hull across the projected dot.
            if not _wooden_hull_at(image, cx, cy):
                continue
        # The exit arrow can resemble a folded sail. Never skip a node on
        # evidence coming from a navigation button drawn above the map.
        sx, sy = x + u + w // 2, y + v + h // 2
        if sx >= 750 and sy >= 555:
            from module.jiangnan.recognition.controls import navigation
            if any(l <= sx < l+bw and t <= sy < t+bh for l, t, bw, bh in navigation(image)):
                continue
        return True
    roi = image[max(0, cy-34):cy+22, max(0, cx-54):cx+54]
    for hull in cargo_hulls():
        h, w = hull.shape[:2]
        if roi.shape[0] >= h and roi.shape[1] >= w:
            if cv2.minMaxLoc(cv2.matchTemplate(roi, hull, cv2.TM_CCOEFF_NORMED))[1] >= .82:
                return True
    return False
