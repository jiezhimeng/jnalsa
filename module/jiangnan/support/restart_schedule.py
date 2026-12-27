"""One scheduler deadline for daily and elapsed-time game restarts."""
from datetime import datetime, timedelta

from module.config.utils import server_time_offset


def next_restart(settings, now=None):
    now = (now or datetime.now()).replace(microsecond=0)
    offset = server_time_offset()
    hour = int(settings['DailyTime'].split(':')[0])
    daily = (now - offset).replace(hour=hour, minute=0, second=0) + offset
    if daily <= now:
        daily += timedelta(days=1)
    interval = timedelta(hours=int(settings['Interval'][:-1]))
    return min(daily, now + interval)
