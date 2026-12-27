"""One atomic snapshot per profile and local calendar date."""
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path

from filelock import FileLock

from module.jiangnan.storage.state_store import read_json, write_json


def directory(profile):
    return Path('config/bag_history') / profile


BALANCES = ('铜钱', '补天石')


def balances(profile, today=None):
    today = today or date.today()
    path = directory(profile) / 'balances.json'
    cutoff = (today - timedelta(days=119)).isoformat()
    records = read_json(path) if path.exists() else {}
    return {day: records[day] for day in sorted(records) if cutoff <= day <= today.isoformat()}


def save_balances(profile, values, now=None):
    now = now or datetime.now()
    valid = {k: v for k, v in values.items() if k in BALANCES and type(v) is int and v >= 0}
    if not valid:
        return
    root = directory(profile)
    root.mkdir(exist_ok=True, parents=True)
    with FileLock(str(root / 'balances.lock'), timeout=3):
        records = balances(profile, now.date())
        row = records.setdefault(now.date().isoformat(), {})
        for key, value in valid.items():
            row[key] = dict(count=value, time=now.strftime('%H:%M:%S'))
        write_json(root / 'balances.json', records)


def history(profile, today=None):
    today = today or date.today()
    cutoff = (today - timedelta(days=6)).isoformat()
    return sorted((p.stem for p in directory(profile).glob('????-??-??.json')
                   if cutoff <= p.stem <= today.isoformat()), reverse=True)


def load(profile, day):
    if day not in history(profile):
        raise ValueError('Bag date unavailable')
    return read_json(directory(profile) / (day + '.json'))


def save(profile, sections, now=None):
    now = now or datetime.now()
    root = directory(profile)
    root.mkdir(exist_ok=True, parents=True)
    if set(sections) != {'tasks', 'items'} or not all(sections.values()):
        raise ValueError('Incomplete bag snapshot')
    day = now.date().isoformat()
    path = root / (day + '.json')
    snapshot = dict(scanned=now.isoformat(' ', timespec='seconds'), **sections)
    write_json(path, snapshot, indent=None)
    sync_tracking(profile, today=now.date())
    cutoff = (now.date() - timedelta(days=6)).isoformat()
    for old in root.glob('????-??-??.json'):
        if old.stem < cutoff:
            old.unlink()


@lru_cache(maxsize=16)
def _counts(path, modified):
    # Cache just the counts, never the base64 card images.
    snapshot = read_json(path)
    counts = {}
    for group in ('tasks', 'items'):
        for row in snapshot[group]:
            key = group + ':' + row['name']
            # A duplicate OCR label cannot identify a particular stack.
            counts[key] = None if key in counts or row.get('uncertain') else row['count']
    return counts


def trends(profile, today=None):
    series = {}
    for day in reversed(history(profile, today)):
        path = directory(profile) / (day + '.json')
        try:
            counts = _counts(path, path.stat().st_mtime_ns)
        except (OSError, ValueError, KeyError, TypeError):
            continue
        for key, value in counts.items():
            if value is not None:
                series.setdefault(key, []).append((day, value))
    return series


def preferences(profile):
    path = directory(profile) / 'display.json'
    return read_json(path) if path.exists() else {'pins': [], 'tracked': {}}


def sync_tracking(profile, action='sync', key=None, before=None, today=None):
    """Merge the available week into selected histories, in display order."""
    root = directory(profile)
    root.mkdir(exist_ok=True, parents=True)
    today = today or date.today()
    cutoff = (today - timedelta(days=119)).isoformat()
    with FileLock(str(root / 'display.lock'), timeout=3):
        old = preferences(profile)
        pins = list(old['pins'])
        order = list(old['tracked'])
        hidden = list(old.get('hiddenBalances', []))
        currency = key in ('balance:' + name for name in BALANCES)
        if action in ('hide', 'show'):
            if not currency:
                raise ValueError('Unknown balance')
            hidden = [item for item in hidden if item != key]
            if action == 'hide':
                hidden.append(key)
        if action == 'sync' and not order:
            return old
        week = trends(profile, today)
        if action in ('pin', 'place') and key not in week and key not in order and not (action == 'pin' and currency):
            raise ValueError('Unknown bag item')
        if action in ('pin', 'unpin'):
            pins = [k for k in pins if k != key]
            if action == 'pin':
                pins.insert(0, key)
        elif action == 'place' and key != before:
            if key in order:
                order.remove(key)
            index = order.index(before) if before is not None else len(order)
            order.insert(index, key)
        elif action == 'remove':
            order.remove(key)

        tracked = {}
        for item in order:
            points = dict(old['tracked'].get(item, []))
            points.update(week.get(item, []))
            tracked[item] = [[d, points[d]] for d in sorted(points)
                             if cutoff <= d <= today.isoformat()]
        updated = dict(pins=pins, tracked=tracked)
        if hidden:
            updated['hiddenBalances'] = hidden
        # Dict equality ignores the chart order.
        if old != updated or list(old['tracked']) != order:
            write_json(root / 'display.json', updated)
        return updated
