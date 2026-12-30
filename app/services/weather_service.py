from ..logging_utils import log_failure
from .. import TIMEZONE, WEEKDAY_MAPPING, get_current_time, get_current_date, redis_client
from ..models import db, Weather, WeatherCalculation, WalkingBusSchedule
from .cleanup_service import weather_day_start
from .weather_forecast import Forecast, local_time
from datetime import datetime, timedelta, timezone
from math import isfinite
from urllib.parse import parse_qs, urlsplit
from flask import current_app as app
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
import requests
import os
import json


WEATHER_ICON_MAP = {
    "day": {
        "200": "thunderstorms-day-rain",
        "201": "thunderstorms-day-rain",
        "202": "thunderstorms-day-overcast-rain",
        "210": "thunderstorms-day",
        "211": "thunderstorms",
        "212": "thunderstorms-overcast",
        "221": "thunderstorms-overcast",
        "230": "thunderstorms-day-rain",
        "231": "thunderstorms-day-rain",
        "232": "thunderstorms-day-rain",
        "300": "partly-cloudy-day-drizzle",
        "301": "partly-cloudy-day-drizzle",
        "302": "overcast-day-drizzle",
        "310": "overcast-day-drizzle",
        "311": "drizzle",
        "312": "overcast-drizzle",
        "313": "overcast-drizzle",
        "314": "overcast-rain",
        "321": "overcast-rain",
        "500": "partly-cloudy-day-rain",
        "501": "partly-cloudy-day-rain",
        "502": "overcast-day-rain",
        "503": "overcast-day-rain",
        "504": "overcast-rain",
        "511": "sleet",
        "520": "partly-cloudy-day-rain",
        "521": "partly-cloudy-day-rain",
        "522": "overcast-day-rain",
        "531": "overcast-day-rain",
        "600": "partly-cloudy-day-snow",
        "601": "partly-cloudy-day-snow",
        "602": "overcast-day-snow",
        "611": "partly-cloudy-day-sleet",
        "612": "partly-cloudy-day-sleet",
        "613": "overcast-day-sleet",
        "615": "partly-cloudy-day-sleet",
        "616": "partly-cloudy-day-sleet",
        "620": "partly-cloudy-day-snow",
        "621": "partly-cloudy-day-snow",
        "622": "overcast-snow",
        "701": "mist",
        "711": "partly-cloudy-day-smoke",
        "721": "haze-day",
        "731": "dust-day",
        "741": "fog-day",
        "751": "dust-day",
        "761": "dust-day",
        "762": "overcast-smoke",
        "771": "wind",
        "781": "tornado",
        "800": "clear-day",
        "801": "partly-cloudy-day",
        "802": "partly-cloudy-day",
        "803": "overcast-day",
        "804": "overcast-day"
    },
    "night": {
        "200": "thunderstorms-night-rain",
        "201": "thunderstorms-night-rain",
        "202": "thunderstorms-night-overcast-rain",
        "210": "thunderstorms-night",
        "211": "thunderstorms",
        "212": "thunderstorms-overcast",
        "221": "thunderstorms-overcast",
        "230": "thunderstorms-night-rain",
        "231": "thunderstorms-night-rain",
        "232": "thunderstorms-night-rain",
        "300": "partly-cloudy-night-drizzle",
        "301": "partly-cloudy-night-drizzle",
        "302": "overcast-night-drizzle",
        "310": "overcast-night-drizzle",
        "311": "drizzle",
        "312": "overcast-drizzle",
        "313": "overcast-drizzle",
        "314": "overcast-rain",
        "321": "overcast-rain",
        "500": "partly-cloudy-night-rain",
        "501": "partly-cloudy-night-rain",
        "502": "overcast-night-rain",
        "503": "overcast-night-rain",
        "504": "overcast-rain",
        "511": "sleet",
        "520": "partly-cloudy-night-rain",
        "521": "partly-cloudy-night-rain",
        "522": "overcast-night-rain",
        "531": "overcast-night-rain",
        "600": "partly-cloudy-night-snow",
        "601": "partly-cloudy-night-snow",
        "602": "overcast-night-snow",
        "611": "partly-cloudy-night-sleet",
        "612": "partly-cloudy-night-sleet",
        "613": "overcast-night-sleet",
        "615": "partly-cloudy-night-sleet",
        "616": "partly-cloudy-night-sleet",
        "620": "partly-cloudy-night-snow",
        "621": "partly-cloudy-night-snow",
        "622": "overcast-snow",
        "701": "mist",
        "711": "partly-cloudy-night-smoke",
        "721": "haze-night",
        "731": "dust-night",
        "741": "fog-night",
        "751": "dust-night",
        "761": "dust-night",
        "762": "overcast-smoke",
        "771": "wind",
        "781": "tornado",
        "800": "clear-night",
        "801": "partly-cloudy-night",
        "802": "partly-cloudy-night",
        "803": "overcast-night",
        "804": "overcast-night"
    }
}


