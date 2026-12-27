"""Station screenshot recognition, calibrated against the supplied MuMu frames."""

import cv2
import numpy as np

from module.base.template_peak import template_peak
from module.jiangnan.recognition import text
from module.jiangnan.recognition.icon_library import ui_icon
from module.jiangnan.post_station.cities import ALL_MAP_NAMES, MAP_REGION


def match(image, name, region, threshold=0.86, tone=26):
    x1, y1, x2, y2 = region
    roi = image[y1:y2, x1:x2]
    if name.startswith("map_"):
        return map_labels(image, region).get(name[4:])
    key = 'post_station/' + name
    if key in text.LABELS:
        return text.locate(image, key, region)
    reference = ui_icon(name)
    h, w = reference.shape[:2]
    if roi.shape[0] < h or roi.shape[1] < w:
        return None
    score, (x, y) = template_peak(reference, roi)
    if score < threshold:
        return None
    # Correlation alone also matches controls behind a modal dimming layer.
    difference = np.mean(np.abs(roi[y:y+h, x:x+w].astype(float) - reference))
    if difference > tone:
        return None
    # The rightmost 16 px of the green roof can show another building.
    # Exclude those pixels from matching but protect the full roof from taps.
    extent = w + 16 if name == 'resource_obstruction_green_roof' else w
    return x1 + x, y1 + y, x1 + x + extent, y1 + y + h


