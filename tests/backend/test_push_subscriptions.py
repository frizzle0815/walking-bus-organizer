from datetime import datetime
from unittest.mock import patch

from app import auth, db
from app.models import Participant, Station

from .push_case import PushCase


class PushSubscriptionTests(PushCase):
    @patch('app.routes.common.redis_client')
    def test_station_deletion_pauses_only_affected_reminders(self, redis):
        from app import scheduler_worker as worker
        station = Station(name='Zwischenstopp', walking_bus_id=92)
        person = db.session.get(Participant, 1)
        person.station = station
        db.session.commit()
        self.assertEqual(self.client.delete(f'/api/stations/{station.id}').status_code, 200)
        self.assertIsNone(person.station_id)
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

    def test_settings_and_log(self):
        self.assertEqual(self.client.get('/notifications').status_code, 200)
        self.service.prepare_schedule_notifications()
        overview = self.admin_client().get('/subscriptions')
        self.assertEqual(overview.status_code, 200)
        self.assertIn(b'Angenommen (201)', overview.data)
