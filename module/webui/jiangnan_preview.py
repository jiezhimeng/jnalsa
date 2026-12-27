"""Authenticated UI session for 江南巡抚. Never use offline values for live writes."""
import hashlib
import re
import time
from functools import lru_cache
import json
import math
from datetime import datetime
from pathlib import Path
from secrets import token_hex

from pywebio.io_ctrl import output_register_callback
from pywebio.session import run_js

from module.config.deep import deep_get
from module.config.utils import filepath_config, read_file
from module.jiangnan.storage import bag
from module.jiangnan.residents.resident_reservation import global_rules_text
from module.jiangnan.support.auxiliary_schedule import GROUPS
from module.jiangnan.support.debug import debug_task_names
from module.logger import logger

ROOT = Path(__file__).resolve().parents[2] / 'ui'
HTML = ROOT / 'dist' / '江南巡抚.html'
HOST = ROOT / 'bridge' / 'host.js'
PUSH = 'Alas.Error.OnePushConfig'
RESIDENT_RULES = 'JiangnanSpecialResidentReservation.reserved_global.Rules'


def stamp(path):
    try:
        stat = path.stat()
        return stat.st_mtime_ns, stat.st_size, stat.st_ino
    except FileNotFoundError:
        return None


def scheduler_state(manager):
    if not manager.active:
        return 'stopped'
    if manager.alive and manager._active_func != 'alas':
        return 'logout' if manager._active_func == 'JiangnanLogout' else 'busy'
    return 'running'


def fields():
    text = (ROOT / 'catalog.js').read_text('utf8').split('canalSegments]=', 1)[1]
    definitions = json.JSONDecoder().raw_decode(text)[0][1]
    return {'.'.join((task if task in ('Alas', 'Restart') else 'Jiangnan'+task, group['id'], f['key'])): f
            for task, item in definitions.items() for group in item['groups'] for f in group['fields']
            if f['type'] != 'state' and f['key'] != 'OnePushConfig'}


def values(config, schema):
    result = {}
    for path, field in schema.items():
        value = global_rules_text(config) if path == RESIDENT_RULES else deep_get(config, path, field['value'])
        result[path] = str(value) if isinstance(value, datetime) else value
    return result


def validate(field, value):
    kind = field['type']
    if kind == 'select':
        return any(type(v) is type(value) and v == value for v, _ in field['options'])
    if kind == 'checkbox':
        return type(value) is bool
    if kind == 'datetime':
        return isinstance(value, str) and str(datetime.fromisoformat(value)) == value
    if type(field['value']) in (int, float):
        if type(value) not in (int, float) or not math.isfinite(value):
            return False
        if type(field['value']) is int and type(value) is not int:
            return False
        if field['key'] == 'ScreenshotInterval':
            return .1 <= value <= .3
        if field['key'] == 'ScreenshotLength':
            return 1 <= value <= 300
        return value >= 0 if field['key'] == 'TaskHoardingDuration' else True
    return (value is None and field['value'] is None) or (isinstance(value, str) and len(value) <= 65536)


def project(ledger, production, farm):
    jobs = {}
    for city, state in production.get('cities', {}).items():
        groups = dict(state.get('facilities', {}))
        groups['农田'] = farm.get('cities', {}).get(city, {})
        for name, fac in groups.items():
            for index, item in fac.get('buildings', {}).items():
                jobs.setdefault(name, []).append(dict(city=city, index=index, **{
                    k: item[k] for k in ('state', 'resource', 'amount', 'finish_at', 'updated_at') if k in item}))
    return dict(jobs=jobs, capacities=ledger.get('special_capacities', {}),
                inputs=ledger.get('production_inputs', {}),
                checks={city: {k: row.get(k) for k in ('scan_time', 'retry_times', 'failed_checks')}
                        for city, row in ledger.get('inventory_snapshot', {}).items()},
                shipments=[{k: row.get(k) for k in ('source', 'destination', 'resource', 'amount',
                                                    'finish_at', 'destination_credited_at')}
                           for row in ledger.get('shipments', []) if row.get('status') == 'transporting'])


