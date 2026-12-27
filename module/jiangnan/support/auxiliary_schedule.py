"""Scheduling rules for the four auxiliary information pages."""

from copy import deepcopy
from datetime import datetime, timedelta

from module.config.deep import deep_get, deep_set
from module.config.utils import DEFAULT_TIME
from module.jiangnan.core.city_metadata import CITY_KEY_TO_PRODUCTION_TASK


TASK = 'JiangnanAuxiliaryScan'
GROUPS = {
    'city': 'AuxiliaryCityScan',
    'warehouse': 'AuxiliaryWarehouseScan',
    'allocation': 'AuxiliaryAllocationScan',
    'production': 'AuxiliaryProductionScan',
}
TARGETS = {
    'city': ('all',),
    'warehouse': ('all',),
    'allocation': tuple(CITY_KEY_TO_PRODUCTION_TASK),
    'production': tuple(CITY_KEY_TO_PRODUCTION_TASK),
}
DEFAULT_INTERVAL_DAYS = 7
RETRY = timedelta(hours=1)


def stored_time(value):
    try:
        value = datetime.fromisoformat(value) if isinstance(value, str) else value
    except ValueError:
        return DEFAULT_TIME
    if isinstance(value, datetime) and value.tzinfo is None:
        return value
    return DEFAULT_TIME


def scan_interval(data, kind):
    days = deep_get(data, [TASK, GROUPS[kind], 'IntervalDays'])
    if type(days) is not int or not 1 <= days <= 9999:
        days = DEFAULT_INTERVAL_DAYS
    return timedelta(days=days)


def scan_state_key(kind, target, field):
    return f'{TASK}.Storage.Storage.{kind}.{target}.{field}'


def manual_scan_time(data, kind):
    return stored_time(deep_get(data, scan_state_key(kind, 'Manual', 'RequestedAt')))


def record_manual_scan_request(data, kind, requested_at, next_run=DEFAULT_TIME):
    kinds = GROUPS if kind == 'all' else (kind,)
    for name in kinds:
        if requested_at > manual_scan_time(data, name):
            deep_set(data, scan_state_key(name, 'Manual', 'RequestedAt'), requested_at)
            deep_set(data, scan_state_key(name, 'Manual', 'NextRun'), next_run)


def scan_deadline(data, kind, target):
    last_scan = stored_time(deep_get(data, scan_state_key(kind, target, 'LastScan')))
    retry = stored_time(deep_get(data, scan_state_key(kind, target, 'RetryAt')))
    manual_scan = manual_scan_time(data, kind)
    scheduled_cycle = stored_time(deep_get(data, scan_state_key(kind, target, 'LastScheduledCycle')))
    if manual_scan > scheduled_cycle:
        override = stored_time(deep_get(data, scan_state_key(kind, 'Manual', 'NextRun')))
        deadline = override if override > DEFAULT_TIME else manual_scan + scan_interval(data, kind)
        # Only a retry from the current schedule can delay an explicit edit.
        retry_cycle = stored_time(deep_get(data, scan_state_key(kind, target, 'RetryCycle')))
        if override > DEFAULT_TIME and retry_cycle != manual_scan:
            retry = DEFAULT_TIME
    else:
        deadline = last_scan + scan_interval(data, kind) if last_scan > DEFAULT_TIME else DEFAULT_TIME
    return max(deadline, retry)


def record_scan_result(modified, kind, target, success, finished_at, scheduled_cycle=None, *, retry_delay=RETRY):
    retry_at = DEFAULT_TIME if success else finished_at + retry_delay
    modified[scan_state_key(kind, target, 'RetryAt')] = retry_at
    if success:
        modified[scan_state_key(kind, target, 'LastScan')] = finished_at
        if scheduled_cycle is not None and scheduled_cycle > DEFAULT_TIME:
            modified[scan_state_key(kind, target, 'LastScheduledCycle')] = scheduled_cycle
    elif scheduled_cycle is not None:
        modified[scan_state_key(kind, target, 'RetryCycle')] = scheduled_cycle
    return retry_at


def scheduled_scans(data):
    for kind, group in GROUPS.items():
        if deep_get(data, [TASK, group, 'AutoScan'], True):
            for target in TARGETS[kind]:
                yield scan_deadline(data, kind, target), kind, target


def next_scan(data):
    return min(scheduled_scans(data), key=lambda scan: scan[0], default=None)


def migrate_production_scan_history(data, old):
    if TASK not in data:
        return
    state_path = [TASK, 'Storage', 'Storage']
    state = deep_get(data, state_path, {})
    deep_set(data, state_path, deepcopy(state) if isinstance(state, dict) else {})
    now = datetime.now()
    legacy_interval = timedelta(days=3)
    for city_key, task in CITY_KEY_TO_PRODUCTION_TASK.items():
        status = f'{task}.CityProductionStatus'
        last = stored_time(deep_get(old, f'{status}.LastLayoutScan'))
        if last == DEFAULT_TIME and TASK not in old:
            # The old automatic deadline was three days after the scan.
            layout = f'JiangnanAuxiliaryProductionLayout.production_layout_{city_key}'
            next_at = stored_time(deep_get(old, f'{layout}.NextScan',
                                           deep_get(old, f'{status}.NextLayoutScan')))
            if DEFAULT_TIME + legacy_interval < next_at <= now + legacy_interval:
                last = next_at - legacy_interval
        key = scan_state_key('production', city_key, 'LastScan')
        if last > stored_time(deep_get(data, key)):
            deep_set(data, key, last)


def sync_schedule(data):
    if TASK not in data:
        return
    task = data[TASK]
    enabled_times = []
    for kind, group in GROUPS.items():
        if group not in task:
            continue
        deadline = min(scan_deadline(data, kind, target) for target in TARGETS[kind])
        task[group]['NextRun'] = deadline
        if task[group].get('AutoScan', True):
            enabled_times.append(deadline)
    task['Scheduler']['Enable'] = bool(enabled_times)
    task['Scheduler']['NextRun'] = min(enabled_times, default=DEFAULT_TIME)
