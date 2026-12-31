"""Schutz der Serverlogs bei normalen Anfragen und Fehlern."""

import os
import unittest
from unittest.mock import patch

from flask import request

from app import db
from app.logging_utils import WalkingBusFlask
from registration_app import create_app as create_registration

from .bus_case import BusCase


class RequestLoggingTests(unittest.TestCase):
    def test_error_keeps_route_and_location_without_values(self):
        app = WalkingBusFlask(__name__)
        app.debug = False

        @app.get('/temp-login/<token>')
        def fail(token):
            raise ValueError(f'Login für {token} fehlgeschlagen')

        with app.test_client() as client, self.assertLogs(app.logger, 'ERROR') as logs:
            response = client.get('/temp-login/PrivateCode?token=PrivateQuery')
            self.assertEqual(request.environ['wb.route'], '/temp-login/<token>')
        self.assertEqual(response.status_code, 500)
        output = '\n'.join(logs.output)
        self.assertIn('GET /temp-login/<token>', output)
        self.assertIn('ValueError', output)
        self.assertIn('test_logging.py', output)
        self.assertNotIn('Private', output)

    @patch.dict(os.environ, {'FLASK_DEBUG': '1', 'DATABASE_URL': 'sqlite://',
                             'SCHOOL_COORDINATES': '50,7', 'SCHOOL_RADIUS': '30'})
    @patch('registration_app.services.geocoding_service.requests.get')
    def test_registration_without_debugger_or_personal_data(self, get):
        app = create_registration()
        self.assertFalse(app.debug)
        get.return_value.status_code = 200
        get.return_value.json.return_value = [{'lat': '50.00123', 'lon': '7.01234'}]
        with app.app_context():
            db.create_all()
            self.addCleanup(db.engine.dispose)
        with self.assertLogs('registration_app', 'INFO') as logs:
            response = app.test_client().post('/api/register', json={
                'address': 'PrivateAdresse', 'phone': '017612345678',
                'privacy_acknowledged': True,
                'child_first_name': 'PrivateVorname', 'child_last_name': 'PrivateNachname',
                'school_class': '1a', 'accompaniment_type': 'companion',
            })
        self.assertEqual(response.status_code, 201)
        output = '\n'.join(logs.output)
        self.assertNotIn('Private', output)
        self.assertNotIn('50.00123', output)
        self.assertNotIn('017612345678', output)


class AccountLoggingTests(BusCase):
    def test_participant_and_login_values_stay_out_of_logs(self):
        with self.assertLogs(self.app.logger, 'DEBUG') as logs:
            response = self.client.post('/api/participants', json={'station_id': 73, 'name': 'PrivateName'})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json['name'], 'PrivateName')
            self.assertEqual(self.client.delete(f"/api/participants/{response.json['id']}").status_code, 200)
            self.assertEqual(self.client.delete('/api/temp-token/PrivateKey').status_code, 404)
            self.assertEqual(self.client.post('/api/pwa-status', json={
                'is_installed': True, 'user_agent': 'PrivateAgent',
            }).status_code, 200)
        output = '\n'.join(logs.output)
        self.assertNotIn('Private', output)
        self.assertNotIn(self.token[:10], output)
