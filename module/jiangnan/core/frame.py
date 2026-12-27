"""Reuse pure image recognition only for the current device capture."""
import time


def capture_if_needed(device):
    """Only for adjacent passive reads. Confirmations always call screenshot()."""
    frame = getattr(device, '_passive_capture', None)
    if (isinstance(frame, tuple) and frame[0] is device.image
            and frame[1] is not None and frame[1] == device.screenshot_captured_at
            and 0 <= time.monotonic() - frame[1] < .15):
        return frame[0]
    return device.screenshot()


def recognize_frame(device, detector, *args):
    """Never cache actions, Button offsets, timers or stateful detectors."""
    image = device.image
    captured = getattr(device, 'screenshot_captured_at', None)
    if captured is None or image is None:
        return detector(image, *args)

    # A backend can reuse its image buffer. Conversely, allocation can swap
    # in an older image for replay without calling screenshot().
    frame = getattr(device, '_jiangnan_recognition_frame', None)
    if frame is None or frame[0] != captured or frame[1] is not image:
        frame = device._jiangnan_recognition_frame = (captured, image, {})
    results = frame[2]
    key = (detector, args)
    if key not in results:
        results[key] = detector(image, *args)
    return results[key]


class FrameMotion:
    """Track broad scene changes. Motion is never evidence of page identity."""

    def __init__(self):
        self.previous = None

    def settled(self, image, target_visible):
        """Require two consecutive target detections without broad motion."""
        if not target_visible:
            self.previous = None
            return False
        return self.changed(image) is False

    def changed(self, image):
        """Return None without a comparable frame, including after reset."""
        import cv2
        import numpy as np
        if (not isinstance(image, np.ndarray) or image.dtype != np.uint8
                or image.ndim != 3 or image.shape[2] != 3 or not image.size):
            self.previous = None
            return None
        # Independent samples survive in-place reuse of the capture buffer.
        # Use signed subtraction. Small counters, cursors and idle characters
        # should not delay the whole screen.
        sample = cv2.resize(image, (80, 45), interpolation=cv2.INTER_LINEAR)
        current = cv2.cvtColor(sample, cv2.COLOR_RGB2GRAY).astype(np.int16)
        previous, self.previous = self.previous, current
        if previous is None:
            return None
        delta = np.abs(current - previous)
        # A slow fade can move only a few gray levels per frame. Ignore
        # one- or two-level capture jitter and small local animations.
        return (np.count_nonzero(delta >= 12) >= current.size * .15
                or np.count_nonzero(delta >= 3) >= current.size * .20)


def transition_delays(interval, device=None):
    """Accelerate passive checks during motion, backing off on static misses.

    A frozen old screen is still a miss. The caller owns page recognition,
    confirmation spacing, retry budgets and the absolute timeout.
    """
    motion = FrameMotion()
    idle = moving = 0
    while True:
        if motion.changed(getattr(device, 'image', None)):
            idle = 0
            moving += 1
            # Bound screenshot pressure on continuously animated screens.
            yield min(.10 if moving <= 3 else .25, interval)
        else:
            moving = 0
            yield min(interval, (.15, .25, .35)[idle]) if idle < 3 else interval
            idle += 1
