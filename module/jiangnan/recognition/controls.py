"""Native controls. Keep actions and their disabled variants separate."""
from functools import lru_cache

import cv2
import numpy as np

from module.jiangnan.recognition.icon_library import ui_icon


@lru_cache(maxsize=128)
def reference(key, w, h):
    src = ui_icon(key)
    if key == 'harvest_button':
        src = src[5:-5, 5:-5]
    return cv2.resize(src, (w, h), interpolation=cv2.INTER_AREA)


def fit(patch, key):
    """Compare the artwork around a changing caption or icon."""
    if patch is None or not patch.size:
        return float('inf')
    h, w = patch.shape[:2]
    ref = reference(key, w, h)
    rim = max(2, min(w, h)//11)
    diff = cv2.subtract(patch, ref, dtype=cv2.CV_32F)
    sides = (diff[:rim], diff[-rim:], diff[:, :rim], diff[:, -rim:])
    return sum(float((s*s).mean()) for s in sides)**.5 / 2


def state(patch, square=False):
    on, off = ('square_on', 'square_off') if square else ('harvest_button', 'wide_off')
    a, b = fit(patch, on), fit(patch, off)
    if square and abs(a-b) < 6 and min(a,b) < 44:
        h, w = patch.shape[:2]
        plain = reference(on, w, h)
        disabled = cv2.cvtColor(cv2.cvtColor(plain, cv2.COLOR_RGB2GRAY), cv2.COLOR_GRAY2RGB)
        # A transitioning disabled control can still show its lower active rim.
        inside = patch[:h//2]
        if cv2.norm(inside, disabled[:h//2], cv2.NORM_L1) + 10*inside.size < cv2.norm(
                inside, plain[:h//2], cv2.NORM_L1):
            return False
    if min(a, b) > 47 or abs(a-b) < 6:
        return None
    return a < b


def boxes(image, area, sizes, key='harvest_button', limit=40):
    """Search at quarter resolution and align the border at native resolution."""
    x1, y1, x2, y2 = area
    roi = image[y1:y2, x1:x2]
    if not roi.size:
        return []
    small = cv2.resize(roi, None, fx=.25, fy=.25, interpolation=cv2.INTER_AREA)
    results = []
    for w, h in sizes:
        if w > roi.shape[1] or h > roi.shape[0]:
            continue
        ref = reference(key, round(w/4), round(h/4))
        scores = cv2.matchTemplate(small, ref, cv2.TM_SQDIFF) / ref.size
        for _ in range(10):
            value, _, (u, v), _ = cv2.minMaxLoc(scores)
            if value > 70**2:
                break
            scores[max(0,v-h//6):v+h//6, max(0,u-w//6):u+w//6] = 1e6
            x, y = min(4*u, roi.shape[1]-w), min(4*v, roi.shape[0]-h)
            left, top = max(x-6, 0), max(y-6, 0)
            src = roi[top:y+h+6, left:x+w+6]
            _, _, (dx, dy), _ = cv2.minMaxLoc(cv2.matchTemplate(
                src, reference(key, w, h), cv2.TM_SQDIFF))
            x, y = left+dx, top+dy
            error = fit(roi[y:y+h, x:x+w], key)
            if error <= limit:
                results.append((error, (x1+x, y1+y, x1+x+w, y1+y+h)))
    out = []
    for _, box in sorted(results):
        x, y, r, b = box
        if not any(l < (x+r)/2 < right and t < (y+b)/2 < bottom
                   for l, t, right, bottom in out):
            out.append(box)
    return sorted(out)


def selected_tab(region, width, height):
    """Compare the native outlined and filled tabs across the whole search area."""
    if region.shape[0] < height or region.shape[1] < width:
        return False
    gray = cv2.cvtColor(region, cv2.COLOR_RGB2GRAY) if region.ndim == 3 else region
    def error(key):
        ref = cv2.cvtColor(reference(key, width, height), cv2.COLOR_RGB2GRAY)
        return (max(0, cv2.minMaxLoc(cv2.matchTemplate(gray, ref, cv2.TM_SQDIFF))[0]) / ref.size)**.5
    active = error('tab_outline')
    return active < 47 and active + 6 < error('tab_off')


def navigation(image):
    panels = boxes(image, (750, 555, 1280, 720), [(72, 128), (68, 124)], 'nav_panel', 43)
    row = [(x, y, r-x, b-y) for x, y, r, b in panels if x >= 780 and
           fit(image[y:b, x:r], 'nav_panel') + 16 < fit(image[y:b, x:r], 'wide_off')]
    return [p for p in row if any(abs(p[1]-q[1]) <= 6 and
                                  76 <= abs(p[0]-q[0]) <= 105 for q in row)]


def action(image, area, sizes, limit=40):
    return [b for b in boxes(image, area, sizes, limit=limit)
            if state(image[b[1]:b[3], b[0]:b[2]]) is True]


def notice_yes(image):
    """Only the wide single-action notice with one affirmative label."""
    from module.jiangnan.recognition.text import read_lines
    buttons = action(image, (520, 455, 776, 555), [(204, 58)])
    if len(buttons) != 1:
        return None
    x, y, r, b = buttons[0]
    if read_lines([image[y+10:b-10, x+3:r-3]], {'是'})[0][0]:
        return buttons[0]


def portrait_rank(image, x, y):
    """Return the best matching resident rail, including the neutral quality."""
    roi = image[max(0,y-22):y+16, x+12:x+118]
    if roi.shape[0] < 16 or roi.shape[1] < 78:
        return None
    value, rank = max((cv2.minMaxLoc(cv2.matchTemplate(
        roi, ui_icon('worker_'+key)[2:-2, 34:-10], cv2.TM_CCOEFF_NORMED))[1], i)
        for i, key in enumerate(('tax_top', 'portrait_r', 'portrait_sr', 'portrait_ssr')))
    return rank if value >= .64 else None
