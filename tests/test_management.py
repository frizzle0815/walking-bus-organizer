"""Verwaltung und Busanmeldung müssen voneinander unabhängig bleiben."""

import os
import tempfile
import time
import unittest
from unittest.mock import patch

from flask import Flask

from app import auth, db
from app.models import AuthToken, WalkingBus


class ManagementTests(unittest.TestCase):
    pages = ['/auth-tokens', '/subscriptions', '/scheduler', '/weather', '/weather/database']
    password = 'Test für Verwaltung'

    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, VAPID_KEY_STORAGE=tmp+'/keys.json'):
            from app.routes import bp
        cls.app = Flask('app')
        cls.app.config.update(TESTING=True, SECRET_KEY='test-secret', SQLALCHEMY_DATABASE_URI='sqlite://')
        db.init_app(cls.app)
        cls.app.register_blueprint(bp)
        with cls.app.app_context():
            db.create_all()
            db.session.add(WalkingBus(id=17, name='Test', password='pw'))
            db.session.commit()

    def setUp(self):
        env = patch.dict(os.environ, ADMIN_PASSWORD=self.password, WALKING_BUSES='17:Test:pw')
        env.start()
        self.addCleanup(env.stop)
        self.client = self.app.test_client()

    def login(self):
        result = self.client.post('/verwaltung', data={'password': self.password})
        self.assertEqual(result.status_code, 303)
        self.assertEqual(result.location, '/verwaltung')
        self.assertIn('HttpOnly', result.headers['Set-Cookie'])
        self.assertIn('Secure', result.headers['Set-Cookie'])
        self.assertIn('SameSite=Strict', result.headers['Set-Cookie'])

    def test_access_and_menu(self):
        for path in ['/', '/admin', '/companions', '/calendar', '/share', '/notifications']:
            html = self.client.get(path).text
            for link in self.pages + ['/verwaltung']:
                self.assertNotIn(f'href="{link}"', html)
        self.assertEqual(self.client.post('/verwaltung', data={'password': 'falsch'}).status_code, 401)
        with patch.dict(os.environ, ADMIN_PASSWORD=''):
            self.assertEqual(self.client.post('/verwaltung', data={'password': ''}).status_code, 503)
        self.login()
        home = self.client.get('/verwaltung')
        self.assertTrue(home.cache_control.no_store)
        for path in self.pages:
            self.assertIn(f'href="{path}"', home.text)
            page = self.client.get(path)
            self.assertEqual(page.status_code, 200)
            self.assertTrue(page.cache_control.no_store)
            self.assertIn('href="/verwaltung"', page.text)
            self.assertNotIn('js/activity.js', page.text)
        self.assertEqual(self.client.get('/api/live-state').status_code, 401)
        self.assertEqual(self.client.get('/api/weather/debug').status_code, 200)
        self.assertEqual(self.client.post('/api/weather/clear').status_code, 403)

    def test_bus_login_cannot_administer(self):
        self.assertEqual(self.client.post('/login', data={'password': 'pw'}).status_code, 200)
        for path in self.pages:
            response = self.client.get(path)
            self.assertEqual(response.status_code, 302)
            self.assertEqual(response.location, '/verwaltung')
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
        self.client.post('/verwaltung/abmelden')
        self.assertEqual(self.client.get('/scheduler').status_code, 302)
        self.assertEqual(self.client.get('/api/live-state').status_code, 200)

    def test_expiry_and_password_change(self):
        self.login()
        with patch.dict(os.environ, ADMIN_PASSWORD='geändert'):
            self.assertEqual(self.client.get('/subscriptions').status_code, 302)
        with patch('time.time', return_value=time.time() + 30*86400 + 5):
            self.assertEqual(self.client.get('/subscriptions').status_code, 302)

    def test_revoke_by_identifier_without_jwt(self):
        with self.app.app_context():
            key = auth.create_auth_token(17, 'Test', auth.get_consistent_hash('pw'))['token']
            identifier = db.session.get(AuthToken, key).token_identifier
        self.login()
        page = self.client.get('/auth-tokens')
        self.assertNotIn(key, page.text)
        url = f'/api/auth-token/17/{identifier}'
        self.assertIn(url, page.text)
        self.assertEqual(self.client.delete(url, headers={'X-WB-Admin': '1'}).status_code, 200)
        with self.app.app_context():
            self.assertFalse(db.session.get(AuthToken, key).is_active)
