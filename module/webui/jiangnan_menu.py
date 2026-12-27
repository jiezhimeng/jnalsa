"""Presentation groups only. Task names and config paths remain stable."""


FACILITIES = [
    ('农牧与水产', 'Farms & fisheries',
     'Farm ImprovedFarm FishPond WaterCaltropPond DuckFarm CrabPond PigFarm SheepPen FishingBoat SeaMoonPond'),
    ('林木与种植', 'Crops & forestry',
     'LoggingCamp BambooForest CottonField HerbField TungOilPlantation LacquerForest TeaGarden RapeseedField WineYeastField RamieField'),
    ('矿冶与建材', 'Mining & materials',
     'ClayMine PorcelainKiln CharcoalKiln IronMine IronWorkshop WeaponWorkshop CopperMine Quarry Sawmill MingTileWorkshop YuePorcelainKiln'),
    ('纺织与服饰', 'Textiles & clothing',
     'WeavingWorkshop TailorShop BrocadeWorkshop SilkwormFarm SilkWorkshop EmbroideryWorkshop StandardClothWorkshop ShoeWorkshop BlackFeltHatFactory NetWeavingWorkshop'),
    ('饮食与日用', 'Food & supplies',
     'Restaurant DriedFishWorkshop SaltField AlchemyFurnace OilPaperWorkshop UmbrellaWorkshop FoldingFanWorkshop RoundFanWorkshop FragrancePowderFactory'),
    ('文房与工艺', 'Crafts & printing',
     'PaperMill PrintingFactory InkWorkshop ChengPaperWorkshop SheInkstoneWorkshop WangBrushWorkshop LacquerWorkshop MotherOfPearlWorkshop HairpinWorkshop CopperMirrorFactory JadeWorkshop'),
    ('特产与商行', 'Specialties & trade',
     'SpecialtyShop CarvingWorkshop AmberWinery GourmetRestaurant ExquisiteGoodsShop EmbroideryAccessoriesWorkshop LuoShoes JadeCrownHatWorkshop ZijinClothingPavilion'),
]


def navigation(menus, chinese=True):
    remaining = {task: group for group, items in menus.items() for task in items['tasks']}
    result = []

    def add(section, title, tasks):
        entries = []
        for task in tasks:
            if task in remaining:
                entries.append(task)
                del remaining[task]
        if entries:
            result.append((section[int(not chinese)], title[int(not chinese)], entries))

    def tasks(name):
        return menus.get(name, {}).get('tasks', [])

    common = ('日常管理', 'Operations')
    cities = ('城市事务', 'Cities')
    production = ('生产设施', 'Facilities')
    tools = ('维护', 'Maintenance')
    add(common, ('调度与居民', 'Scheduling'), ['JiangnanDispatchSettings', 'Restart', 'JiangnanTaskTiers', 'JiangnanTaskPriority',
                                            'JiangnanSpecialResidentReservation'])
    add(common, ('仓储与调运', 'Logistics'), ['JiangnanWarehouseInventory', 'JiangnanCityAllocation',
                                          'JiangnanDockHarvest'])
    add(common, ('每日事务', 'Daily tasks'), ['JiangnanSignin', 'JiangnanBagScan', 'JiangnanTaskReward',
                                          'JiangnanTaxHarvest', 'JiangnanChaomuDrum'])
    add(cities, ('各城生产', 'City production'), tasks('JiangnanCityProduction'))
    add(cities, ('专属经营', 'Local businesses'), tasks('JiangnanExclusiveGameplay'))
    add(cities, ('驿站探险', 'Expeditions'), tasks('JiangnanPostStation'))
    for cn, en, names in FACILITIES:
        add(production, (cn, en), ['Jiangnan' + name + 'Production' for name in names.split()])
    add(tools, ('扫描与布局', 'Scans & layouts'), tasks('JiangnanAuxiliaryInformation'))
    add(tools, ('运行与调试', 'System & debug'), tasks('Alas') + tasks('Tool'))
    add(tools, ('其他设置', 'Other'), list(remaining))
    return result
