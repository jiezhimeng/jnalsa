"""Bundled map and template paths shared by recognition and the WebUI."""

from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]
ASSET_ROOT = PROJECT_ROOT / 'assets' / 'jiangnan'
CANAL_MAP_DIR = ASSET_ROOT / 'logistics' / 'grand_canal' / 'map'
INN_MAP_DIR = ASSET_ROOT / 'inn' / 'map'
INN_MAP_STATE_DIR = PROJECT_ROOT / 'log' / 'inn_map'
NINGBO_MAP_DIR = ASSET_ROOT / 'production' / 'ningbo_bamboo' / 'map'
SONGJIANG_MAP_DIR = ASSET_ROOT / 'production' / 'songjiang_crab_field'
POST_STATION_ASSETS = ASSET_ROOT / 'post_station'
