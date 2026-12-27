"""Global special resident permissions and legacy city rule migration."""
import re
from difflib import SequenceMatcher

from module.jiangnan.core.city_metadata import CITY_KEY_TO_NAME as CITY_NAMES


RESERVATION_TASK = 'JiangnanSpecialResidentReservation'
ACTIVITIES = {
    'production': ('普通生产', '生产'),
    'allocation': ('物资调配', '运输'),
    'furniture': ('绍兴家具铺', '家具铺'),
    'trade_post': ('杭州商栈', '商栈'),
    'merchant': ('徽商',),
    'ship': ('宁波商船', '商船'),
    'canal': ('扬州大运河', '大运河'),
    'station': ('驿站队长', '驿站'),
}
ACTIVITY_KEYS = {alias: key for key, labels in ACTIVITIES.items()
                 for alias in (key,) + labels}
ACTIVITY_KEYS['禁止使用'] = 'blocked'


def normalize_resident_name(name):
    return re.sub(r'[^\u4e00-\u9fffA-Za-z0-9]', '', str(name or '')).translate(
        str.maketrans('麥滿', '麦满')
    )


def global_rules_text(config):
    """Merge old city permissions once. An explicit global field wins even when empty."""
    data = config if isinstance(config, dict) else getattr(config, 'data', {})
    settings = data.get(RESERVATION_TASK, {}) if isinstance(data, dict) else {}
    if 'reserved_global' in settings:
        return settings['reserved_global'].get('Rules') or ''
    merged = {}
    for key in CITY_NAMES:
        fields = settings.get('reserved_' + key, {})
        for name, allowed in parse_resident_rules(fields.get('Rules'), strict=False).items():
            merged.setdefault(name, set()).update(allowed)
        for raw in re.split(r'[,，、;；\s]+', str(fields.get('Names') or '')):
            name = normalize_resident_name(raw)
            if 2 <= len(name) <= 32:
                merged.setdefault(name, set())
    return format_resident_rules(merged)


def format_resident_rules(rules):
    lines = []
    for name, allowed in rules.items():
        tokens = ['禁止使用' if item == 'blocked' else ACTIVITIES.get(item, (item,))[0]
                  for item in sorted(allowed)]
        lines.append(f'{name}: ' + '、'.join(tokens) if tokens else f'{name}:')
    return '\n'.join(lines)


def product_key(facility_task, product):
    return f'{facility_task}/{product}'


def parse_resident_rules(text, strict=True):
    """Parse one `name: activity, activity` rule per line."""
    rules = {}
    for number, line in enumerate(str(text or '').splitlines(), 1):
        if not line.strip():
            continue
        parts = re.split(r'[:：]', line, maxsplit=1)
        raw_name = parts[0].strip()
        name = normalize_resident_name(raw_name)
        tokens = re.split(r'[,，、;；\s]+', parts[1].strip()) if len(parts) == 2 else ['']
        valid_name = bool(re.fullmatch(r'[\u4e00-\u9fffA-Za-z0-9]{2,32}', raw_name))
        valid_scope = tokens == [''] and len(parts) == 2 or all(
            token in ACTIVITY_KEYS or re.fullmatch(r'Jiangnan[A-Za-z0-9]+Production(?:/[\w]+)?', token)
            for token in tokens
        )
        if not valid_name or not valid_scope or name in rules:
            if strict:
                raise ValueError(f'Invalid or duplicate special resident rule on line {number}')
            if name:
                rules[name] = frozenset()
            continue
        rules[name] = frozenset(ACTIVITY_KEYS.get(token, token) for token in tokens if token)
    return rules


class ResidentPolicy:
    def __init__(self, activity, rules, facility_task=None, product=None):
        self.activity = activity
        self.rules = rules
        self.facility = facility_task if activity == 'production' else None
        self.product = product_key(self.facility, product) if self.facility and product else None

    def __bool__(self):
        return bool(self.rules)

    def rank(self, name):
        name = normalize_resident_name(name)
        if len(name) < 2:
            return None
        if name in self.rules:
            allowed = self.rules[name]
            if 'blocked' in allowed:
                return None
            # More specific production matches precede general permissions.
            if self.product in allowed:
                return -2
            if self.facility in allowed:
                return -1 if self.product else 0
            return 0 if self.activity in allowed else None
        if any(len(resident) >= 2 and (name in resident or resident in name
                                     or SequenceMatcher(None, name, resident).ratio() >= 2 / 3)
               for resident in self.rules):
            return None
        return 1


def resident_policy(config, city, activity, facility_task=None, product=None):
    # Keep the city argument for existing task callers. Permissions are global.
    rules = parse_resident_rules(global_rules_text(config), strict=False)
    return ResidentPolicy(activity, rules, facility_task, product)
