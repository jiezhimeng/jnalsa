"""Resolve bag artwork against named, section-specific transparent sprites."""
import csv
from functools import lru_cache
from itertools import product

import cv2
import numpy as np

from module.jiangnan.recognition.icon_library import ROOT, sprite


def _descriptor(image):
    data = cv2.resize(image, (18, 18), interpolation=cv2.INTER_AREA).astype(np.float32)
    data -= data.mean(axis=(0, 1))
    return data.ravel() / max(1., np.linalg.norm(data))


@lru_cache(maxsize=2)
def _bank(section):
    names = {}
    with (ROOT / 'bag_names.csv').open(encoding='utf-8-sig') as stream:
        for row in csv.DictReader(stream):
            if row['section'] == section:
                names.setdefault((row['group'], row['name']), []).append(row['label'])
    vectors = []
    for key in names:
        rgba = sprite(*key)
        a = rgba[:, :, 3:].astype(np.float32) / 255
        vectors.append(_descriptor(np.uint8(rgba[:, :, :3]*a + 218*(1-a))))
    return tuple(names), tuple(names.values()), np.stack(vectors)


def bag_identities(tiles, labels, section):
    """Names disambiguate shared artwork. Never approve a title alone."""
    keys, aliases, matrix = _bank(section)
    # Align by the card separator. Small scroll shifts affect narrow strokes.
    scores = np.full((len(tiles), len(keys)), -1., np.float32)
    for x, y in product((55, 56, 57), range(88, 93)):
        samples = np.stack([_descriptor(t[y-48:y+48, x-48:x+48]) for t in tiles])
        np.maximum(scores, cv2.gemm(samples, matrix, 1, None, 0, flags=cv2.GEMM_2_T), out=scores)
    for row, (text, confidence) in zip(scores, labels):
        text = text.strip()
        # Keep the original inventory key when OCR simplifies this title.
        # The artwork check below is still required.
        if section == 'tasks' and text == '三黄膏':
            text = '三黃膏'
        first, second = np.argsort(row)[-2:][::-1]
        # Similar book covers and identical quest notes require a title match.
        close = [i for i in np.flatnonzero(row >= max(.80, row[first]-.035))
                 if text in aliases[i]]
        if len(close) == 1:
            index = close[0]
            uncertain = confidence < .85 and (len(aliases[index]) > 1 or row[first]-row[second] < .035)
            yield text, bool(uncertain), keys[index]
        elif (row[first] >= .93 and row[first]-row[second] >= .08
              and len(aliases[first]) == 1 and (not text or confidence < .85)):
            yield aliases[first][0], False, keys[first]
        else:
            yield text or '未识别', True, None
