"""Keep route-only buildings out of ordinary city production."""
import re


ROUTE_GROUPS = {('宁波府', '竹林'), ('松江府', '改良农田')}


def normal_cards(labels, image, facility):
    """Preserve card slots so the selected label, count and click always agree."""
    result = [''] * len(labels)
    for slot, label in enumerate(labels):
        match = re.fullmatch(r'([1-5一二三四五])?级?' + facility + r'(\d*)', label)
        if not match:
            continue
        level, count = match.groups()
        if facility == '改良农田':
            from module.jiangnan.production.songjiang_crab_map import farm_card_level
            visual = farm_card_level(image, slot)
            if visual == '1':
                continue
            level = level or visual
        if level and level not in ('1', '一'):
            result[slot] = f'{level}级{facility}{count}'
    return result


def normal_records(city, facility, records, level=None, total=None):
    if (city, facility) not in ROUTE_GROUPS:
        return records
    # Old ungraded crab cards were all marked level four, even the route.
    # Keep the ledger intact but don't project capacity before a verified visit.
    return {key: row for key, row in records.items()
            if str(row.get('level')) not in ('1', '一')
            and (facility != '改良农田' or row.get('verified_group'))
            and (level is None or row.get('level') == level and row.get('total') == total)}


def inspection_records(runner, city, facility, prelocated):
    runner._manual_production_city = city
    records = (getattr(runner, 'data', {}).get('cities', {}).get(city, {})
               .get('facilities', {}).get(facility, {}).get('buildings', {}))
    if prelocated and (city, facility) in ROUTE_GROUPS:
        if not re.match(r'^[2-5二三四五]级?', prelocated):
            return None
        group = runner.parse_search_result(prelocated, facility)
        if group[0] is None:
            return None
        return normal_records(city, facility, records, *group)
    return normal_records(city, facility, records)
