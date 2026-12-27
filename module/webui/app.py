import argparse
import json
import os
import time
from datetime import datetime
from functools import partial
from typing import Dict, List
from urllib.parse import quote

from pywebio import config as webconfig
from pywebio.input import file_upload, input, input_group, select
from pywebio.output import (
    clear,
    close_popup,
    popup,
    put_button,
    put_buttons,
    put_error,
    put_html,
    put_link,
    put_loading,
    put_markdown,
    put_row,
    put_scope,
    put_table,
    put_text,
    put_warning,
    toast,
    use_scope,
)
from pywebio.pin import pin
from pywebio.session import download, go_app, info, local, run_js, set_env

import module.webui.lang as lang
from module.config.config import AzurLaneConfig, Function
from module.config.deep import deep_get, deep_iter, deep_set
from module.config.env import IS_ON_PHONE_CLOUD
from module.config.profile import unpack_profile
from module.config.utils import (
    DEFAULT_TIME,
    alas_instance,
    alas_template,
    dict_to_kv,
    filepath_args,
    filepath_config,
    read_file,
)
from module.logger import logger
from module.jiangnan.support.auxiliary_schedule import (
    GROUPS as AUXILIARY_SCAN_GROUPS, TASK as AUXILIARY_SCAN_TASK,
    record_manual_scan_request, stored_time,
)
from module.jiangnan.logistics.canal_route import load_topology, parse_custom_route
from module.jiangnan.support.debug import debug_command
from module.jiangnan.support.task_priority import priority_updates, task_priority_rows
from module.jiangnan.support.task_tiers import tier_view
from module.jiangnan.activities.chaomu_drum_state import drum_next_run
from module.submodule.submodule import load_config
from module.submodule.utils import get_config_mod
from module.webui.base import Frame
from module.webui.fastapi import asgi_app
from module.webui.lang import _t, t
from module.webui.patch import fix_py37_subprocess_communicate, patch_executor, patch_mimetype
from module.webui.pin import put_input, put_select
from module.webui.process_manager import ProcessManager
from module.webui.remote_access import RemoteAccess
from module.webui.setting import State
from module.webui.task_priority import put_task_priority_list
from module.webui.updater import updater
from module.webui.utils import (
    Icon,
    Switch,
    TaskHandler,
    add_css,
    filepath_css,
    get_localstorage,
    get_window_visibility_state,
    instance_name_error,
    login,
    next_instance_name,
    parse_pin_value,
    raise_exception,
    re_fullmatch,
    to_pin_value,
)
from module.webui.widgets import RichLog, put_icon_buttons, put_loading_text

patch_executor()
patch_mimetype()
fix_py37_subprocess_communicate()
task_handler = TaskHandler()


