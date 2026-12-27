"""Batch OCR for known labels. Coordinates are in the supplied frame.

labels.json rows contain text, control width/height, signed ink cutoff
(positive for light letters), background RGB, local ink bounds, ink RGB and
approximate ink pixel count. Vertical rows append the height to skip above
the first character (for example the pictogram above a banner).
No pixel template is loaded. The OCR worker caches identical crop contents.
"""
import json
import re
import threading
import unicodedata
import weakref
from pathlib import Path

import cv2
import numpy as np

from module.jiangnan.recognition.ppocr_v6 import PPOCR_V6_MEDIUM, PPOCR_V6_CASCADE


LABELS = json.loads(Path(__file__).with_name('labels.json').read_text(encoding='utf8'))
VERTICAL = json.loads(Path(__file__).with_name('vertical.json').read_text(encoding='utf8'))
LABELS.update({key: row[:-1] for key, row in VERTICAL.items()})


def normalize(value):
    return re.sub(r'[\s。.,，、！？?!「」『』…]+', '', unicodedata.normalize('NFKC', value))


def read_raw(images, alphabet=None):
    """Read without normalization, leaving field-specific parsing to callers."""
    if not images:
        return []
    values = PPOCR_V6_CASCADE.atomic_ocr_for_single_lines(images, alphabet)
    if len(values) != len(images):
        raise ValueError('Incomplete OCR batch')
    return values


def read_scored(images):
    """Keep raw characters and confidence for numeric and inventory parsers."""
    if not images:
        return []
    lines = PPOCR_V6_MEDIUM.atomic_ocr_for_single_lines_scored(images)
    if len(lines) != len(images):
        raise ValueError('Incomplete label OCR batch')
    return lines


def read_lines(images, candidates=None, minimum=.90):
    """One result per input, rejecting low confidence or out-of-vocabulary lines."""
    lines = read_scored(images)
    result = []
    for value, score in lines:
        word = normalize(value)
        if word and score >= minimum and (candidates is None or word in candidates):
            result.append((word, score))
        else:
            result.append(('', 0.))
    return result


def read_consensus(images, cand_alphabet=None):
    """Preserve digits and punctuation for stock, time and stamina parsers."""
    images = list(images)
    if not images:
        return []
    values = PPOCR_V6_CASCADE.atomic_ocr_for_single_lines_consensus(
        images, cand_alphabet=cand_alphabet,
    )
    if len(values) != len(images):
        raise ValueError('Incomplete consensus OCR batch')
    return values


def seal_glyph(patch):
    """Prepare pale seal lettering as black text for the common OCR reader."""
    gray = cv2.cvtColor(patch, cv2.COLOR_RGB2GRAY)
    return cv2.resize(255 - cv2.inRange(gray, 155, 255), None, fx=2, fy=2,
                      interpolation=cv2.INTER_NEAREST)


def _counts(table, shape, bounds):
    """Pixel counts at every possible position of a fixed rectangle."""
    rows, cols = shape
    x, y, r, b = bounds
    return (table[b:b+rows,r:r+cols] - table[y:y+rows,r:r+cols]
            - table[b:b+rows,x:x+cols] + table[y:y+rows,x:x+cols])


