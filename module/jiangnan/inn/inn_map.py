"""Inn panorama coordinates and screenshot registration (no device input)."""
from datetime import datetime
from functools import lru_cache
import hashlib
import json
import math
from pathlib import Path

import cv2
import numpy as np

from module.jiangnan.asset_paths import INN_MAP_DIR, INN_MAP_STATE_DIR
from module.jiangnan.storage.state_store import write_json


STATE_DIR = INN_MAP_STATE_DIR
STATIC_ANCHORS = INN_MAP_DIR / 'static_anchors.json'


def map_instance_id(config_name):
    return hashlib.sha256(str(config_name).encode('utf-8')).hexdigest()[:16]


def map_state_path(config_name):
    return STATE_DIR / ('state-' + map_instance_id(config_name) + '.json')


def _detector():
    return cv2.SIFT_create(contrastThreshold=.012)


def _static_anchor_mask(image, annotations=STATIC_ANCHORS):
    data = json.loads(Path(annotations).read_text(encoding='utf-8'))
    height, width = image.shape[:2]
    if data['map_size'] != [width, height]:
        raise ValueError('Inn landmark dimensions do not match')
    mask = np.zeros((height, width), dtype=np.uint8)
    for _, x, y, w, h, _ in data['landmarks']:
        mask[y:y+h, x:x+w] = 255
    sx, sy = np.float32(data['map_size']) / data['annotation_size']
    for x, y, right, bottom in data['exclude_rectangles']:
        mask[int(y*sy):math.ceil(bottom*sy), int(x*sx):math.ceil(right*sx)] = 0
    return mask


def _architecture_features(gray, mask):
    # SIFT reads beyond each keypoint. Neutralize excluded pixels first.
    clean = np.where(mask, gray, np.uint8(184))
    return _detector().detectAndCompute(clean, mask)


@lru_cache(maxsize=2)
def _atlas_features(anchor_path, modified_ns):
    """Use only native RGBA landmarks. No camera capture contributes pixels."""
    from module.jiangnan.recognition.icon_library import sprite
    data = json.loads(Path(anchor_path).read_text(encoding='utf8'))
    width, height = data['map_size']
    gray = np.full((height, width), 184, np.uint8)
    visible = np.zeros_like(gray)
    for name, x, y, w, h, mirror in data['landmarks']:
        rgba = sprite('inn', name)
        if mirror:
            rgba = cv2.flip(rgba, 1)
        alpha = rgba[:, :, 3].astype(np.float32) / 255
        ink = cv2.cvtColor(rgba, cv2.COLOR_RGBA2GRAY) * alpha
        layer = cv2.resize(ink, (w, h), interpolation=cv2.INTER_AREA)
        opacity = cv2.resize(alpha, (w, h), interpolation=cv2.INTER_AREA)
        patch = gray[y:y+h, x:x+w]
        patch[:] = patch * (1 - opacity) + layer
        visible[y:y+h, x:x+w] |= np.uint8(opacity > .4) * 255
    visible &= _static_anchor_mask(gray, anchor_path)
    keys, desc = _architecture_features(gray, visible)
    return gray.shape, np.float32([key.pt for key in keys]), desc


def _match_architecture(keys, desc, atlas_points, atlas_desc):
    if desc is None or atlas_desc is None or len(desc) < 20:
        return None
    # Query in this direction because several doors use the same game texture.
    matcher = cv2.FlannBasedMatcher(dict(algorithm=1, trees=3), dict(checks=24))
    pairs = matcher.knnMatch(atlas_desc, desc, k=2)
    good = [a for a, b in pairs if a.distance < .78 * b.distance]
    if len(good) < 18:
        return None
    source = np.float32([keys[m.trainIdx].pt for m in good])
    target = atlas_points[[m.queryIdx for m in good]]
    coarse, valid = cv2.estimateAffinePartial2D(
        source, target, method=cv2.RANSAC, ransacReprojThreshold=3,
        maxIters=3000, confidence=.995)
    if coarse is None or valid is None or int(valid.sum()) < 18:
        return None
    # Drop off-screen copies and require unique screen features for the final fit.
    projected = cv2.transform(target[None], cv2.invertAffineTransform(coarse))[0]
    visible = ((projected >= 0) & (projected < (1280, 720))).all(axis=1)
    errors = np.linalg.norm(projected - source, axis=1)
    unique = {}
    for index in np.argsort(errors):
        if visible[index]:
            unique.setdefault(good[index].trainIdx, index)
    if len(unique) < 18:
        return None
    indices = list(unique.values())
    source, target = source[indices], target[indices]
    matrix, valid = cv2.estimateAffinePartial2D(
        source, target, method=cv2.RANSAC, ransacReprojThreshold=3,
        maxIters=3000, confidence=.995, refineIters=10)
    if matrix is None or valid is None:
        return None
    return matrix, source, target, valid.ravel().astype(bool)


