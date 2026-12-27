"""Match the native inventory frame, then compare artwork above its quantity."""
import cv2
import numpy as np

from module.jiangnan.recognition.icon_library import ui_icon


def snapshot_neighbors(image, anchors, selected, target):
    """Bind up to two calibrated neighbors to the exact pre-click tile pixels."""
    result = {}
    for name, (x, y) in anchors.items():
        if name == selected or (x, y) == target:
            continue
        tile = image[y-34:y+43, x-40:x+48]
        if tile.shape[:2] == (77, 88):
            result[name] = (x, y, tile.copy())
            if len(result) == 2:
                break
    return result


def read_with_neighbors(image, area, neighbors, full):
    """Piggyback on the two selected-number batches, with no new OCR request."""
    from module.jiangnan.recognition import text
    from module.base.utils import crop
    names, strips = [], [crop(image, area)]
    for name, (x, y, before) in neighbors.items():
        if np.array_equal(image[y-34:y+43, x-40:x+48], before):
            names.append(name)
            # Even four digits extend left of the icon center. Two
            # different full-width views avoid agreeing on a clipped suffix.
            strips.append(image[y+20:y+42, x-31:x+48] if full else
                          image[y+18:y+40, x-25:x+48])
    primary, *others = text.read_raw(strips, '0123456789')
    return primary, {name: int(raw) for name, raw in zip(names, others)
                     if isinstance(raw, str) and raw.isascii() and raw.isdecimal() and 3 <= len(raw) <= 5 and raw[0] != '0'}


def frame_errors(image, x, y):
    # The upper edge may be clipped by the scroll view. Both sides and
    # bottom must be present. Do not include the quantity or the alert badge.
    patch = image[y-34:y+48, x-49:x+49]
    if patch.shape[:2] != (82, 98):
        return (float('inf'),)*2
    def sides(a):
        return np.concatenate((a[:, :6].reshape(-1,3), a[:, -6:].reshape(-1,3),
                               a[-6:, 6:-6].reshape(-1,3)))
    return tuple(cv2.norm(sides(patch), sides(ui_icon(k)[14:]), cv2.NORM_L1)/side_size
                 for k in ('cargo_local', 'cargo_regular'))


side_size = (82*12+86*6)*3


def grid(image, columns):
    results = []
    for x in columns:
        for key in ('cargo_local', 'cargo_regular'):
            # Only search for the bottom rail inside the scroll viewport.
            ref = ui_icon(key)[-7:, 8:-8]
            band = image[162:463, x-46:x+46]
            if band.shape[0] < 7 or band.shape[1] < 82:
                continue
            scores = cv2.matchTemplate(band, ref, cv2.TM_SQDIFF) / ref.size
            for _ in range(5):
                v, _, (_, t), _ = cv2.minMaxLoc(scores)
                if v > 42**2:
                    break
                scores[max(0,t-40):t+41] = 1e6
                y = 162+t-41
                if y < 125 or y > 416:
                    continue
                error, cx, cy = min((min(frame_errors(image, i, j)), i, j)
                                    for i in range(x-3, x+3) for j in range(y-2, y+3))
                if error < 25:
                    results.append((error, cx, cy))
    found = []
    for _, x, y in sorted(results):
        if not any(abs(x-a) < 10 and abs(y-b) < 45 for a,b in found):
            found.append((x,y))
    aligned = []
    for x, y in found:
        row = [b for _, b in found if abs(b-y) < 28]
        cy = int(round(float(np.median(row))))
        if min(frame_errors(image, x, cy)) < 24:
            aligned.append((x, cy))
    return sorted(aligned, key=lambda xy: (xy[1], xy[0]))


def variants(template):
    return tuple(cv2.resize(template, (w,w), interpolation=cv2.INTER_AREA)[9:-19, 10:-10]
                 for w in (80, 78, 82))


def similarity(patch, patterns):
    if patch is None or patch.shape[:2] not in ((66, 76), (82, 76)):
        return 0.
    return max(float(cv2.minMaxLoc(cv2.matchTemplate(patch, t, cv2.TM_CCOEFF_NORMED))[1])
                for t in patterns)
