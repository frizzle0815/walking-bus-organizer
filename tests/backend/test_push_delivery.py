import json
from datetime import datetime, timedelta
from threading import Barrier
from unittest.mock import Mock, patch

from requests.exceptions import Timeout

from app import db, get_current_date
from app.models import (DailyNote, PushNotificationLog, PushSubscription, SchoolHoliday,
                        WalkingBusOverride, WalkingBusSchedule, WeatherCalculation)

from .push_case import PushCase
from .support import capture_sql


class PushDeliveryTests(PushCase):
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

    def test_parallel_devices_individual_messages_and_shared_queries(self):
        self.save([1, 2])
        self.login()
        self.device['endpoint'] = 'https://example.invalid/second'
        self.save([1, 2])
        today = get_current_date()
        db.session.add_all([DailyNote(walking_bus_id=92, date=today, note='Test-Hinweis'),
                            WeatherCalculation(walking_bus_id=92, date=today, precipitation=0.7)])
        db.session.commit()
        barrier = Barrier(2, timeout=5)

        def deliver(**kwargs):
            barrier.wait()
            return Mock(status_code=201)

        with capture_sql() as statements, patch('app.services.push_service.webpush', side_effect=deliver) as transport:
            result = self.service.prepare_schedule_notifications()
        self.assertEqual(len(result['notifications_sent']), 4)
        sent = {}
        for call in transport.call_args_list:
            payload = json.loads(call.kwargs['data'])
            self.assertEqual(payload['title'], 'Walking Bus Erinnerung')
            self.assertEqual(payload['body'], 'Demo ist für heute angemeldet ✅\nStarker Regen erwartet 🌧️ (0,70 mm)\nHinweis: Test-Hinweis')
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
        self.service.prepare_schedule_notifications()
        self.http.assert_not_called()
        logs = PushNotificationLog.query.filter_by(subscription_id=sub.id).all()
        self.assertEqual(len(logs), 2)
        for log in logs:
            self.assertEqual(log.notification_data['holiday_name'], 'Ferien')
            self.assertFalse(log.notification_data['attempted_send'])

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
