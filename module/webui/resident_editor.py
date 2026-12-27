"""Person-first editor for global resident permissions."""
from pathlib import Path
from uuid import uuid4

from pywebio.io_ctrl import output_register_callback
from pywebio.output import put_html, put_text
from pywebio.session import run_js

from module.jiangnan.production.city_production import JiangnanCityProduction
from module.jiangnan.production.multi_product_production import JiangnanMultiProductProduction
from module.jiangnan.residents.resident_reservation import (
    ACTIVITIES, RESERVATION_TASK, format_resident_rules, global_rules_text, parse_resident_rules, product_key,
)
from module.logger import logger


def editor_data(config):
    labels = {key: names[0] for key, names in ACTIVITIES.items()}
    labels['production'] = '全部生产设施'
    facilities = {task: name for name, task, _ in JiangnanCityProduction._facility_definitions()}
    labels.update(facilities)
    products = {}
    for task, facility in JiangnanMultiProductProduction.TASK_FACILITIES.items():
        products[task] = []
        for product in JiangnanMultiProductProduction.FACILITY_PRODUCTS[facility]:
            key = product_key(task, product)
            labels[key] = f'{facility} · {product}'
            products[task].append(key)
    catalog = [key for key in ACTIVITIES if key != 'production']
    people = {}
    blocked = []
    for name, allowed in parse_resident_rules(global_rules_text(config)).items():
        if 'blocked' in allowed:
            blocked.append(name)
            allowed = allowed - {'blocked'}
        if not allowed.issubset(labels):
            raise ValueError(f'{name} 有未知设施')
        people[name] = sorted(allowed)
    return dict(labels=labels, catalog=catalog, people=people, products=products,
                blocked=blocked, facilities=list(facilities))


def encode_rules(people, labels, blocked=()):
    if not set(blocked).issubset(people):
        raise ValueError('无效禁用名单')
    rules = {}
    for name, allowed in people.items():
        if list(parse_resident_rules(name + ':')) != [name]:
            raise ValueError('无效人物')
        if not isinstance(allowed, list) or not set(allowed).issubset(labels):
            raise ValueError('无效项目')
        rules[name] = set(allowed)
        if name in blocked:
            rules[name].add('blocked')
    return format_resident_rules(rules)


def put_resident_editor(config, instance, updater):
    uid = 'residents-' + uuid4().hex
    baseline = global_rules_text(config)
    try:
        data = editor_data(config)
    except ValueError as exc:
        put_text(f'人物规则读取失败，已保留原配置。{exc}', scope='groups')
        return

    def save(payload):
        nonlocal baseline
        error = ''
        try:
            updated = encode_rules(payload['people'], data['labels'], payload['blocked'])
            with updater.file_lock(instance):
                current = updater.read_file(instance)
                if global_rules_text(current) != baseline:
                    error = '其他窗口已修改规则，请重新打开本页'
                else:
                    settings = current.setdefault(RESERVATION_TASK, {})
                    for key in list(settings):
                        if key.startswith('reserved_'):
                            del settings[key]
                    settings['reserved_global'] = {'Rules': updated}
                    updater.write_file(instance, current)
                    if global_rules_text(updater.read_file(instance)) != updated:
                        raise ValueError('Resident rules readback mismatch')
                    baseline = updated
        except Exception as exc:
            logger.exception(exc)
            error = '保存失败，请检查日志后重试'
        run_js('document.getElementById(uid)?.finishSave(error)', uid=uid, error=error)

    put_html(f'<div id="{uid}" class="jn-residents"></div>', scope='groups')
    run_js(Path('assets/gui/js/resident-editor.js').read_text(encoding='utf8'),
           uid=uid, callback_id=output_register_callback(save, serial_mode=True), **data)
