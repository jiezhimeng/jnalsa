"""Locate production controls with game sprites and verify variable text via OCR."""
import cv2

from module.jiangnan.recognition import text
from module.jiangnan.recognition.icon_library import ui_icon


def _peaks(image, ref, cutoff, limit=12):
    h, w = ref.shape[:2]
    if image.shape[0] < h or image.shape[1] < w:
        return
    scores = cv2.matchTemplate(image, ref, cv2.TM_CCOEFF_NORMED)
    for _ in range(limit):
        _, value, _, (x, y) = cv2.minMaxLoc(scores)
        if value < cutoff:
            break
        yield x, y
        scores[max(0, y-h//2):y+h//2, max(0, x-w//2):x+w//2] = 0


def _contrast(rgb):
    # Same continuous chroma channel for the native artwork and the screenshot.
    return cv2.subtract(rgb[:, :, 0], rgb[:, :, 1])


def completion(frame, area, excluded, minimum=.90, edge=False):
    left, top, right, bottom = area
    left, top = max(0, left), max(0, top)
    roi = frame[top:bottom, left:right]
    if not roi.size:
        return None
    gray = cv2.cvtColor(roi, cv2.COLOR_RGB2GRAY)
    for clipped in ((False, True) if edge else (False,)):
        for key in ('harvest_text', 'harvest_selected'):
            ref = cv2.cvtColor(ui_icon(key), cv2.COLOR_RGB2GRAY)
            if clipped:
                ref = ref[-39:]
            h, w = ref.shape
            for u, v in _peaks(gray[:78] if clipped else gray, ref[2:-5, 3:37], .68):
                x, y = max(0, u-3), max(0, v-2)
                if x+w > roi.shape[1] or y+h > roi.shape[0]:
                    continue
                # Keep the click and exclusion anchor on the label's content
                # rectangle, independent of the padding around the glyphs.
                bx, by = min(left+u, frame.shape[1]-w), min(top+v, frame.shape[0]-h)
                box = (bx, by, bx+w, by+h)
                cx, cy = text.center(box)
                if any(abs(cx-a) <= 20 and abs(cy-b) <= 20 for a, b in excluded):
                    continue
                crop = roi[y:y+h, x:x+w]
                line = crop if clipped else text.horizontal_line(crop, 2)
                expected = '成' if clipped else '完成'
                if text.read_lines([line], {expected}, minimum)[0][0]:
                    return box
    return None


def warehouse_banner(frame, area, minimum=.90):
    """Anchor on the bottom of the banner when its top is off screen."""
    left, _, right, bottom = area
    roi = frame[:bottom, left:right]
    if not roi.size:
        return None
    feature = _contrast(roi)
    ref = _contrast(ui_icon('harvest_full'))
    candidates, lines = [], []
    for count, height in ((4, len(ref)), (2, 80)):
        search = feature if count == 4 else feature[:125]
        for x, y in _peaks(search, ref[-height:], .56, 6):
            cx, end = x+29, y+height-4
            strip = roi[end-7-count*31:end-7, cx-21:cx+21]
            lines.append(text.horizontal_line(strip, count))
            candidates.append((left+cx-28, end-140, '已满' if count == 2 else '仓库已满'))
    for (x, y, expected), (word, score) in zip(candidates, text.read_lines(lines, minimum=minimum)):
        if word == expected:
            return x, y, score
    return None


def modal_buttons(patch, left, top):
    ref = _contrast(ui_icon('harvest_button'))
    return [(left+x+5, top+y+5, 204, 58)
            for x, y in _peaks(_contrast(patch), ref, .68)] if patch.size else []


def flag_visible(frame, cx, cy):
    # The text sits below the product icon. Compare only the visible flag.
    y = cy-87
    start, end = max(0, -y+5), min(132, len(frame)-y-5)
    patch = frame[y+start-5:y+end+5, max(0, cx-39):cx+39]
    if end-start < 40 or not patch.size:
        return True
    ref = ui_icon('harvest_flag')[start:end]
    return next(_peaks(_contrast(patch), _contrast(ref), .45), None) is not None
