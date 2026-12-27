"""Match only the requested gatherable within the current arrow's search band."""
from dataclasses import dataclass
from functools import lru_cache

import cv2
import numpy as np

from module.jiangnan.recognition.icon_library import screenshot_template, sprite


RESOURCE_SEARCH_MIN = 50
RESOURCE_SEARCH_MAX = 300
JITTER = 3
BAMBOO = ('NTree9', 'NTree10', 'NTree11', 'NTree12')
SHORT_BAMBOO = ('短竹子1', '短竹子2', '短竹子3', '短竹子4')
DARK_ROCKS = ('rock1', 'rock2', 'rock3')
GIANT_ROCKS = ('rock4', 'rock5', 'rock6', 'rock7')
PINES = ('NTree1', 'NTree2', 'NTree3', 'NTree4')
WILLOWS = ('NTree5', 'NTree6', 'NTree7', 'NTree8')
CAMPHORS = tuple(f'NBxiangzhang_{i:02}' for i in range(1, 5))
PEACHES = tuple(f'组队桃花树{i}' for i in range(1, 5))
CAMELLIAS = ('山茶1', '山茶2', '山茶3', '山茶4')
PLUMS = ('NTree21', 'NTree22', 'NTree23', 'NTree24')
FLOWERING_TREES = PEACHES + CAMELLIAS + PLUMS
PONDS = ('fishland_base',)
SNOW_PINES = tuple(f'NTree{i}_snow' for i in range(1, 5))
HUANGSHAN = tuple(f'有雪的松树{i}' for i in range(1, 5)) + ('奇松1', '奇松2', '奇松3', '黄山松1', '黄山松2', '黄山松3', '黄山松4')
WATER_PLANTS = ('PreDroopLotus', 'PreLotus', '残荷1', '残荷2', '残荷3', 'canhe_hzws', '水中菱角1', '水中菱角2', '水中菱角3')
# A node can have multiple drops. Matching a rock does not guarantee an item.
TARGETS = {
    '原料纸': ('PaperWater',),
    '龙胆': ('龙丹花',),
    '硝石': GIANT_ROCKS,
    '砚石': DARK_ROCKS,
    '碎石块': DARK_ROCKS + GIANT_ROCKS + ('RedStone',),
    '枫叶': ('Maple1', 'Maple2'),
    '百年老木': ('BigDeadTree', 'SaponinTree', 'PearTree', 'Maple1', 'Maple2',
               '玉兰', '玉兰-2', '玉兰-3', '大柿子树') + PINES + WILLOWS,
    '皂荚': ('SaponinTree',),
    '杜鹃花': ('Rhododendron',),
    '野猪肉': ('ADWildboar',) + PONDS,
    '铁矿石': ('IronStone',),
    '天然棉': ('NewCottonFarm03',),
    '松果': PINES,
    '松叶': PINES,
    '树枝': (),
    '木料': WILLOWS + FLOWERING_TREES + BAMBOO + ('ruins9', 'SangShu2'),
    '桑叶': ('SangShu2',),
    '泥土': ('凤仙花', 'adFlower2'),
    '梨花': ('PearTree',),
    '野草': ('Grass', 'adFlower2', 'NewFarm04', 'NewFarm05', 'ruins9', 'Hollyhock1', 'Hollyhock2'),
    '草绳': ('adFlower1', 'adFlower2', 'adFlower3', 'ZhiziFlower', 'RiceFields',
           '花坛-百合-普通', '花坛-牡丹-普通', 'NewFarm04', 'NewFarm05') + FLOWERING_TREES,
    '铁钉': ('IronStone',),
    '朱砂石': ('RedStone',),
    '枯枝': ('BigDeadTree', 'ruins7', 'ruins9', 'ruins10', 'ruins12',
             'ruins15', 'ruins16', 'ruins17', 'ruins18'),
    '黄鼠狼毛': ('黄鼠狼',),
    '毛竹': BAMBOO,
    '凤仙花': ('凤仙花',),
    '一篮蔬菜': ('NewFarm05', 'NewFarm03', '菜篮'),
    '鱼饵': ('earthworm',),
    '肥美的鱼饵': ('earthworm',),
    '桃花泪': ('绝美桃花树', '绝美桃花树2_2'),
    '残荷': ('残荷1', '残荷2', '残荷3', 'PreDroopLotus'),
    '菱角': ('水中菱角1', '水中菱角2', '水中菱角3'),
    '玉兰花': ('玉兰', '玉兰-2', '玉兰-3'),
    '栀子花种子': ('ZhiziFlower',),
    '艾草': ('青艾草', '黄艾草'),
    '白色绣球花': ('白绣球',),
    '桃花': ('NTree13', 'NTree14', 'NTree15', 'NTree16') + PEACHES,
    '琼花': tuple(f'琼花 ({i})' for i in range(1, 5)),
    '连翘': tuple(f'连翘 ({i})' for i in range(1, 5)),
    '河虾': ('PrePond',) + PONDS,
    '萤火虫': ('PreFireFly',),
    '梅花': PLUMS,
    '山茶花': CAMELLIAS + ('PreCamellia',),
    '红色绣球花': ('PreXiuQiu', '花坛-绣球-普通'),
    '绿茶茶叶': ('茶田阶段3',),
    '药茶花叶': ('采药圃',),
    '菊花茶叶': ('花坛-菊花-普通',),
    '红色牵牛花': ('PreQianNiu', '花坛-牵牛-稀有'),
    '柿子': ('柿子树1', '柿子树2', '柿子树3', '柿子树4', '大柿子树'),
    '路边野果': ('Hollyhock1', 'Hollyhock2'),
    '荷花': ('PreLotus',),
    '荷叶': ('PreLotus',),
    '莲蓬': ('PreLotus', '残荷1', '残荷2', '残荷3', 'PreDroopLotus'),
    '莲藕': ('PreLotus',),
    '破烂衣服': ('RottenClothPile',),
    '水稻': ('RiceFields',),
    '井水': ('Well', 'Well_vip'),
    '竹叶': BAMBOO,
    '淡竹叶': SHORT_BAMBOO + BAMBOO,
    '淡竹': SHORT_BAMBOO + BAMBOO,
    '百合花': ('adFlower3', '花坛-百合-普通'),
    '牡丹花': ('adFlower1', '花坛-牡丹-普通'),
    '栀子花': ('ZhiziFlower',),
}


