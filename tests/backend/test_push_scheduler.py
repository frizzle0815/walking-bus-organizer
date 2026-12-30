from datetime import datetime, timedelta, time
from unittest.mock import patch

from app import db
from app.models import PushNotificationLog, PushSubscription, TempToken, WalkingBusSchedule

from .push_case import PushCase


class PushSchedulerTests(PushCase):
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
            ok, message = worker.cleanup_database(self.app)
        self.assertFalse(ok)
        self.assertIn('1 von 6', message)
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

    def test_scheduler_checks_saturday_at_configured_time(self):
        from app import scheduler_worker as worker
        plan = WalkingBusSchedule.query.filter_by(walking_bus_id=92).one()
        plan.saturday, plan.saturday_start = False, time(9, 10)
        db.session.commit()
        with patch.object(worker, 'scheduler') as jobs:
            jobs.add_job.return_value.next_run_time = datetime.now()
            worker.sync_schedules(self.app, {})
            saturday = [c.kwargs for c in jobs.add_job.call_args_list
                        if c.kwargs['id'] == 'notify_bus_92_saturday']
            self.assertEqual(len(saturday), 1)
            self.assertEqual([saturday[0][k] for k in ('day_of_week','hour','minute')], [5, 8, 15])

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
            with self.assertLogs('scheduler', level='INFO') as logs:
                job.args[0](*job.kwargs['args'])
            self.assertEqual(self.http.call_count, 1)
            output = '\n'.join(logs.output)
            self.assertIn('Notifications sent: 1/1', output)
            self.assertNotIn('Demo', output)
            self.assertNotIn(self.token.token_identifier, output)
