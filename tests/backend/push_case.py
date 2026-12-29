import secrets
from unittest.mock import Mock, patch

from app import auth, db, WEEKDAY_MAPPING
from app.models import AuthToken, Participant, Station, WalkingBus, WalkingBusSchedule

from .support import DatabaseCase


class PushCase(DatabaseCase):
    url = '/api/notifications/subscription'
    environment = {'ADMIN_PASSWORD': 'Admin-Test'}

    def setUp(self):
        from app.services.push_service import PushService

        super().setUp()
        db.session.add(WalkingBus(id=92, name='Default Bus', password='pw'))
        db.session.flush()
        db.session.add(WalkingBusSchedule(walking_bus_id=92, **dict.fromkeys(WEEKDAY_MAPPING.values(), True)))
        station = Station(id=92, name='Start', walking_bus_id=92)
        db.session.add_all([Participant(id=i, name='Demo', walking_bus_id=92, station=station)
                            for i in [1, 2]])
        db.session.commit()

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
