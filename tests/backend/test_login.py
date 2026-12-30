import os
from unittest.mock import patch

from .bus_case import BusCase


class LoginTests(BusCase):
    def test_login_after_logout_with_one_bus(self):
        self.assertEqual(self.client.get('/logout').status_code, 200)
        html = self.client.get('/login').text
        self.assertIn('id="loginForm"', html)
        self.assertNotIn('name="walking_bus"', html)
        self.assertIn('name="password"', html)
        self.assertTrue(self.client.post('/login', data={'password': 'pw'}).json['success'])
        self.assertTrue(self.client.get('/api/check-auth-cookie').json['authenticated'])

        with patch.dict(os.environ, WALKING_BUSES=''):
            self.assertNotIn('id="loginForm"', self.client.get('/login').text)

    def test_pwa_start_shows_the_login_landscape_without_menu(self):
        response = self.app.test_client().get('/pwa-login/Example123')
        self.assertTrue(response.cache_control.no_store)
        self.assertIn('class="login-bus"', response.text)
        self.assertIn('js/pwa-login.js', response.text)
        self.assertIn('id="pwa-start" role="status" class="visually-hidden"', response.text)
        self.assertNotIn('spinner-border', response.text)
        self.assertNotIn('id="app-menu"', response.text)
        self.assertNotIn('id="install-hint"', response.text)

    def test_login_pages_use_the_menu_version_without_navigation(self):
        from app.routes import app_cache
        with patch.object(app_cache, 'APP_VERSION', 'v1.07b'):
            for path in ['/login', '/temp-login/expired']:
                with self.subTest(path=path):
                    html = self.client.get(path).text
                    self.assertIn('v1.07b', html)
                    self.assertIn('https://github.com/frizzle0815/walking-bus-organizer', html)
                    self.assertNotIn('unknown', html)
                    self.assertNotIn('id="app-menu"', html)
                    self.assertNotIn('id="install-hint"', html)
        self.assertIn('Mit Passwort anmelden', html)
        self.assertEqual(self.client.get('/temp-login/expired', headers={'Accept': 'application/json'}).status_code, 401)
