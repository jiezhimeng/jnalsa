"""Lossless production overrides and runtime records in one atomic profile.

Each block carries its own defaults. An upgrade to template.json must never
change a user's existing values. Unpacked profiles are still accepted.
"""
from collections import Counter
from datetime import datetime

SECTION = '_jiangnan_production_v1'
PREFIXES = ('production_', 'city_facility_', 'farm_', 'improved_farm_', 'multi_product_')
CLOCKS = ('Status', 'NextRun')


def pack_profile(data):
    if SECTION in data:
        raise ValueError('Profile already packed')
    profile = {}
    blocks = {}
    for task, groups in data.items():
        if not task.startswith('Jiangnan') or not isinstance(groups, dict):
            profile[task] = groups
            continue
        rows = {key: row for key, row in groups.items()
                if key.startswith(PREFIXES) and isinstance(row, dict)
                and all(k in row for k in CLOCKS)
                and all(isinstance(v, (str, int, float, datetime, type(None))) for v in row.values())}
        if len(rows) < 2:
            profile[task] = groups
            continue
        # Keep the positions of groups for consumers iterating in city order.
        profile[task] = {k: (None if k in rows else v) for k, v in groups.items()}
        defaults = {}
        first = next(iter(rows.values()))
        for key in first:
            if key not in CLOCKS and all(key in row for row in rows.values()):
                (_, value), count = Counter((type(row[key]), row[key]) for row in rows.values()).most_common(1)[0]
                if count > 1:
                    defaults[key] = value
        overrides, runtime = {}, {}
        for group, row in rows.items():
            runtime[group] = [row[k] for k in CLOCKS]
            delta = {k: v for k, v in row.items() if k not in CLOCKS and
                     (k not in defaults or type(v) is not type(defaults[k]) or v != defaults[k])}
            if delta:
                overrides[group] = delta
        blocks[task] = dict(defaults=defaults, overrides=overrides, runtime=runtime)
    if blocks:
        profile[SECTION] = blocks
    return profile


def unpack_profile(data):
    if not isinstance(data, dict) or SECTION not in data:
        return data
    result = data.copy()
    for task, block in result.pop(SECTION).items():
        groups = result[task] = data[task].copy()
        runtime = block['runtime']
        if set(runtime) != {k for k, v in groups.items() if v is None} or not set(block['overrides']) <= set(runtime):
            raise ValueError('Invalid production group index')
        for group, values in runtime.items():
            status, next_run = values
            row = block['defaults'].copy()
            row.update(block['overrides'].get(group, {}))
            row.update(Status=status, NextRun=next_run)
            groups[group] = row
    return result
