"""Bag cards use five fixed columns, with a scrollable 230 px row pitch."""
import base64
import re

import cv2


QUANTITY = re.compile(r'[0-9]+(?:/[1-9][0-9]*)?')


def quantities(strips):
    from module.jiangnan.recognition import text
    rows = text.read_scored(strips)
    enlarged = [cv2.resize(strip, None, fx=3, fy=3) for strip in strips]
    verified = text.read_consensus(enlarged, cand_alphabet='0123456789/')
    if len(rows) != len(strips) or len(verified) != len(strips):
        raise ValueError('Incomplete bag quantity batch')
    values, disputed = [], []
    for i, ((raw, score), check) in enumerate(zip(rows, verified)):
        value = raw.strip()
        if not score >= .90 or not QUANTITY.fullmatch(value) or check.strip() != value:
            disputed.append(i)
        values.append(value)
    if disputed:
        # Reuse only disputed strips. Never resolve a conflict by guessing
        # between two different numbers, or dropping the unreadable card.
        padded = [cv2.copyMakeBorder(strips[i], 5, 5, 10, 10, cv2.BORDER_REPLICATE)
                  for i in disputed]
        retry = text.read_scored(padded)
        if len(retry) != len(disputed):
            raise ValueError('Incomplete bag quantity retry')
        for i, (raw, score) in zip(disputed, retry):
            value = raw.strip()
            if (not score >= .95 or not QUANTITY.fullmatch(value)
                    or verified[i].strip() != value
                    or (rows[i][1] >= .90 and values[i] != value)):
                raise ValueError('Bag quantity unconfirmed at card %d' % (i + 1))
            values[i] = value
    return values


def quantity(strip):
    return quantities([strip])[0]


def cards(image):
    """Require both native rules around every icon and a contiguous last row."""
    from module.jiangnan.recognition.layout import rails
    gray = cv2.cvtColor(image, cv2.COLOR_RGB2GRAY)
    columns = range(69, 745, 150)

    def positions(y):
        if y < 13 or y + 14 > len(gray):
            return [None] * 5
        result = []
        for x in columns:
            peaks = rails(gray[y-13:y+14, x-48:x+48], .48)
            result.append(y-13+int(peaks[0]) if len(peaks) == 1 else None)
        return result

    expected = 158
    ended = False
    while expected - 101 < len(gray):
        top = positions(expected - 101)
        bottom = positions(expected)
        for x, upper, y in zip(columns, top, bottom):
            if upper is None and y is None:
                ended = True
                continue
            if ended or upper is None or y is None or abs(y-upper-101) > 5 or y+32 > len(gray):
                raise ValueError('Incomplete bag card at %d,%d' % (x, expected))
            title = gray[y-139:y-104, x-54:x+54]
            strip = gray[y+4:y+31, x-50:x+50]
            yield title, strip, image[y-141:y+33, x-56:x+56]
        if bottom[0] is not None:
            expected = bottom[0]
        expected += 230
    if len(gray) != 546 and abs(len(gray) - (expected-230) - 62) > 18:
        raise ValueError('Partial final row, bag may still scroll')


def recognize(image, section):
    from module.jiangnan.recognition.bag_icons import bag_identities
    from module.jiangnan.recognition import text
    cells = list(cards(image))
    if not cells:
        raise ValueError('Empty bag capture')
    values = quantities([c[1] for c in cells])
    names = text.read_scored([c[0] for c in cells])
    rows = []
    if len(names) != len(cells):
        raise ValueError('Incomplete bag OCR response')
    identities = list(bag_identities([cell[2] for cell in cells], names, section))
    if len(identities) != len(cells):
        raise ValueError('Incomplete bag identity batch')
    for (name, uncertain, icon), value, (_, _, tile) in zip(identities, values, cells):
        ok, jpg = cv2.imencode('.jpg', cv2.cvtColor(tile, cv2.COLOR_RGB2BGR),
                              [cv2.IMWRITE_JPEG_QUALITY, 85])
        if not ok:
            raise ValueError('Bag card encoding failed')
        count, _, limit = value.partition('/')
        rows.append(dict(name=name, uncertain=uncertain, icon='/'.join(icon) if icon else None,
                         count=int(count), limit=int(limit) if limit else None,
                         card=base64.b64encode(jpg).decode('ascii')))
    return rows