class AlasGUI(Frame):
    ALAS_ARGS: Dict[str, Dict[str, Dict[str, Dict[str, str]]]]
    theme = "default"

    def initial(self) -> None:
        self.ALAS_ARGS = read_file(filepath_args("args", self.alas_mod))

    def __init__(self) -> None:
        super().__init__()
        # alas config name
        self.alas_name = ""
        self.alas_mod = "alas"
        self.alas_config = AzurLaneConfig("template")
        self.initial()
        # rendered state cache
        self.rendered_cache = []
        self.inst_cache = []
        self.load_home = False
        self.af_flag = False
        # 侧栏会在 run() 完成后台任务注册前先显示。用户此时点击实例会
        # 立即进入 ui_alas()，因此状态开关必须在构造阶段就存在，不能
        # 等 show() 之后再创建。
        self.state_switch = Switch(
            status=self.set_status,
            get_state=lambda: getattr(getattr(self, "alas", -1), "state", 0),
            name="state",
        )

    @use_scope("aside", clear=True)
    def set_aside(self) -> None:
        # TODO: update put_icon_buttons()

        current_date = datetime.now().date()
        if current_date.month == 4 and current_date.day == 1:
            self.af_flag = True

        put_icon_buttons(
            Icon.DEVELOP,
            buttons=[{"label": t("Gui.Aside.Home"), "value": "Home", "color": "aside"}],
            onclick=[self.ui_develop],
        )
        put_scope("aside_instance", [
            put_scope(f"alas-instance-{i}", [])
            for i, _ in enumerate(alas_instance())
        ])
        self.set_aside_status()
        put_icon_buttons(
            Icon.SETTING,
            buttons=[
                {
                    "label": t("Gui.AddAlas.Manage"),
                    "value": "AddAlas",
                    "color": "aside",
                }
            ],
            onclick=[lambda: go_app("manage", new_window=False)],
        )


    @use_scope("aside_instance")
    def set_aside_status(self) -> None:
        flag = True

        def update(name, seq):
            with use_scope(f"alas-instance-{seq}", clear=True):
                icon_html = Icon.RUN
                rendered_state = ProcessManager.get_manager(inst).state
                if rendered_state == 1 and self.af_flag:
                    icon_html = icon_html[:31] + ' anim-rotate' + icon_html[31:]
                put_icon_buttons(
                    icon_html,
                    buttons=[{"label": name, "value": name, "color": "aside"}],
                    onclick=self.ui_alas,
                )
            return rendered_state

        if not len(self.rendered_cache) or self.load_home:
            # Reload when add/delete new instance | first start app.py | go to HomePage (HomePage load call force reload)
            flag = False
            self.inst_cache.clear()
            self.inst_cache = alas_instance()
        if flag:
            for index, inst in enumerate(self.inst_cache):
                # Check for state change
                state = ProcessManager.get_manager(inst).state
                if state != self.rendered_cache[index]:
                    self.rendered_cache[index] = update(inst, index)
                    flag = False
        else:
            self.rendered_cache.clear()
            clear("aside_instance")
            for index, inst in enumerate(self.inst_cache):
                self.rendered_cache.append(update(inst, index))
            self.load_home = False
        if not flag:
            # Redraw lost focus, now focus on aside button
            aside_name = get_localstorage("aside")
            self.active_button("aside", aside_name)

        return

    @use_scope("header_status")
    def set_status(self, state: int) -> None:
        """
        Args:
            state (int):
                1 (running)
                2 (not running)
                3 (warning, stop unexpectedly)
                4 (stop for update)
                0 (hide)
                -1 (*state not changed)
        """
        if state == -1:
            return
        clear()

        if state == 1:
            put_loading_text(t("Gui.Status.Running"), color="success")
        elif state == 2:
            put_loading_text(t("Gui.Status.Inactive"), color="secondary", fill=True)
        elif state == 3:
            put_loading_text(t("Gui.Status.Warning"), shape="grow", color="warning")
        elif state == 4:
            put_loading_text(t("Gui.Status.Updating"), shape="grow", color="success")

    @classmethod
    def set_theme(cls, theme="default") -> None:
        cls.theme = theme
        State.deploy_config.Theme = theme
        State.theme = theme
        webconfig(theme=theme)

    def refresh_restart_countdown(self, config=None):
        if config is None:
            if self.page != 'Restart' or not self.visible or not self.alas_name:
                return
            stat = os.stat(filepath_config(self.alas_name, self.alas_mod))
            stamp = (stat.st_mtime_ns, stat.st_size, stat.st_ino)
            if stamp != self._restart_stamp:
                config = self.alas_config.read_file(self.alas_name)
                self._restart_stamp = stamp
        if config is not None:
            self._restart_due = config['Restart']['Scheduler']['NextRun']
        due = self._restart_due
        seconds = int((due - datetime.now().replace(microsecond=0)).total_seconds())
        remaining = (f'{seconds // 3600:02d}:{seconds // 60 % 60:02d}:{seconds % 60:02d}'
                     if seconds > 0 else t('Gui.Restart.Due'))
        with use_scope('restart-countdown', clear=True):
            put_text(t('Gui.Restart.Next'), due if due != DEFAULT_TIME else '', remaining)

    def refresh_auxiliary_scan_times(self, config=None) -> None:
        if self.page != AUXILIARY_SCAN_TASK or not self.alas_name:
            return
        if config is None:
            if not self.visible:
                return
            stat = os.stat(filepath_config(self.alas_name, self.alas_mod))
            signature = (self.alas_name, stat.st_mtime_ns, stat.st_size, stat.st_ino)
            if signature == self._auxiliary_scan_signature:
                return
            config = self.alas_config.read_file(self.alas_name)
            self._auxiliary_scan_signature = signature

        fields = {}
        for group in AUXILIARY_SCAN_GROUPS.values():
            deadline = deep_get(config, [AUXILIARY_SCAN_TASK, group, 'NextRun'], DEFAULT_TIME)
            enabled = deep_get(config, [AUXILIARY_SCAN_TASK, group, 'AutoScan'], True)
            value = '' if deadline == DEFAULT_TIME else deadline.strftime('%Y-%m-%d %H:%M:%S')
            label = 'FirstScanPending' if enabled else 'Disabled'
            fields[f'{AUXILIARY_SCAN_TASK}_{group}_NextRun'] = [value, t(f'Gui.AuxiliaryScan.{label}')]
        if fields != self._auxiliary_scan_times:
            run_js(
                """
                for (const [name, [value, placeholder]] of Object.entries(fields)) {
                    const field = document.querySelector('input[name="' + name + '"]');
                    if (!field) continue;
                    field.placeholder = placeholder;
                    if (document.activeElement !== field && field.value !== value) {
                        field.value = value;
                    }
                }
                """,
                fields=fields,
            )
            self._auxiliary_scan_times = fields

    def refresh_tier_order(self):
        if not self.visible or self.page != 'JiangnanTaskTiers' or not self.alas_name:
            return
        path = filepath_config(self.alas_name, self.alas_mod)
        stat = os.stat(path)
        stamp = (stat.st_mtime_ns, stat.st_size, stat.st_ino)
        if stamp == self._tier_file_stamp:
            return
        config = read_file(path)
        from module.jiangnan.support.task_tiers import configured_limits
        settings = config.get('JiangnanTaskTiers', {})
        tiers = settings.get('TaskTier', {})
        bands = dict(settings.get('ProductionBands', {}))
        bands['Limits'] = ','.join(map(str, configured_limits(bands)))
        # Send the independent tie-break order so a local tier change can
        # move immediately, before the debounced configuration write.
        rows = task_priority_rows(config, self.alas_config.SCHEDULER_PRIORITY, by_tier=False)
        run_js("document.getElementById('jn-tier-filter')?.syncOrder?.(order,tiers,bands)",
               order=[r[0] for r in rows], tiers=tiers, bands=bands)
        self._tier_file_stamp = stamp

    def refresh_task_priority(self, config=None) -> None:
        """Show the saved order as a draggable list."""
        if not self.visible or self.page != 'JiangnanTaskPriority' or not self.alas_name:
            return
        if config is None:
            config = read_file(filepath_config(self.alas_name, self.alas_mod))
        config, _ = tier_view(config)
        rows = task_priority_rows(config, self.alas_config.SCHEDULER_PRIORITY)
        tiers = config.get('JiangnanTaskTiers', {}).get('TaskTier', {})
        signature = (self.alas_name, tuple(rows), tuple(tiers.items()), lang.LANG)
        if signature == getattr(self, '_task_priority_signature', None):
            return
        self._task_priority_signature = signature
        config_name = self.alas_name
        config_updater = self.alas_config

        def save_order(order):
            return self.save_task_priority(order, config_name, config_updater)

        with use_scope('task-priority-current', clear=True):
            put_task_priority_list(rows, save_order, tiers)

    def save_task_priority(self, order, config_name, config_updater):
        """Save a complete order together, bound to the instance that rendered it."""
        config, _ = tier_view(config_updater.read_file(config_name))
        try:
            modified = priority_updates(order, config, config_updater.SCHEDULER_PRIORITY)
        except ValueError as exc:
            logger.warning(f'Invalid task order: {exc}')
            return False, [row[0] for row in task_priority_rows(config, config_updater.SCHEDULER_PRIORITY)]
        with config_updater.file_lock(config_name):
            self._save_config(modified.copy(), config_name, config_updater)
        saved, _ = tier_view(config_updater.read_file(config_name))
        success = all(deep_get(saved, key) == value for key, value in modified.items())
        return success, [row[0] for row in task_priority_rows(saved, config_updater.SCHEDULER_PRIORITY)]

    def refresh_canal_point(self) -> None:
        """Keep the editable point display current without interrupting typing."""
        if (not self.visible or self.page != 'JiangnanYangzhouGrandCanal'
                or not self.alas_name):
            return
        if time.monotonic() - getattr(self, '_last_canal_point_edit_at', 0) < 4:
            return
        # This poll only needs two saved fields. Full config migration is
        # already handled when opening the settings page or saving changes.
        config = read_file(filepath_config(self.alas_name, self.alas_mod))
        point = str(deep_get(
            config,
            'JiangnanYangzhouGrandCanal.yangzhou_grand_canal.LastPoint',
            '',
        ) or '')
        route = str(deep_get(
            config,
            'JiangnanYangzhouGrandCanal.yangzhou_grand_canal.CustomRoute',
            '',
        ) or '')
        run_js(
            """
            (() => {
                const field = document.querySelector(
                    'input[name="JiangnanYangzhouGrandCanal_yangzhou_grand_canal_LastPoint"]'
                );
                if (field && document.activeElement !== field && field.value !== point) {
                    field.value = point;
                }
                const viewer = document.getElementById('canal-map-viewer');
                const routeField = document.querySelector(
                    '[name="JiangnanYangzhouGrandCanal_yangzhou_grand_canal_CustomRoute"]'
                );
                const editor = document.querySelector(
                    '#pywebio-scope-arg_contianer-textarea-JiangnanYangzhouGrandCanal_yangzhou_grand_canal_CustomRoute .CodeMirror'
                )?.CodeMirror;
                viewer?.updateCanalMap?.({
                    route: editor?.getValue() ?? routeField?.value ?? route,
                    point: field ? field.value : point,
                });
            })();
            """,
            point=point,
            route=route,
        )

    @use_scope("content", clear=True)
    def alas_overview(self) -> None:
        from module.webui.jiangnan_preview import mount_jiangnan

        self.init_menu(name="Overview")
        self.set_title('江南巡抚')
        self._overview_config_signature = None
        self._overview_task_snapshot = None

        # PyWebIO still supplies the authenticated frame stream and formatted logs.
        # No scheduler widgets, legacy navigation or dashboard are rendered.
        put_scope("overview", [
            put_scope("logs", [
                put_scope("monitor", [put_html('<div class="monitor-frame"><img id="alas-monitor-screenshot" alt=""></div>')]),
                put_scope("log", [put_html("")]),
            ]),
        ])
        log = RichLog("log")
        log.set_scroll(False)
        log.console.width = 120

        # Let rendering overlap the storage round trip on a remote connection.
        self.alas_update_overview_task()
        manager = self.alas
        self._monitor_edit = None
        inspecting = mount_jiangnan(self, updater.event)
        stored_monitor_state = get_localstorage(f"alas.monitor.{self.alas_name}")
        if self.alas is not manager or self.page != "Overview":
            return
        if self._monitor_edit is None:
            enabled = manager.monitor_enabled if stored_monitor_state is None else stored_monitor_state != "false"
            self.set_screenshot_monitor_enabled(enabled, persist=False)

        self.task_handler.add(self.alas_update_overview_task, 1, True)
        self.task_handler.add(log.put_log(self.alas, inspecting), 0.25, True)

    def set_screenshot_monitor_enabled(
        self, enabled: bool, persist: bool = True
    ) -> None:
        """切换监控视窗，同时停止/恢复子进程中的截图编码。"""
        enabled = bool(enabled)
        if persist:
            self._monitor_edit = enabled
        self.alas.set_monitor_enabled(enabled)
        if persist:
            run_js(
                "localStorage.setItem(key, value)",
                key=f"alas.monitor.{self.alas_name}",
                value="true" if enabled else "false",
            )
        run_js(
            """
            const frame = document.querySelector(
                '#pywebio-scope-monitor .monitor-frame'
            );
            const logs = document.getElementById('pywebio-scope-logs');
            if (logs) logs.classList.toggle('monitor-disabled', !enabled);
            if (frame) frame.style.display = enabled ? 'flex' : 'none';
            const screenshot = document.getElementById(
                'alas-monitor-screenshot'
            );
            const empty = document.getElementById('alas-monitor-empty');
            const timerKey = '__alasMonitorSnapshotTimer';
            const requestKey = '__alasMonitorSnapshotInFlight';
            if (window[timerKey]) {
                clearInterval(window[timerKey]);
                window[timerKey] = null;
            }
            window[requestKey] = false;
            let lastFrame = "";
            const fps = document.getElementById('jn-fps');
            let samples = [];
            const measure = () => {
                const now = performance.now();
                samples = samples.filter(at => now - at < 5000);
                if (fps) fps.textContent = samples.length < 2 ? '' :
                    ((samples.length-1)*1000/(samples[samples.length-1]-samples[0])).toFixed(1) + ' FPS';
            };
            const refresh = () => {
                if (!frame || !frame.isConnected) {
                    clearInterval(window[timerKey]);
                    if (screenshot.dataset.objectUrl) URL.revokeObjectURL(screenshot.dataset.objectUrl);
                    return;
                }
                // 首帧加载前图片本身是隐藏的，用外层容器判断监控页是否可见。
                if (document.hidden || !enabled || !screenshot || screenshot.dataset.watching !== "true" ||
                    !frame.getClientRects().length || window[requestKey]) return;
                measure();
                window[requestKey] = true;
                fetch(snapshotUrl + '&after=' + lastFrame, {
                    cache: 'no-store'
                }).then((response) => {
                    if (!response.ok || response.status === 204) return null;
                    lastFrame = response.headers.get('X-Frame-Time') || '';
                    return response.blob();
                }).then((blob) => {
                    if (!blob || !screenshot.isConnected || screenshot.dataset.watching !== "true" ||
                        !frame.getClientRects().length) return;
                    const oldUrl = screenshot.dataset.objectUrl;
                    const nextUrl = URL.createObjectURL(blob);
                    screenshot.onload = () => {
                        samples.push(performance.now());
                        if (oldUrl) URL.revokeObjectURL(oldUrl);
                    };
                    screenshot.dataset.objectUrl = nextUrl;
                    screenshot.dataset.captureTime = lastFrame;
                    screenshot.src = nextUrl;
                    screenshot.style.display = 'block';
                    if (empty) empty.style.display = 'none';
                }).catch(() => {
                    // 网络短暂波动时保留上一次成功显示的截图。
                }).finally(() => {
                    window[requestKey] = false;
                });
            };
            if (screenshot) {
                screenshot.syncWatch = () => {
                    clearInterval(window[timerKey]);
                    window[timerKey] = null;
                    if (enabled && screenshot.dataset.watching === 'true') {
                        refresh();
                        window[timerKey] = setInterval(refresh, 1000);
                    }
                };
                screenshot.syncWatch();
                if (!enabled) {
                    screenshot.style.display = 'none';
                    const oldUrl = screenshot.dataset.objectUrl;
                    if (oldUrl) URL.revokeObjectURL(oldUrl);
                    delete screenshot.dataset.objectUrl;
                    screenshot.removeAttribute('src');
                    if (empty) empty.style.display = 'inline';
                }
            }
            """,
            enabled=enabled,
            snapshotUrl=(
                f'/monitor/{quote(self.alas_name, safe="")}.jpg'
                f'?token={quote(self.alas.monitor_token, safe="")}'
            ),
        )

    def _save_config(
            self,
            modified: Dict[str, str],
            config_name: str,
            config_updater: AzurLaneConfig = State.config_updater,
            *, live=False,
    ):
        try:
            valid = []
            invalid = []
            reschedule_tasks = set()
            config = config_updater.read_file(config_name)
            n = datetime.now()
            for p, v in (() if live else deep_iter(config, depth=3)):
                if p[-1].endswith('un') and not isinstance(v, bool):
                    if (v - n).days >= 31:
                        deep_set(config, p, '')
            for k, v in modified.copy().items():
                valuetype = deep_get(self.ALAS_ARGS, k + ".valuetype")
                if not live or isinstance(v, str) and valuetype:
                    v = parse_pin_value(v, valuetype)
                validate = deep_get(self.ALAS_ARGS, k + ".validate")
                if k.startswith('Restart.RestartSettings.') and v not in deep_get(self.ALAS_ARGS, k + ".option", []):
                    modified.pop(k)
                    invalid.append(k)
                    continue
                if validate == 'scan_datetime':
                    next_run = stored_time(v)
                    if next_run > DEFAULT_TIME:
                        group = k.split('.')[1]
                        kind = next(name for name, section in AUXILIARY_SCAN_GROUPS.items() if section == group)
                        record_manual_scan_request(config, kind, n, next_run)
                        modified[k] = str(next_run)
                        valid.append(k)
                    else:
                        modified.pop(k)
                        invalid.append(k)
                    continue
                if k == 'JiangnanTaskTiers.ProductionBands.Limits':
                    from module.jiangnan.support.task_tiers import parse_limits
                    try:
                        v = ','.join(map(str, parse_limits(v)))
                    except ValueError:
                        modified.pop(k)
                        invalid.append(k)
                        continue
                if k == 'JiangnanYangzhouGrandCanal.yangzhou_grand_canal.CustomRoute':
                    try:
                        parse_custom_route(v)
                    except ValueError as exc:
                        modified.pop(k)
                        invalid.append(k)
                        logger.warning(f'Invalid Grand Canal route: {exc}')
                        continue
                if k == 'JiangnanYangzhouGrandCanal.yangzhou_grand_canal.LastPoint':
                    v = str(v).strip().upper()
                    if v and v not in load_topology()[0]:
                        modified.pop(k)
                        invalid.append(k)
                        logger.warning(f'Unknown Grand Canal map point: {v}')
                        continue
                    source_key = 'JiangnanYangzhouGrandCanal.yangzhou_grand_canal.LastPointSource'
                    previous_key = 'JiangnanYangzhouGrandCanal.yangzhou_grand_canal.PreviousPoint'
                    deep_set(config, source_key, 'manual')
                    deep_set(config, previous_key, '')
                    modified[source_key] = 'manual'
                    modified[previous_key] = ''
                    if not live:
                        pin['_'.join(k.split('.'))] = v
                resident_settings = k.startswith('JiangnanSpecialResidentReservation.reserved_')
                if resident_settings:
                    if not k.endswith('.Rules') or deep_get(self.ALAS_ARGS, k) is None:
                        modified.pop(k)
                        invalid.append(k)
                        continue
                    from module.jiangnan.residents.resident_reservation import parse_resident_rules

                    try:
                        parse_resident_rules(v)
                    except ValueError as exc:
                        modified.pop(k)
                        invalid.append(k)
                        logger.warning(str(exc))
                        continue
                if not len(str(v)) and not resident_settings:
                    default = deep_get(self.ALAS_ARGS, k + ".value")
                    modified[k] = default
                    deep_set(config, k, default)
                    valid.append(k)
                    if not live:
                        pin["_".join(k.split("."))] = default

                elif not validate or re_fullmatch(validate, v):
                    deep_set(config, k, v)
                    modified[k] = v
                    valid.append(k)
                    key_parts = k.split('.')
                    if (
                        len(key_parts) == 3
                        and key_parts[0].startswith('Jiangnan')
                        and key_parts[1] != 'Scheduler'
                        and key_parts[2] in {
                            'NextRun', 'Enable', 'Scan', 'Export', 'Import', 'TradeThreshold'
                        }
                    ):
                        reschedule_tasks.add(key_parts[0])
                    for set_key, set_value in config_updater.save_callback(
                        k, v, config=config
                    ):
                        modified[set_key] = set_value
                        deep_set(config, set_key, set_value)
                        valid.append(set_key)
                        if not live:
                            pin["_".join(set_key.split("."))] = to_pin_value(set_value)
                else:
                    modified.pop(k)
                    invalid.append(k)
                    logger.warning(f"Invalid value {v} for key {k}, skip saving.")

            # A city clock is user-editable.  Keep the read-only page clock in
            # sync immediately so the scheduler wakes at the earliest enabled
            # city instead of waiting for the task's previous total time.
            for task in reschedule_tasks:
                if task == 'JiangnanYingtianInn':
                    continue  # save_callback combines the shared dining clock and keeper slots.
                if task == 'JiangnanHuizhouMerchantSale':
                    # Reevaluate edited settings once. The merchant workflow
                    # decides its next wake from stock and busy hall clocks.
                    total_key = f'{task}.Scheduler.NextRun'
                    total = n.replace(microsecond=0)
                    deep_set(config, total_key, total)
                    modified[total_key] = total
                    valid.append(total_key)
                    if not live:
                        pin['_'.join(total_key.split('.'))] = to_pin_value(total)
                    continue
                city_times = []
                for group, group_data in config.get(task, {}).items():
                    if group == 'Scheduler' or not isinstance(group_data, dict):
                        continue
                    next_run = group_data.get('NextRun')
                    if not next_run:
                        continue
                    enabled = group_data.get('Enable')
                    if enabled is None:
                        enabled = group_data.get('Scan')
                    if enabled is None and (
                        'Export' in group_data or 'Import' in group_data
                    ):
                        enabled = bool(group_data.get('Export')) or bool(
                            group_data.get('Import')
                        )
                    if enabled is False:
                        continue
                    try:
                        if not isinstance(next_run, datetime):
                            next_run = datetime.fromisoformat(str(next_run))
                    except (TypeError, ValueError):
                        logger.warning(
                            f'Invalid Jiangnan city NextRun: '
                            f'{task}.{group}.NextRun={next_run}'
                        )
                        continue
                    if task == 'JiangnanChaomuDrum' and group.startswith('chaomu_drum_'):
                        next_run = drum_next_run(group_data, n)
                        city_key = f'{task}.{group}.NextRun'
                        deep_set(config, city_key, next_run)
                        modified[city_key] = next_run
                        valid.append(city_key)
                        if not live:
                            pin['_'.join(city_key.split('.'))] = to_pin_value(next_run)
                    city_times.append(next_run.replace(microsecond=0))
                if city_times:
                    total_key = f'{task}.Scheduler.NextRun'
                    total = min(city_times)
                    deep_set(config, total_key, total)
                    modified[total_key] = total
                    valid.append(total_key)
                    if not live:
                        pin['_'.join(total_key.split('.'))] = to_pin_value(total)
            if live:
                if invalid or not modified:
                    raise ValueError('Invalid setting')
                config_updater.write_file(config_name, config)
                return config
            self.pin_remove_invalid_mark(valid)
            self.pin_set_invalid_mark(invalid)
            if modified:
                toast(
                    t("Gui.Toast.ConfigSaved"),
                    duration=1,
                    position="right",
                    color="success",
                )
                logger.info(
                    f"Save config {filepath_config(config_name)}, {dict_to_kv(modified)}"
                )
                config_updater.write_file(config_name, config)
        except Exception as e:
            if live:
                raise
            logger.exception(e)

    def alas_update_overview_task(self) -> None:
        if not self.visible:
            return
        stat = os.stat(filepath_config(self.alas_name, self.alas_mod))
        signature = (id(self.alas_config), stat.st_mtime_ns, stat.st_size, stat.st_ino)
        if signature != getattr(self, '_overview_config_signature', None):
            self.alas_config.load()
            self._overview_config_signature = signature
        self.alas_config.get_next_task()

        current = self.alas.current_task
        running = []
        if current is not None:
            command, started_at = current
            task = Function({})
            task.command = command
            task.next_run = started_at
            running.append(task)
        pending = self.alas_config.pending_task
        waiting = self.alas_config.waiting_task
        # A task may already have saved its next run while still executing.
        # Keep it in the running column until the worker reports completion.
        if current is not None:
            pending = [task for task in pending if task.command != command]
            waiting = [task for task in waiting if task.command != command]
        if self.alas_mod == 'alas':
            pending = [task for task in pending if task.command.startswith('Jiangnan') or task.command == 'Restart']
            waiting = [task for task in waiting if task.command.startswith('Jiangnan') or task.command == 'Restart']
        columns = dict(running_tasks=running, pending_tasks=pending, waiting_tasks=waiting)
        from module.webui.visit_queue import visit_queue
        visit = visit_queue(self.alas_config, current, getattr(self.alas, 'current_visit', {}), pending)
        snapshot = (lang.LANG, visit, tuple(tuple((task.command, task.next_run, task.command in self.alas_config.data)
                                         for task in tasks) for tasks in columns.values()))
        if snapshot == getattr(self, '_overview_task_snapshot', None):
            return

        def describe(task):
            key = f"Task.{task.command}.name"
            title = t(key)
            reward = task.command == 'JiangnanTaskReward' and task.next_run.year == 2099
            return dict(command=task.command, title=task.command if title == key else title,
                        time=t('Gui.Overview.TaskRewardWaiting') if reward else str(task.next_run),
                        settings=task.command in self.alas_config.data)

        self.jn_columns = dict(visit=visit, **{name: [describe(task) for task in tasks]
                                             for name, tasks in columns.items()})
        self._overview_task_snapshot = snapshot

    def put_scheduler_actions(self):
        manager = self.alas
        return put_scope('scheduler-actions', [
            put_button(t('Gui.Button.Logout'),
                       onclick=partial(self.start_jiangnan_logout, manager), color='off'),
            put_scope('scheduler_btn'),
        ]).style('display: flex; align-items: center; gap: .5rem;')

    def start_jiangnan_logout(self, manager):
        if manager.start_logout():
            toast(t('Gui.JiangnanLogout.Started'), color='success')
        else:
            toast(t('Gui.JiangnanLogout.Busy'), color='warn')

    def start_auxiliary_scan(self, kind):
        manager = self.alas
        updater = self.alas_config
        requested_at = datetime.now()
        result = manager.start_auxiliary_scan(kind)
        if result in ('started', 'queued'):
            with updater.file_lock(manager.config_name):
                config = updater.read_file(manager.config_name)
                record_manual_scan_request(config, kind, requested_at)
                updater.write_file(manager.config_name, config)
            if self.alas_name == manager.config_name:
                self.refresh_auxiliary_scan_times(config)
        feedback = {
            'started': ('Started', 'success'),
            'queued': ('Queued', 'success'),
            'busy': ('Busy', 'warn'),
        }
        key, color = feedback[result]
        toast(t(f'Gui.AuxiliaryScan.{key}'), color=color)
        return result

    def start_jiangnan_debug(self, task, manager, config_updater):
        if manager.active:
            toast(t('Gui.JiangnanDebug.Busy'), color='warn')
            return False
        try:
            command = debug_command(task, config_updater.read_file(manager.config_name))
        except ValueError:
            toast(t('Gui.JiangnanDebug.InvalidTask'), color='error')
            return False
        if not manager.start(command):
            toast(t('Gui.JiangnanDebug.Busy'), color='warn')
            return False
        toast(t('Gui.JiangnanDebug.Started', t(f'Task.{task}.name')), color='success')
        return True

    @use_scope("menu", clear=True)
    def dev_set_menu(self) -> None:
        self.init_menu(collapse_menu=False, name="Develop")

        put_button(
            label=t("Gui.MenuDevelop.HomePage"),
            onclick=self.show,
            color="menu",
        ).style(f"--menu-HomePage--")

        # put_button(
        #     label=t("Gui.MenuDevelop.Translate"),
        #     onclick=self.dev_translate,
        #     color="menu",
        # ).style(f"--menu-Translate--")

        put_button(
            label=t("Gui.MenuDevelop.Update"),
            onclick=self.dev_update,
            color="menu",
        ).style(f"--menu-Update--")

        put_button(
            label=t("Gui.MenuDevelop.Remote"),
            onclick=self.dev_remote,
            color="menu",
        ).style(f"--menu-Remote--")

        put_button(
            label=t("Gui.MenuDevelop.Utils"),
            onclick=self.dev_utils,
            color="menu",
        ).style(f"--menu-Utils--")

    def dev_translate(self) -> None:
        go_app("translate", new_window=True)
        lang.TRANSLATE_MODE = True
        self.show()

    @use_scope("content", clear=True)
    def dev_update(self) -> None:
        self.init_menu(name="Update")
        self.set_title(t("Gui.MenuDevelop.Update"))

        if State.restart_event is None:
            put_warning(t("Gui.Update.DisabledWarn"))

        put_row(
            content=[put_scope("updater_loading"), None, put_scope("updater_state")],
            size="auto .25rem 1fr",
        )

        put_scope("updater_btn")
        put_scope("updater_info")

        def update_table():
            with use_scope("updater_info", clear=True):
                local_commit = updater.get_commit(short_sha1=True)
                upstream_commit = updater.get_commit(
                    f"origin/{updater.Branch}", short_sha1=True
                )
                put_table(
                    [
                        [t("Gui.Update.Local"), *local_commit],
                        [t("Gui.Update.Upstream"), *upstream_commit],
                    ],
                    header=[
                        "",
                        "SHA1",
                        t("Gui.Update.Author"),
                        t("Gui.Update.Time"),
                        t("Gui.Update.Message"),
                    ],
                )
            with use_scope("updater_detail", clear=True):
                put_text(t("Gui.Update.DetailedHistory"))
                history = updater.get_commit(
                    f"origin/{updater.Branch}", n=20, short_sha1=True
                )
                put_table(
                    [commit for commit in history],
                    header=[
                        "SHA1",
                        t("Gui.Update.Author"),
                        t("Gui.Update.Time"),
                        t("Gui.Update.Message"),
                    ],
                )

        def u(state):
            if state == -1:
                return
            clear("updater_loading")
            clear("updater_state")
            clear("updater_btn")
            if state == 0:
                put_loading("border", "secondary", "updater_loading").style(
                    "--loading-border-fill--"
                )
                put_text(t("Gui.Update.UpToDate"), scope="updater_state")
                put_button(
                    t("Gui.Button.CheckUpdate"),
                    onclick=updater.check_update,
                    color="info",
                    scope="updater_btn",
                )
                update_table()
            elif state == 1:
                put_loading("grow", "success", "updater_loading").style(
                    "--loading-grow--"
                )
                put_text(t("Gui.Update.HaveUpdate"), scope="updater_state")
                put_button(
                    t("Gui.Button.ClickToUpdate"),
                    onclick=updater.run_update,
                    color="success",
                    scope="updater_btn",
                )
                update_table()
            elif state == "checking":
                put_loading("border", "primary", "updater_loading").style(
                    "--loading-border--"
                )
                put_text(t("Gui.Update.UpdateChecking"), scope="updater_state")
            elif state == "failed":
                put_loading("grow", "danger", "updater_loading").style(
                    "--loading-grow--"
                )
                put_text(t("Gui.Update.UpdateFailed"), scope="updater_state")
                put_button(
                    t("Gui.Button.RetryUpdate"),
                    onclick=updater.run_update,
                    color="primary",
                    scope="updater_btn",
                )
            elif state == "start":
                put_loading("border", "primary", "updater_loading").style(
                    "--loading-border--"
                )
                put_text(t("Gui.Update.UpdateStart"), scope="updater_state")
                put_button(
                    t("Gui.Button.CancelUpdate"),
                    onclick=updater.cancel,
                    color="danger",
                    scope="updater_btn",
                )
            elif state == "wait":
                put_loading("border", "primary", "updater_loading").style(
                    "--loading-border--"
                )
                put_text(t("Gui.Update.UpdateWait"), scope="updater_state")
                put_button(
                    t("Gui.Button.CancelUpdate"),
                    onclick=updater.cancel,
                    color="danger",
                    scope="updater_btn",
                )
            elif state == "run update":
                put_loading("border", "primary", "updater_loading").style(
                    "--loading-border--"
                )
                put_text(t("Gui.Update.UpdateRun"), scope="updater_state")
                put_button(
                    t("Gui.Button.CancelUpdate"),
                    onclick=updater.cancel,
                    color="danger",
                    scope="updater_btn",
                    disabled=True,
                )
            elif state == "reload":
                put_loading("grow", "success", "updater_loading").style(
                    "--loading-grow--"
                )
                put_text(t("Gui.Update.UpdateSuccess"), scope="updater_state")
                update_table()
            elif state == "finish":
                put_loading("grow", "success", "updater_loading").style(
                    "--loading-grow--"
                )
                put_text(t("Gui.Update.UpdateFinish"), scope="updater_state")
                update_table()
            elif state == "cancel":
                put_loading("border", "danger", "updater_loading").style(
                    "--loading-border--"
                )
                put_text(t("Gui.Update.UpdateCancel"), scope="updater_state")
                put_button(
                    t("Gui.Button.CancelUpdate"),
                    onclick=updater.cancel,
                    color="danger",
                    scope="updater_btn",
                    disabled=True,
                )
            else:
                put_text(
                    "Something went wrong, please contact develops",
                    scope="updater_state",
                )
                put_text(f"state: {state}", scope="updater_state")

        updater_switch = Switch(
            status=u, get_state=lambda: updater.state, name="updater"
        )

        update_table()
        self.task_handler.add(updater_switch.g(), delay=0.5, pending_delete=True)

        updater.check_update()

    @use_scope("content", clear=True)
    def dev_utils(self) -> None:
        self.init_menu(name="Utils")
        self.set_title(t("Gui.MenuDevelop.Utils"))
        put_button(label="Raise exception", onclick=raise_exception)

        def _force_restart():
            if State.restart_event is not None:
                toast("jnalsa will restart in 3 seconds", duration=0, color="error")
                clearup()
                State.restart_event.set()
            else:
                toast("Reload not enabled", color="error")

        put_button(label="Force restart", onclick=_force_restart)

    @use_scope("content", clear=True)
    def dev_remote(self) -> None:
        self.init_menu(name="Remote")
        self.set_title(t("Gui.MenuDevelop.Remote"))
        put_row(
            content=[put_scope("remote_loading"), None, put_scope("remote_state")],
            size="auto .25rem 1fr",
        )
        put_scope("remote_info")

        def u(state):
            if state == -1:
                return
            clear("remote_loading")
            clear("remote_state")
            clear("remote_info")
            if state in (1, 2):
                put_loading("grow", "success", "remote_loading").style(
                    "--loading-grow--"
                )
                put_text(t("Gui.Remote.Running"), scope="remote_state")
                put_text(t("Gui.Remote.EntryPoint"), scope="remote_info")
                entrypoint = RemoteAccess.get_entry_point()
                if entrypoint:
                    if State.electron:  # Prevent click into url in electron client
                        put_text(entrypoint, scope="remote_info").style(
                            "text-decoration-line: underline"
                        )
                    else:
                        put_link(name=entrypoint, url=entrypoint, scope="remote_info")
                else:
                    put_text("Loading...", scope="remote_info")
            elif state in (0, 3):
                put_loading("border", "secondary", "remote_loading").style(
                    "--loading-border-fill--"
                )
                if (
                        State.deploy_config.EnableRemoteAccess
                        and State.deploy_config.Password
                ):
                    put_text(t("Gui.Remote.NotRunning"), scope="remote_state")
                else:
                    put_text(t("Gui.Remote.NotEnable"), scope="remote_state")
                put_text(t("Gui.Remote.ConfigureHint"), scope="remote_info")
                url = "http://app.azurlane.cloud" + (
                    "" if State.deploy_config.Language.startswith("zh") else "/en.html"
                )
                put_html(
                    f'<a href="{url}" target="_blank">{url}</a>', scope="remote_info"
                )
                if state == 3:
                    put_warning(
                        t("Gui.Remote.SSHNotInstall"),
                        closable=False,
                        scope="remote_info",
                    )

        remote_switch = Switch(
            status=u, get_state=RemoteAccess.get_state, name="remote"
        )

        self.task_handler.add(remote_switch.g(), delay=1, pending_delete=True)

    def ui_develop(self) -> None:
        if not self.is_mobile:
            self.show()
            return
        self.init_aside(name="Home")
        self.set_title(t("Gui.Aside.Home"))
        self.dev_set_menu()
        self.alas_name = ""
        if hasattr(self, "alas"):
            del self.alas
        self.state_switch.switch()

    def ui_alas(self, config_name: str) -> None:
        if config_name == self.alas_name:
            self.expand_menu()
            return
        self.init_aside(name=config_name)
        clear("content")
        self.alas_name = config_name
        self.alas_mod = get_config_mod(config_name)
        self.alas = ProcessManager.get_manager(config_name)
        self.alas_config = load_config(config_name)
        self.state_switch.switch()
        self.initial()
        self.alas_overview()

    def ui_add_alas(self) -> None:
        with popup(t("Gui.AddAlas.PopupTitle")) as s:

            def add():
                name = pin["AddAlas_name"]
                origin = pin["AddAlas_copyfrom"]

                err = instance_name_error(name, alas_instance())
                if err:
                    clear(s)
                    put(name, origin)
                    label = 'FileExist' if err == 'NameExist' else err
                    put_error(t(f'Gui.AddAlas.{label}'), scope=s)
                    return

                r = load_config(origin).read_file(origin)
                State.config_updater.write_file(name, r, get_config_mod(origin))
                self.set_aside()
                self.active_button("aside", self.alas_name)
                close_popup()

            def put(name=None, origin=None):
                put_input(
                    name="AddAlas_name",
                    label=t("Gui.AddAlas.NewName"),
                    value=name or next_instance_name(alas_instance()),
                    scope=s,
                )
                put_select(
                    name="AddAlas_copyfrom",
                    label=t("Gui.AddAlas.CopyFrom"),
                    options=alas_template() + alas_instance(),
                    value=origin or "template-alas",
                    scope=s,
                )
                put_buttons(
                    buttons=[
                        {"label": t("Gui.AddAlas.Confirm"), "value": "confirm"},
                        {"label": t("Gui.AddAlas.Manage"), "value": "manage"},
                    ],
                    onclick=[
                        add,
                        lambda: go_app("manage", new_window=False),
                    ],
                    scope=s,
                )

            put()

    def show(self) -> None:
        self._show()
        put_html(f'<button type="button" class="jn-home" aria-label="jnalsa"><i class="jn-art" data-art="州府" aria-hidden="true"></i><span>jnalsa</span></button>',
                 scope='jn-brand').onclick(self.expand_menu if self.is_mobile else self.alas_overview)
        if alas_instance():
            return
        self.load_home = True
        self.set_aside()
        self.init_aside(name="Home")
        self.dev_set_menu()
        self.init_menu(name="HomePage")
        self.alas_name = ""
        if hasattr(self, "alas"):
            del self.alas
        self.set_status(0)

        def set_language(l):
            lang.set_language(l)
            self.show()

        def set_theme(t):
            self.set_theme(t)
            run_js("location.reload()")

        with use_scope("content"):
            put_text("Select your language / 选择语言").style("text-align: center")
            put_buttons(
                [
                    {"label": "简体中文", "value": "zh-CN"},
                    {"label": "繁體中文", "value": "zh-TW"},
                    {"label": "English", "value": "en-US"},
                    {"label": "日本語", "value": "ja-JP"},
                ],
                onclick=lambda l: set_language(l),
            ).style("text-align: center")
            put_text("Change theme / 更改主题").style("text-align: center")
            put_buttons(
                [
                    {"label": "Light", "value": "default", "color": "light"},
                    {"label": "Dark", "value": "dark", "color": "dark"},
                ],
                onclick=lambda t: set_theme(t),
            ).style("text-align: center")

            # show something
            put_markdown(
                """
            jnalsa is free and open source. If you paid for jnalsa, please request a refund.
            jnalsa 是一款免费开源软件，如果你在任何渠道付费购买了 jnalsa，请退款。
            Project repository 项目地址：`https://github.com/jiezhimeng/jnalsa`
            Based on 基于 [AzurLaneAutoScript](https://github.com/LmeSzinc/AzurLaneAutoScript) · GPLv3
            """
            ).style("text-align: center")

        if lang.TRANSLATE_MODE:
            lang.reload()

            def _disable():
                lang.TRANSLATE_MODE = False
                self.show()

            toast(
                _t("Gui.Toast.DisableTranslateMode"),
                duration=0,
                position="right",
                onclick=_disable,
            )

    def run(self) -> None:
        # setup gui
        set_env(title="jnalsa · 运行看板", output_animation=False)
        add_css(filepath_css("alas"))
        if self.is_mobile:
            add_css(filepath_css("alas-mobile"))
        else:
            add_css(filepath_css("alas-pc"))

        if self.theme == "dark":
            add_css(filepath_css("dark-alas"))
        else:
            add_css(filepath_css("light-alas"))

        # The dashboard has its own artwork. The landing page uses the legacy sprite.
        if not alas_instance():
            add_css(filepath_css("jiangnan-art"))
        add_css(filepath_css("jiangnan"))

        # Auto refresh when lost connection
        # [For develop] Disable by run `reload=0` in console
        run_js(
            """
        reload = 1;
        WebIO._state.CurrentSession.on_session_close(
            ()=>{
                setTimeout(
                    ()=>{
                        if (reload == 1){
                            location.reload();
                        }
                    }, 4000
                )
            }
        );
        """
        )

        # A single instance has no choice to restore. Avoid blocking UI startup on a WebSocket reply.
        aside = get_localstorage("aside") if len(alas_instance()) > 1 else None
        self.show()
        if alas_instance():
            run_js("""const cover=document.createElement('style');
            cover.textContent='body:has(#pywebio-scope-overview) #pywebio-scope-ROOT{visibility:hidden}body:has(#jn-host){overflow:hidden}';
            document.head.append(cover);""")

        visibility_state_switch = Switch(
            status={
                True: [
                    lambda: self.__setattr__("visible", True),
                    lambda: self.alas_update_overview_task()
                    if self.page == "Overview"
                    else 0,
                    lambda: self.task_handler._task.__setattr__("delay", 15),
                ],
                False: [
                    lambda: self.__setattr__("visible", False),
                    lambda: self.task_handler._task.__setattr__("delay", 1),
                ],
            },
            get_state=get_window_visibility_state,
            name="visibility_state",
        )

        def goto_update():
            self.ui_develop()
            self.dev_update()

        update_switch = Switch(
            status={
                1: lambda: toast(
                    t("Gui.Toast.ClickToUpdate"),
                    duration=0,
                    position="right",
                    color="success",
                    onclick=goto_update,
                )
            },
            get_state=lambda: updater.state,
            name="update_state",
        )

        self.task_handler.add(self.state_switch.g(), 2)
        if not alas_instance():
            self.task_handler.add(self.set_aside_status, 2)
        self.task_handler.add(visibility_state_switch.g(), 15)
        if State.deploy_config.AutoUpdate:
            self.task_handler.add(update_switch.g(), 1)
        self.task_handler.start()

        # Return to previous page
        instances = alas_instance()
        if instances:
            self.ui_alas(aside if aside in instances else instances[0])


