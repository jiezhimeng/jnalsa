"""Cache small, pixel-identical template searches, never click state."""
from functools import lru_cache

import cv2
import numpy as np


def _peak(template, region):
    result = cv2.matchTemplate(template, region, cv2.TM_CCOEFF_NORMED)
    _, score, _, point = cv2.minMaxLoc(result)
    return score, point


@lru_cache(maxsize=64)
def _cached_peak(t_shape, t_bytes, r_shape, r_bytes):
    return _peak(np.frombuffer(t_bytes, np.uint8).reshape(t_shape),
                 np.frombuffer(r_bytes, np.uint8).reshape(r_shape))


def template_peak(template, region):
    # Bound retained pixel data to 16 MiB. Screenshots may reuse a buffer.
    if (template.dtype != np.uint8 or region.dtype != np.uint8
            or template.nbytes + region.nbytes > 256 * 1024):
        return _peak(template, region)
    return _cached_peak(template.shape, np.ascontiguousarray(template).tobytes(),
                        region.shape, np.ascontiguousarray(region).tobytes())
