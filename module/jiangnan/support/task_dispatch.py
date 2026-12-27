"""Shared runners for families whose task IDs already have a registry."""
from functools import lru_cache, partial

from inflection import underscore


def _run_configured(runner, task, config, device):
    return runner(config=config, device=device, task_name=task).run()


def _run_station(task, config, device):
    from module.jiangnan.post_station.workflow import station_runner

    return station_runner(task, config, device).run()


@lru_cache(maxsize=1)
def grouped_task_runners():
    from module.jiangnan.production.city_production import JiangnanCityProduction
    from module.jiangnan.production.multi_product_production import JiangnanMultiProductProduction
    from module.jiangnan.post_station.cities import STATIONS
    from module.jiangnan.production.production import JiangnanProduction

    groups = (
        (JiangnanCityProduction.TASK_TO_CITY_KEY, JiangnanCityProduction),
        (JiangnanProduction.TASK_FACILITIES, JiangnanProduction),
        (JiangnanMultiProductProduction.TASK_FACILITIES, JiangnanMultiProductProduction),
    )
    runners = {underscore(task): partial(_run_configured, runner, task)
               for tasks, runner in groups for task in tasks}
    runners.update({underscore(task): partial(_run_station, task) for task in STATIONS})
    return runners