def _boxes(image, key, area, scale, disabled, limit=3):
    _, width, height, cut, *params = LABELS[key]
    bg, ink, fg, count = params[:3], params[3:7], params[7:10], params[10]
    w, h, l, t, r, b = [round(n * float(scale)) for n in (width, height, *ink)]
    x, y, right, bottom = map(int, area)
    x, y = max(x, 0), max(y, 0)
    if right <= x or bottom <= y or min(w, h) < 1:
        return
    roi = image[y:bottom, x:right]
    if roi.shape[0] < h or roi.shape[1] < w:
        return

    def near(color, tolerance):
        if roi.ndim == 2:
            value = round(np.dot(color, [.299,.587,.114]))
            return cv2.inRange(roi, value-tolerance, value+tolerance)
        return cv2.inRange(roi, tuple(c-tolerance for c in color), tuple(c+tolerance for c in color))

    floating = key.endswith(('_toast', '/unreachable'))
    mask = near(fg, 65 if disabled else 42)
    # No candidate window can contain more ink than the entire search area.
    # Reject sparse frames before building either integral image.
    expected = max(1, count*scale*scale)
    minimum = expected * .48
    if cv2.countNonZero(mask) < minimum:
        return
    gray = cv2.cvtColor(roi, cv2.COLOR_RGB2GRAY) if roi.ndim == 3 else roi
    mask[gray <= cut if cut > 0 else gray >= -cut] = 0
    if cv2.countNonZero(mask) < minimum:
        return
    shape = (len(gray)-h+1, gray.shape[1]-w+1)
    table = cv2.integral(mask // 255)
    inside = _counts(table, shape, (l,t,r,b))
    valid = (inside >= minimum) & (inside <= expected*1.60)
    if not valid.any():
        return
    paper = _counts(cv2.integral(near(bg, 60 if disabled or floating else 29)//255), shape, (0,0,w,h))
    valid &= paper >= w*h*(.24 if floating or disabled else .37)
    if not valid.any():
        return
    if key in ('daily/bag/tasks', 'daily/bag/items', 'daily/bag/all'):
        from module.jiangnan.recognition.controls import selected_tab
        if not selected_tab(gray, w, h):
            return
    # Maximize ink within the text line, penalizing strokes in the margins.
    total = _counts(table, shape, (0,0,w,h))
    score = (inside - 1.5*(total-inside) + .12*paper).astype(np.float32)
    score[~valid] = -1e6
    for _ in range(limit):
        _, best, _, (left,top) = cv2.minMaxLoc(score)
        if best < expected*.33:
            return
        score[max(0,top-h):top+h,max(0,left-w):left+w] = -1e6
        patch = roi[top:top+h,left:left+w]
        if key == 'daily/logout/logout' and top+h >= len(gray)-8:
            rows = np.flatnonzero(near(bg, 29)[top:top+h,left:left+w].sum(1) > 255*w*.4)
            if len(rows) and rows[-1]-rows[0] < h-4:
                top += int(rows[0])
                yield (x+left,y+top,x+left+w,y+top+int(rows[-1]-rows[0]+1)), patch
                continue
        yield (x+left,y+top,x+left+w,y+top+h), patch


def locate_many(image, requests, scale=1, permit_disabled=False):
    """Return a unique rectangle or None per (label key, search area)."""
    requests = list(requests)
    scale = float(scale)
    if not isinstance(image, np.ndarray) or image.ndim not in (2, 3):
        return [None] * len(requests)
    pending, crops = [], []
    found = [set() for _ in requests]
    for i, (key, area) in enumerate(requests):
        for box, patch in _boxes(image, key, area, scale, permit_disabled):
            start = len(crops)
            if key in VERTICAL:
                offset = round(VERTICAL[key][-1] * scale)
                crops.append(horizontal_line(patch[offset:], len(LABELS[key][0])))
            elif key.endswith('/stock_title'):
                # Read the heading together with the variable capacity suffix.
                crops.append(image[box[1]:box[3],area[0]:area[2]])
            elif key in ('controls/grand_canal_page_check', 'controls/grand_canal_exit_button'):
                crops.append(patch[round(.55*len(patch)):])
            elif key == 'controls/grand_canal_move_dialog_check':
                crops.append(patch[:, round(34*scale):])
            elif key == 'controls/grand_canal_working_check':
                crops.append(patch[:len(patch)//2])
            elif key == 'controls/production_resident_detail_check':
                crops.append(horizontal_line(patch[:, :patch.shape[1]//4], 2))
            elif key in ('controls/grand_canal_sinan_claim', 'controls/grand_canal_sinan_claim_done',
                         'controls/network_timeout_check', 'controls/grand_canal_current_location_check',
                         'controls/grand_canal_sinan_overflow_check') or (
                            not key.startswith('controls/') and LABELS[key][2] >= 79):
                mid = len(patch)//2
                crops.extend((patch[:mid],patch[mid:]))
            elif 'keeper_notice' in key:
                crops.append(patch[:, :round(75*scale)])
            else:
                crops.append(patch)
            pending.append((i, key, box, start, len(crops)))
    if not pending:
        return [None] * len(requests)
    words = read_lines(crops)
    for i, key, box, start, end in pending:
        expected = normalize(LABELS[key][0])
        value = ''.join(word for word, _ in words[start:end])
        if key == 'controls/grand_canal_move_dialog_check':
            # Voyage costs vary by destination. A bare 出发 is insufficient.
            if re.fullmatch(r'[-−][1-9][0-9]*' + expected, value):
                found[i].add(box)
            continue
        if key.endswith('/stock_title'):
            value = re.sub(r'[(][0-9/]*[)]?$', '', value)
        if value == expected or (key == 'daily/login/update_notice' and
                                 re.fullmatch(expected+r'[0-9]*', value)):
            found[i].add(box)
    return [next(iter(boxes)) if len(boxes) == 1 else None for boxes in found]


_capture = threading.local()


def begin_capture(image):
    """A new screenshot invalidates even identical pixels in a reused buffer."""
    _capture.image = weakref.ref(image) if isinstance(image, np.ndarray) else None
    _capture.labels = {}


def locate(image, key, area, scale=1, permit_disabled=False):
    # Share only small, fixed controls on this thread's live screenshot.
    # Never memoize button offsets, click decisions or independent OCR reads.
    current = getattr(_capture, 'image', None)
    if current is not None and current() is image and image is not None:
        x, y, r, b = area
        if (0 <= x < r <= image.shape[1] and 0 <= y < b <= image.shape[0]
                and (r-x)*(b-y) <= 24000):
            cache = _capture.labels
            token = key, tuple(area), scale, permit_disabled
            roi = image[int(y):int(b), int(x):int(r)]
            previous = cache.get(token)
            if previous is not None and np.array_equal(roi, previous[0]):
                return previous[1]
            box = locate_many(image, [(key, area)], scale, permit_disabled)[0]
            if len(cache) < 64 or previous is not None:
                cache[token] = roi.copy(), box
            return box
    return locate_many(image, [(key, area)], scale, permit_disabled)[0]


def foundation_options(image):
    """Separate five/six-column centers so the bridge tile cannot win NMS."""
    boxes = locate_many(image, [
        ('core/building/foundation_' + mode, area)
        for mode in ('selected', 'unselected')
        for area in ((291, 255, 350, 390), (327, 255, 386, 390))
    ])
    hits = [(i // 2, box) for i, box in enumerate(boxes) if box is not None]
    if len(hits) != 1:
        return None, None
    mode, box = hits[0]
    return (None, box) if mode else (box, None)


def canal_card_title(image, area):
    """Read only the heading, excluding the countdown and cargo drawing."""
    left, top, right, bottom = area
    if image is None or image.shape[:2] != (720, 1280):
        return ''
    patch = image[top:bottom, left:right]
    if not patch.size:
        return ''
    return read_lines([patch], {'运输货物', '完成大单子', '大单子运输', '转运货物', '装载货物'})[0][0]


def transport_slots(image, areas):
    """Find each ship's status within its own column, including partially scrolled rows."""
    requests = []
    for left, top, right, bottom in areas:
        center_x = (left + right) // 2
        region = (center_x-36, top-25, center_x+36, bottom+25)
        for key in ('idle', 'arrived'):
            requests.append(('logistics/allocation/' + key, region))
    boxes = locate_many(image, requests)
    result = []
    for idle, arrived in zip(boxes[::2], boxes[1::2]):
        if bool(idle) == bool(arrived):
            result.append((None, None))
        else:
            result.append(('idle', idle) if idle else ('arrived', arrived))
    return result


def center(box):
    if box:
        return (box[0]+box[2])//2, (box[1]+box[3])//2


def horizontal_line(strip, count):
    """Reassemble upright, equally spaced vertical characters in reading order."""
    return np.hstack([cv2.resize(cell, (48, 48)) for cell in np.array_split(strip, count)])
