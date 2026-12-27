"""Reconcile external starts on normal city visits without assuming their output."""
from datetime import datetime, timedelta


class ExternalActivity:
    def __init__(self, started):
        from module.jiangnan.support.city_visit import CityVisit
        self.visit = CityVisit()
        self.started = started
        self.worker_checks = set()
        self.attempts = set()
        self.city = None
        self.city_at = datetime.min
        self.priorities = {}
        self.planned_at = datetime.min
        self.dock_checked = False
        self.ningbo_workers_until = datetime.min
        self.songjiang_workers_until = datetime.min
        self.wake = {'JiangnanDockHarvest'}

    def note_city(self, city):
        self.city = city
        self.city_at = datetime.now()

    def visit_bonus(self, city, now):
        # Only breaks close calls between already-due cities. Never skip navigation checks.
        minutes = 0
        if self.city == city and now - self.city_at < timedelta(minutes=5):
            minutes += 8
        if now - self.planned_at < timedelta(minutes=10):
            minutes += 6 * min(1., self.priorities.get(city, 0))
        return timedelta(minutes=minutes)

    def prepare(self, config):
        # Adjust only this scheduler's view, after config clock aggregation.
        for owner in self.wake:
            scheduler = config.data.get(owner, {}).get('Scheduler', {})
            target = scheduler.get('NextRun')
            if scheduler.get('Enable') and isinstance(target, datetime) and target > self.started:
                scheduler['NextRun'] = self.started

        # Only postpone ordinary production. Preserve individual due clocks
        # so current stock determines the band when the residents return.
        now = datetime.now()
        for task, release in (
            ('JiangnanNingbofuProduction', self.ningbo_workers_until),
            ('JiangnanSongjiangfuProduction', self.songjiang_workers_until),
        ):
            scheduler = config.data.get(task, {}).get('Scheduler', {})
            target = scheduler.get('NextRun')
            if scheduler.get('Enable') and isinstance(target, datetime) and target < release and now < release:
                scheduler['NextRun'] = release

    def check_workers(self, city_key):
        if city_key in self.worker_checks:
            return False
        self.worker_checks.add(city_key)
        return True

    def attempted(self, city_key, task):
        self.attempts.add((city_key, task))

    def mark(self, city_key, buildings, task):
        """Compare old clocks with the panel once after a scheduler restart."""
        if (city_key, task) in self.attempts:
            return False
        for record in buildings.values():
            if record.get('state') == 'upgrading':
                continue
            try:
                updated = datetime.fromisoformat(str(record.get('updated_at')))
            except ValueError:
                updated = datetime.min
            if updated < self.started - timedelta(minutes=5):
                record['needs_live_check'] = True
        return any(record.get('needs_live_check') for record in buildings.values())
