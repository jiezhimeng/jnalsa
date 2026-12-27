"""Immutable game sprites. Coordinates refer to the 1280x720 recognition frame."""
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[3] / 'assets/jiangnan/icons'

# Sprite number, horizontal flip, rendered size, crop origin and output size.
# Negative origins retain the original map anchor by padding the silhouette.
FOUNDATIONS = {
    'carving': (18, True, 55, -2, 7, 58, 40),
    'civic': (1, True, 55, 4, 5, 48, 47),
    'civic_canal': (1, True, 55, 4, 2, 48, 50),
    'craft': (16, True, 54, 5, -2, 46, 56),
    'fishing': (7, False, 55, -4, 1, 59, 53),
    'food': (7, True, 55, -2, 0, 58, 53),
    'furniture': (12, True, 55, -1, 6, 51, 52),
    'gather': (2, True, 54.75, -3.375, -4.375, 64, 60),
    'merchant': (12, True, 51, 2, 4, 49, 43),
    'trade_post': (12, True, 55, 1, 5, 52, 43),
    'spring': ('buildingrange_tqsz', True, 55, 2, 4, 55, 51),
    'trade_lot': (1, True, 55, 3, 4, 50, 48),
    'old_shop': (3, True, 55, 3, 8, 49, 37),
    'station': (1, True, 55, 4, 7, 48, 47),
    'powder': (21, True, 55, -1, -2, 54, 53),
}


@lru_cache(None)
def screenshot_template(group, name):
    """Rendered RGB details that cannot be isolated from the game sprites."""
    from module.base.utils import load_image
    image = load_image(ROOT.parent / group / (name + '.png'))
    image.setflags(write=False)
    return image


@lru_cache(maxsize=192)
def sprite(group, name):
    path = ROOT / group / (name + '.png')
    image = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_UNCHANGED)
    if image is None or image.ndim != 3 or image.shape[2] != 4 or image.dtype != np.uint8:
        raise ValueError(f'Expected RGBA sprite: {path}')
    rgba = cv2.cvtColor(image, cv2.COLOR_BGRA2RGBA)
    rgba.setflags(write=False)
    return rgba


@lru_cache(maxsize=96)
def cargo_icon(name):
    rgba = sprite('cargo', name)
    if rgba.shape != (76, 76, 4) or not 0 == rgba[:, :, 3].min() < rgba[:, :, 3].max():
        raise ValueError(f'Invalid cargo sprite: {name}')
    alpha = rgba[:, :, 3:].astype(np.float32) / 255
    paper = np.array([181, 178, 166], dtype=np.float32)
    rgb = (rgba[:, :, :3] * alpha + paper * (1 - alpha)).astype(np.uint8)
    rgb.setflags(write=False)
    return rgb


@lru_cache(maxsize=None)
def foundation_gray(name):
    number, flip, size, x, y, w, h = FOUNDATIONS[name]
    source = number if isinstance(number, str) else f'BuildingRange_type{number}'
    alpha = sprite('foundation', source)[:, :, 3]
    if alpha.shape != (152, 152) or alpha.max() == alpha.min():
        raise ValueError(f'Invalid foundation sprite: {name}')
    if flip:
        alpha = cv2.flip(alpha, 1)
    if isinstance(size, int):
        ink = cv2.resize(alpha, (size, size), interpolation=cv2.INTER_AREA)
        transform = np.float32([[1, 0, -x], [0, 1, -y]])
    else:
        # A fractional origin keeps the exposed ridge strokes aligned at 1 px.
        scale = size / alpha.shape[0]
        offset = (scale - 1) / 2
        transform = np.float32([[scale, 0, offset - x], [0, scale, offset - y]])
        ink = alpha
    mask = cv2.warpAffine(ink, transform, (w, h))
    # Map paper ~210, linework ~105. Keep local contrast for stroke extraction.
    result = 210 - np.rint(mask * (105 / 255)).astype(np.uint8)
    result.setflags(write=False)
    return result

