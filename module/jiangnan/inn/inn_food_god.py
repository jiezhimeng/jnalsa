"""Serve the timed food god orders using the reserved spice stock."""
from datetime import timedelta
import re

from module.jiangnan.inn.inn_controls import food_god_final_reward, read_lines
from module.jiangnan.inn.inn_cooking import InnCooking, food_god_panel, same_menu
from module.jiangnan.inn.inn_spice import SPICES
from module.jiangnan.inn.inn_workflow import InnFeatureResult


def read_departure_minutes(image):
    values = read_lines(image, [(331, 96, 604, 128)])
    if not values:
        return None
    text = re.sub(r'\s+', '', values[0])
    match = re.fullmatch(r'食神将在(?:(\d)小时)?(?:(\d{1,2})分钟)?后离开', text)
    if not match or not any(match.groups()):
        return None
    hours, minutes = int(match[1] or 0), int(match[2] or 0)
    return hours*60+minutes if minutes < 60 and hours*60+minutes <= 120 else None


class InnFoodGod(InnCooking):
    read_menu = staticmethod(food_god_panel)
    reward_kind = 'food_god'
    MAX_PORTIONS = 64

    def __init__(self, inn, reopen, clock):
        super().__init__(inn)
        self.reopen = reopen
        self.clock = clock

    def run_order(self, menu):
        minutes = read_departure_minutes(self.inn.device.image)
        deadline = self.clock()+timedelta(minutes=minutes) if minutes is not None else None
        if self.spices.stock is None:
            if not self._close_panel('INN_FOOD_GOD_CLOSE') or self.spices.refresh() != 'main':
                return self._result('retry', '[食神香料库存未确认]', deadline, keep_open=not self._main())
            menu = self.reopen()
            if not menu or self.spices.stock is None:
                return self._result('retry', '[食神订单未重新确认]', deadline, keep_open=not self._main())
        menu = self._start_of_menu(menu)
        served = swipes = 0
        while menu is not None and served < self.MAX_PORTIONS:
            stock = self.spices.stock
            dish = next((card for card in menu if card.single_cost
                         and card.spice and card.progress < 0.97
                         and stock is not None and stock.amounts[SPICES.index(card.spice)] > 0), None)
            if dish is None:
                if swipes >= self.MAX_SWIPES:
                    break
                fresh = self._swipe(-1)
                swipes += 1
                if fresh is None:
                    break
                if not same_menu(menu, fresh):
                    menu = fresh
                    continue
                if not self._close_panel('INN_FOOD_GOD_CLOSE'):
                    break
                return self._result('pending', '[食神有待完成的菜，保留订单]', deadline)
            outcome = self._cook_one(dish)
            if outcome is None:
                break
            state, value = outcome
            served += 1
            if state != 'reward':
                menu = value
                continue

            final = bool(food_god_final_reward(self.inn.device.image))
            if not self._accept_reward(self.reward_kind, value):
                break
            if final:
                if self._wait_main():
                    self.inn.device.click_record_remove('INN_FOOD_GOD_ACCEPT')
                    return InnFeatureResult('done', '[已完成食神并收下全部奖励]')
                break
            menu = self._resume_menu(swipes, self.reopen, frames=4)
            swipes = 0

        self.inn.save_abnormal_screenshot('inn_food_god_unconfirmed')
        return self._result('retry', '[食神操作或奖励待确认]', deadline, keep_open=not self._main())

    def _result(self, state, status, deadline, keep_open=False):
        now = self.clock()
        next_run = now+timedelta(minutes=5)
        if deadline is not None:
            next_run = max(now+timedelta(seconds=30), min(next_run, deadline-timedelta(seconds=30)))
        return InnFeatureResult(state, status, next_run, keep_open)
