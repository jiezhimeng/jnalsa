from module.base.button import Button


class IconCheck(Button):
    """Use a game sprite while retaining Button's matching and click offset logic."""

    def __init__(self, *, icon, **kwargs):
        super().__init__(**kwargs)
        self.icon = icon

    def ensure_template(self):
        from module.jiangnan.recognition.icon_library import ui_icon
        self.image = ui_icon(self.icon)
        self._match_init = True


class CanalCardCheck(Button):
    """The same slot can hold a cargo or a large-order card."""

    def match(self, image, offset=0, similarity=None):
        from module.jiangnan.recognition.text import canal_card_title
        return bool(canal_card_title(image, self.area))

    def appear_on(self, image, threshold=10):
        return self.match(image)


class TextCheck(Button):
    """Read a fixed title via the same interface as other Jiangnan text controls."""

    def __init__(self, *, key, **kwargs):
        super().__init__(**kwargs)
        self.key = key

    def match(self, image, offset=0, similarity=None):
        from module.jiangnan.recognition.text import locate
        if isinstance(offset, (tuple, list)) and len(offset) == 4:
            margin = offset
        else:
            dx, dy = offset if isinstance(offset, (tuple, list)) else (3, offset)
            margin = (-dx, -dy, dx, dy)
        area = tuple(a + m for a, m in zip(self.area, margin))
        box = locate(image, self.key, area)
        self.clear_offset()
        if box is None:
            return False
        dx, dy = box[0] - self.area[0], box[1] - self.area[1]
        self._button_offset = tuple(v + delta for v, delta in zip(self._button, (dx, dy, dx, dy)))
        return True

    def appear_on(self, image, threshold=10):
        return self.match(image)


MAIN_BUILD_CHECK = IconCheck(
    area=(850, 584, 899, 626),
    color=(),
    button=(850, 584, 899, 626),
    icon='main_build',
    name='MAIN_BUILD_CHECK',
)


MAIN_CHAT_CHECK = IconCheck(
    area=(18, 258, 70, 299),
    color=(),
    button=(18, 258, 70, 299),
    icon='main_chat',
    name='MAIN_CHAT_CHECK',
)

SIGNIN_CUMULATIVE_CHECK = TextCheck(
    area=(368, 500, 420, 614),
    color=(),
    button=(368, 500, 420, 614),
    key='titles/signin_cumulative_check',
    name='SIGNIN_CUMULATIVE_CHECK',
)


SIGNIN_HINT_CHECK = TextCheck(
    area=(525, 630, 825, 670),
    color=(),
    button=(525, 630, 825, 670),
    key='controls/signin_hint_check',
    name='SIGNIN_HINT_CHECK',
)

SIGNIN_CLAIM_BUTTON = TextCheck(
    area=(525, 630, 825, 670),
    color=(),
    button=(525, 630, 825, 670),
    key='controls/signin_hint_check',
    name='SIGNIN_CLAIM_BUTTON',
)

REWARD_TAKE_BUTTON = TextCheck(
    area=(510, 525, 770, 590),
    color=(),
    button=(510, 525, 770, 590),
    key='controls/reward_take_button',
    name='REWARD_TAKE_BUTTON',
)

# “游戏数据同步失败”网络弹窗。英文错误详情可能是 Request timeout、
# Unable to complete SSL connection 等，只匹配固定的中文提示和重试按钮。
NETWORK_TIMEOUT_CHECK = TextCheck(
    area=(386, 276, 875, 360),
    color=(),
    button=(386, 276, 875, 416),
    key='controls/network_timeout_check',
    name='NETWORK_TIMEOUT_CHECK',
)

NETWORK_RETRY_BUTTON = TextCheck(
    area=(546, 477, 751, 539),
    color=(),
    button=(546, 477, 751, 539),
    key='controls/network_retry_button',
    name='NETWORK_RETRY_BUTTON',
)

# ============================================================
# Huizhou merchant / council hall
# ============================================================

