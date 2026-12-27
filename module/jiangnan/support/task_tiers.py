"""Read-only production bands shared by the scheduler, city runner and UI."""
from datetime import datetime
from types import SimpleNamespace

from module.jiangnan.core.city_metadata import CITY_KEY_TO_NAME, CITY_KEY_TO_PRODUCTION_TASK, PRODUCTION_TASK_TO_CITY_KEY
from module.jiangnan.core.resource import SHAOXING_MERCHANT_RESOURCES


DEFAULT_LIMITS = (25, 50)


def parse_limits(value):
    parts = str(value).replace('，', ',').split(',')
    if len(parts) != 2 or not all(s.strip().isdecimal() and len(s.strip()) <= 2 for s in parts):
        raise ValueError('Expected two percentages')
    limits = tuple(map(int, parts))
    if not 0 < limits[0] < limits[1] < 97:
        raise ValueError('Production limits must increase below 97%')
    return limits


def configured_limits(settings):
    # Old five-range profiles retain their first two cutoffs and Low/Medium/High.
    value = str(settings.get('Limits', '')).replace('，', ',')
    if len(value.split(',')) == 4 and ('Upper' in settings or 'Full' in settings):
        value = ','.join(value.split(',')[:2])
    try:
        return parse_limits(value)
    except ValueError:
        return DEFAULT_LIMITS


def stock_tier(amount, capacity, limits=DEFAULT_LIMITS):
    if amount is None or amount < 0 or not capacity or capacity <= 0:
        return 5
    # The first interval excludes the cutoff. The second includes both ends.
    if 100 * amount < limits[0] * capacity:
        return 1
    return 2 if 100 * amount <= limits[1] * capacity else 3


def product_tiers(state, city, data=None):
    settings = (data or {}).get('JiangnanTaskTiers', {}).get('ProductionBands', {})
    limits = configured_limits(settings)
    return {item: stock_tier(amount, limit, limits)
            for item, (amount, limit) in product_stock_levels(state, city).items()}


def product_stock_levels(state, city):
    """Use the same stock and capacity for band selection and within-band ordering."""
    # Use remaining goods, net of starts. Neither ships nor unfinished batches
    # can be consumed yet. Keep the existing 97% gate independent.
    stock = state.available_for_supply([city]).get(city, {})
    capacity = state.load_capacities([city]).get(city)
    special = state.special_capacities().get(city, {})
    result = {}
    for item, amount in stock.items():
        limit = capacity
        group, members = state._special_capacity_group(item)
        if city == '绍兴府' and item in SHAOXING_MERCHANT_RESOURCES:
            limit = special.get('绍兴商行')
        elif group:
            limit = special.get(group)
            values = [stock.get(name, -1) for name in members]
            amount = sum(values) if min(values) >= 0 else -1
        try:
            limit = int(limit or 0)
        except (TypeError, ValueError):
            limit = 0
        if amount is not None and amount >= 0 and limit > 0:
            result[item] = (amount, limit)
    return result


def ordinary_tiers(data, bands):
    settings = data.get('JiangnanTaskTiers', {}).get('ProductionBands', {})
    mapping = {}
    for index, key in enumerate(('Low', 'Medium', 'High'), 1):
        value = settings.get(key)
        mapping[index] = value if type(value) is int and 1 <= value <= 5 else index
    return {item: mapping.get(band, 5) for item, band in bands.items()}


def effective_tiers(state, city, data, support):
    local = ordinary_tiers(data, product_tiers(state, city, data))
    assigned = {item: band for (source, item), band in support.items() if source == city}
    for item, tier in ordinary_tiers(data, assigned).items():
        if item in local:
            local[item] = min(local[item], tier)
    return local


def production_plan(config, commands, now):
    from module.jiangnan.logistics.inventory_state import JiangnanInventoryState
    from module.jiangnan.production.city_production import JiangnanCityProduction as City
    from module.jiangnan.production.multi_product_production import JiangnanMultiProductProduction as Multi
    from module.jiangnan.production.production import JiangnanProduction as Single

    from module.jiangnan.production.city_supply import supply_plan

    plan = {}
    support = None
    modified = getattr(config, 'modified', {})
    state = JiangnanInventoryState(config, read_only=True)
    for command in commands:
        key = PRODUCTION_TASK_TO_CITY_KEY.get(command)
        if not key or CITY_KEY_TO_PRODUCTION_TASK.get(key) != command:
            continue
        city = CITY_KEY_TO_NAME[key]
        if support is None:
            support = supply_plan(config, state, now)[0]
        bands = effective_tiers(state, city, config.data, support)
        groups = {i: {} for i in range(1, 6)}
        for facility, name, _ in City.facilities_for_task(command):
            row = config.data[command].get('city_facility_' + name, {})
            prefix = f'{command}.city_facility_{name}.'
            enabled = modified.get(prefix + 'Enable', row.get('Enable'))
            if not enabled or not config.data.get(name, {}).get('ProductionFacilitySettings', {}).get('Enable'):
                continue
            clock = state._parse_time(modified.get(prefix + 'NextRun', row.get('NextRun')))
            if clock and clock > now:
                continue
            products = Multi.configured_products(config, name)
            if products is None:
                products = ('蔬菜' if name == 'JiangnanFarmProduction' else Single.FACILITY_RESOURCES.get(facility),)
            for item in products:
                if item:
                    groups[bands.get(item, 5)].setdefault(name, set()).add(item)
        for tier in groups:
            if groups[tier]:
                plan[command] = (tier, groups[tier])
                break
        else:
            # Permit layout discovery and stale-clock repair at lowest priority.
            plan[command] = (5, {})
    return plan


def tier_view(data, now=None):
    """Build a transient display view without writing computed bands to disk."""
    from module.config.deep import deep_get
    settings = data.get('JiangnanTaskTiers', {})
    tiers = dict(settings.get('TaskTier', {}))
    if not settings:
        return data, {}
    config = SimpleNamespace(data=data, modified={}, cross_get=lambda keys, default=None: deep_get(data, keys, default))
    plan = production_plan(config, (cmd for cmd in CITY_KEY_TO_PRODUCTION_TASK.values() if cmd in data), now or datetime.now())
    tiers.update({name: band for name, (band, _) in plan.items()})
    return dict(data, JiangnanTaskTiers=dict(settings, TaskTier=tiers)), plan
