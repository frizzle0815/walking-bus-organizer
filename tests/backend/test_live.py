import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest.mock import patch

from app import db, WEEKDAY_MAPPING
from app.models import CalendarStatus, DailyNote, Participant, SchoolHoliday, Station, WalkingBusOverride, WalkingBusSchedule

from .bus_case import BusCase
from .support import capture_sql


class LiveTests(BusCase):
    def test_snapshot_and_conflict(self):
        with capture_sql() as queries:
            snapshot = self.client.get('/api/live-state').json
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

    def test_only_last_arrival_signals_station_once_per_day(self):
        Participant.query.filter(Participant.id > 102).update({Participant.station_id: None})
        station = db.session.get(Station, 73)
        station.last_completed_on = self.now.date() - timedelta(days=1)
        db.session.commit()

        def arrive(number, value=True):
            result = self.client.patch(f'/api/attendance/{number}', json=dict(date=self.date, attendance=value))
            self.assertEqual(result.status_code, 200)
            return result.json

        self.assertNotIn('completed_station_id', arrive(100))
        cancel = self.client.patch('/api/participation/102', json=dict(date=self.date, status=False))
        self.assertNotIn('completed_station_id', cancel.json)
        self.assertEqual(arrive(101)['completed_station_id'], 73)
        self.assertEqual(json.loads(self.redis.publish.call_args.args[1])['completed_station_id'], 73)
        db.session.refresh(station)
        self.assertEqual(station.last_completed_on, self.now.date())
        self.assertNotIn('completed_station_id', arrive(101))
        self.assertNotIn('completed_station_id', arrive(100, False))
        self.assertNotIn('completed_station_id', arrive(100))
        self.assertNotIn('completed_station_id', arrive(103))
        self.assertNotIn('completed_station_id', self.client.get('/api/live-state').json)

    def test_status_uses_current_schedule_and_override(self):
        day = self.now.date() + timedelta(days=3)
        payload = dict(date=day.isoformat(), version=0, status=False)
        url = '/api/participation/105'
        holiday = SchoolHoliday(start_date=day, end_date=day, name='Test', last_update=self.now.date())
        override = WalkingBusOverride(walking_bus_id=73, date=day, is_active=True, reason='Extra')
        db.session.add(holiday)
        db.session.commit()
        self.assertEqual(self.client.patch(url, json=payload).status_code, 409)
        db.session.add(override)
        db.session.commit()
        result = self.client.patch(url, json=payload)
        self.assertEqual(result.status_code, 200)
        self.assertFalse(result.json['status_today'])
        self.redis.publish.assert_called_once()

    def test_dashboard_end_only_applies_to_running_buses(self):
        from app.routes.live import build_days
        today = self.now.date()
        tomorrow = today + timedelta(days=1)
        end = self.now.replace(hour=8, minute=0, second=0, microsecond=0)
        schedule = WalkingBusSchedule.query.filter_by(walking_bus_id=73).one()
        setattr(schedule, WEEKDAY_MAPPING[today.weekday()] + '_end', end.time())
        db.session.add(DailyNote(walking_bus_id=73, date=today, note='Warnweste'))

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
        Participant.query.filter(Participant.id != 102).update({Participant.station_id: None})
        db.session.commit()
        barrier = Barrier(2)
        def check_in(_):
            client = self.make_client()
            barrier.wait(timeout=5)
            return client.patch('/api/attendance/102', json=dict(date=self.date, attendance=True, version=0)).json
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(check_in, range(2)))
        self.assertTrue(all(result['attendance'] for result in results))
        self.assertEqual(sum(r.get('completed_station_id') == 73 for r in results), 1)
        self.assertEqual(CalendarStatus.query.filter_by(participant_id=102).count(), 1)
        self.redis.publish.assert_called_once()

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
