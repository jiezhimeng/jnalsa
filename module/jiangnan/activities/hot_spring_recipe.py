"""The five color packs in their display order on the hot spring panel."""
import re


PACK_NAMES = ('草本', '薄荷', '生姜', '枸杞', '多彩')
PACK_PATTERN = '(?:' + '|'.join(PACK_NAMES) + ')'
RECIPE_PATTERN = rf'\s*{PACK_PATTERN}(?:[,，、\s]*{PACK_PATTERN}){{0,4}}\s*'


def parse_recipe(value):
    text = str(value or '')
    if re.fullmatch(RECIPE_PATTERN, text):
        return tuple(re.findall(PACK_PATTERN, text))
    return ()


def migrate_slot_recipe(value):
    """Translate the previous version's numbered slots to pack names."""
    text = str(value).strip()
    if re.fullmatch(r'[1-5](?:[,，、\s]+[1-5]){0,2}', text):
        return '，'.join(PACK_NAMES[int(slot) - 1] for slot in re.findall(r'[1-5]', text))
    return value
