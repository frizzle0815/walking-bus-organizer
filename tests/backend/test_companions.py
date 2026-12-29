from datetime import datetime, timedelta
from unittest.mock import patch

from app import db
from app.models import (Companion, CompanionCustomSchedule, CompanionSchedule, SchoolHoliday, WalkingBus,
                        WalkingBusOverride)

from .bus_case import BusCase
from .support import capture_sql


class CompanionTests(BusCase):
    def test_companion_roster(self):
        monday = datetime(2026, 12, 28).date()
        people = [Companion(walking_bus_id=73, name=str(i), monday=i == 0, is_substitute=i == 1)
                  for i in range(20)]
        db.session.add_all(people)
        db.session.flush()
        holiday = SchoolHoliday(start_date=monday + timedelta(weeks=4),
                                end_date=monday + timedelta(weeks=4, days=1),
                                name='Ferien', last_update=monday)
        db.session.add_all([
            holiday,
            WalkingBusOverride(walking_bus_id=73, date=holiday.end_date, is_active=True, reason='Extra'),
            CompanionCustomSchedule(walking_bus_id=73, companion=people[2], pattern_type='custom',
                                    weekday=2, interval_weeks=2, start_date=monday),
            CompanionSchedule(walking_bus_id=73, companion=people[0], date=monday,
                              is_scheduled=False, is_manual_override=True),
            CompanionSchedule(walking_bus_id=73, companion=people[1], date=monday,
                              is_scheduled=True, is_manual_override=True),
        ])
        db.session.commit()


        url = '/api/companions/roster'
        with patch('app.routes.companions.get_current_date', return_value=monday + timedelta(days=2)):
            with capture_sql() as queries:
                first = self.client.get(url).json
            self.assertLessEqual(len(queries), 10)
            days = first['days']
            self.assertEqual(len(days), 28)
            self.assertEqual(days[0]['date'], '2026-12-28')
            self.assertEqual(first['nextStart'], '2027-01-25')
            self.assertEqual(len(first['companions']), 20)
            custom = next(c for c in first['companions'] if c['name'] == '2')['customSchedules']
            self.assertEqual(custom[0]['interval_weeks'], 2)
            self.assertEqual([c['name'] for c in days[0]['companions']], ['1'])
            self.assertTrue(days[0]['companions'][0]['is_manual'])
            self.assertEqual(days[7]['companions'][0]['name'], '0')
            self.assertEqual(days[2]['companions'][0]['name'], '2')
            self.assertEqual(days[9]['companions'], [])

        extra = self.client.get(url, query_string=dict(weeks=1, start=first['nextStart'])).json
        self.assertNotIn('companions', extra)
        self.assertEqual(len(extra['days']), 7)
        self.assertEqual(extra['days'][0]['date'], first['nextStart'])
        self.assertEqual(extra['days'][0]['reasonType'], 'HOLIDAY')
        self.assertEqual(extra['days'][0]['companions'], [])
        self.assertTrue(extra['days'][1]['isActive'])
        self.assertEqual(extra['days'][1]['reasonType'], 'MANUAL_OVERRIDE')
        self.assertEqual(extra['days'][2]['companions'][0]['name'], '2')
        self.assertEqual(extra['nextStart'], '2027-02-01')

    def test_roster_includes_new_companion_and_updated_settings(self):
        created = self.client.post('/api/companions', json={'name': 'Lena'})
        self.assertEqual(created.status_code, 200)
        person_id = created.json['id']


        saved = self.client.post('/api/walking-bus-settings', json={'min_companions': 3})
        self.assertEqual(saved.status_code, 200)
        roster = self.client.get('/api/companions/roster').json
        self.assertEqual(roster['minCompanions'], 3)
        self.assertIn((person_id, 'Lena'), [(c['id'], c['name']) for c in roster['companions']])

    @patch('app.routes.companions.get_current_date', return_value=datetime(2027, 3, 1).date())
    def test_daily_companion_selection(self, clock):
        day = clock.return_value
        bus_id = 73
        regular = Companion(walking_bus_id=bus_id, name='Anna', monday=True)
        alternating = Companion(walking_bus_id=bus_id, name='Julia')
        substitute = Companion(walking_bus_id=bus_id, name='Ben', is_substitute=True)
        other_bus = WalkingBus(name='Anderer Bus', password='pw')
        foreign = Companion(walking_bus=other_bus, name='Extern')
        rule = CompanionCustomSchedule(walking_bus_id=bus_id, companion=alternating,
                                       pattern_type='custom', interval_weeks=2, weekday=0, start_date=day)
        db.session.add_all([regular, alternating, substitute, foreign, rule])
        db.session.commit()

        url = '/api/companions/roster'
        target = url + '/' + day.isoformat()
        planned = [regular.id, alternating.id]
        selected = [substitute.id, alternating.id]
        updates = dict(ids=selected, previousIds=planned, plannedIds=planned)
        self.assertEqual(self.client.put(target, json=updates).status_code, 200)
        days = self.client.get(url).json['days']
        self.assertCountEqual(days[0]['plannedIds'], planned)
        self.assertCountEqual([c['id'] for c in days[0]['companions']], selected)
        with patch('app.routes.live.get_current_time', return_value=self.now.replace(year=2027, month=3, day=1)):
            live = self.client.get('/api/live-state').json['days'][day.isoformat()]
        for view in (days[0], live):
            self.assertEqual({c['id']: c['is_cover'] for c in view['companions']},
                             {substitute.id: True, alternating.id: False})
        self.assertEqual(days[7]['plannedIds'], [regular.id])
        self.assertCountEqual(days[14]['plannedIds'], planned)
        self.assertEqual(CompanionSchedule.query.filter_by(date=day, walking_bus_id=bus_id).count(), 2)

        # Eine parallele Änderung darf beim Speichern nicht überschrieben werden.
        self.assertEqual(self.client.put(target, json=updates).status_code, 409)
        restore = dict(ids=planned, previousIds=selected, plannedIds=planned)
        for ids in ([foreign.id], [regular.id, regular.id], [True], 'invalid'):
            self.assertEqual(self.client.put(target, json=dict(restore, ids=ids)).status_code, 400)
        self.assertEqual(self.client.put(target, json=restore).status_code, 200)
        self.assertFalse(CompanionSchedule.query.filter_by(date=day, walking_bus_id=bus_id).count())
        self.assertCountEqual([c['id'] for c in self.client.get(url).json['days'][0]['companions']], planned)
        clock.return_value = day + timedelta(days=1)
        self.assertEqual(self.client.put(target, json=updates).status_code, 409)

    @patch('app.routes.companions.get_current_date', return_value=datetime(2027, 3, 1).date())
    def test_companion_profile_and_rules_are_atomic(self, clock):
        url = '/api/companions'
        first = dict(weekday=0, interval_weeks=2, start_date='2027-03-01', end_date='2027-03-15')
        second = dict(weekday=3, interval_weeks=1, start_date='2027-03-01')
        created = self.client.post(url, json=dict(name='Lena', customSchedules=[first, second]))
        self.assertEqual(created.status_code, 200)
        person_id = created.json['id']
        target = f'{url}/{person_id}'

        def profile():
            roster = self.client.get(url + '/roster').json
            return next(person for person in roster['companions'] if person['id'] == person_id)

        initial = profile()
        self.assertEqual(len(initial['customSchedules']), 2)
        self.assertEqual(initial['customSchedules'][0]['start_date'], '2027-03-01')
        changed = dict(name='Lea', previous=initial)
        for invalid in [dict(first, interval_weeks=0), dict(first, weekday=7), dict(first, start_date=''),
                        dict(first, end_date='2027-02-01'), dict(first, id=999999), None]:
            bad = dict(changed, customSchedules=[second, invalid])
            self.assertEqual(self.client.put(target, json=bad).status_code, 400)
            self.assertEqual(profile(), initial)
        rule = dict(initial['customSchedules'][0], interval_weeks=3)
        self.assertEqual(self.client.put(target, json=dict(changed, customSchedules=[rule])).status_code, 200)
        updated = profile()
        self.assertEqual(updated['name'], 'Lea')
        self.assertEqual(len(updated['customSchedules']), 1)
        self.assertEqual(updated['customSchedules'][0]['id'], rule['id'])
        self.assertEqual(updated['customSchedules'][0]['interval_weeks'], 3)
        switch = dict(previous=initial, is_substitute=True, customSchedules=[])
        self.assertEqual(self.client.put(target, json=switch).status_code, 409)
        switch['previous'] = updated
        self.assertEqual(self.client.put(target, json=switch).status_code, 200)
        self.assertTrue(profile()['is_substitute'])
        self.assertFalse(profile()['customSchedules'])

    @patch('app.routes.companions.get_current_date', return_value=datetime(2027, 3, 1).date())
    def test_companion_selection_rejects_cancelled_bus(self, clock):
        cancelled = WalkingBusOverride(walking_bus_id=73, date=clock.return_value,
                                       is_active=False, reason='Sturm')
        db.session.add(cancelled)
        db.session.commit()
        data = dict(ids=[], previousIds=[], plannedIds=[])
        response = self.client.put('/api/companions/roster/2027-03-01', json=data)
        self.assertEqual(response.status_code, 409)

    def test_invalid_roster_range(self):
        for params in ('weeks=0', 'weeks=13', 'weeks=x', 'start=invalid', 'start=2027-01-26'):
            with self.subTest(params=params):
                self.assertEqual(self.client.get('/api/companions/roster?' + params).status_code, 400)
