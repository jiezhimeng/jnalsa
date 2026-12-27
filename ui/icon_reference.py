"""Generate the icon cross-reference from the same assets as the WebUI build."""
import csv
import json
import re
from pathlib import Path


def write_icon_reference(root, images, bag_index):
    def read(path):
        return (root / path).read_text(encoding='utf-8')

    sources = json.loads(read('sources.json'))
    towns = json.loads(read('references/towns.json'))
    portraits = json.loads(read('references/portraits.json'))
    apk_art = json.loads(read('references/apk-art.json'))
    catalog = json.JSONDecoder().raw_decode(read('catalog.js').split('canalSegments]=', 1)[1])[0][0]
    art = {Path(path).stem: path for path in images if path.startswith('art/')}
    rows = []
    covered = set()

    def add(group, name, path='', *, source='', bundle='', offset='', note=''):
        if path:
            if path != 'assets/gui/icon/alas.svg':
                assert (root / 'assets' / path).is_file(), path
            covered.add(path)
        if path in apk_art:
            entry = apk_art[path]
            source, bundle, offset = entry['path'], entry['bundle'], entry['offset']
        source = source or sources.get(path, '') or sources.get(Path(path).stem, '')
        status = ('已打包' if path in images or path == 'assets/gui/icon/alas.svg'
                  else '项目素材' if path else '扫描去底')
        rows.append((group, name, Path(path).stem, status, path, source, bundle, offset, note))

    page_names = dict(re.findall(r'data-act="nav:(\d+)"[^>]*>([^<]+)</button>', read('index.html')))
    nav_art = re.search(r'const navArt=\{([^}]+)\}', read('app.js')).group(1)
    for page, icon in re.findall(r"(\d+):'([^']+)'", nav_art):
        add('左侧导航', page_names[page], art[icon])
    for item in catalog:
        group = '百工司 · 生产设施' if item.get('district') else '任务与建筑'
        add(group, item['name'], art[item['art']],
            note='别名：' + '、'.join(item['aliases']) if item.get('aliases') else '')
    for group, name, icon in (
        ('布政司', '每日任务', '每日任务'), ('布政司', '定时重启', '计时'),
        ('布政司', '调度设置', '调度簿'), ('布政司', '行囊扫描', '行囊'),
        ('机务司', '设备连接', '机务'), ('机务司', '运行节奏', '计时'),
        ('机务司', '异常处理', '案卷'),
        ('分店设置', '普通商栈', '商栈'),
        *(('分店设置', name, name) for name in
          ('雅笔斋', '点墨行', '澄心纸阁', '枕砚堂', '建材商栈', '特产商栈', '便民商栈', '文化商栈')),
    ):
        add(group, name, art[icon])

    for path in sorted(images):
        name = Path(path).stem
        if path.startswith('towns/'):
            entry = towns[name]
            add('城镇', name, path, source=entry['path'], bundle=entry['bundle'], offset=entry['offset'])
        elif path.startswith('wares/'):
            add('货物', name, path)
        elif path.startswith('portraits/'):
            add('居民头像', name, path, source=portraits[name])
        elif path.startswith('art/头像_'):
            add('居民头像', name.removeprefix('头像_'), path)

    for key, entry in sorted(bag_index.items()):
        group, name = key.split(':', 1)
        label = {'balance': '行囊余额', 'items': '行囊道具', 'tasks': '行囊任务物品'}[group]
        if entry:
            add(label, name, 'bag/' + entry['file'], source=entry['path'],
                bundle=entry['bundle'], offset=entry['offset'])
        else:
            add(label, name, note='当前浏览器从行囊扫描记录提取图案')

    add('浏览器', '江南巡抚页签图标', 'assets/gui/icon/alas.svg',
        note='项目启动器原有图标')
    for folder in ('art', 'bag', 'portraits', 'towns', 'wares'):
        for file in sorted((root / 'assets' / folder).iterdir()):
            if file.suffix.lower() not in ('.png', '.webp', '.jpg', '.jpeg', '.svg'):
                continue
            path = f'{folder}/{file.name}'
            if path not in covered:
                add('其他图标素材', file.stem, path)
    assert set(images) <= covered, set(images) - covered

    with (root / 'references/图标对照.csv').open('w', newline='', encoding='utf-8-sig') as file:
        writer = csv.writer(file)
        writer.writerow(('位置', '名称', '当前图标', '状态', '文件', '原始资源路径或来源',
                         '游戏资源包', '解包数据偏移', '说明'))
        writer.writerows(rows)