# Render the game sprite in the 1280 x 720 frame, retaining the original click anchor.
# Each entry specifies output size, paper colour and one or more layers.
# Layer fields are sprite, ink size, origin, optional colour and OpenCV flip axis.
_BUTTON = (163, 55, 47)
_INK = (218, 195, 177)
UI_ICONS = {
    'building_arrow': ((62, 128), (197, 189, 162), (
        ('building_arrow', (62, 128), (0, 0), None, 0),)),
    'selector_button': ((156, 53), (200, 185, 160), (
        ('building_strip', (148, 45), (4, 4), (92, 144, 133)),)),
    'building_strip': ((148, 38), (169, 158, 147), (
        ('building_strip', (136, 26), (6, 6), (200, 188, 174)),)),
    **{key: ((w, h), (185, 175, 160), ((('tab_off', (w, h), (0, 0)),) if key in ('nav_panel', 'city_seal') else ())
           + ((key, (w, h), (0, 0)),))
       for key, w, h in (('square_on', 72, 67), ('square_off', 72, 67),
                         ('wide_off', 204, 58), ('nav_panel', 72, 128),
                         ('city_seal', 126, 214), ('tab_outline', 86, 39), ('tab_off', 86, 39))},
    'monopoly': ((36, 48), (170, 159, 141), (('monopoly', (36, 48), (0, 0)),)),
    'setting_yes': ((26, 21), (164, 140, 100), (('check_light', (26, 21), (0, 0)),)),
    'setting_no': ((26, 21), (164, 140, 100), (('check_light', (26, 21), (0, 0), (118, 97, 71)),)),
    **{'cargo_'+key: ((98, 96), (173, 161, 146), (('worker_frame', (98, 96), (0, 0), tint),))
       for key, tint in (('local', (223, 189, 62)), ('regular', (217, 208, 191)))},
    'stock_selected': ((106, 115), (163, 151, 145), (('tab_outline', (106, 115), (0, 0)),)),
    **{'progress_'+key: ((536, 27), (55, 46, 42), (
        ('progress', (536, 27), (0, 0), tint),))
       for key, tint in (('fill', (163, 55, 44)), ('empty', (50, 45, 40)))},
    'wood_floor': ((108, 55), (164, 134, 97), (('wood_floor', (108, 55), (0, 0)),)),
    'indoor_floor': ((108, 55), (199, 185, 160), (('indoor_floor', (108, 55), (0, 0)),)),
    'field_ground': ((162, 81), (217, 212, 194), (('field_ground', (162, 81), (0, 0)),)),
    **{'field_'+name: ((162, 81), base, (('field_ground', (162, 81), (0, 0), base),))
       for name, base in (('grass', (201, 208, 180)), ('shore', (182, 188, 182)))},
    **{'cook_'+key: ((332, 28), (195, 183, 171), (
        ('progress', (332, 28), (0, 0), tint),))
       for key, tint in (('fill', (174, 54, 53)), ('track', (128, 114, 108)))},
    # Native artwork kept available to map tools. Factory roles come from annotations.
    'factory_fence': ((90, 83), (213, 211, 184), (
        ('factory_fence', (90, 83), (0, 0)),)),
    'plot_grid': ((162, 81), (219, 213, 195), (
        ('plot_grid', (162, 81), (0, 0), (105, 94, 84)),)),
    'spring_pool': ((568, 244), (137, 182, 156), (('spring_pool', (568, 244), (0, 0)),)),
    'spring_tree': ((181, 150), (139, 182, 159), (('spring_tree', (181, 150), (0, 0)),)),
    'canal_point': ((44, 30), (109, 158, 150), (
        ('canal_point', (30, 16), (7, 7), (79, 104, 120)),)),
    'sail_left': ((36, 77), (109, 158, 150), (('sail_left', (36, 77), (0, 0)),)),
    'sail_right': ((50, 70), (109, 158, 150), (('sail_right', (50, 70), (0, 0)),)),
    'filter_cancel': ((40, 40), (170, 160, 150), (
        ('dot', (35, 35), (2, 2)), ('tuning_close', (20, 20), (10, 10), _INK))),
    'filter_action': ((188, 63), (174, 163, 151), (
        ('harvest_button', (178, 53), (5, 5)),)),
    **{'worker_'+name: ((122, 20), (165, 154, 145), ((name, (118, 16), (2, 2)),))
       for name in ('portrait_r', 'portrait_sr', 'portrait_ssr', 'tax_top')},
    'worker_frame': ((110, 106), (185, 171, 143), (
        ('worker_frame', (102, 98), (4, 4), (48, 39, 33)),)),
    'worker_rule': ((7, 82), (168, 159, 149), (
        ('card_rule', (3, 82), (2, 0), (55, 48, 41)),)),

    'station_arrow': ((62, 128), (173, 165, 138), (
        ('station_arrow', (62, 128), (0, 0), (165, 53, 42), 0),)),
    'station_seal': ((25, 25), (171, 155, 119), (('station_seal', (25, 25), (0, 0)),)),
    'station_plaque': ((53, 144), (167, 149, 80), (('station_plaque', (53, 144), (0, 0)),)),
    'station_long': ((53, 202), (167, 149, 80), (('station_long', (53, 202), (0, 0)),)),
    'gather_body': ((200, 136), (156, 150, 135), (
        ('gather_body', (200, 136), (0, 0), (49, 42, 39)),
        ('gather_body', (192, 128), (4, 4), (212, 202, 183)))),
    'gather_tail': ((16, 50), (151, 145, 120), (
        ('gather_tail', (16, 50), (0, 0), (48, 42, 40), 0),
        ('gather_tail', (9, 45), (3, -3), (212, 202, 183), 0))),
    'harvest_text': ((42, 79), (179, 161, 105), (('harvest_text', (32.5, 65.5), (4.5, 6), (241, 235, 222)),)),
    'harvest_selected': ((42, 79), (179, 161, 105), (('harvest_text', (32.5, 65.5), (4.5, 6), (164, 55, 47)),)),
    'harvest_full': ((58, 146), (202, 191, 162), (('harvest_full', (50, 138), (4, 4)),)),
    'harvest_flag': ((56, 132), (202, 191, 162), (('harvest_flag', (50, 126), (3, 3)),)),
    'harvest_button': ((214, 68), (173, 161, 148), (('harvest_button', (204, 58), (5, 5)),)),
    'anchor_bridge': ((71, 43), (225, 220, 205), (('anchor_bridge', (263.875, 140.07), (-7.125, -20.125), None, 1),)),
    'resource_obstruction_green_roof': ((106, 56), (222, 215, 202), (
        ('green_roof', (408.597, 363.651), (-192, -45), None, 1),)),
    'resource_obstruction_huizhou_roof': ((110, 75), (160, 160, 155), (
        ('huizhou_roof', (377.063, 324.068), (-133.25, -88)),)),
    'resource_obstruction_roof': ((183, 91), (164, 156, 155), (
        ('restaurant_roof', (547.092, 516.824), (-336.5, -291)),)),
    'inn_counter': ((132, 40), (196, 181, 162), (('inn_counter', (175.125, 107.5), (-17, -42)),)),
    'chef': ((38, 74), (197, 192, 176), (('chef', (45.25, 86.625), (-4, -7)),)),
    'level_one_card': ((115, 65), (182, 174, 157), (('level_one_card', (111.125, 59.75), (.75, 3.25)),)),
    'level_four_card': ((115, 65), (182, 174, 158), (('level_four_card', (110.875, 61.625), (-.125, 1.375)),)),
    'diner_reward_card': ((152, 20), (128, 120, 100), (('tax_top', (156.5, 17.5), (-1.5, .75)),)),
    'diner_mark': ((19, 22), (209, 203, 186), (('task_tick', (23, 19), (-.75, 3.875)),)),
    'bubble': ((60, 71), (160, 160, 160), (
        ('bubble', (63.5, 74.5), (-1.625, -1.625), (48, 42, 40)),
        ('bubble', (58.625, 69.625), (.8125, .8125), (213, 208, 193)))),
    'tax_top': ((125, 16), (161, 153, 147), (('tax_top', (123.875, 18.125), (-.125, -.625)),)),
    'tax_bottom': ((125, 16), (161, 153, 147), (('tax_bottom', (127, 18), (-1, -1)),)),
    # Only the exposed strokes of the border are stable across panel contents.
    'story_panel_corner': ((18, 70), (200, 187, 166), (
        ('paper_frame', (114.625, 382.75), (6.875, 6.5), (58, 50, 49)),)),
    'shelf_speedup_frame': ((36, 30), (173, 166, 149), (
        ('paper_frame', (208.375, 658.75), (-6.625, .375), (74, 115, 132)),)),
    'resource_craft_frame': ((26, 110), (173, 166, 149), (
        ('paper_frame', (161.625, 309.25), (-139.875, -86.5), (74, 115, 132)),)),
    'stock_label': ((69, 45), (150, 95, 91), (('stock_label', (71.125, 46), (-.875, -1)),)),
    'stock_label_live': ((69, 45), (150, 95, 91), (('stock_label', (71.25, 46), (-1.5, -.625)),)),
    'upstairs_fixed': ((28, 27), (223, 205, 185), (('foundation/BuildingRange_type14', (29.875, 26.25), (-.625, .5)),)),
    'taptap': ((65, 58), (223, 205, 185), (('taptap', (79.125, 77.875), (-7.375, -8.625)),)),
    'customer_service': ((44, 46), (218, 212, 190), (('customer_service', (38.625, 35.875), (2.25, 2.375), None, 1),)),
    'account': ((56, 50), (223, 205, 185), (('account', (57.375, 47.125), (1, 1.875), None, 1),)),
    'menu_more': ((59, 24), (163, 55, 47), tuple(
        ('menu_dot', (6.875, 7.375), (x, 7.625), (220, 206, 189)) for x in (7, 27, 47))),
    'task_tick': ((54, 48), (220, 203, 182), (('task_tick', (48.625, 39.25), (5.25, 2.5)),)),
    'shop_cat': ((49, 47), (220, 203, 182), (('shop_cat', (66.375, 60.375), (-6, -1.25)),)),
    'salt_bubble': ((27, 53), (220, 203, 182), (('salt_bubble', (65.625, 60.75), (-6, -1.75)),)),
    'salt_merchant_companion': ((37, 50), (220, 203, 182), (('salt_merchant_companion', (64.875, 60.875), (-1, -1.25)),)),
    'arranged': ((32, 32), (175, 117, 99), (('arranged', (38.375, 39.75), (-1.125, 2.25), (235, 213, 187)),)),
    'task_face': ((48, 61), (220, 203, 182), (('task_face', (86.25, 98.625), (-17.25, -14.125)),)),
    'ship_hammer': ((14, 15), (196, 190, 179), (('restocking_status', (10, 12), (1.5, .5)),)),
    'search_clear': ((29, 28), (98, 88, 80), (
        ('clear_disk', (28, 28), (.75, 0), (221, 204, 185)),
        ('clear_cross', (23, 20.25), (3.25, 3.25)),
    )),
    'main_build': ((49, 42), _BUTTON, (('main_build', (62.75, 67.25), (-12, -1.75), _INK),)),
    'main_task': ((49, 42), _BUTTON, (('main_task', (58.25, 68.5), (-12, -3), _INK),)),
    'main_chat': ((52, 41), (196, 185, 168), (('main_chat', (41.25, 32.25), (6.25, 5.75), (159, 133, 94)),)),
    'tax_lock': ((57, 43), (165, 156, 148), (('tax_lock', (55.75, 37.25), (2.5, 2)),)),
    'inn_exit': ((57, 59), _BUTTON, (('inn_exit', (43.5, 47.25), (7, 5), _INK),)),
    'arrival_boat': ((108, 70), (130, 140, 150), (('arrival_boat', (198.75, 86.375), (-38.625, -1.75)),)),
    'bamboo_flag': ((41, 43), (197, 190, 177), (('cargo/竹子', (33.0, 36.25), (4.25, 5.0)),)),
    'building_search': ((61, 60), (194, 182, 161), (('building_search', (45.125, 43.25), (9.25, 6.0), (159, 133, 94)),)),
    'description_magnifier': ((55, 51), (230, 222, 213), (('description_magnifier', (49.125, 46.125), (2.75, 2.375), (216, 94, 77)),)),
    'expel_ad_icon': ((37, 36), _BUTTON, (('video', (28.25, 27.75), (4.875, 4.5)),)),
    'harvest_face': ((81, 81), (187, 177, 162), (('dot', (70, 70), (5, 5)),)),
    'force_scroll': ((69, 69), (187, 177, 162), (('dot', (70, 70), (-2, -1)), ('scroll', (46.375, 52.875), (11.0, 9.5), _INK))),
    'map_gear': ((50, 50), (193, 181, 167), (
        ('map_gear', (43, 43), (4.5, 4.5), (135, 106, 68)),)),
    'foundation_gear': ((54, 52), (196, 187, 171), (('foundation_gear', (51.125, 51.625), (1.0, 1.875), (135, 106, 68)),)),
    'foundation_gear_open': ((54, 52), (188, 180, 164), (('dot', (16, 16), (19, 19), (86, 78, 75)), ('foundation_gear', (51.125, 51.625), (1.0, 1.875), (140, 121, 91)))),
    'residence_badge': ((16, 16), (180, 172, 156), (('dot', (12, 12), (2, 2)),)),
    **{'residence_'+name: ((98, 15), (160, 148, 129), ((name, (98, 15), (0, 0)),))
       for name in ('portrait_r', 'portrait_sr', 'portrait_ssr', 'tax_top')},
    'interference_knot': ((44, 50), (196, 188, 175), (('interference_knot', (34.0, 37.375), (5.625, 2.625)),)),
    'interference_scissors': ((48, 51), (196, 188, 175), (('interference_scissors', (35.125, 36.375), (6.25, 6.5)),)),
    'normal_scroll_action': ((35, 51), _BUTTON, (('scroll', (46.5, 52.875), (-8.0, 1.875), _INK),)),
    'pin': ((31, 31), (175, 165, 152), (('pin', (36.0, 36.375), (-4.875, -1.25), None, 1),)),
    'restocking_status': ((32, 39), (196, 193, 180), (('restocking_status', (29.375, 35.875), (1.125, 0.875)),)),
    'sale_minus': ((32, 29), _BUTTON, (('sale_minus', (15.25, 4.375), (8.375, 14.5), _INK),)),
    'sale_plus': ((43, 42), _BUTTON, (('sale_plus', (28.0, 28.5), (7.375, 4.375), _INK),)),
    'shortage': ((12, 16), (164, 56, 48), (('shortage', (4.375, 15.125), (3.875, 0.75), _INK),)),
    'shortage_arrow_closed': ((37, 19), (170, 65, 45), (('shortage_arrow', (29.125, 10.25), (4.625, 4.5)),)),
    'shortage_arrow_open': ((37, 19), (170, 65, 45), (('shortage_arrow', (29.125, 10.125), (4.625, 3.625), None, 0),)),
    'stairs_down': ((40, 37), (196, 190, 179), (('stairs_down', (36.0, 34.875), (2.5625, 1.4375), None, 1),)),
    'stairs_up': ((40, 37), (196, 190, 179), (('stairs_up', (32.875, 39.5), (4.0, 0.25)),)),
    'tuning_close': ((32, 32), _BUTTON, (('tuning_close', (23.0, 21.25), (4.125, 5.625), _INK),)),
    'video_action': ((48, 48), _BUTTON, (('video', (46.125, 45.0), (1.625, 2.75)),)),
}


