"""Flag corridors and drag origins for foundation-mode fields."""


def _clear_drag_origin(image, point):
    """Require exposed ground at the start of the drag."""
    from module.jiangnan.recognition.foundation_locator import ground_clearance
    x, y = map(round, point)
    patch = image[y-9:y+10, x-9:x+10]
    return patch.shape == (19, 19, 3) and bool(ground_clearance(patch, 9)[9, 9])


def in_flag_corridor(point, fields):
    point_x, point_y = point
    return any(abs(point_x - cx) <= 33 and -234 <= point_y - cy <= -44 for cx, cy in fields)


def drag_start_point(image, dx, dy, fields=()):
    for center_y in (350, 270, 420, 480):
        for center_x in (490, 820, 640, 360, 900):
            start = center_x - dx // 2, center_y - dy // 2
            end = start[0] + dx, start[1] + dy
            if not all(230 <= px <= 1020 and 155 <= py <= 540 for px, py in (start, end)):
                continue
            if in_flag_corridor(start, fields):
                continue
            if _clear_drag_origin(image, start):
                return start, end
    return None
