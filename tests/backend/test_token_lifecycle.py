import base64
import os
from datetime import datetime, timedelta
from unittest.mock import patch

import jwt
from sqlalchemy.exc import SQLAlchemyError

from app import auth, db
from app.init_buses import init_walking_buses
from app.models import AuthToken, PushSubscription, TempToken, WalkingBus

from .support import DatabaseCase


class TokenLifecycle(DatabaseCase):
    def setUp(self):
        super().setUp()
        db.session.add(WalkingBus(id=1, name='Default Bus', password='pw'))
        db.session.commit()
        self.token = auth.create_auth_token(1, 'hash')['token']
        self.client.set_cookie('auth_token', self.token)
        self.record = db.session.get(AuthToken, self.token)

    @patch.dict(os.environ, WALKING_BUSES='1:Default Bus:pw')
    def test_v107b_session_survives_restart_restore_and_renewal(self):
        # v1.07b speicherte den Liniennamen zusätzlich im signierten Token.
        payload = jwt.decode(self.token, auth.SECRET_KEY, algorithms=['HS256'])
        payload.update(walking_bus_name='Default Bus', bus_password_hash=auth.get_consistent_hash('pw'))
        legacy = jwt.encode(payload, auth.SECRET_KEY, algorithm='HS256')
        self.record.id = legacy
        self.record.is_pwa_installed = True
        self.record.expires_at = datetime.now() + auth.INACTIVITY / 2
        subscription = PushSubscription(walking_bus_id=1, token_identifier=self.record.token_identifier,
                                        endpoint='https://example.invalid/push', auth='test', p256dh='test',
                                        participant_ids=[1, 2])
        db.session.add(subscription)
        db.session.commit()

        init_walking_buses()
        self.client.set_cookie('auth_token', legacy)
        self.assertEqual(self.client.get('/pwa-login/previous').location, '/')
        self.assertEqual(self.client.get('/api/check-auth-cookie').json['auth_token'], legacy)
        restored = self.app.test_client()
        self.assertTrue(restored.post('/api/check-auth-localstorage', json={'token': legacy}).json['success'])
        renewed = restored.post('/api/auth-activity').json['new_auth_token']
        self.assertEqual(restored.get('/api/check-auth-cookie').json['auth_token'], renewed)
        self.assertTrue(db.session.get(AuthToken, renewed).is_pwa_installed)
        self.assertEqual(subscription.get_current_auth_token().id, renewed)
        self.assertEqual(subscription.participant_ids, [1, 2])
        self.assertFalse(self.client.get('/api/check-auth-cookie').json['authenticated'])

    def test_password_change_keeps_new_logins(self):
        old, fresh = self.app.test_client(), self.app.test_client()
        with patch.dict(os.environ, WALKING_BUSES='42:Linie:alt'):
            self.assertEqual(old.post('/login', data={'password': 'alt'}).status_code, 200)
            link = old.get('/api/generate-temp-token').json['url']
        with patch.dict(os.environ, WALKING_BUSES='42:Linie:neu'):
            self.assertEqual(fresh.post('/login', data={'password': 'neu'}).status_code, 200)
            self.assertEqual(old.get('/api/live-state').status_code, 401)
            self.assertEqual(old.get(link, headers={'Accept': 'application/json'}).status_code, 401)
            # Auch ein verspätet eingetragenes Token der alten Konfiguration bleibt isoliert.
            stale = auth.create_auth_token(42, auth.get_consistent_hash('alt'))['token']
            old.set_cookie('auth_token', stale)
            self.assertFalse(old.get('/api/check-auth-cookie').json['authenticated'])
            self.assertFalse(old.post('/api/check-auth-localstorage', json={'token': stale}).json['success'])
            self.assertEqual(old.get('/api/live-state').status_code, 401)
            self.assertEqual(fresh.get('/api/live-state').status_code, 200)
            self.assertTrue(self.record.is_active)

    def test_long_bus_name_login_share_renew_and_pwa(self):
        name = 'Ö' * 100
        with patch.dict(os.environ, WALKING_BUSES=f'43:{name}:pw'):
            client = self.app.test_client()
            token = client.post('/login', data={'password': 'pw'}).json['auth_token']
            self.assertLessEqual(len(token), 512)
            db.session.get(AuthToken, token).expires_at = datetime.now() + auth.INACTIVITY / 2
            db.session.commit()
            self.assertIn('new_auth_token', client.post('/api/auth-activity').json)
            link = client.get('/api/generate-temp-token').json
            self.assertEqual(db.session.get(TempToken, link['token']).walking_bus_name, name)
            guest = self.app.test_client()
            headers = {'Accept': 'application/json'}
            self.assertTrue(guest.get(link['url'], headers=headers).json['success'])
            guest.post('/api/pwa-setup', json={'browser_token': 'longname'})
            self.assertTrue(guest.get('/pwa-login/longname', headers=headers).json['success'])

    def test_inactivity(self):
        self.record.last_used = datetime.now() - auth.INACTIVITY + timedelta(days=1)
        db.session.commit()
        previous = self.record.last_used
        self.assertTrue(self.client.get('/api/check-auth-cookie').json['authenticated'])
        self.assertEqual(self.record.last_used, previous)
        self.assertEqual(self.client.post('/api/auth-activity').status_code, 200)
        self.assertGreater(self.record.last_used, previous)
        self.assertIsNone(self.record.invalidated_at)
        self.record.last_used = datetime.now() - auth.INACTIVITY
        db.session.commit()
        self.assertEqual(self.client.post('/api/auth-activity').status_code, 401)
        self.assertFalse(self.client.post('/api/check-auth-localstorage',
                                         json={'token': self.token}).json['success'])
        auth.cleanup_expired_auth_tokens()
        self.assertFalse(self.record.is_active)
        self.assertIsNotNone(self.record.invalidated_at)

    def test_renewal_and_cleanup(self):
        self.record.expires_at = datetime.now() + auth.INACTIVITY / 2
        self.record.is_pwa_installed = True
        db.session.commit()
        new_id = self.client.post('/api/auth-activity').json['new_auth_token']
        new = db.session.get(AuthToken, new_id)
        self.assertTrue(new.is_pwa_installed)
        self.assertEqual(new.renewed_from, self.token)
        self.assertEqual(new.token_identifier, self.record.token_identifier)
        self.assertFalse(self.record.is_active)
        self.record.invalidated_at = datetime.now() - auth.RETENTION + timedelta(hours=1)
        db.session.commit()
        self.assertEqual(auth.cleanup_old_tokens(), 0)
        self.record.invalidated_at = datetime.now() - auth.RETENTION
        db.session.commit()
        self.assertEqual(auth.cleanup_old_tokens(), 1)
        self.assertIsNone(db.session.get(AuthToken, self.token))
        self.assertIsNone(new.renewed_from)
        self.assertTrue(auth.token_usable(new))

    def test_share_link_can_be_reused_until_revoked(self):
        response = self.client.get('/api/generate-temp-token')
        self.assertEqual(response.status_code, 200)
        link = response.json['share_url']
        image = base64.b64decode(response.json['qr_code'], validate=True)
        self.assertEqual(image[:8], b'\x89PNG\r\n\x1a\n')
        headers = {'Accept': 'application/json'}
        for _ in range(2):
            guest = self.app.test_client()
            self.assertTrue(guest.get(link, headers=headers).json['success'])
            self.assertTrue(guest.get('/api/check-auth-cookie').json['authenticated'])
            self.assertEqual(guest.get('/logout').status_code, 200)
            self.assertFalse(guest.get('/api/check-auth-cookie').json['authenticated'])

        revoked = self.client.delete('/api/temp-token/' + response.json['token'])
        self.assertEqual(revoked.status_code, 200)
        self.assertEqual(self.app.test_client().get(link, headers=headers).status_code, 401)

    def test_share_message_matches_stored_expiry_in_bus_timezone(self):
        from zoneinfo import ZoneInfo
        with patch.object(auth, 'TIMEZONE', ZoneInfo('Europe/Berlin')):
            generated = self.client.get('/api/generate-temp-token').json
            token = db.session.get(TempToken, generated['token'])
            self.assertEqual(generated['url'], generated['share_url'])
            self.assertTrue(generated['message'].endswith('\n\n' + generated['url']))
            self.assertIn(token.expiry.astimezone(auth.TIMEZONE).strftime('%d.%m.%Y, %H:%M Uhr'),
                          generated['message'])
            self.assertEqual(self.client.get('/api/temp-tokens').json['tokens'][0]['message'],
                             generated['message'])

            # Auch nach einem Tageswechsel zählt die gespeicherte Frist, unabhängig von der aktuellen ENV.
            for month, hour in ((1, '00:15'), (7, '01:15')):
                token.expiry = datetime(2099, month, 5, 23, 15, tzinfo=ZoneInfo('UTC')).astimezone().replace(tzinfo=None)
                db.session.commit()
                link = self.client.get('/api/temp-tokens').json['tokens'][0]
                self.assertIn(f'06.{month:02}.2099, {hour} Uhr', link['message'])
                self.assertEqual(datetime.fromisoformat(link['expires_at']).timestamp(), token.expiry.timestamp())
            token.expiry = datetime.now() - timedelta(seconds=1)
            db.session.commit()
            self.assertEqual(self.client.get('/api/temp-tokens').json['tokens'], [])

    def test_pwa_install_from_share_link_without_browser_cookies_then_restart(self):
        headers = {'Accept': 'application/json'}
        link = self.client.get('/api/generate-temp-token').json['share_url']
        browser = self.app.test_client()
        self.assertTrue(browser.get(link, headers=headers).json['success'])
        browser.post('/api/pwa-setup', json={'browser_token': 'Install'})
        path = '/pwa-login/Install'

        # Die frisch installierte App hat weder Cookies noch lokalen Speicher des Browsers.
        installed = self.app.test_client()
        self.assertIn('js/pwa-login.js', installed.get(path).text)
        login = installed.get(path, headers=headers)
        self.assertTrue(login.cache_control.no_store)
        self.assertTrue(login.json['success'])
        token = login.json['auth_token']
        self.assertEqual(installed.get_cookie('auth_token').value, token)
        self.assertIsNone(db.session.get(TempToken, 'Install'))

        # Der verbrauchte Installationslink bleibt die Start-URL.
        start = installed.get(path)
        self.assertEqual((start.status_code, start.location), (302, '/'))
        self.assertTrue(start.cache_control.no_store and start.cache_control.private)
        self.assertFalse(any(value.startswith('auth_token=') for value in start.headers.getlist('Set-Cookie')))
        self.assertEqual(installed.get('/api/check-auth-cookie').json['auth_token'], token)

        installed.delete_cookie('auth_token')
        self.assertIn('js/pwa-login.js', installed.get(path).text)
        self.assertTrue(installed.post('/api/check-auth-localstorage', json={'token': token}).json['success'])
        self.assertEqual(installed.get(path).location, '/')

    def test_pwa_start_with_cookie_leaves_installation_and_activity_untouched(self):
        self.client.post('/api/pwa-setup', json={'browser_token': 'Pending'})
        yesterday = datetime.now() - timedelta(hours=12)
        self.record.last_used = yesterday
        db.session.commit()
        start = self.client.get('/pwa-login/Pending')
        self.assertEqual((start.status_code, start.location), (302, '/'))
        self.assertIsNotNone(db.session.get(TempToken, 'Pending'))
        self.assertTrue(self.record.is_active)
        self.assertEqual(self.record.last_used, yesterday)
        self.assertEqual(AuthToken.query.count(), 1)

    def test_pwa_start_rejects_invalid_expired_and_inactive_cookies(self):
        path = '/pwa-login/previous'
        for token in ('broken', jwt.encode({'exp': 1}, auth.SECRET_KEY, algorithm='HS256')):
            self.client.set_cookie('auth_token', token)
            self.assertIn('js/pwa-login.js', self.client.get(path).text)
        self.client.set_cookie('auth_token', self.token)
        with patch.dict(os.environ, WALKING_BUSES='1:Default Bus:changed'):
            self.assertIn('js/pwa-login.js', self.client.get(path).text)
        self.record.last_used = datetime.now() - auth.INACTIVITY - timedelta(minutes=1)
        db.session.commit()
        self.assertIn('js/pwa-login.js', self.client.get(path).text)
        self.record.last_used = datetime.now()
        self.record.invalidate('Revoked')
        db.session.commit()
        self.assertIn('js/pwa-login.js', self.client.get(path).text)

    def test_pwa_start_retries_in_browser_after_temporary_database_failure(self):
        with patch('app.routes.pwa.valid_login_token', side_effect=SQLAlchemyError('unavailable')):
            response = self.client.get('/pwa-login/previous')
        self.assertIn('js/pwa-login.js', response.text)
        self.assertEqual(self.client.get('/pwa-login/previous').location, '/')

    def test_pwa(self):
        browser = 'testpwa'
        response = self.client.post('/api/pwa-setup', json={'browser_token': browser})
        self.assertEqual(response.status_code, 200)
        result = self.client.get('/pwa-login/' + browser, headers={'Accept': 'application/json'})
        self.assertTrue(result.json['success'])
        self.assertFalse(self.record.is_active)
        self.assertTrue(db.session.get(AuthToken, result.json['auth_token']).is_pwa_installed)

    def test_pwa_after_logout_returns_json_and_allows_new_install(self):
        path = '/pwa-login/previous'
        setup = {'browser_token': 'previous'}
        headers = {'Accept': 'application/json'}
        self.client.post('/api/pwa-setup', json=setup)
        self.client.get('/logout')
        guest = self.app.test_client()
        result = guest.get(path, headers=headers)
        self.assertEqual(result.status_code, 401)
        self.assertFalse(result.json['success'])
        self.assertIsNone(db.session.get(TempToken, 'previous'))
        fresh = auth.create_auth_token(1, 'hash')['token']
        self.client.set_cookie('auth_token', fresh)
        self.client.post('/api/pwa-setup', json=setup)
        self.assertTrue(guest.get(path, headers=headers).json['success'])
        self.assertEqual(guest.get(path, headers=headers).status_code, 401)

    def test_pwa_preparation_uses_current_session_after_new_login(self):
        setup = {'browser_token': 'same'}
        self.client.post('/api/pwa-setup', json=setup)
        self.client.get('/logout')
        fresh = auth.create_auth_token(1, 'hash')['token']
        self.client.set_cookie('auth_token', fresh)
        self.client.post('/api/pwa-setup', json=setup)
        result = self.app.test_client().get('/pwa-login/same', headers={'Accept': 'application/json'})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(db.session.get(AuthToken, result.json['auth_token']).renewed_from, fresh)

    def test_expired_jwt(self):
        expired = auth.jwt.encode({'exp': 1}, auth.SECRET_KEY, algorithm='HS256')
        self.client.set_cookie('auth_token', expired)
        self.assertEqual(self.client.post('/api/auth-activity').status_code, 401)

    def test_background_request(self):
        yesterday = datetime.now() - timedelta(hours=12)
        self.record.last_used = yesterday
        db.session.commit()
        self.assertEqual(self.client.get('/api/live-state').status_code, 200)
        self.assertEqual(self.record.last_used, yesterday)
