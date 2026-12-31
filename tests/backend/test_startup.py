"""Startprüfung für die drei Portainer-Dienste."""

import os
import unittest
from unittest.mock import patch

from app.startup import check_settings


class StartupTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {
            'DATABASE_URL': 'postgresql://walkingbus:DbTest@db:5432/walkingbus',
            'SECRET_KEY': 'SecretTest',
            'ADMIN_PASSWORD': 'AdminTest',
            'VAPID_EMAIL': 'bus@example.org',
        }, clear=True)
        env.start()
        self.addCleanup(env.stop)

    def test_only_checks_settings_of_current_service(self):
        del os.environ['ADMIN_PASSWORD']
        with self.assertNoLogs('app.startup'):
            check_settings('scheduler')
            os.environ.update(ADMIN_PASSWORD='AdminTest', WALKING_BUSES='1:Nord:A,2:Süd:B')
            check_settings('web')
            del os.environ['WALKING_BUSES'], os.environ['VAPID_EMAIL']
            os.environ['SCHOOL_COORDINATES'] = '50.65,6.78'
            check_settings('registration')

    def test_missing_settings_are_reported_together_without_values(self):
        os.environ.update(SECRET_KEY='  ', WALKING_BUSES='1::BusTest',
                          DATABASE_URL='postgresql://walkingbus:@db:5432/walkingbus')
        with self.assertRaises(SystemExit) as result:
            check_settings('web')
        message = str(result.exception)
        for key in ('SECRET_KEY', 'WALKING_BUSES', 'POSTGRES_PASSWORD'):
            self.assertIn(key, message)
        self.assertNotIn('Test', message)
        self.assertNotIn('postgresql://', message)

    def test_invalid_database_url_never_appears_in_message(self):
        os.environ['DATABASE_URL'] = 'DbTest'
        with self.assertRaisesRegex(SystemExit, 'DATABASE_URL') as result:
            check_settings('scheduler')
        self.assertNotIn('DbTest', str(result.exception))

    def test_empty_or_invalid_bus_configuration(self):
        for value in ('', '1:Nord:', 'Name:Linie:A', '1:Nord:A,1:Süd:B'):
            with self.subTest(value=value), patch.dict(os.environ, WALKING_BUSES=value):
                with self.assertRaisesRegex(SystemExit, 'WALKING_BUSES'):
                    check_settings('web')

    def test_school_coordinates_can_be_configured_after_startup(self):
        for value in ('', '50', 'Text,7', '91,7', '50,181'):
            with self.subTest(value=value), patch.dict(os.environ, SCHOOL_COORDINATES=value):
                with self.assertLogs('app.startup', 'WARNING') as logs:
                    check_settings('registration')
                self.assertIn('SCHOOL_COORDINATES', logs.output[0])

    def test_missing_optional_settings_only_warn(self):
        os.environ.update(WALKING_BUSES='1:Schulweg:A', ADMIN_PASSWORD='', VAPID_EMAIL=' ')
        with self.assertLogs('app.startup', 'WARNING') as logs:
            check_settings('web')
        self.assertIn('ADMIN_PASSWORD', logs.output[0])
        self.assertIn('VAPID_EMAIL', logs.output[1])