def app_manage():
    def _import():
        resp = file_upload(
            label=t("Gui.AppManage.Import"),
            placeholder=t("Gui.Text.ChooseFile"),
            help_text=t("Gui.AppManage.OverrideWarning"),
            accept=".json",
            required=False,
            max_size="1M",
        )

        if resp is None:
            return

        file: bytes = resp["content"]
        file_name: str = resp["filename"]

        if IS_ON_PHONE_CLOUD:
            config_name = mod_name = "alas"
        elif len(file_name.split(".")) == 2:
            config_name, _ = file_name.split(".")
            mod_name = "alas"
        else:
            config_name, mod_name, _ = file_name.rsplit(".", maxsplit=2)

        config = unpack_profile(json.loads(file.decode(encoding="utf-8-sig")))
        State.config_updater.write_file(config_name, config, mod_name)
        toast(t("Gui.AppManage.ImportSuccess"), color="success")

        _show_table()

    def _export(config_name: str):
        mod_name = get_config_mod(config_name)
        if mod_name == "alas":
            filename = f"{config_name}.json"
        else:
            filename = f"{config_name}.{mod_name}.json"
        profile = read_file(filepath_config(config_name, mod_name))
        download(filename, json.dumps(profile, ensure_ascii=False, indent=2).encode("utf8"))

    def _new():
        def validate(s: str):
            err = instance_name_error(s, alas_instance())
            return t(f'Gui.AppManage.{err}') if err else None

        resp = input_group(
            label=t("Gui.AppManage.TitleNew"),
            inputs=[
                input(
                    label=t("Gui.AppManage.NewName"),
                    name="config_name",
                    value=next_instance_name(alas_instance()),
                    validate=validate,
                ),
                select(
                    label=t("Gui.AppManage.CopyFrom"),
                    name="copy_from",
                    options=alas_template() + alas_instance(),
                    value="template-alas",
                ),
            ],
            cancelable=True,
        )

        if resp is None:
            return

        config_name = resp["config_name"]
        origin = resp["copy_from"]

        r = load_config(origin).read_file(origin)
        State.config_updater.write_file(config_name, r, get_config_mod(origin))
        toast(t("Gui.AppManage.NewSuccess"), color="success")
        _show_table()

    def _show_table():
        clear("config_table")
        put_table(
            tdata=[
                (
                    name,
                    get_config_mod(name),
                    put_buttons(
                        buttons=[
                            {"label": t("Gui.AppManage.Export"), "value": name},
                            # {
                            #     "label": t("Gui.AppManage.Delete"),
                            #     "value": name,
                            #     "disabled": True,
                            #     "color": "danger",
                            # },
                        ],
                        onclick=[
                            partial(_export, name),
                            # partial(_delete, name),
                        ],
                        group=True,
                        small=True,
                    ),
                )
                for name in alas_instance()
            ],
            header=[
                t("Gui.AppManage.Name"),
                t("Gui.AppManage.Mod"),
                t("Gui.AppManage.Actions"),
            ],
            scope="config_table",
        )

    set_env(title="jnalsa", output_animation=False)
    run_js("$('head').append('<style>.footer{display:none}</style>')")

    put_html(f"<h2>{t('Gui.AppManage.PageTitle')}</h2>")
    put_scope("config_table")
    put_buttons(
        buttons=[
            {
                "label": t("Gui.AppManage.New"),
                "value": "new",
                "disabled": IS_ON_PHONE_CLOUD,
            },
            {"label": t("Gui.AppManage.Import"), "value": "import"},
            {"label": t("Gui.AppManage.Back"), "value": "back"},
        ],
        onclick=[
            (lambda: None) if IS_ON_PHONE_CLOUD else _new,
            _import,
            partial(go_app, "index", new_window=False),
        ],
    )
    _show_table()


