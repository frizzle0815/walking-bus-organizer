import os
from datetime import datetime, time, timedelta, timezone
from unittest.mock import Mock, patch

from requests import HTTPError, Timeout

from app import db, TIMEZONE, WEEKDAY_MAPPING
from app.models import Participant, Weather, WeatherCalculation
from app.services.weather_service import WeatherService

from .bus_case import BusCase


class WeatherServiceTests(BusCase):
    @patch('app.services.weather_service.redis_client')
    @patch('app.services.weather_service.requests.get')
    def test_daily_forecast_uses_latest_fetch_after_timestamp_change(self, get, redis):
        service = WeatherService()
        days = [self.now + timedelta(days=i) for i in range(6)]

        def daily(day, hour, pop):
            return dict(dt=day.replace(hour=hour, minute=0).timestamp(),
                        weather=[dict(id=500)], rain=12, pop=pop)

        # Alte und neue Zeitreihen können denselben lokalen Tag mit
        # unterschiedlichen Uhrzeiten kennzeichnen.
        with patch('app.services.weather_service.get_current_time', return_value=self.now - timedelta(hours=4)):
            service.save_records({'daily': [daily(day, 12, .1) for day in days]})
            db.session.commit()
        get.return_value.json.side_effect = [
            dict(data=[dict(dt=self.now.timestamp(), precipitation=0)]),
            dict(data=[dict(dt=day.replace(minute=m).timestamp(), weather=[dict(id=800)], pop=0)
                       for day in days[:3] for m in (15, 30, 45)]),
            dict(data=[daily(day, 0, .8) for day in days]),
        ]
        with patch('app.services.weather_service.get_current_time', return_value=self.now):
            self.assertTrue(service.update_weather()['success'])
        forecasts = self.client.get('/api/weather/get-calculations').json
        live = self.client.get('/api/live-state').json['days']
        for offset, day in enumerate(days):
            date = day.date().isoformat()
            with self.subTest(offset=offset):
                data = forecasts[date]['data']
                self.assertEqual(data, live[date]['weather']['data'])
                self.assertFalse(data['stale'])
                if offset >= 3:
                    self.assertEqual(data['calculation_type'], 'daily')
                    self.assertEqual(data['pop'], .8)
                    self.assertEqual(data['last_updated'], self.now.isoformat())
                    self.assertEqual(data['expires_at'], self.now.timestamp() + 7200)
                elif offset > 0:
                    self.assertEqual(data['calculation_type'], '15min')

        # Erfolgreiche Kurzfristabrufe dürfen ausgefallene Tageswerte nicht auffrischen.
        later = self.now + timedelta(hours=2)
        with patch('app.services.weather_service.get_current_time', return_value=later), \
                patch('app.routes.weather.get_current_time', return_value=later):
            with self.assertLogs(self.app.logger, level='WARNING') as logs:
                service.save_records({'daily': [daily(days[3], 12, .5), daily(days[4], 12, .6)]})
            self.assertIn(str(days[5].date()), logs.output[0])
            service.update_weather_calculations()
            forecasts = self.client.get('/api/weather/get-calculations').json
            self.assertEqual(forecasts[str(days[3].date())]['data']['pop'], .5)
            self.assertTrue(forecasts[str(days[5].date())]['data']['stale'])

    def test_scene_weather_from_existing_forecast(self):
        tomorrow = self.now + timedelta(days=1)
        service = WeatherService()
        with patch('app.services.weather_service.get_current_time', return_value=self.now):
            service.save_records(dict(
                hourly=[dict(dt=self.now.replace(minute=0).timestamp(), weather=[dict(id=500, icon='10d')],
                             rain={'1h': 1}, temp=8, wind_speed=10)],
                daily=[dict(dt=tomorrow.replace(hour=12).timestamp(), weather=[dict(id=800, icon='01d')],
                            temp={'morn': -2, 'day': 9}, wind_speed=0)]))
            service.update_weather_calculations()
            db.session.commit()
        days = self.client.get('/api/live-state').json['days']
        weather = self.client.get('/api/weather/get-calculations').json
        for day, expected in [(self.date, (8, 36)), (tomorrow.date().isoformat(), (-2, 0))]:
            data = days[day]['weather']['data']
            self.assertEqual((data['temperature_c'], data['wind_kmh']), expected)
            self.assertEqual(data, weather[day]['data'])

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

    def test_completed_ride_shows_last_forecast_through_local_midnight(self):
        end = self.now.replace(hour=8, minute=0)
        updated = (end - timedelta(minutes=10)).astimezone(timezone.utc).replace(tzinfo=None)
        tomorrow = end.date() + timedelta(days=1)
        for date in (end.date(), tomorrow):
            db.session.add(WeatherCalculation(walking_bus_id=73, date=date, precipitation=.2,
                                             snow=.2, icon='snow', pop=.3, last_updated=updated))
        for now in (end, end.replace(hour=23, minute=59)):
            with self.subTest(now=now), patch('app.routes.live.get_current_time', return_value=now), \
                    patch('app.routes.weather.get_current_time', return_value=now):
                days = self.client.get('/api/live-state').json['days']
                self.assertEqual(days[self.date]['stateReason'], 'TIME_PASSED')
                data = days[self.date]['weather']['data']
                self.assertFalse(data['stale'])
                self.assertEqual(data['expires_at'], datetime.combine(tomorrow, time(), tzinfo=TIMEZONE).timestamp())
                self.assertEqual((data['icon'], data['snow'], data['pop']), ('snow', .2, 1))
                self.assertEqual(days[tomorrow.isoformat()]['weather']['data']['stale'],
                                 now >= end + timedelta(minutes=10))
                self.assertEqual(self.client.get('/api/weather/get-calculations').json[self.date]['data'], data)

    def test_later_weather_updates_preserve_today_and_refresh_tomorrow(self):
        today = self.now.date()
        tomorrow = today + timedelta(days=1)
        service = WeatherService()

        def refresh(now, rate):
            with patch('app.services.weather_service.get_current_time', return_value=now):
                service.save_records(dict(hourly=[
                    dict(dt=datetime.combine(day, time(7), tzinfo=TIMEZONE).timestamp(),
                         weather=[dict(id=500, icon='10d')], rain={'1h': rate}, pop=.5)
                    for day in (today, tomorrow)
                ]))
                service.update_weather_calculations()
                db.session.commit()

        def result(day):
            row = WeatherCalculation.query.filter_by(walking_bus_id=73, date=day).one()
            return row.precipitation, row.last_updated

        refresh(self.now, 1.5)
        refresh(self.now.replace(minute=55), 3)
        final = result(today)
        self.assertAlmostEqual(final[0], 2)
        refresh(self.now.replace(hour=8, minute=0), 0)
        self.assertEqual(result(today), final)
        self.assertEqual(result(tomorrow)[0], 0)

        # Eine Fahrplanänderung für morgen darf den heutigen Stand nicht verändern.
        url = '/api/walking-bus-schedule'
        previous = self.client.get(url).json
        changed = dict(previous, previous=previous)
        changed[WEEKDAY_MAPPING[tomorrow.weekday()]] = dict(start='07:30', end='08:00', active=True)
        with patch('app.services.weather_service.get_current_time', return_value=self.now.replace(hour=15)):
            self.assertEqual(self.client.put(url, json=changed).status_code, 200)
            self.assertEqual(result(today), final)

            # Nur wenn das Zeitfenster selbst geändert wird, passt der alte Wert nicht mehr.
            previous = self.client.get(url).json
            changed = dict(previous, previous=previous)
            changed[WEEKDAY_MAPPING[today.weekday()]] = dict(start='07:30', end='08:00', active=True)
            self.assertEqual(self.client.put(url, json=changed).status_code, 200)
            self.assertEqual(result(today)[0], 0)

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
        payload = PushService._reminder(db.session.get(Participant, 100), tomorrow, True, None, cached, None, version=0)
        self.assertIn('Schnee', payload['body'])
        self.assertNotIn('Regen', payload['body'])
        get.assert_not_called()

    @patch('app.services.weather_service.redis_client')
    @patch('app.services.weather_service.requests.get')
    def test_weather_job_and_shared_limit(self, get, redis):
        from app.scheduler_worker import refresh_weather
        redis.set.side_effect = [True, True, False]
        def record(hour):
            timestamp = datetime.combine(self.now.date(), time(hour), tzinfo=TIMEZONE).timestamp()
            return dict(dt=timestamp, weather=[dict(id=800, icon='01d')], pop=0)
        expired = dict(record(7), dt=record(7)['dt'] - 86400)
        quarters = [dict(record(7), dt=record(7)['dt'] + 60 * m, snow={'1h': 1.2},
                         temp=-2, wind_speed=5, pop=.4) for m in (15, 30, 45)]
        get.return_value.json.side_effect = [
            dict(data=[dict(dt=record(8)['dt'], precipitation=0)]),
            dict(data=[expired, *quarters]),
            dict(data=[record(12)]),
        ]
        self.assertEqual(self.client.get('/api/live-state').status_code, 200)
        get.assert_not_called()
        with patch('app.services.weather_service.get_current_time', return_value=self.now):
            refresh_weather(self.app)
        redis.set.assert_any_call(WeatherService.RATE_LIMIT_KEY, '1', nx=True, ex=600)
        redis.set.assert_any_call(WeatherService.LONG_RANGE_KEY, '1', nx=True, ex=3600)
        with patch.dict(os.environ, ADMIN_PASSWORD='Admin-Test'):
            admin = self.app.test_client()
            admin.post('/verwaltung', data={'password': 'Admin-Test'})
            self.assertTrue(admin.post('/api/weather/update', headers={'X-WB-Admin': '1'}).json['skipped'])
            self.assertEqual(len(admin.get('/api/weather/all').json['15min']), 3)
            self.assertEqual(admin.get('/api/weather/debug').json['types']['15min'], 3)
        self.assertEqual(get.call_count, 3)
        redis.publish.assert_called_once()
        calculation = WeatherCalculation.query.filter_by(walking_bus_id=73, date=self.now.date()).one()
        self.assertEqual(calculation.calculation_type, '15min')
        self.assertAlmostEqual(calculation.snow, .8)
        self.assertEqual((calculation.temperature_c, calculation.wind_kmh), (-2, 18))
        self.assertEqual(self.client.get('/api/live-state').json['days'][self.date]['weather']['data']['icon'],
                         calculation.icon)
        before = Weather.query.count()
        self.assertEqual(before, 5)
        redis.set.side_effect = None
        with patch.object(WeatherService, 'update_weather_calculations', side_effect=ValueError), \
                self.assertLogs(self.app.logger, level='ERROR'):
            get.return_value.json.side_effect = [dict(data=[dict(dt=record(9)['dt'], precipitation=1)]),
                                                 dict(data=[record(8)]), dict(data=[record(12)])]
            self.assertFalse(WeatherService().update_weather()['success'])
        self.assertEqual(Weather.query.count(), before)
        redis.publish.assert_called_once()

    @patch('app.services.weather_service.redis_client')
    @patch('app.services.weather_service.requests.get')
    def test_v4_bounded_pagination_and_short_refresh(self, get, redis):
        service = WeatherService()
        redis.set.side_effect = [True, False]

        def page(cursor):
            return dict(data=[dict(dt=cursor)], next=f'https://example.org/?start={cursor + 1}&appid=external')

        get.return_value.json.side_effect = [page(1), page(2), page(9), page(3), page(4), page(5),
                                             page(1), page(2)]
        full = service.fetch_weather_data()
        self.assertEqual([row['dt'] for row in full['15min']], [2, 3, 4, 5])
        self.assertEqual(full['daily'], [dict(dt=9)])
        short = service.fetch_weather_data()
        self.assertEqual(short['15min'], [dict(dt=2)])
        self.assertFalse(short['daily'])
        calls = get.call_args_list
        self.assertEqual([c.args[0].split('/')[-1] for c in calls],
                         ['1min', '15min', '1day', '15min', '15min', '15min', '1min', '15min'])
        self.assertEqual([c.kwargs['params'].get('start') for c in calls[3:6]], [3, 4, 5])
        for c in calls:
            self.assertTrue(c.args[0].startswith('https://api.openweathermap.org/data/4.0/onecall/timeline/'))
            self.assertEqual(c.kwargs['params']['appid'], 'test')
            self.assertEqual(c.kwargs['params']['units'], 'metric')
            self.assertFalse(c.kwargs['allow_redirects'])

    @patch('app.services.weather_service.redis_client')
    @patch('app.services.weather_service.requests.get')
    def test_partial_outage_and_invalid_records_keep_cached_forecast(self, get, redis):
        service = WeatherService()
        stamp = self.now.replace(minute=15).timestamp()
        quarter = dict(dt=stamp, weather=[dict(id=500)], rain={'1h': 2})
        service.save_records({'15min': [quarter]})
        db.session.commit()
        get.return_value.json.side_effect = [
            Timeout('private-url'),
            dict(data=[None, dict(quarter, rain={'1h': -1}), dict(quarter, weather=[]), dict(quarter, weather=[None])]),
            dict(data=[dict(dt=stamp, weather=[dict(id=601)], snow=24, pop=.7)])]
        with self.assertLogs(self.app.logger, level='WARNING') as logs:
            self.assertTrue(service.update_weather()['success'])
        self.assertNotIn('private-url', str(logs.output))
        self.assertEqual(Weather.query.filter_by(forecast_type='15min').one().total_precipitation, 2)
        self.assertEqual(Weather.query.filter_by(forecast_type='daily').one().snow, 24)
        redis.publish.reset_mock()
        get.return_value.json.side_effect = [dict(data=[]), dict(data=[dict(quarter, pop=2)]), {}]
        with self.assertLogs(self.app.logger, level='WARNING'):
            self.assertFalse(service.update_weather()['success'])
        redis.publish.assert_not_called()

    def test_daily_totals_and_explicit_hourly_rates(self):
        day = datetime(2027, 3, 28, 12, tzinfo=TIMEZONE)
        record = dict(dt=day.timestamp(), weather=[dict(id=600)], snow={'1h': 1}, rain=2)
        with patch('app.services.weather_service.get_current_date', return_value=day.date()):
            WeatherService().save_records({'daily': [record]})
        cached = Weather.query.one()
        self.assertEqual((cached.total_precipitation, cached.snow), (25, 23))

    @patch('app.services.weather_service.redis_client')
    @patch('app.services.weather_service.requests.get')
    def test_second_page_throttled_stops_pagination_and_hides_api_key(self, get, redis):
        page = Mock(status_code=200)
        page.json.return_value = dict(data=[{'dt': 1}], next='?start=2')
        limited = Mock(status_code=429, headers={})
        limited.raise_for_status.side_effect = HTTPError('secret-url', response=limited)
        get.side_effect = [page, page, page, limited]
        result = WeatherService().update_weather()
        self.assertFalse(result['success'])
        self.assertIn('429', result['message'])
        self.assertNotIn('secret-url', result['message'])
        self.assertEqual(get.call_count, 4)
        redis.expire.assert_called_once_with(WeatherService.RATE_LIMIT_KEY, 3600)
        redis.publish.assert_not_called()

    def test_expiry_tracks_the_refresh_interval_at_fetch_time(self):
        service = WeatherService()
        updated = self.now.astimezone(timezone.utc).replace(tzinfo=None)
        for kind, offset, minutes in [('15min', 0, 20), ('15min', 1, 120), ('daily', 0, 120),
                                      ('combined-daily', 2, 120), ('minutely', 0, 20)]:
            row = WeatherCalculation(date=self.now.date() + timedelta(days=offset),
                                     calculation_type=kind, last_updated=updated)
            self.assertEqual(service.expires_at(row, time(7, 30)), self.now.timestamp() + minutes * 60)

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
