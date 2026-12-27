import json
import re
from typing import NamedTuple

from module.jiangnan.core.resource import (
    SHAOXING_MERCHANT_RESOURCES,
    WAREHOUSE_OCR_ALIASES,
    WAREHOUSE_RESOURCE_POSITION,
    WAREHOUSE_RESOURCE_ROWS,
    WAREHOUSE_RESOURCES,
    WAREHOUSE_SPECIAL_RESOURCES,
)
from module.jiangnan.core.city_metadata import CITY_NAME_TO_KEY
from module.logger import logger


# 游戏仓库显示的完整名称是“海月壳”，而库存与图标模块历史上使用
# 短名“海月”。位置表读取时统一到内部短名，写回时恢复完整显示名称。
WAREHOUSE_LAYOUT_ALIASES = {
    '海月壳': '海月',
}


PAGE_WAREHOUSE = 'warehouse'
PAGE_MERCHANT_WAREHOUSE = 'merchant_warehouse'
PAGE_ALLOCATION = 'allocation'
PAGE_CITY = 'city'
PAGE_PRODUCTION = 'production'

CITY_LAYOUT_NAMES = (
    '应天府', '苏州府',
    '杭州府', '松江府',
    '鸡鸣山', '徽州府',
    '扬州府', '绍兴府',
    '宁波府', '江宁县',
    '白雪镇', '棕影岛',
    '龙宫', '椰子岛',
)

CITY_LAYOUT_KEYS = CITY_NAME_TO_KEY

PAGE_CONFIG = {
    PAGE_WAREHOUSE: (
        'JiangnanAuxiliaryWarehouseLayout.WarehouseLayout.Distribution',
        2,
    ),
    PAGE_MERCHANT_WAREHOUSE: (
        'JiangnanAuxiliaryWarehouseLayout.Storage.Storage.MerchantDistribution',
        2,
    ),
    PAGE_CITY: (
        'JiangnanAuxiliaryCityLayout.CityLayout.Distribution',
        2,
    ),
}
LEARNING_STATUS_KEY = (
    'JiangnanAuxiliaryAllocationLayout.LayoutLearning.Status'
)


def allocation_layout_page(city):
    """Return the independent allocation-layout page for a source city."""
    city = str(city or '').strip()
    city_key = CITY_LAYOUT_KEYS.get(city, city)
    if city_key not in CITY_LAYOUT_KEYS.values():
        raise KeyError(f'Unknown allocation source city: {city}')
    return f'{PAGE_ALLOCATION}_{city_key}'


def production_layout_page(city):
    """Return the independent production-building layout for one city."""
    city = str(city or '').strip()
    city_key = CITY_LAYOUT_KEYS.get(city, city)
    if city_key not in CITY_LAYOUT_KEYS.values():
        raise KeyError(f'Unknown production city: {city}')
    return f'{PAGE_PRODUCTION}_{city_key}'


def page_config(page):
    if page in PAGE_CONFIG:
        return PAGE_CONFIG[page]
    prefix = f'{PAGE_ALLOCATION}_'
    if str(page).startswith(prefix):
        city_key = str(page)[len(prefix):]
        if city_key in CITY_LAYOUT_KEYS.values():
            return (
                'JiangnanAuxiliaryAllocationLayout.'
                f'allocation_{city_key}.Distribution',
                4,
            )
    prefix = f'{PAGE_PRODUCTION}_'
    if str(page).startswith(prefix):
        city_key = str(page)[len(prefix):]
        if city_key in CITY_LAYOUT_KEYS.values():
            return (
                'JiangnanAuxiliaryProductionLayout.'
                f'production_layout_{city_key}.Distribution',
                5,
            )
    # Compatibility for callers that have not supplied a source city yet.
    if page == PAGE_ALLOCATION:
        return (
            'JiangnanAuxiliaryAllocationLayout.'
            'allocation_yingtianfu.Distribution',
            4,
        )
    raise KeyError(f'Unknown auxiliary layout page: {page}')


