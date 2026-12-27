"""Visible assignee cards and the upper-left 已安排 ribbon."""
from functools import lru_cache
import re
from module.jiangnan.recognition.icon_library import ui_icon

import cv2
import numpy as np

from module.base.button import Button
from module.jiangnan.residents.resident_reservation import normalize_resident_name, resident_policy


def refresh_selection(device, interval=0.06):
    """Take one fresh frame without waiting for the normal map scan interval."""
    timer = getattr(device, '_screenshot_interval', None)
    if timer is not None and isinstance(timer.limit, (int, float)) and timer.limit > interval:
        remaining = interval - timer.current_time()
        if remaining > 0:
            device.sleep(remaining)
        # screenshot() resets this timer and runs the usual popup checks.
        timer.clear()
    device.screenshot()


def same_resident(before, after, area):
    """Verify the native card, availability and name again before dispatch."""
    from module.jiangnan.recognition.production_controls import portrait_slots
    from module.jiangnan.recognition.text import read_lines

    crops = []
    for frame in (before, after):
        slots = [(x, y) for x, y in portrait_slots(frame)
                 if x <= area[0] < area[2] <= x+116 and y+30 <= area[1] < area[3] <= y+147]
        if len(slots) != 1 or resident_is_arranged(frame, *slots[0]):
            return False
        for l, t, right, bottom in production_name_areas(frame, *slots[0]):
            crops.append(frame[t:bottom, l:right])
    names = [normalize_resident_name(word) for word, _ in read_lines(crops)]
    return len(names) == 4 and len(names[0]) >= 2 and len(set(names)) == 1


@lru_cache(maxsize=1)
def _arranged_ribbon():
    return cv2.cvtColor(ui_icon('arranged'), cv2.COLOR_RGB2GRAY)


def resident_is_arranged(image, x, y):
    """Check the corner of a card whose name row starts near (x, y)."""
    if image is None:
        return False
    # Rows can move slightly while scrolling. The ribbon sits above and to
    # the left of the portrait, away from talent and level badges.
    corner = image[max(0, y - 25):y + 60, max(0, x - 20):x + 65]
    template = _arranged_ribbon()
    if (template is None or corner.shape[0] < template.shape[0]
            or corner.shape[1] < template.shape[1]):
        return False
    gray = cv2.cvtColor(corner, cv2.COLOR_RGB2GRAY)
    score = cv2.minMaxLoc(cv2.matchTemplate(gray, template, cv2.TM_CCOEFF_NORMED))[1]
    return score >= 0.82


def resident_name_areas(left, top):
    # Name glyphs start below the portrait's top border. The old crops cut
    # their lower half and included the adjacent red talent badge, causing
    # even 麦小满 to disagree between the two reads. Keep both full-height
    # crops in the name column, clear of that badge.
    return ((left + 119, top + 14, left + 249, top + 63),
            (left + 123, top + 17, left + 251, top + 62))


def transport_resident_name_areas(image, left, top, fallback):
    """Only use the transport layout when the card shows the exploration attribute."""
    from module.jiangnan.recognition import text
    from module.jiangnan.recognition.production_controls import attribute_edge
    edge = attribute_edge(image, left, top)
    if edge is None:
        return fallback
    label = image[edge+4:edge+39, left+130:left+212]
    if not text.read_lines([label], {'探险'})[0][0]:
        return fallback
    return _name_above_rule(left, edge)


def _name_above_rule(left, edge):
    return ((left+119, edge-54, left+249, edge-5),
            (left+123, edge-51, left+251, edge-7))


def production_name_areas(image, left, top):
    """Align the name with the native attribute rule on a scrolled card."""
    from module.jiangnan.recognition.production_controls import attribute_edge
    edge = attribute_edge(image, left, top)
    return resident_name_areas(left, top) if edge is None else _name_above_rule(left, edge)


