import os
import re
import threading
import time
from datetime import datetime, timedelta
from functools import partial

import inflection
from cached_property import cached_property

from module.base.decorator import del_cached_property
from module.config.config import AzurLaneConfig, TaskEnd, name_to_function
from module.config.deep import deep_get, deep_set
from module.exception import *
from module.logger import logger
from module.notify import handle_notify
from module.jiangnan.support.auxiliary_schedule import (
    TASK as AUXILIARY_SCAN_TASK, manual_scan_time, next_scan,
)
from module.jiangnan.core.network_popup import NetworkPopupInterrupted
from module.base.task_status import running_task


class AzurLaneAutoScript:
    stop_event: threading.Event = None
    auxiliary_scan_requests = None

    def __init__(self, config_name='alas'):
        logger.hr('Start', level=0)
        self.config_name = config_name
        # Skip first restart
        self.is_first_task = True
        # Failure count of tasks
        # Key: str, task name, value: int, failure count
        self.failure_record = {}

    def __getattr__(self, command):
        if command.startswith('jiangnan_') and command.endswith(('_production', '_post_station')):
            from module.jiangnan.support.task_dispatch import grouped_task_runners

            runner = grouped_task_runners().get(command)
            if runner is not None:
                return partial(self._run_grouped_task, runner)
        raise AttributeError(command)

    def _run_grouped_task(self, runner):
        return runner(self.config, self.device)

    @cached_property
    def config(self):
        try:
            config = AzurLaneConfig(config_name=self.config_name)
            return config
        except RequestHumanTakeover:
            logger.critical('Request human takeover')
            exit(1)
        except Exception as e:
            logger.exception(e)
            exit(1)

    @cached_property
    def device(self):
        try:
            from module.jiangnan.core.device import JiangnanDevice
            from module.jiangnan.recognition.ppocr_v6 import PPOCR_V6_MEDIUM

            PPOCR_V6_MEDIUM.preload()
            device = JiangnanDevice(
                config=self.config
            )

            return device
        except RequestHumanTakeover:
            logger.critical('Request human takeover')
            exit(1)
        except Exception as e:
            logger.exception(e)
            exit(1)


    def run(self, command, skip_first_screenshot=False):
        from module.jiangnan.core.foundation_session import reset_foundation
        if (not command.startswith('jiangnan_') or command in ('jiangnan_logout', 'jiangnan_limited_signin')
                or not getattr(self.device, '_jiangnan_foundation_city', None)):
            reset_foundation(self.device)
        previous_network_watch = getattr(self.device, '_jiangnan_network_watch_enabled', False)
        previous_reward_observer = getattr(self.device, '_jiangnan_task_reward_observer', None)
        watch_rewards = command != 'jiangnan_task_reward' and (
            command.startswith('jiangnan_') or command in ('start', 'goto_main', 'restart'))
        if watch_rewards:
            from module.jiangnan.daily.task_reward_trigger import enabled, watcher
            from module.jiangnan.daily import limited_signin
            observers = []
            if enabled(self.config):
                observers.append(watcher(self.device, self.config).observe)
            if command != 'jiangnan_limited_signin' and limited_signin.enabled(self.config):
                observers.append(limited_signin.watcher(self.device, self.config).observe)

            def observe(image):
                for callback in observers:
                    callback(image)

            self.device._jiangnan_task_reward_observer = observe if observers else None
        self.device._jiangnan_network_watch_enabled = True
        try:
            try:
                if not skip_first_screenshot:
                    self.device.screenshot()
                result = getattr(self, command)()
            except NetworkPopupInterrupted:
                reset_foundation(self.device)
                from module.jiangnan.core.app import JiangnanApp

                logger.warning('Network popup interrupted task; recover before resuming scheduling')
                app = JiangnanApp(config=self.config, device=self.device)
                app.handle_network_timeout_popup()
                # The interrupted task remains due. Re-enter it from its
                # normal page checks instead of continuing stale coordinates.
                return True
            return result is not False
        except TaskEnd:
            return True
        except GameNotRunningError as e:
            logger.warning(e)
            self.config.task_call('Restart')
            return False
        except (GameStuckError, GameTooManyClickError) as e:
            logger.error(e)
            self.save_error_log()
            logger.warning(f'Game stuck, {self.device.package} will be restarted in 10 seconds')
            logger.warning('If you are playing by hand, please stop Alas')
            self.config.task_call('Restart')
            self.device.sleep(10)
            return False
        except GameBugError as e:
            logger.warning(e)
            self.save_error_log()
            logger.warning('An error has occurred in the Jiangnan game client')
            logger.warning(f'Restarting {self.device.package} to fix it')
            self.config.task_call('Restart')
            self.device.sleep(10)
            return False
        except GamePageUnknownError:
            logger.critical('Jiangnan page unknown; inspect the saved screenshot')
            self.save_error_log()
            handle_notify(
                self.config.Error_OnePushConfig,
                title=f"Jiangnan <{self.config_name}> crashed",
                content=f"<{self.config_name}> GamePageUnknownError",
            )
            raise RequestHumanTakeover('Jiangnan page unknown')
        except ScriptError as e:
            logger.exception(e)
            logger.critical('This is likely to be a mistake of developers, but sometimes just random issues')
            handle_notify(
                self.config.Error_OnePushConfig,
                title=f"Alas <{self.config_name}> crashed",
                content=f"<{self.config_name}> ScriptError",
            )
            exit(1)
        except RequestHumanTakeover:
            logger.critical('Request human takeover')
            handle_notify(
                self.config.Error_OnePushConfig,
                title=f"Alas <{self.config_name}> crashed",
                content=f"<{self.config_name}> RequestHumanTakeover",
            )
            exit(1)
        except Exception as e:
            logger.exception(e)
            self.save_error_log()
            handle_notify(
                self.config.Error_OnePushConfig,
                title=f"Alas <{self.config_name}> crashed",
                content=f"<{self.config_name}> Exception occured",
            )
            exit(1)
        finally:
            self.device._jiangnan_network_watch_enabled = previous_network_watch
            self.device._jiangnan_task_reward_observer = previous_reward_observer
            if watch_rewards:
                from module.jiangnan.daily.task_reward_trigger import flush_request
                flush_request(self.device, self.config)

    def save_error_log(self):
        """
        Save last 60 screenshots in ./log/error/<timestamp>
        Save logs to ./log/error/<timestamp>/log.txt
        """
        from module.base.utils import save_image
        from module.base.sensitive_info import (handle_sensitive_image,
                                                   handle_sensitive_logs)
        if self.config.Error_SaveError:
            if not os.path.exists('./log/error'):
                os.mkdir('./log/error')
            folder = f'./log/error/{int(time.time() * 1000)}'
            logger.warning(f'Saving error: {folder}')
            os.mkdir(folder)
            for data in self.device.screenshot_deque:
                image_time = datetime.strftime(data['time'], '%Y-%m-%d_%H-%M-%S-%f')
                image = handle_sensitive_image(data['image'])
                save_image(image, f'{folder}/{image_time}.png')
            with open(logger.log_file, 'r', encoding='utf-8') as f:
                lines = f.readlines()
                start = 0
                for index, line in enumerate(lines):
                    line = line.strip(' \r\t\n')
                    if re.match('^═{15,}$', line):
                        start = index
                lines = lines[start - 2:]
                lines = handle_sensitive_logs(lines)
            with open(f'{folder}/log.txt', 'w', encoding='utf-8') as f:
                f.writelines(lines)

    def restart(self):
        from module.jiangnan.core.app import JiangnanApp

        logger.hr(
            'JIANGNAN RESTART'
        )

        app = JiangnanApp(
            self.config,
            device=self.device
        )

        if app.restart_game_until_ready(reason='scheduler restart task', attempts=3):
            self.schedule_next_restart()

    def schedule_next_restart(self):
        from module.jiangnan.support.restart_schedule import next_restart

        # The page may have been edited while the game was loading.
        self.config.load()
        self.config.task_delay(target=next_restart(self.config.data['Restart']['RestartSettings']))

    def start(self):
        from module.jiangnan.core.app import JiangnanApp

        app = JiangnanApp(
            self.config,
            device=self.device
        )

        return app.ensure_ready()

    def goto_main(self):
        from module.jiangnan.core.app import JiangnanApp

        app = JiangnanApp(
            self.config,
            device=self.device
        )

        return app.ensure_ready()




































































    def wait_until(self, future):
        """
        Wait until a specific time.

        Args:
            future (datetime):

        Returns:
            bool: True if wait finished, False if config changed.
        """
        from module.jiangnan.core.foundation_session import reset_foundation
        reset_foundation(self.device)
        future = future + timedelta(seconds=1)
        self.config.start_watching()
        # This is an intentional scheduler wait, not an unfinished UI action.
        # Idle reward screenshots still pass through the normal watchdog.
        self.device.stuck_record_clear()
        while 1:
            if self.auxiliary_scan_requests:
                return False
            if datetime.now() > future:
                return True
            if self.stop_event is not None:
                if self.stop_event.is_set():
                    logger.info("Update event detected")
                    logger.info(f"[{self.config_name}] exited. Reason: Update")
                    exit(0)

            time.sleep(5)

            # Refresh only here, before idle observation; task screenshots
            # continue to use the unchanged device-level stuck detection.
            self.device.stuck_record_clear()

            if self.config.should_reload():
                return False
            if self.config.Optimization_WhenTaskQueueEmpty != 'close_game':
                from module.jiangnan.daily.task_reward_trigger import poll_task_rewards
                if poll_task_rewards(self.device, self.config):
                    return False

    def get_next_task(self):
        """
        Returns:
            str: Name of the next task.
        """
        while 1:
            if not hasattr(self, '_jiangnan_activity'):
                from module.jiangnan.production.external_activity import ExternalActivity
                self._jiangnan_activity = ExternalActivity(datetime.now().replace(microsecond=0))
            self.config._jiangnan_activity = self._jiangnan_activity
            self._jiangnan_activity.prepare(self.config)
            self.config._jiangnan_other_starts = getattr(self, '_jiangnan_other_starts', 0)
            task = (name_to_function(AUXILIARY_SCAN_TASK) if self.auxiliary_scan_requests
                    else self.config.get_next())
            if not self.config.pending_task or task.command == AUXILIARY_SCAN_TASK:
                self.config._jiangnan_visit_key = None
                self._jiangnan_activity.visit.key = None
            self._jiangnan_activity.wake.discard(task.command)
            self.config.task = task
            self.config.bind(task)

            # Process a visual event between tasks without changing daily NextRun.
            from module.jiangnan.daily import limited_signin
            if limited_signin.enabled(self.config) and 'device' in self.__dict__:
                watch = limited_signin.watcher(self.device, self.config)
                if watch.pending and not self.auxiliary_scan_requests:
                    watch.pending = False
                    self.device.config = self.config
                    self.device.stuck_record_clear()
                    self.device.click_record_clear()
                    with running_task('JiangnanSignin'):
                        self.run('jiangnan_limited_signin', skip_first_screenshot=True)
                    continue

            from module.base.resource import release_resources
            if self.config.task.command != 'Alas':
                release_resources(next_task=task.command)

            if task.next_run > datetime.now():
                logger.info(f'Wait until {task.next_run} for task `{task.command}`')
                self.is_first_task = False
                method = self.config.Optimization_WhenTaskQueueEmpty
                if method == 'close_game':
                    logger.info('Close game during wait')
                    self.device.app_stop()
                    release_resources()
                    self.device.release_during_wait()
                    if not self.wait_until(task.next_run):
                        del_cached_property(self, 'config')
                        continue
                    if task.command != 'Restart':
                        self.config.task_call('Restart')
                        del_cached_property(self, 'config')
                        continue
                elif method == 'goto_main':
                    logger.info('Goto main page during wait')
                    self.run('goto_main')
                    release_resources()
                    self.device.release_during_wait()
                    if not self.wait_until(task.next_run):
                        del_cached_property(self, 'config')
                        continue
                elif method == 'stay_there':
                    logger.info('Stay there during wait')
                    release_resources()
                    self.device.release_during_wait()
                    if not self.wait_until(task.next_run):
                        del_cached_property(self, 'config')
                        continue
                else:
                    logger.warning(f'Invalid Optimization_WhenTaskQueueEmpty: {method}, fallback to stay_there')
                    release_resources()
                    self.device.release_during_wait()
                    if not self.wait_until(task.next_run):
                        del_cached_property(self, 'config')
                        continue
            break

        AzurLaneConfig.is_hoarding_task = False
        if not self.config.pending_task and task.command != AUXILIARY_SCAN_TASK:
            # Several tiers may have become due while waiting for the first clock.
            self.config.get_next_task()
            task = self._jiangnan_activity.visit.choose(
                self.config.pending_task or [task], self.config, datetime.now())
            self.config.task = task
            self.config.bind(task)
        return task.command

    def loop(self):
        logger.set_file_logger(self.config_name)
        logger.info(f'Start scheduler loop: {self.config_name}')

        while 1:
            # Check update event from GUI
            if self.stop_event is not None:
                if self.stop_event.is_set():
                    logger.info("Update event detected")
                    logger.info(f"Alas [{self.config_name}] exited.")
                    break
            # Get task
            task = self.get_next_task()
            from module.jiangnan.core.city_metadata import PRODUCTION_TASK_TO_CITY_KEY
            if task in PRODUCTION_TASK_TO_CITY_KEY:
                self._jiangnan_other_starts = 0
            elif task.startswith('Jiangnan'):
                self._jiangnan_other_starts = getattr(self, '_jiangnan_other_starts', 0) + 1
            # Init device and change server
            _ = self.device
            self.device.config = self.config
            # Skip first restart
            if self.is_first_task and task == 'Restart':
                logger.info('Skip task `Restart` at scheduler start')
                self.schedule_next_restart()
                del_cached_property(self, 'config')
                continue

            # Run
            with running_task(task):
                from module.base.task_status import report_visit
                report_visit(task, self.config)
                logger.info(f'Scheduler: Start task `{task}`')
                self.device.stuck_record_clear()
                self.device.click_record_clear()
                logger.hr(task, level=0)
                success = self.run(inflection.underscore(task))
                logger.info(f'Scheduler: End task `{task}`')
            self.is_first_task = False

            if not success:
                from module.jiangnan.core.foundation_session import reset_foundation
                reset_foundation(self.device)
            if not success and hasattr(self, '_jiangnan_activity'):
                self._jiangnan_activity.visit.key = None
            # Check failures
            failed = deep_get(self.failure_record, keys=task, default=0)
            failed = 0 if success else failed + 1
            deep_set(self.failure_record, keys=task, value=failed)
            if failed >= 3:
                logger.critical(f"Task `{task}` failed 3 or more times.")
                logger.critical("Possible reason #1: You haven't used it correctly. "
                                "Please read the help text of the options.")
                logger.critical("Possible reason #2: There is a problem with this task. "
                                "Please contact developers or try to fix it yourself.")
                logger.critical('Request human takeover')
                handle_notify(
                    self.config.Error_OnePushConfig,
                    title=f"Alas <{self.config_name}> crashed",
                    content=f"<{self.config_name}> RequestHumanTakeover\nTask `{task}` failed 3 or more times.",
                )
                exit(1)

            if success:
                del_cached_property(self, 'config')
                continue
            elif self.config.Error_HandleError:
                # self.config.task_delay(success=False)
                del_cached_property(self, 'config')
                continue
            else:
                break

    def jiangnan_auxiliary_scan(self):
        from module.jiangnan.support.auxiliary_recognition import scan_auxiliary_target

        requests = self.auxiliary_scan_requests
        requested = next(iter(requests.keys()), None) if requests else None
        self.config.load()
        if requested is not None:
            kind, target = requested
            try:
                scan_auxiliary_target(self.config, self.device, kind, target)
            finally:
                requests.pop(requested, None)
            return

        upcoming = next_scan(self.config.data)
        if upcoming is not None and upcoming[0] <= datetime.now():
            _, kind, target = upcoming
            scheduled_cycle = manual_scan_time(self.config.data, kind)
            scan_auxiliary_target(self.config, self.device, kind, target, scheduled_cycle=scheduled_cycle)

    def jiangnan_limited_signin(self):
        from module.jiangnan.core.app import JiangnanApp
        from module.jiangnan.daily.limited_signin import collect
        return collect(JiangnanApp(config=self.config, device=self.device))

    def jiangnan_signin(self):
        from module.jiangnan.daily.signin import JiangnanSignin

        return JiangnanSignin(
            config=self.config,
            device=self.device
        ).run()

    def jiangnan_bag_scan(self):
        from module.jiangnan.daily.bag import JiangnanBagScan

        return JiangnanBagScan(config=self.config, device=self.device).run()

    def jiangnan_task_reward(self):
        from module.jiangnan.daily.task_reward import JiangnanTaskReward

        return JiangnanTaskReward(config=self.config, device=self.device).run()

    def jiangnan_warehouse_export(self):
        from module.jiangnan.logistics.warehouse import JiangnanWarehouse

        return JiangnanWarehouse(
            config=self.config,
            device=self.device
        ).scan_inventory_by_city()

    def jiangnan_warehouse_inventory(self):
        from module.jiangnan.logistics.warehouse_inventory import JiangnanWarehouseInventory

        return JiangnanWarehouseInventory(
            config=self.config,
            device=self.device
        ).run()

    def jiangnan_city_allocation(self):
        from module.jiangnan.logistics.allocation_planner import JiangnanAllocationPlanner

        return JiangnanAllocationPlanner(
            config=self.config,
            device=self.device
        ).run()

    def jiangnan_dock_harvest(self):
        from module.jiangnan.logistics.dock_harvest import JiangnanDockHarvest

        return JiangnanDockHarvest(
            config=self.config,
            device=self.device
        ).run()

    def jiangnan_tax_harvest(self):
        from module.jiangnan.daily.tax_harvest import JiangnanTaxHarvest

        return JiangnanTaxHarvest(
            config=self.config,
            device=self.device
        ).run()

    def jiangnan_chaomu_drum(self):
        from module.jiangnan.activities.chaomu_drum import JiangnanChaomuDrum

        return JiangnanChaomuDrum(
            config=self.config, device=self.device
        ).run()

    def jiangnan_farm_production(self):
        from module.jiangnan.production.farm_production import JiangnanFarmProduction

        return JiangnanFarmProduction(
            config=self.config,
            device=self.device
        ).run()

    def jiangnan_huizhou_bamboo(self):
        from module.jiangnan.production.huizhou_bamboo import JiangnanHuizhouBamboo

        return JiangnanHuizhouBamboo(config=self.config, device=self.device).run()

    def jiangnan_huizhou_merchant_sale(self):
        from module.jiangnan.activities.huizhou_merchant import JiangnanHuizhouMerchantSale

        return JiangnanHuizhouMerchantSale(
            config=self.config,
            device=self.device,
        ).run()

    def jiangnan_yingtian_inn(self):
        from module.jiangnan.inn.inn import JiangnanYingtianInn

        return JiangnanYingtianInn(config=self.config, device=self.device).run()

    def jiangnan_yingtian_time_honored_shops(self):
        from module.jiangnan.activities.yingtian_time_honored_shops import JiangnanYingtianTimeHonoredShops

        return JiangnanYingtianTimeHonoredShops(config=self.config, device=self.device).run()

    def jiangnan_hangzhou_trade_post(self):
        from module.jiangnan.activities.hangzhou_trade_post import JiangnanHangzhouTradePost

        return JiangnanHangzhouTradePost(config=self.config, device=self.device).run()

    def jiangnan_shaoxing_trade_house(self):
        from module.jiangnan.activities.shaoxing_trade_house import JiangnanShaoxingTradeHouse

        return JiangnanShaoxingTradeHouse(config=self.config, device=self.device).run()

    def jiangnan_shaoxing_trade_house_upstairs(self):
        from module.jiangnan.activities.shaoxing_trade_house import JiangnanShaoxingTradeHouseUpstairs

        return JiangnanShaoxingTradeHouseUpstairs(config=self.config, device=self.device).run()

    def jiangnan_shaoxing_furniture_shop(self):
        from module.jiangnan.production.furniture_shop import JiangnanShaoxingFurnitureShop

        return JiangnanShaoxingFurnitureShop(
            config=self.config, device=self.device,
        ).run()

    def jiangnan_baixuezhen_hot_spring(self):
        from module.jiangnan.activities.hot_spring import JiangnanBaixuezhenHotSpring

        return JiangnanBaixuezhenHotSpring(config=self.config, device=self.device).run()

    def jiangnan_yangzhou_grand_canal(self):
        from module.jiangnan.logistics.grand_canal import JiangnanYangzhouGrandCanal

        return JiangnanYangzhouGrandCanal(
            config=self.config,
            device=self.device,
        ).run()

    def jiangnan_ningbo_merchant_ship(self):
        from module.jiangnan.logistics.ningbo_merchant_ship import (
            JiangnanNingboMerchantShip,
        )

        return JiangnanNingboMerchantShip(
            config=self.config,
            device=self.device,
        ).run()

    def jiangnan_ningbo_bamboo(self):
        from module.jiangnan.production.ningbo_bamboo import JiangnanNingboBamboo

        return JiangnanNingboBamboo(config=self.config, device=self.device).run()

    def jiangnan_songjiang_crab_field(self):
        from module.jiangnan.production.songjiang_crab_field import JiangnanSongjiangCrabField

        return JiangnanSongjiangCrabField(config=self.config, device=self.device).run()


if __name__ == '__main__':
    alas = AzurLaneAutoScript()
    alas.loop()
