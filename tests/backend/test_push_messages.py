import json
from datetime import datetime, time
from unittest.mock import Mock, patch

from app import db, get_current_date, WEEKDAY_MAPPING
from app.models import DailyNote, Participant, WalkingBusOverride, WeatherCalculation

from .push_case import PushCase


class PushMessageTests(PushCase):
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
        with patch('app.services.push_service.webpush', return_value=Mock(status_code=201)) as send:
            self.service.prepare_schedule_notifications()
        send.assert_called_once()
        self.assertNotIn('Regen', json.loads(send.call_args.kwargs['data'])['body'])
