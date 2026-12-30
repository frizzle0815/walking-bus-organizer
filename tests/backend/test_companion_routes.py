from datetime import datetime, time
from unittest.mock import patch

from app import db
from app.models import Companion, CompanionSchedule, Station, WalkingBus
from .bus_case import BusCase


class CompanionRouteTests(BusCase):
    url = '/api/companions'
    roster = url + '/roster'
    monday = roster + '/2027-03-01'

    def setUp(self):
        super().setUp()
        now = self.now.replace(year=2027, month=3, day=1)
        for key, value in [('companions.get_current_date', now.date()), ('live.get_current_time', now)]:
            clock = patch('app.routes.' + key, return_value=value)
            clock.start()
            self.addCleanup(clock.stop)
        db.session.get(Station, 73).arrival_time = time(7, 10)
        db.session.add_all([
            Station(id=74, walking_bus_id=73, name='Kirche', position=1, arrival_time=time(7, 20)),
            Station(id=75, walking_bus_id=73, name='Markt', position=2, arrival_time=time(7, 30)),
        ])
        db.session.commit()

    def create(self, name='Anna', **fields):
        response = self.client.post(self.url, json=dict(name=name, **fields))
        self.assertEqual(response.status_code, 200)
        return response.json['id']

    def test_fixed_days_and_alternating_rules(self):
        weekly = {'monday': {'from': 74}, 'tuesday': {'to': 75}}
        rule = dict(weekday=2, interval_weeks=2)
        self.create(monday=True, tuesday=True, weeklyRoutes=weekly, customSchedules=[
            dict(rule, start_date='2027-03-01', route={'from': 74, 'to': 75}),
            dict(rule, start_date='2027-03-08', route={'to': 74}),
        ])
        roster = self.client.get(self.roster).json
        self.assertEqual([s['id'] for s in roster['stations']], [73, 74, 75])
        self.assertEqual(roster['companions'][0]['weeklyRoutes'], weekly)
        days = roster['days']
        self.assertEqual([days[i]['companions'][0]['route'] for i in [0, 1, 2, 7, 9]],
                         [{'from': 74}, {'to': 75}, {'from': 74, 'to': 75}, {'from': 74}, {'to': 74}])

    def test_override_full_route_conflict_cover_and_restore(self):
        db.session.get(WalkingBus, 73).min_companions = 2
        a = self.create(monday=True, weeklyRoutes={'monday': {'from': 74}})
        b = self.create('Ben', is_substitute=True, weeklyRoutes={'spring': {'to': 74}})
        planned = {str(a): {'from': 74}}
        data = dict(ids=[a, b], previousIds=[a], plannedIds=[a], previousRoutes=planned,
                    plannedRoutes=planned, routes={str(a): {}, str(b): {'to': 75}})
        self.assertEqual(self.client.put(self.monday, json=data).status_code, 200)
        snapshot = self.client.get('/api/live-state').json
        today = snapshot['days']['2027-03-01']
        self.assertFalse(today['companionsWarning'])
        self.assertEqual(snapshot['week'][0]['companions_count'], 2)
        people = {p['id']: p for p in today['companions']}
        self.assertNotIn('route', people[a])
        self.assertFalse(people[a]['is_cover'])
        self.assertTrue(people[b]['is_cover'])
        self.assertEqual(people[b]['route'], {'to': 75})
        restore = dict(data, previousIds=[a, b], ids=[a], routes=planned)
        self.assertEqual(self.client.put(self.monday, json=restore).status_code, 409)
        restore['previousRoutes'] = {str(b): {'to': 75}}
        self.assertEqual(self.client.put(self.monday, json=restore).status_code, 200)
        self.assertEqual(CompanionSchedule.query.count(), 0)
        self.assertEqual(self.client.get(self.roster).json['days'][0]['companions'][0]['route'], {'from': 74})

    def test_route_change_does_not_assign_removed_weekday(self):
        a = self.create(monday=True)
        data = dict(ids=[a], previousIds=[a], plannedIds=[a], routes={str(a): {'from': 74}})
        self.assertEqual(self.client.put(self.monday, json=data).status_code, 200)
        days = self.client.get(self.roster).json['days']
        self.assertEqual(days[0]['companions'][0]['route'], {'from': 74})
        self.assertNotIn('route', days[7]['companions'][0])
        self.assertEqual(self.client.put(f'{self.url}/{a}', json={'monday': False}).status_code, 200)
        self.assertEqual(self.client.get(self.roster).json['days'][0]['companions'], [])

    def test_station_changes_and_invalid_routes(self):
        db.session.add(Station(id=76, walking_bus=WalkingBus(name='Fremd', password='pw'), name='Extern'))
        db.session.commit()
        for route in [{'to': 73}, {'from': 75, 'to': 74}, {'from': 74, 'to': 74},
                      {'from': 76}, {'to': True}, {'to': '74'}, {'invalid': 74}, None]:
            body = dict(name='Anna', monday=True, weeklyRoutes={'monday': route})
            self.assertEqual(self.client.post(self.url, json=body).status_code, 400)
        self.assertEqual(Companion.query.count(), 0)
        a = self.create(monday=True, tuesday=True, weeklyRoutes={
            'monday': {'from': 74, 'to': 75}, 'tuesday': {'from': 74}})
        order = dict(before=[73, 74, 75], after=[73, 75, 74])
        self.assertEqual(self.client.put('/api/stations/order', json=order).status_code, 200)
        self.assertEqual(db.session.get(Companion, a).weekly_routes, {'tuesday': {'from': 74}})
        self.assertEqual(self.client.delete('/api/stations/74').status_code, 200)
        self.assertIsNone(db.session.get(Companion, a).weekly_routes)
