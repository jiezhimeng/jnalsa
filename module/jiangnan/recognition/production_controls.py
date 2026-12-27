"""Native production controls shared by search, farm and bamboo navigation."""
import cv2
import numpy as np

from module.jiangnan.recognition.icon_library import ui_icon


def _peaks(scores, minimum, radius):
    while scores.size:
        _, score, _, (x, y) = cv2.minMaxLoc(scores)
        if score < minimum:
            break
        yield x, y
        scores[max(0, y-radius):y+radius+1] = 0


def _project(rgb):
    # Correlate both images in the same channel, without segmenting the map.
    return cv2.subtract(rgb[:, :, 1], rgb[:, :, 0])


def selector_buttons(image, area):
    left, top, right, bottom = area
    patch = image[top:bottom, left:right]
    ref = ui_icon('selector_button')
    h, w = ref.shape[:2]
    if patch.shape[0] < h or patch.shape[1] < w:
        return []
    scores = cv2.matchTemplate(_project(patch), _project(ref), cv2.TM_CCOEFF_NORMED)
    from module.jiangnan.recognition import text
    boxes = sorted(((left+x+5, top+y+4, left+x+153, top+y+49)
                    for x, y in _peaks(scores, .66, 28)), key=lambda box: box[1])
    if len(boxes) != 2:
        return []
    lines = [image[y:b, x+21:r-21] for x, y, r, b in boxes]
    words = [word for word, _ in text.read_lines(lines)]
    return boxes if words == ['上一个', '下一个'] else []


def building_arrows(image, max_y):
    ref = ui_icon('building_arrow')
    h, w = ref.shape[:2]
    search = image[:max_y+4, 60:-60]
    if search.shape[0] < h or search.shape[1] < w:
        return []
    scores = cv2.matchTemplate(_project(search), _project(ref), cv2.TM_CCOEFF_NORMED)
    found = []
    for x, y in _peaks(scores, .76, 65):
        cx, tip = x+90, y+128
        if 90 <= cx <= image.shape[1]-90 and tip <= max_y:
            distance = (cx-image.shape[1]//2)**2 + (tip-61-image.shape[0]*.35)**2
            found.append((distance, cx, tip, 57, 122))
    return found


def matches_control(patch, ref, minimum):
    if patch.shape[0] < ref.shape[0] or patch.shape[1] < ref.shape[1]:
        return False
    return cv2.minMaxLoc(cv2.matchTemplate(patch, ref, cv2.TM_CCOEFF_NORMED))[1] >= minimum


def filter_active(image, area):
    left, top, right, bottom = area
    return matches_control(image[top-6:bottom+6, left-6:right+6], ui_icon('filter_cancel'), .75)


def filter_dialog(image, require_reset):
    from module.jiangnan.recognition import text
    ref = ui_icon('filter_action')
    # Reset briefly flashes after being pressed. Confirmation must still be readable.
    actions = [(748, '确定')]
    if require_reset:
        actions.append((528, '重置筛选'))
    if not all(matches_control(image[570:659, x-111:x+111], ref, .60) for x, _ in actions):
        return False
    lines = [image[594:636, x-70:x+70] for x, _ in actions]
    return all(word == expected for (word, _), (_, expected)
               in zip(text.read_lines(lines), actions))


def production_labels(image, columns):
    """Match both edges of the native strip, ignoring text and category tint."""
    if image is None or image.shape[0] < 590:
        return []
    ref = ui_icon('building_strip')
    hits = []
    for column, x in enumerate(columns):
        region = image[112:590, x-80:x+80]
        if region.shape[1] < ref.shape[1]:
            continue
        channels = []
        for src, sample in zip(cv2.split(region), cv2.split(ref)):
            upper = cv2.matchTemplate(src[:-30], sample[:8], cv2.TM_CCOEFF_NORMED)
            lower = cv2.matchTemplate(src[30:], sample[-8:], cv2.TM_CCOEFF_NORMED)
            channels.append(abs(upper+lower)*.5)
        for _, y in _peaks(np.maximum.reduce(channels), .57, 35):
            hits.append((115+y, column))
    return sorted(hits)


def portrait_slots(image):
    """Match the visible top rail, clear of the 已安排 ribbon and portrait."""
    if not isinstance(image, np.ndarray) or image.shape[0] < 650 or image.shape[1] < 1080:
        return []
    slots = []
    for x in (334, 715):
        region = image[42:590, x+22:x+112]
        scores = []
        for key in ('portrait_r', 'portrait_sr', 'portrait_ssr', 'tax_top'):
            rail = ui_icon('worker_'+key)[2:-2, 34:-10]
            scores.append(cv2.matchTemplate(region, rail, cv2.TM_CCOEFF_NORMED))
        for _, offset in _peaks(np.maximum.reduce(scores), .70, 70):
            # The first row has extra header padding. Subsequent slots use
            # the actual rail position even when the list has scrolled.
            y = 55 if offset < 65 else offset+39
            if y < 570:
                slots.append((x, y))
    return sorted(slots, key=lambda p: (p[1], p[0]))


def attribute_edge(image, x, y):
    if not isinstance(image, np.ndarray):
        return None
    patch = image[y+35:y+92, x+135:x+246]
    if patch.shape[:2] != (57, 111):
        return None
    rule = ui_icon('worker_rule').transpose(1, 0, 2)
    scores = cv2.matchTemplate(cv2.cvtColor(patch, cv2.COLOR_RGB2GRAY),
                               cv2.cvtColor(rule, cv2.COLOR_RGB2GRAY), cv2.TM_CCOEFF_NORMED)
    _, value, _, (_, dy) = cv2.minMaxLoc(scores)
    return y+37+dy if value >= .58 else None


def side_portraits(image):
    if image is None or image.shape[0] < 660 or image.shape[1] < 805:
        return False
    frame = cv2.cvtColor(ui_icon('worker_frame'), cv2.COLOR_RGB2GRAY)
    for x, strip in ((480, frame[12:-12, :10]), (800, frame[12:-12, -10:])):
        patch = cv2.cvtColor(image[565:661, x-14:x+14], cv2.COLOR_RGB2GRAY)
        if not matches_control(patch, strip, .55):
            return False
    return True


def harvest_overlay(controls):
    """Verify the best coarse candidate at the screenshot's original resolution."""
    if min(controls.shape[:2]) < 48:
        return False
    small = cv2.resize(controls, None, fx=.5, fy=.5, interpolation=cv2.INTER_AREA)
    for key, minimum in (('force_scroll', .72), ('video_action', .82), ('harvest_button', .74)):
        ref = ui_icon(key)
        h, w = ref.shape[:2]
        if controls.shape[0] < h or controls.shape[1] < w:
            continue
        sample = cv2.resize(ref, None, fx=.5, fy=.5, interpolation=cv2.INTER_AREA)
        _, score, _, (x, y) = cv2.minMaxLoc(cv2.matchTemplate(
            small, sample, cv2.TM_CCOEFF_NORMED))
        if score >= minimum-.15:
            region = controls[max(0, y*2-4):y*2+h+4, max(0, x*2-4):x*2+w+4]
            if matches_control(region, ref, minimum):
                return True
    return False
