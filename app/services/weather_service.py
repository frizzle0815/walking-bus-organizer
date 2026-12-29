from ..logging_utils import log_failure
from .. import WEEKDAY_MAPPING, get_current_time, get_current_date, redis_client
from ..models import db, Weather, WeatherCalculation, WalkingBusSchedule
from .cleanup_service import weather_day_start
from .weather_forecast import Forecast
from datetime import datetime, timedelta, timezone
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
    MIN_INTERVAL = 600

    def __init__(self):
        self.api_key = os.environ.get('OPENWEATHER_API_KEY')
        self.lat = os.environ.get('WEATHER_LAT')
        self.lon = os.environ.get('WEATHER_LON')
        self.base_url = "https://api.openweathermap.org/data/3.0/onecall"

        try:
            minutes = int(os.getenv('WEATHER_UPDATE_INTERVAL_MINUTES', '10'))
        except ValueError:
            minutes = 10
        self.interval = max(self.MIN_INTERVAL, minutes * 60)

    def expires_at(self, calculation):
        # Zwei ausgebliebene Aktualisierungen. last_updated ist UTC ohne tzinfo.
        updated = calculation.last_updated
        return updated.replace(tzinfo=timezone.utc).timestamp() + 2 * self.interval if updated else 0

    def reserve_request(self):
        # Shared by the scheduler and the manual button. Failed calls count too.
        return redis_client.set(self.RATE_LIMIT_KEY, '1', nx=True, ex=self.interval)

    def fetch_weather_data(self):
        """Fetches weather data from OpenWeatherMap API with rate limiting"""
        app.logger.info("[WEATHER] Starting weather data fetch")
        
        params = {
            'lat': self.lat,
            'lon': self.lon,
            'exclude': 'current,alerts',
            'lang': 'de',
            'units': 'metric',
            'appid': self.api_key
        }
        app.logger.debug(f"[WEATHER] Request parameters: lat={self.lat}, lon={self.lon}")

        response = requests.get(self.base_url, params=params, timeout=(5, 15))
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

    def update_weather(self):
        if not (self.api_key and self.lat and self.lon):
            return dict(success=False, skipped=True, message="Wetterdienst nicht konfiguriert")
        try:
            if not self.reserve_request():
                remaining = redis_client.ttl(self.RATE_LIMIT_KEY)
                return dict(success=False, skipped=True, message=f"Nächster Abruf in {remaining} Sekunden")
            data = self.fetch_weather_data()
            if not any(data.get(kind) for kind in ('minutely', 'hourly', 'daily')):
                return dict(success=False, message="Unvollständige Wetterdaten")

            # Rohdaten und alle Fahrten gemeinsam übernehmen. Frühere Minuten
            # der laufenden Fahrt bleiben auch nach dem nächsten Abruf erhalten.
            self.save_records(data)
            self.update_weather_calculations()
            db.session.commit()
        except requests.RequestException as exc:
            # The request URL contains the API key.
            code = exc.response.status_code if exc.response is not None else type(exc).__name__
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
        cutoff = weather_day_start(get_current_date())
        updated = get_current_time().astimezone(timezone.utc).replace(tzinfo=None)
        rows = {}
        for kind in ('minutely', 'hourly', 'daily'):
            for item in data.get(kind) or []:
                timestamp = datetime.fromtimestamp(item['dt'], timezone.utc).replace(tzinfo=None)
                if timestamp < cutoff:
                    continue
                row = dict(timestamp=timestamp, forecast_type=kind, created_at=updated,
                           precipitation=None, total_precipitation=None, snow=None,
                           weather_icon=None, pop=None, temperature_c=None, wind_kmh=None)
                if kind == 'minutely':
                    rate = item.get('precipitation')
                    if rate is None:
                        continue
                    row.update(precipitation=rate, pop=float(rate > 0))
                else:
                    condition = item['weather'][0]
                    night = kind == 'hourly' and condition.get('icon', '').endswith('n')
                    period = 'night' if night else 'day'
                    icon = WEATHER_ICON_MAP[period].get(str(condition['id']), f'overcast-{period}')
                    if kind == 'hourly':
                        rain = (item.get('rain') or {}).get('1h', 0)
                        snow = (item.get('snow') or {}).get('1h', 0)
                    else:
                        rain = item.get('rain', 0)
                        snow = item.get('snow', 0)
                    # One Call liefert im Tageswert die Temperatur je Tagesabschnitt.
                    temperature = item.get('temp')
                    if isinstance(temperature, dict):
                        temperature = temperature.get('morn', temperature.get('day'))
                    wind = item.get('wind_speed')
                    row.update(temperature_c=temperature, wind_kmh=wind * 3.6 if wind is not None else None)
                    # Auch bei gerundeten 0 mm kann die API ein Risiko melden.
                    row.update(total_precipitation=rain + snow, snow=snow,
                               pop=item.get('pop'), weather_icon=icon)
                rows[timestamp, kind] = row
        self._upsert(Weather, list(rows.values()), ['timestamp', 'forecast_type'])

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
