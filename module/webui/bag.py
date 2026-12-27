from datetime import date, timedelta
from pathlib import Path
from uuid import uuid4

from pywebio.io_ctrl import output_register_callback
from pywebio.output import put_html
from pywebio.session import run_js

from module.jiangnan.storage import bag


def show_bag(gui):
    profile = gui.alas_name
    uid = 'bag-' + uuid4().hex
    put_html(f'<div id="{uid}"></div>', scope='groups')
    signature = None

    def current():
        return gui.page == 'JiangnanBagScan' and gui.alas_name == profile

    def select(day):
        if not current():
            return
        try:
            snapshot = bag.load(profile, day) if day else None
        except (ValueError, OSError):
            snapshot = None
        run_js('document.getElementById(uid)?.showDay(day, snapshot)',
               uid=uid, day=day, snapshot=snapshot)

    def edit(payload):
        if not current():
            return
        updated = None
        if (isinstance(payload, dict) and isinstance(payload.get('key'), str)
                and payload.get('action') in ('pin', 'unpin', 'place', 'remove')):
            try:
                updated = bag.sync_tracking(profile, payload['action'], payload['key'],
                                            payload.get('before'))
            except (OSError, ValueError):
                pass
        run_js('document.getElementById(uid)?.saved(updated)', uid=uid, updated=updated)

    def refresh():
        nonlocal signature
        if not current():
            return
        days = bag.history(profile)
        today = date.today()
        balances = bag.balances(profile, today)
        if (today, days, balances) != signature:
            week = [(today - timedelta(days=n)).isoformat() for n in reversed(range(7))]
            series = bag.trends(profile)
            run_js('document.getElementById(uid)?.setDates(days, series, prefs, week, balances)',
                   uid=uid, days=days, week=week, series=series, prefs=bag.sync_tracking(profile),
                   balances=balances)
            signature = today, days, balances
            select(days[0] if days else None)

    run_js(Path('assets/gui/js/bag.js').read_text(encoding='utf8'),
           uid=uid, callback_id=output_register_callback(select, serial_mode=True),
           edit_id=output_register_callback(edit, serial_mode=True))
    refresh()
    gui.task_handler.add(refresh, 5, True)