def locate_inn_view(image, anchors=STATIC_ANCHORS):
    """Return a verified screenshot -> panorama affine transform, or None.

    The game's camera pans and zooms without rotating. Reject weak/repeated
    floor matches, excessive rotation and transforms outside the known atlas.
    Every reference descriptor uses only whitelisted permanent architecture;
    people, bubbles and movable furnishings never contribute reference features.
    Input uses RGB pixels, like JiangnanDevice.image.
    """
    if image is None or image.ndim != 3 or image.shape[:2] != (720, 1280):
        return None
    anchor_path = Path(anchors)
    (map_h, map_w), atlas_points, atlas_desc = _atlas_features(
        str(anchor_path), anchor_path.stat().st_mtime_ns)
    gray = cv2.cvtColor(image, cv2.COLOR_RGB2GRAY)
    mask = np.full(gray.shape, 255, dtype=np.uint8)
    # Mask controls, leaving architecture below the currency display and
    # along the left wall visible. Otherwise a repeated door can dominate
    # the match when the camera is centered over the dining tables.
    for x1, y1, x2, y2 in ((0, 0, 90, 220), (0, 510, 140, 720),
                           (1060, 0, 1280, 145), (900, 570, 1280, 720)):
        mask[y1:y2, x1:x2] = 0
    keys, desc = _detector().detectAndCompute(gray, mask)
    refined = _match_architecture(keys, desc, atlas_points, atlas_desc)
    if refined is None:
        return None
    matrix, source, target, inliers = refined
    count = int(inliers.sum())
    ratio = count / len(source)
    if count < 18 or ratio < 0.45:
        return None
    spread = np.ptp(source[inliers], axis=0)
    if spread[0] < 220 or spread[1] < 130:
        return None
    scale = float(math.hypot(matrix[0, 0], matrix[1, 0]))
    rotation = math.degrees(math.atan2(matrix[1, 0], matrix[0, 0]))
    if not 0.5 <= scale <= 2.0 or abs(rotation) > 3.0:
        return None
    projected = cv2.transform(source[inliers].reshape(1, -1, 2), matrix)[0]
    residual = float(np.median(np.linalg.norm(projected - target[inliers], axis=1)))
    if residual > 2.5:
        return None
    corners = np.float32([[[0, 0], [1280, 0], [1280, 720], [0, 720]]])
    viewport = cv2.transform(corners, matrix)[0]
    center = cv2.transform(np.float32([[[640, 360]]]), matrix)[0, 0]
    if not (0 <= center[0] < map_w and 0 <= center[1] < map_h):
        return None
    # Most of the viewport must intersect the known panorama bounds.
    left, top = viewport.min(axis=0)
    right, bottom = viewport.max(axis=0)
    overlap = max(0, min(map_w, right)-max(0, left)) * max(0, min(map_h, bottom)-max(0, top))
    if overlap / max(1, (right-left)*(bottom-top)) < 0.65:
        return None
    return {
        'matrix': matrix.tolist(), 'center': center.tolist(),
        'viewport': viewport.tolist(), 'map_size': [map_w, map_h],
        'screen_size': [1280, 720], 'inliers': count,
        'inlier_ratio': round(ratio, 3), 'error_px': round(residual, 3),
        'scale': scale,
    }


def screen_to_map(location, point):
    matrix = np.asarray(location['matrix'], dtype=np.float64)
    return tuple(np.dot(matrix[:, :2], point) + matrix[:, 2])


def map_to_screen(location, point):
    matrix = np.asarray(location['matrix'], dtype=np.float64)
    return tuple(np.dot(cv2.invertAffineTransform(matrix), [point[0], point[1], 1]))


def save_map_observation(config_name, location, reason=''):
    """Atomically replace state; a failed read must never preserve old coordinates."""
    path = map_state_path(config_name)
    payload = {'observed_at': datetime.now().astimezone().isoformat(timespec='seconds'),
               'matched': location is not None, 'location': location, 'reason': reason}
    write_json(path, payload, indent=None)