COUNCIL_HALL_PANEL_CHECK = TextCheck(
    area=(205, 75, 305, 322), color=(), button=(205, 75, 305, 322),
    key='titles/council_hall_panel_check',
    name='COUNCIL_HALL_PANEL_CHECK',
)
COUNCIL_HALL_BUSINESS_BUTTON = TextCheck(
    area=(202, 589, 310, 658), color=(), button=(202, 589, 310, 658),
    key='controls/council_hall_business_button',
    name='COUNCIL_HALL_BUSINESS_BUTTON',
)
COUNCIL_HALL_INFO_BUTTON = TextCheck(
    area=(202, 529, 310, 588), color=(), button=(202, 529, 310, 588),
    key='controls/council_hall_info_button',
    name='COUNCIL_HALL_INFO_BUTTON',
)
MERCHANT_SALE_PANEL_CHECK = TextCheck(
    area=(348, 48, 570, 104), color=(), button=(348, 48, 570, 104),
    key='controls/merchant_sale_panel_check',
    name='MERCHANT_SALE_PANEL_CHECK',
)
MERCHANT_ASSIGNEE_CHECK = TextCheck(
    area=(201, 57, 308, 425), color=(), button=(201, 57, 308, 425),
    key='activities/hangzhou_trade_post/assignee',
    name='MERCHANT_ASSIGNEE_CHECK',
)
NINGBO_SHIP_ASSIGNEE_CONFIRM = TextCheck(
    area=(972, 601, 1083, 665), color=(), button=(989, 612, 1068, 651),
    key='controls/ningbo_ship_assignee_confirm',
    name='NINGBO_SHIP_ASSIGNEE_CONFIRM',
)
MERCHANT_WORKING_CHECK = TextCheck(
    # “外出经商中”是经营中页面独有的稳定文字。旧区域 y=286..332
    # 落在商人头像和姓名上，空闲页面也有相同结构，会把空闲议事堂
    # 误判为经营中，继而在本来为空的倒计时区域反复 OCR。
    area=(338, 348, 480, 394), color=(), button=(338, 348, 480, 394),
    key='controls/merchant_working_check',
    name='MERCHANT_WORKING_CHECK',
)
MERCHANT_DEPART_BUTTON = TextCheck(
    area=(943, 613, 1082, 676), color=(), button=(943, 613, 1082, 676),
    key='controls/merchant_depart_button',
    name='MERCHANT_DEPART_BUTTON',
)

# ============================================================
# Yangzhou Grand Canal
# ============================================================

