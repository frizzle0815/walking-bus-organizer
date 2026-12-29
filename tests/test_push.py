import json
import os
import secrets
import tempfile
import unittest
from datetime import datetime, timedelta, time
from threading import Barrier
from unittest.mock import Mock, patch

from flask import Flask
from requests.exceptions import Timeout
from sqlalchemy import event, text

from app import auth, db, get_current_date, WEEKDAY_MAPPING
from app.models import (AuthToken, DailyNote, Participant, PushNotificationLog, PushSubscription,
                        SchoolHoliday, Station, TempToken, WalkingBus, WalkingBusOverride, WalkingBusSchedule,
                        WeatherCalculation)


class PushTests(unittest.TestCase):
    url = '/api/notifications/subscription'

    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        env = patch.dict(os.environ, WALKING_BUSES='', ADMIN_PASSWORD='Admin-Test',
                         REDIS_URL='redis://localhost:6379', VAPID_KEY_STORAGE=tmp.name + '/keys.json')
        env.start()
        cls.addClassCleanup(env.stop)
        from app.routes import bp
        from app.services.push_service import VAPID_CONFIG
        cls.app = Flask('app')
        cls.app.config.update(TESTING=True, SECRET_KEY=auth.SECRET_KEY,
                              VAPID_PUBLIC_KEY=VAPID_CONFIG['public_key'],
                              SQLALCHEMY_DATABASE_URI=os.getenv('TEST_TOKEN_DB', 'sqlite://'))
        db.init_app(cls.app)
        cls.app.register_blueprint(bp)
        with cls.app.app_context():
            if db.engine.dialect.name == 'sqlite':
                db.session.execute(text('PRAGMA foreign_keys=ON'))
            db.create_all()
            db.session.add(WalkingBus(id=92, name='Default Bus', password='pw'))
            db.session.flush()
            db.session.add(WalkingBusSchedule(walking_bus_id=92, **dict.fromkeys(WEEKDAY_MAPPING.values(), True)))
            station = Station(id=92, name='Start', walking_bus_id=92)
            db.session.add_all([Participant(id=i, name='Demo', walking_bus_id=92, station=station)
                                for i in [1, 2]])
            db.session.commit()

    def setUp(self):
        from app.services.push_service import PushService
        ctx = self.app.app_context()
        ctx.push()
        self.addCleanup(ctx.pop)
        self.client = self.app.test_client()
        self.service = PushService(92)
        self.login()
        self.device = dict(endpoint='https://example.invalid/test',
                           keys=dict(p256dh=self.app.config['VAPID_PUBLIC_KEY'],
                                     auth=secrets.token_urlsafe(16)))
        transport = patch('requests.sessions.Session.request',
                          return_value=Mock(status_code=201, text=''))
        self.http = transport.start()
        self.addCleanup(transport.stop)
        self.save([1])

    def tearDown(self):
        PushSubscription.query.filter_by(walking_bus_id=92).delete()
        db.session.commit()

    def login(self):
        token = auth.create_auth_token(92, 'hash')['token']
        self.client.set_cookie('auth_token', token)
        self.token = db.session.get(AuthToken, token)

    def admin_client(self):
        admin = self.app.test_client()
        self.assertEqual(admin.post('/verwaltung', data={'password': 'Admin-Test'}).status_code, 303)
        return admin

    def save(self, ids):
        result = self.client.post(self.url, json=dict(subscription=self.device, participantIds=ids))
        self.assertEqual(result.status_code, 200, result.json)

    @patch('app.routes.common.redis_client')
    def test_station_deletion_pauses_only_affected_reminders(self, redis):
        from app import scheduler_worker as worker
        station = Station(name='Zwischenstopp', walking_bus_id=92)
        person = db.session.get(Participant, 1)
        person.station = station
        db.session.commit()
        self.assertEqual(self.client.delete(f'/api/stations/{station.id}').status_code, 200)
        self.assertIsNone(person.station_id)
        try:
            self.service.prepare_schedule_notifications()
            self.http.assert_not_called()
            self.assertEqual(self.client.get(self.url + '?details=1').json['withoutStation'], ['Demo'])
            self.assertEqual(self.client.post('/api/notifications/test', json={'participantIds': [1]}).status_code, 400)
            self.save([2])
            self.assertCountEqual(self.client.get(self.url).json['participantIds'], [1, 2])
            with patch.object(worker, 'create_app', return_value=self.app):
                worker.send_test_notifications(92, [1, 2], self.token.token_identifier)
            self.http.assert_called_once()
            sent = self.service.prepare_schedule_notifications()['notifications_sent']
            self.assertEqual(len(sent), 1)
            self.assertEqual(self.http.call_count, 2)
        finally:
            self.assertEqual(self.client.put('/api/participants/1', json={'station_id': 92}).status_code, 200)
        self.assertFalse(self.client.get(self.url + '?details=1').json['withoutStation'])
        self.assertEqual(len(self.service.prepare_schedule_notifications()['notifications_sent']), 2)

    def test_device_transfer(self):
        self.login()
        self.save([2])
        self.assertEqual(self.client.get(self.url).json['participantIds'], [2])
        self.assertEqual(len(self.service.get_subscriptions()), 1)
        admin = self.admin_client()
        response = admin.post('/api/notifications/broadcast', headers={'X-WB-Admin': '1'},
                              json={'message': 'Test', 'target_bus_id': 92})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.http.call_count, 1)

    def test_renewal(self):
        self.token.expires_at = datetime.now() + auth.INACTIVITY / 2
        db.session.commit()
        self.assertIn('new_auth_token', self.client.post('/api/auth-activity').json)
        self.assertEqual(self.service.cleanup_expired_subscriptions(), 0)
        self.assertEqual(self.client.get(self.url).json['participantIds'], [1])
        self.service.prepare_schedule_notifications()
        self.assertEqual(self.http.call_count, 1)

    def test_inactive_session(self):
        self.token.last_used = datetime.now() - auth.INACTIVITY
        db.session.commit()
        self.service.prepare_schedule_notifications()
        self.http.assert_not_called()
        self.assertEqual(self.service.cleanup_expired_subscriptions(), 1)

    def test_restore_and_unsubscribe(self):
        saved = self.client.get(self.url).json['subscription']
        self.save([2])
        data = dict(subscription=dict(self.device, endpoint='https://example.invalid/new'),
                    restoreId=saved['id'], previousEndpoint=saved['endpoint'])
        self.assertEqual(self.client.post(self.url, json=data).status_code, 200)
        self.assertEqual(self.client.get(self.url).json['participantIds'], [2])
        data['previousEndpoint'] = data['subscription']['endpoint']
        self.client.delete(self.url, json={'complete_removal': True})
        self.assertEqual(self.client.post(self.url, json=data).status_code, 409)
        self.assertFalse(self.service.get_subscriptions())

    def test_daily_maintenance(self):
        from app import scheduler_worker as worker
        now = datetime.now()
        sub = self.service.get_subscriptions()[0]
        sub.is_active = False
        sub.paused_at = None
        for key, minutes in [('old-link', -1), ('old-pwa', -1), ('valid-pwa', 5)]:
            db.session.add(TempToken(id=key, expiry=now + timedelta(minutes=minutes),
                           walking_bus_id=92, walking_bus_name='Demo', bus_password_hash='pw',
                           is_pwa_token=key.endswith('pwa'), created_by=92))
        for days in (6, 8):
            db.session.add(PushNotificationLog(walking_bus_id=92, subscription_id=sub.id,
                           timestamp=now - timedelta(days=days), success=True))
        db.session.commit()
        with patch.object(worker, 'cleanup_past_days', side_effect=RuntimeError('test')), \
                self.assertLogs('scheduler', level='ERROR'):
            worker.cleanup_database(self.app)
        db.session.expire_all()
        self.assertEqual([t.id for t in TempToken.query.filter_by(walking_bus_id=92)], ['valid-pwa'])
        self.assertEqual(PushNotificationLog.query.filter_by(subscription_id=sub.id).count(), 1)
        self.assertIsNotNone(sub.paused_at)
        self.assertTrue(self.token.is_active)
        sub.paused_at = now - timedelta(days=31)
        db.session.commit()
        worker.cleanup_database(self.app)
        self.assertFalse(PushSubscription.query.filter_by(walking_bus_id=92).count())
        self.assertEqual(self.admin_client().get('/subscriptions').status_code, 200)
        TempToken.query.filter_by(walking_bus_id=92).delete()
        db.session.commit()

    def test_admin_removes_only_paused_devices(self):
        sub = self.service.get_subscriptions()[0]
        url = f'/api/verwaltung/abos/{sub.id}'
        headers = {'X-WB-Admin': '1'}
        admin = self.admin_client()
        self.assertEqual(admin.delete(url, headers=headers).status_code, 409)
        sub.is_active = False
        db.session.commit()
        self.assertEqual(self.client.delete(url, headers=headers).status_code, 401)
        self.assertEqual(admin.delete(url, headers=headers).status_code, 200)
        self.assertIsNone(self.client.get(self.url).json.get('subscription'))

    def test_delivery_errors(self):
        sub = self.service.get_subscriptions()[0]
        for status in (503, 429, 413, 410, 404):
            self.save([1])
            self.http.return_value = Mock(status_code=status, reason='test', text='')
            self.assertFalse(self.service.send_notification(sub, {})[0])
            self.assertEqual(sub.is_active, status not in (404, 410))
        self.assertEqual(self.service.cleanup_expired_subscriptions(), 0)
        sub.paused_at = datetime.now() - timedelta(days=31)
        db.session.commit()
        self.assertEqual(self.service.cleanup_expired_subscriptions(), 1)

    def test_timeout(self):
        self.http.side_effect = Timeout()
        self.service.prepare_schedule_notifications()
        self.assertEqual(len(self.service.get_subscriptions()), 1)

    @patch('app.routes.participants.get_current_time', return_value=datetime(2026, 9, 7, 7))
    @patch('app.routes.common.redis_client')
    def test_extra_day_and_idempotent_action(self, redis, clock):
        today = get_current_date()
        participant = db.session.get(Participant, 2)
        setattr(participant, WEEKDAY_MAPPING[today.weekday()], False)
        db.session.commit()
        self.save([2])
        self.service.prepare_schedule_notifications()
        self.http.assert_not_called()
        for _ in range(2):
            result = self.client.patch('/api/participation/2',
                                       json=dict(date=today.isoformat(), status=True))
            self.assertTrue(result.json['status_today'])
        redis.publish.assert_called_once()
        self.service.prepare_schedule_notifications()
        self.assertEqual(self.http.call_count, 1)

    def test_compact_reminders_keep_status_and_actions(self):
        person = Participant(id=1, name='Anna-Lena')
        note = DailyNote(note='Bitte  die\nWarnwesten mitbringen. ' * 6)
        weather = WeatherCalculation(precipitation=0, pop=0.25)
        day = get_current_date()
        message = self.service._reminder(person, day, False, None, weather, note, time(8, 5))
        self.assertEqual(message['title'], 'Anna-Lena · abgemeldet')
        self.assertTrue(message['body'].startswith('Start 08:05 · Niederschlag 25 %\nBitte die Warnwesten'))
        self.assertLessEqual(len(message['body']), 84)
        self.assertTrue(message['body'].endswith('…'))
        self.assertEqual(message['actions'][0], {'action': 'toggle_status', 'title': 'Anmelden'})
        self.assertFalse(message['data']['currentStatus'])
        self.assertEqual(message['data']['date'], day.isoformat())

        person.name = 'Maximilian Alexander Müller'
        override = WalkingBusOverride(is_active=False, reason='Glatteis')
        message = self.service._reminder(person, day, True, override, weather, None, time(8, 5))
        self.assertEqual(message['data']['participantName'], person.name)
        self.assertTrue(message['title'].endswith('Müller · Bus abgesagt'))
        self.assertLessEqual(len(message['title']), 35)
        self.assertEqual(message['body'], 'Glatteis')
        self.assertEqual([action['action'] for action in message['actions']], ['okay'])

    def test_extra_trip_reason_and_mixed_precipitation(self):
        person = Participant(id=1, name='Mia')
        override = WalkingBusOverride(is_active=True, reason='Schulfest')
        weather = WeatherCalculation(precipitation=0.15, snow=0.11)
        message = self.service._reminder(person, get_current_date(), True, override, weather, None, time(7, 45))
        self.assertEqual(message['title'], 'Mia · angemeldet')
        self.assertEqual(message['body'], 'Start 07:45 · Regen und Schnee 0,15 mm\nSchulfest')
        self.assertEqual(message['actions'][0]['title'], 'Abmelden')

    def test_reminder_omits_stale_weather(self):
        today = get_current_date()
        row = WeatherCalculation(walking_bus_id=92, date=today, precipitation=2,
                                 last_updated=datetime(2000, 1, 1))
        db.session.add(row)
        db.session.commit()
        try:
            with patch('app.services.push_service.webpush', return_value=Mock(status_code=201)) as send:
                self.service.prepare_schedule_notifications()
            send.assert_called_once()
            self.assertNotIn('Regen', json.loads(send.call_args.kwargs['data'])['body'])
        finally:
            db.session.delete(row)
            db.session.commit()

    def test_parallel_devices_individual_messages_and_shared_queries(self):
        self.save([1, 2])
        self.login()
        self.device['endpoint'] = 'https://example.invalid/second'
        self.save([1, 2])
        today = get_current_date()
        db.session.add_all([DailyNote(walking_bus_id=92, date=today, note='Test-Hinweis'),
                            WeatherCalculation(walking_bus_id=92, date=today, precipitation=0.7)])
        db.session.commit()
        statements = []
        barrier = Barrier(2, timeout=5)

        def observe(conn, cursor, statement, params, context, many):
            if statement.startswith('SELECT'):
                statements.append(statement)

        def deliver(**kwargs):
            barrier.wait()
            return Mock(status_code=201)

        event.listen(db.engine, 'before_cursor_execute', observe)
        try:
            with patch('app.services.push_service.webpush', side_effect=deliver) as transport:
                result = self.service.prepare_schedule_notifications()
        finally:
            event.remove(db.engine, 'before_cursor_execute', observe)
            DailyNote.query.filter_by(walking_bus_id=92, date=today).delete()
            WeatherCalculation.query.filter_by(walking_bus_id=92, date=today).delete()
            db.session.commit()
        self.assertEqual(len(result['notifications_sent']), 4)
        sent = {}
        for call in transport.call_args_list:
            payload = json.loads(call.kwargs['data'])
            self.assertEqual(payload['title'], 'Demo · angemeldet')
            self.assertEqual(payload['body'], 'Start 07:20 · Regen 0,70 mm\nTest-Hinweis')
            sent.setdefault(call.kwargs['subscription_info']['endpoint'], []).append(payload)
        self.assertEqual(len(sent), 2)
        for messages in sent.values():
            self.assertEqual([msg['data']['participantId'] for msg in messages], [1, 2])
            self.assertNotEqual(messages[0]['tag'], messages[1]['tag'])
        for table in ('participant', 'calendar_status', 'daily_note', 'walking_bus_override',
                      'weather_calculation', 'school_holidays'):
            self.assertEqual(sum(f'FROM {table} ' in sql for sql in statements), 1, table)

    def test_unsubscribe_during_delivery_keeps_log_and_stops_next_message(self):
        self.save([1, 2])
        record = self.service._record_delivery

        def unsubscribe(device, *args):
            PushSubscription.query.filter_by(id=device.id).delete()
            db.session.commit()
            record(device, *args)

        with patch.object(self.service, '_record_delivery', side_effect=unsubscribe):
            result = self.service.prepare_schedule_notifications()
        self.http.assert_called_once()
        self.assertEqual(len(result['notifications_sent']), 1)
        log = PushNotificationLog.query.order_by(PushNotificationLog.id.desc()).first()
        self.assertTrue(log.success)
        self.assertIsNone(log.subscription_id)

    def test_expired_endpoint_stops_remaining_messages(self):
        self.save([1, 2])
        self.http.return_value = Mock(status_code=410, reason='Gone', text='')
        self.service.prepare_schedule_notifications()
        self.http.assert_called_once()
        self.assertFalse(self.service.get_subscriptions())

    def test_holiday_skips_and_logs_each_participant(self):
        self.save([1, 2])
        sub = self.service.get_subscriptions()[0]
        today = get_current_date()
        holiday = SchoolHoliday(start_date=today, end_date=today, name='Ferien', last_update=today)
        db.session.add(holiday)
        db.session.commit()
        try:
            self.service.prepare_schedule_notifications()
            self.http.assert_not_called()
            logs = PushNotificationLog.query.filter_by(subscription_id=sub.id).all()
            self.assertEqual(len(logs), 2)
            for log in logs:
                self.assertEqual(log.notification_data['holiday_name'], 'Ferien')
                self.assertFalse(log.notification_data['attempted_send'])
        finally:
            db.session.delete(holiday)
            db.session.commit()

    def test_special_trips_and_cancelled_regular_day(self):
        self.save([1, 2])
        plan = WalkingBusSchedule.query.filter_by(walking_bus_id=92).one()
        plan.saturday = False
        saturday = datetime(2032, 1, 3).date()
        monday = saturday + timedelta(days=2)
        holiday = SchoolHoliday(start_date=monday, end_date=monday, name='Ferien', last_update=monday)
        extra = WalkingBusOverride(walking_bus_id=92, date=saturday, is_active=True, reason='Fest')
        trip = WalkingBusOverride(walking_bus_id=92, date=monday, is_active=True, reason='Ferienfahrt')
        db.session.add(holiday)
        db.session.commit()
        try:
            self.service.prepare_schedule_notifications(saturday)
            self.http.assert_not_called()
            db.session.add_all([extra, trip])
            db.session.commit()
            for day in [saturday, monday]:
                sent = self.service.prepare_schedule_notifications(day)['notifications_sent']
                self.assertEqual(len(sent), 2)
            db.session.delete(extra)
            trip.is_active = False
            db.session.commit()
            self.service.prepare_schedule_notifications(saturday)
            self.assertEqual(self.http.call_count, 4)
            self.assertEqual(len(self.service.prepare_schedule_notifications(monday)['notifications_sent']), 2)
        finally:
            plan.saturday = True
            WalkingBusOverride.query.filter_by(walking_bus_id=92).delete()
            db.session.delete(holiday)
            db.session.commit()

    def test_scheduler_checks_saturday_at_configured_time(self):
        from app import scheduler_worker as worker
        from app.models import SchedulerJob
        plan = WalkingBusSchedule.query.filter_by(walking_bus_id=92).one()
        start = plan.saturday_start
        plan.saturday, plan.saturday_start = False, time(9, 10)
        db.session.commit()
        try:
            with patch.object(worker, 'scheduler') as jobs:
                jobs.add_job.return_value.next_run_time = datetime.now()
                worker.sync_schedules(self.app, {})
                saturday = [c.kwargs for c in jobs.add_job.call_args_list
                            if c.kwargs['id'] == 'notify_bus_92_saturday']
                self.assertEqual(len(saturday), 1)
                self.assertEqual([saturday[0][k] for k in ('day_of_week','hour','minute')], [5, 8, 15])
        finally:
            plan.saturday, plan.saturday_start = True, start
            SchedulerJob.query.filter_by(walking_bus_id=92).delete()
            db.session.commit()

    def test_scheduler_handoff(self):
        from app import scheduler_worker as worker
        with patch('app.routes.notifications.redis_client') as queue, patch.object(worker, 'redis_client', queue), \
                patch.object(worker, 'scheduler') as scheduler, patch.object(worker, 'create_app', return_value=self.app):
            url = '/api/notifications/test'
            queue.setex.side_effect = ConnectionError('offline')
            self.assertEqual(self.client.post(url, json={'participantIds': [1]}).status_code, 503)
            queue.setex.side_effect = None
            queue.publish.return_value = 0
            self.assertEqual(self.client.post(url, json={'participantIds': [1]}).status_code, 503)
            queue.publish.return_value = 1
            self.assertEqual(self.client.post(url, json={'participantIds': [1]}).status_code, 200)
            key, ttl, payload = queue.setex.call_args.args
            queue.get.return_value = payload
            worker.handle_test_notification(self.app, key)
            job = scheduler.add_job.call_args
            self.assertAlmostEqual(job.kwargs['run_date'].timestamp(),
                                   datetime.now().timestamp() + 120, delta=3)
            job.args[0](*job.kwargs['args'])
            self.assertEqual(self.http.call_count, 1)

    def test_settings_and_log(self):
        self.assertEqual(self.client.get('/notifications').status_code, 200)
        self.service.prepare_schedule_notifications()
        overview = self.admin_client().get('/subscriptions')
        self.assertEqual(overview.status_code, 200)
        self.assertIn(b'Angenommen (201)', overview.data)