class Session:
    def __init__(self, gui):
        self.gui = gui
        self.profile = gui.alas_name
        self.config = gui.alas_config
        self.schema = fields()
        self.cache = {}
        self.layouts = {}
        self.push_value = deep_get(self.config.read_file(self.profile), PUSH)

    def changed(self, key, signature, read):
        if key not in self.cache or self.cache[key][0] != signature:
            self.cache[key] = (signature, read())
        return self.cache[key][1]

    def snapshot(self):
        path = Path(filepath_config(self.profile))
        config = self.changed('config', stamp(path), lambda: read_file(str(path)))
        paths = [Path('jiangnan_'+name+'_state.json') for name in ('warehouse', 'production', 'farm')]
        signs = [stamp(p) for p in paths]
        def latest():
            return project(*(json.loads(p.read_text('utf-8-sig')) if sign else {}
                             for p, sign in zip(paths, signs)))
        data = self.changed('ledger', signs, latest)
        days = bag.history(self.profile)
        folder = bag.directory(self.profile)
        history = self.changed('bag', [(d, stamp(folder/(d+'.json'))) for d in days],
                               lambda: {d: bag.load(self.profile, d) for d in days})
        return dict(data, time=str(datetime.now().replace(microsecond=0)), values=values(config, self.schema),
                    missing=[], bag=history, balances=bag.balances(self.profile),
                    prefs=bag.preferences(self.profile),
                    debug=debug_task_names(config), queue=getattr(self.gui, 'jn_columns', {}))

    def save(self, message):
        changes, base = message['changes'], message['base']
        if not isinstance(changes, dict) or not changes or not isinstance(base, dict):
            raise ValueError('No edits')
        for k, v in changes.items():
            if k not in self.schema or not validate(self.schema[k], v):
                raise ValueError('Invalid field')
        with self.config.file_lock(self.profile):
            current = read_file(filepath_config(self.profile))
            existing = values(current, self.schema)
            if any(k not in base or existing[k] not in (base[k], v) for k, v in changes.items()):
                raise RuntimeError('conflict')
            self.gui._save_config(dict(changes), self.profile, self.config, live=True)

    def notification(self, text):
        import yaml
        if not isinstance(text, str) or not 0 < len(text) <= 16384:
            raise ValueError('Invalid push settings')
        config = {}
        for part in yaml.safe_load_all(text):
            if not isinstance(part, dict):
                raise ValueError('Invalid push settings')
            config.update(part)
        if 'provider' not in config:
            raise ValueError('Missing provider')
        with self.config.file_lock(self.profile):
            if deep_get(self.config.read_file(self.profile), PUSH) != self.push_value:
                raise RuntimeError('conflict')
            self.gui._save_config({PUSH: text}, self.profile, self.config, live=True)
            self.push_value = text

    def maps(self, message):
        from module.jiangnan.production import ningbo_map, songjiang_crab_layout
        from module.jiangnan.activities import shaoxing_trade_layout
        from module.jiangnan.inn.inn_map import map_instance_id
        from module.jiangnan.storage.map_layout_store import LayoutChangedError
        index = message['index']
        if index == 4:
            instance = map_instance_id(self.profile)
            path = Path('log/inn_map/state-'+instance+'.json')
            return dict(instance=instance, observation=json.loads(path.read_text('utf8')) if path.exists() else {})
        if index not in (0, 1, 2, 3):
            raise ValueError('Unknown map')
        editor = (ningbo_map, songjiang_crab_layout, shaoxing_trade_layout, shaoxing_trade_layout)[index]
        options = dict(upstairs=index == 3) if index >= 2 else {}
        if message['action'] == 'map-save':
            if message['version'] != self.layouts[index][0]:
                raise RuntimeError('conflict')
            try:
                layout = editor.save_layout(message['layout'], previous=self.layouts[index][1], **options)
            except LayoutChangedError as exc:
                raise RuntimeError('conflict') from exc
        else:
            layout = editor.load_layout(self.config.data) if not index else editor.load_layout(**options)
        version = token_hex(8)
        self.layouts[index] = (version, layout)
        return dict(layout=layout, version=version)



