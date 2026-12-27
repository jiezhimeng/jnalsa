import json
from functools import lru_cache
from module.jiangnan.asset_paths import SONGJIANG_MAP_DIR as MAP_DIR
from module.jiangnan.production.camera_stops import plan_camera_stops
from module.jiangnan.production.mapped_route import SONGJIANG_CAMERA, plan_top_down_route
from module.jiangnan.storage.map_layout_store import read_layout, save_if_unchanged


ORIGINAL_LAYOUT_PATH = MAP_DIR / 'layout.json'
LOCAL_LAYOUT_PATH = MAP_DIR / 'layout.local.json'
SEARCH_ANCHOR = (27, 21, 4, 3, 2)
SEARCH_CENTER = (641, 366)


def crab_stops(offsets):
    """Plan uphill from the bridge. Plant on the same stops in reverse."""
    coords = tuple(sorted((key, round(x), round(y)) for key, (x, y) in offsets.items()))
    return plan_camera_stops(coords, SEARCH_ANCHOR[0], SONGJIANG_CAMERA, SEARCH_CENTER,
                             SONGJIANG_CAMERA.band_height, uphill=True)


def _top_down_route(plots, marker):
    from module.jiangnan.production.songjiang_crab_map import field_offset

    positions = {plot['id']: field_offset(SEARCH_ANCHOR[1:], (plot['x'], plot['y'], plot['w'], plot['h']))
                 for plot in plots}
    stops = crab_stops(positions)
    if stops:
        return [key for key, _ in reversed(stops)]
    return plan_top_down_route(positions, marker, SONGJIANG_CAMERA)


@lru_cache(maxsize=1)
def load_island():
    island = json.loads((MAP_DIR / 'island.json').read_text(encoding='utf-8'))
    bridges = {tuple(cell) for cell in island['bridges']}
    land = sorted({(col, row) for row, left, right in island['rows']
                   for col in range(left, right + 1)} - bridges)
    return {'land': land, 'bridges': sorted(bridges)}


def _rectangle(plot, land):
    if not isinstance(plot, dict) or plot.get('type') != 'plot':
        raise ValueError('松江地图只接受一级改良农田地块。')
    plot_id, col, row, width, height = (plot.get(key) for key in ('id', 'x', 'y', 'w', 'h'))
    if any(type(value) is not int for value in (plot_id, col, row, width, height)) or not (
        1 <= plot_id < 1000000 and (width, height) in ((2, 3), (3, 2))
    ):
        raise ValueError('农田编号、坐标或尺寸无效。')
    cells = {(cell_col, cell_row) for cell_col in range(col, col + width)
             for cell_row in range(row, row + height)}
    if not cells <= land:
        raise ValueError('农田不能放到岛外或桥上。')
    return {'id': plot_id, 'x': col, 'y': row, 'w': width, 'h': height, 'type': 'plot'}, cells


def validate_layout(layout):
    if not isinstance(layout, dict) or type(layout.get('version')) is not int or layout['version'] != 1:
        raise ValueError('松江地图版本无效。')
    land = set(load_island()['land'])
    plots, roads = layout.get('plots'), layout.get('roads')
    if not isinstance(plots, list) or not 1 <= len(plots) <= 28 or not isinstance(roads, list) or len(roads) > len(land):
        raise ValueError('农田或小路数量无效。')

    clean_plots, clean_roads = [], []
    occupied, ids = set(), set()
    for plot in plots:
        clean, cells = _rectangle(plot, land)
        if clean['id'] in ids or occupied & cells:
            raise ValueError('农田编号重复或地块重叠。')
        clean_plots.append(clean)
        ids.add(clean['id'])
        occupied.update(cells)

    for road in roads:
        if not isinstance(road, list) or len(road) != 2 or any(type(value) is not int for value in road):
            raise ValueError('小路坐标无效。')
        cell = tuple(road)
        if cell not in land or cell in occupied:
            raise ValueError('小路不能重叠，或画在岛外、桥上及农田上。')
        clean_roads.append(road)
        occupied.add(cell)

    marker, next_id = (layout.get(key) for key in ('marker', 'nextId'))
    if (type(marker) is not int or marker != SEARCH_ANCHOR[0]
            or not any(tuple(plot[key] for key in ('id', 'x', 'y', 'w', 'h')) == SEARCH_ANCHOR
                       for plot in clean_plots)):
        raise ValueError('P27 是按截图校准的桥边搜索起点，不能移动、旋转或删除。')
    if type(next_id) is not int or not max(ids) < next_id <= 1000000:
        raise ValueError('下一农田编号无效。')
    saved_route = layout.get('route', [])
    if (not isinstance(saved_route, list) or any(type(key) is not int for key in saved_route)
            or (saved_route and (len(saved_route) != len(ids) or set(saved_route) != ids))):
        raise ValueError('生产顺序必须恰好经过每块农田一次。')
    route = _top_down_route(clean_plots, marker)
    return dict(version=1, plots=clean_plots, roads=clean_roads, marker=marker, nextId=next_id, route=route)


def load_original_layout():
    return read_layout(ORIGINAL_LAYOUT_PATH, validate_layout)


def load_layout():
    try:
        return read_layout(LOCAL_LAYOUT_PATH, validate_layout)
    except FileNotFoundError:
        return load_original_layout()


def load_production_route():
    layout = load_layout()
    if len(layout['plots']) != 28:
        raise ValueError('松江地图编辑中：必须补齐 28 块农田后才能按图生产。')
    plots = {plot['id']: [plot[key] for key in ('x', 'y', 'w', 'h')] for plot in layout['plots']}
    return plots, layout['route']


def save_layout(layout, previous):
    return save_if_unchanged(LOCAL_LAYOUT_PATH, validate_layout(layout), previous, load_layout)
