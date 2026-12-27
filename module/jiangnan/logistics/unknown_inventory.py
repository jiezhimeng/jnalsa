"""Retry missing warehouse readings on the current map without switching cities."""
from datetime import datetime, timedelta

from module.jiangnan.core.city_metadata import CITY_NAME_TO_KEY
from module.jiangnan.core.resource import SHAOXING_MERCHANT_RESOURCES, WAREHOUSE_SPECIAL_RESOURCES
from module.jiangnan.logistics.inventory_state import JiangnanInventoryState, resources_for_city
from module.jiangnan.logistics.warehouse import JiangnanWarehouse
from module.logger import logger


def due_targets(state, city, minutes, now):
    snapshot = state.data.get('inventory_snapshot', {}).get(city, {})
    inventory = state.load_inventories((city,))[city]
    # A completely uninitialized city needs the regular baseline scan.
    if not inventory:
        return set()
    failed = snapshot.get('failed_checks', {})
    # Retry each missing item independently.
    # Keep the old city-wide clock only for pre-migration snapshots.
    attempts = snapshot.get('retry_attempts')
    due = set()
    for name in resources_for_city(city):
        if inventory.get(name, -1) >= 0 and name not in failed:
            continue
        stamp = snapshot.get('retry_at') if attempts is None else attempts.get(name)
        last = state._parse_time(stamp or snapshot.get('scan_time'))
        if last is None or now < last or now >= last + timedelta(minutes=minutes):
            due.add(name)
    return due


def read_targets(warehouse, city, targets):
    merchant = targets.intersection(SHAOXING_MERCHANT_RESOURCES) if city == '绍兴府' else set()
    special = targets.intersection(WAREHOUSE_SPECIAL_RESOURCES)
    ordinary = targets - special - merchant
    readings = {}
    if city == '绍兴府' and (ordinary or special):
        if not warehouse.select_shaoxing_warehouse('城市'):
            return {}
    if ordinary:
        values = warehouse.find_warehouse_targets(ordinary)
        if values is None:
            return {}
        readings.update(values)
    if special:
        readings.update(warehouse.find_warehouse_special_targets(special) or {})
    if merchant:
        warehouse.warehouse_capacity = warehouse.merchant_capacity
        readings.update(warehouse.scan_shaoxing_merchant(
            target_resources=merchant, prefer_current=True,
        ) or {})
    return {name: int(value) for name, value in readings.items()
            if name in targets and str(value).isdecimal()}


def retry_on_visit(visitor, city, now=None):
    key = CITY_NAME_TO_KEY.get(city)
    if not key or getattr(visitor.config, '_jiangnan_visit_key', None) != key:
        return True
    return retry_in_current_city(visitor, city, now)


def retry_in_current_city(visitor, city, now=None):
    """Return whether the original task can continue on its city map."""
    config = visitor.config
    key = CITY_NAME_TO_KEY.get(city)
    task = JiangnanInventoryState.TASK
    if not key or config.task.command == task:
        return True
    settings = config.data.get(task, {})
    row = settings.get('warehouse_' + key, {})
    if settings.get('Scheduler', {}).get('Enable') is not True or row.get('Scan') is not True:
        return True
    minutes = settings.get('WarehouseScan', {}).get('UnknownRetryMinutes', 60)
    if type(minutes) is not int or not 0 <= minutes <= 1440:
        minutes = 60
    now = now or datetime.now()
    full_scan = JiangnanInventoryState._parse_time(row.get('NextRun'))
    if not minutes or (full_scan and full_scan <= now):
        return True

    state = getattr(config, '_jiangnan_inventory_state', None) or JiangnanInventoryState(config)
    targets = due_targets(state, city, minutes, now)
    if not targets:
        return True
    visitor.device.screenshot()
    if not visitor.is_unobstructed_main() or visitor.read_current_city_from_seal() != city:
        logger.info(f'Skip unknown stock retry: city not confirmed for {city}')
        return True

    warehouse = JiangnanWarehouse(config=config, device=visitor.device)
    warehouse._warehouse_baseline = state.load_inventories((city,))[city]
    warehouse.warehouse_capacity = state.load_capacities((city,)).get(city)
    warehouse.merchant_capacity = state.special_capacities().get(city, {}).get('绍兴商行')
    snapshot = state.data.setdefault('inventory_snapshot', {}).setdefault(city, {'inventory': {}})
    snapshot['retry_at'] = state._time_text(now)
    snapshot.setdefault('retry_attempts', {}).update(dict.fromkeys(sorted(targets), snapshot['retry_at']))
    # Persist even failed attempts so the next task in this city won't repeat them.
    state.save()
    logger.attr('UnknownStockRetry', (city, sorted(targets)))
    try:
        opened = warehouse.goto_warehouse()
        readings = read_targets(warehouse, city, targets) if opened else {}
    finally:
        restored = warehouse.ui_goto_main()
    current = state.load_inventories((city,))[city]
    # Attempts only throttle retries. Preserve the original scan failure and
    # observation time until a successful reading supersedes them.
    failed = snapshot.get('failed_checks', {})
    valid = {k: v for k, v in readings.items() if current.get(k, -1) < 0 or k in failed}
    if valid:
        state.reconcile_live_inventory(city, valid, reason='同城未知库存补扫')
    logger.attr('UnknownStockRecovered', (city, valid, sorted(targets - valid.keys())))
    return restored
