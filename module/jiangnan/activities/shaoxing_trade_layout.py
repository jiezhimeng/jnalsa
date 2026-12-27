"""Shared layout for the Yuezhou map editor and the restocking scanner."""

from pathlib import Path
import re

from module.jiangnan.core.resource import (
    SHAOXING_MERCHANT_CATEGORIES, SHAOXING_MERCHANT_CATEGORY_BY_PRODUCT, SHAOXING_PRODUCT_ALIASES,
)
from module.jiangnan.storage.map_layout_store import LayoutChangedError, layout_lock, read_layout, write_layout


ASSET_DIR = Path(__file__).resolve().parents[3] / 'assets/jiangnan/activities/shaoxing_trade_house'
MAP_DIR = ASSET_DIR / 'map'
ORIGINAL_LAYOUT_PATH = MAP_DIR / 'layout.json'
LOCAL_LAYOUT_PATH = MAP_DIR / 'layout.local.json'
MAP_ID = 'yuezhou-20261203'
UPSTAIRS_MAP_ID = 'yuezhou-upstairs-20261214'
UPSTAIRS_ORIGINAL_PATH = MAP_DIR / 'layout.upstairs.json'
UPSTAIRS_LOCAL_PATH = MAP_DIR / 'layout.upstairs.local.json'
DIRECTIONS = {'xp': (1, 0), 'xn': (-1, 0), 'yp': (0, 1), 'yn': (0, -1)}
DEFAULT_SHELF_LEVEL = 5
# Level -> (capacity, base units per sale).
SHELF_LEVELS = {1: (50, 10), 2: (100, 20), 3: (150, 30), 4: (200, 40), 5: (300, 60)}
LEVEL_BY_CAPACITY = {capacity: level for level, (capacity, _) in SHELF_LEVELS.items()}
SCENERY_TYPES = {
    '试吃台': dict(category='食物', amount=10, label='食品', icon='食'),
    '试履长凳': dict(category='鞋履', amount=10, label='鞋履', icon='鞋'),
    '穿衣镜': dict(category='服装', amount=5, label='服装', icon='衣'),
    '试妆镜': dict(effect='经过顾客的胭脂需求减少 5 份', icon='妆'),
    '发财竹': dict(effect='美化购物环境', icon='竹'),
}
FLOOR_CATEGORIES = {
    False: ('食物', '杂货', '饰品', '鞋履'),
    True: ('饰品', '鞋履', '帽子', '服装'),
}
FLOOR_PRODUCTS = {
    upstairs: {name: category for category in categories for name in SHAOXING_MERCHANT_CATEGORIES[category]}
    for upstairs, categories in FLOOR_CATEGORIES.items()
}
FLOOR_SCENERY = {
    False: ('试吃台', '试妆镜', '试履长凳', '发财竹'),
    True: ('试履长凳', '穿衣镜', '发财竹'),
}


def footprint(point):
    x, y = point['x'], point['y']
    if point['kind'] in ('scenery', 'door') and not point.get('dir'):
        return ((x, y),)
    dx, dy = DIRECTIONS[point['dir']]
    return (x, y), (x + dx, y + dy)


def shelf_category(point):
    return SHAOXING_MERCHANT_CATEGORY_BY_PRODUCT.get(point.get('product'), point.get('shelf_category'))


def shelf_bonuses(layout):
    """Count matching shelves on both ends. Untyped v3 axes retain their original +10."""
    points = layout['points']
    occupied = {cell: key for key, point in points.items() if point['kind'] == 'shelf'
                for cell in footprint(point)}
    result = {}
    for point in points.values():
        axis = point.get('bonus_axis')
        if point['kind'] != 'scenery' or axis not in ('x', 'y'):
            continue
        rule = SCENERY_TYPES.get(point.get('scenery_type'))
        if rule and 'category' not in rule:
            continue
        dx, dy = DIRECTIONS[axis + 'p']
        first, *rest = footprint(point)
        last = rest[0] if rest else first
        for cell in ((first[0] - dx, first[1] - dy), (last[0] + dx, last[1] + dy)):
            if cell in occupied:
                key = occupied[cell]
                if not rule or shelf_category(points[key]) == rule['category']:
                    result[key] = result.get(key, 0) + (rule['amount'] if rule else 10)
    return result


def walkable_cells(layout):
    occupied = {cell for p in layout['points'].values() if p['kind'] != 'door' for cell in footprint(p)}
    return {tuple(map(int, key.split(','))) for key, kind in layout['tiles'].items() if kind == 'f'} - occupied


