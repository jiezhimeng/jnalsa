"""Build the offline preview with no runtime file requests."""
from pathlib import Path
from base64 import b64encode
import json
import re
from catalog import export
from icon_reference import write_icon_reference
from map_bundle import bundle

icons=export()

root = Path(__file__).resolve().parent
def read(name):
    return (root / name).read_text(encoding="utf-8")

# Offline sample must never include an instance, gameplay history or credentials.
definitions = json.JSONDecoder().raw_decode(read('catalog.js').split('canalSegments]=', 1)[1])[0][1]
defaults = {}
for task, definition in definitions.items():
    owner = task if task in ('Restart', 'Alas') else 'Jiangnan' + task
    for group in definition['groups']:
        for field in group['fields']:
            defaults[f"{owner}.{group['id']}.{field['key']}"] = field['value']
sample = dict(time='2000-01-01 00:00:00+08:00', values=defaults, missing=[], bag={},
              prefs=dict(pins=[], tracked={}), jobs={}, balances={}, capacities={},
              inputs={}, checks={}, shipments=[])
payload = json.dumps(sample, ensure_ascii=False, separators=(',', ':')).replace('<', r'\u003c')
(root / 'snapshot.js').write_text('const snapshot=' + payload + ';\n', encoding='utf8')

images = {}
for name in icons:
    ext='png' if (root/'assets/art'/f'{name}.png').is_file() else 'webp'
    path=f'art/{name}.{ext}'
    images[path]=f'data:image/{ext};base64,'+b64encode((root/"assets"/path).read_bytes()).decode()
for icon in (root/"assets").glob('art/头像_*.webp'):
    images['art/'+icon.name]='data:image/webp;base64,'+b64encode(icon.read_bytes()).decode()
for icon in [*(root/"assets").glob('towns/*.png'), *(root/"assets").glob('wares/*.png'), *(root/"assets").glob('portraits/*.png'), *(root/"assets").glob('bag/*.png')]:
    images[icon.relative_to(root/"assets").as_posix()]='data:image/png;base64,'+b64encode(icon.read_bytes()).decode()
bag_index = json.loads(read('assets/bag/index.json'))
bag_art = {key: 'bag/' + entry['file'] if entry else None for key, entry in bag_index.items()}
assert all(path is None or path in images for path in bag_art.values())
write_icon_reference(root, images, bag_index)
html = read("index.html").replace('<link rel="stylesheet" href="styles/style.css">', '<style>' + read('styles/style.css') + '</style>')
# Reuse the original launcher portrait without exposing a static asset directory.
icon_svg = (root.parent / 'assets/gui/icon/alas.svg').read_text(encoding='utf8')
portrait = re.search(r'xlink:href="(data:image/png;base64,[^"]+)"', icon_svg).group(1)
html = html.replace('</head>', f'<link rel="icon" href="{portrait}"></head>')
js = read('app.js')
js = ('const assets=' + json.dumps(images, ensure_ascii=False) + ';\n'
      'const bagArt=' + json.dumps(bag_art, ensure_ascii=False) + ';\n' + js)

def embed(match):
    src = match.group(1)
    code = js if src == 'app.js' else read(src)
    if src == 'pages/geography.js':
        code = bundle() + code
    return '<script>' + code + '</script>'

html = re.sub(r'<script src="([^"]+)"></script>', embed, html)
html += '<!-- Game artwork sources\n' + read('sources.json') + ' -->'
(root / 'dist').mkdir(exist_ok=True)
(root / 'dist' / '江南巡抚.html').write_text(html, encoding='utf-8')
