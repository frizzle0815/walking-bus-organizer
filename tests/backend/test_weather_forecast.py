from datetime import datetime, time, timedelta, timezone
from unittest import TestCase
from unittest.mock import patch
from zoneinfo import ZoneInfo

from app import TIMEZONE
from app.models import Weather, WalkingBusSchedule
from app.services.weather_forecast import Forecast, precipitation_kind


class WeatherForecastTests(TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 28, 7, 20, tzinfo=TIMEZONE)
        self.start = self.now.astimezone(timezone.utc).replace(tzinfo=None)
        self.plan = WalkingBusSchedule(monday=True, monday_start=time(7, 20), monday_end=time(8))

    def minute(self, offset, rate):
        return Weather(timestamp=self.start + timedelta(minutes=offset),
                       forecast_type='minutely', precipitation=rate)

    def hourly(self, hour, amount, pop, snow=0, icon='overcast-rain'):
        return Weather(timestamp=self.start + timedelta(minutes=hour*60-20),
                       forecast_type='hourly', total_precipitation=amount, snow=snow,
                       pop=pop, weather_icon=icon)

    def calculate(self, *rows, before=False):
        now = self.now - timedelta(days=1) if before else self.now
        return Forecast(rows).calculate(self.now.date(), self.plan, now)

    def quarter(self, index, rate, pop, snow=0):
        return Weather(timestamp=self.start + timedelta(minutes=index * 15 - 5),
                       forecast_type='15min', total_precipitation=rate, snow=snow, pop=pop)

    def test_quarter_rates_are_per_hour_and_only_overlapping_minutes_count(self):
        self.plan.monday_end = time(7, 45)
        first = self.quarter(0, 6, .35)
        second = self.quarter(1, 4, .6, snow=4)
        first.temperature_c, second.temperature_c = 5, 0
        first.wind_kmh, second.wind_kmh = 9, 22
        result = self.calculate(first, second, self.quarter(2, 60, 1), self.hourly(0, 80, 1), before=True)
        details = result['calculation_details']
        self.assertEqual(details['coverage_type'], '15min')
        self.assertEqual([r['minutes'] for r in details['records']], [10, 15])
        self.assertEqual([r['contribution'] for r in details['records']], [1, 1])
        data = result['result']
        self.assertEqual((data['precipitation'], data['snow'], data['pop']), (2, 1, .6))
        self.assertEqual((data['temperature_c'], data['wind_kmh']), (2, 22))

    def test_minutes_override_quarters_but_use_their_snow_fraction(self):
        minutes = [self.minute(i, 0) for i in range(10)]
        minutes[0].precipitation = 6
        rows = [self.quarter(0, 4, .3, snow=2), self.quarter(1, 4, .5, snow=4)]
        self.assertIsNone(self.calculate(*minutes, *rows))
        data = self.calculate(*minutes, *rows, self.hourly(0, 0, 0))['result']
        self.assertAlmostEqual(data['precipitation'], 1.1)
        self.assertAlmostEqual(data['snow'], 1.05)
        self.assertEqual(data['pop'], 1)

    def test_temperature_and_peak_wind_only_during_ride(self):
        self.plan.monday_start, self.plan.monday_end = time(7, 50), time(8, 20)
        hours = [self.hourly(i, 0, 0) for i in range(3)]
        for hour, temperature, wind in zip(hours, (3, 12, 21), (30, 12, 90)):
            hour.temperature_c, hour.wind_kmh = temperature, wind
        data = self.calculate(*hours, self.minute(30, 0))['result']
        self.assertEqual((data['temperature_c'], data['wind_kmh']), (9, 30))

    def test_exact_minutes_exclude_end_and_override_wet_hour(self):
        minutes = [self.minute(i, 0) for i in range(40)]
        hour = self.hourly(0, 5, .85)
        forecast = self.calculate(*minutes, self.minute(-1, 21), self.minute(40, 60), hour)
        self.assertEqual(forecast['calculation_details']['coverage_type'], 'minutely')
        self.assertEqual(forecast['result']['precipitation'], 0)
        self.assertEqual(forecast['result']['pop'], 0)
        self.assertNotIn('rain', forecast['result']['icon'])
        minutes[-1].precipitation = .06
        wet = self.calculate(*minutes, hour)['result']
        self.assertAlmostEqual(wet['precipitation'], .001)
        self.assertEqual(wet['pop'], 1)

    def test_only_missing_minutes_use_hourly_rate(self):
        minutes = [self.minute(i, 3) for i in range(41) if i != 12]
        result = self.calculate(*minutes, self.hourly(0, 6, .25, snow=6, icon='snow'))
        self.assertEqual(result['calculation_details']['coverage_type'], 'combined')
        self.assertAlmostEqual(result['result']['precipitation'], 2.05)
        self.assertAlmostEqual(result['result']['snow'], 2.05)
        self.assertEqual(result['result']['pop'], 1)
        self.assertIsNone(self.calculate(*minutes))

    def test_cross_hour_mixed_precipitation_and_probability(self):
        self.plan.monday_start, self.plan.monday_end = time(7, 50), time(8, 20)
        rows = [self.hourly(0, 6, .65), self.hourly(1, 3, .7, snow=3), self.hourly(2, 20, 1)]
        forecast = self.calculate(*rows, before=True)
        result = forecast['result']
        self.assertAlmostEqual(result['precipitation'], 2)
        self.assertAlmostEqual(result['snow'], 1)
        self.assertEqual(result['pop'], .7)
        self.assertEqual(result['icon'], 'sleet')
        self.assertEqual(precipitation_kind(2, 1, result['icon']), 'mixed')
        self.assertEqual([r['minutes'] for r in forecast['calculation_details']['records']], [10, 20])

    def test_future_probability_survives_zero_amount(self):
        hour = self.hourly(0, 0, .35)
        self.assertEqual(self.calculate(hour, before=True)['result']['pop'], .35)
        self.assertEqual(self.calculate(hour)['result']['pop'], 0)
        hour.total_precipitation = .01
        self.assertEqual(self.calculate(hour)['result']['pop'], 1)

    def test_daily_scales_to_exact_duration_even_on_unscheduled_weekday(self):
        self.plan.monday = False
        daily = Weather(timestamp=self.start + timedelta(hours=5), forecast_type='daily',
                        total_precipitation=24, pop=.8, snow=24, weather_icon='snow')
        result = self.calculate(daily, before=True)['result']
        self.assertAlmostEqual(result['precipitation'], 40 / 60)
        self.assertAlmostEqual(result['snow'], 40 / 60)
        self.assertEqual(result['pop'], .8)
        self.assertEqual(precipitation_kind(result['precipitation'], result['snow'], result['icon']), 'snow')
        self.plan.monday_end = time(7, 20)
        self.assertIsNone(self.calculate(daily))

    def test_partial_hourly_horizon_falls_back_to_daily_only_for_gap(self):
        self.plan.monday_end = time(8, 15)
        daily = Weather(timestamp=self.start + timedelta(hours=5), forecast_type='daily',
                        total_precipitation=24, pop=.7, snow=0, weather_icon='rain')
        forecast = self.calculate(self.hourly(0, 3, .4), daily, before=True)
        self.assertAlmostEqual(forecast['result']['precipitation'], 2.25)
        self.assertEqual(forecast['result']['pop'], .7)

    def test_daily_uses_local_day_length_at_dst_boundary(self):
        zone = ZoneInfo('Europe/Berlin')
        plan = WalkingBusSchedule(sunday_start=time(7), sunday_end=time(7, 30))
        with patch('app.services.weather_forecast.TIMEZONE', zone), patch('app.services.cleanup_service.TIMEZONE', zone):
            for stamp, hours in [(datetime(2027, 3, 28, 11), 23), (datetime(2027, 10, 31, 11), 25)]:
                daily = Weather(timestamp=stamp, forecast_type='daily',
                                total_precipitation=hours, pop=.6, snow=0)
                data = Forecast([daily]).calculate(stamp.date(), plan, self.now)
                self.assertAlmostEqual(data['result']['precipitation'], .5)