def route_endpoints(layout, walkable):
    doors = [p for p in layout['points'].values() if p['kind'] == 'door']
    named = {p['name'].strip(): p for p in doors}
    if '入口' in named and '出口' in named:
        doors = [named['入口'], named['出口']]
    if len(doors) != 2:
        return None

    def outer_end(door):
        cells = footprint(door)
        return min(cells, key=lambda c: sum(
            (c[0] + dx, c[1] + dy) in walkable and (c[0] + dx, c[1] + dy) not in cells
            for dx, dy in DIRECTIONS.values()
        ))

    return tuple(outer_end(door) for door in doors)


def route_fits_layout(layout):
    path = [tuple(cell) for cell in layout.get('route', [])]
    if not path:
        return True
    walkable = walkable_cells(layout)
    return (route_endpoints(layout, walkable) == (path[0], path[-1])
            and set(path).issubset(walkable))


def validate_layout(layout, *, upstairs=False):
    map_id = UPSTAIRS_MAP_ID if upstairs else MAP_ID
    if (not isinstance(layout, dict) or layout.get('map') != map_id
            or type(layout.get('version')) is not int or layout['version'] != 3):
        raise ValueError('越州商行地图版本无效。')
    tiles, points = layout.get('tiles'), layout.get('points')
    if not isinstance(tiles, dict) or len(tiles) > 14000 or not isinstance(points, dict) or len(points) > 3000:
        raise ValueError('地块或建筑数量无效。')
    for cell, kind in tiles.items():
        if not isinstance(cell, str) or not re.fullmatch(r'-?\d{1,3},-?\d{1,3}', cell):
            raise ValueError('地块坐标无效。')
        x, y = map(int, cell.split(','))
        if cell != '{},{}'.format(x, y) or not (-160 <= x <= 160 and -160 <= y <= 160) or kind not in ('f', 'b', 'l'):
            raise ValueError('地块坐标或类型无效。')
    occupied = set()
    clean_points = {}
    for key, point in points.items():
        if not isinstance(key, str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,35}', key) or not isinstance(point, dict):
            raise ValueError('建筑编号或格式无效。')
        x, y, kind, direction, name, note = (point.get(field) for field in ('x', 'y', 'kind', 'dir', 'name', 'note'))
        bench = upstairs and kind == 'scenery' and point.get('scenery_type') == '试履长凳'
        if bench and (direction not in ('xp', 'yp') or point.get('bonus_axis') != direction[0]):
            raise ValueError('二楼试履长凳需沿加成轴正向占两格。')
        single = (kind == 'scenery' and not bench) or (upstairs and kind == 'door')
        if (type(x) is not int or type(y) is not int or kind not in ('door', 'scenery', 'shelf')
                or not isinstance(direction, str) or (direction != '' if single else direction not in DIRECTIONS)
                or not isinstance(name, str) or len(name) > 48 or not isinstance(note, str) or len(note) > 120):
            raise ValueError('建筑字段无效。')
        cells = {'{},{}'.format(*cell) for cell in footprint(point)}
        if occupied.intersection(cells) or not cells.issubset(tiles):
            raise ValueError('建筑重叠或未放在已有地块上。')
        if bench and any(tiles[c] != 'f' for c in cells):
            raise ValueError('二楼试履长凳必须放在两格已解锁地板上。')
        occupied.update(cells)
        clean_points[key] = dict(x=x, y=y, kind=kind, dir=direction, name=name, note=note)
        if kind == 'shelf':
            level = point.get('level', DEFAULT_SHELF_LEVEL)
            if type(level) is not int or level not in SHELF_LEVELS:
                raise ValueError('货架等级必须为 1 到 5 的整数。')
            clean_points[key]['level'] = level
        elif 'level' in point:
            raise ValueError('只有货架可以设置等级。')
        if 'scenery_type' in point:
            subtype = point['scenery_type']
            if kind != 'scenery' or subtype not in FLOOR_SCENERY[upstairs]:
                raise ValueError(f'{key} 的造景类型不适用于当前楼层。')
            if ('category' in SCENERY_TYPES[subtype]) != ('bonus_axis' in point):
                raise ValueError('仅售卖加成造景需要设置加成方向。')
            clean_points[key]['scenery_type'] = subtype
        if 'bonus_axis' in point:
            if kind != 'scenery' or point['bonus_axis'] not in ('x', 'y'):
                raise ValueError('只有造景可以设置 X 或 Y 轴售卖加成。')
            clean_points[key]['bonus_axis'] = point['bonus_axis']
        product = point.get('product', '')
        if isinstance(product, str):
            product = SHAOXING_PRODUCT_ALIASES.get(product, product)
        if product != '':
            if kind != 'shelf' or not isinstance(product, str) or product not in FLOOR_PRODUCTS[upstairs]:
                raise ValueError(f'{key} 的货架商品不适用于当前楼层。')
            clean_points[key]['product'] = product
        if 'shelf_category' in point:
            category = point['shelf_category']
            if kind != 'shelf' or category not in FLOOR_CATEGORIES[upstairs]:
                raise ValueError(f'{key} 的货架类型不适用于当前楼层。')
            if product and SHAOXING_MERCHANT_CATEGORY_BY_PRODUCT[product] != category:
                raise ValueError('货架类型与商品不匹配。')
            if not product:
                clean_points[key]['shelf_category'] = category
    result = {'map': map_id, 'version': 3, 'tiles': dict(tiles), 'points': clean_points}
    if 'route' in layout:
        route = layout['route']
        if (not isinstance(route, list) or len(route) > 14000
                or any(not isinstance(cell, (tuple, list)) or len(cell) != 2
                       or any(type(n) is not int or abs(n) > 160 for n in cell) for cell in route)):
            raise ValueError('路线格坐标无效。')
        cells = [tuple(cell) for cell in route]
        if (len(set(cells)) != len(cells)
                or any(abs(a[0] - b[0]) + abs(a[1] - b[1]) != 1 for a, b in zip(cells, cells[1:]))):
            raise ValueError('路线需要逐格相连，每格只能经过一次。')
        result['route'] = [list(cell) for cell in cells]
    return result


