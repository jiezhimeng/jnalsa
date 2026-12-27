"""Compute soft production priorities. Never book goods or change facility switches."""
import json
from collections import defaultdict
from datetime import timedelta


def facility_weight(buildings, now, workers_at=None):
    """Relative availability for the next batch, never an output estimate."""
    from datetime import datetime
    def delay(value):
        try:
            return max(0, (datetime.fromisoformat(str(value)) - now).total_seconds())
        except (TypeError, ValueError):
            return 0

    workers = delay(workers_at)
    total = 0.
    for record in buildings.values() if buildings else ({},):
        wait = workers
        if record.get('state') in ('working', 'upgrading', 'occluded'):
            wait = max(wait, delay(record.get('finish_at')))
        # One free building counts as much as two available in an hour.
        total += 3600 / (3600 + wait)
    return total


def split_shortage(amount, weights):
    """Largest remainders conserve the integer shortage including tiny orders."""
    total = sum(weights.values())
    if not total:
        return {}
    exact = {city: amount * weight / total for city, weight in weights.items()}
    result = {city: int(value) for city, value in exact.items()}
    priority = sorted(exact, key=lambda c: exact[c] - result[c], reverse=True)
    for city in priority[:amount - sum(result.values())]:
        result[city] += 1
    return result


def production_targets(rules, confirmed, projected, exports, imports, local, recipes, running,
                       capacity=None):
    """Share uncovered base demand among cities able to ship the product.

    All quantities in running and targets are scheduling hints only. Future
    batches first replenish the producer's own export reserve. Count a local
    shortage only once even if that city can also make the product.
    """
    needs, spare, helpers = defaultdict(dict), defaultdict(int), defaultdict(dict)
    scores, quotas = {}, {}
    for city, limits in rules.items():
        for item, (low, high) in limits.items():
            if item.startswith('__special_group__'):
                continue
            stock = confirmed[city].get(item, -1)
            if stock < 0:
                continue
            key = city, item
            making = running.get(key, 0)
            gap = max(0, low - projected[city][item] - making)
            if city in imports and gap:
                needs[item][city] = gap
            if key in recipes:
                scores[key] = gap / max(low, 1)
            if city not in exports or item not in local.get(city, ()):
                continue
            spare[item] += max(0, stock + making - high)
            if key in recipes:
                helpers[item][city] = max(1, high)

    for item, cities in helpers.items():
        # Use existing exportable stock first. A city's own shortage is
        # already represented by its local score, never assign it to itself.
        for destination, gap in sorted(needs[item].items(), key=lambda pair: -pair[1]):
            covered = min(gap, spare[item])
            spare[item] -= covered
            donors = [city for city in cities if city != destination]
            if not donors or gap == covered:
                continue
            weights = {}
            for city in donors:
                key = city, item
                reserve = cities[city]
                available = confirmed[city][item] + running.get(key, 0)
                # A depleted producer has further to go before it can export.
                refill = max(0, reserve - available)
                weight = (capacity or {}).get(key, 1.)
                weights[city] = weight * reserve / (reserve + refill)
            for city, amount in split_shortage(gap - covered, weights).items():
                if amount:
                    key = city, item
                    quotas[key] = quotas.get(key, 0) + amount
        for city, reserve in cities.items():
            key = city, item
            if key in quotas:
                scores[key] += min(1., quotas[key] / reserve) + .5 / len(cities)

    # Propagate urgency upstream only for scarce local ingredients. Recipes
    # describe dependency, not cost. Do not invent exact material requirements.
    for _ in range(3):
        for (city, product), urgency in list(scores.items()):
            if urgency <= 0:
                continue
            for material in recipes[city, product]:
                key = city, material
                low = rules[city].get(material, (0, 0))[0]
                stock = confirmed[city].get(material, -1)
                if key in scores and 0 <= stock < low / 3 and not running.get(key):
                    scores[key] = max(scores[key], urgency + .1)
    return scores, quotas


def active_batches(state, now, hours=24):
    running = defaultdict(int)
    seen = set()
    for change in state.data.get('scheduled_changes', ()):
        ref = change.get('reference')
        if not ref or ref in seen or not ref.startswith(('production:', 'farm:')) or change.get('credited_at'):
            continue
        finish = state._parse_time(change.get('execute_at'))
        if finish and now < finish <= now + timedelta(hours=hours):
            running[change['city'], change['resource']] += max(0, int(change['amount']))
            seen.add(ref)
    return running


