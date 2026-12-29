import os
from datetime import datetime, time, timedelta, timezone
from unittest.mock import Mock, patch

from requests import HTTPError

from app import db, TIMEZONE, WEEKDAY_MAPPING
from app.models import Participant, Weather, WeatherCalculation
from app.services.weather_service import WeatherService

from .bus_case import BusCase


class WeatherServiceTests(BusCase):
    def test_stale_weather_after_two_intervals(self):
        now = self.now.astimezone(timezone.utc).replace(tzinfo=None)
        row = WeatherCalculation(walking_bus_id=73, date=self.now.date(), precipitation=.2,
                                 icon='rain', pop=.3, last_updated=now - timedelta(minutes=20))
        db.session.add(row)
        data = self.client.get('/api/live-state').json['days'][self.date]['weather']['data']
        self.assertTrue(data['stale'])
        self.assertIsNone(data['pop'])
        with patch.dict(os.environ, WEATHER_UPDATE_INTERVAL_MINUTES='15'):
            data = self.client.get('/api/weather/get-calculations?date=' + self.date).json['data']
            self.assertFalse(data['stale'])
            self.assertEqual(data['expires_at'], self.now.timestamp() + 600)
            self.assertEqual(data['pop'], 1)
        row.last_updated = None
        self.assertTrue(self.client.get('/api/weather/get-calculations').json[self.date]['data']['stale'])

    @patch('app.services.weather_service.requests.get')
    def test_weather_recalculates_schedule_from_cached_snow(self, get):
        from app.services.push_service import PushService
        tomorrow = self.now.date() + timedelta(days=1)
        weekday = WEEKDAY_MAPPING[tomorrow.weekday()]
        stamp = datetime.combine(tomorrow, time(7), tzinfo=TIMEZONE).timestamp()
        api = f'/api/weather/get-calculations?date={tomorrow}'
        service = WeatherService()
        with patch('app.services.weather_service.get_current_time', return_value=self.now):
            service.save_records(dict(hourly=[dict(
                dt=stamp, weather=[dict(id=601, icon='13d')], snow={'1h': 1.2}, pop=.45)]))
        settings = self.client.get('/api/walking-bus-schedule').json
        for start, amount in [('07:20', .8), ('07:45', .3)]:
            before = settings.copy()
            settings[weekday] = dict(start=start, end='08:00', active=True)
            self.assertEqual(self.client.put('/api/walking-bus-schedule',
                                             json=dict(settings, previous=before)).status_code, 200)
            response = self.client.get(api).json['data']
            self.assertAlmostEqual(response['snow'], amount)
            self.assertAlmostEqual(response['precipitation'], amount)
            self.assertEqual(response['pop'], .45)
            self.assertEqual(response['precipitation_type'], 'snow')
        cached = WeatherCalculation.query.filter_by(walking_bus_id=73, date=tomorrow).one()
        payload = PushService._reminder(db.session.get(Participant, 100), tomorrow, True, None, cached, None, time(7, 20))
        self.assertIn('Schnee', payload['body'])
        self.assertNotIn('Regen', payload['body'])
        get.assert_not_called()

    @patch('app.services.weather_service.redis_client')
    @patch('app.services.weather_service.requests.get')
    def test_weather_job_and_shared_limit(self, get, redis):
        from app.scheduler_worker import refresh_weather
        redis.set.side_effect = [True, False]
        def record(hour):
            timestamp = datetime.combine(self.now.date(), time(hour), tzinfo=TIMEZONE).timestamp()
            return dict(dt=timestamp, weather=[dict(id=800, icon='01d')], pop=0)
        expired = dict(record(7), dt=record(7)['dt'] - 86400)
        get.return_value.json.return_value = dict(hourly=[expired, record(7)], daily=[record(12)])
        self.assertEqual(self.client.get('/api/live-state').status_code, 200)
        get.assert_not_called()
        refresh_weather(self.app)
        redis.set.assert_called_once_with(WeatherService.RATE_LIMIT_KEY, '1', nx=True, ex=600)
        with patch.dict(os.environ, ADMIN_PASSWORD='Admin-Test'):
            admin = self.app.test_client()
            admin.post('/verwaltung', data={'password': 'Admin-Test'})
            self.assertTrue(admin.post('/api/weather/update', headers={'X-WB-Admin': '1'}).json['skipped'])
        get.assert_called_once()
        redis.publish.assert_called_once()
        calculation = WeatherCalculation.query.filter_by(walking_bus_id=73, date=self.now.date()).one()
        self.assertEqual(calculation.calculation_type, 'hourly')
        self.assertEqual(self.client.get('/api/live-state').json['days'][self.date]['weather']['data']['icon'],
                         calculation.icon)
        before = Weather.query.count()
        self.assertEqual(before, 2)
        redis.set.side_effect = None
        with patch.object(WeatherService, 'update_weather_calculations', side_effect=ValueError), \
                self.assertLogs(self.app.logger, level='ERROR'):
            get.return_value.json.return_value = dict(hourly=[record(8)], daily=[record(12)])
            self.assertFalse(WeatherService().update_weather()['success'])
        self.assertEqual(Weather.query.count(), before)
        redis.publish.assert_called_once()

    @patch('app.services.weather_service.redis_client')
    @patch('app.services.weather_service.requests.get')
    def test_weather_backoff(self, get, redis):
        response = Mock(status_code=429, headers={'Retry-After': '1800'})
        response.raise_for_status.side_effect = HTTPError(response=response)
        get.return_value = response
        with patch.dict(os.environ, WEATHER_UPDATE_INTERVAL_MINUTES='20'):
            self.assertFalse(WeatherService().update_weather()['success'])
        redis.set.assert_called_once_with(WeatherService.RATE_LIMIT_KEY, '1', nx=True, ex=1200)
        redis.expire.assert_called_once_with(WeatherService.RATE_LIMIT_KEY, 1800)
        redis.publish.assert_not_called()