def pinned_labels(image):
    """Return name-label boxes of visible cards with a top-right pin badge.

    Pins are detected independently of item names/icons, so new resources need
    no bundled resource template. The badge itself is never a click target.
    """
    reference = ui_icon('pin')
    roi = image[108:650, 345:1085]
    scores = cv2.matchTemplate(roi, reference, cv2.TM_CCOEFF_NORMED)
    peaks = (scores >= .86) & (scores == cv2.dilate(scores, np.ones((15,15),np.uint8)))
    ys, xs = np.where(peaks)
    result = []
    for y, x in zip(ys, xs):
        left, top = int(x)+345, int(y)+108
        # Only the six resource-card columns can contain pin badges.
        if min(abs(left-(444+122*col)) for col in range(6)) > 10:
            continue
        box = (left-83, top+114, left+11, top+158)
        if box[1] >= 112 and box[3] <= 650:
            result.append(box)
    return sorted(result, key=lambda box:(box[1]//80,box[0]))


def map_labels(image, region=MAP_REGION):
    """Match both ends of the stretchable plaque, then read its vertical name."""
    x1, y1, x2, y2 = region
    roi = image[y1:y2, x1:x2]
    if not roi.size:
        return {}
    gray = cv2.cvtColor(roi, cv2.COLOR_RGB2GRAY)
    plaque = cv2.cvtColor(ui_icon('station_plaque'), cv2.COLOR_RGB2GRAY)
    if gray.shape[0] < 120 or gray.shape[1] < plaque.shape[1]:
        return {}
    scores = cv2.matchTemplate(gray, plaque[-14:], cv2.TM_CCOEFF_NORMED)
    names = {name: key for key, name in ALL_MAP_NAMES.items()}
    names['敬请期待'] = 'unreleased'
    boxes, crops = [], []
    for _ in range(12):
        _, score, _, (x, y) = cv2.minMaxLoc(scores)
        if score < .54:
            break
        scores[max(y-28, 0):y+28, max(x-15, 0):x+15] = 0
        if y < 108:
            continue
        start = max(0, y-225)
        # Only a narrow strip above a detected base can contain its cap.
        # Include the template extent so the candidate coordinates stay identical.
        strip = gray[start:y-107+13, max(0, x-4):x+5+plaque.shape[1]-1]
        tops = cv2.matchTemplate(strip, plaque[:14], cv2.TM_CCOEFF_NORMED)
        _, top_score, _, (_, dy) = cv2.minMaxLoc(tops)
        h = y-start-dy+14
        if abs(h-145) > 6 and not 170 <= h <= 226:
            continue
        if .36 <= top_score < .44:
            # A finish seal can overlap the top edge. Check the corresponding
            # native ornament locally, never infer a map name from it.
            key = 'station_long' if h >= 170 else 'station_seal'
            ornament = cv2.cvtColor(ui_icon(key), cv2.COLOR_RGB2GRAY)
            cap = ornament[:14] if h >= 170 else ornament
            row = start+dy
            patch = gray[max(0, row-9):row+31, max(0, x-5):x+67]
            if patch.shape[1] >= cap.shape[1]:
                support = cv2.minMaxLoc(cv2.matchTemplate(patch, cap, cv2.TM_CCOEFF_NORMED))[1]
                if support >= .68:
                    top_score = support
        if top_score < .44:
            continue
        cx, cy = x+26, y+14-h//2-2
        for count in ((2, 3, 4) if h < 160 else (5, 6, 7)):
            left = cx-16+int(count == 2)
            half = count*14 + (3 if count == 2 else 0)
            middle = cy-int(count == 2)
            if middle < half:
                continue
            line = roi[middle-half:middle+half, left:left+32]
            boxes.append((count, (left+x1, middle-half+y1, left+x1+32, middle+half+y1)))
            crops.append(text.horizontal_line(line, count))
    found = {}
    for (count, box), (name, _) in zip(boxes, text.read_lines(crops, names)):
        if name and len(name) == count:
            key = names[name]
            found[key] = None if key in found else box
    # The completed 阊门 seal often scores below .90. Require the neighbouring
    # Suzhou plaque and agreement on the exact name across shifted crops.
    if found.get('qilishantang') and 'changmen' not in found:
        for count, box in boxes:
            l, t, r, b = box
            if count != 2 or b >= found['qilishantang'][1]:
                continue
            variants = [text.horizontal_line(image[t:b, l+dx:r+dx], 2) for dx in (-1, 0, 1, 2)]
            votes = text.read_lines(variants, ('阊门',), minimum=.75)
            if sum(word == '阊门' for word, _ in votes) >= 2:
                found['changmen'] = None if 'changmen' in found else box
    return found


def pinned_names(image):
    boxes = pinned_labels(image)
    crops = [image[y:b, x:r] for x, y, r, b in boxes]
    return [(word, box) for (word, _), box in zip(text.read_lines(crops), boxes)]


def crew_shortage_confirm(image):
    """Require the expedition-specific message and its visible confirm button."""
    if image is None:
        return None
    if not match(image, 'crew_shortage_text', (373, 286, 922, 401), threshold=.91):
        return None
    from module.jiangnan.recognition.controls import notice_yes
    return notice_yes(image)


def page(image):
    if image is None:
        return 'unknown'
    # All-tab pins can point to crafting buildings as well as gathering nodes.
    # Confirm both the blue paper frame and the make button; never infer this
    # state from a blurred field control or the red button colour alone.
    if (match(image, 'resource_craft', (475, 535, 800, 610))
            and match(image, 'resource_craft_frame', (295, 55, 370, 255))):
        return 'craft'
    if crew_shortage_confirm(image) is not None:
        return 'crew_shortage'
    checks = (
        ('exhausted', (530, 155, 755, 235)),
        ('exit', (365, 305, 715, 380)),
        ('list', (198, 54, 312, 410)),
        ('characters', (200, 140, 310, 445)),
        ('overview', (410, 442, 605, 510)),
        ('field', (1188, 192, 1260, 218)),
    )
    for name, region in checks:
        if match(image, name, region):
            return name
    if map_labels(image):
        return 'maps'
    return 'unknown'


def unreachable(image):
    from module.jiangnan.recognition.text import locate
    return image is not None and locate(image, 'post_station/unreachable', (435, 100, 845, 440)) is not None


def red_arrow(image):
    """Refine the native guide sprite at full resolution for a stable tap anchor."""
    roi = image[:-15, 90:1170]
    ref = ui_icon('station_arrow')
    if min(roi.shape[:2]) < 128:
        return None
    feature = cv2.subtract(roi[:, :, 0], roi[:, :, 1])
    guide = cv2.subtract(ref[:, :, 0], ref[:, :, 1])
    scores = cv2.matchTemplate(_half(feature), _half(guide), cv2.TM_CCOEFF_NORMED)
    found = []
    for _ in range(4):
        _, score, _, (x, y) = cv2.minMaxLoc(scores)
        if score < .78:
            break
        scores[max(0,y-50):y+51, max(0,x-25):x+26] = 0
        left, top = max(0, x*2-4), max(0, y*2-4)
        patch = roi[top:y*2+132, left:x*2+66]
        _, quality, _, (dx, dy) = cv2.minMaxLoc(cv2.matchTemplate(
            feature[top:y*2+132, left:x*2+66], guide, cv2.TM_CCOEFF_NORMED))
        # Animation compresses the shaft by a pixel. Prefer the default
        # height unless the shorter RGB rendering gives a better fit.
        normal = cv2.minMaxLoc(cv2.matchTemplate(patch, ref, cv2.TM_CCOEFF_NORMED))[1]
        short = cv2.minMaxLoc(cv2.matchTemplate(
            patch, cv2.resize(ref, (62, 126)), cv2.TM_CCOEFF_NORMED))[1]
        height = 126 if short > normal + .0015 else 127
        cx, tip = left+dx+120, top+dy+height
        if quality >= .80 and not (tip >= 565 and cx >= 1070):
            found.append((cx, tip, height))
    return found[0] if len(found) == 1 else None


def _half(image):
    return cv2.resize(image, None, fx=.5, fy=.5, interpolation=cv2.INTER_AREA)


def resource_target_obstructed(image, point):
    """Reject known tiled roofs covering resource targets.

    Match actual roof texture, rather than rejecting all large/gray objects
    (which would also reject ore and tree canopies).
    """
    x, y = point
    for name in ('resource_obstruction_roof', 'resource_obstruction_huizhou_roof',
                 'resource_obstruction_green_roof'):
        box = match(image, name,
                    (max(95, x-240), max(65, y-180),
                     min(1170, x+240), min(700, y+180)), threshold=.92, tone=15)
        if (box and box[0]-20 <= x <= box[2]+20
                and box[1]-20 <= y <= box[3]+20):
            return True
    return False


def bubble_click_point(image, box):
    """Choose an interior point outside the arrow's full bobbing column."""
    x1, y1, x2, y2 = box
    center = ((x1+x2)//2, (y1+y2)//2)
    arrow = red_arrow(image)
    if arrow is None:
        return center
    ax, tip, height = arrow
    if tip+20 < y1 or tip-height-20 > y2 or ax+48 < x1 or ax-48 > x2:
        return center
    # The arrow is at most 80px wide. Keep 8px beyond each side for
    # click jitter and animation; never aim below its current tip.
    inset = min(20, (x2-x1)//4)
    left, right = x1+inset, x2-inset
    regions = [(left, min(right, ax-48)), (max(left, ax+48), right)]
    regions = [(start, end) for start, end in regions if end > start]
    if not regions:
        return None
    start, end = max(regions, key=lambda region: region[1]-region[0])
    return ((start+end)//2, center[1])


def bubble(image):
    """Match the two unobstructed sides and the independent pointer below."""
    gray = _half(cv2.cvtColor(image, cv2.COLOR_RGB2GRAY))
    body = _half(cv2.cvtColor(ui_icon('gather_body'), cv2.COLOR_RGB2GRAY))
    tail = _half(cv2.cvtColor(ui_icon('gather_tail'), cv2.COLOR_RGB2GRAY))
    if min(gray.shape) < 100:
        return None
    offset = body.shape[1] - 23
    scores = (cv2.matchTemplate(gray[:, :-offset], body[:, :23], cv2.TM_CCOEFF_NORMED)
              + cv2.matchTemplate(gray[:, offset:], body[:, offset:], cv2.TM_CCOEFF_NORMED)) * .5
    _, score, _, (x, y) = cv2.minMaxLoc(scores)
    if (score < .52 or x <= 45 or x+100 >= 585 or y <= 17 or y+83 > len(gray)
            or (x+100 >= 535 and y+68 >= 282)):
        return None
    pointer = gray[y+58:y+98, x+38:x+60]
    if cv2.minMaxLoc(cv2.matchTemplate(pointer, tail, cv2.TM_CCOEFF_NORMED))[1] < .42:
        arrow = red_arrow(image)
        if arrow is None or abs(arrow[0]-(x*2+100)) > 20 or not y*2+130 <= arrow[1] <= y*2+201:
            return None
        # Return a clear side of the bubble, away from the arrow shaft.
        cx = x*2 + (47 if arrow[0] >= x*2+100 else 153)
        return cx-14, y*2+47, cx+14, y*2+91
    return x*2+2, y*2+5, x*2+194, y*2+133
