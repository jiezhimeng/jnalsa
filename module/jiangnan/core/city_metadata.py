"""City task identifiers shared by configuration and game automation.

Keep this module free of device, image and OCR imports so configuration
callbacks can use the mapping without loading game modules.
"""


CITY_KEY_TO_NAME = {
    'yingtianfu': '应天府',
    'suzhoufu': '苏州府',
    'hangzhoufu': '杭州府',
    'songjiangfu': '松江府',
    'huizhoufu': '徽州府',
    'yangzhoufu': '扬州府',
    'shaoxingfu': '绍兴府',
    'ningbofu': '宁波府',
    'jimingshan': '鸡鸣山',
    'jiangningxian': '江宁县',
    'baixuezhen': '白雪镇',
    'zongyingdao': '棕影岛',
    'longgong': '龙宫',
    'yezidao': '椰子岛',
}
CITY_NAME_TO_KEY = {name: key for key, name in CITY_KEY_TO_NAME.items()}
KNOWN_CITIES = list(CITY_KEY_TO_NAME.values())


CITY_KEY_TO_PRODUCTION_TASK = {
    'yingtianfu': 'JiangnanYingtianfuProduction',
    'suzhoufu': 'JiangnanSuzhoufuProduction',
    'hangzhoufu': 'JiangnanHangzhoufuProduction',
    'songjiangfu': 'JiangnanSongjiangfuProduction',
    'jimingshan': 'JiangnanJimingshanProduction',
    'huizhoufu': 'JiangnanHuizhoufuProduction',
    'yangzhoufu': 'JiangnanYangzhoufuProduction',
    'shaoxingfu': 'JiangnanShaoxingfuProduction',
    'ningbofu': 'JiangnanNingbofuProduction',
    'jiangningxian': 'JiangnanJiangningxianProduction',
    'baixuezhen': 'JiangnanBaixuezhenProduction',
    'zongyingdao': 'JiangnanZongyingdaoProduction',
    'longgong': 'JiangnanLonggongProduction',
    'yezidao': 'JiangnanYezidaoProduction',
}

SHAOXING_TRADE_GOODS_PRODUCTION = 'JiangnanShaoxingTradeGoodsProduction'
SHAOXING_TRADE_GOODS_FACILITIES = frozenset({
    'JiangnanAmberWineryProduction',
    'JiangnanGourmetRestaurantProduction',
    'JiangnanExquisiteGoodsShopProduction',
    'JiangnanEmbroideryAccessoriesWorkshopProduction',
    'JiangnanLuoShoesProduction',
    'JiangnanJadeCrownHatWorkshopProduction',
    'JiangnanZijinClothingPavilionProduction',
})
HUIZHOU_SPECIALTY_PRODUCTION = 'JiangnanHuizhouSpecialtyProduction'
SPECIALIZED_PRODUCTION_TASKS = {
    SHAOXING_TRADE_GOODS_PRODUCTION: ('shaoxingfu', SHAOXING_TRADE_GOODS_FACILITIES),
    HUIZHOU_SPECIALTY_PRODUCTION: ('huizhoufu', frozenset({
        'JiangnanSpecialtyShopProduction',
        'JiangnanCarvingWorkshopProduction',
    })),
}
PRODUCTION_TASK_TO_CITY_KEY = {
    task: city_key for city_key, task in CITY_KEY_TO_PRODUCTION_TASK.items()
}
PRODUCTION_TASK_TO_CITY_KEY.update({
    task: city_key for task, (city_key, _) in SPECIALIZED_PRODUCTION_TASKS.items()
})


def production_task_for_facility(city_key, facility_task):
    for task, (city, facilities) in SPECIALIZED_PRODUCTION_TASKS.items():
        if city_key == city and facility_task in facilities:
            return task
    return CITY_KEY_TO_PRODUCTION_TASK.get(city_key)
