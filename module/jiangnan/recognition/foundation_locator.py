"""Name-independent ground parcel detection for 1280x720 RGB map frames."""
from functools import lru_cache
from typing import NamedTuple, Optional

import cv2
import numpy as np


class Parcel(NamedTuple):
    center: tuple
    polygon: tuple
    point: Optional[tuple]
    support: float
    margin: float


# One map step projects to (+/-80.8, 40.4). Resample just the local grid.
MID = 188
STEP = 40
SCALE = 40.4 / STEP


@lru_cache(None)
def _candidates():
    # Both dimensions are inferred, including rotated parcels.
    a, b, dx, dy = np.meshgrid(np.arange(1, 7), np.arange(1, 7),
                               np.arange(-1, 2), np.arange(-25, 63), indexing='ij')
    a, b, dx, dy = (v.ravel().astype(np.int32) for v in (a, b, dx, dy))
    u, v = MID + dy + dx, MID + dy - dx
    w, h = a * (STEP//2), b * (STEP//2)
    return a, b, dx, dy, u, v, w, h


@lru_cache(None)
def _grid_profile(width):
    """Rectify the upper left rim of the game's diamond, excluding its dashed cross."""
    from module.jiangnan.recognition.icon_library import sprite
    alpha = sprite('ui', 'plot_grid')[:, :, 3]
    u, v = np.meshgrid(np.arange(-6, 7, dtype=np.float32)-(26 if width == 5 else 27.5),
                       np.arange(-15, 16, dtype=np.float32))
    rim = cv2.remap(alpha, 118+2*(u-v), 61+u+v, cv2.INTER_LINEAR)
    # The map renders the editor highlight as a narrow ink stroke.
    profile = cv2.resize(rim.astype(np.float32), (width, 1), interpolation=cv2.INTER_AREA)
    profile -= profile.mean()
    return -profile / profile[profile > 0].sum()


def _lines(gray, blocked=None, minimum=16, width=7):
    strength = cv2.filter2D(gray, cv2.CV_32F, _grid_profile(width),
                           anchor=(0, 0) if width == 5 else (-1, -1))
    # A few pixels of registration error are normal after a camera move.
    strength = cv2.dilate(strength, np.ones((1, 5), np.uint8))
    if blocked is not None:
        strength[blocked] = 0
    return cv2.integral(np.clip(strength / minimum, 0, 1), sdepth=cv2.CV_64F)


def _mean(table, x, y, half):
    # Integral image of a 1-pixel wide strip, omitting corners.
    lo, hi = y - half + 3, y + half - 2
    return ((table[hi, x+1] - table[lo, x+1]) -
            (table[hi, x] - table[lo, x])) / (hi - lo)


@lru_cache(maxsize=1)
def _strip_indices(stride):
    # All frames use the same local grid. Cache only integral-image offsets.
    _, _, _, _, u, v, w, h = _candidates()
    def strip(x, y, half):
        lo, hi = y - half + 3, y + half - 2
        return (hi * stride + x).astype(np.intp), (lo * stride + x).astype(np.intp), hi - lo
    return (strip(u-w, v, h), strip(u+w, v, h),
            strip(v-h, u, w), strip(v+h, u, w))


def _strip_means(table, indices):
    hi, lo, length = indices
    flat = table.ravel()
    return ((flat[hi+1] - flat[lo+1]) - (flat[hi] - flat[lo])) / length


def ground_clearance(crop, radius=4):
    """Require a full native ground sample around each proposed touch point."""
    from module.jiangnan.recognition.icon_library import ui_icon
    allowed = np.zeros(crop.shape[:2], np.uint8)
    area = allowed[radius:-radius, radius:-radius]
    for key in ('field_ground', 'field_grass', 'field_shore'):
        tile = ui_icon(key)
        ref = tile[40-radius:41+radius, 81-radius:82+radius]
        error = cv2.matchTemplate(crop, ref, cv2.TM_SQDIFF)
        area[error <= 16**2 * ref.size] = 1
    return allowed


def _fit(gray, tip, relative=False, blocked=None, footprint=None, ridge=False):
    a, b, dx, dy, u, v, w, h = _candidates()
    # An independently known footprint constrains the outline. Use the
    # narrow profile there to separate adjacent lots and the wider one
    # when estimating both dimensions, including narrow waterfront plots.
    width, minimum = (5, 17 if ridge else 18) if footprint else (7, 16)
    vertical = _lines(gray, blocked, minimum, width)
    horizontal = _lines(gray.T.copy(), None if blocked is None else blocked.T, minimum, width)
    left, right, top, bottom = _strip_indices(vertical.shape[1])
    sides = np.stack((_strip_means(vertical, left), _strip_means(vertical, right),
                      _strip_means(horizontal, top), _strip_means(horizontal, bottom)))
    y = 400 + 2*SCALE*dy
    weakest = sides.min(axis=0)
    score = sides.mean(axis=0)*.72 + weakest*.28
    score -= abs(dx)*.018 + abs(y-410)*.00035
    if relative:
        score[abs(dy) > 5] = -1
    if tip is not None:
        score -= np.maximum(0, abs(y-tip-171)-119)*.006
    partial_corner = False
    if footprint is not None:
        # Fences and internal plots may both form closed rectangles. Only
        # accept the known outer footprint with strong evidence on every side.
        sizes = footprint if isinstance(footprint[0], tuple) else (footprint,)
        matches = np.logical_or.reduce([(a == width) & (b == height) for width, height in sizes])
        # On mountain lots the far corner can be hidden. For a known
        # rectangular footprint require two nearly complete adjacent edges,
        # partial support on the other two and a safe exposed corner.
        if (ridge and not relative and tip is not None and blocked is None
                and sizes == ((2, 3), (3, 2)) and not np.any(matches & (weakest >= .90))):
            partial_corner = True
            candidates = (matches & (weakest >= .48) & (sides[1] > .96)
                          & (sides[2] > .96) & (sides[0] > .60))
            score[candidates] = (.8 * sides[1:3, candidates].min(axis=0)
                                 + .2 * weakest[candidates] - abs(dx[candidates])*.018)
            score[~candidates] = -1
        else:
            score[~matches | (weakest < .90)] = -1
    # A single landscaping cell can sit on the same search axis immediately
    # above a building. Reject it only if a separate parcel has four strong
    # edges below it. An isolated one-cell footprint remains eligible.
    best = score.argmax()
    if a[best] == b[best] == 1:
        below = ((a >= 2) & (b >= 2) & (y > y[best] + 75)
                 & (weakest >= .90) & (score >= .92))
        if below.any():
            score[(a == 1) & (b == 1)] = -1
    # Reject unions of adjacent parcels with a strong internal boundary.
    def divided(i):
        x0, y0, rx, ry = u[i], v[i], w[i], h[i]
        inside = max([0.] + [_mean(vertical, j, y0, ry) for j in range(x0-rx+STEP, x0+rx, STEP)]
                     + [_mean(horizontal, j, x0, rx) for j in range(y0-ry+STEP, y0+ry, STEP)])
        # A shoreline can cross a valid water/land parcel. Require stronger
        # support to veto a nearly perfect four-sided fit.
        return inside > (.91 if weakest[i] > .96 else .68)

    for _ in range(6):
        i = score.argmax()
        if score[i] < .79 or weakest[i] < .46:
            return None
        x0, y0, rx, ry = u[i], v[i], w[i], h[i]
        if divided(i):
            score[(a == a[i]) & (b == b[i]) & (abs(dy-dy[i]) < 5)] = -1
            continue
        # The top and foot of a fence describe the same plot. Keep competing
        # translations farther than one quarter of the shorter half-side.
        tolerance = min(rx, ry) // 4 if footprint is not None else 6
        other = (a != a[i]) | (b != b[i]) | (abs(dy-dy[i]) > tolerance)
        # An outer rectangle spanning multiple lots is not a competing
        # parcel. Apply the same internal-edge veto to close runners-up.
        # Discard only the measured hypothesis, never a different translation.
        for _ in range(24):
            j = np.where(other, score, -np.inf).argmax()
            margin = score[i] - score[j]
            if margin >= .012 or not divided(j):
                break
            score[j] = -1
        return x0, y0, rx, ry, float(score[i]), float(margin), partial_corner


def _safe_point(image, polygon, center, excluded, *, mapped=False):
    x, y = center
    left, top = x-142, y-85
    crop = image[top:y+86, left:x+143]
    mask = np.zeros(crop.shape[:2], np.uint8)
    cv2.fillConvexPoly(mask, np.array(polygon, np.int32)-np.array([left, top], np.int32), 255)
    mask = cv2.erode(mask, np.ones((17, 17), np.uint8))
    # Pixels outside a clipped capture cannot provide tap clearance.
    mask[~np.any(crop, axis=2)] = 0
    mask[max(0, 560-top):, :] = 0
    mask[:, max(0, 968-left):] = 0
    mask[:, :max(0, 182-left)] = 0
    mask[:max(0, 150-top)] = 0
    for x1, y1, x2, y2 in excluded:
        cv2.rectangle(mask, (x1-left, y1-top), (x2-left, y2-top), 0, -1)
    # Exclude the central flag pole and keep the entire tap jitter inside.
    mask[:100, 119:166] = 0
    mask[[0,-1], :] = 0
    mask[:, [0,-1]] = 0
    distance = cv2.distanceTransform(mask, cv2.DIST_L2, 3)
    # The native comparison already covers four pixels on each side.
    # Count that radius once, leaving the boundary and HUD limits intact.
    floor = cv2.distanceTransform(ground_clearance(crop), cv2.DIST_L2, 3)
    distance = np.minimum(distance, floor + 4*.955)
    _, radius, _, (px, py) = cv2.minMaxLoc(distance)
    # OpenCV's 3x3 chamfer distance counts an axial pixel as 0.955.
    if radius >= (8.55 if mapped else 12):
        return left+px, top+py


def projected_plot(image, center, size, neighbors, bounds):
    """Only for calibrated routes. Use the actual footprint, never the closest icon."""
    x, y = map(round, center)
    x, y = int(x), int(y)
    if (not isinstance(image, np.ndarray) or image.shape != (720, 1280, 3)
            or not (185 <= x <= 1020 and 150 <= y <= 560) or popup_present(image, x, rim=165)):
        return None
    a, b = size
    # The map projection is known even when adjoining plots share a faint line.
    polygon = tuple((round(x + 40.4*(u-v)), round(y + 20.2*(u+v)))
                    for u, v in ((-a, -b), (a, -b), (a, b), (-a, b)))
    left, top, right, bottom = bounds
    blocked = [(0, 0, left, 720), (right, 0, 1280, 720),
               (0, 0, 1280, top), (0, bottom, 1280, 720)]
    for cx, cy in neighbors:
        if abs(cx-x) <= 180 and -45 <= cy-y <= 325:
            px, py = int(round(cx)), int(round(cy))
            blocked.append((px-33, py-234, px+33, py-44))
    return _safe_point(image, polygon, (x, y), blocked, mapped=True)


def popup_present(image, axis, rim=95):
    """Long horizontal panel rims and paired harvest actions are not map edges."""
    left = max(0, axis-225)
    roi = image[175:563, left:min(965, axis+225)]
    if roi.size == 0:
        return True
    from module.jiangnan.recognition.production_controls import harvest_overlay
    # Exclude the persistent city seal from the control search.
    controls = image[175:563, max(left, 138):min(965, axis+225)]
    if harvest_overlay(controls):
        return True
    # Compare the native paper rule across a panel-width span. Keep the
    # width constraint so that a short fence cannot veto the selected plot.
    from module.jiangnan.recognition.layout import rule
    gray = cv2.cvtColor(roi, cv2.COLOR_RGB2GRAY)
    span = max(rim, 115)
    if gray.shape[1] < span:
        return False
    small = cv2.resize(gray, (gray.shape[1]//4, len(gray)), interpolation=cv2.INTER_AREA)
    for height in (7, 11, 15, 19):
        scores = cv2.matchTemplate(small, rule(span//4, height), cv2.TM_CCOEFF_NORMED)
        if cv2.minMaxLoc(scores)[1] >= .78:
            return True
    return False


def _parcel(image, axis, base_y, tip, excluded, relative, anchor_only, footprint=None, ridge=False):
    if not (185 <= axis <= 958 and 180 <= base_y <= 540) or popup_present(image, axis):
        return None

    def project(u, v):
        return (int(round(axis+2*SCALE*(u-v))), int(round(base_y+SCALE*(u+v-2*MID))))

    matrix = np.array([[2*SCALE, -2*SCALE, axis], [SCALE, SCALE, base_y-2*MID*SCALE]])
    local = cv2.warpAffine(image, matrix, (2*MID+1, 2*MID+1),
                           flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
                           borderMode=cv2.BORDER_REPLICATE)
    gray = cv2.cvtColor(local, cv2.COLOR_RGB2GRAY)
    # Inpaint nothing. A masked boundary cannot count as positive evidence.
    blocked = None
    if excluded:
        blocked = np.zeros_like(gray)
        inv = cv2.invertAffineTransform(matrix)
        for l, t, r, b in excluded:
            corners = np.array([[[l,t], [r,t], [r,b], [l,b]]], np.float32)
            cv2.fillConvexPoly(blocked, cv2.transform(corners, inv)[0].astype(np.int32), 255)
        blocked = cv2.dilate(blocked, np.ones((9, 9), np.uint8)) != 0
    fit = _fit(gray, tip, relative, blocked, footprint, ridge)
    if fit is None:
        return None
    u, v, w, h, score, margin, partial_corner = fit
    if margin < .012 or (tip is None and score < .90):
        return None
    center = project(u, v)
    polygon = tuple(project(u+i, v+j) for i, j in ((-w,-h),(w,-h),(w,h),(-w,h)))
    if partial_corner:
        # The occluding ridge dominates the median. Sample only the
        # exposed quarter next to the independently measured eastern corner.
        polygon_safe = tuple(project(u+i, v+j) for i, j in
                             ((0,-h), (w,-h), (w,0), (0,0)))
    else:
        polygon_safe = polygon
    point = None if anchor_only else _safe_point(image, polygon_safe, center, excluded)
    if anchor_only or point:
        return Parcel(center, polygon, point, score, margin)


def locate_foundation(image, arrow=None, *, offset=None, anchor_only=False, excluded=(), footprint=None, ridge=False):
    """Infer the selected parcel on a fresh search frame.

    offset is a centre-to-centre displacement in screen pixels. A relative
    target must independently fit a disjoint parcel. Never tap the landmark.
    excluded contains screen rectangles (left, top, right, bottom).
    """
    if not isinstance(image, np.ndarray) or image.shape != (720, 1280, 3) or image.dtype != np.uint8:
        return None
    axis, tip = arrow[:2] if arrow is not None else (640, None)
    if abs(axis - 640) <= 1:
        axis = 640
    if not 310 <= axis <= 870 or (tip is not None and not 215 <= tip <= 315):
        return None
    excluded = tuple(excluded)
    anchor = _parcel(image, axis, 400, tip, excluded, False, anchor_only or offset is not None, footprint, ridge)
    if offset is None or anchor is None or anchor_only:
        return anchor
    x, y = (int(round(c+d)) for c, d in zip(anchor.center, offset))
    target = _parcel(image, x, y, None, excluded, True, False)
    if target:
        a, b = (np.array(p.polygon, np.float32) for p in (anchor, target))
        overlap, _ = cv2.intersectConvexConvex(a, b)
        if overlap < .06 * min(cv2.contourArea(a), cv2.contourArea(b)):
            return target
    return None
