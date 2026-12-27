import json
import re
import time
from datetime import datetime, timedelta
from module.jiangnan.production.production_state import (
    cached_production_group, production_record_pending, production_next_run,
    production_city_group, production_should_yield_to_dock,
)
from pathlib import Path

import cv2
from filelock import FileLock

from module.base.button import Button
from module.base.template_peak import template_peak
from module.jiangnan.core.city_metadata import CITY_KEY_TO_NAME
from module.jiangnan.assets import PRODUCTION_IDLE_CHECK
from module.jiangnan.production.farm_production import JiangnanFarmProduction
from module.jiangnan.logistics.inventory_state import ALL_RESOURCES, JiangnanInventoryState
from module.logger import logger
from module.jiangnan.recognition.ocr import Ocr, RegionOcr
from module.jiangnan.production.production_panel import production_title_strip


class JiangnanProduction(JiangnanFarmProduction):
    """逐城管理农田以外的生产设施。"""

    TASK = 'JiangnanProduction'
    STATE_FILE = Path('jiangnan_production_state.json')
    READ_WORKING_DURATION = True
    DEFAULT_PRIORITY = ('rich', 'many', 'some', 'little')
    PRODUCTION_CITIES = CITY_KEY_TO_NAME

    # 顺序同时用于 UI 默认值、扫描顺序和状态输出。
    FACILITIES = (
        ('餐馆', '菜肴'),
        ('林场', '原木'),
        ('鱼塘', '肉类'),
        ('锯木厂', '木板'),
        ('造纸厂', '纸'),
        ('棉花田', '棉花'),
        ('织布坊', '布'),
        ('裁缝铺', '成衣'),
        ('黏土矿', '黏土'),
        ('瓷窑', '瓷器'),
        ('烧炭厂', '木炭'),
        ('草药田', '草药'),
        ('炼丹炉', '丹丸'),
        ('桐油种植园', '桐油'),
        ('油纸厂', '油纸'),
        ('制伞坊', '油纸伞'),
        ('云锦织坊', '云锦'),
        ('漆树林', '生漆'),
        ('漆器作坊', '漆器'),
        ('螺钿漆坊', '螺钿'),
        ('菱角池塘', '蔬菜'),
        ('养蚕场', '蚕丝'),
        ('丝织坊', '丝绸'),
        ('绣坊', '刺绣'),
        ('养鸭场', '肉类'),
        ('铁矿场', '铁矿'),
        ('冶铁工坊', '铁板'),
        ('兵器工坊', '兵器'),
        ('花簪制坊', '花簪'),
        ('铜矿', '铜板'),
        ('竹林', '竹子'),
        ('茶园', '茶叶'),
        ('折扇作坊', '折扇'),
        ('团扇作坊', '团扇'),
        ('蟹塘', '肉类'),
        ('煮盐场', '盐'),
        ('标布作坊', '标布'),
        ('制鞋坊', '布鞋'),
        ('油菜花田', '蔬菜'),
        ('养猪场', '肉类'),
        ('徽墨作坊', '徽墨'),
        ('澄纸作坊', '澄纸'),
        ('歙砚作坊', '歙砚'),
        ('汪笔作坊', '汪笔'),
        ('采石场', '歙石'),
        ('海月池塘', '海月'),
        ('明瓦制坊', '明瓦'),
        ('铜镜厂', '铜镜'),
        ('玉器工坊', '玉器'),
        ('香粉厂', '香粉'),
        ('酒曲田', '酒曲'),
        ('越瓷窑', '越瓷'),
        ('羊圈', '羊毛'),
        ('乌毡帽厂', '乌毡帽'),
        ('渔船', '渔获'),
        ('鱼干坊', '鱼干'),
        ('苎麻田', '苎麻'),
        ('织网工坊', '渔网'),
        ('印刷厂', '年历'),
        ('琥珀酒坊', '白醪酒'),
        ('珍馐食肆', '梅干菜'),
        ('琳琅商铺', '油灯'),
        ('锦绣饰坊', '香囊'),
        ('绫罗鞋行', '木板鞋'),
        ('玉冠帽坊', '斗笠'),
        ('子衿衣阁', '深衣'),
        ('特产铺', '茶油'),
        ('雕刻行', '木雕'),
        ('改良农田', '蔬菜'),
    )
    FACILITY_RESOURCES = dict(FACILITIES)
    # 生产面板中仓库物资图标从左到右的稳定顺序。数值仍读取当前
    # 游戏界面，不能把攻略中的数值写死，因为不同城市的同名建筑
    # 可能使用不同配方（例如苏州餐馆）。未列物资表示只消耗铜钱。
    FACILITY_INPUT_RESOURCES = {
        '餐馆': ('蔬菜', '肉类'),
        '林场': (),
        '鱼塘': (),
        '锯木厂': ('菜肴', '原木'),
        '造纸厂': ('菜肴', '原木', '木板'),
        '棉花田': (),
        '织布坊': ('菜肴', '棉花'),
        '裁缝铺': ('菜肴', '布'),
        '黏土矿': ('菜肴',),
        '瓷窑': ('菜肴', '黏土'),
        '烧炭厂': ('菜肴', '原木'),
        '草药田': (),
        '炼丹炉': ('菜肴', '草药', '木炭'),
        '桐油种植园': ('菜肴',),
        '油纸厂': ('菜肴', '桐油'),
        '制伞坊': ('菜肴', '木板', '油纸'),
        '云锦织坊': ('菜肴', '布', '丝绸'),
        '漆树林': ('菜肴',),
        '漆器作坊': ('木板', '生漆'),
        '螺钿漆坊': ('菜肴', '漆器'),
        '菱角池塘': (),
        '养蚕场': (),
        '丝织坊': ('菜肴', '蚕丝'),
        '绣坊': ('菜肴', '丝绸'),
        '养鸭场': (),
        '铁矿场': ('菜肴',),
        '冶铁工坊': ('菜肴', '铁矿', '原木'),
        '兵器工坊': ('菜肴', '铁板', '原木'),
        '花簪制坊': ('菜肴', '铁板', '玉石'),
        '铜矿': ('菜肴',),
        '竹林': (),
        '茶园': ('菜肴',),
        '折扇作坊': ('竹子', '纸'),
        '团扇作坊': ('竹子', '丝绸'),
        '蟹塘': ('菜肴',),
        '煮盐场': ('菜肴',),
        '标布作坊': ('菜肴', '黑核棉'),
        '制鞋坊': ('菜肴', '标布'),
        '油菜花田': (),
        '养猪场': (),
        '徽墨作坊': ('木炭',),
        '澄纸作坊': ('纸',),
        '歙砚作坊': ('歙石',),
        '汪笔作坊': ('竹子',),
        '采石场': (),
        '海月池塘': ('渔获',),
        '明瓦制坊': ('海月', '竹子'),
        '铜镜厂': ('铜板',),
        '玉器工坊': ('菜肴', '玉石'),
        '香粉厂': ('粟米',),  # 花瓣归各厂宿舍，粟米来自城市仓库。
        '酒曲田': ('菜肴',),
        '越瓷窑': ('菜肴', '黏土'),
        '羊圈': (),
        '乌毡帽厂': ('羊毛',),
        '渔船': (),
        '鱼干坊': ('渔获',),
        '苎麻田': (),
        '织网工坊': ('苎麻',),
        '印刷厂': (),
        '琥珀酒坊': (),
        '珍馐食肆': (),
        '琳琅商铺': (),
        '锦绣饰坊': (),
        '绫罗鞋行': (),
        '玉冠帽坊': (),
        '子衿衣阁': (),
        # 多产物建筑会在 JiangnanMultiProductProduction 中按选中
        # 的产物覆盖这三个占位映射。
        '特产铺': (),
        '雕刻行': (),
        '改良农田': (),
    }
    # 采集类建筑和餐馆的行内有铜钱；制造类配方通常没有铜钱。
    # 该集合只决定跳过多少个非仓库数字，实际消耗量始终 OCR。
    COIN_COST_FACILITIES = {
        '餐馆', '林场', '鱼塘', '棉花田', '黏土矿', '草药田',
        '桐油种植园', '漆树林', '菱角池塘', '养蚕场', '养鸭场',
        '铁矿场', '铜矿', '采石场',
        '竹林', '茶园', '蟹塘',
        '油菜花田', '养猪场', '改良农田',
        '酒曲田', '越瓷窑', '羊圈', '乌毡帽厂',
        '渔船', '鱼干坊', '苎麻田', '织网工坊', '海月池塘', '明瓦制坊',
    }
    COMPLETE_COST_FACILITIES = {'海月池塘', '明瓦制坊'}
    # 徽州部分作坊成本行末尾还有金箔。金箔不是仓库物资，读取库存
    # 成本时必须从尾部跳过，不能误记成最后一种原料。
    FACILITY_COST_SUFFIXES = {
        '汪笔作坊': 1,
        '徽墨作坊': 1,
        '澄纸作坊': 1,
        '歙砚作坊': 1,
    }
    TASK_FACILITIES = {
        'JiangnanRestaurantProduction': '餐馆',
        'JiangnanLoggingCampProduction': '林场',
        'JiangnanFishPondProduction': '鱼塘',
        'JiangnanSawmillProduction': '锯木厂',
        'JiangnanPaperMillProduction': '造纸厂',
        'JiangnanCottonFieldProduction': '棉花田',
        'JiangnanWeavingWorkshopProduction': '织布坊',
        'JiangnanTailorShopProduction': '裁缝铺',
        'JiangnanClayMineProduction': '黏土矿',
        'JiangnanPorcelainKilnProduction': '瓷窑',
        'JiangnanCharcoalKilnProduction': '烧炭厂',
        'JiangnanHerbFieldProduction': '草药田',
        'JiangnanAlchemyFurnaceProduction': '炼丹炉',
        'JiangnanTungOilPlantationProduction': '桐油种植园',
        'JiangnanOilPaperWorkshopProduction': '油纸厂',
        'JiangnanUmbrellaWorkshopProduction': '制伞坊',
        'JiangnanBrocadeWorkshopProduction': '云锦织坊',
        'JiangnanLacquerForestProduction': '漆树林',
        'JiangnanLacquerWorkshopProduction': '漆器作坊',
        'JiangnanMotherOfPearlWorkshopProduction': '螺钿漆坊',
        'JiangnanWaterCaltropPondProduction': '菱角池塘',
        'JiangnanSilkwormFarmProduction': '养蚕场',
        'JiangnanSilkWorkshopProduction': '丝织坊',
        'JiangnanEmbroideryWorkshopProduction': '绣坊',
        'JiangnanDuckFarmProduction': '养鸭场',
        'JiangnanIronMineProduction': '铁矿场',
        'JiangnanIronWorkshopProduction': '冶铁工坊',
        'JiangnanWeaponWorkshopProduction': '兵器工坊',
        'JiangnanHairpinWorkshopProduction': '花簪制坊',
        'JiangnanCopperMineProduction': '铜矿',
        'JiangnanBambooForestProduction': '竹林',
        'JiangnanTeaGardenProduction': '茶园',
        'JiangnanFoldingFanWorkshopProduction': '折扇作坊',
        'JiangnanRoundFanWorkshopProduction': '团扇作坊',
        'JiangnanCrabPondProduction': '蟹塘',
        'JiangnanSaltFieldProduction': '煮盐场',
        'JiangnanStandardClothWorkshopProduction': '标布作坊',
        'JiangnanShoeWorkshopProduction': '制鞋坊',
        'JiangnanRapeseedFieldProduction': '油菜花田',
        'JiangnanPigFarmProduction': '养猪场',
        'JiangnanInkWorkshopProduction': '徽墨作坊',
        'JiangnanChengPaperWorkshopProduction': '澄纸作坊',
        'JiangnanSheInkstoneWorkshopProduction': '歙砚作坊',
        'JiangnanWangBrushWorkshopProduction': '汪笔作坊',
        'JiangnanQuarryProduction': '采石场',
        'JiangnanSeaMoonPondProduction': '海月池塘',
        'JiangnanMingTileWorkshopProduction': '明瓦制坊',
        'JiangnanCopperMirrorFactoryProduction': '铜镜厂',
        'JiangnanJadeWorkshopProduction': '玉器工坊',
        'JiangnanFragrancePowderFactoryProduction': '香粉厂',
        'JiangnanWineYeastFieldProduction': '酒曲田',
        'JiangnanYuePorcelainKilnProduction': '越瓷窑',
        'JiangnanSheepPenProduction': '羊圈',
        'JiangnanBlackFeltHatFactoryProduction': '乌毡帽厂',
        'JiangnanFishingBoatProduction': '渔船',
        'JiangnanDriedFishWorkshopProduction': '鱼干坊',
        'JiangnanRamieFieldProduction': '苎麻田',
        'JiangnanNetWeavingWorkshopProduction': '织网工坊',
    }

    OPTION_NAME = {
        'little': '少许',
        'some': '一些',
        'many': '许多',
        'rich': '丰厚',
    }
    # OCR 失败时使用游戏常见基础值；正常启动前会以当前面板 OCR 为准。
    LEVEL_AMOUNT = {1: 75, 2: 150, 3: 225, 4: 300}
    LEVEL_DURATION = {
        1: timedelta(minutes=3),
        2: timedelta(minutes=30),
        3: timedelta(hours=1),
        4: timedelta(hours=1, minutes=30),
    }
    OPTION_AMOUNT_AREAS = {
        # 只截取第一个黑色“+基础产量”，避开后方绿色人物加成。
        1: (445, 157, 510, 198),
        2: (820, 157, 900, 198),
        3: (445, 365, 515, 405),
        4: (820, 365, 900, 405),
    }
    OPTION_TIME_AREAS = {
        1: (475, 200, 665, 245),
        2: (850, 200, 1045, 245),
        3: (475, 408, 665, 455),
        4: (845, 408, 1055, 455),
    }
    OPTION_COST_AREAS = {
        1: (330, 245, 710, 300),
        2: (715, 245, 1090, 300),
        3: (330, 455, 710, 510),
        4: (715, 455, 1090, 510),
    }

    PRINTING_TAB_AREA = (208, 602, 302, 648)
    PRINTING_OPTION_AREAS = {
        'OPTION_AMOUNT_AREAS': {
            1: (470, 218, 534, 255), 2: (852, 218, 919, 255),
            3: (470, 440, 534, 478), 4: (852, 440, 927, 478),
        },
        'OPTION_TIME_AREAS': {
            1: (473, 280, 712, 328), 2: (858, 280, 1097, 328),
            3: (473, 501, 712, 552), 4: (858, 501, 1097, 552),
        },
        'LEVEL_BUTTONS': {
            1: (352, 220, 468, 253), 2: (735, 220, 850, 253),
            3: (352, 442, 468, 477), 4: (735, 442, 850, 477),
        },
    }

    def _printing_view(self):
        image = getattr(self.device, 'image', None)
        if image is None or image.shape[:2] != (720, 1280):
            return None
        x1, y1, x2, y2 = self.PRINTING_TAB_AREA
        left, top = x1 - 36, y1 - 26
        from module.jiangnan.recognition.text import center, locate_many
        boxes = locate_many(image, [('production/printing/production_tab_' + suffix,
                                     (left, top, x2+36, y2+26)) for suffix in ('selected', 'unselected')])
        if sum(bool(box) for box in boxes) == 1:
            x, y = center(boxes[0] or boxes[1])
            self._printing_tab_button = (x - 10, y - 6, x + 10, y + 6)
            return 'production' if boxes[0] else 'info'
        # The frame corner is shared with the story page. Check the actual
        # product and its distinct ingredients before giving up on the tab.
        from module.jiangnan.production.item_icons import product_at, material_hits
        powder = self.facility == '香粉厂'
        products = ('香粉',) if powder else ('经书', '年历')
        ingredients = ('粟米', '花瓣') if powder else ('纸', '油墨', '雕版')
        if product_at(image, 1, products, 372, factory=True) in products:
            hits = material_hits(image[372:410, 330:710], ingredients)
            if tuple(hit.name for hit in hits) == ingredients:
                return 'production'
        # Confirm a low-contrast tab on two crops. The caller rechecks the panel.
        from module.jiangnan.recognition.text import read_lines
        tabs = [image[y1:y2, x1:x2], image[y1+2:y2-2, x1+4:x2-4]]
        labels = read_lines(tabs, {'生产'}, minimum=.94)
        if [word for word, _ in labels] == ['生产', '生产']:
            self._printing_tab_button = (245, 619, 265, 631)
            return 'info'
        return None

    def _switch_factory_tab(self, name):
        # Don't tap a second time while a previous tab change is animating.
        if time.monotonic() - getattr(self, '_factory_tab_clicked', -10.) < 1.2:
            return None
        area = self._printing_tab_button
        self.device.click(Button(area=area, color=(), button=area, name=name))
        self._factory_tab_clicked = time.monotonic()
        self.device.sleep(.45)
        self.device.screenshot()
        return self._printing_view()

    def _printing_text(self, area, name):
        button = Button(area=area, color=(), button=area, name=name)
        return str(Ocr(button, lang='cnocr', name=name).ocr(self.device.image))

    def __init__(
        self, config, device=None, task=None, path=None,
        facility=None, task_name=None,
    ):
        resolved_task = task_name or getattr(config, 'command', None) or task
        if resolved_task in self.TASK_FACILITIES:
            self.TASK = resolved_task
            facility = self.TASK_FACILITIES[resolved_task]
        if facility not in self.FACILITY_RESOURCES:
            raise ValueError(
                f'Unknown Jiangnan production facility: {facility!r}; '
                f'task={resolved_task!r}'
            )
        self.facility = facility
        self.resource = self.FACILITY_RESOURCES[facility]
        super().__init__(
            config=config,
            device=device,
            task=task,
            path=path or self.STATE_FILE,
        )
        if facility == '香粉厂':
            for attr, areas in self.PRINTING_OPTION_AREAS.items():
                setattr(self, attr, dict(areas))
        self.option_amount_ocr = {
            level: RegionOcr(area, f'PRODUCTION_AMOUNT_{level}')
            for level, area in self.OPTION_AMOUNT_AREAS.items()
        }
        self.option_time_ocr = {
            level: RegionOcr(area, f'PRODUCTION_TIME_{level}')
            for level, area in self.OPTION_TIME_AREAS.items()
        }
        self.working_time_ocr = RegionOcr(
            self.FARM_WORKING_TIME_AREA, 'PRODUCTION_WORKING_TIME_OCR'
        )
        self._last_production_target = None
        self._last_production_map_frame = None

    def _is_unexpected_story_panel(self):
        """识别误点地图装饰后打开的建筑介绍页。"""
        image = getattr(self.device, 'image', None)
        if image is None or image.shape[0] < 124 or image.shape[1] < 192:
            return False
        region = cv2.cvtColor(image[27:124, 157:192], cv2.COLOR_RGB2GRAY)
        from module.jiangnan.recognition.icon_library import ui_icon
        reference = cv2.cvtColor(ui_icon('story_panel_corner'), cv2.COLOR_RGB2GRAY)
        score = cv2.minMaxLoc(cv2.matchTemplate(
            region, reference, cv2.TM_CCOEFF_NORMED,
        ))[1]
        return score >= 0.92

    def _read_resource_shortage(self, expected_resources=None):
        """Infer stock only when a known recipe explains the displayed deficit.

        The red number is the missing amount, not current inventory. A popup
        without a matching recipe still blocks production, but cannot safely
        update warehouse stock.
        """
        expected_amounts = {
            JiangnanInventoryState.normalize_resource(resource): int(amount)
            for resource, amount in dict(expected_resources or {}).items()
            if isinstance(amount, (int, float)) and amount > 0
        }
        expected = tuple(expected_amounts)
        image = self.device.image
        header_area = (330, 65, 700, 125)
        if getattr(self, 'REUSE_SHORTAGE_HEADER_ON_MAP', False):
            # The route supplies the map frame just before opening this field.
            # An identical title area cannot contain a new shortage heading.
            before = getattr(self, '_last_production_map_frame', None)
            if before is not None and before.shape == image.shape:
                hx1, hy1, hx2, hy2 = header_area
                if (image.shape[0] >= hy2 and image.shape[1] >= hx2
                        and cv2.norm(image[hy1:hy2, hx1:hx2],
                                     before[hy1:hy2, hx1:hx2], cv2.NORM_INF) == 0):
                    return None
        # On a live device, reject unrelated screens before scanning any icons.
        if getattr(self.device, 'screenshot_captured_at', None) is not None:
            header = re.sub(r'\s+', '', str(RegionOcr(header_area, 'PRODUCTION_SHORTAGE_HEADER').ocr(image)))
            if '缺少' not in header or '资源' not in header:
                return None

        from module.jiangnan.production.item_icons import shortage_items
        items = shortage_items(image, expected) if expected else []
        count_buttons = []
        name_buttons = []
        for index, (center_x, _) in enumerate(items):
            count_area = (max(330, center_x-58), 260, min(1080, center_x+58), 306)
            count_buttons.append(Button(
                area=count_area, color=(), button=count_area,
                name=f'PRODUCTION_SHORTAGE_COUNT_{index + 1}',
            ))

            name_area = (
                max(330, center_x - 85), 125,
                min(1080, center_x + 85), 185,
            )
            name_buttons.append(Button(
                area=name_area, color=(), button=name_area,
                name=f'PRODUCTION_SHORTAGE_NAME_{index + 1}',
            ))

        # 标题、全部物资名称和全部数量都来自同一张弹窗。使用一个通用
        # 中文 OCR 批次读取，数字在本地提取，避免按字段启动三轮推理。
        header_button = Button(
            area=header_area, color=(), button=header_area,
            name='PRODUCTION_SHORTAGE_HEADER',
        )
        raw_values = Ocr(
            [header_button] + name_buttons + count_buttons,
            lang='cnocr',
            name='PRODUCTION_SHORTAGE_BATCH',
        ).ocr(image)
        if not isinstance(raw_values, list):
            raw_values = [raw_values]
        raw_values.extend(
            [''] * (1 + len(name_buttons) + len(count_buttons) - len(raw_values))
        )
        header = re.sub(r'\s+', '', str(raw_values[0]))
        if '缺少' not in header or '资源' not in header:
            return None
        names = raw_values[1:1 + len(name_buttons)]
        counts = raw_values[1 + len(name_buttons):]

        readings = {}
        for index, (count, raw_name) in enumerate(zip(counts, names)):
            digits = str(count).strip()
            if not digits.isdecimal():
                continue
            count = int(digits)
            name = JiangnanInventoryState.normalize_resource(raw_name)
            observed = items[index][1]
            if not observed or (name in ALL_RESOURCES and observed != name):
                continue
            name = observed
            if name in expected_amounts and count <= expected_amounts[name]:
                readings[name] = expected_amounts[name] - count
                logger.info(
                    f'Production shortage implies live stock: {name} '
                    f'{expected_amounts[name]} required - {count} missing '
                    f'= {readings[name]}'
                )
            elif name in expected or (not expected and name in ALL_RESOURCES):
                logger.info(
                    f'Production shortage without known requirement: '
                    f'{name} missing={count}; keep warehouse stock unchanged'
                )
            else:
                logger.warning(
                    f'Ignore unidentified shortage item: name={name!r}, '
                    f'count={count}, expected={expected}'
                )

        logger.attr('ProductionShortageInventory', readings)
        # Header recognition alone is enough to prove this is the blocking
        # popup.  Keep a truthy unknown marker so the caller still closes it;
        # unreadable numbers leave the existing inventory unchanged.
        return readings or {
            resource: -1 for resource in expected
        } or {'未知物资': -1}

    def _load_state(self):
        try:
            with self.path.open('r', encoding='utf-8') as stream:
                data = json.load(stream)
            if isinstance(data, dict):
                data.setdefault('cities', {})
                return data
        except FileNotFoundError:
            pass
        except Exception as exc:
            logger.warning(f'Unable to read Jiangnan production state: {exc}')
        return {'version': 1, 'cities': {}}

    @staticmethod
    def parse_search_result(text, building_name=None):
        text = re.sub(r'\s+', '', str(text))
        name = re.escape(str(building_name or ''))
        matched = re.search(
            # cnocr 偶尔会漏掉建筑等级后的“级”（实机菱角池塘为
            # “4菱角池塘(3)”）。建筑名仍要求完整一致，因此允许省略
            # 这个单字不会把相似建筑当成目标。
            rf'([12345一二三四五])级?{name}(?:\D*(\d+)\D*)?$', text
        )
        if not matched:
            # 这些设施的搜索卡片省略等级，仅保留名称和实例数。
            if building_name in ('改良农田', '特产铺', '雕刻行', '印刷厂', '香粉厂'):
                ungraded = re.fullmatch(rf'{name}(?:[（(]?(\d+)[）)]?)?', text)
                if ungraded:
                    return (4 if building_name == '改良农田' else 0), int(ungraded.group(1) or 1)
            return None, None
        levels = {'一': 1, '二': 2, '三': 3, '四': 4, '五': 5}
        return int(levels.get(matched.group(1), matched.group(1))), int(
            matched.group(2) or 1
        )

    def _production_key(self, city_key, field):
        group = production_city_group(self.TASK, city_key)
        return f'{self.TASK}.{group}.{field}'

    def _production_priority(self, city=None, field_prefix='Priority'):
        city_key = next(
            (key for key, name in CITY_KEY_TO_NAME.items() if name == city),
            None,
        )
        priority = []
        for index in range(1, 5):
            key = (
                self._production_key(
                    city_key, f'{field_prefix}{index}'
                )
                if city_key is not None
                else f'{self.TASK}.ProductionPriority.Priority{index}'
            )
            value = str(self._facility_setting(
                f'{field_prefix}{index}', key, self.DEFAULT_PRIORITY[index - 1],
            ))
            # 徽州餐馆第四档是特殊菜品“问政山竹”，不产出仓库菜肴。
            # 旧默认/批量设置会把 rich 放在首位，不能交给通用菜肴
            # 流程开工、扣原料并登记菜肴入库；只继续已配置的普通档位。
            if (self.facility == '餐馆' and city_key == 'huizhoufu'
                    and value == 'rich'):
                logger.info('Skip Huizhou restaurant special dish: rich; '
                            'ordinary dish production only')
                continue
            if value in self.OPTION_LEVEL and value not in priority:
                priority.append(value)
        return priority

    def _result_validator(self, building_name):
        return lambda value: self.parse_search_result(
            value, building_name
        )[0] is not None

    def _production_panel_matches(self):
        """Never apply a searched facility's recipe to its neighbour's panel."""
        if self.facility == '香粉厂':
            from module.jiangnan.production.item_icons import product_at
            return (self._printing_view() == 'production'
                    and product_at(self.device.image, 1, ('香粉',), 372, factory=True) == '香粉')
        for attempt in range(2):
            if attempt:
                self.device.sleep(.3)
                self.device.screenshot()
            if self.facility == '印刷厂' and hasattr(self, '_printing_product'):
                # The warehouse title persists while sliding back to the recipe.
                if self._printing_product() in ('年历', '经书'):
                    self._production_panel_identity_failed = False
                    return True
                continue
            strip = production_title_strip(self.device.image)
            title = ''
            if strip is not None:
                reader = RegionOcr((0, 0, strip.shape[1], strip.shape[0]),
                                     'PRODUCTION_FACILITY_TITLE')
                title = re.sub(r'\s+', '', str(reader.ocr(strip)))
            logger.attr('ProductionFacilityIdentity', f'{self.facility} -> {title}')
            family_title = self.facility in ('特产铺', '雕刻行') and re.fullmatch(
                rf'[\u4e00-\u9fff]氏{self.facility}', title,
            )
            if title == self.facility or family_title:
                from module.jiangnan.production.manual_groups import ROUTE_GROUPS
                if (getattr(self, '_manual_production_city', None), self.facility) in ROUTE_GROUPS:
                    from module.jiangnan.production.songjiang_crab_map import level_one_panel
                    if level_one_panel(self.device.image):
                        logger.info(f'{self.facility} 为一级专用设施，跳过普通生产')
                        self._production_panel_identity_failed = True
                        return False
                self._production_panel_identity_failed = False
                return True
        self._production_panel_identity_failed = True
        logger.warning(f'Production facility identity unconfirmed: expected={self.facility}, '
                       f'observed={title!r}; skip panel')
        self.save_abnormal_screenshot('production_facility_mismatch')
        return False

    def _panel_state(self):
        if getattr(self, 'facility', None) == '香粉厂':
            view = self._printing_view()
            if view == 'info':
                if '香粉厂' not in self._printing_text((643, 85, 779, 125), 'POWDER_HEADER'):
                    return None, None
                view = self._switch_factory_tab('POWDER_PRODUCTION_TAB')
            if view == 'production':
                if self._production_panel_matches():
                    return 'idle', None
                return None, None
        speed_role = self._speed_popup_role()
        if speed_role == 'unknown':
            return None, None
        if speed_role is not None:
            if not self.READ_WORKING_DURATION:
                return speed_role, None
            text = self._ocr_text(self.working_time_ocr, self.device.image)
            duration = self.parse_duration(text)
            if speed_role == 'upgrading':
                logger.attr('ProductionUpgradeTimeText', text)
                if duration is not None and duration > timedelta(0):
                    return 'upgrading', duration
                return None, None
            logger.attr('ProductionWorkingTimeText', text)
            return 'working', duration
        if self.appear(PRODUCTION_IDLE_CHECK, offset=(5, 5), similarity=0.80):
            if not self._production_panel_matches():
                return None, None
            return 'idle', None
        return None, None

    def _open_current_production(self, timeout=9, target=None, verify_started=False):
        self._production_panel_identity_failed = False
        self._last_production_force_button = None
        self._harvest_complete_reference = None
        self.device.screenshot()
        navigation_buttons = self._find_navigation_buttons() if target is None else ()
        if target is None and len(navigation_buttons) < 2:
            # “上一个/下一个”按钮只在切换同类建筑时必需。首个建筑
            # 已由搜索箭头明确定位，按钮颜色受城市滤镜影响时仍应继续
            # 点击箭头下的建筑，不能把导航识别失败等同于建筑不匹配。
            logger.warning(
                'Production navigation panel is missing; '
                'continue with selection-arrow target'
            )
        from module.jiangnan.recognition.foundation_trial import resolve, refresh
        if target is None:
            facility = getattr(self, 'facility', None)
            sizes = {
                '苎麻田': (2, 2), '羊圈': (2, 2), '竹林': (2, 2),
                '酒曲田': ((2, 3), (3, 2)), '琥珀酒坊': ((2, 3), (3, 2)),
                '徽墨作坊': ((2, 3), (3, 2)), '澄纸作坊': ((2, 3), (3, 2)), '歙砚作坊': ((2, 3), (3, 2)),
            }.get(getattr(self, 'facility', None))
            if facility in ('香粉厂', '印刷厂'):
                visit = getattr(self, '_factory_visit', None)
                selection = getattr(self, '_foundation_selection', None)
                if (visit and selection and visit[:3] ==
                        (self._factory_city, facility, selection[2]) and visit[3][0]):
                    target = refresh(self.device.image, visit[3][0])
            elif sizes:
                target = resolve(self, logger, alternate_sizes=sizes)
            else:
                target = resolve(self, logger)
        elif (getattr(target, 'name', '') == 'FOUNDATION_PARCEL_DYNAMIC'
              or isinstance(getattr(target, 'plot_context', None), tuple)):
            if (isinstance(getattr(target, 'plot_context', None), tuple)
                    and not self._map_view_unchanged(target.plot_frame, self.device.image)):
                return None, None
            target = refresh(self.device.image, target)
        if target is None:
            self._production_failure = '地基定位未确认'
            return None, None
        selection_frame = getattr(self.device, 'image', None)
        if selection_frame is not None:
            selection_frame = selection_frame.copy()
        self._last_production_target = target
        self._last_production_map_frame = selection_frame
        if verify_started and getattr(target, 'name', '') != 'FOUNDATION_PARCEL_DYNAMIC':
            # Route points lack the guarded second tap used for searched parcels.
            self.device.click(target)
        else:
            # Re-searching after dispatch can restore the instance selector.
            # The parcel helper checks the live counter, map and footprint.
            self._click_searched_building(target, navigation_buttons)
        deadline = time.time() + timeout
        clicked_at = time.time()
        retried = False
        early_force_poll = getattr(self, 'POLL_FORCE_HARVEST_EARLY', False)
        full_seen_at = None
        while time.time() < deadline:
            fast_poll = early_force_poll and (full_seen_at is not None or time.time() - clicked_at < 0.7)
            self.device.sleep(0.08 if fast_poll else 0.25)
            self.device.screenshot()
            force_button = self.find_warehouse_full()
            if (force_button is not None
                    or getattr(self, '_warehouse_full_banner_visible', False)
                    or full_seen_at is not None):
                # The full banner can be certain while its safe left-hand
                # action is covered.  Report overflow and let the caller
                # skip harvest; do not wait until the banner disappears and
                # mislabel the city map as an unknown production panel.
                if early_force_poll and force_button is None:
                    # The flag can appear a frame before the left-hand tool.
                    now = time.time()
                    if full_seen_at is None:
                        full_seen_at = now
                    if now - full_seen_at < 0.3:
                        continue
                self._last_production_force_button = force_button
                return 'overflow', None
            state, duration = self._panel_state()
            if state is not None:
                return state, duration
            if self._production_panel_identity_failed:
                self._close_panel()
                return None, None
            # 建筑介绍和生产面板共用外框；先识别可操作的生产面板。
            if self._is_unexpected_story_panel():
                # The production panel shares the story frame corner. During
                # its opening animation the idle anchor can miss for one
                # frame; do not press BACK on that transient screenshot.
                if time.time() - clicked_at < 0.9:
                    continue
                self.device.sleep(0.3)
                self.device.screenshot()
                state, duration = self._panel_state()
                if state is not None:
                    return state, duration
                if self._production_panel_identity_failed:
                    self._close_panel()
                    return None, None
                if self._is_unexpected_story_panel():
                    if getattr(self, 'facility', None) in ('香粉厂', '印刷厂'):
                        # A tab switch can still be animating after the frame appears.
                        if (time.time() - clicked_at < 2.5 or
                                time.monotonic() - getattr(self, '_factory_tab_clicked', -10.) < 1.2):
                            continue
                        self._production_failure = '主厂生产页未确认'
                        logger.warning(f'{self.facility} 主厂生产页未确认，页签={self._printing_view()}，'
                                       f'点击区域={target.button}，跳过派工')
                        self.device.press_back()
                        return None, None
                    logger.warning(
                        'Building story opened instead of production panel'
                    )
                    self.device.press_back()
                    return None, None
            if not retried and time.time() - clicked_at >= 1.5 and self.is_in_main():
                retried = True
                if (getattr(target, 'name', '') == 'FOUNDATION_PARCEL_DYNAMIC'
                        or isinstance(getattr(target, 'plot_context', None), tuple)):
                    if not self._map_view_unchanged(selection_frame, self.device.image):
                        return None, None
                    retry_target = refresh(self.device.image, target)
                    if retry_target is None:
                        return None, None
                    self.device.click(retry_target)
                    continue
                # Explicit route points may only be reused on the same map.
                if not self._map_view_unchanged(selection_frame, getattr(self.device, 'image', None)):
                    return None, None
                self.device.click(target)
                clicked_at = time.time()
        if full_seen_at is not None:
            return 'overflow', None
        logger.warning('Production panel state was not recognized')
        self.save_abnormal_screenshot('production_panel_unknown')
        return None, None

    def _actual_started_duration(self, option_duration, building_index=1):
        """开工后重新打开设施，以实际加速倒计时校正完成节点。"""
        started_at = getattr(self, 'last_direct_start_at', None)

        def observed_time(duration):
            if self.facility == '香粉厂':
                from module.jiangnan.production.factory_dorm import settled_powder_time
                duration = settled_powder_time(self, duration)
            return datetime.now().replace(microsecond=0) + duration

        def remaining_estimate():
            self._timer_needs_check = True
            if started_at is None:
                return option_duration
            elapsed = datetime.now().replace(microsecond=0) - datetime.fromtimestamp(started_at)
            return max(timedelta(seconds=1), option_duration - max(elapsed, timedelta()))

        self.device.screenshot()
        target = getattr(self, '_last_production_target', None)
        previous_map = getattr(self, '_last_production_map_frame', None)
        same_map = False
        if target is not None and previous_map is not None:
            # Talent notices and the return animation can briefly obscure
            # the map. Never tap the retained parcel on a failed comparison.
            for attempt in range(9):
                if attempt:
                    self.device.sleep(.5)
                    self.device.screenshot()
                if self.is_in_main() and self._map_view_unchanged(
                        previous_map, getattr(self.device, 'image', None)):
                    same_map = True
                    break
                if not attempt:
                    logger.info(f'{self.facility} 派工后暂未确认原地图，等待画面恢复')
        if same_map:
            logger.info(
                f'Production map stayed in place after start; '
                f'reopen {self.facility} at the same location'
            )
            state, duration = self._open_current_production(
                timeout=9, target=target,
            )
            if state == 'working' and duration is not None and duration > timedelta(0):
                observed_finish = observed_time(duration)
                self._close_panel()
                return max(
                    timedelta(seconds=1),
                    observed_finish - datetime.now().replace(microsecond=0),
                )
            if state is not None:
                self._close_panel()
            logger.warning(
                f'Unable to read {self.facility} time at retained location; '
                'fall back to building search'
            )
        else:
            logger.info(
                f'Production map changed or retained target unavailable; '
                f'relocate {self.facility}'
            )
        if not self.search_building(
            self.facility,
            result_validator=self._result_validator(self.facility),
            exact=True,
            handle_interference=False,
        ):
            logger.warning(
                f'Unable to relocate {self.facility} after start; '
                f'use option duration {option_duration}'
            )
            return remaining_estimate()
        if not self._select_production_instance(
            self.facility, building_index,
        ):
            logger.warning(
                f'Unable to select started {self.facility}; '
                f'use option duration {option_duration}'
            )
            return remaining_estimate()
        if self.facility in ('香粉厂', '印刷厂'):
            visit = getattr(self, '_factory_visit', None)
            if not visit or visit[:3] != (self._factory_city, self.facility, building_index):
                return remaining_estimate()
        state, duration = self._open_current_production(timeout=9, verify_started=True)
        if state == 'working' and duration is not None and duration > timedelta(0):
            observed_finish = observed_time(duration)
            logger.info(
                f'Production actual duration after start: {duration} '
                f'(option={option_duration})'
            )
            self._close_panel()
            return max(
                timedelta(seconds=1),
                observed_finish - datetime.now().replace(microsecond=0),
            )
        logger.warning(
            f'Unable to read actual production duration after start; state={state}, '
            f'use option duration {option_duration}'
        )
        self.save_abnormal_screenshot('production_started_duration_unconfirmed')
        if state is not None:
            self._close_panel()
        return remaining_estimate()

    @staticmethod
    def _parse_amount(text):
        text = str(text).translate(str.maketrans({
            'O': '0', 'o': '0', 'I': '1', 'l': '1',
            # cnocr 常把末尾细长的 0 识别成左括号。
            '(': '0', '（': '0',
        }))
        matched = re.search(r'\+\D{0,2}(\d+)', text)
        if matched is None:
            matched = re.search(r'(\d+)', text)
        return int(matched.group(1)) if matched else None

    def _read_option(self, selected, product=None):
        # 连续读三帧。不同建筑的产量和耗时差异很大，不能拿农田或
        # 餐馆的常量猜测，否则会污染库存台账。
        for attempt in range(1, 4):
            # 产量和耗时位于同一张生产面板，同帧一次提交给 OCR。
            # 旧逻辑依次调用两次模型，既多一次 IPC，也可能在动画中
            # 读到两个不同时间点的画面。
            from module.jiangnan.production.item_icons import product_at, CARGO
            expected = product or self.resource
            if expected in CARGO:
                factory = self.facility in ('香粉厂', '印刷厂')
                cost_top = ((372 if selected in (1, 2) else 594) if factory
                            else self.OPTION_COST_AREAS[selected][1])
                options = self.products if product else (expected,)
                observed = product_at(self.device.image, selected, options, cost_top, factory)
                if observed != expected:
                    logger.warning(f'Production icon mismatch: {expected} vs {observed}, slot={selected}')
                    if attempt < 3:
                        self.device.sleep(.25)
                        self.device.screenshot()
                    continue
            amount_area = self.OPTION_AMOUNT_AREAS[selected]
            farm_retry = attempt > 1 and getattr(self, 'facility', None) == '改良农田'
            if farm_retry:
                # The scrolled cotton row can settle a few pixels higher/lower.
                # Keep the right edge fixed to exclude the green worker bonus.
                x1, y1, x2, y2 = amount_area
                pad = 7 if attempt == 2 else 13
                amount_area = (x1 - 6, y1 - pad, x2, y2 + pad)
            buttons = [
                Button(
                    area=amount_area, color=(),
                    button=amount_area,
                    name=f'PRODUCTION_AMOUNT_{selected}',
                ),
                Button(
                    area=self.OPTION_TIME_AREAS[selected], color=(),
                    button=self.OPTION_TIME_AREAS[selected],
                    name=f'PRODUCTION_TIME_{selected}',
                ),
            ]
            raw = Ocr(
                buttons=buttons, lang='cnocr',
                name=f'PRODUCTION_OPTION_{selected}_BATCH',
            ).ocr(self.device.image)
            if not isinstance(raw, list):
                raw = [raw]
            raw.extend([''] * (2 - len(raw)))
            amount_text, time_text = map(str, raw[:2])
            amount = self._parse_amount(amount_text)
            if farm_retry and not re.fullmatch(r'[+＋]?\d+', amount_text.strip()):
                amount = None
            duration = self.parse_duration(time_text)
            logger.attr(
                f'ProductionOption{selected}Try{attempt}',
                f'amount={amount_text!r}->{amount}, '
                f'time={time_text!r}->{duration}',
            )
            if (
                amount is not None and 0 < amount <= 100000
                and duration is not None
                and timedelta(0) < duration <= timedelta(days=7)
            ):
                return amount, duration
            if attempt < 3:
                self.device.sleep(0.25)
                self.device.screenshot()
        logger.warning(
            f'Production option {selected} amount/time OCR failed; '
            'do not start with guessed data'
        )
        return None, None

    def _read_cost_values(self, selected, resources, prefix, suffix, external=()):
        from module.jiangnan.production.item_icons import recipe_values
        left, top, right, bottom = self.OPTION_COST_AREAS[selected]
        row = self.device.image[top:bottom, left:right]
        return recipe_values(row, resources, prefix, suffix, external)

    def _read_costs(self, selected):
        if self.facility == '香粉厂':
            from module.jiangnan.production.factory_dorm import powder_cost
            return powder_cost(self, selected)
        resources = self.FACILITY_INPUT_RESOURCES[self.facility]
        if not resources:
            return {}
        prefix = 2 if self.facility in self.COIN_COST_FACILITIES else 1
        suffix = self.FACILITY_COST_SUFFIXES.get(self.facility, 0)
        minimum = (
            len(resources) if self.facility in self.COMPLETE_COST_FACILITIES else 1
        )
        readings = []
        for attempt in range(1, 4):
            values = self._read_cost_values(selected, resources, prefix, suffix)
            expected_max = prefix + len(resources) + suffix
            if len(values) > expected_max:
                # On the observed 花簪制坊/玉器工坊 rows, an icon stroke
                # becomes an extra OCR group read as 0. Remove it only when
                # doing so restores the exact expected column count.
                middle_end = len(values) - suffix if suffix else len(values)
                corrected = (
                    values[:prefix]
                    + [value for value in values[prefix:middle_end]
                       if value != 0]
                    + (values[middle_end:] if suffix else [])
                )
                if len(corrected) == expected_max:
                    logger.info(
                        f'Ignore extra zero-valued cost glyph: '
                        f'{values} -> {corrected}'
                    )
                    values = corrected
            material_values = values[prefix:-suffix] if suffix else values[prefix:]
            valid = (
                minimum <= len(material_values) <= len(resources)
                and all(0 < value <= 100000 for value in material_values)
            )
            logger.attr(
                f'ProductionCost{selected}Try{attempt}',
                f'all={values}, materials={material_values}, valid={valid}',
            )
            if valid:
                costs = dict(zip(resources, material_values))
                readings.append(costs)
                if len(readings) >= 2 and readings[-1] == readings[-2]:
                    return costs
            if attempt < 3:
                self.device.sleep(0.25)
                self.device.screenshot()
        logger.warning(
            f'Production option {selected} cost OCR failed or unstable; '
            'require panel confirmation and reconcile inputs after start'
        )
        return None

    def _powder_available_level(self):
        # Search results omit the grade. A locked slot shows its required
        # level in place of the recipe; never infer a lock from failed OCR.
        for level, label, area in (
            (2, '二级解锁', (873, 290, 1015, 345)),
            (3, '三级解锁', (478, 514, 635, 565)),
            (4, '四级解锁', (866, 514, 1015, 565)),
        ):
            if self._printing_text(area, 'POWDER_LOCK').strip() == label:
                return level - 1
        return 4

    def _start_by_priority(
        self, building_level, city, inventory_state, building_index=1
    ):
        self.last_priority_empty = False
        self._factory_shortage = False
        self._waiting_material = None
        if getattr(self, 'defer_new_production', False):
            self.last_no_workers = True
            self._close_panel()
            return None, None, None
        if not self._production_panel_matches():
            return None, None, None
        if self.facility == '香粉厂' and not building_level:
            building_level = self._powder_available_level()
        option, selected = self._select_production_level(
            building_level, city=city
        )
        self.last_priority_empty = selected is None
        if selected is None:
            logger.info(
                f'Do not start {city} {self.facility}: '
                'all configured priorities are 无 or unavailable'
            )
            self._close_panel()
            return None, None, None
        if self.facility == '香粉厂':
            from module.jiangnan.production.factory_dorm import material_short
            if material_short(self.device.image, selected, getattr(self, '_current_factory_dorm', None)):
                logger.info(f'{city} 香粉厂 {building_index} 花瓣不足，等待宿舍补充')
                self._factory_shortage = True
                self.last_no_workers = False
                return None, None, None
        amount, duration = self._read_option(selected)
        if amount is None or duration is None:
            return None, None, None
        costs = self._read_costs(selected)
        costs_unknown = costs is None
        if self.facility == '香粉厂' and costs and costs.get('粟米', 0) > 0:
            # Only use this visit's warehouse reading. An unreadable item or
            # a stale inventory estimate must not block a real start.
            millet = getattr(self, '_last_production_warehouse_readings', {}).get('粟米')
            if isinstance(millet, int) and 0 <= millet < costs['粟米']:
                self._factory_shortage = True
                self._waiting_material = '粟米'
                self.last_no_workers = False
                logger.info(f"{city} 香粉厂 {building_index} 粟米不足 {millet}/{costs['粟米']}，等待补充")
                return None, None, None
        if costs_unknown:
            # Never book guessed costs. Only continue on a verified recipe.
            costs = {}
        # Confirm the visible facility again immediately before starting.
        if not self._production_panel_matches():
            return None, None, None
        logger.info(
            f'Start production by priority: {self.OPTION_NAME[option]} '
            f'(slot={selected}, amount={amount}, duration={duration}, '
            f'costs={costs})'
        )
        self.device.click(Button(
            area=(), color=(), button=self.LEVEL_BUTTONS[selected],
            name=f'PRODUCTION_LEVEL_{selected}_DYNAMIC',
        ))
        if not self._direct_start(
            city=city, expected_resources=costs
        ):
            if self.last_no_workers:
                return None, None, None
            if self.last_insufficient_inventory:
                inventory_state.reconcile_live_inventory(
                    city,
                    self.last_insufficient_inventory,
                    reason=f'{self.facility}开工资源不足提示',
                )
                return None, None, None
            state, _ = self._panel_state()
            if state != 'idle':
                return None, None, None
            logger.warning(
                f'{self.facility} option click was not committed; retry once'
            )
            self.device.click(Button(
                area=(), color=(), button=self.LEVEL_BUTTONS[selected],
                name=f'PRODUCTION_LEVEL_{selected}_RETRY',
            ))
            if not self._direct_start(
                city=city, expected_resources=costs
            ):
                if self.last_insufficient_inventory:
                    inventory_state.reconcile_live_inventory(
                        city,
                        self.last_insufficient_inventory,
                        reason=f'{self.facility}开工资源不足提示',
                    )
                return None, None, None
        duration = self._actual_started_duration(
            duration, building_index=building_index
        )
        if costs_unknown:
            for material in self.FACILITY_INPUT_RESOURCES[self.facility]:
                inventory_state._invalidate_inventory(city, material, f'{self.facility}开工消耗未读清')
            inventory_state.request_scan(
                f'{city}{self.facility}已开工，材料数量未识别，等待实扫', cities={city},
            )
        elif not inventory_state.consume_inventory(city, costs, confirmed=True):
            # 游戏已经开始生产，但台账无法安全扣除时必须尽快实扫校正。
            inventory_state.request_scan(
                f'{city}{self.facility}生产已开始但成本扣除失败',
                cities={city},
            )
        return amount, duration, costs

    def _next_production(self):
        return self._next_farm()

    def _select_production_instance(self, facility, index, *, expected_group=None):
        """收获可能关闭实例选择器；仅切换失败时重新搜索一次。"""
        for attempt in range(2):
            if attempt and not self.search_building(
                facility,
                result_validator=self._result_validator(facility),
                exact=True,
                # The first sweep may have dismissed the instance selector
                # by tapping an unrelated residence marker. Restore it alone.
                handle_interference=False,
            ):
                return False
            if expected_group is not None:
                if attempt and self.parse_search_result(self.last_search_result_name, facility) != expected_group:
                    return False
                if all(self._next_farm(expected_start=(pos, expected_group[1])) for pos in range(1, index)):
                    return True
            elif all(self._next_production() for _ in range(max(0, int(index) - 1))):
                return True
            logger.info(
                f'{facility} instance selector disappeared; re-search '
                f'{index} after cleanup'
            )
        return False

    def _reference(self, city, facility, level, index):
        return f'production:{city}:{facility}:{level}:{index}'

    def _known_amount(self, city, facility, index, level):
        item = (
            self.data.get('cities', {}).get(city, {})
            .get('facilities', {}).get(facility, {})
            .get('buildings', {}).get(str(index), {})
        )
        try:
            amount = int(item.get('amount', 0))
        except (TypeError, ValueError):
            amount = 0
        # 首次接管时已经在生产的建筑无法从加速弹窗反推出原生产档位。
        # 只复用本模块此前准确 OCR 后保存的产量，不猜测。
        return amount if amount > 0 else 0

    def _disable_facility(self, city_key, city, facility):
        group_prefix = production_city_group(self.TASK, city_key).rsplit('_', 1)[0]
        self.disable_city_building_feature(
            task=self.TASK,
            group_prefix=group_prefix,
            city_key=city_key,
            city=city,
            building_name=facility,
            status_field='Status',
            status_text=f'无{facility}，已自动关闭',
            next_run_field='NextRun',
            next_run_value=self.DEFAULT_TIME,
        )

    def _inspect_factory(self, city, index, total, allow_start):
        from module.jiangnan.production.factory_dorm import inspect_dorm, factory_targets
        self._factory_city = city
        self._factory_visit = None
        self._foundation_selection = (self.facility, 0, index)
        self._current_factory_dorm = None
        self.device.screenshot()
        if total > 1 and self._farm_navigation_index(self._find_navigation_buttons()) != (index, total):
            self._production_failure = '厂区实例编号未确认'
            logger.warning(f'{city} {self.facility} {index}/{total} 编号未确认，跳过地基入库和点击')
            return None, (None, None)
        pair = factory_targets(self, city, self.device.image)
        if not any(pair):
            self._production_failure = '厂区地基未标注或无安全点'
            logger.warning(f'{city} {self.facility} {index}/{total} {self._production_failure}')
            return None, (None, None)
        self._factory_visit = (city, self.facility, index, pair)
        dorm, main = inspect_dorm(self, city, index, total, allow_start, pair=pair)
        if main is None:
            return dorm, (None, None)
        self._current_factory_dorm = dorm
        return dorm, self._open_current_production(target=main)

    def inspect_facility(
        self, city_key, city, facility, resource, inventory_state,
        prelocated_result=None, verify_all_instances=False,
    ):
        from module.jiangnan.production.manual_groups import ROUTE_GROUPS, inspection_records, normal_records
        records = inspection_records(self, city, facility, prelocated_result)
        if records is None:
            return None
        cached = cached_production_group(
            records,
            inventory_state, city, (resource,),
        )
        if cached is not None and not verify_all_instances:
            logger.info(f'Skip working production group before finish: {city} {facility}')
            return {'unavailable': False, 'buildings': cached}
        if prelocated_result:
            self.last_search_result_name = str(prelocated_result)
            self.last_search_status = self.SEARCH_FOUND
            self.last_search_executed = True
            located = True
        elif prelocated_result == '':
            located = False
        else:
            located = self.search_building(
                facility,
                result_validator=self._result_validator(facility),
                exact=True,
            )
        if not located:
            if self.building_search_confirmed_missing():
                self._disable_facility(city_key, city, facility)
                return {'unavailable': True, 'buildings': {}}
            return None
        level, total = self.parse_search_result(
            self.last_search_result_name, facility
        )
        if level is None or total is None or total <= 0:
            return None

        logger.attr('ProductionSearchGroup', f'{facility}: level={level}, count={total}')
        if (city, facility) in ROUTE_GROUPS and (
                level < 2 or not str(self.last_search_result_name).startswith(tuple('2345二三四五'))):
            return None
        previous = normal_records(city, facility, records, level, total)
        # Yielding to a dock job or failing to select an instance must not
        # erase the uninspected buildings and their production clocks.
        buildings = {
            str(index): dict(previous[str(index)])
            for index in range(1, total + 1)
            if str(index) in previous
        }
        inventory_refreshed = False
        self._last_production_warehouse_readings = {}
        workers_exhausted = False
        inspected = False
        now = datetime.now().replace(microsecond=0)
        for index in range(1, total + 1):
            self._production_failure = None
            self._timer_needs_check = False
            old = previous.get(str(index), {})
            if not verify_all_instances and production_record_pending(old):
                logger.info(f'Skip working {facility} {index}/{total} before {old.get("finish_at")}')
                continue
            if (old.get('state') == 'threshold' and not old.get('needs_live_check')
                    and inventory_state.production_below_threshold(city, resource) is False):
                continue
            if index > 1 and production_should_yield_to_dock(inventory_state):
                logger.info(
                    f'Yield {facility} {index}/{total} '
                    f'to arrived dock shipment'
                )
                inventory_state.sync_dock_schedule()
                break
            if index > 1:
                from module.jiangnan.production.instance import select_group_instance
                if not select_group_instance(self, facility, index, total, inspected, level):
                    logger.warning(f'Unable to select {facility} {index}/{total}')
                    self.save_abnormal_screenshot('production_instance_missing')
                    if old:
                        buildings[str(index)] = dict(old, needs_live_check=True,
                                                     failure_reason='实例切换未确认')
                    break

            if total > 1 and facility in ('竹林', '歙砚作坊', '铜矿'):
                self.device.screenshot()
                ordinal = self._farm_navigation_index(self._find_navigation_buttons())
                if ordinal != (index, total):
                    logger.warning(f'{city} {facility} 编号未确认 {ordinal}, 预期 {index}/{total}')
                    self.save_abnormal_screenshot('production_index_unconfirmed')
                    break
            self._foundation_selection = (facility, level, index)
            inspected = True
            dorm = None
            if facility == '香粉厂':
                dorm, (state, duration) = self._inspect_factory(
                    city, index, total, allow_start=not workers_exhausted,
                )
            else:
                state, duration = self._open_current_production()
            state, duration = self._confirm_live_production_state(
                old, state, duration, f'{city} {facility} {index}/{total}'
            )
            amount = self._known_amount(city, facility, index, level)
            if old.get('state') == 'working' and state == 'upgrading':
                inventory_state.cancel_inventory_change(
                    self._reference(city, facility, level, index)
                )
            if state == 'working' and (
                old.get('state') != 'working'
                or self._last_production_record_drift
            ):
                amount = 0
                inventory_state.cancel_inventory_change(
                    self._reference(city, facility, level, index)
                )
            finish_at = None
            costs = {}
            reconciliation = None
            if state == 'overflow':
                inventory_state.cancel_inventory_change(
                    self._reference(city, facility, level, index),
                    rollback_credited=True,
                )
                if (self.completion_blocked_tap(
                        self._last_production_target, self._last_production_map_frame)
                        and self.resolve_warehouse_full(
                            force=True, force_button=self._last_production_force_button)):
                    logger.info(
                        f'Force-harvest completed {facility}; '
                        'reopen before threshold decision'
                    )
                    state, duration = self._open_current_production()
                else:
                    finish_at = now
            if state == 'idle':
                use_cached = inventory_refreshed and old.get('state') not in (
                    'working', 'overflow'
                )
                if use_cached:
                    logger.info(f'Reuse facility inventory scan: {city} {facility}')
                refreshed = use_cached or self._refresh_live_inventory_from_production_panel(
                    city, inventory_state, (resource,),
                )
                inventory_refreshed = inventory_refreshed or refreshed
                if refreshed and old.get('state') in ('working', 'overflow'):
                    reconciliation = inventory_state.reconcile_production_harvest(
                        city=city,
                        resource=old.get('resource') or resource,
                        amount=old.get('amount') or amount,
                        reference=self._reference(
                            city, facility,
                            int(old.get('level') or level), index,
                        ),
                        expected_at=old.get('finish_at'),
                        observed_at=datetime.now().replace(microsecond=0),
                        included_in_scan=True,
                    )
                if not refreshed and not getattr(self, '_production_stock_fallback', None):
                    logger.warning(
                        f'Unable to refresh live inventory before production: '
                        f'{city} {facility}'
                    )
                    below_threshold = None
                else:
                    below_threshold = inventory_state.production_below_threshold(
                        city, resource
                    )
                if getattr(self, 'critical_products', None) and resource not in self.urgent_now():
                    state = 'idle'
                    self._close_panel()
                elif below_threshold is False:
                    inventory_state.pause_city_resource_production(
                        city,
                        resource,
                        self.TASK,
                        reason='库存达到97%',
                    )
                    state = 'threshold'
                    self._close_panel()
                elif below_threshold is None:
                    state = 'unknown'
                    self._production_failure = '库存未确认'
                    logger.warning(
                        f'Unable to evaluate 97% production threshold: '
                        f'{city} {resource}'
                    )
                    self._close_panel()
                elif workers_exhausted:
                    state = 'no_workers'
                    self._close_panel()
                else:
                    amount, duration, costs = self._start_by_priority(
                        level, city, inventory_state, building_index=index
                    )
                    if amount is not None and duration is not None:
                        state = 'working'
                        finish_at = datetime.now().replace(microsecond=0) + duration
                        if dorm:
                            from module.jiangnan.production.factory_dorm import refresh_after_start
                            refresh_after_start(self, city, index, total, dorm)
                    elif facility == '香粉厂' and getattr(self, '_factory_shortage', False):
                        state = 'waiting_material'
                        self._close_panel()
                    elif self.last_priority_empty:
                        state = 'no_priority'
                    elif self.last_no_workers:
                        state = 'no_workers'
                        workers_exhausted = True
                    else:
                        state = 'unknown'
                        self._production_failure = self._production_failure or '开工未确认'
                        self._close_panel()
            elif state == 'working':
                if duration is not None and duration > timedelta(0):
                    finish_at = datetime.now().replace(microsecond=0) + duration
                self._close_panel()
            elif state == 'upgrading':
                if duration is not None and duration > timedelta(0):
                    finish_at = datetime.now().replace(microsecond=0) + duration
                self._close_panel()
            elif state == 'occluded':
                finish_at = datetime.now().replace(microsecond=0) + timedelta(hours=12)
                logger.warning(
                    f'{city} {facility} {index}/{total} foundation icon '
                    f'occluded; defer until {self._time_text(finish_at)}'
                )

            if state == 'working' and finish_at is not None and amount > 0:
                inventory_state.schedule_inventory_change(
                    city, resource, amount, finish_at,
                    reason='生产',
                    reference=self._reference(city, facility, level, index),
                )
            buildings[str(index)] = {
                'level': level, 'index': index, 'total': total,
                'failure_reason': (self._production_failure or '生产状态未确认')
                if not state or state == 'unknown' else None,
                'state': state or 'unknown', 'resource': resource,
                'amount': int(amount or 0),
                'costs': dict(costs or {}),
                'finish_at': self._time_text(finish_at) if finish_at else None,
                'harvest_reconciliation': reconciliation,
                'harvest_reconciled_at': (
                    self._time_text(datetime.now()) if reconciliation else None
                ),
                'updated_at': self._time_text(datetime.now()),
            }
            if state == 'waiting_material' and getattr(self, '_waiting_material', None):
                buildings[str(index)]['waiting_material'] = self._waiting_material
            if state == 'working' and self._timer_needs_check:
                buildings[str(index)].update(needs_live_check=True, timer_estimated=True)
            if dorm:
                buildings[str(index)]['dorm'] = dorm
            elif old.get('dorm') and old.get('total') == total and old.get('index') == index:
                buildings[str(index)]['dorm'] = dict(old['dorm'], state='unknown')
            if (city, facility) in ROUTE_GROUPS:
                buildings[str(index)]['verified_group'] = True
            self._save_production_progress(city, buildings, facility=facility)
            if state == 'threshold':
                logger.info(
                    f'Stop searching remaining {facility} in {city}: '
                    f'{resource} reached the production threshold'
                )
                break
        return {'unavailable': False, 'buildings': buildings}

    def inspect_city(
        self, city_key, city, inventory_state, prelocated_result=None,
    ):
        result = self.inspect_facility(
            city_key, city, self.facility, self.resource, inventory_state,
            prelocated_result=prelocated_result,
        )
        # City production creates its runners before inspecting any facility.
        # Each runner therefore owns an older copy of the same state file.
        # Merge only this inspection into the latest state, after game actions
        # finish, so later runners cannot revert earlier facilities or cities.
        with FileLock(str(self.path) + '.lock', timeout=10):
            latest = self._load_state()
            city_data = latest.setdefault('cities', {}).setdefault(city, {})
            facilities = city_data.setdefault('facilities', {})
            if result is not None:
                facilities[self.facility] = result
            self.data = latest
            self.save()
        return result is not None

    def _sync_dorm_status(self, city_key, text):
        """Single-factory runs also feed the city page. Keep its scheduler independent."""
        from module.jiangnan.core.city_metadata import CITY_KEY_TO_PRODUCTION_TASK
        task = CITY_KEY_TO_PRODUCTION_TASK.get(city_key)
        if task and '·宿舍]' in text:
            base = f'{task}.city_facility_{self.TASK}'
            if self.config.cross_get(keys=f'{base}.Enable', default=False):
                self.config.modified[f'{base}.Status'] = text

    def _sync_city_ui(self, city_key, city, fallback):
        city_data = self.data.get('cities', {}).get(city, {})
        lines = []
        has_overflow = False
        for facility, _ in ((self.facility, self.resource),):
            data = city_data.get('facilities', {}).get(facility, {})
            from module.jiangnan.production.manual_groups import normal_records
            data = dict(data, buildings=normal_records(city, facility, data.get('buildings', {})))
            has_overflow = any(item.get('state') == 'overflow' for item in data.get('buildings', {}).values())
            if data.get('unavailable'):
                lines.append(f'[{facility}][无此建筑][已关闭]')
                continue
            for item in sorted(
                data.get('buildings', {}).values(),
                key=lambda value: int(value.get('index', 0)),
            ):
                state = item.get('state')
                finish = self._parse_time(item.get('finish_at'))
                label = f'{facility}{item.get("index", 0)}/{item.get("total", 0)}'
                if item.get('failure_reason') == '实例切换未确认':
                    lines.append(f'[{label}][实例切换未确认][等待复查]')
                    continue
                dorm = item.get('dorm')
                if dorm:
                    status = {'working': '工作中', 'full': '已满', 'idle': '空闲',
                              'unconfirmed': '开工未确认'}.get(dorm['state'], '待复查')
                    lines.append(f"[{label}·宿舍][{dorm['material']} {dorm['stock']}/{dorm['capacity']}]"
                                 f"[每小时+{dorm['hourly']}][{status}][核对 {dorm['checked_at']}]")
                if state == 'occluded':
                    lines.append(
                        f'[{label}][地基图标遮挡]'
                        f'[{self._time_text(finish) if finish is not None else "等待复查"}]'
                    )
                    continue
                level = int(item.get('level', 0))
                if level > 0:
                    label = f'{self.LEVEL_CN.get(level, str(level))}级{label}'
                if state == 'upgrading':
                    if finish is None:
                        lines.append(f'[{label}][升级中][倒计时识别失败]')
                    else:
                        lines.append(
                            f'[{label}][升级中][{self._time_text(finish)}]'
                        )
                    continue
                if state in ('no_priority', 'no_product'):
                    reason = '本等级无已启用产物' if state == 'no_product' else '未选择生产挡位'
                    lines.append(f'[{label}][{reason}]')
                    continue
                if state == 'threshold':
                    lines.append(f'[{label}][库存达到97%][已暂停]')
                    continue
                if state == 'waiting_material':
                    from module.jiangnan.production.factory_dorm import MATERIAL
                    material = item.get('waiting_material') or MATERIAL[facility]
                    lines.append(f'[{label}][等待{material}补充]')
                    continue
                if state == 'unknown':
                    lines.append(f'[{label}][{item.get("failure_reason") or "状态识别失败"}][等待复查]')
                    continue
                if state == 'no_workers':
                    lines.append(f'[{label}][人物不足][等待复查]')
                    continue
                if state == 'overflow':
                    lines.append(f'[{label}][仓满][保留产物]')
                    continue
                if state != 'working':
                    continue
                if finish is None:
                    detail = '生产中][倒计时识别失败'
                    lines.append(f'[{label}][{detail}][等待复查]')
                    continue
                reason = '生产·时间待复核' if item.get('timer_estimated') else '生产'
                amount = int(item.get('amount', 0))
                amount_text = f'+{amount}' if amount > 0 else '产量未知'
                lines.append(
                    f'[{label}][{amount_text}]'
                    f'[{self._time_text(finish)}][{reason}]'
                )
        now = datetime.now().replace(microsecond=0)
        paused = not bool(self.config.cross_get(
            keys=self._production_key(city_key, 'Enable'), default=True
        )) if has_overflow else False
        next_run = production_next_run(
            data.get('buildings', {}), now, self.RETRY, fallback, paused=paused,
        )
        self.config.modified[self._production_key(city_key, 'Status')] = (
            '\n'.join(lines) if lines else '无'
        )
        self.config.modified[self._production_key(city_key, 'NextRun')] = next_run
        if self.facility == '香粉厂':
            self._sync_dorm_status(city_key, self.config.modified[self._production_key(city_key, 'Status')])
        return next_run

    def sync_ui(self, fallback=None, update=True):
        fallback = fallback or (
            datetime.now().replace(microsecond=0) + self.NO_FARM_RETRY
        )
        times = [
            self._sync_city_ui(city_key, city, fallback)
            for city_key, city in getattr(self, 'PRODUCTION_CITIES', CITY_KEY_TO_NAME).items()
            if bool(self.config.cross_get(
                keys=self._production_key(city_key, 'Enable'), default=True
            ))
        ]
        if update:
            self.config.update()
        return times

    def run(self):
        logger.hr(f'JIANGNAN PRODUCTION: {self.facility}', level=0)
        inventory_state = JiangnanInventoryState(self.config)
        now = datetime.now().replace(microsecond=0)
        inventory_state.apply_due_arrivals(now)
        future_times = []
        for city_key, city in getattr(self, 'PRODUCTION_CITIES', CITY_KEY_TO_NAME).items():
            now = datetime.now().replace(microsecond=0)
            if production_should_yield_to_dock(inventory_state):
                logger.info(
                    f'Yield {self.facility} to arrived dock shipment'
                )
                inventory_state.sync_dock_schedule()
                break
            if not bool(self.config.cross_get(
                keys=self._production_key(city_key, 'Enable'), default=True
            )):
                continue
            next_run = self._parse_time(
                self.config.cross_get(
                    keys=self._production_key(city_key, 'NextRun'),
                    default=self.DEFAULT_TIME,
                )
            ) or self.DEFAULT_TIME
            if next_run > now:
                future_times.append(next_run)
                continue
            buildings = (self.data.get('cities', {}).get(city, {})
                         .get('facilities', {}).get(self.facility, {}).get('buildings', {}))
            resources = getattr(self, 'products', None) or (self.resource,)
            discover = getattr(self, '_requires_group_discovery', lambda city: False)(city)
            if not discover and cached_production_group(buildings, inventory_state, city, resources, now) is not None:
                next_run = self._sync_city_ui(city_key, city, now + self.NO_FARM_RETRY)
            elif not self.switch_city(city):
                next_run = datetime.now().replace(microsecond=0) + self.RETRY
            else:
                self.handle_building_map_interference()
                complete = self.inspect_city(city_key, city, inventory_state)
                next_run = self._sync_city_ui(
                    city_key, city,
                    datetime.now().replace(microsecond=0)
                    + (self.NO_FARM_RETRY if complete else self.RETRY),
                )
            self.config.modified[self._production_key(city_key, 'NextRun')] = next_run
            self.config.update()
            if bool(self.config.cross_get(
                keys=self._production_key(city_key, 'Enable'), default=True
            )):
                future_times.append(next_run)
            else:
                logger.info(
                    f'{self.facility} paused in {city}; '
                    'exclude it from task countdown'
                )
            logger.attr(f'ProductionNextRun_{city}', next_run)
        future_times.extend(self.sync_ui(update=True))
        if future_times:
            self.config.task_delay(target=min(future_times))
        else:
            self.config.task_delay(success=True)
        return True
