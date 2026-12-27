"""Read the saved manual route for the current shop layout."""
from hashlib import sha256
import json

from module.jiangnan.activities.shaoxing_trade_layout import MAP_DIR, MAP_ID, footprint, route_fits_layout, walkable_cells
from module.jiangnan.storage.state_store import read_json


ROUTE_PATH = MAP_DIR / 'route.local.json'


def _geometry_key(layout):
    geometry = {key: (p['kind'], footprint(p)) for key, p in layout['points'].items()}
    data = json.dumps((layout['tiles'], geometry), sort_keys=True, separators=(',', ':'))
    return sha256(data.encode('utf-8')).hexdigest()


def _walkable_edges(layout):
    floor = walkable_cells(layout)
    return [(a, b) for a in sorted(floor) for b in ((a[0] + 1, a[1]), (a[0], a[1] + 1)) if b in floor]


def load_route(layout):
    if 'route' in layout:
        if not route_fits_layout(layout):
            return []
        path = list(map(tuple, layout['route']))
        return [tuple(sorted((a, b))) for a, b in zip(path, path[1:])]
    if layout.get('map') != MAP_ID:
        return []  # Only the original ground floor has a legacy route file.
    try:
        stored = read_json(ROUTE_PATH)
        if stored['geometry'] == _geometry_key(layout):
            allowed = set(_walkable_edges(layout))
            return sorted({(tuple(a), tuple(b)) for a, b in stored['edges']} & allowed)
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return []
