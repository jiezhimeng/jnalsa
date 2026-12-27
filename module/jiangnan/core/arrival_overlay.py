from functools import lru_cache


@lru_cache(maxsize=5)
def _arrival_marker(name):
    from module.jiangnan.recognition.icon_library import ui_icon
    return ui_icon(name)


def arrival_overlay(image):
    """Require both a distinctive title and its expected control."""
    if getattr(image, 'shape', ()) != (720, 1280, 3):
        return None
    import cv2

    def matches(name, x, y):
        from module.jiangnan.recognition import text as labels
        key = 'core/popup/' + name
        if key in labels.LABELS:
            w, h = labels.LABELS[key][1:3]
            return labels.locate(image, key, (x-8, y-8, x+w+8, y+h+8)) is not None
        marker = _arrival_marker(name)
        h, w = marker.shape[:2]
        score = cv2.matchTemplate(image[y-8:y+h+8, x-8:x+w+8],
                                  marker, cv2.TM_CCOEFF_NORMED)
        return cv2.minMaxLoc(score)[1] >= .91

    if matches('level_ok', 894, 595) and matches('level_up', 209, 70):
        return 'level_up'
    if matches('appearance', 947, 581):
        if matches('qionghua', 974, 352):
            return 'qionghua'
        if matches('description_magnifier', 209, 348):
            return 'building_description'
    return None
