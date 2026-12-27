"""Shared city-station workflow: rations, full-stamina captains and pinned items."""
from datetime import datetime
from contextlib import contextmanager
from decimal import Decimal
import time

import cv2

from module.jiangnan.core import gestures
from module.base.button import Button
from module.base.utils import crop
from module.jiangnan.core.building import JiangnanBuilding
from module.jiangnan.core.frame import recognize_frame
from module.jiangnan.recognition.text import read_consensus
from module.jiangnan.post_station.cities import STATIONS, MAP_REGION, map_fields
from module.jiangnan.post_station.rules import (
    Captain, MAP_NAMES, MAP_FIELDS, can_depart, choose_captain, enabled_maps,
    interval_label, interval_minutes, names, next_map, normalize, parse_stock, parse_stamina,
)
from module.jiangnan.post_station.samples import StationSample
from module.jiangnan.post_station.firefly import challenge_state, firefly_reward
from module.jiangnan.post_station.products import drop_score, item_icons, product_strip
from module.jiangnan.post_station.resource_targets import TARGETS, resource_target
from module.jiangnan.post_station.vision import (
    bubble, bubble_click_point, match, page, red_arrow, pinned_labels, pinned_names,
    resource_target_obstructed, unreachable, crew_shortage_confirm,
)
from module.logger import logger


class ResourceUnreachable(Exception):
    """The game explicitly rejected the current gathering destination."""


class ResourceNotFound(Exception):
    """A completed resource-list search did not contain the requested item."""


