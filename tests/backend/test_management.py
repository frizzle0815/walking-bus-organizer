"""Verwaltung und Busanmeldung müssen voneinander unabhängig bleiben."""

import os
import time
from datetime import datetime, timedelta
from unittest.mock import patch

from app import TIMEZONE, auth, db
from app.models import AuthToken, TempToken, WalkingBus

from .support import DatabaseCase


class ManagementTests(DatabaseCase):
    pages = ['/auth-tokens', '/subscriptions', '/scheduler', '/weather', '/weather/database']
    password = 'Test für Verwaltung'

    environment = {'ADMIN_PASSWORD': password, 'WALKING_BUSES': '17:Test:pw'}

    def setUp(self):
        super().setUp()
        db.session.add(WalkingBus(id=17, name='Test', password='pw'))
        db.session.commit()

    def login(self):
        result = self.client.post('/admin', data={'password': self.password})
        self.assertEqual(result.status_code, 303)
        self.assertEqual(result.location, '/admin')
        self.assertIn('HttpOnly', result.headers['Set-Cookie'])
        self.assertIn('Secure', result.headers['Set-Cookie'])
        self.assertIn('SameSite=Strict', result.headers['Set-Cookie'])

    def test_access_and_menu(self):
        for path in ['/', '/teilnehmer', '/companions', '/calendar', '/share', '/notifications']:
            html = self.client.get(path).text
            for link in self.pages + ['/admin', '/verwaltung']:
                self.assertNotIn(f'href="{link}"', html)
        self.assertEqual(self.client.post('/admin', data={'password': 'falsch'}).status_code, 401)
        with patch.dict(os.environ, ADMIN_PASSWORD=''):
            self.assertEqual(self.client.post('/admin', data={'password': ''}).status_code, 503)
        self.login()
        home = self.client.get('/admin')
        self.assertTrue(home.cache_control.no_store)
        for path in self.pages:
            self.assertIn(f'href="{path}"', home.text)
            page = self.client.get(path)
            self.assertEqual(page.status_code, 200)
            self.assertTrue(page.cache_control.no_store)
            self.assertIn('href="/admin"', page.text)
            self.assertNotIn('js/activity.js', page.text)
        self.assertEqual(self.client.get('/api/live-state').status_code, 401)
        self.assertEqual(self.client.get('/api/weather/debug').status_code, 200)
        self.assertEqual(self.client.post('/api/weather/clear').status_code, 403)

    def test_legacy_admin_links_and_new_roster(self):
        self.assertEqual(self.client.get('/verwaltung').location, '/admin')
        self.assertIn('id="roster"', self.client.get('/teilnehmer').text)
        self.assertNotIn('id="roster"', self.client.get('/admin').text)
        result = self.client.post('/verwaltung', data={'password': self.password})
        self.assertEqual(result.location, '/admin')
        self.assertIn('href="/auth-tokens"', self.client.get('/admin').text)
        self.assertEqual(self.client.post('/verwaltung/abmelden').location, '/admin')
        self.assertNotIn('href="/auth-tokens"', self.client.get('/admin').text)

    def test_bus_login_cannot_administer(self):
        self.assertEqual(self.client.post('/login', data={'password': 'pw'}).status_code, 200)
        for path in self.pages:
            response = self.client.get(path)
            self.assertEqual(response.status_code, 302)
            self.assertEqual(response.location, '/admin')
        for method, paths in [
            ('POST', ['cleanup-tokens', 'notifications/broadcast', 'weather/clear', 'weather/update']),
            ('GET', ['weather/all', 'weather/calculations', 'weather/debug']),
            ('DELETE', ['verwaltung/abos/1', 'auth-token/17/test'])
        ]:
            for path in paths:
                response = self.client.open('/api/' + path, method=method, headers={'X-WB-Admin': '1'})
                self.assertEqual(response.status_code, 401, path)
        self.assertEqual(self.client.get('/api/weather/get-calculations').status_code, 200)
        self.login()
        self.client.post('/admin/abmelden')
        self.assertEqual(self.client.get('/scheduler').status_code, 302)
        self.assertEqual(self.client.get('/api/live-state').status_code, 200)

    def test_admin_lists_temporary_links_without_an_active_session(self):
        db.session.add(TempToken(id='ABCD123456', walking_bus_id=17, walking_bus_name='Test',
                                 bus_password_hash='hidden', created_by=17,
                                 expiry=datetime.now() + timedelta(hours=1)))
        db.session.commit()
        self.login()
        html = self.client.get('/auth-tokens').text
        self.assertIn('ABCD…', html)
        self.assertNotIn('ABCD123456', html)
        self.assertIn('Keine aktiven Zugänge', html)

    def test_access_order_and_activity_by_local_calendar_day(self):
        db.session.add_all([WalkingBus(id=i, name=name, password='pw') for i, name in
                            [(10, 'Allee'), (2, 'Mitte'), (1, 'Zentrum')]])
        db.session.commit()
        midnight = datetime.now(TIMEZONE).replace(hour=0, minute=0, second=0, microsecond=0)
        for i, when in enumerate([midnight - timedelta(days=7), midnight, midnight - timedelta(minutes=1)]):
            db.session.add(AuthToken(id=str(i), walking_bus_id=1, token_identifier=f'test{i}',
                                     last_used=when.astimezone().replace(tzinfo=None), is_active=i != 0))
        db.session.commit()
        self.login()
        with patch('app.routes.auth.datetime') as clock:
            clock.now.return_value = midnight.astimezone().replace(tzinfo=None)
            html = self.client.get('/auth-tokens').text
        headings = [html.index(f'<small>Bus {i}</small>') for i in (1, 2, 10, 17)]
        self.assertEqual(headings, sorted(headings))
        activity = [html.index('Zuletzt aktiv · ' + label) for label in ('heute', 'gestern', 'vor 7 Tagen')]
        self.assertEqual(activity, sorted(activity))
        self.assertIn(midnight.strftime('%d.%m.%Y · %H:%M'), html)

    def test_expiry_and_password_change(self):
        self.login()
        with patch.dict(os.environ, ADMIN_PASSWORD='geändert'):
            self.assertEqual(self.client.get('/subscriptions').status_code, 302)
        with patch('time.time', return_value=time.time() + 30*86400 + 5):
            self.assertEqual(self.client.get('/subscriptions').status_code, 302)

    def test_revoke_by_identifier_without_jwt(self):
        with self.app.app_context():
            key = auth.create_auth_token(17, auth.get_consistent_hash('pw'))['token']
            identifier = db.session.get(AuthToken, key).token_identifier
        self.login()
        page = self.client.get('/auth-tokens')
        self.assertNotIn(key, page.text)
        url = f'/api/auth-token/17/{identifier}'
        self.assertIn(url, page.text)
        self.assertEqual(self.client.delete(url, headers={'X-WB-Admin': '1'}).status_code, 200)
        with self.app.app_context():
            self.assertFalse(db.session.get(AuthToken, key).is_active)
