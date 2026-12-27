import os
import secrets
import tempfile
import unittest
from datetime import datetime, timedelta
from unittest.mock import Mock, patch

from flask import Flask
from requests.exceptions import Timeout
from sqlalchemy import text

from app import auth, db, get_current_date, WEEKDAY_MAPPING
from app.models import AuthToken, Participant, PushSubscription, WalkingBus


class PushTests(unittest.TestCase):
    url = '/api/notifications/subscription'

    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        env = patch.dict(os.environ, WALKING_BUSES='', REDIS_URL='redis://localhost:6379', VAPID_KEY_STORAGE=tmp.name + '/keys.json')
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
            db.session.add_all([Participant(id=i, name='Demo', walking_bus_id=92) for i in [1, 2]])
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
        token = auth.create_auth_token(92, 'Default Bus', 'hash')['token']
        self.client.set_cookie('auth_token', token)
        self.token = db.session.get(AuthToken, token)

    def save(self, ids):
        result = self.client.post(self.url, json=dict(subscription=self.device, participantIds=ids))
        self.assertEqual(result.status_code, 200, result.json)

    def test_device_transfer(self):
        self.login()
        self.save([2])
        self.assertEqual(self.client.get(self.url).json['participantIds'], [2])
        self.assertEqual(len(self.service.get_subscriptions()), 1)
        self.client.post('/api/notifications/broadcast', json={'message': 'Test'})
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

    @patch('app.routes.redis_client')
    def test_extra_day_and_idempotent_action(self, redis):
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

    def test_scheduler_handoff(self):
        from app import scheduler_worker as worker
        with patch('app.routes.redis_client') as queue, patch.object(worker, 'redis_client', queue), \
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
        overview = self.client.get('/subscriptions')
        self.assertEqual(overview.status_code, 200)
        self.assertIn(b'Angenommen (201)', overview.data)