class JiangnanYingtianPostStation(JiangnanBuilding):
    TASK = 'JiangnanYingtianPostStation'
    GROUP = 'post_station'
    CITY = '应天府'
    MAP_NAMES = MAP_NAMES
    MAP_FIELDS = MAP_FIELDS

    def setting(self, field, default=None):
        return self.config.cross_get(f'{self.TASK}.{self.GROUP}.{field}', default=default)

    def save(self, **values):
        for key, value in values.items():
            self.config.modified[f'{self.TASK}.{self.GROUP}.{key}'] = value
        self.config.update()

    def click_at(self, x, y, name):
        self.device.click(Button(area=(), color=(), button=(x-3, y-3, x+3, y+3), name=name))

    def wait_page(self, expected, timeout=20, stop_on_city=False):
        # Device screenshots trigger the idle watchdog after 60 seconds.
        # A failed transition must return to task cleanup before that limit.
        deadline = time.monotonic() + min(timeout, 45)
        stable = 0
        city_frames = 0
        while time.monotonic() < deadline:
            self.device.sleep(.35)
            self.device.screenshot()
            current = recognize_frame(self.device, page)
            if current == 'crew_shortage':
                self._station_crew_shortage = True
                logger.warning('Post station expedition requires a captain and two free crew members; defer')
                return None
            # Gathering can report insufficient stamina after the next search
            # has already started. Hand it back to collect_once immediately.
            if current == 'exhausted' and current not in expected:
                logger.info('Post station transition interrupted by insufficient stamina')
                return None
            stable = stable + 1 if current in expected else 0
            if stable >= 2:
                return current
            if self.is_network_timeout_popup():
                self.handle_network_timeout_popup()
                return None
            if stop_on_city:
                city_frames = city_frames + 1 if (
                    current == 'unknown' and self.current_navigation_page() == 'main'
                ) else 0
                if city_frames >= 2:
                    logger.warning('Post station transition returned to city')
                    self.save_abnormal_screenshot('post_station_transition_returned_city')
                    return None
        self.save_abnormal_screenshot('post_station_transition_timeout')
        return None

    def current_navigation_page(self):
        current = recognize_frame(self.device, page)
        return 'post_station_' + current if current != 'unknown' else super().current_navigation_page()

    def _read_ratio(self, area, expected, switching=False):
        values = []
        for _ in range(2):
            self.device.screenshot()
            if recognize_frame(self.device, page) != expected:
                return None
            original = crop(self.device.image, area)
            lines = read_consensus(
                [original, cv2.resize(original, None, fx=3, fy=3)],
            )
            parsed = [parse_stock(line, switching) for line in lines]
            if len(parsed) != 2 or parsed[0] is None or parsed[0] != parsed[1]:
                logger.warning(f'Post station ratio uncertain: {lines}')
                return None
            values.append(parsed[0])
            self.device.sleep(.15)
        return values[0] if values[0] == values[1] else None

    def read_rations(self, switching=False):
        ratio = self._read_ratio((632, 421, 701, 456) if switching else (592, 461, 655, 497),
                                 'exit' if switching else 'overview', switching)
        self.save(Rations=str(ratio[0]) if ratio else '未识别')
        return ratio

    def open_station(self):
        if recognize_frame(self.device, page) == 'overview':
            return True
        if not self.switch_city(self.CITY):
            return False
        if not self.search_building('驿站', exact=True, handle_interference=False):
            return False
        self.device.screenshot()
        from module.jiangnan.recognition.foundation_trial import resolve
        target = resolve(self, logger)
        if target is None:
            return False
        self._click_searched_building(target)
        return bool(self.wait_page(('overview',)))

    def depart_station(self, timeout=15):
        """Retry a missed departure only while the station overview is visible."""
        deadline = time.monotonic() + timeout
        clicks = 0
        last_click = float('-inf')
        stable = 0
        while time.monotonic() < deadline:
            self.device.screenshot()
            if self.is_network_timeout_popup():
                self.handle_network_timeout_popup()
                return False
            current = recognize_frame(self.device, page)
            if current == 'characters':
                stable += 1
                if stable >= 2:
                    return True
            else:
                stable = 0
                if current == 'overview' and clicks < 3 and time.monotonic()-last_click >= 2:
                    clicks += 1
                    logger.info(f'Post station departure click: {clicks}/3')
                    self.click_at(950, 532, 'POST_STATION_DEPART')
                    last_click = time.monotonic()
                elif current not in ('overview', 'unknown'):
                    logger.warning(f'Post station departure changed to {current}')
                    return False
            self.device.sleep(.35)
        logger.warning('Post station departure did not open captain selection')
        self.save_abnormal_screenshot('post_station_departure_timeout')
        return False

    def select_captain(self):
        """Read only six visible cards, never scroll this page."""
        if not self.wait_page(('characters',)):
            return False
        observations = []
        for _ in range(2):
            self.device.screenshot()
            if recognize_frame(self.device, page) != 'characters':
                return False
            areas = []
            for row in range(3):
                for col in range(2):
                    dx, dy = col * 382, row * 216
                    areas.extend(((458+dx, 72+dy, 583+dx, 110+dy),
                                  (546+dx, 136+dy, 688+dx, 165+dy)))
            lines = read_consensus(
                [crop(self.device.image, area) for area in areas])
            candidates = []
            for slot in range(6):
                name = normalize(lines[slot*2])
                ratio = parse_stamina(lines[slot*2+1])
                if ratio and all(n == int(n) for n in ratio):
                    candidates.append(Captain(slot, name, int(ratio[0]), int(ratio[1])))
            observations.append(candidates)
            self.device.sleep(.2)
        confirmed = [c for c in observations[0] if c in observations[1]]
        from module.jiangnan.residents.resident_reservation import resident_policy

        policy = resident_policy(getattr(self, 'config', None), self.CITY, 'station')
        preferred = names(self.setting('PreferredCaptains', ''))
        if policy:
            authorized = [candidate for candidate in confirmed if policy.rank(candidate.name) == 0]
            fallback = [candidate for candidate in confirmed if policy.rank(candidate.name) == 1]
            captain = choose_captain(authorized, preferred) or choose_captain(fallback, preferred)
        else:
            captain = choose_captain(confirmed, preferred)
        if captain is None:
            self.save_abnormal_screenshot('post_station_no_usable_captain')
            self.save(Status='第一页没有可确认且符合授权的正体力队长；稍后重试'
                      if policy else '第一页没有可确认的正体力队长；稍后重试')
            return False
        logger.info(f'Post station captain: {captain.name} {captain.current}/{captain.maximum}')
        self.save(Captain=captain.name or f'第一页第{captain.slot+1}位（姓名未识别）')
        self.click_at(390 + captain.slot % 2 * 382, 170 + captain.slot // 2 * 216, 'POST_STATION_CAPTAIN')
        return bool(self.wait_page(('maps', 'field'), timeout=45, stop_on_city=True))

    def select_map(self, key):
        self._pinned_resources = ()
        self._pinned_search_initialized = False
        current = recognize_frame(self.device, page)
        if current == 'field':
            return True  # Switching captains reloads the same destination.
        self._station_map_frame = None
        # Use a visible, fully recognized plaque before resetting the list.
        # Preserve the two up / three down recovery path for a missing target.
        for attempt in range(6):
            if current != 'maps':
                return False
            box = match(self.device.image, 'map_' + key, MAP_REGION)
            if box:
                # Save destination before loading, allowing restart recovery.
                self._station_map_frame = self.device.image.copy()
                self._station_map_key = key
                self.save(CurrentMap=key)
                self.click_at((box[0]+box[2])//2, (box[1]+box[3])//2, 'POST_STATION_MAP_SELECT')
                return bool(self.wait_page(('field',), timeout=90))
            if attempt == 5:
                break
            if attempt < 2:
                gestures.move(self.device, (960, 240), (960, 590), name='POST_STATION_MAP_TOP',
                              delay=.4, capture=True)
            else:
                gestures.move(self.device, (960, 590), (960, 220), name='POST_STATION_MAP_DOWN',
                              delay=.4, capture=True)
            current = recognize_frame(self.device, page)
        return False

    def open_pinned_search(self, resource=None):
        self.device.screenshot()
        current = self._wait_resource_frame()
        if current == 'field':
            # Different pinned items are distinct searches. Keep the device
            # watchdog active without merging their normal round-robin clicks.
            name = 'POST_STATION_ITEM_SEARCH'
            self.click_at(1220, 236, f'{name}:{resource}' if resource else name)
            if not self.wait_page(('list',)):
                return False
        elif current != 'list':
            return False
        if not getattr(self, '_pinned_search_initialized', False):
            # Preserve the game's pinned-first order in the All tab. No gather
            # filter or scrolling on subsequent resource searches.
            self.click_at(524,84,'POST_STATION_ITEMS_ALL')
            self.device.sleep(.2)
            gestures.move(self.device, (1040, 205), (1040, 600), name='POST_STATION_PINNED_TOP_ONCE',
                          delay=.3, capture=True)
            if recognize_frame(self.device, page) != 'list':
                return False
            self._pinned_search_initialized = True
        return True

    def discover_pinned_resources(self):
        if not self.open_pinned_search():
            return None
        previous = None
        stable = 0
        for _ in range(12):
            boxes = pinned_labels(self.device.image)
            signature = tuple(boxes)
            if (previous is not None and len(previous) == len(signature)
                    and all(max(abs(a-b) for a,b in zip(old,new)) <= 3
                            for old,new in zip(previous,signature))):
                stable += 1
            else:
                stable = 1
            if stable >= 3:
                break
            previous = signature
            self.device.sleep(.15)
            self.device.screenshot()
            if recognize_frame(self.device, page) != 'list':
                return None
        else:
            self.save_abnormal_screenshot('post_station_pins_unstable')
            return None
        readings = pinned_names(self.device.image)
        resources = tuple(name for name, _ in readings)
        if not all(resources) or len(set(resources)) != len(resources):
            # Uncertain pins must not be interpreted as an empty map.
            self._pinned_resources = ()
            self.save_abnormal_screenshot('post_station_pin_names_uncertain')
            return None
        self._pinned_resources = resources
        self.save(PinnedResources='、'.join(resources) if resources else '当前地图首页没有置顶资源')
        logger.attr('PostStationPinnedResources', tuple(resources))
        return tuple(resources)

    def open_resource(self, name):
        if name not in getattr(self, '_pinned_resources', ()):
            raise ResourceNotFound(name)
        if not self.open_pinned_search(resource=name):
            return False
        box = self.stable_resource_label(name)
        if not box:
            if self._resource_list_unstable or recognize_frame(self.device, page) != 'list':
                return False
            raise ResourceNotFound(name)
        # Still require a pin on this exact card: do not collect an unpinned
        # item if the player edits the game's pins while the task is running.
        if not any(max(abs(a-b) for a,b in zip(pin,box)) <= 6
                   for pin in pinned_labels(self.device.image)):
            raise ResourceNotFound(name)
        self._resource_arrow_samples = []
        self._resource_arrow_frame = None
        self._resource_arrow_at = 0
        sample = getattr(self, '_station_sample', None)
        if sample:
            sample.frame('list', self.device.image, label=box)
        logger.info(f'Post station locate pinned resource: {name}, label={box}')
        self.click_at((box[0]+box[2])//2,(box[1]+box[3])//2,f'POST_STATION_RESOURCE:{name}')
        return self.wait_resource_target()

    def stable_resource_label(self, name, timeout=3):
        """Require three matching label positions after scrolling/rebounding."""
        deadline = time.monotonic() + timeout
        previous = None
        stable = 0
        absent = 0
        self._resource_list_unstable = False
        while time.monotonic() < deadline:
            if recognize_frame(self.device, page) != 'list':
                return None
            matches = [box for title, box in pinned_names(self.device.image) if title == name]
            box = matches[0] if len(matches) == 1 else None
            if box:
                self._resource_list_unstable = True
                absent = 0
                stable = stable+1 if previous and max(abs(a-b) for a,b in zip(previous,box)) <= 3 else 1
                previous = box
                if stable >= 3:
                    self._resource_list_unstable = False
                    return box
            else:
                absent += 1
                stable = 0
                previous = None
                if absent >= 3:
                    self._resource_list_unstable = False
                    return None
            self.device.sleep(.2)
            self.device.screenshot()
        return None

    def remember_resource_arrow(self):
        arrow = red_arrow(self.device.image)
        if arrow:
            self._resource_arrow_samples.append(arrow)
            self._resource_arrow_frame = self.device.image.copy()
            self._resource_arrow_at = time.monotonic()
        return arrow

    def _wait_resource_frame(self, timeout=2):
        """Wait through a short blurred transition without sending map input."""
        deadline = time.monotonic() + timeout
        self.check_resource_reachable()
        current = recognize_frame(self.device, page)
        while current == 'unknown' and time.monotonic() < deadline:
            if self.is_network_timeout_popup():
                self.handle_network_timeout_popup()
                return 'interrupted'
            self.device.sleep(.10)
            self.device.screenshot()
            self.check_resource_reachable()
            current = recognize_frame(self.device, page)
        return current

    @contextmanager
    def _fast_resource_frames(self):
        """Use 100ms frames locally and restore the caller's interval on exit."""
        timer = getattr(self.device, '_screenshot_interval', None)
        previous = getattr(timer, 'limit', None)
        setter = getattr(self.device, 'screenshot_interval_set', None)
        changed = isinstance(previous, (int, float)) and previous > .1 and callable(setter)
        if changed:
            setter(.1)
        try:
            yield
        finally:
            if changed:
                setter(previous)

    def wait_resource_target(self, timeout=8):
        with self._fast_resource_frames():
            return self._wait_resource_target(timeout)

    def _wait_resource_target(self, timeout):
        """Capture the short-lived arrow on the first field frame, before sleeping."""
        deadline = time.monotonic() + timeout
        field_frames = 0
        while time.monotonic() < deadline:
            self.device.screenshot()
            self.check_resource_reachable()
            current = recognize_frame(self.device, page)
            if current == 'field':
                field_frames += 1
                arrow = self.remember_resource_arrow()
                if arrow:
                    logger.attr('PostStationResourceArrow', arrow)
                    return True
                if bubble(self.device.image):
                    return True
                if field_frames >= 8:
                    logger.warning('Post station resource list closed without a visible target arrow')
                    return True  # collect_once retries the search, without guessing a point.
            elif current not in ('list', 'unknown'):
                logger.warning(f'Post station resource search changed to {current}')
                return False
            self.device.sleep(.05)
        logger.warning('Post station resource search did not return to the field')
        self.save_abnormal_screenshot('post_station_resource_selection_timeout')
        return False

    def locate_bubble(self, resource):
        with self._fast_resource_frames():
            return self._locate_resource_bubble(resource)

    def _locate_resource_bubble(self, resource):
        """Confirm the requested resource in two fresh frames, then make one precise click."""
        previous_target = None
        previous_frame = None
        started_at = time.monotonic()
        deadline = started_at + 1.8
        while time.monotonic() < deadline:
            self.check_resource_reachable()
            if self._wait_resource_frame() != 'field':
                return None
            found = bubble(self.device.image)
            sample = getattr(self, '_station_sample', None)
            if found:
                if sample:
                    sample.frame('bubble', self.device.image, bubble=found)
                return found
            arrow = red_arrow(self.device.image)
            if sample and ('scene' not in sample.frames or arrow):
                sample.frame('scene', self.device.image, arrow=arrow)
            if resource not in TARGETS:
                logger.warning(f'No native station sprite registered for {resource}')
                self._resource_target_missing = True
                return None
            if arrow:
                self.remember_resource_arrow()
            else:
                samples = getattr(self, '_resource_arrow_samples', ())
                reference = getattr(self, '_resource_arrow_frame', None)
                age = time.monotonic()-getattr(self, '_resource_arrow_at', 0)
                # Re-match the current image; never reuse an old click point.
                # A disappearing arrow is usable briefly only for a stationary
                # target and camera, as in the first frame after list dismissal.
                if (samples and age <= 1.2
                        and max(s[0] for s in samples)-min(s[0] for s in samples) <= 12
                        and self._map_view_unchanged(reference, self.device.image)):
                    arrow = samples[-1]
            key = sample.data['map_key'] if sample else getattr(self, '_station_map_key', None)
            target = resource_target(self.device.image, resource, arrow, key) if arrow else None
            if target and resource_target_obstructed(self.device.image, target.point):
                if sample:
                    sample.frame('scene', self.device.image, arrow=arrow, **vars(target))
                    sample.reason = 'roof'
                self._resource_target_obstructed = True
                logger.info('Post station resource target is covered by a building roof; skip this turn')
                return None
            if (target and previous_target
                    and target.method == previous_target.method
                    and abs(target.point[0]-previous_target.point[0]) <= 12
                    and abs(target.point[1]-previous_target.point[1]) <= 14
                    and self._map_view_unchanged(previous_frame, self.device.image)):
                logger.attr('PostStationResourceTarget', (resource, target.point, target.box, round(target.score, 3)))
                logger.attr('PostStationTargetMethod', target.method)
                logger.attr('PostStationTargetReadyMs', round((time.monotonic()-started_at)*1000))
                if sample:
                    sample.frame('scene', self.device.image, arrow=arrow, **vars(target))
                self._resource_target_clicked = True
                self.click_at(*target.point, 'POST_STATION_RESOURCE_TARGET')
                # A missing bubble is a failed attempt, not permission to probe
                # other heights. collect_once preserves the normal loop order.
                for _ in range(8):
                    self.device.sleep(.10)
                    self.device.screenshot()
                    self.check_resource_reachable()
                    if self._wait_resource_frame() != 'field':
                        return None
                    found = bubble(self.device.image)
                    if found:
                        if sample:
                            sample.frame('bubble', self.device.image, bubble=found)
                        logger.attr('PostStationGatherBubble', found)
                        return found
                logger.warning('Post station recognized target clicked without a gathering bubble')
                return None
            previous_target = target
            previous_frame = self.device.image.copy() if target else None
            self.device.sleep(.08)
            self.device.screenshot()
        self._resource_target_missing = True
        logger.warning(f'Post station target {resource} not confirmed; skip without guessing a click')
        return None

    def _read_field_stamina(self):
        """Read only the current HUD value; disagreement is unknown."""
        if recognize_frame(self.device, page) != 'field':
            return None
        original = crop(self.device.image, (10, 150, 80, 180))
        readings = read_consensus([
            original, cv2.resize(original, None, fx=3, fy=3),
        ], cand_alphabet='0123456789')
        values = [str(value).strip() for value in readings]
        if (len(values) != 2 or values[0] != values[1]
                or not values[0].isascii() or not values[0].isdigit()):
            return None
        return int(values[0])

    def _retire_confirmed_gather_clicks(self, resource, stamina_before):
        # Sending a click is not progress. Keep the watchdog history unless
        # two fresh field frames show the same reduced stamina and no bubble.
        if stamina_before is None or stamina_before <= 0:
            logger.attr('PostStationGatherUnconfirmed', (resource, stamina_before, None, 'before unreadable or zero'))
            return False
        stamina_after = self._read_field_stamina()
        remaining_bubble = bubble(self.device.image) is not None
        rejected = unreachable(self.device.image)
        if (stamina_after is None or stamina_after >= stamina_before
                or remaining_bubble or rejected):
            logger.attr('PostStationGatherUnconfirmed',
                        (resource, stamina_before, stamina_after,
                         f'bubble={remaining_bubble}, unreachable={rejected}'))
            return False
        # Stamina is animated downwards (e.g. 140 -> 126 -> 125), rather
        # than changing atomically. Wait a bounded number of fresh frames
        # for two equal values; a mere decrease still never proves success.
        for attempt in range(6):
            self.device.sleep(.15)
            self.device.screenshot()
            self.check_resource_reachable()
            confirmed_stamina = self._read_field_stamina()
            if (confirmed_stamina is None or confirmed_stamina >= stamina_before
                    or bubble(self.device.image) is not None):
                break
            if confirmed_stamina == stamina_after:
                break
            stamina_after = confirmed_stamina
        else:
            confirmed_stamina = None
        if confirmed_stamina != stamina_after:
            logger.attr('PostStationGatherUnconfirmed',
                        (resource, stamina_before, stamina_after, confirmed_stamina, 'unstable frame or bubble'))
            return False
        if bubble(self.device.image) is not None:
            return False
        for name in (f'POST_STATION_ITEM_SEARCH:{resource}',
                     f'POST_STATION_RESOURCE:{resource}',
                     'POST_STATION_RESOURCE_TARGET', 'POST_STATION_GATHER_CONFIRM'):
            self.device.click_record_remove(name)
        logger.attr('PostStationGatherStaminaProgress',
                    (resource, stamina_before, stamina_after))
        return True

    def _field_stamina_exhausted(self):
        """Confirm zero on the field HUD after a failed target interaction."""
        for attempt in range(2):
            current = recognize_frame(self.device, page)
            if current == 'exhausted':
                return True
            if current != 'field':
                return False
            # Read only the current value. The separate "最大..." row must
            # never be merged into it or confused with the remaining stamina.
            original = crop(self.device.image, (10, 150, 80, 180))
            readings = read_consensus([
                original, cv2.resize(original, None, fx=3, fy=3),
            ], cand_alphabet='0123456789')
            if len(readings) != 2 or any(str(value).strip() != '0' for value in readings):
                return False
            if attempt == 0:
                self.device.sleep(.15)
                self.device.screenshot()
        logger.info('Post station field stamina confirmed zero; stop gathering')
        return True

    def collect_once(self, resource):
        self._resource_target_clicked = False
        self._resource_target_obstructed = False
        self._resource_target_missing = False
        try:
            result = self._collect_resource(resource)
            if result == 'failed':
                current = self._wait_resource_frame()
                sample = getattr(self, '_station_sample', None)
                if sample and current == 'craft':
                    sample.frame('panel', self.device.image)
                    sample.reason = 'craft'
                if current == 'craft' or (
                        self._resource_target_clicked
                        and current not in ('field', 'exhausted', 'interrupted')):
                    if current == 'craft':
                        returned = self.close_resource_craft()
                    else:
                        # A target interaction can open another building or
                        # panel. Send one BACK, then require the field before
                        # resuming the resource loop; never confirm that panel.
                        if self.is_network_timeout_popup():
                            self.handle_network_timeout_popup()
                            return 'failed'
                        logger.info(f'Post station target opened {current}; return to field')
                        self.device.press_back()
                        returned = self.wait_page(('field', 'exhausted'), timeout=4)
                    if not returned:
                        return 'failed'
                    if recognize_frame(self.device, page) == 'exhausted' or self._field_stamina_exhausted():
                        self.save(Status='体力已耗尽，结束采集并进入换队长或回城流程')
                        return 'exhausted'
                    logger.info(f'Post station unexpected panel closed while locating {resource}; '
                                'continue the resource loop')
                    self.save(Status=f'{resource} 点到其他界面，已返回，继续循环采集')
                    return 'skipped'
                if current == 'exhausted' or (current == 'field' and self._field_stamina_exhausted()):
                    self.save(Status='体力已耗尽，结束采集并进入换队长或回城流程')
                    return 'exhausted'
                if current in ('field','list'):
                    logger.warning(f'Post station resource attempt failed; skip this turn only: {resource}')
                    self.save(Status=f'{resource} 本次采集未完成，跳过一次，下一轮继续尝试')
                    return 'skipped'
            return result
        except ResourceNotFound:
            return 'missing'
        except ResourceUnreachable:
            logger.info(f'Post station resource unreachable; skip this attempt: {resource}')
            self.save(Status=f'{resource} 本次无法到达，继续下一项，按连续失败次数决定是否重试')
            # A floating toast can overlap the start of the next resource.
            # Let it disappear before attributing a new rejection to that item.
            deadline = time.monotonic() + 4
            while time.monotonic() < deadline:
                self.device.sleep(.10)
                self.device.screenshot()
                if not unreachable(self.device.image):
                    return 'unreachable'
            logger.warning('Post station unreachable toast did not disappear')
            return 'failed'

    def check_resource_reachable(self):
        if unreachable(self.device.image):
            raise ResourceUnreachable()

    def _firefly_challenge(self):
        """Run one paid attempt. The stamina debit precedes the actual game."""
        deadline = time.monotonic() + 7
        started = False
        taps = 0
        field_since = None
        target = Button(area=(), color=(), button=(697, 415, 703, 421),
                        name='POST_STATION_FIREFLY_TAP')
        while time.monotonic() < deadline:
            self.device.screenshot()
            state = challenge_state(self.device.image)
            if state:
                field_since = None
                if state == 'start' and not started:
                    self.click_at(703, 531, 'POST_STATION_FIREFLY_START')
                    started = True
                    deadline = time.monotonic() + 13
                elif state == 'active' and started and taps < 48:
                    # One bounded gesture like Device.multi_click, but verify
                    # the live timer again before every individual tap.
                    self.device.click(target, control_check=taps == 0)
                    taps += 1
                    continue
            else:
                self.check_resource_reachable()
                current = recognize_frame(self.device, page)
                if current == 'exhausted':
                    return 'exhausted'
                if current == 'field' and started and taps:
                    if firefly_reward(self.device.image):
                        logger.attr('PostStationFireflyTaps', taps)
                        return 'reward'
                    if field_since is None:
                        field_since = time.monotonic()
                    elif time.monotonic() - field_since > 4:
                        break
                elif current not in ('unknown', 'field'):
                    return 'failed'
                else:
                    field_since = None
            self.device.sleep(.08)
        self.save_abnormal_screenshot('post_station_firefly_unconfirmed')
        self.save(Status='流萤挑战未确认掉落，未计为采集成功')
        return 'unconfirmed' if recognize_frame(self.device, page) == 'field' else 'failed'

    def _collect_resource(self, resource):
        if not self.open_resource(resource):
            if recognize_frame(self.device, page) == 'craft':
                return 'failed'  # collect_once dismisses this known non-gathering panel.
            if recognize_frame(self.device, page) == 'exhausted':
                return 'exhausted'
            logger.warning(f'Post station resource selection failed: {resource}; '
                           'do not mark this item as absent')
            self.save_abnormal_screenshot('post_station_resource_selection_failed')
            return 'failed'
        box = self.locate_bubble(resource)
        if box is None:
            if getattr(self, '_resource_target_missing', False):
                sample = getattr(self, '_station_sample', None)
                if sample:
                    sample.reason = 'unmatched' if resource in TARGETS else 'unmapped'
                reason = '未确认目标位置' if resource in TARGETS else '尚未配置原生素材'
                self.save(Status=f'{resource} {reason}，本轮跳过')
                return 'skipped'
            if getattr(self, '_resource_target_obstructed', False):
                self.save(Status=f'{resource} 被建筑遮挡，本轮跳过，下一轮继续尝试')
                return 'skipped'
            current = recognize_frame(self.device, page)
            if (current in ('craft', 'exhausted')
                    or (getattr(self, '_resource_target_clicked', False) and current != 'field')):
                return 'exhausted' if current == 'exhausted' else 'failed'
            self.save_abnormal_screenshot('post_station_arrow_or_bubble_missing')
            return 'failed'
        if resource and resource not in item_icons():
            self.save(Status=f'{resource} 缺少产物图标，本轮跳过')
            return 'skipped'
        if resource:
            # A search can land on a different node or open the previous
            # bubble. Never confirm it just because it has the right shape.
            for attempt in range(16):
                strip = product_strip(self.device.image, box)
                if drop_score(strip, resource) >= .64:
                    break
                if attempt == 15 or (attempt >= 2 and not red_arrow(self.device.image)):
                    sample = getattr(self, '_station_sample', None)
                    if sample:
                        sample.reason = 'drop_unverified'
                    logger.warning(f'Post station drop not verified: {resource}')
                    return 'skipped'
                self.device.sleep(.2)
                self.device.screenshot()
                if recognize_frame(self.device, page) != 'field':
                    return 'skipped'
                box = bubble(self.device.image)
                if not box:
                    return 'skipped'
        point = bubble_click_point(self.device.image, box)
        if point is None:
            logger.warning('Post station gathering bubble has no point clear of the arrow')
            return 'failed'
        stamina_before = self._read_field_stamina()
        # Retain the actual confirmation frame only when progress is unconfirmed.
        # The post-click frame alone cannot distinguish a bad target/bubble from
        # a rejected or delayed gathering action.
        confirm_frame = self.device.image.copy()
        # Confirm inside the bubble, clear of the moving arrow.
        self.click_at(*point, 'POST_STATION_GATHER_CONFIRM')
        if resource == '萤火虫':
            with self._fast_resource_frames():
                result = self._firefly_challenge()
            if result != 'reward':
                return result
            if not self._retire_confirmed_gather_clicks(resource, stamina_before):
                self.save_abnormal_screenshot('post_station_firefly_stamina_unconfirmed')
                return 'unconfirmed'
            for name in ('POST_STATION_FIREFLY_START', 'POST_STATION_FIREFLY_TAP'):
                self.device.click_record_remove(name)
            self.save(Status='流萤挑战已确认萤火虫掉落，继续下一项')
            return 'submitted'
        # Rejection toasts can arrive after an initially unchanged field.
        # Observe for 1.2s without opening another search, so a late rejection
        # stays attributed to this resource. Stop immediately on exhaustion.
        with self._fast_resource_frames():
            for attempt in range(7):
                self.device.sleep(.3 if attempt == 0 else .15)
                self.device.screenshot()
                current = self._wait_resource_frame()
                if current == 'exhausted':
                    self.save(Status='体力不足，结束采集并进入换队长或回城流程')
                    return 'exhausted'
                if current != 'field':
                    logger.warning(f'Post station gather confirmation changed to {current}')
                    return 'failed'
        if not self._retire_confirmed_gather_clicks(resource, stamina_before):
            logger.attr('PostStationGatherAttempt',
                        (resource, point, box, stamina_before))
            self.save_abnormal_screenshot('post_station_gather_before', image=confirm_frame)
            self.save_abnormal_screenshot('post_station_gather_unconfirmed')
            self.save(Status=f'{resource} 已点击但未确认采集成功，计入本资源连续失败，继续下一项')
            return 'unconfirmed'
        self.save(Status=f'{resource} 已确认采集成功，继续下一项')
        return 'submitted'

    def _new_sample(self, key, resource):
        sample = StationSample(self.CITY, key, self.MAP_NAMES[key], resource)
        if getattr(self, '_station_map_key', None) == key and self._station_map_frame is not None:
            sample.frames['map'] = self._station_map_frame
        return sample

    def _gather_with_sample(self, key, resource):
        sample = self._new_sample(key, resource)
        self._station_sample = sample
        try:
            result = self.collect_once(resource)
        finally:
            self._station_sample = None
        sample.finish(result, self.device.image)
        return result

    def gather(self, key, resources=None):
        live = resources is None or getattr(self, '_station_map_key', None) == key
        if resources is None:
            resources = self.discover_pinned_resources()
            if not resources and getattr(self, '_station_map_key', None) == key:
                sample = self._new_sample(key, '置顶列表')
                sample.finish('list_unreadable' if resources is None else 'empty', self.device.image)
            if resources is None:
                return False
            if not resources:
                self.save(Status=f'{self.MAP_NAMES[key]} 没有置顶资源，跳过此地图')
                return 'empty'
        deferred = set()
        failures = {}
        while True:
            for resource in resources:
                if resource in deferred:
                    continue
                result = self._gather_with_sample(key, resource) if live else self.collect_once(resource)
                if result == 'exhausted':
                    return True
                if result == 'failed':
                    return False
                if result in ('skipped', 'unreachable', 'missing', 'unconfirmed'):
                    # Consecutive attempts of THIS item, across rounds. Other
                    # resources' failures or successes never change its streak.
                    failures[resource] = failures.get(resource, 0) + 1
                    count = failures[resource]
                    if count >= 3:
                        deferred.add(resource)
                        logger.warning(f'Post station defer resource after 3 consecutive '
                                       f'unsuccessful attempts: {resource}')
                        self.save(Status=f'{resource} 连续失败3次，本次出征不再参与循环，继续其他资源')
                    else:
                        logger.info(f'Post station resource failure streak: {resource} {count}/3 ({result})')
                        self.save(Status=f'{resource} 连续失败{count}/3次，继续下一项，下一轮重试')
                else:
                    failures[resource] = 0
            if all(resource in deferred for resource in resources):
                self.save(Status=f'{self.MAP_NAMES[key]} 所有置顶资源均连续失败3次，稍后重试')
                return False

    def close_resource_craft(self):
        if recognize_frame(self.device, page) != 'craft':
            return False
        # Tap outside the paper panel; the make button spends materials/stamina.
        self.click_at(1145, 520, 'POST_STATION_CLOSE_CRAFT')
        return bool(self.wait_page(('field',), timeout=5))

    def exit_dialog(self):
        self.device.screenshot()
        current = recognize_frame(self.device, page)
        if current == 'craft':
            if not self.close_resource_craft():
                return False
            current = recognize_frame(self.device, page)
        if current == 'exhausted':
            self.click_at(1020, 610, 'POST_STATION_DISMISS_EXHAUSTED')
            # Exhaustion can arrive after the next item search has already
            # opened its list. Dismissing it restores that list, not the field.
            if not self.wait_page(('field', 'list', 'exit')):
                return False
            current = recognize_frame(self.device, page)
        if current == 'list':
            self.click_at(1145, 520, 'POST_STATION_CLOSE_LIST')
            if not self.wait_page(('field', 'exit')):
                return False
        if recognize_frame(self.device, page) == 'exit':
            return True
        if recognize_frame(self.device, page) != 'field':
            return False
        # A failed collection can leave a bubble; dismiss it before the exit.
        if bubble(self.device.image):
            self.click_at(1020, 540, 'POST_STATION_CLOSE_BUBBLE')
            self.device.sleep(.25)
        self.click_at(1220, 635, 'POST_STATION_LEAVE_MAP')
        return bool(self.wait_page(('exit',)))

    def return_city(self):
        self.click_at(816, 494, 'POST_STATION_RETURN_CITY')
        # Loading can last tens of seconds. Never send BACK during this period.
        deadline = time.monotonic() + 90
        main_frames = 0
        while time.monotonic() < deadline:
            self.device.sleep(.5)
            self.device.screenshot()
            if self.handle_startup_popup():
                main_frames = 0
                logger.info('Popup handled after post station return; recheck city')
                continue
            if recognize_frame(self.device, page) == 'unknown' and super().current_navigation_page() == 'main':
                main_frames += 1
                if main_frames >= 2:
                    self.save(CurrentMap='')
                    return True
            else:
                main_frames = 0
        self.save_abnormal_screenshot('post_station_return_city_timeout')
        return False

    def _cleanup(self):
        current = recognize_frame(self.device, page)
        if current == 'crew_shortage':
            self._station_crew_shortage = True
            box = crew_shortage_confirm(self.device.image)
            if box is None:
                return False
            self.click_at((box[0]+box[2])//2, (box[1]+box[3])//2,
                          'POST_STATION_CREW_SHORTAGE_CONFIRM')
            self.device.sleep(.4)
            self.device.screenshot()
            if recognize_frame(self.device, page) == 'crew_shortage':
                return False
            return super().ui_goto_main()
        if current in ('field', 'list', 'exhausted', 'exit', 'craft'):
            return self.exit_dialog() and self.return_city()
        if current in ('characters', 'maps', 'overview'):
            # These ordinary paper panels close by tapping outside the right edge.
            for _ in range(3):
                self.click_at(1145, 520, 'POST_STATION_CLOSE_PANEL')
                self.device.sleep(.4)
                self.device.screenshot()
                current = recognize_frame(self.device, page)
                if current == 'exit':
                    return self.return_city()
                if current == 'unknown':
                    return super().ui_goto_main()
            return False
        return super().ui_goto_main()

    def run(self):
        logger.hr(f'JIANGNAN POST STATION {self.CITY}', level=0)
        self._station_crew_shortage = False
        minutes = interval_minutes(self.setting('IntervalRations', 1))
        self.save(Interval=interval_label(self.setting('IntervalRations', 1)))
        available = enabled_maps({key:self.setting(field,True) for key,field in self.MAP_FIELDS.items()}, self.MAP_NAMES)
        if not available:
            self.save(Status='未勾选地图，本次跳过驿站')
            self.config.task_delay(minute=minutes)
            return True
        threshold = Decimal(str(self.setting('RationThreshold', 3)))
        if not threshold.is_finite() or threshold < 0:
            raise ValueError('粮草阈值必须是非负数')
        self.device.screenshot()
        # Recover a previous interrupted expedition before starting a new one.
        if recognize_frame(self.device, page) != 'overview' and not self._cleanup():
            self.save(Status='未能从上次界面安全返回；等待重试')
            self.config.task_delay(success=False)
            return False
        if self._station_crew_shortage:
            self.save(Status='探险队人员不足，已安全关闭提示，10分钟后复查')
            self.config.task_delay(minute=10)
            return True
        target = next_map(available, self.setting('LastMap', ''), self.MAP_NAMES)
        success = True
        try:
            while target:
                if not self.open_station():
                    success = False
                    break
                rations = self.read_rations()
                if rations is None:
                    self.save(Status='粮草识别不确定，未点击出发')
                    success = False
                    break
                if not can_depart(rations[0], threshold):
                    self.save(Status=f'粮草 {rations[0]} 未大于阈值 {threshold}；等待恢复')
                    break
                if not self.depart_station():
                    success = False
                    break
                if not self.select_captain() or not self.select_map(target):
                    success = False
                    break
                while True:
                    exhausted = self.gather(target)
                    if not exhausted:
                        success = False
                        break
                    if exhausted == 'empty':
                        self.save(LastMap=target, **{
                            self.MAP_FIELDS[target]: False,
                            'Status': f'{self.MAP_NAMES[target]} 没有可采集的置顶资源，已自动取消勾选',
                        })
                        logger.info(f'Post station map auto-disabled without pinned resources: {target}')
                        available = tuple(key for key in available if key != target)
                    else:
                        self.save(LastMap=target)
                    upcoming = next_map(available, target, self.MAP_NAMES)
                    if not self.exit_dialog():
                        success = False
                        break
                    # Read stock/cost here too. Switching may cost multiple rations.
                    remaining = self.read_rations(switching=True)
                    if (exhausted is True and upcoming == target and remaining
                            and can_depart(remaining[0], threshold, cost=remaining[1])):
                        self.click_at(644, 494, 'POST_STATION_SWITCH_CAPTAIN')
                        if self.select_captain() and self.select_map(target):
                            continue
                        success = False
                        break
                    if not self.return_city():
                        success = False
                        break
                    target = upcoming
                    break
                if not success:
                    break
        except Exception:
            # Cleanup can succeed after a workflow exception. It makes the UI
            # safe, but must not turn an interrupted expedition into success.
            success = False
            raise
        finally:
            self.device.screenshot()
            cleaned = self._cleanup()
            success = success and cleaned
            if not success:
                self.save_abnormal_screenshot('post_station_incomplete')
                self.save(Status=(
                    ('探险队人员不足，需要1名特殊居民队长和2名普通队员；'
                     '已安全返回城市，10分钟后复查'
                     if getattr(self, '_station_crew_shortage', False) else
                     '驿站流程未完成；已安全返回城市，10分钟后重试')
                    if cleaned else '驿站流程未完成；未能安全返回城市，需要检查'
                ))
            self.save(LastRun=datetime.now().replace(microsecond=0))
            self.config.task_delay(minute=minutes if success else 10)
        # The scheduler's boolean means whether it is safe to continue other
        # tasks. Keep an incomplete expedition visible in Status and retry it
        # in ten minutes, without turning recovered UI misses into a global
        # stop after three runs. Failed cleanup must still propagate failure.
        return cleaned


def station_runner(task, config, device=None):
    """All city tasks share the same tested workflow with isolated config keys."""
    spec = STATIONS[task]
    cls = type(task, (JiangnanYingtianPostStation,), {
        'TASK': task, 'GROUP': spec['group'], 'CITY': spec['city'],
        'MAP_NAMES': spec['maps'], 'MAP_FIELDS': map_fields(spec['maps']),
    })
    return cls(config=config, device=device, task=task)
