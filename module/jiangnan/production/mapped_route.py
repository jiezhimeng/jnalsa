"""Plan top-to-bottom sweeps using the map's visible area and drag distances."""

from typing import NamedTuple


class RouteCamera(NamedTuple):
    window: tuple
    center: tuple
    short_x: int
    max_y: int
    band_height: int
    long_gap: int = 0


NINGBO_CAMERA = RouteCamera((310, 240, 950, 520), (640, 360), 220, 180, band_height=165, long_gap=165)
SONGJIANG_CAMERA = RouteCamera((260, 255, 930, 485), (605, 370), 235, 190, band_height=205)
MAX_HORIZONTAL_DRAG = 400
SEARCH_CENTER = (640, 390)


def _axis_pans(position, lower, upper, center, short_limit, long_gap=None):
    """Return the camera shift, gesture count and touch distance on one axis."""
    shift = count = distance = 0
    while not lower <= position + shift <= upper:
        current = position + shift
        requested = center - current
        limit = short_limit
        if long_gap is not None:
            # Ningbo uses the gap to the viewport. Songjiang uses the
            # distance to its recentering point.
            gap = max(lower - current, current - upper) if long_gap else abs(requested)
            if gap > (long_gap or short_limit):
                limit = MAX_HORIZONTAL_DRAG
        movement = round(max(-limit, min(limit, requested)))
        shift += round(.75 * movement)
        count += 1
        distance += abs(movement)
    return shift, count, distance


def _sweep_bands(positions, height):
    bands = []
    for key in sorted(positions, key=lambda key: (positions[key][1], key)):
        if not bands or positions[key][1] - positions[bands[-1][0]][1] > height:
            bands.append([])
        bands[-1].append(key)
    return bands


def plan_top_down_route(positions, marker, camera):
    """Visit broad bands from top to bottom, minimizing predicted camera drags."""
    if marker not in positions:
        return []
    left, top, right, bottom = camera.window
    center_x, center_y = camera.center
    anchor_x, anchor_y = positions[marker]
    start_x, start_y = SEARCH_CENTER
    # Different directions can end at different points on both axes.
    # Retain only the cheapest route reaching each camera position.
    states = {(0, 0): (0, 0, None)}
    for index, band in enumerate(_sweep_bands(positions, camera.band_height)):
        directions = []
        for sign in (1, -1):
            order = sorted(band, key=lambda key: (sign * positions[key][0], positions[key][1], key))
            if index == 0:
                # Start at the highest plot, then sweep across the rest of
                # this band with bounded vertical backtracking.
                first = next(key for key in order if positions[key][1] == positions[band[0]][1])
                order.remove(first)
                order.insert(0, first)
            directions.append(tuple(order))
        next_states = {}
        for (camera_x, camera_y), (swipes, distance, previous) in states.items():
            for direction in dict.fromkeys(directions):
                offset_x, offset_y = camera_x, camera_y
                band_swipes, band_distance = swipes, distance
                for key in direction:
                    x, y = positions[key]
                    shift_x, horizontal_swipes, horizontal_distance = _axis_pans(
                        start_x + x - anchor_x + offset_x,
                        left, right, center_x, camera.short_x, camera.long_gap,
                    )
                    shift_y, vertical_swipes, vertical_distance = _axis_pans(
                        start_y + y - anchor_y + offset_y, top, bottom, center_y, camera.max_y,
                    )
                    offset_x += shift_x
                    offset_y += shift_y
                    band_swipes += max(horizontal_swipes, vertical_swipes)
                    band_distance += horizontal_distance + vertical_distance
                pose = (offset_x, offset_y)
                current = next_states.get(pose)
                if current is None or (band_swipes, band_distance) < current[:2]:
                    next_states[pose] = (band_swipes, band_distance, (previous, direction))
        # Keep search cost bounded even for large custom maps.
        states = dict(sorted(next_states.items(), key=lambda item: item[1][:2])[:32])
    _, _, previous = min(states.values(), key=lambda result: result[:2])
    route_bands = []
    while previous is not None:
        previous, direction = previous
        route_bands.append(direction)
    return [key for band in reversed(route_bands) for key in band]