@lru_cache(maxsize=2)
def web_icon(src):
    """Limit oversized navigation icons to a high-DPI web rendition."""
    if len(src) < 100000:
        return src
    from base64 import b64decode, b64encode
    from io import BytesIO
    from PIL import Image
    try:
        with Image.open(BytesIO(b64decode(src.split(',', 1)[1]))) as icon:
            icon.thumbnail((256, 256), Image.LANCZOS)
            buf = BytesIO()
            icon.save(buf, format='WEBP', quality=93, method=3)
            return 'data:image/webp;base64,' + b64encode(buf.getvalue()).decode()
    except (OSError, ValueError, KeyError):
        return src


def web_revision(path):
    return (stamp(path), stamp(HOST.with_name('library.js'))) if path.is_file() else None


@lru_cache(maxsize=1)
def static_parts(path, revision):
    """Keep the published document immutable for the duration of a mount."""
    # Discard the entire offline payload before sending the document to the browser.
    document = path.read_bytes()
    start = document.index(b'<script>const snapshot=')
    stop = document.index(b'</script>', start) + len(b'</script>')
    before = document[:start].decode().replace('\r\n', '\n')
    after = document[stop:].decode().replace('\r\n', '\n')
    del document
    for old, new in (
        ('已保存在本机样板', '正在保存'), ('已保存到本机样板', '正在保存'),
        ('离线快照 · 修改仅保存在本机', '修改后自动保存到脚本'),
        ('沿用脚本设置项 · 更改仅在样板内自动保存', '修改后自动保存到脚本'),
        ('离线倒计时不会触发重启。', ''), ('离线快照', '最近同步'),
        ('本机样板', '脚本'), ('地块已调整，需由正式脚本重新规划', '保存后更新路线'),
    ):
        after = after.replace(old, new)
    if not after.rstrip().endswith('-->') or web_revision(path) != revision:
        raise ValueError('Incomplete UI build')
    parts = {}

    def split(text):
        # Restart at script boundaries so editing CSS does not invalidate the artwork.
        keys = []
        for section in text.replace('<script>', '\0<script>').split('\0'):
            for start in range(0, len(section), 384 * 1024):
                chunk = section[start:start + 384 * 1024]
                key = hashlib.sha256(chunk.encode()).hexdigest()
                parts[key] = chunk
                keys.append(key)
        return keys

    # Only discard recognition crops when the published page actually has the icon.
    art = {}
    if 'const bagArt=' in after:
        art, _ = json.JSONDecoder().raw_decode(after.split('const bagArt=', 1)[1])
    # Keep the offline export intact. The web session needs only navigation art at paint.
    deferred = {}
    if 'const mapBundle=' in after and 'const assets=' in after:
        start = after.index('const mapBundle=') + len('const mapBundle=')
        end = after.index(';\n', start)
        deferred['maps'] = split(after[start:end])
        after = after[:start] + '{}' + after[end:]
        start = after.index('const assets=') + len('const assets=')
        images, length = json.JSONDecoder().raw_decode(after[start:])
        nav = set(re.findall(r"\d+:'([^']+)'", after.split('const navArt={', 1)[1].split('}', 1)[0]))
        immediate, groups = {}, {}
        for name, src in images.items():
            folder, _, filename = name.partition('/')
            if folder == 'art' and filename.rsplit('.', 1)[0] in nav:
                immediate[name] = web_icon(src)
            else:
                groups.setdefault(folder, {})[name] = src
        paths = {}
        for group, entries in groups.items():
            # Independent image batches keep a single icon edit local to one batch.
            items = sorted(entries.items())
            for offset in range(0, len(items), 32):
                batch = dict(items[offset:offset+32])
                label = group + str(offset)
                paths.update(dict.fromkeys(batch, label))
                deferred[label] = split(json.dumps(batch, ensure_ascii=False, separators=(',', ':')))
        def inline(obj):
            return json.dumps(obj, ensure_ascii=False, separators=(',', ':')).replace('<', r'\u003c')
        library = HOST.with_name('library.js').read_text('utf8')
        after = (after[:start] + 'createLibrary(' + inline(immediate) + ',' + inline(paths) + ')' +
                 after[start+length:])
        if after.count('function mountMaps(body,note){') != 1:
            raise ValueError('Unexpected map entry point')
        after = after.replace('function mountMaps(body,note){', 'function mountReadyMaps(body,note){', 1)
        after = '<script>' + library + '</script>' + after
    return [split(before), split(after)], parts, frozenset(k for k, v in art.items() if v), deferred



