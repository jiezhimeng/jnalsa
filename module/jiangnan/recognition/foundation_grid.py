"""Recover a common isometric lattice, then split it along observed ink lines."""
from functools import lru_cache

import cv2
import numpy as np

from .icon_library import ROOT, sprite, ui_icon
from .foundation_locator import _grid_profile

STEP = 40
SIDE = 800
UNIT = 40.4


def _edges(gray):
    # Same projected native diamond rim as the single-parcel locator.
    contrast = cv2.filter2D(gray, cv2.CV_32F, _grid_profile(7))
    ink = np.clip((contrast-6)/20, 0, 1)
    continuous = cv2.blur(ink, (1, 12))
    votes = np.maximum(continuous-.30, 0).reshape(SIDE, -1, STEP).sum(axis=(0, 1))
    phase = int(np.argmax(votes + .65*(np.roll(votes, 1)+np.roll(votes, -1))))
    return phase, cv2.dilate(ink, np.ones((1, 7), np.uint8))


def _segments(ink, x, y):
    strips = ink[y:, x::STEP][:SIDE-STEP]
    return strips.reshape(-1, STEP, strips.shape[1])[:, 4:-4].mean(1)


def outlines(frame):
    """Return centers and directed widths in the same convention as foundation_book."""
    if frame.shape != (720, 1280, 3):
        return []
    k = UNIT / STEP
    matrix = np.float32([[2*k, -2*k, 640], [k, k, 360-k*SIDE]])
    plane = cv2.warpAffine(frame, matrix, (SIDE, SIDE), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP)
    gray = cv2.cvtColor(plane, cv2.COLOR_RGB2GRAY).astype(np.float32)
    # Project a small unobstructed g0 patch to the rectified ground plane.
    yy, xx = np.mgrid[-2:3, -2:3].astype(np.float32)
    samples = [cv2.remap(ui_icon(key), 81+2*(xx-yy), 40+xx+yy, cv2.INTER_LINEAR)
               for key in ('field_ground', 'field_grass', 'field_shore')]
    padded = cv2.copyMakeBorder(plane, 2, 2, 2, 2, cv2.BORDER_REPLICATE)
    errors = [cv2.matchTemplate(padded, sample, cv2.TM_SQDIFF) / sample.size for sample in samples]
    paper = (np.minimum.reduce(errors) < 36**2).astype(np.float32)
    u, vertical = _edges(gray)
    v, horizontal = _edges(gray.T.copy())
    left = _segments(vertical, u, v)
    top = _segments(horizontal, v, u).T
    cells = cv2.resize(paper[v:v+760, u:u+760], (19, 19), interpolation=cv2.INTER_AREA)
    candidates = []
    for w in range(1, 7):
        for h in range(1, 7):
            def sums(a, width, height):
                return cv2.boxFilter(a, -1, (width, height), anchor=(0, 0))[:20-h, :20-w]
            l = sums(left, 1, h)
            r = sums(left[:, w:], 1, h)
            t = sums(top, w, 1)
            b = sums(top[h:], w, 1)
            edges = np.stack([l, r, t, b])
            strength = edges.mean(0)
            weakest = edges.min(0)
            area = sums(cells, w, h)
            for j, i in zip(*np.where((strength > .65) & (weakest > .28) & (area > .48))):
                x = round(640 + 2*k*(u-v+(int(i)-int(j))*STEP) + UNIT*(w-h))
                y = round(360 + k*(u+v+(int(i)+int(j))*STEP-SIDE) + UNIT*(w+h)/2)
                if not (40 < x < 1230 and 30 < y < 690):
                    continue
                inside = max(left[j:j+h, i+1:i+w].mean(0).max(initial=0),
                             top[j+1:j+h, i:i+w].mean(1).max(initial=0))
                if inside > .55:
                    continue
                score = strength[j,i] + .25*weakest[j,i] - .4*inside
                candidates.append((score, i, j, [x, y, w, h]))
    taken = np.zeros((19, 19), bool)
    boxes = []
    for _, i, j, box in sorted(candidates, reverse=True):
        w, h = box[2:]
        region = taken[j:j+h, i:i+w]
        if not region.any():
            boxes.append(box)
            region[:] = True
    return sorted(boxes, key=lambda box: (box[1], box[0]))


@lru_cache(maxsize=1)
def _icons():
    frequent = ['BuildingRange_type'+str(i) for i in (2, 1, 16, 4, 7, 12, 14)]
    files = sorted((ROOT/'foundation').glob('*.png'),
                   key=lambda p: frequent.index(p.stem) if p.stem in frequent else 99)
    icons = []
    for path in files:
        alpha = sprite('foundation', path.stem)[:, :, 3]
        ink = cv2.resize(alpha, (55, 55), interpolation=cv2.INTER_AREA)
        if ink.std() > 1:
            icons.extend(((path.stem, cv2.flip(ink, 1)), (path.stem, ink)))
    return icons


def icon_match(frame, box):
    # The ground glyph is centered even on long narrow lots. Keep the search
    # local so a glyph on the far side of a shared edge cannot validate a road.
    x, y = box[:2]
    if not (38 <= x <= 1242 and 38 <= y <= 682):
        return None
    gray = cv2.cvtColor(frame[y-38:y+38, x-38:x+38], cv2.COLOR_RGB2GRAY)
    ink = cv2.subtract(cv2.blur(gray, (15, 15)), gray).clip(0, 80)
    for key, template in _icons():
        _, score, _, (u, v) = cv2.minMaxLoc(cv2.matchTemplate(ink, template, cv2.TM_CCOEFF_NORMED))
        if score >= .62:
            return key, x+u-11, y+v-11
    # On a rectangular shop plot the fan sits above the geometric center.
    # Keep the horizontal search and all other glyphs at their usual bounds.
    if tuple(box[2:]) in ((2, 3), (3, 2)) and y >= 50:
        gray = cv2.cvtColor(frame[y-50:y+38, x-38:x+38], cv2.COLOR_RGB2GRAY)
        ink = cv2.subtract(cv2.blur(gray, (15, 15)), gray).clip(0, 80)
        for key, template in _icons():
            if key != 'BuildingRange_type3':
                continue
            _, score, _, (u, v) = cv2.minMaxLoc(cv2.matchTemplate(ink, template, cv2.TM_CCOEFF_NORMED))
            if score >= .78:
                return key, x+u-11, y+v-23


def icon_key(frame, box):
    match = icon_match(frame, box)
    return match[0] if match else None


def has_icon(frame, box):
    return icon_key(frame, box) is not None


def split(frame):
    return [box for box in outlines(frame) if has_icon(frame, box)]
