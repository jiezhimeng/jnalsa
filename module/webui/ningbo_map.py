"""Embed the grid map editors with local autosave."""

from uuid import uuid4
from functools import partial

from pywebio.io_ctrl import output_register_callback
from pywebio.output import put_html, put_warning
from pywebio.session import run_js

from module.config.deep import deep_get
from module.jiangnan.activities import shaoxing_trade_layout
from module.jiangnan.logistics.inventory_state import JiangnanInventoryState
from module.jiangnan.production.ningbo_map import (
    MAP_DIR, load_layout, load_original_layout, save_layout,
)
from module.jiangnan.storage.map_layout_store import LayoutChangedError
from module.jiangnan.production import songjiang_crab_layout
from module.logger import logger
from module.webui.map_embed import map_parts, map_theme, put_embedded_map


# Keep the editor and its callback protocol on the same version for this process.
try:
    MAP_STYLES, MAP_TEMPLATE, MAP_EDITOR = map_parts(MAP_DIR / 'overview.html')
    MAP_STYLES = MAP_STYLES.replace(':root', ':host')
except (OSError, UnicodeError, IndexError) as exc:
    logger.warning(f'宁波府地图页面载入失败：{exc}')
    MAP_STYLES = MAP_TEMPLATE = MAP_EDITOR = None

try:
    SHAOXING_TEMPLATE = (shaoxing_trade_layout.MAP_DIR / 'overview.html').read_text(encoding='utf-8')
    SHAOXING_EDITOR = (shaoxing_trade_layout.MAP_DIR / 'editor.js').read_text(encoding='utf-8')
except (OSError, UnicodeError) as exc:
    logger.warning(f'越州商行地图页面载入失败：{exc}')
    SHAOXING_TEMPLATE = SHAOXING_EDITOR = None


def put_ningbo_map(config):
    _put_grid_map('ningbo', '宁波府', load_original_layout, lambda: load_layout(config), save_layout)


def put_songjiang_crab_map():
    _put_grid_map('songjiang', '松江蟹田', songjiang_crab_layout.load_original_layout,
                  songjiang_crab_layout.load_layout, songjiang_crab_layout.save_layout,
                  island_loader=songjiang_crab_layout.load_island)


def put_shaoxing_trade_map(config, *, upstairs=False):
    products = shaoxing_trade_layout.FLOOR_PRODUCTS[upstairs]
    scenery = {name: shaoxing_trade_layout.SCENERY_TYPES[name]
               for name in shaoxing_trade_layout.FLOOR_SCENERY[upstairs]}
    raw = deep_get(config, JiangnanInventoryState._merchant_inventory_key(), '')
    inventory = JiangnanInventoryState.parse_inventory(str(raw or ''))
    _put_grid_map('shaoxing-trade-upstairs' if upstairs else 'shaoxing-trade',
                  '越州商行二楼' if upstairs else '越州商行一楼',
                  partial(shaoxing_trade_layout.load_original_layout, upstairs=upstairs),
                  partial(shaoxing_trade_layout.load_layout, upstairs=upstairs),
                  partial(shaoxing_trade_layout.save_layout, upstairs=upstairs),
                  template=SHAOXING_TEMPLATE, script=SHAOXING_EDITOR, styles=None,
                  extra_data={'products': tuple(products), 'inventory': inventory,
                              'sceneryTypes': scenery,
                              'shelfLevels': shaoxing_trade_layout.SHELF_LEVELS,
                              'defaultLevel': shaoxing_trade_layout.DEFAULT_SHELF_LEVEL,
                              'productCategories': products,
                              'upstairs': upstairs})


def _put_grid_map(key, title, read_original, read_layout, write_layout, island_loader=None,
                  template=MAP_TEMPLATE, script=MAP_EDITOR, styles=MAP_STYLES, extra_data=None):
    if template is None or script is None:
        put_warning(f'{title}地图载入失败，请检查地图文件。')
        return
    try:
        original = read_original()
        layout = read_layout()
        island = island_loader() if island_loader else None
    except (OSError, ValueError, KeyError) as exc:
        logger.warning(f'{title}地图载入失败：{exc}')
        put_warning(f'{title}地图载入失败，请检查地图文件。')
        return
    map_id = f'{key}-map-' + uuid4().hex
    saved_revision = 0

    def autosave(snapshot):
        nonlocal layout, saved_revision
        if not isinstance(snapshot, dict):
            return
        revision = snapshot.get('revision')
        if type(revision) is not int or revision <= 0 or revision < saved_revision:
            return
        status = 'saved'
        if revision > saved_revision:
            try:
                layout = write_layout(snapshot.get('layout'), previous=layout)
                saved_revision = revision
            except LayoutChangedError:
                status = 'conflict'
            except Exception as exc:
                logger.exception(exc)
                status = 'failed'
        run_js('''
            document.getElementById(mapId)?.layoutSaved?.(revision, status, route);
        ''', mapId=map_id, revision=revision, status=status, route=layout.get('route'))

    callback_id = output_register_callback(autosave, serial_mode=True)
    payload = {
        'original': original, 'layout': layout, 'callbackId': callback_id,
        'title': title, 'key': key, 'island': island,
        **(extra_data or {}),
    }
    if styles is None:
        put_html(template.replace('YUEZHOU_MAP_ID', map_id) + f'<style>{map_theme()}</style>')
        run_js(script, mapId=map_id, seed=payload)
    else:
        put_embedded_map(map_id, template, styles, script, seed=payload)