def support_bands(rules, confirmed, projected, exports, imports, local, recipes, running,
                  caps, defaults, limits, weights=None, ready=None):
    """Simulate dispatch of stock and known batches before promoting a producer."""
    from module.jiangnan.core.resource import WAREHOUSE_RESOURCES
    from module.jiangnan.logistics.supply_policy import emergency_floor, refill_steps

    promotions = {}
    for item in WAREHOUSE_RESOURCES:
        sources = {}
        candidates = {}
        requests = []
        for city, bounds in rules.items():
            stock = confirmed[city].get(item, -1)
            if stock < 0 or item not in bounds or not caps.get(city):
                continue
            low, high = bounds[item]
            key = city, item
            making = running.get(key, 0)
            available = stock + making
            if city in exports and item in local.get(city, ()):
                sources[city] = available
                if (key in recipes and (ready is None or key in ready)
                        and available * 100 < caps[city] * 97 and high < caps[city]):
                    candidates[city] = (weights or {}).get(key, 1.) / (1 + max(0, high - available) / max(1, high))
            if city in imports:
                for band, start, amount in refill_steps(projected[city][item] + making, low, caps[city], limits):
                    requests.append((band, -amount, city, start))
        if not candidates:
            continue
        for band, negative_need, destination, start in sorted(requests):
            need = -negative_need
            floors = {city: emergency_floor(defaults, city, destination, item, start,
                                             rules[city][item][1], band == 1) for city in sources}
            for city in sorted(sources, key=lambda c: floors[c] - sources[c]):
                if city == destination:
                    continue
                take = min(need, max(0, sources[city] - floors[city]))
                sources[city] -= take
                need -= take
                if not need:
                    break
            if not need:
                continue
            donors = [city for city in candidates if city != destination]
            # Give one producer the next batch. Reassign once its start is recorded.
            if donors:
                city = max(donors, key=lambda c: (candidates[c], sources[c] - floors[c]))
                promotions.setdefault((city, item), band)
    return promotions


def supply_plan(config, state, now):
    from module.jiangnan.production.city_production import JiangnanCityProduction as City
    from module.jiangnan.recognition.resource_layout import ResourceLayoutManager
    from module.jiangnan.logistics.supply_policy import allocation_limits
    from module.jiangnan.core.city_metadata import CITY_NAME_TO_KEY, production_task_for_facility
    from module.jiangnan.logistics.allocation_planner import JiangnanAllocationPlanner, SPECIAL_GROUPS
    from module.jiangnan.production.manual_groups import normal_records
    from module.jiangnan.production.multi_product_production import JiangnanMultiProductProduction as Multi
    from module.jiangnan.production.production import JiangnanProduction as Single
    from module.jiangnan.production.farm_production import JiangnanFarmProduction as Farm
    from module.jiangnan.recognition.resource_layout import production_layout_page

    if not getattr(config, "data", {}).get('JiangnanCityAllocation', {}).get('Scheduler', {}).get('Enable'):
        return {}, {}, {}, set()
    # The scheduler and UI need only the rule reader, never a device session.
    planner = object.__new__(JiangnanAllocationPlanner)
    planner.config = config
    planner.resource_layout = ResourceLayoutManager(config)
    raw, errors, cities, exports, imports = planner.load_city_rules(log_status=False)
    if errors:
        return {}, {}, {}, set()
    caps = state.load_capacities(cities)
    special = {city: {group: cap for group in SPECIAL_GROUPS} for city, cap in caps.items()}
    rules, _ = planner.resolve_percentage_rules(raw, caps, special, log_status=False)
    local = planner.load_local_export_resources(rules, log_status=False)
    confirmed = state.available_for_supply(rules)
    projected = state.project_for_planning(confirmed)
    modified = getattr(config, 'modified', {})

    def current(key):
        return modified[key] if key in modified else config.cross_get(keys=key, default=None)

    recipes, capacity = {}, defaultdict(float)
    ready = set()
    # Both single and multi-product runners share the same building file.
    snapshots = {}
    for kind in (Farm, Single):
        try:
            with kind.STATE_FILE.open(encoding='utf8') as stream:
                snapshots[kind] = json.load(stream)['cities']
        except (OSError, ValueError, KeyError, TypeError):
            snapshots[kind] = {}
    shortages = state.data.get('worker_shortages', {})
    for city in rules:
        layout = planner.resource_layout.load(production_layout_page(city))
        present = {City._facility_from_label(label) for label in layout}
        for facility, name, _ in City._facility_definitions():
            if facility not in present or not current(name + '.ProductionFacilitySettings.Enable'):
                continue
            owner = production_task_for_facility(CITY_NAME_TO_KEY[city], name)
            if not (config.cross_get(keys=owner+'.Scheduler.Enable', default=False)
                    and current(owner+'.city_facility_'+name+'.Enable')):
                continue
            clock = state._parse_time(current(owner+'.city_facility_'+name+'.NextRun'))
            if facility == '农田':
                group = snapshots[Farm].get(city, {})
            else:
                group = snapshots[Single].get(city, {}).get('facilities', {}).get(facility, {})
            records = normal_records(city, facility, group.get('buildings', {}))
            weight = facility_weight(records, now, shortages.get(city))
            products = Multi.configured_products(config, name)
            if products is None:
                item = '蔬菜' if facility == '农田' else Single.FACILITY_RESOURCES.get(facility)
                if not clock or clock <= now:
                    ready.add((city, item))
                capacity[city, item] += weight
                recipes[city, item] = Single.FACILITY_INPUT_RESOURCES.get(facility, ())
            else:
                for item in products:
                    if not clock or clock <= now:
                        ready.add((city, item))
                    capacity[city, item] += weight / len(products)
                    recipes[city, item] = Multi.PRODUCT_INPUT_RESOURCES.get(facility, {}).get(item, ())
    from module.jiangnan.support.dispatch_policy import policy
    strategy = policy(getattr(config, 'data', {}))
    running = active_batches(state, now, strategy.forecast)
    limits = allocation_limits(config)
    promotions = {}
    weights = capacity if strategy.weighted else None
    if limits:
        defaults = planner.build_progressive_defaults(rules, caps, special)
        promotions = support_bands(rules, confirmed, projected, exports, imports, local,
                                   recipes, running, caps, defaults, limits, weights, ready)
    scores, quotas = production_targets(rules, confirmed, projected, exports, imports, local,
                                        recipes, running, weights)
    return promotions, scores, quotas, ready


