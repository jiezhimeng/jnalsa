"""Export public setting definitions only. Never read a running instance's config."""
import ast
import json
from runpy import run_path
from pathlib import Path

root = Path(__file__).resolve().parent

def constant(filename, name):
    # Read literal game data without importing the device automation stack.
    path=root.parent/'module/jiangnan/production'/filename
    tree=ast.parse(path.read_text('utf8'))
    node,=[stmt for stmt in ast.walk(tree) if isinstance(stmt,ast.Assign)
           and any(isinstance(t,ast.Name) and t.id==name for t in stmt.targets)]
    return ast.literal_eval(node.value)

def facility_outputs():
    outputs={name:[product] for name,product in constant('production.py','FACILITIES')}
    outputs['农田']=['蔬菜']
    for name,products in constant('multi_product_production.py','FACILITY_PRODUCTS').items():
        outputs[name]=list(products)
    for name,material in constant('factory_dorm.py','MATERIAL').items():
        outputs[name].append(material)
    return outputs

def export():
    def read(path):
        return json.loads((root.parent / 'module/config' / (path+'.json')).read_text('utf8'))
    menu, args, lang = map(read, ['argument/menu','argument/args','i18n/zh-CN'])
    def tasks(group):
        return [k.removeprefix('Jiangnan') for k in menu['Jiangnan'+group]['tasks']]
    places = []
    def landmark(name,art,group,*ids):
        places.append(dict(name=name, art=art, group=group, ids=list(ids)))

    landmark('金陵客栈','金陵客栈','专营','YingtianInn')
    landmark('大运河','漕运帆船','水运','YangzhouGrandCanal')
    landmark('驿站','驿站','专营',*tasks('PostStation'))
    landmark('议事堂','议事堂','专营','HuizhouMerchantSale')
    landmark('商栈','商栈','专营','HangzhouTradePost')
    landmark('越州商行','越州商行','专营','ShaoxingTradeHouse','ShaoxingTradeHouseUpstairs')
    landmark('物资调配','码头','水运','DockHarvest','CityAllocation')
    landmark('朝暮鼓','朝暮鼓','日常','ChaomuDrum')
    landmark('税课司','税课司','日常','TaxHarvest')
    landmark('仓库','仓库','水运','WarehouseInventory')
    landmark('老字号','雅笔斋','专营','YingtianTimeHonoredShops')
    landmark('家具铺','家具铺','专营','ShaoxingFurnitureShop')
    landmark('徽州竹笋','徽州竹笋','专营','HuizhouBamboo')
    landmark('宁波跑船','商船','水运','NingboMerchantShip')
    landmark('宁波竹林','竹林','专营','NingboBamboo')
    landmark('松江蟹田','一级改良农田','专营','SongjiangCrabField')
    landmark('白雪镇温泉','温泉','专营','BaixuezhenHotSpring')
    metadata=run_path(str(root.parent/'module/jiangnan/core/city_metadata.py'))
    city_names={city:city[:-1] for city in metadata['KNOWN_CITIES'] if city.endswith('府')}
    def short_cities(text):
        for full,short in city_names.items():
            text=text.replace(full,short)
        return text

    city_ids={k.removeprefix('Jiangnan') for k in metadata['CITY_KEY_TO_PRODUCTION_TASK'].values()}
    landmark('州府生产','州府','日常',*[k for k in tasks('CityProduction') if k in city_ids])
    specialized=metadata['SPECIALIZED_PRODUCTION_TASKS']
    for key,art in [('HUIZHOU_SPECIALTY_PRODUCTION','特产铺'),
                        ('SHAOXING_TRADE_GOODS_PRODUCTION','琳琅商铺')]:
        task=metadata[key]
        landmark(lang['Task'][task]['name'],art,'专项生产',task.removeprefix('Jiangnan'))
        members=specialized[task][1]
        places[-1]['facilities']=[k for k in tasks('ProductionFacility') if 'Jiangnan'+k in members]
        assert len(places[-1]['facilities'])==len(members)
    # Keep the original layout keys and artwork independent of the display names.
    labels = {
        '金陵客栈':'应天府客栈', '大运河':'扬州府大运河', '议事堂':'徽州府议事堂',
        '商栈':'杭州府商栈', '越州商行':'绍兴府商行', '老字号':'应天府老字号',
        '家具铺':'绍兴府家具铺', '宁波跑船':'宁波府商船',
        '宁波竹林':'宁波府竹林', '松江蟹田':'松江府蟹田',
        '徽州特产生产':'徽州府特产生产', '绍兴商品生产':'绍兴府商品生产',
    }
    for place in places:
        old=place['name']
        if old in labels:
            place.update(name=short_cities(labels[old]),aliases=[old,labels[old]])
            if old=='越州商行':
                place['aliases'].extend(['绍兴越州商行','绍兴府越州商行'])
    production=tasks('ProductionFacility')
    expected={lang['Task']['Jiangnan'+task]['name'] for task in production}
    outputs=facility_outputs()
    assert set(outputs)==expected, set(outputs)^expected
    for task in production:
        name=lang['Task']['Jiangnan'+task]['name']
        landmark(name,name,'生产',task)
        places[-1].update(district=True,products=outputs[name])
        if name=='改良农田':
            places[-1]['aliases']=['水稻','黑棉桃','黑胡桃']
    ids=[k for place in places for k in place['ids']]
    assert len(ids)==len(set(ids))
    required=set(sum((tasks(g) for g in ['ExclusiveGameplay','PostStation','CityProduction','ProductionFacility']),[]))
    required.update(['TaxHarvest','DockHarvest','WarehouseInventory','CityAllocation'])
    assert required==set(ids),required.symmetric_difference(ids)
    data={}
    office=['Alas','DispatchSettings','TaskTiers','TaskPriority','Restart','Signin','TaskReward','BagScan',
            *tasks('AuxiliaryInformation')]
    for short in ids+office:
        task=short if short in ('Restart','Alas') else 'Jiangnan'+short
        groups=[]
        for group, fields in args[task].items():
            if group=='Storage':continue
            labels=lang[group]
            controls=[]
            for key, field in fields.items():
                if key in ('PreferredResidents','PreferredCaptains'):continue
                if field.get('display') in ('hide','disabled') or field['type']=='button':continue
                label=labels[key]
                control={k:v for k,v in field.items() if k in ('type','value','validate')}
                control.update(key=key,name=label['name'],help=label.get('help',''))
                if key=='UseSpecialTask':control['name']='使用特殊人物'
                if field['type']=='select':
                    control['options']=[[v,label.get(str(v),str(v))] for v in field['option']]
                controls.append(control)
            if controls:
                groups.append(dict(id=group,name=labels['_info']['name'],fields=controls))
        info=lang['Task'][task]
        help_text=info.get('help','').replace('粮草、间隔、队长和地图选择','粮草、间隔和地图选择').replace('产物和派工在「生产设施设置」中调整。','点击下方设施调整生产设置。')
        display=str if short in production else short_cities
        for group in groups:
            group['name']=display(group['name'])
            for field in group['fields']:
                field['name']=display(field['name'])
                field['help']=display(field['help'])
                if 'options' in field:
                    field['options']=[[value,display(label)] for value,label in field['options']]
        data[short]={**info,'name':display(info['name']),'help':display(help_text),'groups':groups}
    data['AuxiliaryCityLayout']['cities']=metadata['CITY_KEY_TO_NAME']
    data['AuxiliaryCityLayout']['tasks']=metadata['CITY_KEY_TO_PRODUCTION_TASK']
    activities=constant('../residents/resident_reservation.py','ACTIVITIES')
    data['SpecialResidentReservation']={
        'name':'全局人物筛选',
        'activities':{key:names[0] for key,names in activities.items()},
        'activityAliases':activities,
        'products':constant('multi_product_production.py','FACILITY_PRODUCTS'),
        'groups':[dict(id='reserved_global',name='全局人物筛选',fields=[
            dict(key='Rules',type='textarea',name='人物规则',value='')])]}
    # The merchant grid is stored separately from the ordinary warehouse grid.
    resources=run_path(str(root.parent/'module/jiangnan/core/resource.py'))
    merchant=resources['SHAOXING_MERCHANT_RESOURCE_ROWS']
    data['WarehouseInventory']['shared']=resources['SPECIAL_GROUPS']
    data['WarehouseInventory']['merchant']=[item for row in merchant for item in row]
    warehouses=data['AuxiliaryWarehouseLayout']['groups']
    warehouses[0]['name']='普通仓库'
    warehouses.append(dict(id='Storage.Storage',name='商行仓库',fields=[dict(
        key='MerchantDistribution',name='商行货物位置分布',type='textarea',help='',
        value='\n'.join(f"{i}: {', '.join(row)}" for i,row in enumerate(merchant,1)))]))
    for place in places:
        if place['name'] in ('物资调配','朝暮鼓','税课司','仓库'):
            suffix='码头' if place['name']=='物资调配' else place['name']
            place['aliases']=[short_cities(city)+suffix for city in metadata['KNOWN_CITIES']]
    ports={g['id'].removeprefix('dock_') for g in data['DockHarvest']['groups'] if g['id'].startswith('dock_')}
    routes={g['id'] for g in data['CityAllocation']['groups'] if g['id'] not in ('Scheduler','AllocationSettings')}
    assert ports==routes and ports,ports^routes
    art=sorted({p['art'] for p in places}|{'调度簿','机务','案卷','玉印','展开名册','舆图','铁锤','宝船船队','官署','每日任务','行囊','计时','雅笔斋','点墨行','澄心纸阁','枕砚堂','建材商栈','特产商栈','便民商栈','文化商栈'})
    for name in art:
        assert any((root/'assets/art'/f'{name}.{ext}').is_file() for ext in ('png','webp')),name
    topology=json.loads((root.parent/'assets/jiangnan/logistics/grand_canal/map/topology.json').read_text('utf8'))
    png_art=json.dumps([k for k in art if (root/"assets/art"/f"{k}.png").is_file()],ensure_ascii=False)
    bundle=json.dumps([places,data,art,topology['segments']],ensure_ascii=False,separators=(',',':'))
    (root/'catalog.js').write_text(f'const [catalog,definitions,illustrations,canalSegments]='+bundle+f';\nconst pngArt=new Set({png_art});\n','utf8')
    print(len(places),'buildings,',len(data),'tasks,',sum(len(g['fields']) for t in data.values() for g in t['groups']),'controls')
    return art
