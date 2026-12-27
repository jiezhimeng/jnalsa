"""Daily inn keeper click slots, in China Standard Time (UTC+8)."""
from datetime import datetime, timedelta, timezone


GOODS_HOURS = (10, 16, 21)
INN_TASK = 'JiangnanYingtianInn'
INN_GROUP = 'yingtian_inn'
GOODS_GROUP = 'yingtian_inn_goods'
DINERS_GROUP = 'yingtian_inn_diners'
COOKING_GROUP = 'yingtian_inn_cooking'
CLASSIC_STRATEGY = 'classic'
FOOD_GOD_STRATEGY = 'food_god'
FOOD_GOD_PAUSE = timedelta(hours=24)
DINERS_BATCH = 4
DINER_ARRIVAL_INTERVAL = 5*60
DINER_WALK_TIME = 30
DINERS_INTERVAL = DINERS_BATCH*DINER_ARRIVAL_INTERVAL//60
CHINA_TIME = timezone(timedelta(hours=8))
UNSCHEDULED = datetime(2020, 1, 1)


def inn_now():
    return datetime.now(CHINA_TIME).replace(tzinfo=None, microsecond=0)


def diner_batch_due(now, seated=0, next_arrival=None):
    missing = max(1, DINERS_BATCH-seated)
    first = DINER_ARRIVAL_INTERVAL if next_arrival is None else next_arrival
    return now+timedelta(seconds=first+(missing-1)*DINER_ARRIVAL_INTERVAL+DINER_WALK_TIME)


def china_local(value):
    return value.astimezone(CHINA_TIME).replace(tzinfo=None) if value.tzinfo is not None else value


def inn_time(value):
    if not isinstance(value, datetime):
        try:
            value = datetime.fromisoformat(str(value))
        except (ValueError, TypeError):
            return UNSCHEDULED
    return china_local(value)


def food_god_resume(strategy, completed, now):
    completed = inn_time(completed)
    if strategy == FOOD_GOD_STRATEGY and completed > UNSCHEDULED:
        resume = completed+FOOD_GOD_PAUSE
        if resume > now:
            return resume
    return None


def dining_clock(now, strategy, completed, scheduled, recorded_resume=''):
    resume = food_god_resume(strategy, completed, now)
    scheduled = inn_time(scheduled)
    if resume is not None:
        return resume, resume
    if scheduled > now and scheduled == inn_time(recorded_resume):
        return now, None  # Releasing an active food god pause wakes the batch.
    return scheduled, None


def time_text(value):
    return value.strftime('%Y-%m-%d %H:%M:%S') if value is not None else ''


def pause_status(resume):
    return '[食神策略暂停至 %s]' % time_text(resume)


def current_goods_slot(now):
    now = china_local(now)
    slots = [now.replace(hour=hour, minute=0, second=0, microsecond=0)
             for hour in GOODS_HOURS]
    return next((slot for slot in reversed(slots) if slot <= now), None)


def next_goods_slot(now):
    now = china_local(now)
    for hour in GOODS_HOURS:
        slot = now.replace(hour=hour, minute=0, second=0, microsecond=0)
        if slot > now:
            return slot
    return (now+timedelta(days=1)).replace(hour=10, minute=0, second=0, microsecond=0)


def slot_key(slot):
    slot = inn_time(slot)
    return slot.strftime('%Y-%m-%d %H:%M') if slot > UNSCHEDULED else ''


def goods_next_run(now, last_slot='', attempted_slot='', retry_slot='', saved_next=None):
    """Catch up only today's latest slot; never replay an attempted click."""
    now = china_local(now)
    current = current_goods_slot(now)
    key = slot_key(current)
    upcoming = next_goods_slot(now)
    if not key or key in (slot_key(last_slot), slot_key(attempted_slot)):
        return upcoming
    if slot_key(retry_slot) == key:
        try:
            saved = saved_next if isinstance(saved_next, datetime) else datetime.fromisoformat(str(saved_next))
            saved = china_local(saved)
            if now < saved < upcoming:
                return saved
        except (ValueError, TypeError):
            pass
    return now
