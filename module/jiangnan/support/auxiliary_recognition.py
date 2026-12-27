"""Recognition shared by one-shot actions and the scan scheduler."""

from datetime import datetime, timedelta

from module.jiangnan.logistics.transport import JiangnanTransportStatus
from module.jiangnan.support.auxiliary_schedule import RETRY, TARGETS, record_scan_result
from module.jiangnan.core.city import JiangnanCity
from module.jiangnan.core.city_metadata import (
    CITY_KEY_TO_NAME,
    CITY_KEY_TO_PRODUCTION_TASK,
)
from module.jiangnan.production.city_production import JiangnanCityProduction
from module.jiangnan.recognition.resource_layout import allocation_layout_page
from module.jiangnan.logistics.warehouse import JiangnanWarehouse
from module.logger import logger


WAITING_FOR_DOCK_COLLECTION = object()


def _recognize_city_layout(config, device):
    runner = JiangnanCity(config=config, device=device)
    if not runner.goto_city_list():
        return False

    observed, _ = runner.refresh_city_list_layout()
    runner.ui_goto_main()
    return observed is not None


def _recognize_warehouse_layout(config, device):
    runner = JiangnanWarehouse(config=config, device=device)
    runner.scan_inventory(
        return_main=True,
        learn_layout=True,
    )
    return runner.warehouse_layout_saved


def _recognize_allocation_layout(config, device, city_key):
    source = CITY_KEY_TO_NAME[city_key]
    runner = JiangnanTransportStatus(config=config, device=device)
    try:
        if not runner.open_transport(source):
            if runner.last_error == 'dock_unrepaired':
                runner.resource_layout.replace_status(
                    allocation_layout_page(source), '码头未修复'
                )
                logger.info(
                    f'Allocation auxiliary information updated: '
                    f'city={source}, status=码头未修复'
                )
                return True
            if runner.last_error == 'no_idle_slot':
                if runner.last_source_has_arrivals:
                    return WAITING_FOR_DOCK_COLLECTION
                source_match = getattr(runner, 'last_source_city_match', None)
                if source_match is None:
                    return False
                slots = runner.inspect_slots(source_match)
                if any(status == 'arrived' for status, _, _ in slots):
                    return WAITING_FOR_DOCK_COLLECTION
                remaining = [duration for status, duration, _ in slots
                             if status == 'transporting' and duration is not None]
                if remaining:
                    return min(RETRY, min(remaining) + timedelta(minutes=1))
            return False
        destinations = [
            city for city in CITY_KEY_TO_NAME.values() if city != source
        ]
        opened = False
        for destination in destinations:
            if runner.choose_destination(destination):
                opened = True
                break
            device.screenshot()
            if not runner.is_destination_page():
                break
        if not opened:
            logger.warning(
                f'Unable to open allocation resources for {source}'
            )
            return False
        return runner.scan_local_resource_layout(source)
    finally:
        JiangnanCity(config=config, device=device).ui_goto_main()


def _recognize_production_layout(config, device, city_key, enable_city_task=False):
    city = CITY_KEY_TO_NAME[city_key]
    task = CITY_KEY_TO_PRODUCTION_TASK[city_key]
    runner = JiangnanCityProduction(
        config=config,
        device=device,
        task_name=task,
    )
    try:
        if not runner.switch_city(city):
            return False
        result = runner._scan_production_layout(enable_city_task=enable_city_task)
        return result is not None
    finally:
        runner._restore_unfiltered_search()
        runner.ui_goto_main()


def _recognize(config, device, kind, target, enable_city_task):
    if kind == 'city':
        return _recognize_city_layout(config, device)
    if kind == 'warehouse':
        return _recognize_warehouse_layout(config, device)
    if kind == 'allocation':
        return _recognize_allocation_layout(config, device, target)
    return _recognize_production_layout(config, device, target, enable_city_task)


def scan_auxiliary_target(config, device, kind, target, enable_city_task=False, scheduled_cycle=None):
    if target not in TARGETS.get(kind, ()):
        raise ValueError(f'Unknown Jiangnan auxiliary scan: {kind}/{target}')
    logger.hr(f'JIANGNAN AUXILIARY RECOGNITION: {kind}/{target}', level=0)
    success = False
    waiting_for_collection = False
    waiting_for_transport = False
    retry_delay = RETRY
    try:
        # Use the city navigator so a scan starting inside a shop can
        # dismiss its foreground panel and exit instead of repeating BACK.
        if JiangnanCity(config=config, device=device).ensure_ready():
            result = _recognize(config, device, kind, target, enable_city_task)
            waiting_for_collection = result is WAITING_FOR_DOCK_COLLECTION
            waiting_for_transport = isinstance(result, timedelta)
            if waiting_for_collection:
                retry_delay = timedelta(minutes=5)
            elif waiting_for_transport:
                retry_delay = result
            success = bool(result) and not (waiting_for_collection or waiting_for_transport)
        return success
    finally:
        finished_at = datetime.now().replace(microsecond=0)
        retry_at = record_scan_result(
            config.modified, kind, target, success, finished_at, scheduled_cycle,
            retry_delay=retry_delay,
        )
        if success:
            logger.info(f'Auxiliary scan finished: {kind}/{target}')
        elif waiting_for_collection:
            logger.info(f'Auxiliary scan deferred while arrived cargo awaits collection: {target}; retry after {retry_at}')
        elif waiting_for_transport:
            logger.info(f'Auxiliary scan deferred while transport slots are occupied: {target}; retry after {retry_at}')
        else:
            logger.warning(f'Auxiliary scan failed: {kind}/{target}; retry after {retry_at}')
        config.update()


def run_auxiliary_recognition(config_name, kind, target):
    from alas import AzurLaneAutoScript

    app = AzurLaneAutoScript(config_name=config_name)
    return scan_auxiliary_target(app.config, app.device, kind, target, enable_city_task=True)


def run_auxiliary_batch(config_name, kinds):
    from alas import AzurLaneAutoScript

    app = AzurLaneAutoScript(config_name=config_name)
    success = True
    for kind in kinds:
        for target in TARGETS[kind]:
            app.device.stuck_record_clear()
            app.device.click_record_clear()
            if not scan_auxiliary_target(app.config, app.device, kind, target):
                success = False
    return success
