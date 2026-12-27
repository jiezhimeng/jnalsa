import re
from datetime import timedelta

from module.jiangnan.recognition.foundation_icons import find_foundation_icon_near
from module.jiangnan.production.mapped_production import MappedProduction
from module.jiangnan.recognition.foundation_trial import plot_button, tap_plot
from module.jiangnan.production.camera_stops import MARGIN, PAN_RATIO
from module.jiangnan.production.mapped_route import MAX_HORIZONTAL_DRAG, SONGJIANG_CAMERA
from module.jiangnan.production.map_motion import measure_pan
from module.jiangnan.production.songjiang_crab_layout import SEARCH_ANCHOR, crab_stops, load_production_route
from module.jiangnan.production.songjiang_crab_map import (
    align_origin, confirm_search_anchor, drag_start_point, field_offset,
    in_flag_corridor, is_small_crop_panel, level_one_card, level_one_panel, load_templates,
    point_button, project_fields,
)
from module.logger import logger


class JiangnanSongjiangCrabField(MappedProduction):
    TASK = 'JiangnanSongjiangCrabField'
    CITY = '松江府'
    FACILITY = '改良农田'
    ROUTE_TITLE = 'JIANGNAN SONGJIANG CRAB FIELD'
    ROUTE_NAME = '松江蟹田'
    REUSE_SHORTAGE_HEADER_ON_MAP = True
    RECOVER_PRODUCTION_PANEL_DURING_HARVEST = True

    def __init__(self, config, device=None):
        super().__init__(config, device=device, facility=self.FACILITY, task_name=self.TASK)

    crop = 'vegetables'
    LAST_CROP = TASK + '.Storage.Storage.LastCrop'

    @staticmethod
    def _choose_crop(mode, last):
        if mode == 'alternate':
            return 'cotton' if last == 'vegetables' else 'vegetables'
        return 'cotton' if mode == 'cotton' else 'vegetables'

    def _load_route(self):
        from module.jiangnan.logistics.inventory_state import JiangnanInventoryState

        # Freeze the choice for all fields, including any immediate retries.
        settings = self.config.data[self.TASK]
        mode = settings.get('CrabFieldProduction', {}).get('Mode')
        last = settings.get('Storage', {}).get('Storage', {}).get('LastCrop')
        self.crop = self._choose_crop(mode, last)
        cotton = self.crop == 'cotton'
        self.RECIPE_DURATION = timedelta(minutes=30 if cotton else 15)
        if cotton:
            self.inventory = JiangnanInventoryState(self.config)
        logger.attr('SongjiangCrabCrop', '少量黑核棉' if cotton else '少量水稻')

        route_args = load_production_route()
        load_templates()
        return route_args

    def _locate_route(self):
        return self.search_building(
            self.FACILITY, exact=True, handle_interference=False,
            result_validator=lambda text: bool(re.fullmatch(r'改良农田\d*', text)),
            result_card_selector=level_one_card,
        )

    def _click_searched_building(self, target, navigation_buttons=()):
        if isinstance(getattr(target, 'plot_context', None), tuple):
            tap_plot(self, target, len(self._find_navigation_buttons()) == 2)
        elif len(self._find_navigation_buttons()) == 2:
            self.device.multi_click(target, n=2, interval=.12)
        else:
            self.device.click(target)

    def _pan_to_field(self, origin, frame, offsets, plot_id, aim=None):
        # The first production tile is at the far end of the island from P27.
        max_drags = 14
        long_drag = True
        drag_name = 'SONGJIANG_CRAB_FIELD_DRAG'
        left, top, right, bottom = SONGJIANG_CAMERA.window
        target_x, target_y = SONGJIANG_CAMERA.center
        short_dx, max_dy = SONGJIANG_CAMERA.short_x, SONGJIANG_CAMERA.max_y

        def viewport_gap(x, y):
            if aim is not None:
                return max(abs(aim[0] - x), abs(aim[1] - y))
            return max(left - x, x - right, 0) + max(top - y, y - bottom, 0)

        for attempt in range(max_drags + 1):
            fields = project_fields(origin, offsets)
            center_x, center_y = fields[plot_id]
            fits_x = left <= center_x <= right
            fits_y = top <= center_y <= bottom
            # A tiny correction inside the safety margin can register as a tap.
            if fits_x and fits_y and (aim is None or viewport_gap(center_x, center_y) <= MARGIN):
                return origin, frame, True
            if attempt == max_drags:
                break
            if aim is not None:
                # Land at a shared viewport so later fields need no extra drag.
                move_x = round((aim[0] - center_x) / PAN_RATIO)
                move_y = round((aim[1] - center_y) / PAN_RATIO)
            else:
                move_x = 0 if fits_x else round(target_x - center_x)
                move_y = 0 if fits_y else round(target_y - center_y)
            dy = max(-max_dy, min(max_dy, move_y))
            drag = None
            limits = (MAX_HORIZONTAL_DRAG, short_dx) if long_drag and abs(move_x) > short_dx else (short_dx,)
            for max_x in limits:
                dx = max(-max_x, min(max_x, move_x))
                drag = drag_start_point(frame, dx, dy, fields.values())
                if drag is not None:
                    break
            if drag is None:
                if fits_x and fits_y:
                    return origin, frame, True
                break
            self.jiangnan_drag(*drag, name=drag_name,
                               swipe_duration=.42, hold_duration=.25)
            self.device.sleep(.4)
            # MuMu moved the map about three quarters of the touch distance
            # throughout the logged route. Confirm both frames around that offset.
            expected = (round(dx * PAN_RATIO), round(dy * PAN_RATIO))
            settled = self._settled_route_pan(frame, expected, tolerance=78, check_final_page=True)
            if settled is None or max(map(abs, settled)) <= 8:
                origin, frame = self._recover_map(
                    origin, frame, offsets, expected_shift=expected if settled is None else None,
                )
                # The drag can move the map and open a panel on release.
                # Recheck the measured location after closing that panel.
                if origin is not None:
                    next_x, next_y = project_fields(origin, offsets)[plot_id]
                    if viewport_gap(next_x, next_y) < viewport_gap(center_x, center_y):
                        self.device.click_record_remove(drag_name)
                        continue
            else:
                frame = self.device.image.copy()
                origin = self._apply_map_shift(origin, settled)
                origin = align_origin(frame, origin, offsets) or origin
                next_x, next_y = project_fields(origin, offsets)[plot_id]
                if viewport_gap(next_x, next_y) < viewport_gap(center_x, center_y):
                    self.device.click_record_remove(drag_name)
                    logger.info(f'松江蟹田地图拖动：请求 ({dx}, {dy})，实测 {settled}')
                    continue
                logger.warning(f'松江蟹田拖图后 P{plot_id:02d} 未接近点击区域，实测 {settled}')
            if origin is not None and aim is not None:
                # A recovered map can still serve this field without the planned pose.
                aim = None
                long_drag = False
                continue
            if origin is None or abs(dx) <= short_dx:
                break
            long_drag = False
        logger.warning(f'松江蟹田拖图后未确认 P{plot_id:02d} 的位置')
        self.save_abnormal_screenshot('songjiang_crab_field_pan_unconfirmed')
        return origin, frame, False

    def _field_target(self, frame, fields, plot_id):
        center = fields[plot_id]
        match = find_foundation_icon_near(frame, center, self.FACILITY, radius=16)
        if match is not None:
            center = match[:2]
        else:
            logger.info(
                f'松江蟹田 P{plot_id:02d} 地基图标被遮挡，改用田内安全点击点'
            )
        size = getattr(self, '_route_plot_sizes', {}).get(plot_id, (2, 2))
        return plot_button(frame, f'SONGJIANG_CRAB_FIELD_P{plot_id:02d}', center, size,
                           fields.values(), (260, 180, 950, 540))

    def _produce_crop(self, target, refresh_target=None):
        state, _ = self._open_current_production(target=target)
        if state == 'overflow':
            # Bonus drops are the goal of this route. Discard excess output
            # even when the completion marker does not cover the next plot.
            logger.info('松江蟹田生产前仓满，强制收获并丢弃溢出后继续')
            blocked = getattr(self, '_route_blocked_completions', None)
            before = self.device.image.copy() if blocked else None
            if not self.resolve_warehouse_full(
                force=True, force_button=self._last_production_force_button,
            ):
                return 'overflow', None
            if before is not None:
                # Keep failed markers out of the immediate rescan when the
                # force-harvest action left the camera in the same place.
                shift = measure_pan(before, self.device.image)
                if shift != (0, 0):
                    self._clear_route_harvest_blocks()
            if self._harvest_route_screen(target) is False:
                logger.warning('松江蟹田跳过未完成的画面收获，重新定位当前田')
            if refresh_target is not None:
                target, failure = refresh_target()
                if failure:
                    return failure, None
            state, _ = self._open_current_production(target=target)
        if state != 'idle':
            return state or 'unknown', None
        # A resident notification covers both recipe titles but leaves the
        # level label visible. Wait without tapping through the notification.
        for attempt in range(11):
            if is_small_crop_panel(self.device.image, self.crop):
                break
            if attempt == 10 or not level_one_panel(self.device.image):
                self.save_abnormal_screenshot('songjiang_crab_field_recipe_mismatch')
                return 'wrong_recipe_or_level', None
            if not attempt:
                logger.info('松江蟹田一级配方未确认，等待顶部提示消失后复查')
            self.device.sleep(.5)
            self.device.screenshot()
        if attempt and self._panel_state()[0] != 'idle':
            self.save_abnormal_screenshot('songjiang_crab_field_recipe_mismatch')
            return 'wrong_recipe_or_level', None

        cotton = self.crop == 'cotton'
        costs = {'菜肴': 25} if cotton else {}
        point, name = ((907, 82), 'SONGJIANG_SMALL_COTTON') if cotton else ((509, 82), 'SONGJIANG_SMALL_RICE')
        self.device.click(point_button(point, name, radius=10))
        if not self._direct_start(city=self.CITY, expected_resources=costs or None):
            if self.last_no_workers:
                return 'no_workers', None
            if self.last_insufficient_inventory:
                if cotton and '菜肴' in self.last_insufficient_inventory:
                    self.inventory.reconcile_live_inventory(
                        self.CITY, self.last_insufficient_inventory, reason='松江蟹田种植黑核棉缺料',
                    )
                return 'resource_shortage', None
            return 'start_failed', None
        finish = self._fixed_recipe_finish()
        if finish is None:
            return 'start_unconfirmed', None
        if cotton:
            self.inventory.consume_inventory(self.CITY, costs, confirmed=True)
        return 'started', finish

    def _uncover_field_harvest(self, origin, frame, offsets, plot_id):
        fields = project_fields(origin, offsets)
        x, _ = fields[plot_id]
        dx = 145 if x < 570 else -145
        return self._pan_harvest_view(origin, frame, offsets, dx, -105)

    def _pan_harvest_view(self, origin, frame, offsets, dx, dy):
        drag = drag_start_point(frame, dx, dy, project_fields(origin, offsets).values())
        if drag is None:
            return origin, frame, False
        self.jiangnan_drag(*drag, name='SONGJIANG_CRAB_UNCOVER_HARVEST',
                           swipe_duration=.42, hold_duration=.25)
        self.device.sleep(.4)
        settled = self._settled_route_pan(frame, (dx, dy), tolerance=65, check_final_page=True)
        if settled is None:
            origin, frame = self._recover_map(origin, frame, offsets, expected_shift=(dx, dy))
            return origin, frame, False
        if max(map(abs, settled)) <= 8:
            origin, frame = self._recover_map(origin, frame, offsets)
            return origin, frame, False
        frame = self.device.image.copy()
        origin = self._apply_map_shift(origin, settled)
        return align_origin(frame, origin, offsets) or origin, frame, True

    def _retry_obstructed_harvest(self, origin, frame, offsets, points):
        # Only reuse a point if route recovery kept it in the same viewport.
        blocked = self._route_blocked_completions
        candidates = ((x, y) for x, y in blocked
                      if any(max(abs(x - px), abs(y - py)) <= 8 for px, py in points))
        point = max(candidates, key=lambda point: max(abs(point[0] - 570), point[1] - 370),
                    default=None)
        if point is None:
            return origin, frame
        x, y = point
        dx = max(-220, min(220, 570 - x))
        dy = max(-230, min(0, 370 - y))
        if max(abs(dx), abs(dy)) < 45:
            return origin, frame
        previous = origin
        origin, frame, moved = self._pan_harvest_view(origin, frame, offsets, dx, dy)
        if moved:
            logger.info(f'松江蟹田移开遮挡后复查完成牌：{point}')
            shifted = (x + origin[0] - previous[0], y + origin[1] - previous[1])
            if self._harvest_route_screen(point_button(shifted, 'OBSTRUCTED_FIELD')) is False:
                logger.warning('松江蟹田复查后仍有收获待处理，重新定位当前田')
            origin, frame = self._recover_map(origin, frame, offsets)
        return origin, frame

    def _run_route(self, plots, route):
        self._route_plot_sizes = {key: plot[2:4] for key, plot in plots.items()}
        self._route_blocked_completions = []
        self.device.screenshot()
        frame = self.device.image.copy()
        offsets = {plot_id: field_offset(plots[SEARCH_ANCHOR[0]], plot) for plot_id, plot in plots.items()}
        stops = dict(crab_stops(offsets))
        if list(stops) != list(reversed(route)):
            stops = {}
        arrow = self.find_building_search_arrow()
        origin = confirm_search_anchor(frame, arrow, offsets)
        if origin is None:
            logger.warning('松江蟹田搜索起点与 28 块地图未能对齐')
            self.save_abnormal_screenshot('songjiang_crab_field_anchor_unconfirmed')
            return None
        if len(self._find_navigation_buttons()) == 2:
            self.device.press_back()
            self.device.sleep(.4)
            origin, frame = self._recover_map(origin, frame, offsets)
            if origin is None:
                return None

        # Start at the search anchor, clear lower banners before they can
        # cover higher fields, then submit recipes on the return trip.
        for index, plot_id in enumerate(reversed(route), 1):
            origin, frame, reached = self._pan_to_field(origin, frame, offsets, plot_id, stops.get(plot_id))
            if origin is None:
                return None
            if not reached:
                logger.warning(f'松江蟹田清理阶段无法定位 P{plot_id:02d}')
                continue
            x, y = project_fields(origin, offsets)[plot_id]
            banner = point_button((x, y - 130), f'CRAB_COMPLETION_{plot_id}')
            obstructed = []
            harvest = self._harvest_route_screen(banner, obstructed_centers=obstructed)
            logger.info(f'松江蟹田清理 P{plot_id:02d}（{index}/{len(route)}）：{harvest}')
            if harvest is None:
                continue
            origin, frame = self._recover_map(origin, frame, offsets)
            if origin is not None and obstructed:
                origin, frame = self._retry_obstructed_harvest(origin, frame, offsets, obstructed)
            if origin is None:
                return None
            self.device.click_record_clear()

        last_finish = None
        visited = started = 0
        missed_fields = 0
        for index, plot_id in enumerate(route, 1):
            origin, frame, reached = self._pan_to_field(origin, frame, offsets, plot_id, stops.get(plot_id))
            if origin is None:
                break
            if not reached:
                missed_fields += 1
                if missed_fields >= 2:
                    logger.warning(f'松江蟹田连续两块未能定位（至 P{plot_id:02d}），结束本轮路线')
                    break
                logger.warning(f'松江蟹田跳过未能定位的 P{plot_id:02d}，继续生产路线')
                continue
            missed_fields = 0
            fields = project_fields(origin, offsets)
            target = self._field_target(frame, fields, plot_id)
            if target is None:
                logger.warning(f'松江蟹田 P{plot_id:02d} 没有确认可安全点击的田内位置，跳过')
                self.save_abnormal_screenshot('songjiang_crab_field_target_covered', interval=8)
                continue
            visited += 1

            def refresh_target():
                nonlocal origin, frame
                origin, frame = self._recover_map(origin, frame, offsets)
                if origin is None:
                    return None, 'position_lost'
                refreshed = self._field_target(frame, project_fields(origin, offsets), plot_id)
                return refreshed, None if refreshed else 'target_covered'

            state, finish = self._produce_crop(target, refresh_target=refresh_target)
            if state == 'overflow' and getattr(self, 'last_harvest_blocked_reason', None) in (
                'warehouse_full_action_covered', 'warehouse_full_action_expired',
                'warehouse_full_action_unconfirmed',
            ):
                origin, frame = self._recover_map(origin, frame, offsets)
                if origin is not None:
                    origin, frame, shifted = self._uncover_field_harvest(origin, frame, offsets, plot_id)
                    if shifted:
                        target = self._field_target(frame, project_fields(origin, offsets), plot_id)
                        if target is not None:
                            logger.info(f'松江蟹田 P{plot_id:02d} 移开遮挡后复查仓满收获')
                            state, finish = self._produce_crop(target, refresh_target=refresh_target)
                if origin is None:
                    state = 'position_lost'
            logger.info(f'松江蟹田 P{plot_id:02d}（{index}/{len(route)}）：{state}')
            if finish is not None:
                last_finish = finish
                started += 1
            if state in ('no_workers', 'resource_shortage', 'position_lost') or index == len(route):
                self.ui_goto_main(max_back=2)
                break
            if state in ('overflow', 'wrong_recipe_or_level',
                         'target_covered', 'start_failed', 'unknown'):
                logger.warning(f'松江蟹田跳过 P{plot_id:02d}（{state}），继续生产路线')
            origin, frame = self._recover_map(origin, frame, offsets)
            if origin is None:
                break
            self.device.click_record_clear()
        # task_delay commits the crop together with the next scheduled time.
        if last_finish is not None:
            self.config.modified[self.LAST_CROP] = self.crop
        activity = getattr(getattr(self, 'config', None), '_jiangnan_activity', None)
        if last_finish is not None and activity is not None:
            activity.songjiang_workers_until = last_finish
            logger.info(f'松江蟹田已开工，普通生产等待至 {last_finish} 后重新分档')
        logger.info(f'松江蟹田本轮访问 {visited}/{len(route)} 块，确认开工 {started} 块')
        return last_finish

    def _recover_map(self, origin, before, offsets, *, expected_shift=None):
        if self.ui_goto_main(max_back=2):
            # The navigation bars behind a late harvest prompt can still match main.
            if self.is_discard_prompt():
                logger.info('松江蟹田重新定位前处理延迟出现的仓满确认框')
                # A late dialog alone cannot prove which tap it belongs to.
                self.resolve_warehouse_full(force=False)
                self.device.screenshot()
                if self.is_discard_prompt():
                    logger.warning('松江蟹田仓满确认框处理未完成，停止本轮定位')
                    return None, None
            frame = self.device.image.copy()
            shift = measure_pan(before, frame)
            if shift is None and expected_shift is not None:
                shift = measure_pan(before, frame, expected=expected_shift, tolerance=78)
            if shift is None:
                shift = measure_pan(before, frame, expected=(0, -115), tolerance=125)
            if shift is not None:
                origin = self._apply_map_shift(origin, shift)
                return align_origin(frame, origin, offsets) or origin, frame
        logger.warning('松江蟹田操作后地图位置未确认')
        self.save_abnormal_screenshot('songjiang_crab_field_position_lost')
        return None, None
