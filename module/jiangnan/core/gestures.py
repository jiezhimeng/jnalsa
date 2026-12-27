"""Touch execution for Jiangnan. The caller owns target selection and validation."""


def settle(device, delay, *, capture=True):
    """Wait for motion to stop. Only capture here if the caller needs a new frame."""
    if delay:
        device.sleep(delay)
    if capture:
        device.screenshot()


def move(device, start, end, *, name, swipe=None, delay=0, capture=False, **drag_options):
    """Drag with a held endpoint, or flick with a specified swipe duration.

    A flick allows inertia. Never substitute one for a calibrated list drag.
    Frame acquisition is explicit so page loops can use their own next screenshot.
    """
    if swipe is None:
        device.drag(start, end, name=name, **drag_options)
    else:
        if drag_options:
            raise ValueError('Drag options cannot be used with a swipe')
        device.swipe(start, end, duration=swipe, name=name)
    settle(device, delay, capture=capture)
