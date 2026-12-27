"""Visit Ningbo's level-one bamboo forests from the top of the map down."""

import math
import re
from datetime import datetime, timedelta

from module.base.button import Button
from module.jiangnan.production.farm_production import FarmTextOcr
from module.jiangnan.recognition.foundation_icons import find_foundation_icon_near
from module.jiangnan.production.mapped_production import MappedProduction
from module.jiangnan.production.mapped_route import MAX_HORIZONTAL_DRAG, NINGBO_CAMERA
from module.jiangnan.production.map_motion import measure_pan
from module.jiangnan.production.ningbo_map import load_layout
from module.jiangnan.production.ningbo_navigation import find_exposed_bamboo_icon, screen_delta
from module.jiangnan.production.camera_stops import PAN_RATIO
from module.jiangnan.production.ningbo_route import ANCHOR, bamboo_stops
from module.jiangnan.recognition.foundation_trial import plot_button, tap_plot
from module.logger import logger


class JiangnanNingboBamboo(MappedProduction):
    TASK = 'JiangnanNingboBamboo'
    CITY = '宁波府'
    ROUTE_TITLE = 'JIANGNAN NINGBO BAMBOO'
    ROUTE_NAME = '宁波竹林'
    REUSE_SHORTAGE_HEADER_ON_MAP = True
    RECOVER_PRODUCTION_PANEL_DURING_HARVEST = True
    SHORT_DRAG_X = NINGBO_CAMERA.short_x
    LONG_DRAG_X = MAX_HORIZONTAL_DRAG
    # The expanded foundation display menu covers x=110..270, y=298..550.
    # Keep the target and its icon clear of it before matching or harvesting.
    CLICKABLE_MAP = (310, 180, 950, 520)
    # The flag sits about 220 pixels above its tile.
    MIN_HARVEST_Y = NINGBO_CAMERA.window[1]

    def __init__(self, config, device=None):
        super().__init__(config=config, device=device, facility='竹林', task_name=self.TASK)
        self.bamboo_level_ocr = FarmTextOcr((208, 598, 310, 658), 'NINGBO_BAMBOO_LEVEL')
        self._bamboo_search_selector = False

    @classmethod
    def _is_level_one_result(cls, text):
        return bool(re.fullmatch(r'[1一]级?竹林[0-9]*', cls.normalize_building_name(text)))

    def _load_route(self):
        layout = load_layout()
        if not layout or not layout['route']:
            raise ValueError('无有效生产路线')
        return (layout,)

    def _locate_route(self):
        return self.search_building(
            self.facility, result_validator=self._is_level_one_result,
            exact=True, handle_interference=False,
        )

    def _click_searched_building(self, target, navigation_buttons=()):
        # The first tap dismisses the search selector, the second opens the tile.
        # Its two button shapes are sufficient here. The counter is never read.
        selector = self._bamboo_search_selector and len(self._find_navigation_buttons()) == 2
        if isinstance(getattr(target, 'plot_context', None), tuple):
            tap_plot(self, target, selector)
        elif selector:
            self.device.multi_click(target, n=2, interval=0.12)
        else:
            self.device.click(target)
        self._bamboo_search_selector = False

    def _before_route_harvest(self):
        super()._before_route_harvest()
        self._bamboo_search_selector = False
        logger.info('宁波竹林先收获当前画面内的完成地块，仓满时允许强制收获并丢弃')

    @staticmethod
    def _map_shift_after_harvest(before, after):
        shift = measure_pan(before, after)
        if shift is None:
            # The shared harvest handler may pan upward to uncover an action.
            shift = measure_pan(before, after, expected=(0, -115), tolerance=125)
        return shift

    def _reopen_after_harvest(self, target, before, tile=None):
        if not self.ui_goto_main(max_back=2):
            return None
        shift = self._map_shift_after_harvest(before, self.device.image)
        if shift is None:
            logger.warning('宁波竹林收获后未能确认原地块的位置')
            self.save_abnormal_screenshot('ningbo_bamboo_harvest_position_lost')
            return None
        dx, dy = map(round, shift)
        if tile is not None:
            # Harvesting may remove a banner or expose a different one.
            plot, center, plots = tile
            point = center[0] + dx, center[1] + dy
            return self._tile_target(plot, point, self.device.image, plots)[0]
        x1, y1, x2, y2 = target.button
        button = (x1 + dx, y1 + dy, x2 + dx, y2 + dy)
        x, y = (button[0] + button[2]) // 2, (button[1] + button[3]) // 2
        left, top, right, bottom = self.CLICKABLE_MAP
        if not (left <= x <= right + 50 and top <= y <= bottom):
            logger.warning(f'宁波竹林收获后地块不在可点击范围：({x}, {y})')
            return None
        return Button(area=(), color=(), button=button, name=target.name)

    def _retry_missed_recipe(self):
        # Only the recipe tile can be retried. Never repeat the worker/start action.
        for attempt in range(2):
            if attempt:
                self.device.sleep(.25)
                self.device.screenshot()
            if self._panel_state()[0] != 'idle':
                return
            if self._ocr_text(self.bamboo_level_ocr, self.device.image) not in ('一级', '1级'):
                return
        logger.info('宁波一级竹林仍停留在配方页，重新选择一次少量竹片')
        self.device.click(Button(
            area=(), color=(), button=self.LEVEL_BUTTONS[1], name='NINGBO_BAMBOO_FIRST_RECIPE',
        ))

    def _produce_at_bamboo(self, target, before=None, tile=None):
        if before is None:
            self.device.screenshot()
            before = self.device.image.copy()
        self._bamboo_harvest_attempted = False
        self._harvest_complete_reference = None
        harvest = self._harvest_route_screen(target)
        if harvest is not None:
            self._bamboo_harvest_attempted = True
            if harvest is False:
                logger.warning('宁波竹林跳过未完成的画面收获，重新定位当前地块')
            target = self._reopen_after_harvest(target, before, tile)
            if target is None:
                return 'harvest_failed', None

        state, _ = self._open_current_production(target=target)
        if state == 'overflow':
            # This route farms bonus drops even when bamboo storage is full.
            self._bamboo_harvest_attempted = True
            logger.info('宁波竹林点击地块后出现仓满，尝试强制收获并丢弃')
            # _open_current_production just matched the transient action.
            # The prompted discard is checked by the shared harvest handler.
            if not self.resolve_warehouse_full(
                force=True, force_button=self._last_production_force_button,
            ):
                return 'overflow', None
            # Skip the same blocked flags unless the force-harvest action moved the map.
            if getattr(self, '_route_blocked_completions', None) and measure_pan(
                self._last_production_map_frame, self.device.image,
            ) != (0, 0):
                self._clear_route_harvest_blocks()
            if self._harvest_route_screen(target) is False:
                logger.warning('宁波竹林跳过未完成的画面收获，重新定位当前地块')
            target = self._reopen_after_harvest(target, before, tile)
            if target is None:
                return 'harvest_failed', None
            state, _ = self._open_current_production(target=target)
        if state != 'idle':
            return state or 'unknown', None

        level = self._ocr_text(self.bamboo_level_ocr, self.device.image)
        if level not in ('一级', '1级'):
            logger.warning(f'宁波竹林面板未确认是一级：{level!r}')
            return 'wrong_level', None

        logger.info('宁波一级竹林：少量竹片，直接开始')
        self.device.click(Button(
            area=(), color=(), button=self.LEVEL_BUTTONS[1], name='NINGBO_BAMBOO_FIRST_RECIPE',
        ))
        if not self._direct_start(city=self.CITY):
            return ('no_workers' if self.last_no_workers else 'start_failed'), None

        finish = self._fixed_recipe_finish()
        if finish is None:
            logger.warning('宁波竹林未记录到直接开始的点击时间')
            return 'start_failed', None
        return 'started', finish

    @staticmethod
    def _button_center(button):
        x1, y1, x2, y2 = button.button
        return (x1 + x2) / 2, (y1 + y2) / 2

    def _pan_to_tile(self, point, frame, aim=None):
        left, top, right, bottom = self.CLICKABLE_MAP
        top = max(top, self.MIN_HARVEST_Y)
        short_dx, max_dy, tolerance = self.SHORT_DRAG_X, NINGBO_CAMERA.max_y, 85
        center_x, center_y = NINGBO_CAMERA.center
        allow_long_drag = True
        x, y = point
        # Budget steps using the shortest accepted movement of a full drag.
        horizontal_gap = max(left - x, x - right, 0)
        vertical_gap = max(top - y, y - bottom, 0)
        max_drags = math.ceil(max(
            horizontal_gap / (short_dx - tolerance),
            vertical_gap / (max_dy - tolerance),
        )) + 2
        for attempt in range(max_drags + 1):
            x, y = point
            # A camera stop is a shared viewport, not an exact tap coordinate.
            # The parcel centre can differ from the gather icon by ~12 pixels.
            # Do not turn this into a tiny drag that MuMu treats as a tap.
            visible = left <= x <= right and top <= y <= bottom
            planned = aim is not None and allow_long_drag and max(abs(aim[0] - x), abs(aim[1] - y)) > 24
            if not planned and visible:
                return point, frame
            if attempt == max_drags:
                break
            long_drag = allow_long_drag and max(left - x, x - right) > short_dx * .75
            max_dx = self.LONG_DRAG_X if long_drag else short_dx
            dx = round(max(-max_dx, min(max_dx, center_x - x))) if not left <= x <= right else 0
            dy = round(max(-max_dy, min(max_dy, center_y - y))) if not top <= y <= bottom else 0
            if planned:
                # Aim for a shared viewport, even when this tile alone is visible.
                dx = round(max(-self.LONG_DRAG_X, min(self.LONG_DRAG_X, (aim[0] - x) / PAN_RATIO)))
                dy = round(max(-max_dy, min(max_dy, (aim[1] - y) / PAN_RATIO)))
                long_drag = abs(dx) > short_dx
            if long_drag:
                corridor_x = 790 if dx < 0 else 520
            else:
                corridor_x = 820 if dx < 0 else 490
            start = (corridor_x - dx // 2, 350 - dy // 2)
            end = (start[0] + dx, start[1] + dy)
            self.jiangnan_drag(start, end, name='NINGBO_BAMBOO_MAP_DRAG',
                               swipe_duration=.42, hold_duration=.3)
            self.device.sleep(.35)
            expected = (round(dx * PAN_RATIO), round(dy * PAN_RATIO)) if long_drag or planned else (dx, dy)
            settled = self._settled_route_pan(frame, expected, tolerance=tolerance)
            if settled is None and not long_drag:
                # Collection effects and returning residents can hide the
                # first terrain samples. Recheck from the same pre-drag frame.
                self.device.sleep(.4)
                settled = self._settled_route_pan(frame, expected, tolerance=tolerance, check_final_page=True)
            if settled is None or settled == (0, 0):
                if not long_drag:
                    break
                # Retry a short drag only after proving where the camera is.
                allow_long_drag = False
                settled = self._settled_route_pan(frame, (0, 0), tolerance=22)
                if settled is None:
                    settled = self._settled_route_pan(frame, expected, tolerance=tolerance)
                if settled is None:
                    break
                logger.info('宁波竹林长拖后重新确认地图，后续改用短拖')
            logger.info(f'宁波竹林地图拖动：请求 {(dx, dy)}，实测 {settled}')
            # A full pass can require 13 pans without starting a job. Retire
            # only verified forward motion, never an unconfirmed gesture.
            if (max(map(abs, settled)) >= 24 and dx * settled[0] + dy * settled[1] > 0
                    and hasattr(self.device, 'click_record_remove')):
                self.device.click_record_remove('NINGBO_BAMBOO_MAP_DRAG')
            point = self._apply_map_shift(point, settled)
            frame = self.device.image.copy()
        logger.warning('宁波竹林地图拖动后未确认目标位置')
        self.save_abnormal_screenshot('ningbo_bamboo_pan_unconfirmed')
        return None, None

    def _tile_target(self, plot, point, frame, plots, *, searched=None):
        if searched is not None:
            center = point
        else:
            match = find_foundation_icon_near(frame, point, self.facility)
            center = match[:2] if match else find_exposed_bamboo_icon(frame, point) or point
        fields = []
        for other in plots:
            dx, dy = screen_delta(plot, other)
            if abs(dx) <= 135 and 0 <= dy <= 280:
                fields.append((center[0] + dx, center[1] + dy))
        name = searched.name if searched is not None else f'NINGBO_BAMBOO_P{plot["id"]:02d}'
        return plot_button(frame, name, center, (2, 2), fields, self.CLICKABLE_MAP), center

    def _find_centered_production(self):
        """The first bamboo plot defines the projection, never use a tap as its centre."""
        from module.jiangnan.recognition.foundation_locator import locate_foundation
        arrow = self.find_building_search_arrow(report_missing=False)
        if arrow is None:
            return None
        parcel = locate_foundation(self.device.image, arrow, anchor_only=True)
        if parcel is None or abs(parcel.center[1] - ANCHOR[1]) > 26:
            return None
        if any(abs(abs(p[0]-q[0])-162) > 6 for p, q in zip(parcel.polygon, parcel.polygon[1:])):
            return None
        x, y = parcel.center
        return Button(area=(), color=(), button=(x-3, y-3, x+3, y+3),
                      name='NINGBO_BAMBOO_SEARCH_ANCHOR')

    def _recover_search_anchor(self, marker, plots):
        """Require the selector and two agreeing neighbors before using a hidden anchor."""
        if len(self._find_navigation_buttons()) != 2:
            return None
        estimates = []
        for plot in plots:
            if plot == marker or plot['type'] != 'plot':
                continue
            dx, dy = map(round, screen_delta(marker, plot))
            x, y = ANCHOR[0] + dx, ANCHOR[1] + dy
            if not (160 <= x <= 950 and 150 <= y <= 560):
                continue
            match = find_foundation_icon_near(self.device.image, (x, y), self.facility, radius=12)
            if match is None:
                continue
            cx, cy = match[0] - dx, match[1] - dy
            if any(abs(cx - u) <= 3 and abs(cy - v) <= 3 for u, v in estimates):
                logger.info(f'宁波竹林通过相邻地基确认搜索起点 ({cx}, {cy})')
                return Button(area=(), color=(), button=(cx - 4, cy - 4, cx + 4, cy + 4),
                              name='NINGBO_BAMBOO_SEARCH_ANCHOR')
            estimates.append((cx, cy))
        return None

    def _route_target(self, plot, point, map_frame, plots):
        target, center = self._tile_target(plot, point, map_frame, plots)
        if target is None:
            # Banners and worker portraits may leave only the outer
            # half of an edge parcel clear. Move that half into view
            # once, then refit on the measured frame before tapping.
            left, _, right, _ = self.CLICKABLE_MAP
            x, y = center
            if min(x - left, right - x) < 85 and self.is_unobstructed_main():
                aim = (left + 110 if x < left + 85 else right - 110, y)
                logger.info(f'宁波竹林 P{plot["id"]:02d} 边缘遮挡，横移后重查落点')
                point, map_frame = self._pan_to_tile(center, map_frame, aim)
                if point is None:
                    return None, None, None
                target, center = self._tile_target(plot, point, map_frame, plots)
        return target, center, map_frame

    def _read_bamboo_finish(self, estimate):
        """Require two consistent end times from the bamboo speed panel."""
        previous = None
        waiting = 0
        readings = 0
        title_misses = 0
        delay = 0
        while readings < 4:
            if delay:
                self.device.sleep(delay)
                self.device.screenshot()
            delay = .55
            captured_at = datetime.now()
            image = self.device.image
            title = re.sub(r'\s+', '', self._ocr_text(self.speed_title_ocr, image))
            if title != '竹林加速':
                if title.endswith(('升级', '加速')):
                    return None
                title_misses += 1
                # Resident dialogue temporarily covers the header. Do not
                # read the timer or touch the panel until its title returns.
                if title_misses == 1:
                    logger.info('宁波竹林标题暂不可见，等待上方提示消失')
                if title_misses < 13:
                    continue
                return None
            title_misses = 0
            text = re.sub(r'\s+', '', self._ocr_text(self.working_time_ocr, image))
            # While residents are approaching the plot the panel stays at
            # "15分钟". The actual countdown has not started yet.
            if text == '15分钟' and previous is None:
                if waiting >= 60:
                    logger.warning('宁波竹林等待两分钟仍未开始倒计时')
                    return None
                if not waiting:
                    logger.info('宁波竹林显示整15分钟，等待实际倒计时开始')
                waiting += 1
                delay = 2
                if waiting % 15 == 0:
                    self.device.stuck_record_clear()
                continue
            readings += 1
            if not re.fullmatch(r'(?:\d{1,2}分(?:钟)?)?[0-5]?\d秒', text):
                continue
            remaining = self.parse_duration(text)
            if not remaining or remaining > timedelta(minutes=20):
                continue
            end = captured_at + remaining
            # A missing leading digit must not turn 15 minutes into 5.
            if end < estimate - timedelta(minutes=1):
                continue
            if previous and abs(end - previous) <= timedelta(seconds=2):
                # Round up and allow the completion animation to settle.
                return max(previous, end).replace(microsecond=0) + timedelta(seconds=4)
            previous = end
        return None

    def _last_bamboo_finish(self, plot, plots, reference, center, frame, estimate):
        """Project the last successful start from the final verified viewport."""
        if frame is None or not self.is_unobstructed_main():
            return None
        dx, dy = screen_delta(reference, plot)
        point, frame = self._pan_to_tile((center[0] + dx, center[1] + dy), frame)
        if point is None:
            return None
        target, _, _ = self._route_target(plot, point, frame, plots)
        if target is None:
            return None
        state, _ = self._open_current_production(target=target, verify_started=True)
        try:
            if state == 'working':
                observed = self._read_bamboo_finish(estimate)
                if observed is None:
                    self.save_abnormal_screenshot('ningbo_bamboo_timer_unconfirmed')
                return observed
            return None
        finally:
            if state in ('working', 'idle', 'upgrading'):
                self._close_panel()
            else:
                self.ui_goto_main(max_back=2)

    def _run_route(self, layout):
        self._route_blocked_completions = []
        plots = {plot['id']: plot for plot in layout['plots']}
        route = layout['route']
        stops = dict(bamboo_stops(plots.values(), layout['marker']))
        if list(stops) != route:
            stops = {}
        self.device.screenshot()
        reference_plot = plots[layout['marker']]
        first_target = self._find_centered_production()
        if first_target is None:
            first_target = self._recover_search_anchor(reference_plot, plots.values())
        if first_target is None:
            return None
        reference_center = self._button_center(first_target)
        map_frame = self.device.image.copy()
        self._bamboo_search_selector = True
        first_tap = None
        if route[0] == reference_plot['id'] and reference_center[1] >= self.MIN_HARVEST_Y:
            first_tap, _ = self._tile_target(
                reference_plot, reference_center, map_frame, plots.values(), searched=first_target,
            )
        if first_tap is None:
            # A blocked marker still gives us a reference for the rest of the route.
            # Close the selector without opening its tile, then verify the camera.
            if len(self._find_navigation_buttons()) == 2:
                self.device.press_back()
                self.device.sleep(.4)
            shift = None
            if self.ui_goto_main(max_back=2):
                shift = measure_pan(map_frame, self.device.image)
            if shift is None:
                logger.warning('宁波竹林关闭搜索定位后未能确认地图位置')
                self.save_abnormal_screenshot('ningbo_bamboo_position_lost')
                return None
            reference_center = reference_center[0] + shift[0], reference_center[1] + shift[1]
            map_frame = self.device.image.copy()
            self._bamboo_search_selector = False
        last_finish = None
        last_started = None
        no_workers = False
        started = 0
        visited = 0
        for index, plot_id in enumerate(route):
            plot = plots[plot_id]
            dx, dy = screen_delta(reference_plot, plot)
            point = reference_center[0] + dx, reference_center[1] + dy
            if index == 0 and first_tap is not None:
                target, center = first_tap, point
            else:
                point, map_frame = self._pan_to_tile(point, map_frame, stops.get(plot_id))
                if point is None:
                    break
                target, center, map_frame = self._route_target(plot, point, map_frame, plots.values())
                if map_frame is None:
                    break
            if target is None:
                logger.warning(f'宁波竹林 P{plot_id:02d} 地块内没有安全点击点，跳过')
                self.save_abnormal_screenshot('ningbo_bamboo_icon_occluded', interval=8)
                reference_plot, reference_center = plot, center
                continue

            reference_plot, reference_center = plot, center
            visited += 1
            logger.info(f'宁波竹林沿路线处理 P{plot_id:02d}（{index + 1}/{len(route)}）')
            self._bamboo_harvest_attempted = False
            state, finish = self._produce_at_bamboo(
                target=target, before=map_frame, tile=(plot, center, plots.values()),
            )
            logger.info(f'宁波竹林 P{plot_id:02d} 状态：{state}')
            no_workers = state == 'no_workers'
            if state == 'started' and finish is not None:
                last_started = plot
                last_finish = finish
                started += 1
                # The same recipe and direct-start buttons recur for each tile.
                # A confirmed start closes this tile's click history.
                self.device.click_record_clear()
            if not self.ui_goto_main(max_back=2):
                logger.warning('宁波竹林返回城市未确认，本轮停止')
                map_frame = None
                break
            if (no_workers or index + 1 == len(route)) and last_started is None:
                break
            shift = (self._map_shift_after_harvest(map_frame, self.device.image)
                     if self._bamboo_harvest_attempted else measure_pan(map_frame, self.device.image))
            if shift is None:
                logger.warning(f'宁波竹林 P{plot_id:02d} 操作后无法确认地图位置，本轮停止')
                self.save_abnormal_screenshot('ningbo_bamboo_position_lost')
                map_frame = None
                break
            if state in ('overflow', 'harvest_failed'):
                logger.warning(f'宁波竹林跳过 P{plot_id:02d}（{state}），继续生产路线')
            reference_center = self._apply_map_shift(reference_center, shift)
            map_frame = self.device.image.copy()
            if no_workers:
                break

        logger.info(f'宁波竹林本轮打开 {visited}/{len(route)} 块，成功开工 {started} 块')
        if last_started is not None:
            label = f'宁波竹林最后开工 P{last_started["id"]:02d}'
            observed = self._last_bamboo_finish(
                last_started, plots.values(), reference_plot, reference_center, map_frame, last_finish,
            )
            if observed is None:
                last_finish = max(last_finish + timedelta(minutes=5), datetime.now() + timedelta(seconds=30))
                logger.warning(f'{label} 未确认倒计时，保守安排至 {last_finish}')
            else:
                logger.info(f'{label} 按实测倒计时安排下轮 {observed}，原估计 {last_finish}')
                last_finish = observed
            activity = getattr(getattr(self, 'config', None), '_jiangnan_activity', None)
            if no_workers and activity is not None:
                activity.ningbo_workers_until = last_finish
                logger.info(f'宁波竹林已用尽居民，普通生产等待至 {last_finish} 后按库存重新分档')
        return last_finish
