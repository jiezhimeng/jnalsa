"""Grid layout shared by the Ningbo map editor and the bamboo task."""

from module.config.deep import deep_get
from module.jiangnan.asset_paths import NINGBO_MAP_DIR as MAP_DIR
from module.jiangnan.production.mapped_route import NINGBO_CAMERA, plan_top_down_route
from module.jiangnan.production.ningbo_navigation import screen_delta
from module.jiangnan.production.ningbo_route import bamboo_stops
from module.jiangnan.storage.map_layout_store import (
    LayoutChangedError, layout_lock, read_layout, save_if_unchanged, write_layout,
)


ORIGINAL_LAYOUT_PATH = MAP_DIR / 'layout.json'
LOCAL_LAYOUT_PATH = MAP_DIR / 'layout.local.json'
LEGACY_LAYOUT_KEY = 'JiangnanNingboBamboo.Storage.Storage.MapLayout'


def _integer(value, minimum, maximum):
    return type(value) is int and minimum <= value <= maximum


def _top_down_route(plots, marker):
    stops = bamboo_stops(plots, marker)
    if stops:
        return [key for key, _ in stops]
    origin = {'x': 0, 'y': 0}
    positions = {plot['id']: screen_delta(origin, plot) for plot in plots if plot['type'] == 'plot'}
    return plan_top_down_route(positions, marker, NINGBO_CAMERA)


def validate_layout(layout):
    """Return the supported v1 fields after checking coordinates and overlap."""
    if (not isinstance(layout, dict) or type(layout.get('version')) is not int
            or layout['version'] != 1):
        raise ValueError('布局版本无效。')
    plots, roads = layout.get('plots'), layout.get('roads')
    if (not isinstance(plots, list) or not 1 <= len(plots) <= 5000
            or not isinstance(roads, list) or len(roads) > 20000):
        raise ValueError('地块或道路数量无效。')

    plot_ids = set()
    occupied = set()
    clean_plots = []
    for plot in plots:
        if not isinstance(plot, dict):
            raise ValueError('地块格式无效。')
        plot_id, x, y, kind = (plot.get(key) for key in ('id', 'x', 'y', 'type'))
        if (not _integer(plot_id, 1, 999999) or plot_id in plot_ids
                or not _integer(x, -1000, 998) or not _integer(y, -1000, 998)
                or kind not in ('plot', 'building', 'partial')):
            raise ValueError('地块编号、类型或坐标无效。')
        cells = {(x, y), (x + 1, y), (x, y + 1), (x + 1, y + 1)}
        if occupied.intersection(cells):
            raise ValueError('地块重叠。')
        plot_ids.add(plot_id)
        occupied.update(cells)
        clean_plots.append({'id': plot_id, 'x': x, 'y': y, 'type': kind})

    for road in roads:
        if (not isinstance(road, list) or len(road) != 2
                or not all(_integer(value, -1000, 998) for value in road)):
            raise ValueError('小路坐标无效。')
        cell = tuple(road)
        if cell in occupied:
            raise ValueError('道路与地块或其他道路重叠。')
        occupied.add(cell)

    marker, next_id = layout.get('marker'), layout.get('nextId')
    if type(marker) is not int or marker not in plot_ids:
        raise ValueError('特殊标记需要指向有效地块。')
    if not _integer(next_id, max(plot_ids) + 1, 1000000):
        raise ValueError('下一地块编号无效。')

    route = layout.get('route', [])
    if not isinstance(route, list) or any(type(plot_id) is not int for plot_id in route):
        raise ValueError('生产顺序格式无效。')
    if route:
        bamboo_ids = {plot['id'] for plot in clean_plots if plot['type'] == 'plot'}
        if marker not in bamboo_ids or len(route) != len(bamboo_ids) or set(route) != bamboo_ids:
            raise ValueError('搜索起点须为竹林，并且每块竹林恰好出现一次。')
    return {
        'version': 1, 'plots': clean_plots, 'roads': roads,
        'marker': marker, 'nextId': next_id, 'route': _top_down_route(clean_plots, marker),
    }


def load_original_layout():
    return read_layout(ORIGINAL_LAYOUT_PATH, validate_layout)


def load_layout(legacy_config=None):
    """Load the project layout, importing a legacy instance edit on first use.

    Plot coordinates are upper-left corners of 2×2 tiles. The center of the
    surveyed search anchor is (0, 0). Editing the marker does not shift it.
    """
    try:
        layout = read_layout(LOCAL_LAYOUT_PATH, validate_layout)
    except FileNotFoundError:
        legacy = deep_get(legacy_config or {}, LEGACY_LAYOUT_KEY, default=None)
        if legacy is None:
            return load_original_layout()
        with layout_lock(LOCAL_LAYOUT_PATH):
            if LOCAL_LAYOUT_PATH.exists():
                layout = read_layout(LOCAL_LAYOUT_PATH, validate_layout)
            else:
                layout = validate_layout(legacy)
                write_layout(LOCAL_LAYOUT_PATH, layout)
    return layout


def save_layout(layout, previous):
    layout = validate_layout(layout)
    return save_if_unchanged(LOCAL_LAYOUT_PATH, layout, previous, load_layout)
