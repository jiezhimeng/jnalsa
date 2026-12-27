"""Read-only projection of the running visit. Never call CityVisit.choose here."""
from datetime import datetime

from module.jiangnan.core.city_metadata import CITY_NAME_TO_KEY
from module.jiangnan.support.city_visit import TAX, due_keys
from module.jiangnan.support.task_priority import task_tier


def visit_queue(config, current, status, pending, now=None):
    city = status.get('city')
    info = dict(city=city, target=None, tier=None, facility=None, remaining=[])
    if not current or status.get('command') != current[0]:
        return info
    command = current[0]
    tier, target = status.get('tier'), status.get('target')
    info['target'] = target
    key = CITY_NAME_TO_KEY.get(city)
    if not key or not tier or (target and target != city):
        return info
    info.update(tier=tier, facility=status.get('facility'))
    rows = info['remaining']
    for name in status.get('remaining', ()):
        rows.append(dict(command=command, facility=name))
    now = now or datetime.now()
    done = set(status.get('done', ()))
    plan = getattr(config, '_jiangnan_plan', {})
    for item in sorted(pending, key=lambda item: item.command != TAX):
        cmd = item.command
        if cmd == command or cmd in done:
            continue
        band = plan[cmd][0] if cmd in plan else task_tier(config.data, cmd)
        if band != tier or key not in due_keys(cmd, config.data, now):
            continue
        if cmd in plan and plan[cmd][1]:
            from module.jiangnan.production.city_production import JiangnanCityProduction
            names = {task: name for name, task, _ in JiangnanCityProduction.facilities_for_task(cmd)}
            for task in plan[cmd][1]:
                rows.append(dict(command=cmd, facility=names.get(task, task)))
        else:
            rows.append(dict(command=cmd))
    return info
