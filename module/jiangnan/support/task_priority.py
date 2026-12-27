"""Shared task ordering for the Jiangnan scheduler and settings page."""


TIER_TWO_FIRST = frozenset({'JiangnanSongjiangCrabField', 'JiangnanNingboBamboo'})


def tier_order(tier, command):
    return tier, 0 if tier == 2 and command in TIER_TWO_FIRST else 1


def default_tier(command):
    return 2 if command.endswith(('Production', 'PostStation')) or command in {
        'JiangnanNingboBamboo', 'JiangnanSongjiangCrabField',
    } else 1


def task_tier(data, command):
    if not command.startswith('Jiangnan'):
        return 0
    if 'JiangnanTaskTiers' not in data:
        return 1
    value = data['JiangnanTaskTiers'].get('TaskTier', {}).get(command)
    return value if type(value) is int and 1 <= value <= 5 else default_tier(command)


def priority_defaults(tasks, default_order):
    """Keep the existing order when upgrading a config without priorities."""
    tasks = dict.fromkeys(tasks)
    ordered = [name.strip() for name in default_order.split('>')
               if name.strip() in tasks]
    ordered = list(dict.fromkeys(ordered))
    ordered.extend(name for name in tasks if name not in ordered)
    return {name: index for index, name in enumerate(ordered, 1)}


def task_priority_rows(data, default_order, by_tier=True):
    """Return (command, priority, enabled) in effective scheduling order."""
    tasks = {
        name: settings['Scheduler']
        for name, settings in data.items()
        if name.startswith('Jiangnan') and isinstance(settings, dict)
        and isinstance(settings.get('Scheduler'), dict)
    }
    defaults = priority_defaults(tasks, default_order)
    configured = data.get('JiangnanTaskPriority', {}).get('TaskPriority', {})
    rows = []
    for name, scheduler in tasks.items():
        priority = configured.get(name, defaults[name])
        if type(priority) is not int or priority < 1:
            priority = defaults[name]
        rows.append((name, priority, bool(scheduler.get('Enable', False))))
    return sorted(rows, key=lambda row: (
        tier_order(task_tier(data, row[0]), row[0]) if by_tier else 0, row[1], defaults[row[0]]))


def scheduler_priority(data, default_order):
    """Replace the Jiangnan block, preserving the other scheduler priorities."""
    rows = task_priority_rows(data, default_order)
    if not rows:
        return default_order
    commands = [row[0] for row in rows]
    result = []
    inserted = False
    for name in (part.strip() for part in default_order.split('>')):
        if name.startswith('Jiangnan'):
            if not inserted:
                result.extend(commands)
                inserted = True
        elif name:
            result.append(name)
    if not inserted:
        result.extend(commands)
    return ' > '.join(result)


def priority_updates(order, data, default_order):
    """Validate a complete drag result before assigning consecutive priorities."""
    expected = {row[0] for row in task_priority_rows(data, default_order)}
    if (not isinstance(order, list) or len(order) != len(expected)
            or any(not isinstance(name, str) for name in order)
            or set(order) != expected):
        raise ValueError('Task order must contain every scheduled Jiangnan task exactly once')
    tiers = [task_tier(data, name) for name in order]
    if tiers != sorted(tiers):
        raise ValueError('Task tiers changed. Refresh the order before dragging again.')
    return {
        f'JiangnanTaskPriority.TaskPriority.{name}': index
        for index, name in enumerate(order, 1)
    }


# A long sequence of allocation and activity jobs can starve every ordinary
# production task. Count actual starts in the scheduler, never GUI previews.
from module.jiangnan.support.dispatch_policy import policy
PROTECTED = frozenset({
    'JiangnanAuxiliaryScan', 'JiangnanSignin', 'JiangnanBagScan', 'JiangnanTaskReward',
    'JiangnanWarehouseInventory', 'JiangnanDockHarvest', 'JiangnanTaxHarvest',
})


def rotate_production(pending, data, other_starts, activity=None):
    from datetime import datetime
    from module.jiangnan.core.city_metadata import CITY_KEY_TO_PRODUCTION_TASK
    if not pending or not pending[0].command.startswith('Jiangnan'):
        return pending
    from module.jiangnan.core.city_metadata import CITY_KEY_TO_NAME
    ordinary = {owner: CITY_KEY_TO_NAME[key] for key, owner in CITY_KEY_TO_PRODUCTION_TASK.items()}
    now = datetime.now()
    slots = [i for i, item in enumerate(pending) if item.command in ordinary]
    if not slots:
        return pending

    def last_visit(item):
        status = data[item.command].get('CityProductionStatus', {})
        try:
            stamp = datetime.fromisoformat(str(status.get('LastRun')))
            if activity is not None and stamp.year > 1:
                stamp -= activity.visit_bonus(ordinary[item.command], now)
            return stamp
        except ValueError:
            return datetime.min

    ordered = sorted((pending[i] for i in slots), key=last_visit)
    result = list(pending)
    for i, item in zip(slots, ordered):
        result[i] = item
    if (other_starts >= policy(data).rotation and slots[0] > 0
            and not any(item.command in PROTECTED for item in pending[:slots[0]])):
        result.insert(0, result.pop(slots[0]))
    return result