def city_priorities(task, state, now):
    from module.logger import logger
    config = task.config
    promotions, scores, quotas, ready = supply_plan(config, state, now)
    assigned = {item: band for (city, item), band in promotions.items() if city == task.city}
    logger.attr('CitySupplyBands', assigned)
    if assigned:
        from module.jiangnan.production.production import JiangnanProduction
        from module.jiangnan.production.multi_product_production import JiangnanMultiProductProduction
        from module.jiangnan.support.task_tiers import product_tiers
        local = product_tiers(state, task.city, config.data)
        materials = {item for inputs in JiangnanProduction.FACILITY_INPUT_RESOURCES.values() for item in inputs}
        for inputs in JiangnanMultiProductProduction.PRODUCT_INPUT_RESOURCES.values():
            for ingredients in inputs.values():
                materials.update(ingredients)
        for key in scores:
            city, item = key
            if city != task.city:
                continue
            if item in assigned and assigned[item] < local.get(item, 5):
                scores[key] = 1 + min(.9, scores[key])
            elif local.get(item, 5) < 3:
                scores[key] = (4 if item in materials else 3) + min(.9, scores[key])
    activity = getattr(config, '_jiangnan_activity', None)
    if activity is not None:
        activity.priorities = {}
        activity.planned_at = now
        for city, item in ready:
            activity.priorities[city] = max(activity.priorities.get(city, 0), scores.get((city, item), 0))
    logger.attr('CitySupplyQuota', {item: n for (city, item), n in quotas.items() if city == task.city})
    return {item: value for (city, item), value in scores.items() if city == task.city and value > 0}


def prioritize_facilities(task, records, state, now):
    from module.jiangnan.core.city_metadata import SHAOXING_TRADE_GOODS_PRODUCTION
    from module.jiangnan.support.task_tiers import product_stock_levels
    from module.jiangnan.production.multi_product_production import JiangnanMultiProductProduction as Multi
    from module.jiangnan.production.production import JiangnanProduction as Single
    from module.logger import logger

    scores = city_priorities(task, state, now)
    # The city runner sets critical_products only for the selected tier.
    tiered = any(getattr(row[1], 'critical_products', None) is not None for row in records)
    # Trade goods run independently of the ordinary city's production bands.
    merchant = getattr(task, 'city_task', None) == SHAOXING_TRADE_GOODS_PRODUCTION
    levels = product_stock_levels(state, task.city) if tiered or merchant else {}
    ratios = {item: amount / limit for item, (amount, limit) in levels.items()}

    def priority(record):
        facility, runner, _, _, clock, name = record[:6]
        products = Multi.configured_products(task.config, name)
        if products is None:
            products = ('蔬菜' if facility == '农田' else Single.FACILITY_RESOURCES.get(facility),)
        else:
            runner.supply_scores = scores
        selected = getattr(runner, 'critical_products', None)
        if selected is not None:
            products = selected
        fills = [ratios[item] for item in products if item in ratios]
        fill = min(fills, default=float('inf'))
        due = task._parse_time(task._current_config(clock))
        age = (now - due).total_seconds() / 3600 if due and task.DEFAULT_TIME < due < now else 0
        score = max((scores.get(item, 0) for item in products), default=0) + min(3, age / 4)
        # Only compare within the tier already admitted by the city runner.
        # A repeated failure must not permanently displace other due work.
        overdue = 0
        if age >= 1 and hasattr(task, '_runner_buildings'):
            buildings = task._runner_buildings(runner, facility)
            if any(item.get('state') == 'unknown' for item in buildings.values()):
                overdue = age
        if merchant:
            # When several shops have a stockout, prefer the emptier range.
            average = sum(fills) / len(fills) if fills else fill
            return -fill, -average, overdue, score
        return overdue, -fill, score if scores or tiered else 0

    records.sort(key=priority, reverse=True)
    logger.attr('CitySupplyPriority', [record[0] for record in records])
