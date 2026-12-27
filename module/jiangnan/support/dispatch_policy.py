"""Validated settings shared by task selection and production planning."""
from collections import namedtuple

Policy = namedtuple('Policy', 'tasks minutes seconds merge rotation forecast weighted')


def policy(data):
    settings = data.get('JiangnanDispatchSettings', {}) if isinstance(data, dict) else {}
    visit = settings.get('VisitPolicy', {})
    supply = settings.get('SupplyPolicy', {})

    def number(group, key, default, low, high):
        value = group.get(key)
        return value if type(value) is int and low <= value <= high else default

    return Policy(
        number(visit, 'TaskLimit', 6, 1, 12),
        number(visit, 'VisitMinutes', 10, 1, 30),
        number(visit, 'ProductionSeconds', 300, 60, 900),
        number(visit, 'MergeSeconds', 90, 0, 300),
        number(supply, 'RotationInterval', 4, 1, 12),
        number(supply, 'ForecastHours', 24, 1, 48),
        supply.get('CapacityWeight') is not False,
    )
