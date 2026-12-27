"""Mount bundled map viewers inside the current task page."""

import re
from functools import lru_cache

from pywebio.output import put_html, put_warning
from pywebio.session import run_js

from module.jiangnan.asset_paths import ASSET_ROOT, CANAL_MAP_DIR, INN_MAP_DIR
from module.jiangnan.inn.inn_map import map_instance_id
from module.logger import logger


@lru_cache(maxsize=3)
def map_parts(path):
    """Read the bundled page's styles, markup and inline scripts."""
    page = path.read_text(encoding='utf-8')
    styles = re.findall(r'<style>(.*?)</style>', page, flags=re.S)
    body = re.split(r'<body\b[^>]*>', page, maxsplit=1)[1].split('</body>', 1)[0]
    scripts = re.findall(r'<script>(.*?)</script>', body, flags=re.S)
    markup = re.sub(r'<script\b[^>]*>.*?</script>', '', body, flags=re.S)
    return '\n'.join(styles), markup, '\n'.join(scripts)


@lru_cache(maxsize=1)
def map_theme():
    return (ASSET_ROOT / 'map-theme.css').read_text(encoding='utf-8')


def put_embedded_map(map_id, markup, styles, script, **data):
    # The older editors use short IDs and page-level CSS. Scope both to
    # their own DOM while keeping the map on the task page's scroll surface.
    put_html(f'<div id="{map_id}" class="embedded-task-map"></div>')
    run_js('''
        (() => {
            const mapHost = document.getElementById(mapId);
            if (!mapHost) return;
            const mapRoot = mapHost.attachShadow({mode:'open'});
            mapRoot.innerHTML = mapMarkup;
            const lifetime = new AbortController();
            const mapSignal = lifetime.signal;
            const mounted = new MutationObserver(() => {
                if (mapHost.isConnected) return;
                lifetime.abort();
                mounted.disconnect();
            });
            mounted.observe(document.getElementById("pywebio-scope-content") || mapHost.parentNode,
                            {childList:true,subtree:true});
    ''' + script + '''
        })();
    ''', mapId=map_id, mapMarkup=f'<style>{styles}\n{map_theme()}</style><div class="map-shell">{markup}</div>', **data)


@lru_cache(maxsize=2)
def _viewer_assets(directory, scripts, stylesheet=None):
    styles, markup, inline = map_parts(directory / 'overview.html')
    if stylesheet:
        styles = (directory / stylesheet).read_text(encoding='utf-8')
    styles = styles.replace(':root', ':host') + '\n' + '''
        :host{display:block;min-width:0}
    '''
    script = '\n;\n'.join([inline, *[(directory / name).read_text(encoding='utf-8') for name in scripts]])
    return styles, markup, script


def put_inn_map(config_name):
    try:
        styles, markup, script = _viewer_assets(INN_MAP_DIR, ('viewer.js',), 'viewer.css')
        if not (INN_MAP_DIR / 'foundation.webp').is_file():
            raise FileNotFoundError('foundation.webp')
    except (OSError, UnicodeError, IndexError) as exc:
        logger.warning(f'客栈地图载入失败：{exc}')
        put_warning('客栈地图文件不完整。')
        return
    put_embedded_map('inn-map-viewer', markup, styles, script,
                     seed={'instance': map_instance_id(config_name), 'assetBase': '/inn-map/'})


def put_canal_map(route, point):
    try:
        styles, markup, script = _viewer_assets(CANAL_MAP_DIR, ('map_tiles.js', 'custom_route.js'))
        if not (CANAL_MAP_DIR / 'overview_preview.jpg').is_file():
            raise FileNotFoundError('overview_preview.jpg')
    except (OSError, UnicodeError, IndexError) as exc:
        logger.warning(f'大运河地图载入失败：{exc}')
        put_warning('大运河地图文件不完整。')
        return
    markup = markup.replace('href="overview_preview.jpg"', 'href="/canal-map/overview_preview.jpg"')
    put_embedded_map('canal-map-viewer', markup, styles, script,
                     seed={'route': route, 'point': point, 'assetBase': '/canal-map/'})
