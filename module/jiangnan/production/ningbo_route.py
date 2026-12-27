"""Minimum-drag camera path for compact Ningbo bamboo layouts."""

from module.jiangnan.production.camera_stops import plan_camera_stops
from module.jiangnan.production.mapped_route import NINGBO_CAMERA
from module.jiangnan.production.ningbo_navigation import screen_delta

ANCHOR = (645, 393)
MAX_BACKTRACK = 250


def bamboo_stops(plots, marker):
    """Return ordered (plot ID, desired screen center) pairs, or use sweep fallback."""
    points = {p['id']: p for p in plots if p['type'] == 'plot'}
    if marker not in points or len(points) > 48:
        return ()
    coords = tuple(sorted((key, *map(round, screen_delta(points[marker], p)))
                          for key, p in points.items()))
    return plan_camera_stops(coords, marker, NINGBO_CAMERA, ANCHOR, MAX_BACKTRACK)