GRAND_CANAL_DOCK_PANEL_CHECK = TextCheck(
    area=(205, 70, 330, 403), color=(), button=(205, 70, 330, 340),
    key='titles/grand_canal_dock_panel_check',
    name='GRAND_CANAL_DOCK_PANEL_CHECK',
)
GRAND_CANAL_ENTER_BUTTON = TextCheck(
    area=(568, 500, 860, 570), color=(), button=(578, 508, 850, 560),
    key='controls/grand_canal_enter_button',
    name='GRAND_CANAL_ENTER_BUTTON',
)
GRAND_CANAL_PAGE_CHECK = TextCheck(
    area=(17, 360, 85, 455), color=(), button=(24, 370, 78, 446),
    key='controls/grand_canal_page_check',
    name='GRAND_CANAL_PAGE_CHECK',
)
GRAND_CANAL_LOCATE_BUTTON = TextCheck(
    area=(17, 360, 85, 455), color=(), button=(24, 370, 78, 446),
    key='controls/grand_canal_page_check',
    name='GRAND_CANAL_LOCATE_BUTTON',
)
GRAND_CANAL_EXIT_BUTTON = TextCheck(
    area=(1184, 574, 1265, 705), color=(), button=(1192, 585, 1256, 696),
    key='controls/grand_canal_exit_button',
    name='GRAND_CANAL_EXIT_BUTTON',
)
GRAND_CANAL_MOVE_DIALOG_CHECK = TextCheck(
    # 目的地标题会是“驶向该处”或“漕运码头”等，需同时确认
    # 扣减的步数和“出发”文字。
    area=(545, 475, 705, 510), color=(), button=(545, 475, 705, 510),
    key='controls/grand_canal_move_dialog_check',
    name='GRAND_CANAL_MOVE_DIALOG_CHECK',
)
GRAND_CANAL_SAILING_DIALOG_CHECK = TextCheck(
    area=(555, 164, 725, 214), color=(), button=(555, 164, 725, 214),
    key='controls/grand_canal_sailing_dialog_check',
    name='GRAND_CANAL_SAILING_DIALOG_CHECK',
)
GRAND_CANAL_SAILING_OK = TextCheck(
    area=(545, 479, 750, 538), color=(), button=(555, 485, 740, 533),
    key='controls/grand_canal_sailing_ok',
    name='GRAND_CANAL_SAILING_OK',
)
GRAND_CANAL_CURRENT_LOCATION_CHECK = TextCheck(
    area=(390, 290, 885, 375), color=(), button=(390, 290, 885, 375),
    key='controls/grand_canal_current_location_check',
    name='GRAND_CANAL_CURRENT_LOCATION_CHECK',
)
GRAND_CANAL_CURRENT_LOCATION_OK = TextCheck(
    area=(525, 468, 755, 515), color=(), button=(530, 474, 750, 510),
    key='controls/grand_canal_current_location_ok',
    name='GRAND_CANAL_CURRENT_LOCATION_OK',
)
GRAND_CANAL_EVENT_CHECK = TextCheck(
    area=(290, 20, 455, 115), color=(), button=(290, 20, 455, 115),
    key='controls/grand_canal_event_check',
    name='GRAND_CANAL_EVENT_CHECK',
)
GRAND_CANAL_BIG_ORDER_CHECK = TextCheck(
    area=(290, 20, 455, 115), color=(), button=(290, 20, 455, 115),
    key='controls/grand_canal_big_order_check',
    name='GRAND_CANAL_BIG_ORDER_CHECK',
)
GRAND_CANAL_ASSIGNEE_CHECK = TextCheck(
    area=(201, 57, 308, 425), color=(), button=(201, 57, 308, 425),
    key='activities/hangzhou_trade_post/assignee',
    name='GRAND_CANAL_ASSIGNEE_CHECK',
)
GRAND_CANAL_ASSIGNEE_DISMISS = TextCheck(
    area=(19, 415, 81, 454), color=(), button=(1142, 517, 1148, 523),
    key='controls/grand_canal_assignee_dismiss',
    name='GRAND_CANAL_ASSIGNEE_DISMISS',
)
GRAND_CANAL_WORKING_CHECK = TextCheck(
    area=(1180, 158, 1275, 258), color=(), button=(1180, 158, 1275, 258),
    key='controls/grand_canal_working_check',
    name='GRAND_CANAL_WORKING_CHECK',
)
GRAND_CANAL_TASK_CARD_CHECK = CanalCardCheck(
    area=(1189, 166, 1260, 190), color=(), button=(1185, 160, 1200, 180),
    name='GRAND_CANAL_TASK_CARD_CHECK',
)
GRAND_CANAL_SECOND_TASK_CARD_CHECK = CanalCardCheck(
    area=(1189, 281, 1260, 305), color=(), button=(1185, 278, 1200, 298),
    name='GRAND_CANAL_SECOND_TASK_CARD_CHECK',
)
GRAND_CANAL_REWARD_CHECK = TextCheck(
    area=(465, 600, 815, 680), color=(), button=(480, 610, 800, 670),
    key='controls/grand_canal_reward_check',
    name='GRAND_CANAL_REWARD_CHECK',
)
GRAND_CANAL_STEPS_COUNT = Button(
    area=(65, 574, 106, 611), color=(), button=(65, 574, 106, 611),
    name='GRAND_CANAL_STEPS_COUNT',
)
GRAND_CANAL_SINAN_COUNT = Button(
    area=(75, 650, 142, 694), color=(), button=(75, 650, 142, 694),
    name='GRAND_CANAL_SINAN_COUNT',
)
GRAND_CANAL_SINAN_BUTTON = Button(
    # Keep randomized clicks inside the compass icon, clear of its count and
    # the adjacent task tab. The old rectangle centred clicks on the count.
    area=(), color=(), button=(40, 650, 65, 678),
    name='GRAND_CANAL_SINAN_BUTTON',
)
GRAND_CANAL_COMPASS_CHECK = TextCheck(
    area=(477, 612, 804, 650), color=(), button=(463, 183, 550, 269),
    key='controls/grand_canal_compass_check',
    name='GRAND_CANAL_COMPASS_CHECK',
)
GRAND_CANAL_COMPASS_STEPS_COUNT = Button(
    area=(627, 72, 680, 112), color=(), button=(627, 72, 680, 112),
    name='GRAND_CANAL_COMPASS_STEPS_COUNT',
)
GRAND_CANAL_COMPASS_SPIN = Button(
    area=(), color=(), button=(608, 320, 673, 410),
    name='GRAND_CANAL_COMPASS_SPIN',
)
GRAND_CANAL_TASK_BUTTON = Button(
    area=(), color=(), button=(143, 626, 191, 702),
    name='GRAND_CANAL_TASK_BUTTON',
)
GRAND_CANAL_SINAN_TASK_CHECK = TextCheck(
    area=(205, 75, 311, 395), color=(), button=(205, 75, 311, 395),
    key='titles/grand_canal_sinan_task_check',
    name='GRAND_CANAL_SINAN_TASK_CHECK',
)
GRAND_CANAL_SINAN_CLAIM = TextCheck(
    area=(1002, 593, 1069, 661), color=(), button=(1008, 599, 1065, 655),
    key='controls/grand_canal_sinan_claim',
    name='GRAND_CANAL_SINAN_CLAIM',
)
GRAND_CANAL_SINAN_CLAIM_DONE = TextCheck(
    area=(1002, 593, 1069, 661), color=(), button=(1008, 599, 1065, 655),
    key='controls/grand_canal_sinan_claim_done',
    name='GRAND_CANAL_SINAN_CLAIM_DONE',
)
GRAND_CANAL_SINAN_REWARD = TextCheck(
    area=(496, 526, 780, 591), color=(), button=(505, 532, 770, 585),
    key='controls/grand_canal_sinan_reward',
    name='GRAND_CANAL_SINAN_REWARD',
)
GRAND_CANAL_SINAN_OVERFLOW_CHECK = TextCheck(
    area=(389, 299, 873, 385), color=(), button=(389, 299, 873, 385),
    key='controls/grand_canal_sinan_overflow_check',
    name='GRAND_CANAL_SINAN_OVERFLOW_CHECK',
)
GRAND_CANAL_RESOURCE_SHORTAGE_CHECK = TextCheck(
    area=(204, 72, 313, 365), color=(), button=(204, 72, 313, 365),
    key='titles/grand_canal_resource_shortage_check',
    name='GRAND_CANAL_RESOURCE_SHORTAGE_CHECK',
)