def _draw_layer(canvas, source, size, origin, tint=None, flip=None):
    group, _, name = source.rpartition('/')
    rgba = sprite(group or 'ui', name)
    if flip is not None:
        rgba = cv2.flip(rgba, flip)
    x, y, w, h = cv2.boundingRect(np.uint8(rgba[:, :, 3] > 42))
    pixels = rgba[y:y+h, x:x+w].astype(np.float32)
    alpha = pixels[:, :, 3:] / 255
    color = pixels[:, :, :3]
    if source == 'field_ground':
        # Preserve the game's paper grain across grass, shore and bare plots.
        color *= np.float32(tint if tint is not None else (217, 212, 194)) / np.float32([227, 226, 211])
    elif tint is not None:
        color[:] = tint
    elif source == 'indoor_floor':
        # Trade house lighting on the common indoor floor.
        color *= np.float32([1.30, 1.25, 1.19])
    elif source == 'wood_floor':
        color *= np.float32([.94, .92, 1.02])
    elif source == 'pin':
        # The TravelUI pin is grayscale. Pinned cards display it in gold.
        color *= np.float32([1.05, .92, .47])
    # Sample at pixel centres. Fractional origins matter for small UI strokes.
    sx, sy = size[0] / w, size[1] / h
    matrix = np.float32([[sx, 0, origin[0] + (sx - 1) / 2],
                         [0, sy, origin[1] + (sy - 1) / 2]])
    pixels[:, :, :3] *= alpha
    pixels[:, :, 3:] = alpha
    layer = cv2.warpAffine(pixels, matrix, (canvas.shape[1], canvas.shape[0]))
    canvas[:] = layer[:, :, :3] + canvas * (1 - layer[:, :, 3:])


@lru_cache(maxsize=None)
def ui_icon(name):
    (width, height), background, layers = UI_ICONS[name]
    canvas = np.full((height, width, 3), background, np.float32)
    for layer in layers:
        _draw_layer(canvas, *layer)
    rgb = np.rint(canvas.clip(0, 255)).astype(np.uint8)
    rgb.setflags(write=False)
    return rgb
