"""Zeitplan der Verwaltung mit beiden APScheduler-Jobstores."""

import json
import os
import tempfile
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

from apscheduler.events import EVENT_JOB_ERROR, EVENT_JOB_EXECUTED
from redis.exceptions import ConnectionError

from app import db
from app.models import SchedulerJob, WalkingBus, WalkingBusSchedule
from app.services.scheduler_status import MAINTENANCE, STATUS_KEY, STATUS_TTL, SchedulerStatus

from .support import DatabaseCase


class SchedulerStatusTests(DatabaseCase):
    environment = {'ADMIN_PASSWORD': 'Test'}

    def setUp(self):
        super().setUp()
        bus = WalkingBus(id=4, name='Schule', password='pw')
        db.session.add(WalkingBusSchedule(walking_bus=bus, monday=True, saturday=False))
        db.session.commit()
        self.client.post('/verwaltung', data={'password': 'Test'})
        self.status = SchedulerStatus()
        self.redis = Mock()
        self.redis.get.return_value = None
        self.redis.setex.side_effect = self.save_snapshot
        redis = patch('app.routes.schedule.redis_client', self.redis)
        redis.start()
        self.addCleanup(redis.stop)

    def save_snapshot(self, key, ttl, payload):
        self.assertEqual((key, ttl), (STATUS_KEY, STATUS_TTL))
        self.redis.get.return_value = payload

    def test_real_jobs_from_both_stores_and_test_notifications(self):
        from app import scheduler_worker as worker
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, DATABASE_URL=f'sqlite:///{tmp}/jobs.db'), \
                patch.object(worker, 'scheduler', None), patch.object(worker, 'status', self.status):
            scheduler = worker.init_scheduler(self.app)
            scheduler.start(paused=True)
            try:
                self.assertTrue(worker.sync_schedules(self.app, {}))
                scheduler.add_job(worker.send_test_notifications, 'date', id='test_notification:4:private-id',
                                  args=[4, [101], 'private-token'])
                scheduler.modify_job('notify_bus_4_monday',
                                     next_run_time=datetime(2031, 7, 7, 4, 25, tzinfo=timezone.utc))
                self.status.publish(scheduler, self.redis, 123, 15)
            finally:
                scheduler.shutdown()
        payload = self.redis.get.return_value
        self.assertNotIn('private-token', payload)
        self.assertNotIn('private-id', payload)
        self.assertTrue(MAINTENANCE.keys() <= json.loads(payload)['jobs'].keys())
        page = self.client.get('/scheduler').text
        for label in ('Schule', 'Nur bei Sonderfahrt', '07.07.2031 · 06:25:00', 'Geplante Testnachrichten',
                      '15 Min.', 'Datenbank bereinigen', 'Begleiterpläne bereinigen',
                      'Ferien und Feiertage', 'Fahrpläne abgleichen'):
            self.assertIn(label, page)
        self.assertLess(page.index('notify_bus_4_monday'), page.index('notify_bus_4_saturday'))

    def test_skipped_weather_check_preserves_error_until_success(self):
        from app import scheduler_worker as worker
        event = SimpleNamespace(job_id='weather-refresh', code=EVENT_JOB_EXECUTED)
        jobs = Mock()
        jobs.get_jobs.return_value = [SimpleNamespace(id=event.job_id, next_run_time=None)]
        with patch.object(worker, 'WeatherService') as service:
            service.return_value.update_weather.side_effect = [
                dict(success=False, message='OpenWeather-Zugriff abgelehnt (401)'),
                dict(success=False, skipped=True, rate_limited=True, message='Warten'),
                dict(success=True, message='Wetterdaten aktualisiert'),
            ]
            for expected in ('401', '401', 'Wetterdaten aktualisiert'):
                event.retval = worker.refresh_weather(self.app)
                self.status.completed(event)
                self.status.publish(jobs, self.redis, 123, 10)
                page = self.client.get('/scheduler').text
                self.assertIn(expected, page)
                self.assertIn('Pausiert', page)
        self.assertNotIn('(401)', page)
        self.status.completed(SimpleNamespace(job_id='roster-cleanup', code=EVENT_JOB_ERROR,
                                              exception=ValueError('private')))
        self.assertFalse(self.status.results['roster-cleanup']['ok'])
        self.assertNotIn('private', str(self.status.results))

    def test_worker_publishes_after_startup_and_schedule_changes(self):
        from app import scheduler_worker as worker
        self.redis.pubsub = MagicMock()
        stream = self.redis.pubsub.return_value.__enter__.return_value
        stream.get_message.side_effect = [dict(type='message', channel=b'schedule_updates'), KeyboardInterrupt]
        with patch.object(worker, 'scheduler') as scheduler, patch.object(worker, 'status', self.status), \
                patch.object(worker, 'redis_client', self.redis), patch.object(worker, 'sync_schedules', return_value=True):
            scheduler.get_jobs.return_value = []
            with self.assertRaises(KeyboardInterrupt):
                worker.listen_for_updates(self.app)
        self.assertEqual(self.redis.setex.call_count, 2)
        self.assertIn('Abgeglichen', self.client.get('/scheduler').text)

    def test_missing_status_keeps_saved_reminders_without_stale_date(self):
        db.session.add(SchedulerJob(walking_bus_id=4, job_id='notify_bus_4_monday',
                                    next_run_time=datetime(2020, 1, 1), job_type='walking_bus_notification'))
        db.session.commit()
        self.redis.get.side_effect = [None, ConnectionError('offline'), json.dumps({'at': 1})]
        for _ in range(3):
            page = self.client.get('/scheduler').text
            self.assertIn('Keine aktuelle Rückmeldung', page)
            self.assertIn('Schule', page)
            self.assertIn('Datenbank bereinigen', page)
            self.assertNotIn('01.01.2020', page)