class WeatherService:
    RATE_LIMIT_KEY = "weather_api_last_call"
    LONG_RANGE_KEY = "weather_api_long_range"
    MIN_INTERVAL = 600
    # 48 Stunden zu je vier Viertelstunden, maximal 50 Werte pro Seite.
    QUARTER_PAGES = 4

    def __init__(self):
        self.api_key = os.environ.get('OPENWEATHER_API_KEY')
        self.lat = os.environ.get('WEATHER_LAT')
        self.lon = os.environ.get('WEATHER_LON')
        self.base_url = "https://api.openweathermap.org/data/4.0/onecall/timeline"

        try:
            minutes = int(os.getenv('WEATHER_UPDATE_INTERVAL_MINUTES', '10'))
        except ValueError:
            minutes = 10
        self.interval = max(self.MIN_INTERVAL, minutes * 60)

    def expires_at(self, calculation, start):
        # Zwei ausgebliebene Aktualisierungen. last_updated ist UTC ohne tzinfo.
        if not calculation.last_updated:
            return 0
        updated = calculation.last_updated.replace(tzinfo=timezone.utc).timestamp()
        long_range = calculation.calculation_type in ('daily', 'combined-daily')
        if calculation.calculation_type == '15min' and start:
            # Die erste Seite enthält mindestens zwölf Stunden ab Abruf.
            departure = datetime.combine(calculation.date, start, tzinfo=TIMEZONE)
            long_range = departure.timestamp() - updated >= 12 * 3600
        interval = self.interval
        if long_range:
            # Bei z.B. 45 Minuten erfolgt der nächste große Abruf nach 90 Minuten.
            interval *= (3600 + interval - 1) // interval
        return updated + 2 * interval

    def reserve_request(self):
        # Shared by the scheduler and the manual button. Failed calls count too.
        return redis_client.set(self.RATE_LIMIT_KEY, '1', nx=True, ex=self.interval)

    def _fetch_page(self, timeline, **extra):
        params = dict(lat=self.lat, lon=self.lon, lang='de', units='metric', appid=self.api_key, **extra)
        response = requests.get(f'{self.base_url}/{timeline}', params=params,
                                timeout=(5, 15), allow_redirects=False)
        if response.status_code == 429:
            retry = response.headers.get('Retry-After', '')
            try:
                delay = int(retry)
            except ValueError:
                from email.utils import parsedate_to_datetime
                try:
                    delay = int(parsedate_to_datetime(retry).timestamp() - get_current_time().timestamp()) + 1
                except (TypeError, ValueError, OverflowError):
                    delay = 3600
            redis_client.expire(self.RATE_LIMIT_KEY, max(self.interval, delay))
        response.raise_for_status()
        return response.json()

    def fetch_weather_data(self):
        """One Call 4.0: zwei kurze Abrufe, stündlich bis zu vier weitere."""
        data = {'minutely': [], '15min': [], 'daily': []}

        def read(timeline, kind, **params):
            try:
                page = self._fetch_page(timeline, **params)
                if not isinstance(page, dict) or not isinstance(page.get('data'), list) or not page['data']:
                    raise ValueError
                data[kind].extend(page['data'])
                return page.get('next')
            except (requests.RequestException, ValueError) as exc:
                response = getattr(exc, 'response', None)
                if response is not None and response.status_code in (401, 403, 429):
                    raise
                # Bei Teilausfällen bleiben die übrigen Zeitreihen nutzbar.
                code = response.status_code if response is not None else type(exc).__name__
                app.logger.warning("[WEATHER] OpenWeather %s unavailable (%s)", timeline, code)
                return None

        read('1min', 'minutely')
        link = read('15min', '15min')
        if redis_client.set(self.LONG_RANGE_KEY, '1', nx=True, ex=3600):
            read('1day', 'daily')
            previous = 0
            for _ in range(self.QUARTER_PAGES - 1):
                if not isinstance(link, str) or not link:
                    break
                # Nur den Cursor übernehmen. Host und API-Schlüssel bleiben lokal vorgegeben.
                try:
                    start = int(parse_qs(urlsplit(link).query)['start'][0])
                except (KeyError, ValueError):
                    break
                if start <= previous:
                    break
                previous = start
                link = read('15min', '15min', start=start)
        return data

    def update_weather(self):
        if not (self.api_key and self.lat and self.lon):
            return dict(success=False, skipped=True, message="Wetterdienst nicht konfiguriert")
        try:
            if not self.reserve_request():
                remaining = redis_client.ttl(self.RATE_LIMIT_KEY)
                return dict(success=False, skipped=True, rate_limited=True,
                            message=f"Nächster Abruf in {remaining} Sekunden")
            data = self.fetch_weather_data()
            # Rohdaten und alle Fahrten gemeinsam übernehmen. Frühere Minuten
            # der laufenden Fahrt bleiben auch nach dem nächsten Abruf erhalten.
            if not self.save_records(data):
                return dict(success=False, message="Unvollständige Wetterdaten")
            self.update_weather_calculations()
            db.session.commit()
        except requests.RequestException as exc:
            # The request URL contains the API key.
            code = exc.response.status_code if exc.response is not None else type(exc).__name__
            if code in (401, 403):
                return dict(success=False, message=f"OpenWeather-Zugriff abgelehnt ({code})")
            return dict(success=False, message=f"OpenWeather nicht erreichbar ({code})")
        except Exception as exc:
            db.session.rollback()
            log_failure(app.logger, "Weather update failed", exc)
            return dict(success=False, message="Wetteraktualisierung fehlgeschlagen")

        try:
            redis_client.publish('weather_updates', json.dumps(dict(type='weather_update')))
        except Exception as exc:
            log_failure(app.logger, "Weather notification failed after commit", exc)
        return dict(success=True, message="Wetterdaten aktualisiert")

    @staticmethod
    def _upsert(model, rows, keys):
        if not rows:
            return
        insert = sqlite_insert if db.engine.dialect.name == 'sqlite' else pg_insert
        stmt = insert(model).values(rows)
        values = {name: stmt.excluded[name] for name in rows[0] if name not in keys}
        db.session.execute(stmt.on_conflict_do_update(index_elements=keys, set_=values))

    def save_records(self, data):
        today = get_current_date()
        cutoff = weather_day_start(today)
        updated = get_current_time().astimezone(timezone.utc).replace(tzinfo=None)
        rows = {}
        for kind in ('minutely', '15min', 'hourly', 'daily'):
            for item in data.get(kind) or []:
                try:
                    timestamp = datetime.fromtimestamp(item['dt'], timezone.utc).replace(tzinfo=None)
                    if timestamp < cutoff:
                        continue
                    values = self._weather_values(kind, item, timestamp)
                except (KeyError, TypeError, IndexError, ValueError, OverflowError, OSError):
                    # Ungültige Einzelwerte dürfen keine brauchbare Prognose überschreiben.
                    continue
                rows[timestamp, kind] = dict(timestamp=timestamp, forecast_type=kind, created_at=updated, **values)
        if data.get('daily'):
            # Jenseits der 48 Stunden gibt es keine Viertelstundenwerte als Ersatz.
            days = {local_time(stamp).date() for stamp, kind in rows if kind == 'daily'}
            missing = {today + timedelta(days=i) for i in range(3, 6)} - days
            if missing:
                app.logger.warning("[WEATHER] OpenWeather 1day: Keine nutzbaren Tageswerte für %s",
                                   ", ".join(map(str, sorted(missing))))
        self._upsert(Weather, list(rows.values()), ['timestamp', 'forecast_type'])
        return len(rows)

    @staticmethod
    def _weather_values(kind, item, timestamp):
        def number(value, minimum=None):
            if type(value) not in (int, float) or not isfinite(value) or (minimum is not None and value < minimum):
                raise ValueError
            return value

        if kind == 'minutely':
            rate = number(item['precipitation'], 0)
            return dict(precipitation=rate, pop=float(rate > 0), total_precipitation=None,
                        snow=None, weather_icon=None, temperature_c=None, wind_kmh=None)

        condition = item['weather'][0]
        if not isinstance(condition, dict) or not str(condition.get('id', '')).isdigit():
            raise ValueError
        period = 'night' if kind != 'daily' and str(condition.get('icon', '')).endswith('n') else 'day'
        icon = WEATHER_ICON_MAP[period].get(str(condition['id']), f'overcast-{period}')

        def amount(field):
            if field not in item:
                return 0
            # 15-Minuten- und alte Stundenwerte sind Raten in mm/h, Tageswerte Summen.
            value = item[field]
            if kind != 'daily':
                return number(value['1h'], 0)
            if isinstance(value, dict):
                # Die 4.0-Feldreferenz nennt auch für Tageswerte die Variante mit 1h.
                day = local_time(timestamp).date()
                duration = weather_day_start(day + timedelta(days=1)) - weather_day_start(day)
                return number(value['1h'], 0) * (duration / timedelta(hours=1))
            return number(value, 0)

        rain, snow = amount('rain'), amount('snow')
        temperature = item.get('temp')
        if isinstance(temperature, dict):
            temperature = temperature.get('morn', temperature.get('day'))
        wind = item.get('wind_speed')
        pop = item.get('pop')
        if pop is not None and number(pop, 0) > 1:
            raise ValueError
        return dict(precipitation=None, total_precipitation=rain + snow, snow=snow,
                    pop=pop, weather_icon=icon,
                    temperature_c=number(temperature) if temperature is not None else None,
                    wind_kmh=number(wind, 0) * 3.6 if wind is not None else None)

    @staticmethod
    def forecast_for_dates(first, stop):
        records = Weather.query.filter(
            Weather.timestamp >= weather_day_start(first),
            Weather.timestamp < weather_day_start(stop)
        ).populate_existing().order_by(Weather.timestamp)
        return Forecast(records)

    def update_weather_calculations(self, schedule=None, *, changed_times=()):
        schedules = [schedule] if schedule is not None else WalkingBusSchedule.query.with_for_update().all()
        now = get_current_time()
        today = now.date()
        # Spätere Abrufe können Stunden- und Tageswerte rückwirkend ändern.
        # Die letzte Fahrtprognose behalten, fehlende Berechnungen weiter anlegen.
        frozen = set()
        weekday = WEEKDAY_MAPPING[today.weekday()]
        if weekday not in changed_times:
            ended = [p.walking_bus_id for p in schedules if now.time() >= getattr(p, f'{weekday}_end')]
            if ended:
                frozen = set(db.session.scalars(db.select(WeatherCalculation.walking_bus_id).where(
                    WeatherCalculation.date == today, WeatherCalculation.walking_bus_id.in_(ended)
                )))
        forecasts = self.forecast_for_dates(today, today + timedelta(days=6))
        rows = []
        for plan in schedules:
            for offset in range(6):
                date = today + timedelta(days=offset)
                if offset == 0 and plan.walking_bus_id in frozen:
                    continue
                calculation = forecasts.calculate(date, plan, now)
                if not calculation:
                    # Keine Werte eines zuvor eingestellten Zeitfensters anzeigen.
                    if schedule is not None:
                        WeatherCalculation.query.filter_by(walking_bus_id=plan.walking_bus_id, date=date).delete()
                    continue
                result = calculation['result']
                rows.append(dict(walking_bus_id=plan.walking_bus_id, date=date,
                                 icon=result['icon'], precipitation=result['precipitation'],
                                 temperature_c=result['temperature_c'], wind_kmh=result['wind_kmh'],
                                 snow=result['snow'], pop=result['pop'],
                                 calculation_type=calculation['calculation_details']['coverage_type'],
                                 last_updated=calculation['updated']))
        self._upsert(WeatherCalculation, rows, ['walking_bus_id', 'date'])
