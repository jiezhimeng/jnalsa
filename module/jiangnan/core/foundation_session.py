"""One continuous city visit per device. Never persist across process restarts."""


def foundation_session(device):
    # Keep the same dict for runners already constructed by a parent task.
    return vars(device).setdefault('_jiangnan_foundation', {})


def reset_foundation(device):
    foundation_session(device).clear()
    device._jiangnan_foundation_city = None


def current_foundation_city(owner, frame):
    """Use confirmed arrival, or recover from the current seal without changing screens."""
    from module.jiangnan.core.city_metadata import CITY_NAME_TO_KEY
    device = owner.device
    city = getattr(device, '_jiangnan_foundation_city', None)
    if isinstance(city, str) and city in CITY_NAME_TO_KEY:
        return city
    # An intended destination may be stale after network recovery or a failed switch.
    # Never OCR a newer device image to label an older captured layout.
    read = getattr(owner, 'read_current_city_from_seal', None)
    if callable(read) and getattr(device, 'image', None) is frame:
        city = read()
        if isinstance(city, str) and city in CITY_NAME_TO_KEY:
            return city


def note_city(device, city):
    from module.base.task_status import report_city
    report_city(city)
    if not city or city != getattr(device, '_jiangnan_foundation_city', None):
        reset_foundation(device)
    device._jiangnan_foundation_city = city