def debug():
    """For interactive python.
    $ python3
    >>> from module.webui.app import *
    >>> debug()
    >>>
    """
    startup()
    AlasGUI().run()


def startup():
    State.init()
    lang.reload()
    updater.event = State.manager.Event()
    if State.deploy_config.AutoUpdate and updater.delay > 0:
        task_handler.add(updater.check_update, updater.delay)
    if State.deploy_config.AutoUpdate:
        task_handler.add(updater.schedule_update(), 86400)
    task_handler.start()
    if (
            State.deploy_config.EnableRemoteAccess
            and State.deploy_config.Password is not None
    ):
        task_handler.add(RemoteAccess.keep_ssh_alive(), 60)


def clearup():
    """
    Notice: Ensure run it before uvicorn reload app,
    all process will NOT EXIT after close electron app.
    """
    logger.info("Start clearup")
    RemoteAccess.kill_ssh_process()
    for alas in ProcessManager._processes.values():
        alas.stop(reason='webui_shutdown')
    State.clearup()
    task_handler.stop()
    logger.info("Alas closed.")


def app():
    parser = argparse.ArgumentParser(description="Alas web service")
    parser.add_argument(
        "-k", "--key", type=str, help="Password of alas. No password by default"
    )
    parser.add_argument(
        "--cdn",
        action="store_true",
        help="Use jsdelivr cdn for pywebio static files (css, js). Self host cdn by default.",
    )
    parser.add_argument(
        "--run",
        nargs="+",
        type=str,
        help="Run alas by config names on startup",
    )
    args, _ = parser.parse_known_args()

    # Apply config
    AlasGUI.set_theme(theme=State.deploy_config.Theme)
    lang.LANG = State.deploy_config.Language
    key = args.key or State.deploy_config.Password
    cdn = args.cdn if args.cdn else State.deploy_config.CDN
    runs = None
    if args.run:
        runs = args.run
    elif State.deploy_config.Run:
        # TODO: refactor poor_yaml_read() to support list
        tmp = State.deploy_config.Run.split(",")
        runs = [l.strip(" ['\"]") for l in tmp if len(l)]
    instances: List[str] = runs

    logger.hr("Webui configs")
    logger.attr("Theme", State.deploy_config.Theme)
    logger.attr("Language", lang.LANG)
    logger.attr("Password", True if key else False)
    logger.attr("CDN", cdn)
    logger.attr("IS_ON_PHONE_CLOUD", IS_ON_PHONE_CLOUD)

    from deploy.atomic import atomic_failure_cleanup
    atomic_failure_cleanup('./config')

    def index():
        if key is not None and not login(key):
            logger.warning(f"{info.user_ip} login failed.")
            time.sleep(1.5)
            run_js("location.reload();")
            return
        gui = AlasGUI()
        local.gui = gui
        gui.run()

    def manage():
        if key is not None and not login(key):
            logger.warning(f"{info.user_ip} login failed.")
            time.sleep(1.5)
            run_js("location.reload();")
            return
        app_manage()

    app = asgi_app(
        applications=[index, manage],
        cdn=cdn,
        static_dir=None,
        debug=True,
        on_startup=[
            startup,
            lambda: ProcessManager.restart_processes(
                instances=instances, ev=updater.event
            ),
        ],
        on_shutdown=[clearup],
    )

    return app