def load_original_layout(*, upstairs=False):
    path = UPSTAIRS_ORIGINAL_PATH if upstairs else ORIGINAL_LAYOUT_PATH
    return read_layout(path, lambda data: validate_layout(data, upstairs=upstairs))


def load_layout(*, upstairs=False):
    path = UPSTAIRS_LOCAL_PATH if upstairs else LOCAL_LAYOUT_PATH
    if path.is_file():
        return read_layout(path, lambda data: validate_layout(data, upstairs=upstairs))
    return load_original_layout(upstairs=upstairs)


def save_layout(layout, previous, *, upstairs=False):
    clean = validate_layout(layout, upstairs=upstairs)
    if clean.get('route') != previous.get('route') and not route_fits_layout(clean):
        raise ValueError('路线必须沿可通行地板，从入口连到出口。')
    path = UPSTAIRS_LOCAL_PATH if upstairs else LOCAL_LAYOUT_PATH
    with layout_lock(path):
        current = load_layout(upstairs=upstairs)
        # An editor can stay open across a restock. Only scanner-owned levels may drift.
        expected = dict(previous, points=dict(previous['points']))
        for key, point in current['points'].items():
            if point['kind'] != 'shelf' or previous['points'].get(key, {}).get('kind') != 'shelf':
                continue
            expected['points'][key] = dict(previous['points'][key], level=point['level'])
            if clean['points'].get(key, {}).get('kind') == 'shelf':
                clean['points'][key]['level'] = point['level']
        if expected != current:
            raise LayoutChangedError('本地地图已被其他页面或脚本修改。')
        write_layout(path, clean)
    return clean


def update_shelf_levels(snapshot, observations, *, upstairs=False):
    """Merge unambiguous readings once per scan, only for unchanged shelf identities."""
    changes = {key: level for key, level in observations.items()
               if level in SHELF_LEVELS and snapshot['points'].get(key, {}).get('kind') == 'shelf'
               and snapshot['points'][key].get('level') != level}
    if not changes:
        return {}
    path = UPSTAIRS_LOCAL_PATH if upstairs else LOCAL_LAYOUT_PATH
    with layout_lock(path):
        current = load_layout(upstairs=upstairs)
        if current['map'] != snapshot['map'] or current['tiles'] != snapshot['tiles']:
            return {}
        applied = {}
        for key, level in changes.items():
            point = current['points'].get(key)
            if point == snapshot['points'][key]:
                point['level'] = level
                applied[key] = level
        if applied:
            write_layout(path, current)
        return applied


def project_cell(x, y):
    return 54.0 * (x - y), 26.87 * (x + y)


def shelf_projections(layout, *, products_only=False):
    """Project each shelf's center and both occupied cells."""
    for key, point in layout['points'].items():
        if point['kind'] == 'shelf':
            cells = footprint(point)
            if products_only and (not point.get('product')
                                  or any(layout['tiles'].get(f'{x},{y}') == 'l' for x, y in cells)):
                continue
            (x0, y0), (x1, y1) = cells
            yield key, project_cell((x0 + x1) / 2, (y0 + y1) / 2), cells