@dataclass(frozen=True)
class ResourceTarget:
    point: tuple
    box: tuple
    method: str
    score: float


CANAL_SPRITES = frozenset(('NTree1', '黄山松2', '黄山松3') + WILLOWS
                          + ('NTree13', 'NTree14', 'NTree15', 'NTree16'))


@lru_cache(maxsize=160)
def _template(name, flipped):
    if name == 'PreFireFly':
        # Verified 流萤 in 今夕何夕. Only the leaves are stable on the map.
        grass = screenshot_template('post_station', 'firefly_grass')
        rgb = np.ascontiguousarray(grass[:, ::-1] if flipped else grass)
        opaque = (rgb[:, :, 1] < 155).astype(np.uint8)
        interior = cv2.erode(opaque, np.ones((2*JITTER+1,)*2, np.uint8), borderValue=0)
        return rgb, opaque, interior
    group = 'canal' if name in CANAL_SPRITES else 'station'
    rgba = sprite(group, name)
    # The walking animal uses the inventory sprite with different proportions.
    sx, sy = {'ADWildboar': (.95, 1.10), 'PreLotus': (1.06, 1.08),
              '花坛-牵牛-稀有': (.612, .612),
              '白绣球': (.612, .612), '花坛-绣球-普通': (.612, .612),
              'SangShu2': (1.43, 1.40)}.get(name, (.90, .90))
    rgba = cv2.resize(rgba[:, ::-1] if flipped else rgba, None, fx=sx, fy=sy,
                      interpolation=cv2.INTER_AREA)
    alpha = rgba[:, :, 3:] / 255.
    # Use the silhouette against field tones for correlation. Only opaque
    # pixels contribute to colour verification and the final click.
    background = (98, 145, 145) if name in WATER_PLANTS else (180, 185, 110)
    rgb = (alpha * rgba[:, :, :3] + (1-alpha) * background).astype(np.uint8)
    opaque = (rgba[:, :, 3] > 216).astype(np.uint8)
    interior = cv2.erode(opaque, np.ones((2*JITTER+1,)*2, np.uint8), borderValue=0)
    return rgb, opaque, interior