def production_yield_order(image, slots, ocr_factory):
    """Tie-break by visible yield only when both crops agree for every candidate."""
    if len(slots) < 2 or not isinstance(image, np.ndarray):
        return slots
    boxes = []
    for x, y in slots:
        for top, bottom in ((48, 103), (55, 112)):
            area = (x + 205, y + top, x + 360, y + bottom)
            boxes.append(Button(area=area, color=(), button=area, name='PRODUCTION_YIELD'))
    raw = ocr_factory(buttons=boxes, lang='cnocr', name='PRODUCTION_YIELDS').ocr(image)
    if not isinstance(raw, (list, tuple)) or len(raw) != len(boxes):
        return slots
    scores = []
    metric = None
    for left, right in zip(raw[::2], raw[1::2]):
        match = re.fullmatch(r'增加([0-9]{1,3})[%％](产量|铜钱)', str(left))
        if not match or left != right or metric not in (None, match[2]):
            return slots
        metric = match[2]
        scores.append(int(match[1]))
    return [slot for _, slot in sorted(zip(scores, slots), key=lambda item: -item[0])]


def _read_resident_names(image, areas, ocr_factory):
    buttons = [Button(area=area, color=(), button=area, name='RESIDENT_NAME')
               for area in areas]
    raw = ocr_factory(buttons=buttons, lang='cnocr', name='RESIDENT_NAMES').ocr(image)
    if not isinstance(raw, (list, tuple)):
        raw = [raw]
    names = [normalize_resident_name(item) for item in raw[:len(areas)]]
    return names + [''] * (len(areas) - len(names))


def _rank_resident_names(names, policy, preferred):
    ranking = []
    for index, name in enumerate(names):
        rank = policy.rank(name)
        if rank is not None:
            preference = preferred.index(name) if name in preferred else len(preferred)
            ranking.append((rank, preference, index))
    return [index for _, _, index in sorted(ranking)]


def _first_resident_choice(image, cards, policy, ocr_factory, preferred):
    # Confirm the first two cards in the initial batch. This often covers the
    # first eligible card even when the first portrait is reserved.
    first_areas = [areas[0] for areas, _ in cards]
    first_checks = [areas[1] for areas, _ in cards[:2]]
    readings = _read_resident_names(
        image, first_areas + first_checks, ocr_factory,
    )
    names, confirmations = readings[:len(cards)], readings[len(cards):]
    pending = []
    fallback = []
    for index in _rank_resident_names(names, policy, preferred):
        if index >= len(confirmations):
            pending.append(index)
        elif names[index] == confirmations[index]:
            fallback = [(cards[index][1], names[index])]
            break

    if pending:
        checks = _read_resident_names(image, [cards[index][0][1] for index in pending], ocr_factory)
        for index, check in zip(pending, checks):
            if names[index] == check:
                return [(cards[index][1], check)]
    return fallback


def rank_resident_cards(image, cards, policy, ocr_factory, preferred=(), *, first_only=False):
    """Rank only corroborated names, confirming only needed cards for a single choice."""
    if not cards:
        return []
    if first_only and len(cards) >= 4:
        return _first_resident_choice(image, cards, policy, ocr_factory, preferred)

    areas = [area for name_areas, _ in cards for area in name_areas]
    raw = _read_resident_names(image, areas, ocr_factory)
    names = [left if left == right else '' for left, right in zip(raw[::2], raw[1::2])]
    ranking = _rank_resident_names(names, policy, preferred)
    if first_only:
        ranking = ranking[:1]
    return [(cards[index][1], names[index]) for index in ranking]


def exclusive_resident_cards(image):
    from module.jiangnan.recognition.production_controls import portrait_slots
    return [(resident_name_areas(left, top), (left+26, top+50, left+86, top+120))
            for left, top in portrait_slots(image)
            if not resident_is_arranged(image, left, top)]


def guarded_resident_choices(config, city, activity, image, ocr_factory=None):
    policy = resident_policy(config, city, activity)
    if not policy:
        return None
    if ocr_factory is None:
        from module.jiangnan.recognition.ocr import Ocr

        ocr_factory = Ocr
    return rank_resident_cards(image, exclusive_resident_cards(image), policy, ocr_factory)


def unarranged_assignee_cards(image):
    """Only for panels with a direct-start tile in the first slot."""
    from module.jiangnan.recognition.production_controls import portrait_slots
    return [(x, y) for x, y in portrait_slots(image)
            if (x, y) != (334, 55) and not resident_is_arranged(image, x, y)]
