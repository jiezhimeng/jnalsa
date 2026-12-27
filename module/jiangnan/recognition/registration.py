"""Short-lived camera/list registration. No object labels or stored templates."""
import cv2
import numpy as np


def stationary(before, after, tolerance=2.0):
    """Require spatially distributed, unambiguous correspondences near zero displacement."""
    if not isinstance(before, np.ndarray) or not isinstance(after, np.ndarray):
        return False
    if before.shape != after.shape or min(before.shape[:2]) < 64:
        return False
    detector = cv2.ORB_create(nfeatures=600, edgeThreshold=15, nlevels=4, fastThreshold=12)

    def features(frame):
        gray = cv2.cvtColor(frame, cv2.COLOR_RGB2GRAY) if frame.ndim == 3 else frame
        return detector.detectAndCompute(gray, None)

    first, a = features(before)
    second, b = features(after)
    if min(len(first), len(second)) < 12:
        return False
    pairs = cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(a, b, k=2)
    matches = [m for m, other in pairs if m.distance < .75 * other.distance]
    if len(matches) < max(12, .18 * min(len(first), len(second))):
        return False
    src = np.float32([first[m.queryIdx].pt for m in matches])
    dst = np.float32([second[m.trainIdx].pt for m in matches])
    fixed = np.linalg.norm(dst - src, axis=1) <= tolerance
    if fixed.sum() < 12 or fixed.mean() < .75:
        return False
    # A fixed sidebar or a single floating notification cannot prove stability.
    width, height = np.ptp(src[fixed], axis=0)
    return bool(width >= before.shape[1] * .35 and height >= before.shape[0] * .30)


def vertical_shift(before, after, top, bottom, columns, *, min_shift=None, max_shift=None):
    """Locate a list strip, restricting the search before running correlation.

    The row at 'top' in the old frame moves to top - shift. Match only the
    requested columns, omitting repetitive separators, sidebars and progress bars.
    """
    if before.shape != after.shape or not 0 <= top < bottom <= len(before):
        return None, 0.0
    first = 0 if max_shift is None else max(0, top - int(max_shift))
    last = len(after) if min_shift is None else min(len(after), bottom - int(min_shift))
    if last - first < bottom - top:
        return None, 0.0

    def strip(frame):
        parts = [frame[:, left:right] for left, right in columns]
        return parts[0] if len(parts) == 1 else np.hstack(parts)

    template = strip(before[top:bottom])
    if not template.size:
        return None, 0.0
    search = strip(after[first:last])
    template = cv2.cvtColor(template, cv2.COLOR_RGB2GRAY)
    search = cv2.cvtColor(search, cv2.COLOR_RGB2GRAY)
    scores = cv2.matchTemplate(search, template, cv2.TM_CCOEFF_NORMED)
    _, score, _, (_, y) = cv2.minMaxLoc(scores)
    return top - first - y, score


def same_label(before, after):
    """Verify the same unshifted text despite faint background animation."""
    if before.shape != after.shape or not before.size:
        return False
    # Reject flat templates where normalized correlation is undefined.
    if not np.ptp(before, axis=(0, 1)).any() or not np.ptp(after, axis=(0, 1)).any():
        return False
    return cv2.matchTemplate(after, before, cv2.TM_CCOEFF_NORMED)[0, 0] >= .985
