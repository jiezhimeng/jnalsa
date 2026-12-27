"""Profile-local parcel frameworks and versioned human parcel labels."""
import base64
import json
import sqlite3
from contextlib import contextmanager, closing
from pathlib import Path

import cv2
import numpy as np

from .foundation_locator import Parcel, _safe_point, popup_present

DB = Path('config/jiangnan_foundations.sqlite3')


@contextmanager
def connection():
    with closing(sqlite3.connect(DB, timeout=2)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("""CREATE TABLE IF NOT EXISTS plots(
            id INTEGER PRIMARY KEY, profile TEXT, city TEXT, name TEXT, scope TEXT,
            image BLOB, sample BLOB, axis INTEGER, guess TEXT, label TEXT, version INTEGER DEFAULT 0,
            misses INTEGER DEFAULT 1, hits INTEGER DEFAULT 0, failures INTEGER DEFAULT 0,
            reason TEXT, seen TEXT DEFAULT CURRENT_TIMESTAMP)""")
        db.execute('CREATE INDEX IF NOT EXISTS by_scope ON plots(profile,scope)')
        db.execute('CREATE TABLE IF NOT EXISTS neighbors(plot INTEGER PRIMARY KEY, marks TEXT NOT NULL)')
        db.execute('CREATE TABLE IF NOT EXISTS target_names(plot INTEGER PRIMARY KEY, title TEXT NOT NULL)')
        db.execute('CREATE TABLE IF NOT EXISTS target_tiles(plot INTEGER PRIMARY KEY, tiles TEXT NOT NULL)')
        db.execute("""CREATE TABLE IF NOT EXISTS spring_entries(
            plot INTEGER PRIMARY KEY, dx INTEGER, dy INTEGER, west_dx INTEGER, west INTEGER DEFAULT 0)""")
        db.execute("""CREATE TABLE IF NOT EXISTS related_names(
            profile TEXT, city TEXT, target TEXT, name TEXT, PRIMARY KEY(profile,city,target,name))""")
        migrate(db)
        consolidate(db)
        yield db


def polygon(box):
    x, y, w, h = box
    return tuple((round(x+40.4*(i-j)), round(y+20.2*(i+j)))
                 for i, j in ((-w,-h),(w,-h),(w,h),(-w,h)))


def guess(parcel):
    if parcel:
        p = parcel.polygon
        return json.dumps([*map(int, parcel.center),
                           *(round(abs(p[i][0]-p[i+1][0])/80.8) for i in (0, 1))])


def _valid_box(box):
    return (type(box) is list and len(box) == 4 and all(type(n) is int for n in box)
            and 0 <= box[0] < 1280 and 0 <= box[1] < 720
            and all(1 <= n <= 6 for n in box[2:]))


def covered_box(row, cells):
    """Only a centered parcel already fitted by the search locator can be confirmed."""
    box = json.loads(row['guess'] or 'null')
    if (not box or row['axis'] is None or cell_at(cells, box) or abs(row['axis']-box[0]) > 10
            or not 345 <= box[1] <= 535 or len(cells) < 2 or json.loads(row['scope'])[3] is not None):
        return None
    return box


def search_outline(frame, axis, ridge=False):
    """Keep an independently fitted outline for review even when no clear tap exists."""
    from .foundation_locator import locate_foundation
    sizes = ((2, 3), (3, 2)) if ridge else None
    return guess(locate_foundation(frame, (axis, 265), anchor_only=True, footprint=sizes, ridge=ridge))


def grid_origin(cells, guess_text):
    # Every northwest corner lies on the same lattice, regardless of lot size.
    box = cells[0][0] if cells else json.loads(guess_text or 'null')
    if box:
        return polygon(box)[0]


def tile_box(origin, tiles):
    if (not origin or not isinstance(tiles, list) or not 1 <= len(tiles) <= 36
            or any(type(t) is not list or len(t) != 2 or
                   any(type(v) is not int or abs(v) > 32 for v in t) for t in tiles)):
        raise ValueError('invalid grid selection')
    u, v = zip(*tiles)
    w, h = max(u)-min(u)+1, max(v)-min(v)+1
    a, b = min(u)+w/2, min(v)+h/2
    return [round(origin[0]+80.8*(a-b)), round(origin[1]+40.4*(a+b)), w, h]


def tile_centers(origin, tiles):
    tile_box(origin, tiles)
    points = [tile_box(origin, [tile])[:2] for tile in tiles]
    if (len(set(map(tuple, tiles))) != len(tiles)
            or any(not (0 <= x < 1280 and 0 <= y < 720) for x,y in points)):
        raise ValueError('invalid target tiles')
    return points


def missing_targets(scope, label, marks):
    """Level alternatives and unrelated nearby buildings are optional."""
    factory = scope[4] in ('香粉厂', '印刷厂') or scope[1] in ('香粉厂', '印刷厂')
    missing = [] if label else ['主厂' if factory else '搜索目标']
    if factory and not any(m['name'] == '职工宿舍' for m in marks):
        missing.append('职工宿舍')
    return missing


def api(profile, msg):
    with connection() as db:
        if msg['action'] == 'foundation-list':
            rows = db.execute("""SELECT id,city,name,axis,scope,guess,label,version,misses,hits,failures,reason,
                datetime(seen,'localtime') seen, marks, title FROM plots LEFT JOIN neighbors ON neighbors.plot=id
                LEFT JOIN target_names ON target_names.plot=id
                WHERE profile=? ORDER BY misses DESC,seen DESC,id DESC""",
                              (profile,))
            plots = []
            for row in rows:
                item = dict(row)
                item['marks'] = json.loads(item['marks'] or '[]')
                scope = json.loads(item.pop('scope'))
                city, _, selector, offset, facility = scope
                item['instance'] = selector if isinstance(selector, int) else None
                item['facility'] = facility if isinstance(facility, str) else ''
                item['reviewOnly'] = not city or offset is not None
                item['missing'] = missing_targets(scope, item['label'], item['marks'])
                plots.append(item)
            return {'plots': plots}
        key = (profile, int(msg['plot']))
        if msg['action'] in ('foundation-image', 'foundation-pool'):
            city, target = db.execute('SELECT city,name FROM plots WHERE profile=? AND id=?', key).fetchone()
            group = profile, city, target
            if msg['action'] == 'foundation-pool':
                name = msg['name']
                if not isinstance(name, str) or not 1 <= len(name.strip()) <= 64 or type(msg['pin']) is not bool:
                    raise ValueError('invalid related name')
                if msg['pin']:
                    db.execute('INSERT OR IGNORE INTO related_names VALUES (?,?,?,?)', (*group, name.strip()))
                else:
                    db.execute('DELETE FROM related_names WHERE profile=? AND city=? AND target=? AND name=?',
                               (*group, name.strip()))
            pinned = [r[0] for r in db.execute("""SELECT name FROM related_names
                WHERE profile=? AND city=? AND target=? ORDER BY rowid DESC""", group)]
            if msg['action'] == 'foundation-pool':
                return {'pinned': pinned}
        if msg['action'] == 'foundation-image':
            from .icon_library import ROOT
            row = db.execute("""SELECT image,guess,cells,dx,dy,axis,scope FROM plots JOIN structures ON plot=id
                                WHERE profile=? AND id=?""", key).fetchone()
            cells = json.loads(row['cells'])
            manual = db.execute('SELECT tiles FROM target_tiles WHERE plot=?', (key[1],)).fetchone()
            spring = db.execute('SELECT dx,dy,west_dx,west FROM spring_entries WHERE plot=?', (key[1],)).fetchone()
            icons = [cell[1] for cell in cells]
            glyphs = {key: base64.b64encode((ROOT/'foundation'/(key+'.png')).read_bytes()).decode('ascii')
                      for key in set(icons) if key.isidentifier()}
            return {'image': base64.b64encode(row['image']).decode('ascii') if row['image'] else None,
                    'shift': [row['dx'], row['dy']], 'boxes': [cell[0] for cell in cells],
                    'icons': icons, 'glyphs': glyphs, 'pinned': pinned,
                    'origin': grid_origin(cells, row['guess']), 'tiles': json.loads(manual[0]) if manual else [],
                    'spring': dict(spring) if spring else None,
                    'covered': None if spring else covered_box(row, cells),
                    'validGuess': bool(row['guess'] and cell_at(cells, json.loads(row['guess'])))}
        box = msg['box']
        if box is not None:
            if not _valid_box(box) or not (185 <= box[0] <= 958 and 180 <= box[1] <= 540):
                raise ValueError('invalid box')
        previous = db.execute("""SELECT cells,label,marks,guess,axis,scope,reason FROM plots JOIN structures ON structures.plot=id LEFT JOIN neighbors ON neighbors.plot=id
            WHERE profile=? AND id=? AND version=?""", (*key, int(msg['version']))).fetchone()
        if previous is None:
            raise ValueError('conflict')
        spring = db.execute('SELECT west FROM spring_entries WHERE plot=?', (key[1],)).fetchone()
        if spring:
            anchor = json.loads(previous['guess'])
            if box and (box[2:] != anchor[2:] or max(abs(a-b) for a,b in zip(box, anchor)) > 9):
                raise ValueError('spring anchor mismatch')
            if 'west' in msg or not box:
                db.execute('UPDATE spring_entries SET west=? WHERE plot=?',
                           (int(bool(box) and msg.get('west') is True), key[1]))
        new_boxes = [box] if box and box != json.loads(previous['label'] or 'null') else []
        if box and msg.get('tiles'):
            origin = grid_origin(json.loads(previous['cells']), previous['guess'])
            tiles = msg['tiles']
            bounds = tile_box(origin, tiles)
            points = [p+[1,1] for p in tile_centers(origin, tiles)]
            if json.loads(previous['scope'])[3] is not None:
                raise ValueError('invalid target tiles')
            anchors = [json.loads(previous[k] or 'null') for k in ('label','guess')]
            if box not in anchors and box != bounds and box not in points:
                raise ValueError('unknown grid anchor')
            db.execute('INSERT OR REPLACE INTO target_tiles VALUES (?,?)', (key[1], json.dumps(tiles)))
            new_boxes.clear()
        elif not box or new_boxes or 'tiles' in msg:
            if box and db.execute('SELECT 1 FROM target_tiles WHERE plot=?', (key[1],)).fetchone():
                new_boxes = [box]
            db.execute('DELETE FROM target_tiles WHERE plot=?', (key[1],))
        if new_boxes and not spring and msg.get('covered') is True and box == covered_box(previous, json.loads(previous['cells'])):
            new_boxes.clear()
        changed = db.execute("""UPDATE plots SET label=?,version=version+1
            WHERE profile=? AND id=? AND version=?""",
                             (json.dumps(box) if box else None, *key, int(msg['version'])))
        if changed.rowcount != 1:
            raise ValueError('conflict')
        if not box:
            db.execute('DELETE FROM target_names WHERE plot=?', (key[1],))
        elif 'title' in msg:
            title = msg['title']
            if not isinstance(title, str) or not 1 <= len(title.strip()) <= 64:
                raise ValueError('invalid target title')
            db.execute('INSERT OR REPLACE INTO target_names VALUES (?,?)', (key[1], title.strip()))
        if 'marks' not in msg and msg.get('tiles'):
            # Older clients may submit just the primary selection.
            occupied = set(map(tuple, msg['tiles']))
            if any(occupied.intersection(map(tuple, mark.get('tiles', [])))
                   for mark in json.loads(previous['marks'] or '[]')):
                raise ValueError('overlapping click tiles')
        if 'marks' in msg:
            marks = msg['marks']
            if type(marks) is not list or len(marks) > 200:
                raise ValueError('invalid marks')
            used = {tuple(box[:2])} if box else set()
            old_marks = json.loads(previous['marks'] or '[]')
            current = db.execute('SELECT tiles FROM target_tiles WHERE plot=?', (key[1],)).fetchone()
            occupied = set(map(tuple, json.loads(current[0]))) if current else set()
            cells = json.loads(previous['cells'])
            origin = grid_origin(cells, previous['guess'])
            dorm_count = 0
            for mark in marks:
                if (type(mark) is not dict or set(mark) not in ({'name','box'}, {'name','box','tiles'})
                        or not isinstance(mark['name'], str) or not 1 <= len(mark['name'].strip()) <= 64
                        or not _valid_box(mark['box']) or tuple(mark['box'][:2]) in used):
                    raise ValueError('invalid mark')
                used.add(tuple(mark['box'][:2]))
                if 'tiles' in mark:
                    tile_centers(origin, mark['tiles'])
                    chosen = set(map(tuple, mark['tiles']))
                    if occupied & chosen:
                        raise ValueError('overlapping click tiles')
                    occupied.update(chosen)
                    if mark['name'] == '职工宿舍':
                        dorm_count += 1
                        if dorm_count > 1 and json.loads(previous['scope'])[4] in ('香粉厂','印刷厂'):
                            raise ValueError('ambiguous factory dorm')
                elif mark not in old_marks:
                    new_boxes.append(mark['box'])
            db.execute('INSERT OR REPLACE INTO neighbors VALUES (?,?)', (key[1], json.dumps(marks)))
        if new_boxes:
            cells = json.loads(previous['cells'])
            if not all(cell_at(cells, candidate) for candidate in new_boxes):
                raise ValueError('missing foundation icon')
        marks = msg.get('marks', json.loads(previous['marks'] or '[]'))
        scope = json.loads(previous['scope'])
        promoted = None
        if not box and not previous['label'] and not spring and scope[3] is None:
            candidates = [m for m in marks if m['name'] == scope[1]]
            if len(candidates) == 1:
                candidate = candidates[0]
                x, y = candidate['box'][:2]
                if 185 <= x <= 958 and 180 <= y <= 540 and (
                        candidate.get('tiles') or abs(x-previous['axis']) <= 45):
                    promoted = candidate
                    marks = [m for m in marks if m is not promoted]
                    box = promoted['box']
                    db.execute('UPDATE plots SET label=? WHERE id=?', (json.dumps(box),key[1]))
                    db.execute('UPDATE neighbors SET marks=? WHERE plot=?', (json.dumps(marks),key[1]))
                    db.execute('INSERT OR REPLACE INTO target_names VALUES (?,?)', (key[1],promoted['name']))
                    if promoted.get('tiles'):
                        db.execute('INSERT OR REPLACE INTO target_tiles VALUES (?,?)',
                                   (key[1],json.dumps(promoted['tiles'])))
        missing = missing_targets(scope, box, marks)
        reason = '已标注'
        if missing:
            reason = '布局变更' if previous['reason'] in ('布局变更','画面变化') else '未标注'
        db.execute('UPDATE plots SET reason=? WHERE id=?', (reason, key[1]))
        return {'version': int(msg['version'])+1, 'missing': missing, 'reason': reason,
                'promoted': promoted}


def framework(frame, extra=()):
    """Store only geometry and game asset IDs. Keep the first grid as the coordinate origin."""
    from .foundation_grid import outlines, icon_match
    cells = []
    for box in [*outlines(frame), *extra]:
        if box and not cell_at(cells, box):
            icon = icon_match(frame, box)
            if icon:
                cells.append([box, *icon])
    return cells


def cell_at(cells, box):
    for b, icon, _, _ in cells:
        if b[2:] == box[2:] and abs(b[0]-box[0]) <= 9 and abs(b[1]-box[1]) <= 9:
            return icon


def migrate(db):
    """Extract legacy rows atomically before releasing any of their images."""
    # Bind previously audited selection logs only when the new reader starts.
    # An older running worker still needs its original lookup keys until then.
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='pending_plot_selectors'").fetchone():
        db.execute('BEGIN IMMEDIATE')
        # A concurrent reader may already have consumed these bindings.
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='pending_plot_selectors'").fetchone():
            db.executemany('UPDATE plots SET scope=?,name=? WHERE id=? AND profile=? AND scope=?',
                           db.execute('SELECT new_scope,name,plot,profile,old_scope FROM pending_plot_selectors').fetchall())
            db.execute('DROP TABLE pending_plot_selectors')
        db.commit()
    db.execute("""CREATE TABLE IF NOT EXISTS structures(
        plot INTEGER PRIMARY KEY, cells TEXT NOT NULL, dx INTEGER DEFAULT 0, dy INTEGER DEFAULT 0)""")
    missing = """SELECT id,image,guess,label,marks,axis,scope FROM plots LEFT JOIN neighbors ON neighbors.plot=id
        WHERE NOT EXISTS (SELECT 1 FROM structures WHERE plot=id)"""
    if db.execute(missing+' LIMIT 1').fetchone() is None:
        return
    db.execute('BEGIN IMMEDIATE')
    for row in db.execute(missing):
        rgb = cv2.imdecode(np.frombuffer(row['image'], np.uint8), 1)[:, :, ::-1]
        extra = [json.loads(row[k] or 'null') for k in ('guess', 'label')]
        scope = json.loads(row['scope'])
        if not extra[0] and scope[3] is None and row['axis'] is not None:
            candidate = search_outline(rgb, row['axis'], scope[4] == '徽墨作坊')
            if candidate:
                db.execute('UPDATE plots SET guess=? WHERE id=?', (candidate, row['id']))
                extra[0] = json.loads(candidate)
        extra.extend(m['box'] for m in json.loads(row['marks'] or '[]'))
        cells = framework(rgb, extra)
        db.execute('INSERT INTO structures(plot,cells) VALUES (?,?)', (row['id'], json.dumps(cells)))
    db.execute('UPDATE plots SET sample=NULL WHERE sample IS NOT NULL')
    db.commit()


def clear_geometry(db, plot):
    for table in ('neighbors', 'target_tiles'):
        db.execute(f'DELETE FROM {table} WHERE plot=?', (plot,))
    db.execute('UPDATE spring_entries SET west=0 WHERE plot=?', (plot,))
    db.execute("""UPDATE plots SET label=NULL,reason='布局变更',version=version+1
                  WHERE id=?""", (plot,))


def consolidate(db):
    """One row per confirmed selector. Never infer an ordinal from the frame."""
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='one_foundation_per_selector'").fetchone():
        return
    db.execute('BEGIN IMMEDIATE')
    # Both tasks enter the same trade house.
    db.execute("""UPDATE plots SET scope=replace(scope, '"JiangnanShaoxingTradeHouseUpstairs"',
                  '"JiangnanShaoxingTradeHouse"') WHERE name='越州商行'""")
    # Unbound legacy groups lack a reliable instance number. Keep them
    # isolated rather than merging different buildings by group name.
    for row in db.execute('SELECT id,scope FROM plots').fetchall():
        identity = json.loads(row['scope'])
        if identity[2] in ('JiangnanProduction', 'JiangnanMultiProductProduction',
                           'JiangnanFarmProduction', 'JiangnanShaoxingFurnitureShop',
                           'JiangnanHuizhouMerchantSale', 'JiangnanNingboMerchantShip'):
            identity[2] = 'legacy-' + str(row['id'])
            db.execute('UPDATE plots SET scope=? WHERE id=?', (json.dumps(identity), row['id']))
    groups = db.execute("""SELECT profile,scope FROM plots GROUP BY profile,scope
                           HAVING count(*)>1""").fetchall()
    for group in groups:
        rows = db.execute("""SELECT id,cells,axis,misses,hits,failures FROM plots
            JOIN structures ON plot=id WHERE profile=? AND scope=?
            ORDER BY seen DESC,id DESC""", tuple(group)).fetchall()
        latest = rows[0]
        key = latest['id']
        different = False
        for old in rows[1:]:
            shift = _legacy_alignment(json.loads(old['cells']), json.loads(latest['cells']))
            if (shift is None or old['axis'] is None or latest['axis'] is None
                    or abs(old['axis']+shift[0]-latest['axis']) > 10):
                different = True
            for table in ('neighbors','target_tiles','target_names','spring_entries','structures'):
                db.execute(f'DELETE FROM {table} WHERE plot=?', (old['id'],))
            db.execute('DELETE FROM plots WHERE id=?', (old['id'],))
        totals = [sum(row[k] for row in rows) for k in ('misses','hits','failures')]
        db.execute('UPDATE plots SET misses=?,hits=?,failures=? WHERE id=?', (*totals,key))
        if different:
            clear_geometry(db, key)
    db.execute('CREATE UNIQUE INDEX IF NOT EXISTS one_foundation_per_selector ON plots(profile,scope)')
    db.commit()


def _legacy_alignment(ref, current):
    """Keep strict checks for one-time consolidation of duplicate legacy records."""
    if not ref or not current:
        return
    pairs = []
    for box, icon, x, y in ref:
        for other, key, u, v in current:
            dx, dy = other[0]-box[0], other[1]-box[1]
            if max(abs(dx), abs(dy)) <= 18:
                if icon != key or box[2:] != other[2:]:
                    return
                pairs.append((u-x, v-y))
                break
    if len(pairs) < .75*max(len(ref), len(current)):
        return
    shift = np.rint(np.median(pairs, axis=0)).astype(int)
    if np.max(np.abs(np.asarray(pairs)-shift)) <= 6:
        return tuple(map(int, shift))


def align(ref, current, target):
    """Use the core glyph for translation, or nearby lots for an unmarked footprint."""
    cx, cy, w, h = target
    neighbors = []
    core_shift = None

    def edge_gap(box):
        # Measure the gap between footprint edges along both isometric axes.
        dx, dy = box[0]-cx, box[1]-cy
        return max(abs(dx+2*dy)/2-40.4*(w+box[2]),
                   abs(dx-2*dy)/2-40.4*(h+box[3]))

    nearby = 0
    for box, icon, x, y in ref:
        dx, dy = box[0]-cx, box[1]-cy
        core = max(abs(dx), abs(dy)) <= 9 and box[2:] == target[2:]
        gap = edge_gap(box)
        if not core and gap > 2*80.8 + 9:
            continue
        if not core and gap <= 90:
            nearby += 1
        for other, key, u, v in current:
            if icon != key or box[2:] != other[2:]:
                continue
            shift = u-x, v-y
            if (max(abs(other[i]-box[i]) for i in (0, 1)) > 18
                    or max(map(abs, shift)) > 18):
                continue
            if core:
                core_shift = shift
            else:
                neighbors.append((gap, shift))
            break
        else:
            if core:
                return None
    if core_shift is not None:
        # Common glyphs repeat. Reject a completely different immediate
        # neighborhood, but never require missing neighbors to reappear.
        if nearby >= 2 and not any(gap <= 90 for gap, _ in neighbors):
            if sum(edge_gap(b) <= 90 for b, *_ in current) >= 3:
                return None
        return core_shift
    if len(neighbors) < 2:
        return None
    pairs = np.asarray([s for _, s in sorted(neighbors)[:5]])
    median = np.median(pairs, axis=0)
    agreed = pairs[np.max(np.abs(pairs-median), axis=1) <= 6]
    if len(agreed) > len(pairs)/2:
        return tuple(map(int, np.rint(np.median(agreed, axis=0))))


def project(frame, context, excluded, current=None):
    ref, box, axis, arrow, ridge, selected = context[:6]
    annotated_factory = len(context) > 6 and context[6] == 'factory'
    if popup_present(frame, axis) or not ref:
        return
    if current is None:
        # observe() also checks the proposed footprint. A banner can hide
        # its outline on both frames even while the central glyph is clear.
        # Re-read that glyph from this frame before alignment and safety checks.
        extra = [box] if not annotated_factory and not selected and cell_at(ref, box) else []
        current = framework(frame, extra)
    shift = align(ref, current, box)
    if shift is None:
        return
    x, y, w, h = box
    center = x+shift[0], y+shift[1]
    if not (185 <= center[0] <= 958 and 180 <= center[1] <= 540):
        return
    if selected:
        # Never treat gaps in an irregular selection as clickable ground.
        for tx, ty in sorted(selected, key=lambda t: abs(t[0]-x)+abs(t[1]-y)):
            tile = tx+shift[0], ty+shift[1]
            if not (185 <= tile[0] <= 958 and 180 <= tile[1] <= 540):
                continue
            point = _safe_point(frame, polygon((*tile, 1, 1)), tile, excluded, mapped=True)
            if point:
                return Parcel(center, polygon((*center, w, h)), point, 1., 1.)
        return
    icon = cell_at(ref, box)
    if icon and cell_at(current, [*center, w, h]) != icon:
        return
    if annotated_factory and not icon:
        return
    if not icon or ridge:
        # Never infer a free tap through the mountain, banner, or missing icon.
        from .foundation_locator import locate_foundation
        sizes = ((2, 3), (3, 2)) if ridge else (w, h)
        fitted = locate_foundation(frame, arrow, excluded=excluded, footprint=sizes, ridge=ridge)
        if (fitted and json.loads(guess(fitted))[2:] == [w,h]
                and max(abs(a-b) for a,b in zip(fitted.center, center)) <= 9):
            return fitted
        return
    poly = polygon((*center, w, h))
    point = _safe_point(frame, poly, center, excluded, mapped=annotated_factory)
    if point:
        return Parcel(center, poly, point, 1., 1.)


def observe(owner, frame, arrow, offset, excluded, parcel, spring_point=None, west_point=None,
            factory_city=None):
    profile = getattr(getattr(owner, 'config', None), 'config_name', None)
    if not isinstance(profile, str) or not profile or frame.shape != (720, 1280, 3):
        return
    from module.jiangnan.core.foundation_session import current_foundation_city
    from module.jiangnan.core.city_metadata import CITY_NAME_TO_KEY
    city = '白雪镇' if spring_point is not None else factory_city or current_foundation_city(owner, frame)
    facility = getattr(owner, 'facility', None) if spring_point is None else None
    selection = getattr(owner, '_foundation_selection', None) if spring_point is None else None
    # The suffix in a search result is the group size. Only the script's
    # selected ordinal identifies an instance, including after a re-search.
    instance = None
    if selection:
        target, level, instance = selection
        name = (f'{level}级' if level else '') + target
    else:
        name = (getattr(owner, '_foundation_query', None) or facility
                or getattr(owner, 'BUILDING', None) or type(owner).__name__)
    if not isinstance(city, str) or city not in CITY_NAME_TO_KEY:
        from module.logger import logger
        logger.warning(f'地基 {name} 当前城市未确认，跳过存档与标注复用')
        return
    if spring_point is not None:
        name = '汤泉山庄'
        delta = tuple(int(a-b) for a,b in zip(spring_point, parcel.center))
        west_dx = int(west_point[0]-parcel.center[0]) if west_point is not None else delta[0]
    # Keep the five-part format readable by older UI processes. Multi-instance
    # routes are keyed by script ordinal instead of the runner class.
    selector = instance if instance is not None else type(owner).__name__
    if selector == 'JiangnanShaoxingTradeHouseUpstairs':
        selector = 'JiangnanShaoxingTradeHouse'
    identity = [city, name, selector, offset, facility]
    scope = json.dumps(identity, default=str)
    proposed = guess(parcel)
    if not proposed and offset is None:
        proposed = search_outline(frame, arrow[0], facility == '徽墨作坊')
    current = framework(frame, [json.loads(proposed)] if proposed else [])
    if selection and not factory_city and parcel is None and not current:
        from module.logger import logger
        logger.warning(f'{city} {name} 第{instance}座 无可靠地基或框架图标，跳过存档')
        return
    preview = cv2.imencode('.jpg', frame[:,:,::-1], [cv2.IMWRITE_JPEG_QUALITY, 91])[1].tobytes()
    with connection() as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute("""SELECT id,cells,label,axis,guess,scope,reason FROM plots
            JOIN structures ON plot=id WHERE profile=? AND scope=?""", (profile,scope)).fetchone()
        failure = int(parcel is None and not factory_city)
        if row is None:
            entry = db.execute("""INSERT INTO plots(profile,city,name,scope,axis,image,guess,failures,reason)
                VALUES(?,?,?,?,?,?,?,?,?)""", (profile, city, str(name), scope,
                int(arrow[0]), preview, proposed, failure, '未标注'))
            db.execute('INSERT INTO structures(plot,cells) VALUES (?,?)', (entry.lastrowid, json.dumps(current)))
            if instance is not None or factory_city:
                from module.logger import logger
                logger.info(f'{city} {name} 第{instance or 1}座 新增地基 #{entry.lastrowid}，框架图标 {len(current)}')
            if spring_point is not None:
                db.execute('INSERT INTO spring_entries(plot,dx,dy,west_dx) VALUES (?,?,?,?)',
                           (entry.lastrowid,*delta,west_dx))
            return
        ref = json.loads(row['cells'])
        target = json.loads(row['label'] or row['guess'] or 'null') or [row['axis'] or arrow[0], 420, 2, 2]
        shift = align(ref, current, target) if ref or current else (0, 0)
        same = shift is not None and row['axis'] is not None and abs(row['axis']+shift[0]-arrow[0]) <= 10
        if same and covered_box(row, ref) and proposed:
            old, new = json.loads(row['guess']), json.loads(proposed)
            same = old[2:] == new[2:] and max(abs(old[i]+shift[i]-new[i]) for i in (0,1)) <= 9
        if not same:
            key = row['id']
            # A missing glyph alone is not evidence of a replacement. Keep
            # the last aligned preview and coordinates together for retry.
            if (row['label'] and cell_at(ref, target) and row['axis'] is not None
                    and abs(row['axis']-arrow[0]) <= 10
                    and not any(max(abs(b[i]-target[i]) for i in (0, 1)) <= 18
                                for b, *_ in current)):
                db.execute("""UPDATE plots SET misses=misses+1,failures=failures+1,
                    reason='目标待确认',seen=CURRENT_TIMESTAMP WHERE id=?""", (key,))
                if db.execute('SELECT 1 FROM target_tiles WHERE plot=?', (key,)).fetchone():
                    if spring_point is not None:
                        return {'point': None}
                    if not factory_city:
                        return None, None
                return
            clear_geometry(db, key)
            db.execute("""UPDATE plots SET axis=?,image=?,guess=?,misses=misses+1,
                failures=failures+?,seen=CURRENT_TIMESTAMP WHERE id=?""",
                (int(arrow[0]),preview,proposed,failure,key))
            db.execute('UPDATE structures SET cells=?,dx=0,dy=0 WHERE plot=?',
                       (json.dumps(current),key))
            if spring_point is not None:
                db.execute('UPDATE spring_entries SET dx=?,dy=?,west_dx=? WHERE plot=?',
                           (*delta,west_dx,key))
            from module.logger import logger
            logger.info(f'{city} {name} 第{instance or 1}座 地基 #{key} 布局变更，等待重新标注')
            return
        db.execute('UPDATE structures SET dx=?,dy=? WHERE plot=?', (*shift, row['id']))
        db.execute('UPDATE plots SET image=? WHERE id=?', (preview, row['id']))
        reason = '布局变更' if row['reason'] in ('布局变更','画面变化') else '未标注'
        result = None
        manual = db.execute('SELECT tiles FROM target_tiles WHERE plot=?', (row['id'],)).fetchone()
        selected = []
        if manual:
            origin = grid_origin(ref, row['guess'])
            selected = [tile_box(origin, [tile])[:2] for tile in json.loads(manual[0])]
        annotations = []
        if factory_city:
            result = {}
            marks = db.execute('SELECT marks FROM neighbors WHERE plot=?', (row['id'],)).fetchone()
            annotations = json.loads(marks[0]) if marks else []
            dorms = [m for m in annotations if m['name'] == '职工宿舍']
            roles = []
            if row['label']:
                roles.append(('main', json.loads(row['label']), selected))
            if len(dorms) == 1:
                dorm = dorms[0]
                points = tile_centers(grid_origin(ref, row['guess']), dorm['tiles']) if dorm.get('tiles') else []
                roles.append(('dorm', dorm['box'], points))
            for role, anchor, points in roles:
                context = ref, anchor, arrow[0], arrow, False, points, 'factory'
                result[role] = (project(frame, context, (), current), context)
            if len(roles) == 2:
                reason = '已匹配' if all(pair[0] for pair in result.values()) else '标注区内无安全点'
            elif len(dorms) > 1:
                reason = '宿舍标注不唯一'
        elif spring_point is not None:
            db.execute('UPDATE spring_entries SET dx=?,dy=?,west_dx=? WHERE plot=?', (*delta,west_dx,row['id']))
            pref = db.execute('SELECT west FROM spring_entries WHERE plot=?', (row['id'],)).fetchone()
            if row['label'] and pref and cell_at(current, json.loads(proposed)) == 'buildingrange_tqsz':
                result = {'west': bool(pref[0])}
                reason = '已匹配'
                if selected:
                    from module.jiangnan.activities.hot_spring_vision import pool_point
                    tiles = [(x+shift[0], y+shift[1]) for x,y in selected]
                    expected = tuple(a+b for a,b in zip(parcel.center, owner.POOL_OFFSET))
                    result['point'] = pool_point(frame, expected, tiles=tiles)
                    if not result['point']:
                        reason = '选格内无安全水面'
            elif selected:
                result = {'point': None}
                reason = '山庄定位未确认'
        elif row['label']:
            box = json.loads(row['label'])
            context = ref, box, arrow[0], arrow, facility == '徽墨作坊', selected
            if selected:
                result = (None, context)
            reason = '目标待确认'
            # Relative routes must keep their landmark exclusions.
            if (city and offset is None and (selected or abs(box[0]-row['axis']) <= 45)
                    and 310 <= arrow[0] <= 870 and 215 <= arrow[1] <= 315):
                corrected = project(frame, context, excluded, current)
                reason = '无安全点'
                if corrected:
                    result = corrected, context
                    reason = '已匹配'
        # Partial annotations must not dismiss a pending layout review.
        if row['reason'] in ('布局变更', '画面变化') and missing_targets(
                identity, row['label'], annotations):
            reason = '布局变更'
        db.execute("""UPDATE plots SET misses=misses+?,hits=hits+?,failures=failures+?,
            reason=?,seen=CURRENT_TIMESTAMP WHERE id=?""",
                   (int(reason != '已匹配'), int(reason == '已匹配'),
                    int(((parcel is None and not factory_city) or bool(result)) and reason != '已匹配'), reason, row['id']))
        if instance is not None or factory_city:
            from module.logger import logger
            logger.info(f"{city} {name} 第{instance or 1}座 更新地基 #{row['id']}，{reason}")
        return result