def default_warehouse_layout():
    """仓库普通区为两列；底部两组徽州特产按同一行对齐。"""
    result = {}
    for resource, position in WAREHOUSE_RESOURCE_POSITION.items():
        result[resource] = (
            int(position['row']),
            0 if position['side'] == 'left' else 1,
        )

    first_special_row = len(WAREHOUSE_RESOURCE_ROWS)
    right = WAREHOUSE_SPECIAL_RESOURCES[:4]
    left = WAREHOUSE_SPECIAL_RESOURCES[4:]
    for offset, resource in enumerate(left):
        result[resource] = (first_special_row + offset, 0)
    for offset, resource in enumerate(right):
        result[resource] = (first_special_row + offset, 1)
    return result


def default_allocation_layout():
    resources = WAREHOUSE_RESOURCES + WAREHOUSE_SPECIAL_RESOURCES
    return {
        resource: divmod(index, 4)
        for index, resource in enumerate(resources)
    }


def default_city_layout():
    return {
        city: divmod(index, 2)
        for index, city in enumerate(CITY_LAYOUT_NAMES)
    }


DEFAULT_LAYOUTS = {
    PAGE_WAREHOUSE: default_warehouse_layout(),
    PAGE_MERCHANT_WAREHOUSE: {
        resource: divmod(index, 2)
        for index, resource in enumerate(SHAOXING_MERCHANT_RESOURCES)
    },
    PAGE_ALLOCATION: default_allocation_layout(),
    PAGE_CITY: default_city_layout(),
}


def default_layout(page):
    if page == PAGE_WAREHOUSE:
        return DEFAULT_LAYOUTS[PAGE_WAREHOUSE]
    if page == PAGE_MERCHANT_WAREHOUSE:
        return DEFAULT_LAYOUTS[PAGE_MERCHANT_WAREHOUSE]
    if page == PAGE_CITY:
        return DEFAULT_LAYOUTS[PAGE_CITY]
    if page == PAGE_ALLOCATION or str(page).startswith(f'{PAGE_ALLOCATION}_'):
        return DEFAULT_LAYOUTS[PAGE_ALLOCATION]
    if str(page).startswith(f'{PAGE_PRODUCTION}_'):
        # Each city owns a different filtered building list.  It is learned
        # from the live search page instead of borrowing another city's list.
        return {}
    raise KeyError(f'Unknown auxiliary layout page: {page}')


def serialize_layout(layout, page):
    """UI 按“行号: 从左到右的货物”显示，便于整体调整顺序。"""
    _, columns = page_config(page)
    max_row = max((position[0] for position in layout.values()), default=-1)
    by_position = {
        tuple(position): (
            # 游戏实际显示“海月壳”；内部库存/图标仍使用已经兼容的
            # 短名“海月”，写回辅助信息时恢复用户可见的完整名称。
            '海月壳' if page == PAGE_WAREHOUSE and name == '海月' else name
        )
        for name, position in layout.items()
    }
    lines = []
    for row in range(max_row + 1):
        values = []
        for column in range(columns):
            values.append(by_position.get((row, column), '-'))
        # 部分城市调配页的最后一行不足整行。末尾空列无需用“-”展示；解析器仍兼容
        # 用户已有配置中的占位符。
        while values and values[-1] == '-':
            values.pop()
        lines.append(f'{row + 1}: {", ".join(values)}')
    return '\n'.join(lines)


_DEFAULT_TEXT = {page: serialize_layout(layout, page) for page, layout in DEFAULT_LAYOUTS.items()}
DEFAULT_WAREHOUSE_LAYOUT_TEXT = _DEFAULT_TEXT[PAGE_WAREHOUSE]
DEFAULT_ALLOCATION_LAYOUT_TEXT = _DEFAULT_TEXT[PAGE_ALLOCATION]


class _LayoutIndex(NamedTuple):
    text: str
    positions: dict
    resources: dict


