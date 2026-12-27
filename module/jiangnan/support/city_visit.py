"""Select one due task at a time. Each task keeps its own binding and recovery."""
from datetime import datetime, timedelta

from module.jiangnan.activities.chaomu_drum_state import drum_next_run
from module.jiangnan.core.city_metadata import (
    CITY_KEY_TO_NAME, CITY_NAME_TO_KEY, PRODUCTION_TASK_TO_CITY_KEY,
)
from module.jiangnan.post_station.cities import STATIONS
from module.jiangnan.support.dispatch_policy import policy
from module.jiangnan.support.task_priority import PROTECTED, TIER_TWO_FIRST, task_tier

SINGLE = dict(PRODUCTION_TASK_TO_CITY_KEY)
SINGLE.update({name: CITY_NAME_TO_KEY[row['city']] for name, row in STATIONS.items()})
SINGLE.update({
    'JiangnanYingtianInn': 'yingtianfu',
    'JiangnanYingtianTimeHonoredShops': 'yingtianfu',
    'JiangnanHangzhouTradePost': 'hangzhoufu',
    'JiangnanShaoxingTradeHouse': 'shaoxingfu',
    'JiangnanShaoxingTradeHouseUpstairs': 'shaoxingfu',
    'JiangnanShaoxingFurnitureShop': 'shaoxingfu',
    'JiangnanHuizhouMerchantSale': 'huizhoufu',
    'JiangnanHuizhouBamboo': 'huizhoufu',
    'JiangnanNingboBamboo': 'ningbofu',
    'JiangnanNingboMerchantShip': 'ningbofu',
    'JiangnanSongjiangCrabField': 'songjiangfu',
    'JiangnanYangzhouGrandCanal': 'yangzhoufu',
    'JiangnanBaixuezhenHotSpring': 'baixuezhen',
})
WAREHOUSE = 'JiangnanWarehouseInventory'
DOCK = 'JiangnanDockHarvest'
ALLOCATION = 'JiangnanCityAllocation'
DRUM = 'JiangnanChaomuDrum'
TAX = 'JiangnanTaxHarvest'
MULTI = {DRUM: 'chaomu_drum_', TAX: 'tax_', WAREHOUSE: 'warehouse_'}
URGENT = {'Restart', 'JiangnanDockHarvest', 'JiangnanSignin', 'JiangnanBagScan',
          'JiangnanTaskReward', 'JiangnanAuxiliaryScan'}


def due_keys(command, data, now, resets_only=False):
    if command in SINGLE:
        return [SINGLE[command]]
    if command not in MULTI:
        return []
    due, resets = [], []
    for key in CITY_KEY_TO_NAME:
        row = data.get(command, {}).get(MULTI[command] + key, {})
        if not row.get('Scan' if command == WAREHOUSE else 'Enable'):
            continue
        target = drum_next_run(row, now) if command == DRUM else row.get('NextRun')
        if not isinstance(target, datetime):
            try:
                target = datetime.fromisoformat(str(target))
            except ValueError:
                continue
        if target <= now:
            due.append(key)
            if command == WAREHOUSE and target <= datetime(2020, 1, 1):
                resets.append(key)
    return resets if resets_only else resets or due


class CityVisit:
    def __init__(self):
        self.key = None
        self.tier = None
        self.done = set()
        self.started = datetime.min
        self.production_turns = {}
        self.dock_stop = False

    def start_dock_stop(self, city, config, now, owner=DOCK):
        """Offer a verified port to the scheduler, never run nested tasks."""
        key = CITY_NAME_TO_KEY.get(city)
        if not key:
            return False
        plan = getattr(config, '_jiangnan_plan', {})
        dock_band = task_tier(config.data, owner)
        for item in config.pending_task:
            cmd = item.command
            if cmd in URGENT or key not in due_keys(cmd, config.data, now):
                continue
            band = plan[cmd][0] if cmd in plan else task_tier(config.data, cmd)
            if band == dock_band:
                self.tier = dock_band
                self.key, self.started, self.dock_stop = key, now, owner
                self.done.clear()
                return True
        return False

    def choose(self, pending, config, now):
        config._jiangnan_visit_key = None
        config._jiangnan_band = None
        limits = policy(config.data)
        plan = getattr(config, '_jiangnan_plan', {})

        def band(item):
            return plan[item.command][0] if item.command in plan else task_tier(config.data, item.command)

        highest = min(map(band, pending))
        pending = [item for item in pending if band(item) == highest]
        options = {item.command: due_keys(item.command, config.data, now) for item in pending}
        # Once a city is selected, drain only its active tier. Re-read clocks
        # and stock at each boundary. A higher tier always ends this visit.
        local = []
        if self.key and self.tier == highest:
            local = [item for item in pending if item.command not in self.done
                     and self.key in options[item.command]]
        if local:
            rotate = getattr(config, '_jiangnan_other_starts', 0) >= limits.rotation
            selected = min(local, key=lambda item: (
                item.command != TAX,
                highest == 2 and item.command not in TIER_TWO_FIRST,
                rotate and item.command not in plan and item.command not in PROTECTED,
            ))
        else:
            self.key = self.tier = None
            self.dock_stop = False
            self.done.clear()
            self.started = now
            # Global precedence and rotation apply when choosing the next visit.
            if highest == 2:
                first = next((item for item in pending if item.command in TIER_TWO_FIRST), None)
                if first is not None:
                    pending = [first]
            slots = [i for i, item in enumerate(pending) if item.command in plan]
            ordered = sorted((pending[i] for i in slots),
                             key=lambda item: self.production_turns.get((highest, item.command), datetime.min))
            for i, item in zip(slots, ordered):
                pending[i] = item
            if (slots and getattr(config, '_jiangnan_other_starts', 0) >= limits.rotation
                    and not any(item.command in PROTECTED for item in pending[:slots[0]])):
                pending.insert(0, pending.pop(slots[0]))
            selected = pending[0]
            if not options[selected.command]:
                return selected
            activity = config._jiangnan_activity
            current = (CITY_NAME_TO_KEY.get(activity.city)
                       if now - activity.city_at < timedelta(minutes=5) else None)
            self.key = max(options[selected.command], key=lambda key: (
                key == current, sum(key in keys for keys in options.values())))
            self.tier = highest
        if selected.command in plan:
            config._jiangnan_band = plan[selected.command]
            self.production_turns[highest, selected.command] = now
        self.done.add(selected.command)
        config._jiangnan_visit_key = self.key
        return selected
