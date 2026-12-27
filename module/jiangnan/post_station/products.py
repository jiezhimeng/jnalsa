"""Identify potential drops from the in-game confirmation bubble."""
import csv
from functools import lru_cache

import cv2
import numpy as np

from module.jiangnan.recognition.icon_library import ROOT, sprite


@lru_cache(maxsize=1)
def item_icons():
    with (ROOT / 'bag_names.csv').open(encoding='utf-8-sig') as stream:
        names = {r['label']: (r['group'], r['name']) for r in csv.DictReader(stream)
                 if r['section'] == 'tasks'}
    names.update({'柿子': ('station', 'icon_QBWWZ2022_4'), '海胆': ('station', 'icon_801haidan'),
                  '一篮蔬菜': ('station', 'it8')})
    return names


@lru_cache(maxsize=128)
def drop_templates(resource):
    key = item_icons().get(resource)
    if not key:
        return ()
    im = sprite(*key)
    alpha = im[:, :, 3:] / 255
    paper = (im[:, :, :3] * alpha + [214, 201, 175] * (1-alpha)).astype(np.uint8)
    return tuple(cv2.resize(paper, (w, w), interpolation=cv2.INTER_AREA)
                 for w in (26, 28, 30))


def product_strip(image, box):
    if not box or box[2] - box[0] < 150:
        return None
    x, y = (box[0]+box[2])//2, (box[1]+box[3])//2
    return image[y+7:y+46, x-66:x+66]


def drop_match(strip, resource):
    if strip is None or strip.shape != (39, 132, 3):
        return 0., 0
    best = (0., 0)
    for ref in drop_templates(resource):
        _, score, _, (x, y) = cv2.minMaxLoc(cv2.matchTemplate(strip, ref, cv2.TM_CCOEFF_NORMED))
        w = len(ref)
        if score > best[0] and np.mean(cv2.absdiff(strip[y:y+w, x:x+w], ref)) < 20:
            best = score, x+w//2
    return best


def drop_score(strip, resource):
    """Reject a lookalike when a different product wins at the same slot."""
    from module.jiangnan.post_station.resource_targets import TARGETS
    score, x = drop_match(strip, resource)
    if score < .64:
        return 0.
    for other in TARGETS:
        if other == resource:
            continue
        rival, position = drop_match(strip, other)
        if rival >= score - .025 and abs(position - x) <= 17:
            return 0.
    return score