# ============================================================
# Jiangnan daily signin
# ============================================================

# 主界面左上角等级区域
# 只用于点击，不用于判断等级，因为等级数字会变化
MAIN_LEVEL_BUTTON = Button(
    area=(10, 16, 74, 248),
    color=(),
    button=(10, 16, 74, 248),
    name='MAIN_LEVEL_BUTTON',
)


# 玩家信息弹窗：“玩家经验”
PROFILE_CHECK = TextCheck(
    area=(93, 17, 205, 52),
    color=(),
    button=(93, 17, 205, 52),
    key='controls/profile_check',
    name='PROFILE_CHECK',
)


# 玩家信息弹窗：“签到奖励”
# 特意不包含右边红点，因为红点会消失
PROFILE_SIGNIN_BUTTON = TextCheck(
    area=(102, 181, 300, 223),
    color=(),
    button=(102, 181, 300, 223),
    key='controls/profile_signin_button',
    name='PROFILE_SIGNIN_BUTTON',
)


# 签到页面左侧竖排“签到奖励”
DAILY_SIGNIN_TITLE_CHECK = TextCheck(
    area=(210, 74, 310, 382),
    color=(),
    button=(210, 74, 310, 382),
    key='titles/daily_signin_title_check',
    name='DAILY_SIGNIN_TITLE_CHECK',
)


# 签到页面左下角“日常”
DAILY_SIGNIN_DAILY_CHECK = TextCheck(
    area=(198, 519, 308, 576),
    color=(),
    button=(198, 519, 308, 576),
    key='controls/daily_signin_daily_check',
    name='DAILY_SIGNIN_DAILY_CHECK',
)


# 右下“签到”
DAILY_SIGNIN_BUTTON = TextCheck(
    area=(806, 548, 1062, 607),
    color=(),
    button=(806, 548, 1062, 607),
    key='controls/daily_signin_button',
    name='DAILY_SIGNIN_BUTTON',
)

SIGNIN_DAILY_TAB_BUTTON = TextCheck(
    area=(198, 521, 306, 576),
    color=(),
    button=(198, 521, 306, 576),
    key='controls/signin_daily_tab_button',
    name='SIGNIN_DAILY_TAB_BUTTON',
)

DAILY_SIGNIN_DONE_CHECK = TextCheck(
    area=(806, 548, 1062, 607),
    color=(),
    button=(806, 548, 1062, 607),
    key='controls/daily_signin_done_check',
    name='DAILY_SIGNIN_DONE_CHECK',
)

MAIN_TASK_CHECK = IconCheck(
    area=(940, 584, 989, 626),
    color=(),
    button=(940, 584, 989, 626),
    icon='main_task',
    name='MAIN_TASK_CHECK',
)


# ============================================================
# Jiangnan city switch
# ============================================================

# ------------------------------------------------------------
# 主界面左下当前城市印
#
# 每个城市文字不同，例如：
# 龙宫之印
# 应天府印
# ...
#
# 所以这里只作为点击区域，不进行模板识别。
# ------------------------------------------------------------

CITY_SEAL_BUTTON = Button(
    area=(),
    color=(),
    button=(62, 570, 92, 625),
    name='CITY_SEAL_BUTTON',
)

class MapDisplayCheck(TextCheck):
    """OCR identifies the overlay. Its gear can move independently of the text crop."""

    def match(self, image, offset=0, similarity=None):
        import cv2
        from module.jiangnan.recognition.icon_library import ui_icon

        if not super().match(image, offset, similarity):
            return False
        x1, y1, x2, y2 = self.button
        left, top = max(0, x1-24), max(0, y1-39)
        patch = image[top:y2+39, left:x2+24]
        gear = ui_icon('map_gear')
        if patch.shape[0] >= 50 and patch.shape[1] >= 50:
            _, score, _, (x, y) = cv2.minMaxLoc(cv2.matchTemplate(
                patch, gear, cv2.TM_CCOEFF_NORMED))
            if score >= .68:
                cx, cy = left+x+25, top+y+25
                self._button_offset = (cx-11, cy-12, cx+11, cy+12)
        return True


MAP_DISPLAY_MENU_CHECK = MapDisplayCheck(
    area=(112, 217, 221, 259),
    color=(),
    button=(33, 385, 55, 409),
    key='controls/map_display_menu_check',
    name='MAP_DISPLAY_MENU_CHECK',
)


# ------------------------------------------------------------
# 点击城市印后的菜单：“大地图”
# ------------------------------------------------------------

CITY_MAP_BUTTON = TextCheck(
    area=(126, 258, 190, 387),
    color=(),
    button=(126, 258, 190, 387),
    key='titles/city_map_button',
    name='CITY_MAP_BUTTON',
)


