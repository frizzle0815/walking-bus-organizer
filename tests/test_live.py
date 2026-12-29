import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, time, timedelta, timezone
from threading import Barrier
from unittest.mock import MagicMock, Mock, patch

from flask import Flask
from requests import HTTPError
from sqlalchemy import event

from app import auth, db, TIMEZONE, WEEKDAY_MAPPING
from app.models import (CalendarStatus, Companion, CompanionCustomSchedule, CompanionSchedule,
                        DailyNote, Participant, SchoolHoliday, Station, WalkingBus, WalkingBusOverride,
                        WalkingBusSchedule, Weather, WeatherCalculation)
from app.services.weather_service import WeatherService


class LiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        env = patch.dict(os.environ, WALKING_BUSES='73:Test:pw', REDIS_URL='redis://localhost:6379',
                         VAPID_KEY_STORAGE=tmp.name + '/keys.json',
                         OPENWEATHER_API_KEY='test', WEATHER_LAT='51', WEATHER_LON='7',
                         WEATHER_UPDATE_INTERVAL_MINUTES='1')
        env.start()
        cls.addClassCleanup(env.stop)
        from app.routes import bp
        cls.app = Flask('app')
        cls.app.config.update(TESTING=True, SECRET_KEY=auth.SECRET_KEY,
                              SQLALCHEMY_DATABASE_URI=os.getenv('TEST_TOKEN_DB', 'sqlite://'))
        db.init_app(cls.app)
        cls.app.register_blueprint(bp)
        with cls.app.app_context():
            db.create_all()
            bus = WalkingBus(id=73, name='Test', password='pw')
            station = Station(id=73, walking_bus=bus, name='Start')
            schedule = WalkingBusSchedule(walking_bus=bus)
            for weekday in WEEKDAY_MAPPING.values():
                setattr(schedule, weekday, True)
            db.session.add_all([bus, station, schedule])
            db.session.add_all([Participant(id=i, walking_bus=bus, station=station, name=str(i))
                                for i in range(100, 130)])
            db.session.commit()

    def setUp(self):
        ctx = self.app.app_context()
        ctx.push()
        self.addCleanup(ctx.pop)
        self.token = auth.create_auth_token(73, auth.get_consistent_hash('pw'))['token']
        self.client = self.make_client()
        self.now = datetime.now(TIMEZONE).replace(hour=7, minute=25)
        self.date = self.now.date().isoformat()
        for module in ('live', 'participants', 'companions', 'weather', 'pwa', 'notifications'):
            clock = patch(f'app.routes.{module}.get_current_time', return_value=self.now)
            clock.start()
            self.addCleanup(clock.stop)
        self.redis = MagicMock()
        for module in ('common', 'live', 'schedule', 'notifications'):
            redis = patch(f'app.routes.{module}.redis_client', self.redis)
            redis.start()
            self.addCleanup(redis.stop)

    def make_client(self):
        client = self.app.test_client()
        client.set_cookie('auth_token', self.token)
        return client

    def test_login_after_logout_with_one_bus(self):
        self.assertEqual(self.client.get('/logout').status_code, 200)
        html = self.client.get('/login').text
        self.assertIn('id="loginForm"', html)
        self.assertNotIn('name="walking_bus"', html)
        self.assertIn('name="password"', html)
        self.assertTrue(self.client.post('/login', data={'password': 'pw'}).json['success'])
        self.assertTrue(self.client.get('/api/check-auth-cookie').json['authenticated'])

        with patch.dict(os.environ, WALKING_BUSES=''):
            self.assertNotIn('id="loginForm"', self.client.get('/login').text)

    def test_pwa_start_shows_the_login_landscape_without_menu(self):
        response = self.client.get('/pwa-login/Example123')
        self.assertTrue(response.cache_control.no_store)
        self.assertIn('class="login-bus"', response.text)
        self.assertIn('js/pwa-login.js', response.text)
        self.assertNotIn('id="app-menu"', response.text)
        self.assertNotIn('id="install-hint"', response.text)

    def test_login_pages_use_the_menu_version_without_navigation(self):
        from app.routes import app_cache
        with patch.object(app_cache, 'APP_VERSION', 'v1.07b'):
            for path in ['/login', '/temp-login/expired']:
                with self.subTest(path=path):
                    html = self.client.get(path).text
                    self.assertIn('v1.07b', html)
                    self.assertIn('https://github.com/frizzle0815/walking-bus-organizer', html)
                    self.assertNotIn('unknown', html)
                    self.assertNotIn('id="app-menu"', html)
                    self.assertNotIn('id="install-hint"', html)
        self.assertIn('Mit Passwort anmelden', html)
        self.assertEqual(self.client.get('/temp-login/expired', headers={'Accept': 'application/json'}).status_code, 401)

    @patch('app.services.cleanup_service.get_current_date', return_value=datetime(2027, 1, 15).date())
    def test_cleanup_keeps_today_future_and_ongoing_periods(self, clock):
        from app.services.cleanup_service import cleanup_past_days, weather_day_start
        today = clock.return_value
        first = today.replace(day=1)
        previous = first - timedelta(days=1)
        yesterday, tomorrow = today - timedelta(days=1), today + timedelta(days=1)
        midnight = weather_day_start(today)
        for day in [yesterday, today, tomorrow]:
            db.session.add_all([
                CalendarStatus(walking_bus_id=73, date=day, participant_id=100, status=True,
                               attendance=True, is_manual_override=True),
                DailyNote(walking_bus_id=73, date=day, note='Test'),
                WalkingBusOverride(walking_bus_id=73, date=day, is_active=False, reason='Test'),
                WeatherCalculation(walking_bus_id=73, date=day),
                SchoolHoliday(start_date=yesterday, end_date=day, name='Test', last_update=today),
            ])
        for day in (previous, first):
            db.session.add_all([
                DailyNote(walking_bus_id=73, date=day, note='Monatswechsel'),
                WalkingBusOverride(walking_bus_id=73, date=day, is_active=True, reason='Extra'),
                SchoolHoliday(start_date=previous, end_date=day, name='Test', last_update=first),
            ])
        for offset in (-1, 0, 1):
            db.session.add(Weather(timestamp=midnight + timedelta(seconds=offset), forecast_type='hourly'))
        db.session.flush()

        # Keep the global cleanup in this test's transaction.
        with patch.object(db.session, 'commit', side_effect=db.session.flush):
            counts = cleanup_past_days()
            self.assertEqual(len(counts), 6)
            self.assertTrue(all(n >= 1 for n in counts.values()), counts)
            self.assertFalse(any(cleanup_past_days().values()))
            days = self.client.get('/api/calendar/months/2027/0/1').json
        for model in (CalendarStatus, WeatherCalculation):
            dates = {row.date for row in model.query.filter_by(walking_bus_id=73)}
            self.assertEqual(dates, {today, tomorrow}, model.__name__)
        self.assertTrue(CalendarStatus.query.filter_by(participant_id=100, date=today).one().attendance)
        kept = {first, yesterday, today, tomorrow}
        for model in (DailyNote, WalkingBusOverride):
            self.assertEqual({row.date for row in model.query.filter_by(walking_bus_id=73)}, kept)
        self.assertEqual({row.end_date for row in SchoolHoliday.query.filter_by(name='Test')}, kept)
        self.assertEqual(days[0]['reason'], 'Extra')
        self.assertEqual(days[0]['note'], 'Monatswechsel')
        self.assertEqual(days[13]['reason'], 'Test')
        self.assertFalse(days[13]['is_active'])
        self.assertEqual({row.timestamp for row in Weather.query.filter_by(forecast_type='hourly')},
                         {midnight, midnight + timedelta(seconds=1)})
        clock.return_value = datetime(2027, 2, 1).date()
        with patch.object(db.session, 'commit', side_effect=db.session.flush):
            cleanup_past_days()
        for model in (DailyNote, WalkingBusOverride):
            self.assertFalse(model.query.filter_by(walking_bus_id=73).count())
        self.assertFalse(SchoolHoliday.query.filter_by(name='Test').count())
        db.session.rollback()

    def test_roster_cleanup_across_new_year(self):
        from app.services.cleanup_service import cleanup_companion_schedules, cleanup_past_days
        monday = datetime(2026, 12, 28).date()
        previous = monday - timedelta(days=1)
        tuesday, wednesday, thursday, sunday, following = [
            monday + timedelta(days=n) for n in (1, 2, 3, 6, 7)]
        person = Companion(id=772, walking_bus_id=73, name='Test', is_substitute=True)
        regular = Companion(walking_bus_id=73, name='Regulär', monday=True)
        db.session.add_all([
            person, regular,
            CompanionSchedule(walking_bus_id=73, companion=regular, date=monday,
                              is_scheduled=False, is_manual_override=True),
            DailyNote(walking_bus_id=73, date=previous, note='Vorwoche'),
            DailyNote(walking_bus_id=73, date=monday, note='Warnweste'),
            DailyNote(walking_bus_id=73, date=sunday, note='Januar'),
            WalkingBusOverride(walking_bus_id=73, date=wednesday, is_active=False, reason='Sturm'),
            SchoolHoliday(start_date=thursday, end_date=thursday, name='Ferien', last_update=sunday),
        ])
        for day in (previous, monday, sunday, following):
            db.session.add(CompanionSchedule(walking_bus_id=73, companion=person, date=day,
                                             is_scheduled=True, is_manual_override=True))
        for end in (previous, tuesday, None):
            db.session.add(CompanionCustomSchedule(walking_bus_id=73, companion=person,
                           pattern_type='weekly', weekday=1 if end else 4,
                           start_date=previous - timedelta(days=7), end_date=end))
        db.session.flush()
        assignments = CompanionSchedule.query.filter_by(companion_id=772)
        plans = CompanionCustomSchedule.query.filter_by(companion_id=772)
        with patch.object(db.session, 'commit', side_effect=db.session.flush), \
                patch('app.services.cleanup_service.get_current_date', return_value=sunday) as clock, \
                patch('app.routes.companions.get_current_date', return_value=sunday):
            cleanup_past_days()
            self.assertEqual(assignments.count(), 4)
            cleanup_companion_schedules()
            self.assertEqual({a.date for a in assignments}, {monday, sunday, following})
            self.assertEqual({p.end_date for p in plans}, {tuesday, None})
            self.assertFalse(any(cleanup_companion_schedules().values()))
            roster = self.client.get('/api/companions/roster').json
            days = roster['days']
            self.assertEqual(days[0]['date'], monday.isoformat())
            self.assertEqual(days[0]['note'], 'Warnweste')
            self.assertEqual(days[6]['note'], 'Januar')
            self.assertFalse(DailyNote.query.filter_by(walking_bus_id=73, date=previous).count())
            self.assertEqual([c['name'] for c in days[0]['companions']], ['Test'])
            self.assertTrue(days[0]['companions'][0]['is_manual'])
            self.assertEqual(days[1]['companions'][0]['name'], 'Test')
            self.assertEqual(days[2]['reasonInfo']['reason'], 'Sturm')
            self.assertEqual(days[3]['reasonType'], 'HOLIDAY')
            self.assertEqual(days[8]['companions'], [])
            card = next(c for c in roster['companions'] if c['id'] == 772)
            self.assertEqual([p['weekday'] for p in card['customSchedules']], [4])
            self.assertEqual([p['weekday'] for p in self.client.get(
                '/api/companions/772/custom-schedules').json], [4])

            clock.return_value = following
            cleanup_companion_schedules()
            cleanup_past_days()
            self.assertEqual([a.date for a in assignments], [following])
            self.assertEqual([p.end_date for p in plans], [None])
            self.assertFalse(DailyNote.query.filter_by(walking_bus_id=73, date=monday).count())
            self.assertEqual(DailyNote.query.filter_by(walking_bus_id=73, date=sunday).one().note, 'Januar')
            self.assertFalse(WalkingBusOverride.query.filter_by(date=wednesday).count())
            self.assertFalse(SchoolHoliday.query.filter_by(end_date=thursday).count())
        db.session.rollback()

    def test_retained_plan_does_not_block_explicit_companion_deletion(self):
        person = Companion(walking_bus_id=73, name='Test')
        db.session.add(CompanionCustomSchedule(
            walking_bus_id=73, companion=person, pattern_type='weekly', weekday=0,
            start_date=self.now.date() - timedelta(days=14), end_date=self.now.date() - timedelta(days=1)))
        db.session.flush()
        person_id = person.id
        with patch.object(db.session, 'commit', side_effect=db.session.flush):
            self.assertEqual(self.client.delete(f'/api/companions/{person_id}').status_code, 200)
            self.assertFalse(CompanionCustomSchedule.query.filter_by(companion_id=person_id).count())
        db.session.rollback()

    def test_weather_cleanup_uses_local_midnight_on_dst_changes(self):
        from zoneinfo import ZoneInfo
        from app.services.cleanup_service import weather_day_start
        with patch('app.services.cleanup_service.TIMEZONE', ZoneInfo('Europe/Berlin')):
            self.assertEqual(weather_day_start(datetime(2027, 3, 28).date()), datetime(2027, 3, 27, 23))
            self.assertEqual(weather_day_start(datetime(2027, 10, 31).date()), datetime(2027, 10, 30, 22))

    def test_closed_days_cannot_be_recreated(self):
        past = (self.now.date() - timedelta(days=1)).isoformat()
        for path, data in [
            ('/api/daily-note', dict(note='Test')),
            ('/api/walking-bus-override', dict(reason='Test')),
            ('/api/companions/schedule', dict(companion_id=1, action='add')),
        ]:
            with self.subTest(path=path):
                self.assertEqual(self.client.post(path, json=dict(date=past, **data)).status_code, 409)

    def test_snapshot_and_conflict(self):
        queries = []
        def count(conn, cursor, statement, *args):
            if statement.startswith('SELECT'):
                queries.append(statement)
        event.listen(db.engine, 'before_cursor_execute', count)
        try:
            snapshot = self.client.get('/api/live-state').json
        finally:
            event.remove(db.engine, 'before_cursor_execute', count)
        self.assertEqual(len(snapshot['stations'][0]['participants']), 30)
        self.assertEqual(len(snapshot['days']), 6)
        self.assertEqual([day['date'] for day in snapshot['week']], [
            (self.now.date() + timedelta(days=i)).isoformat() for i in range(6)
        ])
        self.assertEqual(set(snapshot['days']), {day['date'] for day in snapshot['week']})
        self.assertLessEqual(len(queries), 16)
        url = '/api/attendance/101'
        payload = dict(date=self.date, version=0, attendance=True)
        self.assertTrue(self.client.patch(url, json=payload).json['attendance'])
        self.assertTrue(self.client.patch(url, json=payload).json['attendance'])
        self.redis.publish.assert_called_once()
        self.assertEqual(self.redis.publish.call_args.args[0], 'walking_bus_73_updates')
        self.assertEqual(self.client.patch(url, json={**payload, 'attendance': False}).status_code, 409)
        self.assertEqual(self.client.patch(url, json=dict(date=self.date)).status_code, 400)
        tomorrow = (self.now.date() + timedelta(days=1)).isoformat()
        self.assertEqual(self.client.patch(url, json={**payload, 'date': tomorrow}).status_code, 409)
        current = self.client.get('/api/live-state').json['days'][self.date]
        result = self.client.post('/api/calendar-status', json=dict(
            date=self.date, participant_id=101, status=False, version=current['versions']['101']))
        self.assertFalse(result.json['attendance'])
        self.assertEqual(self.client.patch(url, json=payload).status_code, 409)

    def setup_order_stations(self):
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

        def cleanup():
            db.session.rollback()
            people = Participant.query.filter(Participant.walking_bus_id == 73,
                                              ~Participant.id.between(100, 129))
            CalendarStatus.query.filter(CalendarStatus.participant_id.in_(
                people.with_entities(Participant.id).statement)).delete(synchronize_session=False)
            people.delete()
            Station.query.filter(Station.id.in_([74, 75])).delete()
            db.session.commit()
        self.addCleanup(cleanup)

    def test_station_times_follow_positions_and_reject_stale_changes(self):
        self.setup_order_stations()
        url = '/api/stations'
        order = url + '/order'
        before = [73, 74, 75]
        snapshot = dict(before=before, after=before, beforeTimes=[None, None, None])

        def restore():
            db.session.rollback()
            first = db.session.get(Station, 73)
            first.position, first.arrival_time = 0, None
            db.session.commit()

        self.addCleanup(restore)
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
        try:
            self.assertEqual([s['arrival_time'] for s in self.client.get(url).json],
                             ['07:20', '07:22', '07:25', '07:30'])
        finally:
            self.client.delete(f"{url}/{created.json['id']}")

    def test_concurrent_schedule_edits_merge_or_reject_atomically(self):
        url = '/api/walking-bus-schedule'
        second = self.make_client()
        first_view = self.client.get(url).json
        other_view = second.get(url).json
        monday = dict(active=True, start='06:51', end='08:00')
        tuesday = dict(active=True, start='06:52', end='08:00')
        try:
            self.assertEqual(self.client.put(url, json=dict(first_view, previous=first_view,
                                                            monday=monday)).status_code, 200)
            self.assertEqual(second.put(url, json=dict(other_view, previous=other_view,
                                                       tuesday=tuesday)).status_code, 200)
            merged = dict(first_view, monday=monday, tuesday=tuesday)
            self.assertEqual(second.get(url).json, merged)
            self.redis.publish.reset_mock()
            conflict = second.put(url, json=dict(other_view, previous=other_view,
                                                  monday=tuesday, friday=tuesday))
            self.assertEqual(conflict.status_code, 409)
            self.assertIn('Montag', conflict.json['error'])
            self.assertEqual(second.put(url, json=other_view).status_code, 409)
            self.assertEqual(self.client.get(url).json, merged)
            self.redis.publish.assert_not_called()
        finally:
            self.client.put(url, json=dict(first_view, previous=self.client.get(url).json))

    def test_schedule_rejects_missing_reversed_or_equal_times(self):
        url = '/api/walking-bus-schedule'
        previous = self.client.get(url).json
        for start, end in [('07:40', '07:40'), ('07:41', '07:40'), ('', ''), ('07:40', None), ('7:aa', '08:00')]:
            data = {**previous, 'sunday': dict(active=True, start=start, end=end)}
            self.assertEqual(self.client.put(url, json=data).status_code, 400)
        self.assertEqual(self.client.get(url).json, previous)
        self.redis.publish.assert_not_called()

    def test_weekday_changes_do_not_rewrite_finished_trip(self):
        self.setup_order_stations()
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
        self.setup_order_stations()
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
        self.setup_order_stations()
        url = '/api/participants'
        self.assertEqual(self.client.post(url, json=dict(name='Anna', station_id=None)).status_code, 400)
        self.assertEqual(self.client.put(url + '/204', json=dict(station_id=None)).status_code, 400)
        swap = [dict(id=75, before=[204], after=[205]),
                dict(id=None, before=[205], after=[204])]
        self.assertEqual(self.client.put(url + '/order', json=swap).status_code, 400)
        self.assertEqual(db.session.get(Participant, 204).station_id, 75)
        self.assertIsNone(db.session.get(Participant, 205).station_id)

    def test_station_deletion_preserves_children_for_reassignment(self):
        self.setup_order_stations()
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
        self.setup_order_stations()
        def ids(stations):
            return {s['id']: [p['id'] for p in s['participants']] for s in stations}

        queries = []
        def count(conn, cursor, statement, *args):
            if statement.startswith('SELECT'):
                queries.append(statement)

        event.listen(db.engine, 'before_cursor_execute', count)
        try:
            initial = ids(self.client.get('/api/stations?admin=1').json)
        finally:
            event.remove(db.engine, 'before_cursor_execute', count)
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
        self.setup_order_stations()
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
        self.setup_order_stations()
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

    @patch('requests.get')
    def test_participant_calendar(self, get):
        today = datetime(2026, 12, 30).date()
        start = today - timedelta(days=2)
        holiday = SchoolHoliday(start_date=start - timedelta(days=1), end_date=start + timedelta(days=1),
                                name='Ferien', last_update=start)
        override = WalkingBusOverride(walking_bus_id=73, date=start, is_active=True, reason='Extra')
        entry = CalendarStatus(walking_bus_id=73, participant_id=117, date=start + timedelta(days=27),
                               status=False, revision=19, is_manual_override=True)
        db.session.add_all([holiday, override, entry])
        db.session.commit()

        def cleanup():
            for record in (entry, override, holiday):
                db.session.delete(record)
            db.session.commit()
        self.addCleanup(cleanup)
        queries = []
        def count(conn, cursor, statement, *args):
            queries.append(statement.split()[0])

        with patch('app.routes.participants.get_current_date', return_value=today), patch(
                'app.routes.participants.get_current_time', return_value=self.now.replace(hour=22)):
            event.listen(db.engine, 'before_cursor_execute', count)
            try:
                days = self.client.get('/api/calendar-data/117').json
            finally:
                event.remove(db.engine, 'before_cursor_execute', count)
        get.assert_not_called()
        self.assertLessEqual(queries.count('SELECT'), 6)
        self.assertEqual(set(queries), {'SELECT'})
        self.assertEqual(len(days), 28)
        self.assertEqual(days[0]['reason_type'], 'MANUAL_OVERRIDE')
        self.assertTrue(days[0]['is_schedule_day'])
        self.assertEqual(days[1]['reason']['short_reason'], 'Ferien')
        self.assertTrue(days[1]['is_past'])
        self.assertTrue(days[2]['is_today'])
        self.assertEqual(days[2]['reason_type'], 'TIME_PASSED')
        self.assertTrue(days[3]['status'])
        self.assertEqual(days[3]['version'], 0)
        self.assertEqual(days[-1]['date'], '2027-01-24')
        self.assertFalse(days[-1]['status'])
        self.assertEqual(days[-1]['version'], 19)
        self.assertEqual(self.client.get('/api/calendar-data/99999').status_code, 404)

    def test_holiday_warnings_in_all_plans(self):
        self.addCleanup(db.session.rollback)
        today = self.now.date()
        month = today.replace(day=1)
        SchoolHoliday.query.delete()
        calendar = f'/api/calendar/months/{month.year}/{month.month - 1}/12'
        def warnings():
            return [
                self.client.get('/api/live-state').json['days'][self.date]['holidayWarning'],
                self.client.get('/api/calendar-data/117').json[0]['holidayWarning'],
                self.client.get('/api/companions/roster').json['days'][0]['holidayWarning'],
                self.client.get(calendar).json[0]['holidayWarning'],
            ]
        for message in warnings():
            self.assertIn('nicht vollständig', message)
        # Ein erfolgreicher Abruf gilt auch für Wochen ganz ohne Feiertage.
        later = today + timedelta(days=100)
        holiday = SchoolHoliday(start_date=later, end_date=later, name='Test',
                                last_update=(month - timedelta(days=1)).replace(day=1))
        db.session.add(holiday)
        for message in warnings():
            self.assertIn('noch nicht aktualisiert', message)
        holiday.last_update = month
        self.assertEqual(warnings(), [None] * 4)
        boundary = self.client.get(f'/api/calendar/months/{month.year + 1}/{month.month - 1}/12')
        self.assertNotIn('X-Holiday-Coverage', boundary.headers)
        partial = self.client.get(f'/api/calendar/months/{month.year + 1}/{month.month % 12}/12'
                                  if month.month < 12 else f'/api/calendar/months/{month.year + 2}/0/12')
        self.assertEqual(partial.headers['X-Holiday-Coverage'], 'unknown')
        self.assertEqual(sum(bool(day.get('holidayWarning')) for day in partial.json), 1)

    def test_stale_weather_after_two_intervals(self):
        self.addCleanup(db.session.rollback)
        now = self.now.astimezone(timezone.utc).replace(tzinfo=None)
        WeatherCalculation.query.filter_by(walking_bus_id=73, date=self.now.date()).delete()
        row = WeatherCalculation(walking_bus_id=73, date=self.now.date(), precipitation=.2,
                                 icon='rain', pop=.3, last_updated=now - timedelta(minutes=20))
        db.session.add(row)
        data = self.client.get('/api/live-state').json['days'][self.date]['weather']['data']
        self.assertTrue(data['stale'])
        self.assertIsNone(data['pop'])
        with patch.dict(os.environ, WEATHER_UPDATE_INTERVAL_MINUTES='15'):
            data = self.client.get('/api/weather/get-calculations?date=' + self.date).json['data']
            self.assertFalse(data['stale'])
            self.assertEqual(data['expires_at'], self.now.timestamp() + 600)
            self.assertEqual(data['pop'], 1)
        row.last_updated = None
        self.assertTrue(self.client.get('/api/weather/get-calculations').json[self.date]['data']['stale'])

    @patch('app.services.holiday_service.get_current_date')
    @patch('app.services.holiday_service.requests.get')
    def test_holiday_job(self, get, clock):
        from app.scheduler_worker import refresh_holidays
        clock.return_value = datetime(2027, 1, 2).date()

        def feed(start, end, name):
            response = Mock()
            response.json.return_value = [dict(startDate=start, endDate=end,
                                               name=[dict(language='DE', text=name)])]
            return response

        school = feed('2026-12-30', '2027-01-05', 'Ferien')
        public = feed('2027-01-01', '2027-01-01', 'Neujahr')
        public.json.return_value.extend(feed('2026-12-28', '2026-12-28', 'Wochenstart').json())
        public.json.return_value.extend(feed('2026-12-01', '2026-12-01', 'Vergangen').json())
        public.json.return_value.extend(feed('2027-05-01', '2027-05-01', 'Mai').json())
        public.json.return_value.extend(feed('2027-01-06', '2027-01-06', 'Feiertag').json())
        public.json.return_value.extend(feed('2028-02-29', '2028-02-29', 'Schalttag').json())
        get.side_effect = [school, public]
        before = db.session.get(WalkingBus, 73).revision

        def cleanup():
            SchoolHoliday.query.delete()
            db.session.commit()
        self.addCleanup(cleanup)
        refresh_holidays(self.app)
        refresh_holidays(self.app)
        self.assertEqual(get.call_count, 2)
        params = get.call_args.kwargs['params']
        self.assertEqual(params['validFrom'], '2026-12-01')
        self.assertEqual(params['validTo'], '2028-12-31')
        self.assertEqual({h.name for h in SchoolHoliday.query.all()},
                         {'Wochenstart', 'Ferien', 'Feiertag', 'Mai', 'Schalttag'})
        february = self.client.get('/api/calendar/months/2028/1/1')
        self.assertEqual(len(february.json), 29)
        self.assertEqual(february.json[-1]['reason'], 'Schalttag')
        self.assertNotIn('X-Holiday-Coverage', february.headers)
        later = self.client.get('/api/calendar/months/2029/0/1')
        self.assertEqual(later.headers['X-Holiday-Coverage'], 'unknown')
        self.assertEqual(get.call_count, 2)
        self.assertEqual(db.session.get(WalkingBus, 73).revision, before + 1)

        clock.return_value = datetime(2027, 2, 1).date()
        get.side_effect = [school, HTTPError('offline'), school, public]
        with self.assertLogs('scheduler', level='ERROR'):
            refresh_holidays(self.app)
        self.assertEqual({h.last_update.month for h in SchoolHoliday.query.all()}, {1})
        refresh_holidays(self.app)
        self.assertEqual({h.last_update.month for h in SchoolHoliday.query.all()}, {2})
        self.assertEqual({h.name for h in SchoolHoliday.query.all()}, {'Mai', 'Schalttag'})

    @patch('app.routes.calendar.get_current_date', return_value=datetime(2027, 12, 1).date())
    def test_calendar_year_and_overrides(self, clock):
        start = datetime(2027, 12, 1).date()
        holiday = SchoolHoliday(start_date=start - timedelta(days=1), end_date=start,
                                name='Ferien', last_update=start)
        note = DailyNote(walking_bus_id=73, date=start, note='Bitte "Licht" mitbringen')
        db.session.add_all([holiday, note])
        db.session.commit()

        def cleanup():
            WalkingBusOverride.query.filter_by(walking_bus_id=73).filter(
                WalkingBusOverride.date.in_([start, start + timedelta(days=1)])).delete()
            db.session.delete(note)
            db.session.delete(holiday)
            db.session.commit()
        self.addCleanup(cleanup)

        queries = []
        def count(conn, cursor, statement, *args):
            if statement.startswith('SELECT'):
                queries.append(statement)

        url = '/api/calendar/months/2027/11/'
        event.listen(db.engine, 'before_cursor_execute', count)
        try:
            days = self.client.get(url + '12').json
        finally:
            event.remove(db.engine, 'before_cursor_execute', count)
        self.assertLessEqual(len(queries), 7)
        self.assertEqual(len(days), 366)
        self.assertEqual(days[0]['date'], '2027-12-01')
        self.assertEqual(days[90]['date'], '2028-02-29')
        self.assertEqual(days[-1]['date'], '2028-11-30')
        self.assertEqual(days[0]['note'], note.note)
        self.assertEqual(days[0]['reason'], 'Ferien')
        self.assertEqual(days[1]['reason'], '')
        self.assertEqual(self.client.get(url + '1').json, days[:31])

        for index, reason in [(0, 'Sonderfahrt'), (1, 'Sturm')]:
            day = days[index]
            for change in (reason, ''):
                response = self.client.post('/api/walking-bus-override',
                                            json=dict(date=day['date'], reason=change))
                self.assertEqual(response.status_code, 200)
                after = self.client.get(url + '1').json[index]
                self.assertEqual({**day, **response.json}, after)
                if change:
                    self.assertEqual(after['reason'], reason)
                    self.assertEqual(after['original_reason'], day['reason'])
                    self.assertNotEqual(after['is_active'], day['is_active'])
                else:
                    self.assertEqual(after, day)

    def test_invalid_calendar_range(self):
        for path in ('2027/12/1', '2027/0/0', '2027/0/13', '9999/11/1'):
            with self.subTest(path=path):
                self.assertEqual(self.client.get('/api/calendar/months/' + path).status_code, 400)

    @patch('app.routes.calendar.get_current_date', return_value=datetime(2027, 3, 1).date())
    def test_calendar_and_roster_share_status_notes_and_reject_stale_edits(self, clock):
        start = clock.return_value
        date = start.isoformat()
        roster_url = f'/api/companions/roster?weeks=1&start={date}'
        bus_url = '/api/walking-bus-override'
        note_url = '/api/daily-note'

        def compare():
            calendar = self.client.get('/api/calendar/months/2027/2/1').json[0]
            day = self.client.get(roster_url).json['days'][0]
            self.assertEqual(day['isActive'], calendar['is_active'])
            self.assertEqual(day['reasonType'], calendar['reason_type'])
            self.assertEqual((day['reasonInfo'] or {}).get('reason', ''), calendar['reason'])
            self.assertEqual(day['originalReason'], calendar['original_reason'])
            self.assertEqual(day['note'], calendar['note'])
            return day

        def cleanup():
            for model in (DailyNote, WalkingBusOverride, CompanionSchedule, Companion):
                model.query.filter_by(walking_bus_id=73).delete()
            db.session.commit()
        self.addCleanup(cleanup)
        person = Companion(walking_bus_id=73, name='Ersatz', is_substitute=True)
        db.session.add(CompanionSchedule(walking_bus_id=73, companion=person, date=start,
                                         is_scheduled=True, is_manual_override=True))
        db.session.commit()
        original = compare()
        self.assertEqual(original['companions'][0]['name'], 'Ersatz')
        first = dict(date=date, note='Treffpunkt', previous=None)
        self.assertEqual(self.client.post(note_url, json=first).status_code, 200)
        self.assertEqual(self.client.post(note_url, json={**first, 'note': 'Veraltet'}).status_code, 409)
        previous = dict(is_active=True, reason='', reason_type='ACTIVE', original_reason=None)
        cancel = dict(date=date, reason='Sturm', previous=previous)
        result = self.client.post(bus_url, json=cancel)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(self.client.post(bus_url, json=cancel).status_code, 409)
        cancelled = compare()
        self.assertFalse(cancelled['isActive'])
        self.assertEqual(cancelled['reasonType'], 'MANUAL_OVERRIDE')
        self.assertEqual(cancelled['companions'], [])
        self.assertEqual(cancelled['note'], 'Treffpunkt')
        self.assertEqual(self.client.post(bus_url, json=dict(date=date, reason='', previous=result.json)).status_code, 200)
        self.assertEqual(self.client.post(note_url, json=dict(date=date, note='', previous='Treffpunkt')).status_code, 200)
        self.assertEqual(compare(), original)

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

        def cleanup():
            for model in (CompanionSchedule, CompanionCustomSchedule, Companion, WalkingBusOverride):
                model.query.filter_by(walking_bus_id=73).delete()
            db.session.delete(holiday)
            db.session.commit()
        self.addCleanup(cleanup)

        queries = []
        def count(conn, cursor, statement, *args):
            if statement.startswith('SELECT'):
                queries.append(statement)

        url = '/api/companions/roster'
        with patch('app.routes.companions.get_current_date', return_value=monday + timedelta(days=2)):
            event.listen(db.engine, 'before_cursor_execute', count)
            try:
                first = self.client.get(url).json
            finally:
                event.remove(db.engine, 'before_cursor_execute', count)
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
        bus = db.session.get(WalkingBus, 73)
        previous = bus.min_companions
        created = self.client.post('/api/companions', json={'name': 'Lena'})
        self.assertEqual(created.status_code, 200)
        person_id = created.json['id']

        def cleanup():
            bus.min_companions = previous
            db.session.delete(db.session.get(Companion, person_id))
            db.session.commit()
        self.addCleanup(cleanup)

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

        def cleanup():
            CompanionSchedule.query.filter_by(walking_bus_id=bus_id).delete()
            db.session.delete(rule)
            for person in (regular, alternating, substitute, foreign):
                db.session.delete(person)
            db.session.delete(other_bus)
            db.session.commit()
        self.addCleanup(cleanup)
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
        self.addCleanup(self.client.delete, target)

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
        self.addCleanup(db.session.commit)
        self.addCleanup(db.session.delete, cancelled)
        data = dict(ids=[], previousIds=[], plannedIds=[])
        response = self.client.put('/api/companions/roster/2027-03-01', json=data)
        self.assertEqual(response.status_code, 409)

    def test_invalid_roster_range(self):
        for params in ('weeks=0', 'weeks=13', 'weeks=x', 'start=invalid', 'start=2027-01-26'):
            with self.subTest(params=params):
                self.assertEqual(self.client.get('/api/companions/roster?' + params).status_code, 400)

    def test_status_uses_current_schedule_and_override(self):
        day = self.now.date() + timedelta(days=3)
        payload = dict(date=day.isoformat(), version=0, status=False)
        url = '/api/participation/105'
        holiday = SchoolHoliday(start_date=day, end_date=day, name='Test', last_update=self.now.date())
        override = WalkingBusOverride(walking_bus_id=73, date=day, is_active=True, reason='Extra')
        db.session.add(holiday)
        db.session.commit()
        try:
            self.assertEqual(self.client.patch(url, json=payload).status_code, 409)
            db.session.add(override)
            db.session.commit()
            result = self.client.patch(url, json=payload)
            self.assertEqual(result.status_code, 200)
            self.assertFalse(result.json['status_today'])
            self.redis.publish.assert_called_once()
        finally:
            WalkingBusOverride.query.filter_by(walking_bus_id=73, date=day).delete()
            db.session.delete(holiday)
            db.session.commit()

    def test_dashboard_end_only_applies_to_running_buses(self):
        from app.routes.live import build_days
        today = self.now.date()
        tomorrow = today + timedelta(days=1)
        end = self.now.replace(hour=8, minute=0, second=0, microsecond=0)
        schedule = WalkingBusSchedule.query.filter_by(walking_bus_id=73).one()
        setattr(schedule, WEEKDAY_MAPPING[today.weekday()] + '_end', end.time())
        db.session.add(DailyNote(walking_bus_id=73, date=today, note='Warnweste'))
        self.addCleanup(db.session.rollback)

        def check(now, kind, active):
            days, week = build_days(73, [today, tomorrow], now)
            day = days[self.date]
            self.assertEqual((day['stateReason'], day['isWalkingBusDay']), (kind, active))
            self.assertEqual((week[0]['reason_type'], week[0]['is_active']), (kind, active))
            self.assertEqual(day['note'], 'Warnweste')
            if not active:
                self.assertFalse(day['companionsWarning'])
                self.assertFalse(week[0]['companions_warning'])
                self.assertIsNone(day['schedule'])
            self.assertNotEqual(week[1]['reason_type'], 'TIME_PASSED')

        before = end - timedelta(seconds=1)
        check(before, 'ACTIVE', True)
        check(end, 'TIME_PASSED', False)
        db.session.add(SchoolHoliday(start_date=today, end_date=tomorrow, name='Ferien', last_update=today))
        check(end, 'HOLIDAY', False)
        extra = WalkingBusOverride(walking_bus_id=73, date=today, is_active=True, reason='Ferienfahrt')
        db.session.add(extra)
        check(before, 'MANUAL_OVERRIDE', True)
        check(end, 'TIME_PASSED', False)
        check(end + timedelta(hours=4), 'TIME_PASSED', False)
        extra.is_active = False
        check(end, 'MANUAL_OVERRIDE', False)

    def test_status_after_end_time(self):
        with patch('app.routes.participants.get_current_time', return_value=self.now.replace(hour=9)):
            result = self.client.patch('/api/attendance/104',
                                       json=dict(date=self.date, version=0, attendance=True))
        self.assertEqual(result.status_code, 409)
        self.redis.publish.assert_not_called()

    def test_note_invalidates_snapshot(self):
        before = self.client.get('/api/live-state').json['revision']
        self.client.post('/api/daily-note', json=dict(date=self.date, note='Test'))
        self.redis.publish.assert_called_once()
        data = self.client.get('/api/live-state').json
        self.assertEqual(data['revision'], before + 1)
        self.assertEqual(data['days'][self.date]['note'], 'Test')

    def test_concurrent_first_write(self):
        if db.engine.dialect.name != 'postgresql':
            self.skipTest('Requires PostgreSQL row locks')
        barrier = Barrier(2)
        def check_in(_):
            client = self.make_client()
            barrier.wait(timeout=5)
            return client.patch('/api/attendance/102', json=dict(date=self.date, attendance=True, version=0)).json
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(check_in, range(2)))
        self.assertTrue(all(result['attendance'] for result in results))
        self.assertEqual(CalendarStatus.query.filter_by(participant_id=102).count(), 1)
        self.redis.publish.assert_called_once()

    def test_schedule_survives_redis_outage(self):
        from redis.exceptions import ConnectionError as RedisConnectionError
        from app import scheduler_worker as worker
        from app.models import SchedulerJob
        url = '/api/walking-bus-schedule'
        previous = self.client.get(url).json
        changed = {**previous, 'previous': previous, 'monday': dict(active=True, start='07:22', end='08:30')}
        self.redis.publish.side_effect = RedisConnectionError('offline')
        try:
            with self.assertLogs(self.app.logger, level='WARNING'):
                result = self.client.put(url, json=changed)
            self.assertEqual(result.status_code, 200)
            self.assertTrue(result.json['scheduler_pending'])
            self.assertEqual(self.client.get(url).json['monday'], changed['monday'])

            # A missed Redis message must not leave the old notification time in place.
            with patch.object(worker, 'scheduler') as jobs:
                jobs.add_job.return_value.next_run_time = self.now
                known = {}
                worker.sync_schedules(self.app, known)
                monday = next(call.kwargs for call in jobs.add_job.call_args_list
                              if call.kwargs['id'] == 'notify_bus_73_monday')
                self.assertEqual((monday['hour'], monday['minute']), (6, 27))
                jobs.reset_mock()
                worker.sync_schedules(self.app, known)
                jobs.add_job.assert_not_called()
        finally:
            self.redis.publish.side_effect = None
            self.redis.publish.return_value = 1
            self.client.put(url, json=dict(previous, previous=self.client.get(url).json))
            SchedulerJob.query.filter_by(walking_bus_id=73).delete()
            db.session.commit()

    def test_redis_disconnect_and_recovery(self):
        from redis.exceptions import ConnectionError as RedisConnectionError
        from app import scheduler_worker as worker
        self.redis.pubsub.side_effect = RedisConnectionError('offline')
        with self.assertLogs(self.app.logger, level='WARNING'):
            response = self.client.get('/stream', buffered=True)
        self.assertIn(b'retry:', response.data)
        self.assertNotIn(b'ready', response.data)

        with patch.object(worker, 'redis_client') as redis, patch.object(worker, 'sync_schedules') as sync, \
                patch.object(worker.time, 'sleep') as sleep:
            stream = redis.pubsub.return_value.__enter__.return_value
            stream.subscribe.side_effect = [RedisConnectionError('offline'), None]
            stream.get_message.side_effect = [dict(type='message', channel=b'schedule_updates'), KeyboardInterrupt]
            with self.assertRaises(KeyboardInterrupt):
                worker.listen_for_updates(self.app)
            self.assertEqual(stream.subscribe.call_count, 2)
            sleep.assert_called_once_with(1)
            self.assertEqual(sync.call_count, 3)  # outage, reconnect and schedule update

    def test_stream_and_failed_publish(self):
        self.assertEqual(self.app.test_client().get('/stream').status_code, 401)
        self.redis.publish.side_effect = ConnectionError
        with self.assertLogs(self.app.logger, level='ERROR'):
            result = self.client.patch('/api/participation/103', json=dict(date=self.date, status=False, version=0))
        self.assertEqual(result.status_code, 200)
        pubsub = self.redis.pubsub.return_value.__enter__.return_value
        pubsub.get_message.side_effect = [dict(type='subscribe', data=n) for n in (1, 2)]
        response = self.client.get('/stream', buffered=False)
        self.assertIn(f'"revision": {result.json["revision"]}', next(response.response).decode())
        pubsub.subscribe.assert_called_once_with('walking_bus_73_updates', 'weather_updates')
        response.close()
        self.redis.pubsub.return_value.__exit__.assert_called_once()

    @patch('app.services.weather_service.requests.get')
    def test_weather_recalculates_schedule_from_cached_snow(self, get):
        from app.services.push_service import PushService
        self.addCleanup(db.session.rollback)
        tomorrow = self.now.date() + timedelta(days=1)
        weekday = WEEKDAY_MAPPING[tomorrow.weekday()]
        stamp = datetime.combine(tomorrow, time(7), tzinfo=TIMEZONE).timestamp()
        api = f'/api/weather/get-calculations?date={tomorrow}'
        service = WeatherService()
        with patch('app.services.weather_service.get_current_time', return_value=self.now):
            service.save_records(dict(hourly=[dict(
                dt=stamp, weather=[dict(id=601, icon='13d')], snow={'1h': 1.2}, pop=.45)]))
        settings = self.client.get('/api/walking-bus-schedule').json
        with patch.object(db.session, 'commit', side_effect=db.session.flush):
            for start, amount in [('07:20', .8), ('07:45', .3)]:
                before = settings.copy()
                settings[weekday] = dict(start=start, end='08:00', active=True)
                self.assertEqual(self.client.put('/api/walking-bus-schedule',
                                                 json=dict(settings, previous=before)).status_code, 200)
                response = self.client.get(api).json['data']
                self.assertAlmostEqual(response['snow'], amount)
                self.assertAlmostEqual(response['precipitation'], amount)
                self.assertEqual(response['pop'], .45)
                self.assertEqual(response['precipitation_type'], 'snow')
            cached = WeatherCalculation.query.filter_by(walking_bus_id=73, date=tomorrow).one()
            payload = PushService._reminder(db.session.get(Participant, 100), tomorrow, True, None, cached, None, time(7, 20))
            self.assertIn('Schnee', payload['body'])
            self.assertNotIn('Regen', payload['body'])
        get.assert_not_called()

    @patch('app.services.weather_service.redis_client')
    @patch('app.services.weather_service.requests.get')
    def test_weather_job_and_shared_limit(self, get, redis):
        from app.scheduler_worker import refresh_weather
        redis.set.side_effect = [True, False]
        def record(hour):
            timestamp = datetime.combine(self.now.date(), time(hour), tzinfo=TIMEZONE).timestamp()
            return dict(dt=timestamp, weather=[dict(id=800, icon='01d')], pop=0)
        expired = dict(record(7), dt=record(7)['dt'] - 86400)
        get.return_value.json.return_value = dict(hourly=[expired, record(7)], daily=[record(12)])
        self.assertEqual(self.client.get('/api/live-state').status_code, 200)
        get.assert_not_called()
        refresh_weather(self.app)
        redis.set.assert_called_once_with(WeatherService.RATE_LIMIT_KEY, '1', nx=True, ex=600)
        with patch.dict(os.environ, ADMIN_PASSWORD='Admin-Test'):
            admin = self.app.test_client()
            admin.post('/verwaltung', data={'password': 'Admin-Test'})
            self.assertTrue(admin.post('/api/weather/update', headers={'X-WB-Admin': '1'}).json['skipped'])
        get.assert_called_once()
        redis.publish.assert_called_once()
        calculation = WeatherCalculation.query.filter_by(walking_bus_id=73, date=self.now.date()).one()
        self.assertEqual(calculation.calculation_type, 'hourly')
        self.assertEqual(self.client.get('/api/live-state').json['days'][self.date]['weather']['data']['icon'],
                         calculation.icon)
        before = Weather.query.count()
        self.assertEqual(before, 2)
        redis.set.side_effect = None
        with patch.object(WeatherService, 'update_weather_calculations', side_effect=ValueError), \
                self.assertLogs(self.app.logger, level='ERROR'):
            get.return_value.json.return_value = dict(hourly=[record(8)], daily=[record(12)])
            self.assertFalse(WeatherService().update_weather()['success'])
        self.assertEqual(Weather.query.count(), before)
        redis.publish.assert_called_once()

    @patch('app.services.weather_service.redis_client')
    @patch('app.services.weather_service.requests.get')
    def test_weather_backoff(self, get, redis):
        response = Mock(status_code=429, headers={'Retry-After': '1800'})
        response.raise_for_status.side_effect = HTTPError(response=response)
        get.return_value = response
        with patch.dict(os.environ, WEATHER_UPDATE_INTERVAL_MINUTES='20'):
            self.assertFalse(WeatherService().update_weather()['success'])
        redis.set.assert_called_once_with(WeatherService.RATE_LIMIT_KEY, '1', nx=True, ex=1200)
        redis.expire.assert_called_once_with(WeatherService.RATE_LIMIT_KEY, 1800)
        redis.publish.assert_not_called()
