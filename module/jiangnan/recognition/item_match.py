"""Compare transparent item artwork inside an already located UI region."""
from functools import lru_cache
from typing import NamedTuple

import cv2
import numpy as np

from module.jiangnan.core.resource import (
    WAREHOUSE_DYNAMIC_RESOURCES, WAREHOUSE_RESOURCES, WAREHOUSE_SPECIAL_RESOURCES,
)
from module.jiangnan.recognition.icon_library import sprite


CARGO = tuple(WAREHOUSE_RESOURCES + WAREHOUSE_SPECIAL_RESOURCES + WAREHOUSE_DYNAMIC_RESOURCES)


class Hit(NamedTuple):
    name: str
    score: float
    box: tuple


@lru_cache(maxsize=2048)
def artwork(group, name, size, background):
    rgba = sprite(group, name)
    alpha = rgba[:, :, 3:].astype(np.float32) / 255
    rgb = rgba[:, :, :3] * alpha + background * (1 - alpha)
    rgb = cv2.resize(rgb, (size, size), interpolation=cv2.INTER_AREA)
    mask = cv2.resize(alpha, (size, size), interpolation=cv2.INTER_AREA)
    x, y, w, h = cv2.boundingRect(np.uint8(mask > .18))
    if min(w, h) < 3:
        raise ValueError('Empty artwork: ' + name)
    ref = np.uint8(rgb[y:y+h, x:x+w])
    ref.setflags(write=False)
    return ref


def rank(region, candidates, sizes, background=180, gray=False, trim_left=0):
    """Keep the best location per item, so adjacent scales never compete."""
    if not isinstance(region, np.ndarray) or not region.size:
        return []
    if gray:
        region = cv2.cvtColor(region, cv2.COLOR_RGB2GRAY)
    height, width = region.shape[:2]
    found = []
    for group, name in candidates:
        best = None
        for size in sizes:
            ref = artwork(group, name, size, background)
            if trim_left:
                if trim_left >= ref.shape[1]:
                    continue
                ref = ref[:, trim_left:]
            h, w = ref.shape[:2]
            if h > height or w > width:
                continue
            if gray:
                ref = cv2.cvtColor(ref, cv2.COLOR_RGB2GRAY)
            _, score, _, (x, y) = cv2.minMaxLoc(cv2.matchTemplate(region, ref, cv2.TM_CCOEFF_NORMED))
            if best is None or score > best.score:
                best = Hit(name, score, (x, y, x+w, y+h))
        if best is not None:
            found.append(best)
    return sorted(found, key=lambda hit: hit.score, reverse=True)


def identify(region, candidates, sizes, minimum=.76, margin=.06, **kwargs):
    matches = rank(region, candidates, sizes, **kwargs)
    if not matches or matches[0].score < minimum:
        return None
    if len(matches) > 1 and matches[0].score - matches[1].score < margin:
        return None
    return matches[0]


def merchant_row(image, side, bottom, label):
    # Repeated copies overlap. The frontmost drawing remains identifiable,
    # but the bar underneath lowers the score relative to an isolated card.
    from module.jiangnan.core.resource import SHAOXING_MERCHANT_RESOURCES
    x = 331 if side == 'left' else 714
    strip = image[max(0, bottom-88):bottom-7, x:x+280]
    hit = identify(strip, (('cargo', n) for n in SHAOXING_MERCHANT_RESOURCES),
                   (73, 71), minimum=.58, margin=.045, background=145)
    if hit and (not label or label == hit.name):
        return hit.name
    return ''