# ------------------------------------------------------------
# 大地图左下：“城镇总览”
# ------------------------------------------------------------

CITY_OVERVIEW_BUTTON = TextCheck(
    area=(21, 658, 168, 710),
    color=(),
    button=(21, 548, 168, 710),
    key='controls/city_overview_button',
    name='CITY_OVERVIEW_BUTTON',
)


# ------------------------------------------------------------
# 城镇列表标题：“城镇与运输”
# ------------------------------------------------------------

CITY_LIST_CHECK = TextCheck(
    area=(207, 64, 494, 118),
    color=(),
    button=(207, 64, 494, 118),
    key='logistics/allocation/overview',
    name='CITY_LIST_CHECK',
)


# ------------------------------------------------------------
# 类型：“全部”
#
# 不判断当前是什么类型。
# 只要进入列表，就主动点击一次“全部”。
# ------------------------------------------------------------

CITY_TYPE_ALL_BUTTON = Button(
    area=(),
    color=(),
    button=(802, 72, 890, 114),
    name='CITY_TYPE_ALL_BUTTON',
)


# ------------------------------------------------------------
# 城镇列表中最多同时可见 8 个位置。
#
# area   = OCR 城市名称的位置
# button = 点击整个城市卡片的位置
# ------------------------------------------------------------

CITY_LIST_SLOTS = [

    # ========================================================
    # 第1行
    # ========================================================

    Button(
        area=(207, 247, 300, 280),
        color=(),
        button=(207, 170, 300, 286),
        name='CITY_SLOT_1',
    ),

    Button(
        area=(657, 247, 750, 280),
        color=(),
        button=(657, 170, 750, 286),
        name='CITY_SLOT_2',
    ),

    # ========================================================
    # 第2行
    # ========================================================

    Button(
        area=(207, 378, 300, 412),
        color=(),
        button=(207, 302, 300, 416),
        name='CITY_SLOT_3',
    ),

    Button(
        area=(657, 378, 750, 412),
        color=(),
        button=(657, 302, 750, 416),
        name='CITY_SLOT_4',
    ),

    # ========================================================
    # 第3行
    # ========================================================

    Button(
        area=(207, 508, 300, 543),
        color=(),
        button=(207, 432, 300, 546),
        name='CITY_SLOT_5',
    ),

    Button(
        area=(657, 508, 750, 543),
        color=(),
        button=(657, 432, 750, 546),
        name='CITY_SLOT_6',
    ),

    # ========================================================
    # 第4行
    # ========================================================

    Button(
        area=(207, 638, 300, 670),
        color=(),
        button=(207, 562, 300, 677),
        name='CITY_SLOT_7',
    ),

    Button(
        area=(657, 638, 750, 670),
        color=(),
        button=(657, 562, 750, 677),
        name='CITY_SLOT_8',
    ),
]


# ============================================================
# 税课司
# ============================================================

TAX_POPUP_CHECK = TextCheck(
    area=(208, 68, 324, 326),
    color=(),
    button=(208, 68, 324, 295),
    key='titles/tax_popup_check',
    name='TAX_POPUP_CHECK',
)


TAX_KNOW_BUTTON = TextCheck(
    area=(493, 570, 784, 650),
    color=(),
    button=(493, 570, 784, 650),
    key='controls/tax_know_button',
    name='TAX_KNOW_BUTTON',
)

class CityPanelCheck(Button):
    """Anchor on the third tile in either foundation display mode."""

    def match(self, image, offset=0, similarity=None):
        from module.jiangnan.recognition.text import foundation_options
        self.clear_offset()
        boxes = foundation_options(image)
        hits = [box for box in boxes if box is not None]
        if len(hits) != 1:
            return False
        x, y, right, bottom = hits[0]
        dx, dy = (x + right) // 2 - 320, (y + bottom) // 2 - 322
        self._button_offset = tuple(v + d for v, d in zip(self._button, (dx, dy, dx, dy)))
        return True

    def appear_on(self, image, threshold=10):
        return self.match(image)


CITY_PANEL_CHECK = CityPanelCheck(
    area=(275, 245, 405, 399),
    color=(),
    button=(100, 165, 205, 230),
    name='CITY_PANEL_CHECK',
)

# ============================================================
# Jiangnan Warehouse
# ============================================================

# 主界面右下“营造”
# 只负责点击，不用于模板识别
MAIN_BUILD_BUTTON = Button(
    area=(),
    color=(),
    button=(833, 574, 922, 707),
    name='MAIN_BUILD_BUTTON',
)


# 营造界面左侧大字“营造”
BUILD_TITLE_CHECK = TextCheck(
    area=(204, 64, 312, 224),
    color=(),
    button=(204, 64, 312, 224),
    key='logistics/warehouse/build',
    name='BUILD_TITLE_CHECK',
)