SECTIONS = ('jobs', 'checks', 'capacities', 'inputs', 'shipments')


def compact_day(record, icons):
    day = {'scanned': record.get('scanned', '')}
    for group in ('items', 'tasks'):
        day[group] = []
        for row in record.get(group, []):
            item = {k: row[k] for k in ('name', 'count', 'limit', 'uncertain') if k in row}
            if row.get('card') and group + ':' + row['name'] not in icons:
                item['card'] = row['card']
            day[group].append(item)
    return day


def snapshot_sections(data, icons, previous):
    # Keep original references only while their corresponding day is still present.
    days = {}
    for date, record in data['bag'].items():
        old = previous.get(date)
        days[date] = old if old and old[0] is record else (record, compact_day(record, icons))
    previous.clear()
    previous.update(days)
    return {**{k: data[k] for k in SECTIONS if k in data},
            **{'bag:'+date: pair[1] for date, pair in days.items()}}


def encode_section(value):
    text = json.dumps(value, ensure_ascii=False, separators=(',', ':'))
    return hashlib.sha256(text.encode()).hexdigest(), text


def mount_jiangnan(gui, event):
    manager = gui.alas
    channel = token_hex(16)
    session = Session(gui)
    first = session.snapshot()
    revision = web_revision(HTML)
    manifest, parts, icons, library = static_parts(HTML, revision)
    next_check = time.monotonic() + 60
    day_cache = {}
    sections = snapshot_sections(first, icons, day_cache)
    records = {key: encode_section(value) for key, value in sections.items()}
    payloads = {digest: text for digest, text in records.values()}
    last = {k: v for k, v in first.items() if k not in SECTIONS and k != 'bag'}
    profile = hashlib.sha256(session.profile.encode()).hexdigest()

    def refresh_assets():
        # Reuse the visible dashboard's status heartbeat. Never replace an active frame.
        nonlocal revision, parts, next_check
        if time.monotonic() < next_check:
            return
        next_check = time.monotonic() + 60
        try:
            current = web_revision(HTML)
            if current and current != revision:
                updated, new_parts, _, new_library = static_parts(HTML, current)
                if new_parts.keys() != parts.keys():
                    run_js(loader + '\nloadJiangnan(null)', manifest=updated, library=new_library,
                           assetCallback=asset_callback, watchCallback=output_register_callback(watch, serial_mode=True), channel=channel)
                revision, parts = current, new_parts
        except (OSError, ValueError):
            logger.warning('UI build unavailable, retrying on next resource check')

    def control(message):
        if gui.page != 'Overview' or gui.alas is not manager or not isinstance(message, dict):
            return
        action = message.get('action')
        result = {'id': message.get('id'), 'rpc': message.get('rpc')}
        try:
            state = scheduler_state(manager)
            if action in ('monitor-on', 'monitor-off'):
                gui.set_screenshot_monitor_enabled(action == 'monitor-on')
            elif action == 'start' and state == 'stopped':
                if not manager.start(None, event):
                    result['error'] = '启动未完成，请查看日志。'
            elif action == 'stop' and state in ('running', 'busy'):
                manager.stop(reason='overview_stop')
            elif action == 'logout' and state in ('running', 'stopped'):
                if not manager.start_logout():
                    result['error'] = '登出任务未启动。'
            elif action == 'notification':
                session.notification(message['text'])
            elif action in ('whale-load', 'whale-save'):
                from module.webui.whale_store import whale_store
                result.update(whale_store(session.profile, message))
            elif action == 'save':
                session.save(message)
                result['values'] = session.snapshot()['values']
            elif action == 'scan':
                if message['kind'] not in (*GROUPS, 'all'):
                    raise ValueError('Unknown scan')
                result['scan'] = gui.start_auxiliary_scan(message['kind'])
            elif action == 'debug':
                if not gui.start_jiangnan_debug(message['task'], manager, session.config):
                    result['error'] = '调试未启动，请检查任务和脚本状态。'
            elif action == 'bag':
                if message['op'] not in ('pin','unpin','place','remove','hide','show'):
                    raise ValueError('Unknown operation')
                result['prefs'] = bag.sync_tracking(session.profile, message['op'], message['key'], message.get('before'))
            elif action in ('foundation-list', 'foundation-image', 'foundation-label', 'foundation-pool'):
                from module.jiangnan.recognition.foundation_book import api
                result.update(api(session.profile, message))
            elif action in ('map-load', 'map-save'):
                result.update(session.maps(message))
            elif action == 'status':
                refresh_assets()
                data = session.snapshot()
                fresh = snapshot_sections(data, icons, day_cache)
                changes = {k: encode_section(v) for k, v in fresh.items() if sections.get(k) != v}
                removed = list(sections.keys() - fresh.keys())
                if changes or removed:
                    result.update(sections=changes, removed=removed)
                    sections.clear()
                    sections.update(fresh)
                result['patch'] = {k: data[k] for k in last if data[k] != last[k]}
                patch = result['patch']
                if 'values' in patch:
                    # Fields are fixed for this session. Preserve concurrent edits in the client.
                    patch['values'] = {k: v for k, v in data['values'].items()
                                       if last['values'].get(k) != v or k not in last['values']}
                last.update({k: data[k] for k in patch})
            else:
                result['error'] = '当前状态不允许此操作。'
            result.update(state=scheduler_state(manager), monitor=manager.monitor_enabled)
        except Exception as exc:
            result['state'] = 'lost' if action == 'status' else scheduler_state(manager)
            result['error'] = ('设置或地图已在别处更新，请刷新后重试。' if str(exc) == 'conflict'
                               else '操作未完成，请检查输入或连接。' + type(exc).__name__)
            logger.warning('Jiangnan UI operation failed: %s' % type(exc).__name__)
        run_js('window.jnReply?.(channel, result)', channel=channel, result=result)

    def supply(keys):
        if not isinstance(keys, list) or len(keys) > len(parts) + len(payloads):
            return
        if not all(isinstance(key, str) and (key in parts or key in payloads) for key in keys):
            return
        for key in dict.fromkeys(keys):
            run_js('window.jnReceivePart?.(channel,key,chunk)', channel=channel,
                   key=key, chunk=parts.get(key, payloads.get(key)))

    # A running frame must retain its own map and image versions during a background update.
    pinned = parts
    allowed = {key for batch in library.values() for key in batch}

    def media(keys):
        if not isinstance(keys, list) or not 0 < len(keys) <= 8:
            return
        for key in dict.fromkeys(k for k in keys if isinstance(k, str) and k in allowed):
            run_js('window.jnMedia?.(channel,key,chunk)', channel=channel, key=key, chunk=pinned[key])

    # This subscription belongs to one browser, never to the shared game manager.
    watching = False

    def watch(enabled):
        nonlocal watching
        watching = enabled is True and gui.page == 'Overview' and gui.alas is manager

    asset_callback = output_register_callback(supply, serial_mode=True)
    loader = HOST.with_name('cache.js').read_text(encoding='utf8')
    storage = HOST.with_name('snapshots.js').read_text(encoding='utf8')
    resources = HOST.with_name('resources.js').read_text(encoding='utf8')
    run_js(resources + '\n' + storage + '\n' + loader + '\nloadJiangnan((markup,mediaCache,mediaUrl,verifyMedia)=>{\n' + HOST.read_text(encoding='utf8') + '\n})',
           manifest=manifest, library=library, mediaCallback=output_register_callback(media, serial_mode=True),
           initial=last, profileKey=profile,
           sectionKeys={key: pair[0] for key, pair in records.items()},
           assetCallback=asset_callback, watchCallback=output_register_callback(watch, serial_mode=True),
           channel=channel, callback_id=output_register_callback(control, serial_mode=True))
    return lambda: watching
