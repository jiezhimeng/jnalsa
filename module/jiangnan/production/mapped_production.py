"""Shared execution for dedicated production routes on an editable city map."""
import math
from datetime import datetime, timedelta

from module.jiangnan.production.map_motion import measure_pan
from module.jiangnan.production.production import JiangnanProduction
from module.logger import logger


class MappedProduction(JiangnanProduction):
    READ_WORKING_DURATION = False
    POLL_FORCE_HARVEST_EARLY = True
    REOPEN_FORCE_ACTION_AFTER_PAN = True
    RECIPE_DURATION = timedelta(minutes=15)

    def _use_special_task(self, city):
        return False

    def _fixed_recipe_finish(self):
        """Round up to the next scheduler second, never to an early finish."""
        if self.last_direct_start_at is None:
            return None
        return datetime.fromtimestamp(math.ceil(self.last_direct_start_at)) + self.RECIPE_DURATION

    def _before_route_harvest(self):
        self._harvest_complete_reference = None

    def _harvest_route_screen(self, target=None, **harvest_options):
        """Explicit collection can scan the viewport. Production supplies a tap target."""
        self.device.screenshot()
        blocked_centers = getattr(self, '_route_blocked_completions', None)
        exclusions = {'excluded_centers': blocked_centers} if blocked_centers else {}
        if target is not None:
            exclusions['target'] = target
        if (not self.handle_city_map_overlays()
                and self.find_complete(**exclusions) is None
                and (target is not None or self.find_top_edge_complete(**exclusions) is None)):
            return None
        self._before_route_harvest()
        return self.harvest_all_visible(
            force=True, limit=64, allow_reposition=False, include_top_edge=target is None, skip_blocked=True,
            **({'blocking_target': target} if target is not None else {}),
            **({'blocked_centers': blocked_centers} if blocked_centers is not None else {}),
            **harvest_options,
        )

    def _clear_route_harvest_blocks(self):
        blocked = getattr(self, '_route_blocked_completions', None)
        if blocked:
            blocked.clear()

    def _apply_map_shift(self, point, shift):
        blocked = getattr(self, '_route_blocked_completions', None)
        dx, dy = shift
        if blocked:
            if max(abs(dx), abs(dy)) > 8:
                # A different viewport may expose an action that was covered.
                blocked.clear()
            else:
                blocked[:] = [(round(x + dx), round(y + dy)) for x, y in blocked]
        return point[0] + dx, point[1] + dy

    def _settled_route_pan(self, before, expected, *, tolerance, check_final_page=False):
        self.device.screenshot()
        if not self.is_unobstructed_main():
            return None
        first = measure_pan(before, self.device.image, expected, tolerance=tolerance)
        self.device.sleep(.2)
        self.device.screenshot()
        settled = measure_pan(before, self.device.image, expected, tolerance=tolerance)
        if first is None or settled is None or (check_final_page and not self.is_unobstructed_main()):
            return None
        if max(abs(value - stable) for value, stable in zip(first, settled)) > 4:
            return None
        return settled

    def run(self):
        logger.hr(self.ROUTE_TITLE, level=1)
        next_run = None
        try:
            route_args = self._load_route()
        except (OSError, ValueError, KeyError) as exc:
            logger.warning(f'{self.ROUTE_NAME}无法加载地图路线或素材：{exc}')
        else:
            if not (self.ensure_ready() and self.switch_city(self.CITY)):
                logger.warning(f'{self.ROUTE_NAME}任务未能进入{self.CITY}')
            elif self._locate_route():
                next_run = self._run_route(*route_args)
            else:
                self.ui_goto_main(max_back=2)
        if next_run is None:
            self.config.task_delay(success=False, task=self.TASK)
        else:
            self.config.task_delay(target=next_run, task=self.TASK)
        return True