BUILD_WAREHOUSE_BUTTON = TextCheck(
    area=(1133, 129, 1245, 164), color=(), button=(1133, 129, 1245, 164),
    key='logistics/warehouse/view', name='BUILD_WAREHOUSE_BUTTON',
)


# 仓库界面左侧大字“仓库”
WAREHOUSE_TITLE_CHECK = TextCheck(
    area=(204, 65, 312, 225),
    color=(),
    button=(204, 65, 312, 225),
    key='logistics/warehouse/warehouse',
    name='WAREHOUSE_TITLE_CHECK',
)


# ============================================================
# 仓库最底部两个“徽州特产”复合格
#
# 这里名字是固定的，只 OCR 数量。
# 只有确认已经滚动到底以后才会读取这些区域。
# ============================================================

WAREHOUSE_SPECIAL_COUNT_SLOTS = {

    # ========================================
    # 右侧：徽州特产
    # 统一宽度 70 px
    # ========================================

    '茶油': Button(
        area=(716, 434, 786, 453),
        color=(),
        button=(716, 434, 786, 453),
        name='WAREHOUSE_SPECIAL_COUNT_TEA_OIL'
    ),

    '竹编': Button(
        area=(790, 434, 860, 453),
        color=(),
        button=(790, 434, 860, 453),
        name='WAREHOUSE_SPECIAL_COUNT_BAMBOO'
    ),

    '甲酒': Button(
        area=(864, 434, 934, 453),
        color=(),
        button=(864, 434, 934, 453),
        name='WAREHOUSE_SPECIAL_COUNT_WINE'
    ),

    '盆景': Button(
        area=(938, 434, 1008, 453),
        color=(),
        button=(938, 434, 1008, 453),
        name='WAREHOUSE_SPECIAL_COUNT_BONSAI'
    ),


    # ========================================
    # 左侧：徽州特产
    # 统一宽度 70 px
    # ========================================

    '木雕': Button(
        area=(334, 555, 404, 575),
        color=(),
        button=(334, 555, 404, 575),
        name='WAREHOUSE_SPECIAL_COUNT_WOOD'
    ),

    '竹雕': Button(
        area=(408, 555, 478, 575),
        color=(),
        button=(408, 555, 478, 575),
        name='WAREHOUSE_SPECIAL_COUNT_BAMBOO_CARVING'
    ),

    '砖雕': Button(
        area=(482, 555, 552, 575),
        color=(),
        button=(482, 555, 552, 575),
        name='WAREHOUSE_SPECIAL_COUNT_BRICK'
    ),

    '石雕': Button(
        area=(556, 555, 626, 575),
        color=(),
        button=(556, 555, 626, 575),
        name='WAREHOUSE_SPECIAL_COUNT_STONE'
    ),
}

# 徽州特产不是八个独立仓位，而是每四件共用一个上限。
# 数字位位于每组最后一个物品右侧的“/上限”区域。
WAREHOUSE_SPECIAL_CAPACITY_SLOTS = {
    '徽州特产1': Button(
        area=(1008, 414, 1090, 454),
        color=(),
        button=(1008, 414, 1090, 454),
        name='WAREHOUSE_SPECIAL_CAPACITY_GROUP_1',
    ),
    '徽州特产2': Button(
        area=(632, 536, 710, 576),
        color=(),
        button=(632, 536, 710, 576),
        name='WAREHOUSE_SPECIAL_CAPACITY_GROUP_2',
    ),
}


# ============================================================
# Jiangnan material allocation
# ============================================================

# “城镇与运输”页面标题。
ALLOCATION_OVERVIEW_CHECK = TextCheck(
    area=(207, 64, 494, 118),
    color=(),
    button=(207, 64, 494, 118),
    key='logistics/allocation/overview',
    name='ALLOCATION_OVERVIEW_CHECK',
)

# 选择目的地页面左侧竖排标题。
ALLOCATION_DESTINATION_CHECK = TextCheck(
    area=(208, 72, 315, 486),
    color=(),
    button=(208, 72, 315, 450),
    key='titles/allocation_destination_check',
    name='ALLOCATION_DESTINATION_CHECK',
)

# 运输物资页面左侧竖排标题。
ALLOCATION_RESOURCE_CHECK = TextCheck(
    area=(207, 75, 318, 333),
    color=(),
    button=(207, 75, 318, 333),
    key='titles/allocation_resource_check',
    name='ALLOCATION_RESOURCE_CHECK',
)

# 左侧已选择物资的数量。点击后会打开 Android 数字输入框。
ALLOCATION_AMOUNT_BUTTON = Button(
    area=(),
    color=(),
    button=(459, 218, 544, 261),
    name='ALLOCATION_AMOUNT_BUTTON',
)

# 数量有效时出现的红色“出发”按钮。
ALLOCATION_DEPART_BUTTON = TextCheck(
    area=(921, 592, 1068, 647),
    color=(),
    button=(921, 592, 1068, 647),
    key='controls/allocation_depart_button',
    name='ALLOCATION_DEPART_BUTTON',
)

