"""Navigation within one already searched facility group."""

from module.jiangnan.core.frame import capture_if_needed


def selector_position(owner, facility, total, level):
    """A pair of arrows alone cannot identify the facility or its ordinal."""
    from module.jiangnan.recognition.ocr import Ocr
    device = owner.device
    capture_if_needed(device)
    if owner.is_network_timeout_popup():
        return None
    pair = owner._farm_navigation_pair(owner._find_navigation_buttons())
    if not pair:
        return None
    ordinal = owner._farm_navigation_index(pair)
    if not ordinal or ordinal[1] != total:
        return None
    left, top, right, _ = pair[0].button
    if top < 105:
        return None
    areas = [(left, top-100, right, top-56), (left, top-98, right, top-62)]
    labels = Ocr(areas, lang='cnocr', name='FACILITY_SELECTOR_TITLE').ocr(device.image)
    expected = f'{level}级{facility}' if level else facility
    if labels and len(labels) == 2 and all(str(label).strip() == expected for label in labels):
        return ordinal[0]
    return None


def steps(current, target, total):
    forward = (target - current) % total
    backward = (current - target) % total
    return (1, forward) if forward <= backward else (-1, backward)


def move_to(owner, facility, target, total, current, level):
    direction, count = steps(current, target, total)
    for _ in range(count):
        if not owner._next_farm(direction=direction, expected_start=(current, total)):
            return False
        current = (current - 1 + direction) % total + 1
    return selector_position(owner, facility, total, level) == target


def select_group_instance(owner, facility, index, total, inspected, level):
    """Reuse an intact selector, otherwise reopen the group and verify again."""
    if not 1 <= index <= total:
        return False
    farm = facility == '农田'
    if inspected:
        current = selector_position(owner, facility, total, level)
        if current is not None and move_to(owner, facility, index, total, current, level):
            return True
        if farm:
            located = owner.search_building(
                facility, result_validator=owner._is_standard_farm_result,
                rejected_is_not_found=lambda value: '改良农田' in value)
        else:
            located = owner.search_building(
                facility, result_validator=owner._result_validator(facility), exact=True)
        if not located:
            return False
        result = owner.last_search_result_name
        group = owner.parse_search_result(result) if farm else owner.parse_search_result(result, facility)
        if group != (level, total):
            return False

    # A fresh search normally selects 1/N. Use the shortcut only if fully
    # identified. Never resume a failed reverse move with blind forward taps.
    if steps(1, index, total)[0] < 0:
        current = selector_position(owner, facility, total, level)
        if current is not None:
            return move_to(owner, facility, index, total, current, level)
    if farm:
        return all(owner._next_farm(expected_start=(position, total)) for position in range(1, index))
    return owner._select_production_instance(facility, index, expected_group=(level, total))
