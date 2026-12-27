import os
from collections import OrderedDict

import cv2
import numpy as np

from module.logger import logger


_TEMPLATE_FEATURE_CACHE = OrderedDict()
_TEMPLATE_FEATURE_CACHE_LIMIT = 128
_MAP_GPU_MIN_PIXELS = 350000
_map_gpu_failed = False


def _gray(image):
    """Return a contiguous uint8 gray image for Jiangnan template matching."""
    if image is None:
        return None
    if image.ndim == 2:
        gray = image
    elif image.shape[2] == 4:
        gray = cv2.cvtColor(image, cv2.COLOR_RGBA2GRAY)
    else:
        gray = cv2.cvtColor(image, cv2.COLOR_RGB2GRAY)
    return np.ascontiguousarray(gray, dtype=np.uint8)


def _template_features(template):
    """Cache gray/Canny features for immutable template arrays."""
    if template is None:
        return None, None
    key = (id(template), tuple(template.shape), str(template.dtype))
    cached = _TEMPLATE_FEATURE_CACHE.get(key)
    if cached is not None and cached[0] is template:
        _TEMPLATE_FEATURE_CACHE.move_to_end(key)
        return cached[1], cached[2]

    gray = _gray(template)
    edge = cv2.Canny(gray, 40, 120) if gray is not None else None
    _TEMPLATE_FEATURE_CACHE[key] = (template, gray, edge)
    _TEMPLATE_FEATURE_CACHE.move_to_end(key)
    while len(_TEMPLATE_FEATURE_CACHE) > _TEMPLATE_FEATURE_CACHE_LIMIT:
        _TEMPLATE_FEATURE_CACHE.popitem(last=False)
    return gray, edge


def _use_map_gpu(search, count):
    # The Windows Intel OpenCL driver can terminate the process before
    # OpenCV raises a Python exception. Use CPU by default on Windows.
    device = os.environ.get('JIANGNAN_MAP_DEVICE', 'cpu' if os.name == 'nt' else 'auto')
    if (_map_gpu_failed or count < 2 or search.shape[0] * search.shape[1] < _MAP_GPU_MIN_PIXELS
            or device == 'cpu'):
        return False
    try:
        return bool(cv2.ocl.useOpenCL() and
                    cv2.ocl.Device_getDefault().type() & cv2.ocl.Device_TYPE_GPU)
    except (AttributeError, cv2.error) as exc:
        _disable_map_gpu(exc)
        return False


def _disable_map_gpu(error):
    global _map_gpu_failed
    _map_gpu_failed = True
    logger.warning(f'Map OpenCL scan failed; retry with CPU: {error}')


def map_template_peaks(search, templates):
    """Match terrain patches against a shared map and return ordered score/location pairs."""
    templates = tuple(templates)

    def peaks(image, references):
        return [cv2.minMaxLoc(cv2.matchTemplate(image, reference, cv2.TM_CCOEFF_NORMED))[1::2]
                for reference in references]

    if _use_map_gpu(search, len(templates)):
        try:
            return peaks(cv2.UMat(search), (cv2.UMat(template) for template in templates))
        except cv2.error as exc:
            _disable_map_gpu(exc)
    return peaks(search, templates)


def stable_feature_maps(search, templates, gray_weight=0.35, *, components=True, download=True):
    """Yield tone/edge matching maps for templates sharing the same search region."""
    templates = tuple(templates)
    if not templates:
        return
    search_gray = _gray(search)
    if search_gray is None:
        raise ValueError('search and template images are required')
    use_gpu = _use_map_gpu(search_gray, len(templates))
    gpu_gray = None
    search_edge = None
    weight = min(1.0, max(0.0, float(gray_weight)))

    for template in templates:
        template_gray, template_edge = _template_features(template)
        if template_gray is None:
            raise ValueError('search and template images are required')
        if (search_gray.shape[0] < template_gray.shape[0]
                or search_gray.shape[1] < template_gray.shape[1]):
            raise ValueError('template is larger than search image')
        if use_gpu:
            try:
                if gpu_gray is None:
                    gpu_gray = cv2.UMat(search_gray)
                    gpu_edge = cv2.Canny(gpu_gray, 40, 120)
                gray_map = cv2.matchTemplate(gpu_gray, cv2.UMat(template_gray), cv2.TM_CCOEFF_NORMED)
                edge_map = cv2.matchTemplate(gpu_edge, cv2.UMat(template_edge), cv2.TM_CCOEFF_NORMED)
                mixed = cv2.addWeighted(gray_map, weight, edge_map, 1.0 - weight, 0)
                if components:
                    result = (mixed, gray_map, edge_map)
                    if download:
                        result = tuple(item.get() for item in result)
                else:
                    result = mixed.get() if download else mixed
            except cv2.error as exc:
                _disable_map_gpu(exc)
                use_gpu = False
            else:
                yield result
                continue
        if search_edge is None:
            search_edge = cv2.Canny(search_gray, 40, 120)
        gray_map = cv2.matchTemplate(search_gray, template_gray, cv2.TM_CCOEFF_NORMED)
        edge_map = cv2.matchTemplate(search_edge, template_edge, cv2.TM_CCOEFF_NORMED)
        mixed = gray_map * weight + edge_map * (1.0 - weight)
        yield (mixed, gray_map, edge_map) if components else mixed


def stable_feature_map(search, template, gray_weight=0.35):
    """Build a tint-resistant score map using both tone and edge correlations."""
    return next(stable_feature_maps(search, (template,), gray_weight))


def template_peak(scores, area=None):
    """Read the peak of a CPU or OpenCL score map without downloading the map."""
    x, y = 0, 0
    if area is not None:
        x, y, right, bottom = area
        if right <= x or bottom <= y:
            return -1.0, (x, y)
        if isinstance(scores, np.ndarray):
            scores = scores[y:bottom, x:right]
        else:
            scores = cv2.UMat(scores, (x, y, right - x, bottom - y))
    _, score, _, (left, top) = cv2.minMaxLoc(scores)
    return score, (x + left, y + top)


def stable_feature_match(search, template, gray_weight=0.35):
    """Return best stable, gray and edge scores plus the best location."""
    stable_map, gray_map, edge_map = stable_feature_map(
        search, template, gray_weight=gray_weight
    )
    _, score, _, location = cv2.minMaxLoc(stable_map)
    x, y = location
    return (
        float(score),
        location,
        float(gray_map[y, x]),
        float(edge_map[y, x]),
    )