# 负责人页面左侧竖排标题。
ALLOCATION_ASSIGNEE_CHECK = TextCheck(
    area=(207, 115, 320, 486),
    color=(),
    button=(207, 115, 320, 486),
    key='post_station/characters',
    name='ALLOCATION_ASSIGNEE_CHECK',
)

# 不派遣负责人，直接开始运输。
ALLOCATION_DIRECT_START_BUTTON = TextCheck(
    # 仅认完整的“直接开始”，点击仍在文字卡片内部。
    area=(509, 124, 650, 168),
    color=(),
    button=(485, 110, 680, 215),
    key='controls/allocation_direct_start_button',
    name='ALLOCATION_DIRECT_START_BUTTON',
)


# ============================================================
# Jiangnan building search
# ============================================================

# 城市印章面板中的“地基”。选择后按钮底色会由红色变成白色。
FOUNDATION_BUTTON = Button(
    area=(291, 253, 368, 389),
    color=(),
    # Click inside the visible 地基 tile, away from its right edge. The old
    # 338..371 box landed at x=357..360 outside the tile in 江宁县.
    button=(302, 277, 338, 365),
    name='FOUNDATION_BUTTON',
)

BUILDING_SEARCH_PAGE_CHECK = TextCheck(
    area=(207, 65, 318, 255),
    color=(),
    button=(207, 65, 318, 255),
    key='titles/building_search_page_check',
    name='BUILDING_SEARCH_PAGE_CHECK',
)

BUILDING_SEARCH_INPUT = Button(
    area=(),
    color=(),
    button=(660, 72, 922, 108),
    name='BUILDING_SEARCH_INPUT',
)

# 搜索框已有内容时出现的红色叉号，用于避免上一次搜索内容被继续追加。
BUILDING_SEARCH_CLEAR_BUTTON = IconCheck(
    area=(939, 77, 968, 105),
    color=(),
    button=(937, 72, 970, 107),
    icon='search_clear',
    name='BUILDING_SEARCH_CLEAR_BUTTON',
)

BUILDING_SEARCH_BUTTON = TextCheck(
    area=(990, 68, 1088, 114),
    color=(),
    button=(990, 68, 1088, 114),
    key='controls/building_search_button',
    name='BUILDING_SEARCH_BUTTON',
)

BUILDING_FIRST_RESULT = Button(
    area=(),
    color=(),
    # 搜索结果的名称条仅用于显示，不响应点击。点击建筑图片中心的小范围，
    # 避免 ALAS 的随机落点落入卡片空白处。
    button=(390, 210, 410, 230),
    name='BUILDING_FIRST_RESULT',
)

# 点击居民事件标记后，核对民宅面板左侧固定标题。
RESIDENCE_PANEL_CHECK = TextCheck(
    area=(202, 70, 330, 220),
    color=(),
    button=(202, 70, 330, 220),
    key='titles/residence_panel_check',
    name='RESIDENCE_PANEL_CHECK',
)

FARM_IDLE_CHECK = TextCheck(
    area=(204, 65, 330, 220),
    color=(),
    button=(204, 65, 330, 220),
    key='titles/farm_idle_check',
    name='FARM_IDLE_CHECK',
)

FARM_WORKING_CHECK = TextCheck(
    area=(500, 132, 775, 198),
    color=(),
    button=(500, 132, 775, 198),
    key='controls/farm_working_check',
    name='FARM_WORKING_CHECK',
)

# 通用生产建筑详情页的“介绍”按钮。建筑名称不同，但这个按钮及其
# 相对位置一致，可用于确认空闲生产面板。
PRODUCTION_RESIDENT_DETAIL_CHECK = TextCheck(
    area=(791, 55, 1079, 187), color=(), button=(791, 55, 1079, 187),
    key='controls/production_resident_detail_check',
    name='PRODUCTION_RESIDENT_DETAIL_CHECK',
)

PRODUCTION_IDLE_CHECK = TextCheck(
    area=(202, 515, 308, 565),
    color=(),
    button=(202, 515, 308, 565),
    key='controls/production_idle_check',
    name='PRODUCTION_IDLE_CHECK',
)

# 通用生产加速弹窗的“立即完成”按钮，标题会随建筑变化，因此不取标题。
PRODUCTION_WORKING_CHECK = TextCheck(
    area=(385, 385, 535, 450),
    color=(),
    button=(385, 385, 535, 450),
    key='controls/production_working_check',
    name='PRODUCTION_WORKING_CHECK',
)


# ============================================================
# Jiangnan harvest
# ============================================================

DISCARD_PROMPT_CHECK = TextCheck(
    area=(584, 166, 699, 225),
    color=(),
    button=(340, 91, 961, 628),
    key='production/harvest/discard_prompt',
    name='DISCARD_PROMPT_CHECK',
)

