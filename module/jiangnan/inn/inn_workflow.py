"""One diner and chef clock, with an independent daily keeper schedule."""
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional, Tuple

from module.jiangnan.inn.inn_schedule import (
    COOKING_GROUP, DINERS_GROUP, GOODS_GROUP, INN_GROUP, current_goods_slot,
    diner_batch_due, dining_clock, goods_next_run, inn_now,
    next_goods_slot, pause_status, slot_key, time_text,
)
from module.logger import logger


@dataclass(frozen=True)
class InnFeatureResult:
    state: str
    status: str
    next_run: Optional[datetime] = None
    keep_open: bool = False
    pause_dining: bool = False
    blocked_spices: Optional[Tuple[str, ...]] = None
    reward_spices_available: Tuple[str, ...] = ()
    return_to_city: bool = False

    def __post_init__(self):
        if self.state not in ('pending', 'done', 'retry'):
            raise ValueError('Invalid inn feature result: %s' % self.state)
        if self.next_run is not None and not isinstance(self.next_run, datetime):
            raise TypeError('Inn feature next_run must be a datetime')
        if self.pause_dining and self.next_run is None:
            raise ValueError('Pausing dining requires a resume time')


class InnWorkflow:
    RETRY = timedelta(minutes=10)

    def __init__(self, inn):
        self.inn = inn
        self.config = inn.config

    def _key(self, group, field):
        return '%s.%s.%s' % (self.inn.TASK, group, field)

    def _get(self, group, field, default=None):
        return self.config.cross_get(self._key(group, field), default=default)

    def _set(self, group, field, value):
        self.config.modified[self._key(group, field)] = value

    def _record(self, group, result, now):
        if group != COOKING_GROUP:
            self._set(group, 'LastCheck', now)
        self._set(group, 'Status', result.status)

    def _run_handler(self, handler, group, now):
        try:
            result = handler(now)
            if not isinstance(result, InnFeatureResult):
                raise TypeError('Inn handlers must return an explicit InnFeatureResult')
            self._record(group, result, now)
            return result
        except Exception:
            self._record(group, InnFeatureResult('retry', '[执行异常][等待复查]'), now)
            if group == DINERS_GROUP:
                self._set(DINERS_GROUP, 'NextRun', diner_batch_due(now))
            elif group == GOODS_GROUP:
                self._set(GOODS_GROUP, 'NextRun', min(now+self.RETRY, next_goods_slot(now)))
                self._set(GOODS_GROUP, 'RetrySlot', slot_key(current_goods_slot(now)))
            self.config.update()
            raise

    def _finish(self, status, success, next_run=None):
        self._set(INN_GROUP, 'Status', status)
        self.config.update()
        if next_run is not None:
            self.config.task_delay(target=next_run)
        else:
            self.config.task_delay(success=success)
        return success

    def _dining_clock(self, now, enabled):
        scheduled, resume = dining_clock(
            now, self._get(INN_GROUP, 'Strategy'), self._get(INN_GROUP, 'LastFoodGodCompleted'),
            self._get(DINERS_GROUP, 'NextRun'), self._get(INN_GROUP, 'FoodGodResumeAt'))
        self._set(INN_GROUP, 'FoodGodResumeAt', time_text(resume))
        if not enabled:
            return None, resume
        if resume:
            self._set(DINERS_GROUP, 'Status', pause_status(resume))
            self._set(COOKING_GROUP, 'Status', pause_status(resume))
        self._set(DINERS_GROUP, 'NextRun', scheduled)
        return scheduled, resume

    def _goods_clock(self, now):
        if not self._get(GOODS_GROUP, 'Enable', False):
            return None
        scheduled = goods_next_run(
            now, self._get(GOODS_GROUP, 'LastSlot', ''),
            self._get(GOODS_GROUP, 'AttemptedSlot', ''),
            self._get(GOODS_GROUP, 'RetrySlot', ''), self._get(GOODS_GROUP, 'NextRun'))
        self._set(GOODS_GROUP, 'NextRun', scheduled)
        return scheduled

    def _cook(self, now, waiting):
        cooked = self._run_handler(self.inn.run_cooking_sales, COOKING_GROUP, now)
        if cooked.blocked_spices is not None:
            waiting.clear()
            waiting.update(cooked.blocked_spices)
            self._set(COOKING_GROUP, 'WaitingSpices', ','.join(cooked.blocked_spices))
        self.config.update()
        return cooked

    def run(self, now=None):
        now = now or inn_now()
        dining = self._get(DINERS_GROUP, 'Enable', False)
        waiting = set((self._get(COOKING_GROUP, 'WaitingSpices') or '').split(',')) - {''}
        batch_at, resume = self._dining_clock(now, dining)
        goods_at = self._goods_clock(now)
        if batch_at is None and goods_at is None:
            return self._finish('[食客与烹饪、定时收获均未启用]', True)

        debug_task = getattr(self.config, '_jiangnan_debug_task', None) == self.inn.TASK
        early_debug = debug_task and resume is None and batch_at is not None and batch_at > now
        if early_debug:
            logger.info(f'Inn task debug: checking diners now, scheduled check was {batch_at}')
        batch_due = batch_at is not None and (batch_at <= now or early_debug)
        goods_due = goods_at is not None and goods_at <= now
        if not batch_due and not goods_due:
            status = pause_status(resume) if resume and batch_at is not None else '[等待下次客栈检查]'
            return self._finish(status, True, min(t for t in (batch_at, goods_at) if t is not None))
        if not self.inn.enter_inn():
            if batch_due:
                batch_at = (now+timedelta(minutes=1) if self._get(DINERS_GROUP, 'FollowUp', False)
                            else diner_batch_due(now))
                self._set(DINERS_GROUP, 'NextRun', batch_at)
                self._set(DINERS_GROUP, 'Status', '[进入客栈失败][等待复查]')
                self._set(COOKING_GROUP, 'Status', '[进入客栈失败][等待食客检查]')
            if goods_due:
                goods_at = min(now+self.RETRY, next_goods_slot(now))
                self._set(GOODS_GROUP, 'NextRun', goods_at)
                self._set(GOODS_GROUP, 'RetrySlot', slot_key(current_goods_slot(now)))
                self._set(GOODS_GROUP, 'Status', '[进入客栈失败][等待复查]')
            return self._finish('[进入客栈失败]', False, min(t for t in (batch_at, goods_at) if t is not None))

        results = []
        keep_open = False
        return_to_city = False
        try:
            self.inn.update_map_location()
            if batch_due:
                if not self.inn.prepare_dining_spices():
                    self.inn.save_abnormal_screenshot('inn_batch_spice_stock_unconfirmed')
                    batch = InnFeatureResult('retry', '[食客批次开始时未确认香料库存]',
                                             now+timedelta(minutes=5), keep_open=not self.inn.is_in_inn())
                    self._record(DINERS_GROUP, batch, now)
                    self._set(COOKING_GROUP, 'Status', '[未确认香料库存][等待复查]')
                else:
                    if not waiting:
                        cooked = self._cook(now, waiting)
                        results.append(cooked)
                        keep_open = cooked.keep_open
                    if keep_open:
                        batch = InnFeatureResult('retry', cooked.status+'[食客待处理]',
                                                 inn_now()+timedelta(minutes=1), keep_open=True)
                        self._record(DINERS_GROUP, batch, now)
                    else:
                        batch = self._run_handler(self.inn.run_diners, DINERS_GROUP, now)
                results.append(batch)
                keep_open = batch.keep_open
                return_to_city = batch.return_to_city
                batch_at = max(batch.next_run or diner_batch_due(now), now+timedelta(seconds=30))
                self._set(DINERS_GROUP, 'NextRun', batch_at)
                restocked = bool(waiting.intersection(batch.reward_spices_available))
                if batch.pause_dining:
                    resume = batch_at
                    self._set(COOKING_GROUP, 'Status', pause_status(resume))
                if restocked:
                    waiting.clear()
                    self._set(COOKING_GROUP, 'WaitingSpices', '')
                    if not batch.pause_dining and not keep_open and not return_to_city:
                        cooked = self._cook(now, waiting)
                        results.append(cooked)
                        keep_open = cooked.keep_open
                self.config.update()

            if goods_due and not keep_open and not return_to_city:
                goods = self._run_handler(self.inn.run_goods_collection, GOODS_GROUP, now)
                results.append(goods)
                keep_open = goods.keep_open
                if goods.state == 'retry':
                    self._set(GOODS_GROUP, 'RetrySlot', slot_key(current_goods_slot(now)))
                    fallback = min(now+self.RETRY, next_goods_slot(now))
                else:
                    fallback = next_goods_slot(now)
                goods_at = max(goods.next_run or fallback, now+timedelta(seconds=30))
                self._set(GOODS_GROUP, 'NextRun', goods_at)
                self.config.update()
        finally:
            left = True if keep_open else self.inn.leave_inn()

        next_run = min(t for t in (batch_at, goods_at) if t is not None)
        if not left:
            return self._finish('[退出客栈未确认][等待复查]', False, min(next_run, now+self.RETRY))
        if keep_open:
            return self._finish(results[-1].status, results[-1].state == 'done', next_run)
        if resume and batch_at is not None:
            return self._finish(pause_status(resume), True, next_run)
        status = '[客栈检查完成][已返回城市]' if all(r.state == 'done' for r in results) else '[已返回城市][等待下次检查]'
        return self._finish(status, True, next_run)
