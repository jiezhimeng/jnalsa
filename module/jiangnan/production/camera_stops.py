"""Plan camera stops for foundation maps with banner ordering constraints."""

from functools import lru_cache

from module.jiangnan.production.mapped_route import MAX_HORIZONTAL_DRAG


# MuMu moves the map three pixels per four pixels of straight drag.
PAN_RATIO = .75
STEP_X = round(MAX_HORIZONTAL_DRAG * PAN_RATIO)
MARGIN = 14


def _dominates(a, b, step_y):
    # Even after reaching a cheaper window, the spare drags can reach every
    # camera position in b. No continuation of b can improve the drag count.
    extra = b[0] - a[0]
    return (extra >= 0 and a[1] - STEP_X * extra <= b[1] and a[2] + STEP_X * extra >= b[2]
            and a[3] - step_y * extra <= b[3] and a[4] + step_y * extra >= b[4])


@lru_cache(maxsize=8)
def plan_camera_stops(coords, marker, camera, anchor, backtrack, *, uphill=False):
    """Minimize drags from a fixed anchor, optionally clearing lower banners first."""
    sign = -1 if uphill else 1
    step_y = int(camera.max_y * PAN_RATIO)
    order = sorted(coords, key=lambda item: sign * item[2])
    if not order or sign * order[0][2] < 0:
        return ()
    bits = {key: 1 << i for i, (key, _, _) in enumerate(order)}
    windows = {}
    left, top, right, bottom = camera.window
    for key, x, y in order:
        # Follow vertical banner order in the direction of this pass, and
        # allow local reversals within one screen to combine neighboring tiles.
        required = sum(bits[k] for k, u, v in order
                       if sign * (y - v) > 0 and (abs(y - v) > backtrack or abs(x - u) <= 100))
        if uphill and key == order[-1][0]:
            # Finish cleanup at the highest plot, ready to plant downhill.
            required = sum(bits.values()) ^ bits[key]
        windows[key] = (bits[key], required, left + MARGIN - x, right - MARGIN - x,
                        top + MARGIN - y, bottom - MARGIN - y)

    # Each state stores all non-dominated rectangles of reachable anchor
    # positions for a visited subset. Intersecting each axis independently is
    # exact because a single diagonal drag can move both axes simultaneously.
    x, y = anchor
    states = {bits[marker]: [(0, x, x, y, y, None)]}
    for _ in range(len(order) - 1):
        following = {}
        for mask, boxes in states.items():
            for key, (bit, required, l, r, t, b) in windows.items():
                if mask & bit or required & ~mask:
                    continue
                dest = following.setdefault(mask | bit, [])
                for cost, x1, x2, y1, y2, path in boxes:
                    n = max(0, (max(l - x2, x1 - r) + STEP_X - 1) // STEP_X,
                            (max(t - y2, y1 - b) + step_y - 1) // step_y)
                    box = (cost + n, max(l, x1 - n * STEP_X), min(r, x2 + n * STEP_X),
                           max(t, y1 - n * step_y), min(b, y2 + n * step_y))
                    if any(_dominates(old, box, step_y) for old in dest):
                        continue
                    dest[:] = [old for old in dest if not _dominates(box, old, step_y)]
                    dest.append(box + ((key, box, path),))
            # Bound editor latency on dense custom layouts.
            if len(following) > 3000:
                return ()
        states = following

    # Backtrack to concrete stops. Consecutive zero-drag tiles share a pose.
    _, _, _, _, _, path = min(next(iter(states.values())), key=lambda item: item[0])
    offsets = {key: (u, v) for key, u, v in order}
    stops = []
    while path:
        key, (_, x1, x2, y1, y2), path = path
        x, y = min(x2, max(x1, x)), min(y2, max(y1, y))
        u, v = offsets[key]
        stops.append((key, (x + u, y + v)))
    stops.append((marker, anchor))
    return tuple(reversed(stops))