HARVEST_CANCEL_BUTTON = Button(
    area=(),
    color=(),
    button=(408, 478, 612, 539),
    name='HARVEST_CANCEL_BUTTON',
)

HARVEST_DISCARD_BUTTON = Button(
    area=(),
    color=(),
    button=(670, 478, 875, 539),
    name='HARVEST_DISCARD_BUTTON',
)


# ============================================================
# Jiangnan transport completion
# ============================================================

TRANSPORT_ARRIVAL_PROMPT_CHECK = TextCheck(
    area=(584, 166, 699, 225),
    color=(),
    button=(312, 86, 971, 633),
    key='controls/transport_arrival_prompt_check',
    name='TRANSPORT_ARRIVAL_PROMPT_CHECK',
)

TRANSPORT_GO_BUTTON = Button(
    area=(),
    color=(),
    button=(669, 478, 875, 539),
    name='TRANSPORT_GO_BUTTON',
)

TRANSPORT_GO_LABEL_CHECK = TextCheck(
    area=(734, 490, 809, 523),
    color=(),
    button=(734, 490, 809, 523),
    key='controls/transport_go_label_check',
    name='TRANSPORT_GO_LABEL_CHECK',
)

# ============================================================
# Jiangnan tax office
# ============================================================
# 所有坐标基于 1280x720 完整截图。
# area 用于识别，button 用于点击。
# 不需要额外保存裁切后的模板图片。

# 图3：空闲税课司左侧的竖排标题。
TAX_IDLE_CHECK = TextCheck(
    area=(215, 67, 305, 290),
    color=(),
    button=(215, 67, 305, 290),
    key='titles/tax_idle_check',
    name='TAX_IDLE_CHECK',
)

# 图2：工作中界面的固定说明文字。
# 不使用会变化的剩余时间。
TAX_WORKING_CHECK = TextCheck(
    area=(495, 420, 790, 452),
    color=(),
    button=(495, 420, 790, 452),
    key='controls/tax_working_check',
    name='TAX_WORKING_CHECK',
)

TAX_REMAINING_TIME = Button(
    # 给首尾数字留出额外边距；原区域左侧只有约 9px，面板发生
    # 轻微锚点偏移时会把小时数字裁掉。
    area=(660, 245, 900, 302),
    color=(),
    button=(660, 245, 900, 302),
    name='TAX_REMAINING_TIME',
)

# 图3：只取一把锁作为模板。
# 后续在二、三、四级各自的区域中匹配同一把锁。
TAX_LEVEL_LOCK_CHECK = IconCheck(
    area=(799, 185, 856, 228),
    color=(),
    button=(799, 185, 856, 228),
    icon='tax_lock',
    name='TAX_LEVEL_LOCK_CHECK',
)

# 各等级的锁定图标搜索区域。
TAX_LEVEL_LOCK_AREAS = {
    2: (785, 170, 875, 245),
    3: (408, 385, 495, 455),
    4: (785, 385, 875, 455),
}

# 各等级工作卡片内部的安全点击区域。
# 不包含右下角“升级”按钮。
TAX_LEVEL_BUTTONS = {
    1: Button(
        area=(),
        color=(),
        button=(485, 175, 555, 225),
        name='TAX_LEVEL_1',
    ),
    2: Button(
        area=(),
        color=(),
        button=(875, 175, 945, 225),
        name='TAX_LEVEL_2',
    ),
    3: Button(
        area=(),
        color=(),
        button=(495, 390, 565, 440),
        name='TAX_LEVEL_3',
    ),
    4: Button(
        area=(),
        color=(),
        button=(875, 390, 945, 440),
        name='TAX_LEVEL_4',
    ),
}


# Yingtian inn: separate controls from both city and canal navigation.
INN_CRAFT_CHECK = TextCheck(
    area=(922, 659, 980, 695), color=(), button=(922, 659, 980, 695),
    key='controls/inn_craft_check', name='INN_CRAFT_CHECK',
)
INN_SPICE_CHECK = TextCheck(
    area=(1010, 659, 1069, 695), color=(), button=(1010, 659, 1069, 695),
    key='controls/inn_spice_check', name='INN_SPICE_CHECK',
)
INN_EXIT_BUTTON = IconCheck(
    area=(1192, 582, 1249, 641), color=(), button=(1194, 589, 1247, 690),
    icon='inn_exit', name='INN_EXIT_BUTTON',
)
INN_EXIT_CONFIRM_CHECK = TextCheck(
    area=(385, 326, 831, 362), color=(), button=(385, 326, 831, 362),
    key='controls/inn_exit_confirm_check', name='INN_EXIT_CONFIRM_CHECK',
)
INN_EXIT_CONFIRM_BUTTON = TextCheck(
    area=(735, 492, 809, 525), color=(), button=(694, 490, 850, 526),
    key='controls/inn_exit_confirm_button', name='INN_EXIT_CONFIRM_BUTTON',
)
