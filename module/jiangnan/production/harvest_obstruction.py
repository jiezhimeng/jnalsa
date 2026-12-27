"""Reject map/NPC controls which share the normal harvest scroll glyph."""
import cv2

from module.jiangnan.recognition.icon_library import ui_icon


def harvest_action_obstructed(image, point):
    x, y = map(int, point)
    height, width = image.shape[:2]
    # An NPC can intercept a genuine red button even when its glyph
    # is fully visible. Look for the exposed part of the NPC speech bubble.
    for name, dx, dy in (('shop_cat', 1, -93), ('salt_bubble', -60, -32)):
        marker = ui_icon(name)
        h, w = marker.shape[:2]
        patch = image[max(0, y+dy-24):max(0, y+dy+h+24),
                      max(0, x+dx-24):max(0, x+dx+w+24)]
        if (patch.shape[0] >= h and patch.shape[1] >= w
                and cv2.minMaxLoc(cv2.matchTemplate(
                    patch, marker, cv2.TM_CCOEFF_NORMED))[1] >= .88):
            return True
    # The salt merchant's red scroll is almost identical to a harvest tool.
    # Its distinct round blue/gold transport control sits to its left. Match
    # that companion relative to the candidate, so panning does not evade it.
    template = ui_icon('salt_merchant_companion')
    search = image[max(0, y - 48):min(height, y + 48),
                   max(0, x - 95):max(0, x - 10)]
    if (search.shape[0] < template.shape[0]
            or search.shape[1] < template.shape[1]):
        return False
    score = cv2.minMaxLoc(cv2.matchTemplate(search, template, cv2.TM_CCOEFF_NORMED))[1]
    return score >= .90
