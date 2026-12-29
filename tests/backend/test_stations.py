from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest.mock import patch

from app import db, WEEKDAY_MAPPING
from app.models import CalendarStatus, Participant, Station

from .bus_case import BusCase
from .support import capture_sql


class StationTests(BusCase):
    def setUp(self):
        super().setUp()
        db.session.add_all([Station(id=i, walking_bus_id=73, name=str(i), position=i)
                            for i in (74, 75)])
        db.session.flush()
        db.session.add_all([
            Participant(id=201, station_id=74, walking_bus_id=73, name='Zoe', position=0),
            Participant(id=202, station_id=74, walking_bus_id=73, name='Bert', position=5),
            Participant(id=203, station_id=74, walking_bus_id=73, name='Anton', position=5),
            Participant(id=204, station_id=75, walking_bus_id=73, name='Karl', position=1),
            Participant(id=205, station_id=None, walking_bus_id=73, name='Mia', position=0),
        ])
        db.session.commit()

    def test_station_times_follow_positions_and_reject_stale_changes(self):
        url = '/api/stations'
        order = url + '/order'
        before = [73, 74, 75]
        snapshot = dict(before=before, after=before, beforeTimes=[None, None, None])

        times = ['07:20', '07:25', '07:30']
        for invalid in [None, '', '25:01', '07:20', '07:19', '07:30']:
            data = dict(snapshot, times=['07:20', invalid, '07:30'])
            self.assertEqual(self.client.put(order, json=data).status_code, 400)
        self.assertEqual(self.client.put(order, json=dict(snapshot, times=times)).status_code, 200)
        self.assertEqual(self.client.put(order, json=dict(snapshot, times=times)).status_code, 409)
        for t in ['', '07:19', '07:20', '07:30', '07:31']:
            self.assertEqual(self.client.put(url + '/74', json=dict(arrival_time=t)).status_code, 400)
        data = dict(before=before, beforeTimes=times, after=[75, 73, 74])
        self.assertEqual(self.client.put(order, json=data).status_code, 200)
        self.assertEqual(self.client.put(order, json=data).status_code, 409)
        stations = self.client.get(url).json
        self.assertEqual([s['id'] for s in stations], data['after'])
        self.assertEqual([s['arrival_time'] for s in stations], times)
        self.assertEqual(stations[0]['participants'][0]['id'], 204)
        insert = dict(name='Zugstieg', position=1, arrival_time='07:25')
        self.assertEqual(self.client.post(url, json=insert).status_code, 400)
        created = self.client.post(url, json=dict(insert, arrival_time='07:22'))
        self.assertEqual(created.status_code, 200)
        self.assertEqual([s['arrival_time'] for s in self.client.get(url).json],
                         ['07:20', '07:22', '07:25', '07:30'])

    def test_weekday_changes_do_not_rewrite_finished_trip(self):
        today = self.now.date()
        key = WEEKDAY_MAPPING[today.weekday()]
        db.session.add(CalendarStatus(walking_bus_id=73, participant_id=201, date=today,
                                      status=True, attendance=True, is_manual_override=False))
        db.session.commit()
        with patch('app.routes.participants.get_current_time', return_value=self.now.replace(hour=12)):
            for pid in (201, 202):
                self.assertEqual(self.client.put(f'/api/participants/{pid}', json={key: False}).status_code, 200)
                entries = CalendarStatus.query.filter_by(participant_id=pid)
                self.assertTrue(entries.filter_by(date=today).one().status)
                self.assertFalse(entries.filter_by(date=today + timedelta(days=7)).one().status)
        self.assertTrue(CalendarStatus.query.filter_by(participant_id=201, date=today).one().attendance)

    def test_participant_edit_keeps_calendar_exceptions_and_station_order(self):
        today = self.now.date()
        weekday = WEEKDAY_MAPPING[today.weekday()]
        other_day = WEEKDAY_MAPPING[(today.weekday() + 1) % 7]
        url = '/api/participants'
        new = self.client.post(url, json={'name': 'Aaron', 'station_id': 74, weekday: False})
        self.assertEqual(new.status_code, 200)
        self.assertFalse(new.json['status_today'])
        db.session.add(CalendarStatus(walking_bus_id=73, participant_id=201, date=today+timedelta(days=7),
                                      status=True, is_manual_override=True))
        db.session.commit()
        data = {'name': 'A', 'previous_station_id': 74, 'station_id': 75, weekday: False, other_day: False}
        self.redis.reset_mock()
        self.assertEqual(self.client.put(url + '/201', json=data).status_code, 200)
        self.redis.publish.assert_called_once()
        self.assertEqual(self.client.put(url + '/201', json=data).status_code, 409)
        states = {c.date: c.status for c in CalendarStatus.query.filter_by(participant_id=201)}
        self.assertTrue(states[today+timedelta(days=7)])
        self.assertFalse(states[today+timedelta(days=14)])
        self.assertFalse(states[today+timedelta(days=1)])
        people = {s['id']: [p['id'] for p in s['participants']] for s in self.client.get('/api/stations').json}
        self.assertEqual(people[74], [202, 203, new.json['id']])
        self.assertEqual(people[75], [204, 201])

    def test_unassigned_is_not_a_manual_destination(self):
        url = '/api/participants'
        self.assertEqual(self.client.post(url, json=dict(name='Anna', station_id=None)).status_code, 400)
        self.assertEqual(self.client.put(url + '/204', json=dict(station_id=None)).status_code, 400)
        swap = [dict(id=75, before=[204], after=[205]),
                dict(id=None, before=[205], after=[204])]
        self.assertEqual(self.client.put(url + '/order', json=swap).status_code, 400)
        self.assertEqual(db.session.get(Participant, 204).station_id, 75)
        self.assertIsNone(db.session.get(Participant, 205).station_id)

    def test_station_deletion_preserves_children_for_reassignment(self):
        self.assertEqual(self.client.delete('/api/stations/74').status_code, 200)

        def ids():
            return {s['id']: [p['id'] for p in s['participants']]
                    for s in self.client.get('/api/stations?admin=1').json}

        self.assertCountEqual(ids()['unassigned'], [201, 202, 203, 205])
        url = '/api/participants/201'
        self.assertEqual(self.client.put(url, json=dict(name='Zoe')).status_code, 400)
        data = dict(station_id=75, previous_station_id=None)
        self.assertEqual(self.client.put(url, json=data).status_code, 200)
        result = ids()
        self.assertEqual(result[75], [204, 201])
        self.assertCountEqual(result['unassigned'], [202, 203, 205])

    def test_participant_order(self):
        def ids(stations):
            return {s['id']: [p['id'] for p in s['participants']] for s in stations}

        with capture_sql() as queries:
            initial = ids(self.client.get('/api/stations?admin=1').json)
        self.assertLessEqual(len(queries), 6)
        self.assertEqual(initial[74], [201, 202, 203])
        self.assertEqual(initial['unassigned'], [205])
        self.assertEqual(self.client.delete('/api/participants/202').status_code, 200)
        created = self.client.post('/api/participants', json=dict(name='Anna', station_id=74, position=0)).json
        self.assertEqual(created['position'], 6)
        before = [201, 203, created['id']]
        self.assertEqual(ids(self.client.get('/api/stations').json)[74], before)

        self.redis.reset_mock()
        url = '/api/participants/order'
        move = [dict(id=74, before=before, after=[created['id'], 201]),
                dict(id=75, before=[204], after=[203, 204])]
        self.assertEqual(self.client.put(url, json=move).status_code, 200)
        self.redis.publish.assert_called_once()
        self.assertEqual(self.client.put(url, json=move).status_code, 409)
        self.assertEqual(self.client.put(url, json=[dict(id=75, before=[203, 204], after=[204])]).status_code, 400)
        self.assertEqual(self.client.put(url, json=[dict(id=75, before=[203, 204], after=[203, 203])]).status_code, 400)
        self.assertEqual(self.client.put(url, json=[dict(id=9999, before=[], after=[])]).status_code, 404)
        self.redis.publish.assert_called_once()

        self.assertEqual(self.client.put(url, json=[
            dict(id=None, before=[205], after=[]),
            dict(id=75, before=[203, 204], after=[204, 205, 203])
        ]).status_code, 200)
        self.assertEqual(self.client.put('/api/participants/205', json=dict(name='Zara')).status_code, 200)
        admin = self.client.get('/api/stations?admin=1').json
        self.assertEqual(ids(admin)[74], [created['id'], 201])
        self.assertEqual(ids(admin)[75], [204, 205, 203])
        self.assertEqual(ids(admin), ids(self.client.get('/api/live-state').json['stations']))
        for station in admin:
            if station['id'] in (74, 75):
                self.assertEqual([p['position'] for p in station['participants']],
                                 list(range(len(station['participants']))))

    def test_concurrent_participant_order(self):
        if db.engine.dialect.name != 'postgresql':
            self.skipTest('Requires PostgreSQL row locks')
        barrier = Barrier(2)
        def append(name):
            client = self.make_client()
            barrier.wait(timeout=5)
            return client.post('/api/participants', json=dict(name=name, station_id=74)).json['position']

        def reorder(after):
            client = self.make_client()
            barrier.wait(timeout=5)
            return client.put('/api/participants/order',
                              json=[dict(id=75, before=[204, 205], after=after)]).status_code

        self.client.put('/api/participants/order', json=[
            dict(id=None, before=[205], after=[]), dict(id=75, before=[204], after=[204, 205])])
        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sorted(pool.map(append, ['Ben', 'Ada'])), [6, 7])
            self.assertEqual(sorted(pool.map(reorder, [[205, 204], [205, 204]])), [200, 409])

    def test_participant_weekday_respects_manual_changes(self):
        today = self.now.date()
        db.session.add(CalendarStatus(walking_bus_id=73, participant_id=201, date=today,
                                      status=True, is_manual_override=True))
        db.session.commit()
        day = WEEKDAY_MAPPING[today.weekday()]
        with patch('app.routes.participants.get_current_date', return_value=today):
            result = self.client.put('/api/update-future-entries',
                                     json=dict(participant_id=201, day=day, status=False))
        self.assertEqual(result.status_code, 200)
        self.redis.publish.assert_called_once()
        self.assertFalse(getattr(db.session.get(Participant, 201), day))
        entries = CalendarStatus.query.filter_by(participant_id=201).order_by(CalendarStatus.date).all()
        self.assertEqual(len(entries), 13)
        self.assertTrue(entries[0].status)
        self.assertFalse(any(e.status for e in entries[1:]))
