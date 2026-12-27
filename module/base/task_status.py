"""Current execution status shared with the GUI, independent of log queues."""
from contextlib import contextmanager
from datetime import datetime


_sink = None


def set_task_status_sink(sink):
    global _sink
    _sink = sink


def report_task(command=None):
    if _sink is not None:
        _sink['visit'] = {}
        # One assignment keeps the command and start time in the same snapshot.
        _sink['current'] = (command, datetime.now().replace(microsecond=0)) if command else None


def report_city(city):
    if _sink is not None:
        _sink['city'] = city


def report_visit(command, config):
    if _sink is None:
        return
    from module.jiangnan.core.city_metadata import CITY_KEY_TO_NAME
    from module.jiangnan.support.task_priority import task_tier
    key = getattr(config, '_jiangnan_visit_key', None)
    visit = getattr(getattr(config, '_jiangnan_activity', None), 'visit', None)
    plan = getattr(config, '_jiangnan_band', None)
    tier = plan[0] if plan else task_tier(getattr(config, 'data', {}), command)
    _sink['visit'] = dict(command=command, target=CITY_KEY_TO_NAME.get(key), tier=tier,
                          done=sorted(visit.done) if key and visit and visit.key == key else [])
    if command in ('Restart', 'JiangnanLogout'):
        report_city(None)


def report_facilities(command, tier, active, remaining):
    if _sink is None:
        return
    visit = _sink.get('visit', {})
    if visit.get('command') == command:
        _sink['visit'] = dict(visit, tier=tier or visit['tier'], facility=active,
                              remaining=list(remaining))


@contextmanager
def running_task(command):
    report_task(command)
    try:
        yield
    finally:
        report_task()
