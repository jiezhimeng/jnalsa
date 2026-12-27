"""Read-only projection of saved inventory, transport and production records."""
from datetime import datetime
import json
from pathlib import Path

from module.jiangnan.production.manual_groups import normal_records
from module.jiangnan.core.city_metadata import CITY_KEY_TO_NAME
from module.jiangnan.logistics.inventory_state import JiangnanInventoryState, resources_for_city


def project(config, ledger, facilities, fields):
    from module.jiangnan.logistics.allocation_planner import JiangnanAllocationPlanner as Planner

    stock, jobs, ships, warnings = [], [], [], []
    for item in ledger.get('shipments', []):
        if item.get('status') == 'transporting':
            ships.append([item.get(k) for k in ('source', 'destination', 'resource', 'amount',
                                                'finish_at', 'slot', 'destination_credited_at')])
    for key, city in CITY_KEY_TO_NAME.items():
        warehouse = config.get('JiangnanWarehouseInventory', {}).get('warehouse_' + key, {})
        row = config.get('JiangnanCityAllocation', {}).get(key, {})
        values = JiangnanInventoryState.parse_inventory(warehouse.get('Inventory'))
        if key == 'shaoxingfu':
            values.update(JiangnanInventoryState.parse_inventory(warehouse.get('MerchantInventory')))
        snapshot = ledger.get('inventory_snapshot', {}).get(city, {})
        scan = snapshot.get('scan_time')
        partial = snapshot.get('retry_times', {})
        inputs = ledger.get('production_inputs', {}).get(city, {})
        rules, errors = Planner.parse_filter(row.get('Filter') or Planner.DEFAULT_FILTER, city)
        if errors:
            warnings.append(city + '调配规则有误')
            rules = {}
        for name in resources_for_city(city):
            amount = values.get(name, -1)
            target = rules.get(name)
            low = None
            if target and not Planner.special_group_name(name):
                limit = target[0]
                cap = warehouse.get('Capacity')
                if isinstance(limit, int):
                    low = limit
                elif cap and int(cap) > 0:
                    low = int(limit * int(cap))
            stock.append([city, name, amount, inputs.get(name, 0), low,
                          partial.get(name, scan) if amount >= 0 else None,
                          snapshot.get('failed_checks', {}).get(name),
                          snapshot.get('failure_sources', {}).get(name)])
        groups = dict(facilities.get('cities', {}).get(city, {}).get('facilities', {}))
        groups['农田'] = fields.get('cities', {}).get(city, {})
        for name, group in groups.items():
            for index, record in normal_records(city, name, group.get('buildings', {})).items():
                jobs.append([city, name, index, record.get('resource'), record.get('state'),
                             record.get('amount'), record.get('finish_at'), record.get('updated_at'),
                             record.get('dorm'), record.get('failure_reason')])
    return dict(stock=stock, jobs=jobs, ships=ships, warnings=warnings)


class Dashboard:
    def __init__(self):
        self.cache = {}
        self.signature = None
        self.files = [Path('jiangnan_' + name + '_state.json') for name in
                      ('warehouse', 'production', 'farm')]

    def read(self, config, config_stamp):
        stamps, values, warnings = [], [], []
        for path in self.files:
            try:
                stat = path.stat()
                stamp = (stat.st_mtime_ns, stat.st_size, stat.st_ino)
                if self.cache.get(path, (None,))[0] != stamp:
                    with path.open(encoding='utf8') as stream:
                        data = json.load(stream)
                    if not isinstance(data, dict):
                        raise ValueError('Invalid state file')
                    self.cache[path] = (stamp, data)
            except (ValueError, OSError):
                warnings.append(path.name + ' 暂不可读')
            stamp, value = self.cache.get(path, (None, {}))
            stamps.append(stamp)
            values.append(value)
        signature = (config_stamp, stamps, warnings)
        if signature == self.signature:
            return None
        payload = project(config, *values)
        payload['warnings'].extend(warnings)
        payload['updated'] = datetime.now().strftime('%H:%M:%S')
        self.signature = signature
        return payload