def _detail(rgb):
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(np.float32)
    return gray - cv2.GaussianBlur(gray, (9, 9), 2)


@lru_cache(maxsize=96)
def _texture(name, flipped):
    rgb, opaque, _ = _template(name, flipped)
    return _detail(rgb) * cv2.erode(opaque, np.ones((3, 3), np.uint8))


def _candidate(image, arrow, name, flipped, detail=None):
    x, tip, _ = arrow
    rgb, opaque, interior = _template(name, flipped)
    h, w = opaque.shape
    animal = name == 'ADWildboar'
    dx = 12 if animal else w//4
    left, right = max(0, x-w//2-dx), min(1280, x-w//2+dx+w)
    top = max(0, tip+RESOURCE_SEARCH_MIN-int(h*.75))
    bottom = min(720, tip+RESOURCE_SEARCH_MAX+h//2)
    # A tree near the bottom can have its trunk outside the frame.
    visible = h if tip+RESOURCE_SEARCH_MIN+h <= 720 else h//2
    if name == 'SangShu2':
        # Roofs often occlude the trunk. Only the verified crown is usable.
        visible = h//2
    if right-left < w or bottom-top < visible:
        return None
    if detail is None:
        roi = image[top:bottom, left:right]
        ref = rgb[:visible]
        # Search large silhouettes at half resolution, then score the exact
        # full-size RGB patch. Both orientations use the same acceptance test.
        if min(w, visible) >= 70:
            scores = cv2.matchTemplate(roi[::2, ::2], ref[::2, ::2], cv2.TM_CCOEFF_NORMED)
            _, peak, _, (u, v) = cv2.minMaxLoc(scores)
            if peak < .29:
                return None
            left, top = left + max(0, 2*u-4), top + max(0, 2*v-4)
            roi = image[top:min(bottom, top+visible+8), left:min(right, left+w+8)]
        scores = cv2.matchTemplate(roi, ref, cv2.TM_CCOEFF_NORMED)
    else:
        # The search pulse briefly desaturates the target. Locate its texture
        # first, then verify the foreground independently of nearby objects.
        texture = _texture(name, flipped)
        scores = cv2.matchTemplate(detail[top:bottom, left:right], texture[:visible], cv2.TM_CCORR_NORMED)
    score, (u, v) = cv2.minMaxLoc(scores)[1::2]
    threshold = .39 if animal else (.73 if name in ('earthworm', '黄鼠狼', 'PreFireFly') else .60)
    if score < (threshold if detail is None else .15):
        return None
    l, t = left+u, top+v
    n = min(h, 720-t)
    if name == 'SangShu2':
        n = visible
    actual = image[t:t+n, l:l+w]
    delta = cv2.absdiff(actual, rgb[:n])
    if detail is None:
        if np.mean(cv2.mean(delta, mask=opaque[:n])[:3]) > (27 if animal else 23):
            return None
    else:
        # Weak texture at the far end of the band can be a second object
        # in the next row, especially a grass tuft below a flower patch.
        if not 15 <= t+h//2-tip <= 235:
            return None
        mask = opaque[:n].astype(bool)
        expected = texture[:n]
        observed = detail[t:t+n, l:l+w] * mask
        if cv2.countNonZero(opaque[:n]) < 350:
            return None
        quality = cv2.matchTemplate(observed, expected, cv2.TM_CCORR_NORMED)[0, 0]
        if quality < .38:
            return None
        gray = cv2.cvtColor(rgb[:n], cv2.COLOR_RGB2GRAY)
        diff = cv2.absdiff(gray, cv2.cvtColor(actual, cv2.COLOR_RGB2GRAY))
        required = .72 if quality >= .57 else (.75 if quality >= .48 else .86)
        if np.mean(diff[mask] < 26) < required:
            return None
        score = float(quality)
        delta = diff[:, :, None]

    # Stay near the arrow axis, even when adjacent trees share a canopy.
    ys, xs = np.nonzero(interior[:n] & (delta.max(axis=2) < 48))
    xs, ys = xs+l, ys+t
    ok = ((abs(xs-x) <= min(28, w//4)) & (xs > 95+JITTER) & (xs < 1160-JITTER)
          & (ys >= tip+RESOURCE_SEARCH_MIN+JITTER) & (ys <= tip+RESOURCE_SEARCH_MAX-JITTER)
          & (ys > 70+JITTER) & (ys < 700-JITTER) & ((xs < 1070-JITTER) | (ys < 565-JITTER)))
    if not ok.any():
        return None
    xs, ys = xs[ok], ys[ok]
    j = np.argmin(4*(xs-x)**2 + (ys-(t+n//2))**2)
    method = name + ('/mirror' if flipped else '')
    return ResourceTarget((int(xs[j]), int(ys[j])), (l, t, l+w, t+n), method, score)


# Chapter-specific candidates only add to the common set. A missing guide
# entry must never suppress a pin observed in game.
MAP_VARIANTS = {
    ('huatingzhongcai', '碎石块'): ('白石头尖3',),
    **{(chapter, '百年老木'): SNOW_PINES
       for chapter in ('xiuninglongwu', 'huangshanyunhai', 'shexianshuangli', 'huihanggudao')},
    **{(chapter, resource): HUANGSHAN + (SNOW_PINES if resource == '松果' else ())
       for chapter in ('xiuninglongwu', 'huangshanyunhai', 'shexianshuangli', 'huihanggudao')
       for resource in ('树枝', '松果', '松叶', '木料')},
    ('xiuninglongwu', '硝石'): ('白石头尖5',),
    ('xiuninglongwu', '碎石块'): ('白石头尖5',),
    ('jinxihexi', '草绳'): ('凤仙花',),
    ('lvmeimao', '百年老木'): CAMPHORS,
    ('lvmeimao', '木料'): CAMPHORS,
    ('lvmeimao', '河虾'): ('PreNBPond',),
    ('changhenge', '残荷'): ('canhe_hzws',),
    ('jiushi_xiaoman', '残荷'): ('canhe_hzws',),
    ('jiushi_baijuyi', '残荷'): ('canhe_hzws',),
    ('qiantangchunxing', '残荷'): ('canhe_hzws',),
}


def _firefly_tip(image, arrow):
    """Check the exposed tuft above a foreground canopy, near the guide only."""
    x, tip, _ = arrow
    ref = screenshot_template('post_station', 'firefly_tip')
    h, w = ref.shape[:2]
    # Anchor inside the visible leaves, leaving room for click jitter.
    ax, ay = w // 2, h - 7
    left, top = x - ax - 16, tip + 75 - ay
    roi = image[top:tip + 175 - ay + h, left:left + w + 32]
    if roi.shape[0] < h:
        return None
    best = None
    for mirrored in (False, True):
        patch = ref[:, ::-1] if mirrored else ref
        score, (u, v) = cv2.minMaxLoc(cv2.matchTemplate(roi, patch, cv2.TM_CCOEFF_NORMED))[1::2]
        if score < .90 or (best and score <= best.score):
            continue
        delta = cv2.absdiff(roi[v:v+h, u:u+w], patch)
        local = delta[ay-JITTER:ay+JITTER+1, ax-JITTER:ax+JITTER+1]
        if delta.mean() > 16 or local.mean() > 18:
            continue
        l, t = left + u, top + v
        px, py = l + ax, t + ay
        if not (95+JITTER < px < 1160-JITTER and 70+JITTER < py < 700-JITTER):
            continue
        if px >= 1070-JITTER and py >= 565-JITTER:
            continue
        method = 'PreFireFly/tip' + ('/mirror' if mirrored else '')
        best = ResourceTarget((px, py), (l, t, l+w, t+h), method, score)
    return best


def resource_target(image, resource, arrow, map_key=None):
    if image.shape != (720, 1280, 3) or not arrow or not 95 < arrow[0] < 1160:
        return None
    names = TARGETS.get(resource, ()) + MAP_VARIANTS.get((map_key, resource), ())
    choices = (_candidate(image, arrow, name, flip)
               for name in names for flip in (False, True))
    best = max(filter(None, choices), key=lambda hit: hit.score, default=None)
    if best or not names:
        return best
    if resource == '萤火虫':
        exposed = _firefly_tip(image, arrow)
        if exposed:
            return exposed
    detail = _detail(image)
    choices = (_candidate(image, arrow, name, flip, detail)
               for name in names for flip in (False, True))
    return max(filter(None, choices), key=lambda hit: hit.score, default=None)
