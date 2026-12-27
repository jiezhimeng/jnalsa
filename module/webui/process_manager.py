import argparse
import os
import queue
import secrets
import threading
import time
from multiprocessing import Process
from typing import Dict, List, Union

import inflection
from rich.console import Console, ConsoleRenderable

from module.jiangnan.support.auxiliary_schedule import TASK as AUXILIARY_SCAN_TASK, TARGETS
from module.logger import logger, set_file_logger, set_func_logger
from module.submodule.submodule import load_mod
from module.submodule.utils import get_available_func, get_available_mod, get_available_mod_func, get_config_mod, \
    get_func_mod, list_mod_instance
from module.webui.setting import State


# Windows exits the process directly for these native faults. Exit 1 is used
# by the scheduler for failures that explicitly require human takeover.
_NATIVE_CRASH_CODES = {
    0xC0000005,  # access violation
    0xC000001D,  # illegal instruction
    0xC0000094,  # integer divide by zero
    0xC00000FD,  # stack overflow
    0xC0000374,  # heap corruption
    0xC0000409,  # fast-fail
}
_CRASH_RETRY_DELAYS = (5, 20, 60)
_CRASH_STABLE_SECONDS = 30 * 60


class ProcessManager:
    _processes: Dict[str, "ProcessManager"] = {}

    def __init__(self, config_name: str = "alas") -> None:
        self.config_name = config_name
        self._renderable_queue: queue.Queue[ConsoleRenderable] = State.manager.Queue()
        self._screenshot_queue = State.manager.Queue(1)
        self._monitor_until = State.manager.Value('d', 0.0)
        self._screenshot_enabled = State.manager.Event()
        self._screenshot_enabled.set()
        self.renderables: List[ConsoleRenderable] = []
        self.renderables_max_length = 400
        self.renderables_reduce_length = 80
        self._process: Process = None
        self._start_lock = threading.RLock()
        self._crash_recovery_cancel = None
        self._crash_recovery_pending = False
        self._active_func = None
        self._task_status = None
        self._auxiliary_scan_requests = None
        self._process_locks: Dict[str, threading.Lock] = {}
        self.thd_log_queue_handler: threading.Thread = None
        self.thd_screenshot_queue_handler: threading.Thread = None
        self.latest_screenshot = None
        self.latest_screenshot_time = 0.0
        # 监控截图端点不复用可猜测的实例名直接开放画面。令牌只存在于
        # GUI 主进程内，并由当前 PyWebIO 页面写入截图 URL。
        self.monitor_token = secrets.token_urlsafe(24)

    def start(self, func, ev: threading.Event = None) -> bool:
        with self._start_lock:
            if self.alive:
                return False
            if func is None:
                func = get_config_mod(self.config_name)
            if self._crash_recovery_pending and func != 'alas':
                return False
            self._cancel_crash_recovery()
            process = self._launch_process(func, ev)
            if func == 'alas':
                cancel = threading.Event()
                self._crash_recovery_cancel = cancel
                threading.Thread(
                    target=self._watch_scheduler,
                    args=(process, ev, cancel),
                    name=f'Crash recovery [{self.config_name}]',
                    daemon=True,
                ).start()
            return True

    def _launch_process(self, func, ev, force_cpu=False):
        # Each launch owns a fresh status channel.
        status = State.manager.dict()
        requests = State.manager.dict() if func == 'alas' else None
        process = Process(
            target=ProcessManager.run_process,
            args=(
                self.config_name, func, self._renderable_queue, self._screenshot_queue,
                (self._screenshot_enabled, getattr(self, '_monitor_until', None)),
                ev, status, requests, force_cpu,
            ),
        )
        process.start()
        self._task_status = status
        self._auxiliary_scan_requests = requests
        self._process = process
        self._active_func = func
        self.start_log_queue_handler()
        self.start_screenshot_queue_handler()
        return process

    def _cancel_crash_recovery(self):
        if self._crash_recovery_cancel is not None:
            self._crash_recovery_cancel.set()
        self._crash_recovery_cancel = None
        self._crash_recovery_pending = False

    def _watch_scheduler(self, process, update, cancel):
        retries = 0
        started = time.monotonic()
        try:
            while True:
                process.join()
                exit_code = process.exitcode
                if exit_code is None:
                    return
                crash_code = exit_code & 0xFFFFFFFF
                if time.monotonic() - started >= _CRASH_STABLE_SECONDS:
                    retries = 0
                with self._start_lock:
                    if (cancel.is_set() or self._process is not process
                            or (update is not None and update.is_set())):
                        return
                    if crash_code not in _NATIVE_CRASH_CODES:
                        logger.info(f'[{self.config_name}] scheduler process exited: '
                                    f'pid={process.pid}, exit_code={exit_code}')
                        return
                    reason = f'[{self.config_name}] scheduler crashed (0x{crash_code:08X})'
                    if retries >= len(_CRASH_RETRY_DELAYS):
                        message = f'{reason}, automatic restart limit reached'
                        logger.error(message)
                        self.renderables.append(message)
                        return
                    delay = _CRASH_RETRY_DELAYS[retries]
                    self._crash_recovery_pending = True
                    message = f'{reason}, restart in {delay}s with CPU map recognition'
                    logger.warning(message)
                    self.renderables.append(message)
                if cancel.wait(delay):
                    return
                with self._start_lock:
                    if (cancel.is_set() or self._process is not process
                            or (update is not None and update.is_set())):
                        return
                    process = self._launch_process('alas', update, force_cpu=True)
                    self._crash_recovery_pending = False
                    retries += 1
                    started = time.monotonic()
        except Exception:
            logger.exception(f'[{self.config_name}] automatic scheduler restart failed')
        finally:
            with self._start_lock:
                if self._crash_recovery_cancel is cancel:
                    self._cancel_crash_recovery()

    def start_log_queue_handler(self):
        if (
            self.thd_log_queue_handler is not None
            and self.thd_log_queue_handler.is_alive()
        ):
            return
        self.thd_log_queue_handler = threading.Thread(
            target=self._thread_log_queue_handler
        )
        self.thd_log_queue_handler.start()

    def start_screenshot_queue_handler(self):
        if (
            self.thd_screenshot_queue_handler is not None
            and self.thd_screenshot_queue_handler.is_alive()
        ):
            return
        self.thd_screenshot_queue_handler = threading.Thread(
            target=self._thread_screenshot_queue_handler,
            daemon=True,
        )
        self.thd_screenshot_queue_handler.start()

    def stop(self, *, reason='manual') -> None:
        try:
            lock = self._process_locks[self.config_name]
        except KeyError:
            lock = threading.Lock()
            self._process_locks[self.config_name] = lock

        with self._start_lock, lock:
            was_active = self.active
            process = self._process
            try:
                task = self.current_task if was_active else None
            except (OSError, EOFError):
                task = None
            self._cancel_crash_recovery()
            if self.alive:
                process.kill()
                # Wait for the multiprocessing state to observe process exit
                # before joining queue threads; otherwise they may still see
                # alive=True for one polling cycle and report a false timeout.
                process.join(timeout=1)
            if was_active:
                logger.info(f'[{self.config_name}] stop requested: reason={reason}, '
                            f'function={self._active_func}, task={task[0] if task else None}, '
                            f'pid={process.pid if process is not None else None}, '
                            f'exit_code={process.exitcode if process is not None else None}, '
                            f'still_running={self.alive}')
            if was_active:
                self.renderables.append(
                    f"[{self.config_name}] exited. Reason: Manual stop\n"
                )
            if self.thd_log_queue_handler is not None:
                self.thd_log_queue_handler.join(timeout=1)
                if self.thd_log_queue_handler.is_alive():
                    logger.warning(
                        "Log queue handler thread does not stop within 1 seconds"
                    )
            if self.thd_screenshot_queue_handler is not None:
                self.thd_screenshot_queue_handler.join(timeout=1)
                if self.thd_screenshot_queue_handler.is_alive():
                    logger.warning(
                        "Screenshot queue handler thread does not stop within 1 second"
                    )

    def start_logout(self) -> bool:
        """Immediately kill the current task, then exclusively run logout."""
        with self._start_lock:
            if self.alive and self._active_func == 'JiangnanLogout':
                return False
            self.stop(reason='logout')
            # Never let two processes issue device controls at the same time.
            if self.alive:
                return False
            return self.start('JiangnanLogout')

    def start_auxiliary_scan(self, kind):
        kinds = tuple(TARGETS) if kind == 'all' else (kind,)
        if any(name not in TARGETS for name in kinds):
            raise ValueError(f'Unknown Jiangnan auxiliary scan: {kind}')
        with self._start_lock:
            if self._crash_recovery_pending:
                return 'busy'
            if not self.alive:
                return 'started' if self.start(f'{AUXILIARY_SCAN_TASK}:{kind}') else 'busy'
            if self._active_func == 'alas':
                self._auxiliary_scan_requests.update({
                    (name, target): True for name in kinds for target in TARGETS[name]
                })
                return 'queued'
            return 'busy'

    def _thread_log_queue_handler(self) -> None:
        while self.alive:
            try:
                log = self._renderable_queue.get(timeout=1)
            except (queue.Empty, EOFError, OSError):
                continue
            self.renderables.append(log)
            if len(self.renderables) > self.renderables_max_length:
                self.renderables = self.renderables[self.renderables_reduce_length :]
        logger.info("End of log queue handler loop")

    def _thread_screenshot_queue_handler(self) -> None:
        while self.alive:
            try:
                captured_at, image = self._screenshot_queue.get(timeout=1)
            except (queue.Empty, EOFError, OSError):
                continue
            self.latest_screenshot_time = float(captured_at)
            self.latest_screenshot = image

        # 进程刚退出时队列中可能还有最后一帧，尽量保留下来。
        try:
            while True:
                captured_at, image = self._screenshot_queue.get_nowait()
                self.latest_screenshot_time = float(captured_at)
                self.latest_screenshot = image
        except (queue.Empty, EOFError, OSError):
            pass

    @property
    def alive(self) -> bool:
        if self._process is not None:
            return self._process.is_alive()
        else:
            return False

    @property
    def active(self) -> bool:
        return self._crash_recovery_pending or self.alive

    @property
    def current_task(self):
        if self.alive and self._task_status is not None:
            return self._task_status.get('current')
        return None

    @property
    def current_visit(self):
        if self.alive and self._task_status is not None:
            state = self._task_status.copy()
            return dict(state.get('visit') or {}, city=state.get('city'))
        return {}

    @property
    def monitor_enabled(self) -> bool:
        return self._screenshot_enabled.is_set()

    def set_monitor_enabled(self, enabled: bool) -> None:
        if enabled:
            self._screenshot_enabled.set()
        else:
            self._screenshot_enabled.clear()

    @property
    def state(self) -> int:
        if self.active:
            return 1
        elif len(self.renderables) == 0:
            return 2
        else:
            console = Console(no_color=True)
            with console.capture() as capture:
                console.print(self.renderables[-1])
            s = capture.get().strip()
            if s.endswith("Reason: Manual stop"):
                return 2
            elif s.endswith("Reason: Finish"):
                return 2
            elif s.endswith("Reason: Update"):
                return 4
            else:
                return 3

    @classmethod
    def get_manager(cls, config_name: str) -> "ProcessManager":
        """
        Create a new alas if not exists.
        """
        if config_name not in cls._processes:
            cls._processes[config_name] = ProcessManager(config_name)
        return cls._processes[config_name]

    @staticmethod
    def run_process(
        config_name, func: str, q: queue.Queue, screenshot_queue,
        screenshot_enabled,
        e: threading.Event = None,
        task_status=None,
        auxiliary_scan_requests=None,
        force_cpu=False,
    ) -> None:
        if force_cpu:
            os.environ['JIANGNAN_MAP_DEVICE'] = 'cpu'
        parser = argparse.ArgumentParser()
        parser.add_argument(
            "--electron", action="store_true", help="Runs by electron client."
        )
        args, _ = parser.parse_known_args()
        State.electron = args.electron

        # Setup logger
        set_file_logger(name=config_name)
        if force_cpu:
            logger.warning('Scheduler restarted after native crash; using CPU map recognition')
        if State.electron:
            # https://github.com/LmeSzinc/AzurLaneAutoScript/issues/2051
            logger.info("Electron detected, remove log output to stdout")
            from module.logger import console_hdlr
            logger.removeHandler(console_hdlr)
        set_func_logger(func=q.put)

        from module.device.monitor import set_screenshot_queue
        monitor_until = None
        if isinstance(screenshot_enabled, tuple):
            screenshot_enabled, monitor_until = screenshot_enabled
        set_screenshot_queue(screenshot_queue, screenshot_enabled, monitor_until)

        from module.config.config import AzurLaneConfig

        AzurLaneConfig.stop_event = e
        from module.base.task_status import report_task, set_task_status_sink

        set_task_status_sink(task_status)
        try:
            if str(func).startswith('JiangnanDebug:'):
                report_task(str(func).split(':', 1)[1])
            elif func != 'alas' and func not in get_available_mod():
                report_task(str(func).split(':', 1)[0])
            # Run alas
            if func == "alas":
                from alas import AzurLaneAutoScript

                if e is not None:
                    AzurLaneAutoScript.stop_event = e
                script = AzurLaneAutoScript(config_name=config_name)
                script.auxiliary_scan_requests = auxiliary_scan_requests
                script.loop()
            elif func == 'JiangnanLogout':
                from module.jiangnan.daily.logout import run_logout

                run_logout(config_name)
            elif str(func).startswith("JiangnanDebug:"):
                from module.jiangnan.support.debug import run_debug_task

                task = str(func).split(':', 1)[1]
                if not run_debug_task(config_name, task):
                    logger.error(f"[{config_name}] exited. Reason: Debug task failed\n")
                    return
            elif str(func).startswith("JiangnanAuxiliaryRecognize:"):
                from module.jiangnan.support.auxiliary_recognition import (
                    run_auxiliary_recognition,
                )

                _, kind, target = str(func).split(":", 2)
                if not run_auxiliary_recognition(
                    config_name=config_name,
                    kind=kind,
                    target=target,
                ):
                    logger.error(f"[{config_name}] exited. Reason: Auxiliary scan failed\n")
                    return
            elif str(func).startswith(f'{AUXILIARY_SCAN_TASK}:'):
                from module.jiangnan.support.auxiliary_recognition import run_auxiliary_batch

                kind = func.split(':', 1)[1]
                kinds = TARGETS if kind == 'all' else (kind,)
                if not run_auxiliary_batch(config_name, kinds):
                    logger.error(f"[{config_name}] exited. Reason: Auxiliary scan incomplete\n")
                    return
            elif func in get_available_func():
                from alas import AzurLaneAutoScript

                AzurLaneAutoScript(config_name=config_name).run(inflection.underscore(func), skip_first_screenshot=True)
            elif func in get_available_mod():
                mod = load_mod(func)

                if e is not None:
                    mod.set_stop_event(e)
                mod.loop(config_name)
            elif func in get_available_mod_func():
                getattr(load_mod(get_func_mod(func)), inflection.underscore(func))(config_name)
            else:
                logger.critical(f"No function matched: {func}")
            logger.info(f"[{config_name}] exited. Reason: Finish\n")
        except Exception as e:
            logger.exception(e)
        finally:
            report_task()
            set_task_status_sink(None)

    @classmethod
    def running_instances(cls) -> List["ProcessManager"]:
        l = []
        for process in cls._processes.values():
            if process.active:
                l.append(process)
        return l

    @staticmethod
    def restart_processes(
        instances: List[Union["ProcessManager", str]] = None, ev: threading.Event = None
    ):
        """
        After update and reload, or failed to perform an update,
        restart all alas that running before update
        """
        logger.hr("Restart alas")

        # Load MOD_CONFIG_DICT
        list_mod_instance()

        if instances is None:
            instances = []

        _instances = set()

        for instance in instances:
            if isinstance(instance, str):
                _instances.add(ProcessManager.get_manager(instance))
            elif isinstance(instance, ProcessManager):
                _instances.add(instance)

        try:
            with open("./config/reloadalas", mode="r") as f:
                for line in f.readlines():
                    line = line.strip()
                    _instances.add(ProcessManager.get_manager(line))
        except FileNotFoundError:
            pass

        for process in _instances:
            logger.info(f"Starting [{process.config_name}]")
            process.start(func=get_config_mod(process.config_name), ev=ev)

        try:
            os.remove("./config/reloadalas")
        except:
            pass
        logger.info("Start alas complete")