class ResourceLayoutManager:
    """读取可编辑位置表，并在连续三次确认错误后自学习更新。"""

    def __init__(self, config):
        self.config = config
        self._cache = {}

    @staticmethod
    def _normalize_resource(value):
        return ''.join(re.findall(r'[\u3400-\u9fff]+', str(value or '')))

    @classmethod
    def _normalize_layout_item(cls, page, value):
        if str(page).startswith(f'{PAGE_PRODUCTION}_'):
            # 等级和同等级建筑数量是生产结果标签的一部分，例如
            # “4级餐馆(2)”。保留数字，括号本身不影响解析。
            return ''.join(re.findall(
                r'[\u4e00-\u9fffA-Za-z0-9]+', str(value or '')
            ))
        resource = cls._normalize_resource(value)
        if page == PAGE_MERCHANT_WAREHOUSE:
            return WAREHOUSE_OCR_ALIASES.get(resource, resource)
        if page == PAGE_WAREHOUSE:
            return WAREHOUSE_LAYOUT_ALIASES.get(resource, resource)
        return resource

    def _index(self, page):
        key, _ = page_config(page)
        modified = getattr(self.config, 'modified', {})
        if key in modified:
            text = modified[key]
        else:
            # City-specific production and allocation pages start empty.
            text = self.config.cross_get(keys=key, default=_DEFAULT_TEXT.get(page, ''))
        cached = self._cache.get(page)
        if cached is None or cached.text != text:
            positions = self.parse_layout(page, text)
            resources = {}
            for name, position in positions.items():
                # As in the original linear lookup, the first match wins.
                resources.setdefault(position, name)
            cached = _LayoutIndex(text, positions, resources)
            self._cache[page] = cached
        return cached

    def load(self, page):
        return dict(self._index(page).positions)

    @classmethod
    def parse_layout(cls, page, text):
        _, columns = page_config(page)
        default = default_layout(page)
        is_production = str(page).startswith(f'{PAGE_PRODUCTION}_')
        parsed = {}
        for raw_line in str(text or '').splitlines():
            grid = re.match(r'^\s*(\d+)\s*[:：]\s*(.+?)\s*$', raw_line)
            if grid:
                row = int(grid.group(1)) - 1
                values = re.split(r'[,，]', grid.group(2))
                for column, raw_resource in enumerate(values[:columns]):
                    resource = cls._normalize_layout_item(page, raw_resource)
                    if (
                        resource
                        and row >= 0
                        and (
                            resource in default
                            or is_production
                        )
                    ):
                        parsed[resource] = (row, column)
                continue
            matched = re.match(
                r'^\s*([^:：]+)\s*[:：]\s*(\d+)\s*[,，]\s*(\d+)\s*$',
                raw_line,
            )
            if not matched:
                continue
            resource = cls._normalize_layout_item(page, matched.group(1))
            row = int(matched.group(2)) - 1
            column = int(matched.group(3)) - 1
            if (
                not resource
                or row < 0
                or not 0 <= column < columns
                or (
                    resource not in default
                    and not is_production
                )
            ):
                logger.warning(
                    f'Ignore invalid {page} resource layout: {raw_line}'
                )
                continue
            parsed[resource] = (row, column)

        # 物资调配页的配置仅列出黄边“本地可生产”物资。
        # 因此未写的货物是有意排除，不能再用完整默认表
        # 补回。仓库和城镇位置表仍保留原有容错。
        if str(page).startswith((
            f'{PAGE_ALLOCATION}_', f'{PAGE_PRODUCTION}_',
        )):
            return parsed
        result = dict(default)
        result.update(parsed)
        return result

    def replace_layout(self, page, layout):
        """用一次完整页面扫描结果替换对应城市的辅助位置表。"""
        default = default_layout(page)
        accepts_dynamic = str(page).startswith(f'{PAGE_PRODUCTION}_')
        cleaned = {
            str(resource): (int(position[0]), int(position[1]))
            for resource, position in dict(layout).items()
            if (accepts_dynamic and self._normalize_layout_item(page, resource))
            or resource in default
        }
        key, columns = page_config(page)
        if (not cleaned or len(cleaned) != len(layout)
                or len(set(cleaned.values())) != len(cleaned)
                or any(row < 0 or not 0 <= col < columns for row, col in cleaned.values())):
            raise ValueError(f'Invalid or ambiguous auxiliary layout: {page}')
        self._cache.pop(page, None)
        self.config.modified[key] = serialize_layout(cleaned, page)

        status = self._load_status()
        if page in status:
            del status[page]
            self._save_status(status)
        self.config.update()
        logger.info(
            f'Replaced auxiliary layout: page={page}, '
            f'resources={len(cleaned)}'
        )
        return dict(cleaned)

    def replace_status(self, page, status):
        """写入没有格位表的有效状态，例如无生产或码头未修复。"""
        status = str(status or '').strip()
        self._cache.pop(page, None)
        key, _ = page_config(page)
        self.config.modified[key] = status

        learning = self._load_status()
        if page in learning:
            del learning[page]
            self._save_status(learning)
        self.config.update()
        logger.info(
            f'Replaced auxiliary layout status: page={page}, status={status}'
        )
        return status

    def position(self, page, resource):
        return self._index(page).positions.get(str(resource))

    def resource_at(self, page, row, column):
        return self._index(page).resources.get((int(row), int(column)))

    def _load_status(self):
        raw = self.config.modified.get(
            LEARNING_STATUS_KEY, self.config.cross_get(keys=LEARNING_STATUS_KEY, default='{}')
        )
        try:
            value = json.loads(str(raw or '{}'))
        except (TypeError, ValueError, json.JSONDecodeError):
            value = {}
        return value if isinstance(value, dict) else {}

    def _save_status(self, status):
        self.config.modified[LEARNING_STATUS_KEY] = json.dumps(
            status,
            ensure_ascii=False,
            sort_keys=True,
        )

    def confirm_position(self, page, resource, observed, *, evidence=None):
        """Only learn observed moves. A displaced neighbour must have its own evidence."""
        layout = self.load(page)
        _, columns = page_config(page)
        observed = tuple(map(int, observed))
        if resource not in layout or not 0 <= observed[1] < columns or observed[0] < 0:
            return False
        status = self._load_status()
        pending = status.get(page)
        pending = dict(pending) if isinstance(pending, dict) else {}

        # Only follow the chain of occupants affected by this target. Do not
        # import unrelated differences or remove goods absent from a viewport.
        occupied = {position: name for name, position in layout.items()}
        if len(occupied) != len(layout):
            logger.warning(f'Ambiguous saved cells on {page}, require a full scan')
            return False
        last_row = max(row for row, _ in layout.values())
        moves = {}
        name = resource
        evidence = evidence or {}
        while name is not None and name not in moves:
            position = observed if name == resource else evidence.get(name)
            if position is None:
                moves.clear()
                break
            position = tuple(map(int, position))
            if not (0 <= position[0] <= last_row + 1
                    and 0 <= position[1] < columns) or position == layout[name]:
                moves.clear()
                break
            moves[name] = position
            name = occupied.get(position)

        revised = {**layout, **moves}
        if len(set(revised.values())) != len(revised):
            moves.clear()
        # Seeing either partner back at its old location contradicts the swap.
        invalidated = False
        for owner, record in list(pending.items()):
            prior = record.get('change') if isinstance(record, dict) else None
            if not isinstance(prior, dict) or any(
                item in prior and prior[item] != [list(layout[item]), list(pos)]
                for item, pos in {resource: observed, **moves}.items()
            ):
                del pending[owner]
                invalidated = True
        if not moves:
            if pending.pop(resource, None) is None and not invalidated:
                return False
        else:
            # A manual edit or different partner invalidates earlier votes.
            change = {item: [list(layout[item]), list(pos)] for item, pos in moves.items()}
            previous = pending.get(resource)
            count = 1
            if isinstance(previous, dict) and previous.get('change') == change:
                old = previous.get('count')
                if old in (1, 2):
                    count += old
            logger.info(f'Auxiliary position evidence: {page}/{resource}, {change}, {count}/3')
            if count == 3:
                # A running task can outlive a user edit in another window.
                # Re-read before applying an automatic correction.
                reload_config = getattr(self.config, 'load', None)
                if callable(reload_config):
                    reload_config()
                    if self.load(page) != layout or self._load_status() != status:
                        logger.warning(f'Auxiliary settings changed during lookup: {page}')
                        return False
                self.replace_layout(page, revised)
                return True
            pending[resource] = {'change': change, 'count': count}

        if pending:
            status[page] = pending
        else:
            status.pop(page, None)
        self._save_status(status)
        self.config.update()
        return False
