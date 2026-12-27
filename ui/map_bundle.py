"""Bundle the original Jiangnan editors, layouts and map viewers without device dependencies."""
import ast
import hashlib
import json
import re
from base64 import b64encode
from pathlib import Path
from runpy import run_path

project = Path(__file__).resolve().parents[1]
assets = project / 'assets/jiangnan'
theme = assets / 'map-theme.css'


def text(path):
    return path.read_text('utf-8')


def data(path):
    return json.loads(text(path))


def image(path):
    mime = 'webp' if path.suffix == '.webp' else 'jpeg'
    return f'data:image/{mime};base64,' + b64encode(path.read_bytes()).decode()


def viewer(folder, *extra):
    page = text(folder/'overview.html')
    styles = re.findall(r'<style>(.*?)</style>', page, re.S)
    body = re.split(r'<body\b[^>]*>', page, maxsplit=1)[1].split('</body>', 1)[0]
    scripts = re.findall(r'<script>(.*?)</script>', body, re.S)
    markup = re.sub(r'<script\b[^>]*>.*?</script>', '', body, flags=re.S)
    if (folder/'viewer.css').exists():
        styles.append(text(folder/'viewer.css'))
    code = '\n;\n'.join(scripts + [text(folder/name) for name in extra])
    return dict(html='<style>'+'\n'.join(styles)+'</style><div class="map-shell">'+markup+'</div>', code=code)


def layout(folder, key, title, suffix=''):
    original = folder/f'layout{suffix}.json'
    local = folder/f'layout{suffix}.local.json'
    return dict(original=data(original), layout=data(local if local.exists() else original),
                callbackId=key, key=key, title=title)


def bundle():
    grid = assets/'production/ningbo_bamboo/map'
    crab = assets/'production/songjiang_crab_field'
    trade = assets/'activities/shaoxing_trade_house/map'
    inn = assets/'inn/map'
    canal = assets/'logistics/grand_canal/map'
    island = data(crab/'island.json')
    land = {(x,y) for y,left,right in island['rows'] for x in range(left,right+1)}
    seeds = [layout(grid,'ningbo','宁波府'), layout(crab,'songjiang','松江蟹田')]
    seeds[1]['island'] = dict(land=sorted(land-set(map(tuple,island['bridges']))), bridges=island['bridges'])
    src = project/'module/jiangnan'
    categories = run_path(str(src/'core/resource.py'))['SHAOXING_MERCHANT_CATEGORIES']
    tree = ast.parse(text(src/'activities/shaoxing_trade_layout.py'))
    def constant(name):
        node = next(n.value for n in tree.body if isinstance(n,ast.Assign) and n.targets[0].id==name)
        if name=='SCENERY_TYPES':
            return {k.value:{a.arg:ast.literal_eval(a.value) for a in v.keywords} for k,v in zip(node.keys,node.values)}
        return ast.literal_eval(node)
    for upstairs in (False, True):
        seed = layout(trade, 'shaoxing-trade'+('-upstairs' if upstairs else ''),
                      '越州商行'+('二楼' if upstairs else '一楼'), '.upstairs' if upstairs else '')
        products = {p:c for c in constant('FLOOR_CATEGORIES')[upstairs] for p in categories[c]}
        scenery = constant('SCENERY_TYPES')
        seed.update(products=list(products),productCategories=products,upstairs=upstairs,
                    shelfLevels=constant('SHELF_LEVELS'),defaultLevel=constant('DEFAULT_SHELF_LEVEL'),
                    sceneryTypes={k:scenery[k] for k in constant('FLOOR_SCENERY')[upstairs]})
        seeds.append(seed)
    instance = hashlib.sha256(b'alas').hexdigest()[:16]
    record = project/'log/inn_map'/f'state-{instance}.json'
    obs = data(record) if record.is_file() else {}
    seeds.append(dict(instance=instance,assetBase='',picture=image(inn/'foundation.webp'),
                      observation={k:obs[k] for k in ('matched','observed_at','location','reason') if k in obs}))
    seeds.append(dict(assetBase='',tiles={p.stem:image(p) for p in (canal/'tiles/l4').glob('*.jpg')}))
    hotel = viewer(inn,'viewer.js')
    hotel['code'] = hotel['code'].replace("assetBase+'foundation.webp'",'seed.picture').replace(
        "const response=await fetch(assetBase+'state-'+instance+'.json',{cache:'no-store',signal});",
        "if(!seed.observation.observed_at)return; const response={ok:true,json:()=>seed.observation};").replace(
        'setInterval(refreshObservation,5000)','null').replace("'yingtian-inn-", "'preview-yingtian-inn-")
    river = viewer(canal,'map_tiles.js','custom_route.js')
    river['html'] = river['html'].replace('href="overview_preview.jpg"', 'href="'+image(canal/'overview_preview.jpg')+'"')
    river['code'] = re.sub(r'const factor = mapPixelsPerScreenPixel[^;]+;', 'const factor = mapPixelsPerScreenPixel > 12 ? 16 : 4;',river['code'])
    river['code'] = re.sub(r"image.setAttribute\('href', [^;]+;", "image.setAttribute('href',seed.tiles[column+'_'+row]);",river['code'])
    shop = dict(html=text(trade/'overview.html'),code=text(trade/'editor.js').replace(
        '已保存到脚本','已保存到本机样板').replace('"jn-route:"','"preview-jn-route:"'))
    board = viewer(grid)
    result = dict(grid=board,shop=shop,hotel=hotel,river=river,seeds=seeds,theme=text(theme))
    return 'const mapBundle='+json.dumps(result,ensure_ascii=False,separators=(',',':')).replace('<',r'\u003c')+';\n'
