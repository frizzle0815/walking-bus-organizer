from .. import WEEKDAY_MAPPING, get_current_time, get_current_date, TIMEZONE, redis_client
from ..models import db, Weather, WeatherCalculation, WalkingBusSchedule
from datetime import datetime, timedelta, time, timezone
from flask import current_app as app
from sqlalchemy.dialects.postgresql import insert as pg_insert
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
            if not data.get('daily') or not data.get('hourly'):
                return dict(success=False, message="Unvollständige Wetterdaten")

            # Process weather data
            records_to_save = []
            
            # Process minutely data
            if 'minutely' in data:
                for minute in data['minutely']:
                    timestamp_utc = datetime.fromtimestamp(minute['dt'], tz=timezone.utc).replace(tzinfo=None)
                    weather = Weather(
                        timestamp=timestamp_utc,
                        forecast_type='minutely',
                        precipitation=minute['precipitation'],
                        pop=1.0 if minute['precipitation'] > 0 else 0.0
                    )
                    records_to_save.append(weather)

            # Process hourly data
            if 'hourly' in data:
                for hour in data['hourly']:
                    timestamp_utc = datetime.fromtimestamp(hour['dt'], tz=timezone.utc).replace(tzinfo=None)
                    weather_code = str(hour['weather'][0]['id'])
                    is_night = hour['weather'][0]['icon'].endswith('n')
                    time_of_day = "night" if is_night else "day"
                    
                    icon_name = WEATHER_ICON_MAP[time_of_day].get(
                        weather_code,
                        "clear-night" if is_night else "clear-day"
                    )

                    rain = hour.get('rain', {}).get('1h', 0)
                    snow = hour.get('snow', {}).get('1h', 0)
                    total_precipitation = rain + snow
                    pop = 0.0 if total_precipitation == 0 else hour['pop']

                    weather = Weather(
                        timestamp=timestamp_utc,
                        forecast_type='hourly',
                        total_precipitation=total_precipitation,
                        pop=pop,
                        weather_icon=icon_name
                    )
                    records_to_save.append(weather)

            # Process daily data
            if 'daily' in data:
                for day in data['daily']:
                    timestamp_utc = datetime.fromtimestamp(day['dt'], tz=timezone.utc).replace(tzinfo=None)
                    weather_code = str(day['weather'][0]['id'])
                    icon_name = WEATHER_ICON_MAP['day'].get(weather_code, "clear-day")

                    rain = day.get('rain', 0)
                    snow = day.get('snow', 0)
                    total_precipitation = rain + snow
                    pop = 0.0 if total_precipitation == 0 else day['pop']

                    weather = Weather(
                        timestamp=timestamp_utc,
                        forecast_type='daily',
                        total_precipitation=total_precipitation,
                        pop=pop,
                        weather_icon=icon_name
                    )
                    records_to_save.append(weather)

            # Keep raw forecasts and all buses' calculations in one transaction.
            self.cleanup_old_records()
            self.cleanup_old_calculations()
            for record in records_to_save:
                db.session.merge(record)
            db.session.flush()
            self.update_weather_calculations()
            db.session.commit()
        except requests.RequestException as exc:
            # The request URL contains the API key.
            code = exc.response.status_code if exc.response is not None else type(exc).__name__
            return dict(success=False, message=f"OpenWeather nicht erreichbar ({code})")
        except Exception:
            db.session.rollback()
            app.logger.exception("Weather update failed")
            return dict(success=False, message="Wetteraktualisierung fehlgeschlagen")

        try:
            redis_client.publish('weather_updates', json.dumps(dict(type='weather_update')))
        except Exception:
            app.logger.exception("Weather notification failed after commit")
        return dict(success=True, message="Wetterdaten aktualisiert")

    def update_weather_calculations(self):
        today = get_current_date()
        for schedule in WalkingBusSchedule.query.all():
            for offset in range(6):
                date = today + timedelta(days=offset)
                forecast = self.get_weather_for_timeframe(date, schedule, include_details=True)
                if not forecast:
                    continue
                values = dict(icon=forecast['result']['icon'],
                              precipitation=forecast['result']['precipitation'],
                              pop=forecast['result']['pop'],
                              calculation_type=forecast['calculation_details']['coverage_type'],
                              last_updated=get_current_time())
                statement = pg_insert(WeatherCalculation).values(
                    walking_bus_id=schedule.walking_bus_id, date=date, **values)
                db.session.execute(statement.on_conflict_do_update(
                    index_elements=['walking_bus_id', 'date'], set_=values))

    def cleanup_old_records(self):
        """Remove weather records older than 12 hours"""
        cutoff_time = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=12)
        deleted_count = Weather.query.filter(Weather.timestamp < cutoff_time).delete()
        app.logger.info(f"[WEATHER][CLEANUP] Removed {deleted_count} weather records older than {cutoff_time}")

    def cleanup_old_calculations(self):
        """Remove outdated weather calculations"""
        cutoff_date = get_current_date() - timedelta(days=1)
        deleted_count = WeatherCalculation.query.filter(
            WeatherCalculation.date < cutoff_date
        ).delete()
        app.logger.debug(f"[WEATHER][CLEANUP] Removed {deleted_count} calculations older than {cutoff_date}")

    def get_weather_for_timeframe(self, date, schedule, include_details=False):
        """Calculate weather data for a specific timeframe with daily fallback"""
        weekday = WEEKDAY_MAPPING[date.weekday()]
        logger = app.logger
        logger.info(f"[WEATHER][TIMEFRAME] Processing {date.strftime('%Y-%m-%d')} ({weekday})")
        
        is_active = getattr(schedule, weekday, False)
        if not is_active or not getattr(schedule, f"{weekday}_start") or not getattr(schedule, f"{weekday}_end"):
            logger.info(f"[WEATHER][TIMEFRAME] Schedule inactive, using daily data")
            daily_timestamp = datetime.combine(date, time(12, 0), tzinfo=TIMEZONE)
            daily_timestamp_utc = daily_timestamp.astimezone(timezone.utc).replace(tzinfo=None)
            daily_record = Weather.query.filter(
                Weather.timestamp == daily_timestamp_utc,
                Weather.forecast_type == 'daily'
            ).first()
            
            if daily_record:
                logger.info("[WEATHER][TIMEFRAME] Found daily record for inactive day")
                # Calculate 1/24 of daily precipitation
                adjusted_precipitation = daily_record.total_precipitation / 24
                result = {
                    'icon': daily_record.weather_icon,
                    'pop': daily_record.pop,
                    'precipitation': round(adjusted_precipitation, 2),
                    'created_at': get_current_time().strftime('%Y-%m-%d %H:%M:%S')
                }
                
                if include_details:
                    return {
                        'available': True,
                        'date': date.strftime('%Y-%m-%d'),
                        'calculation_details': {
                            'coverage_type': 'daily',
                            'data_type': 'daily',
                            'daily_used': {
                                'timestamp': daily_record.timestamp.strftime('%Y-%m-%d'),
                                'total_precipitation': daily_record.total_precipitation,
                                'pop': daily_record.pop
                            }
                        },
                        'result': result
                    }
                return result
                
            return None

        start_time = getattr(schedule, f"{weekday}_start")
        end_time = getattr(schedule, f"{weekday}_end")
        start_datetime = datetime.combine(date, start_time, tzinfo=TIMEZONE)
        end_datetime = datetime.combine(date, end_time, tzinfo=TIMEZONE)
        duration_minutes = int((end_datetime - start_datetime).total_seconds() / 60)

        logger.info(f"[WEATHER][TIMEFRAME] Time window: {start_datetime.strftime('%H:%M')} - {end_datetime.strftime('%H:%M')}")

        # Convert to UTC for consistent database query
        start_datetime_utc = start_datetime.astimezone(timezone.utc).replace(tzinfo=None)
        end_datetime_utc = end_datetime.astimezone(timezone.utc).replace(tzinfo=None)
        logger.info(f"[WEATHER][TIMEFRAME] Searching minutely records from {start_datetime_utc} to {end_datetime_utc} (UTC)")
        
        minutely_records = Weather.query.filter(
            Weather.timestamp >= start_datetime_utc,
            Weather.timestamp <= end_datetime_utc,
            Weather.forecast_type == 'minutely'
        ).order_by(Weather.timestamp).all()

        if len(minutely_records) >= duration_minutes:
            logger.info(f"[WEATHER][TIMEFRAME] Using minutely data ({len(minutely_records)}/{duration_minutes} records)")
            
            hourly_start = start_datetime.replace(minute=0)
            hourly_record = Weather.query.filter(
                Weather.timestamp == hourly_start.astimezone(timezone.utc).replace(tzinfo=None),
                Weather.forecast_type == 'hourly'
            ).first()
            
            total_precipitation = sum(record.precipitation / 60 for record in minutely_records)
            result = {
                'icon': hourly_record.weather_icon if hourly_record else None,
                'pop': max((record.pop for record in minutely_records), default=0),
                'precipitation': round(total_precipitation, 2),
                'created_at': get_current_time().strftime('%Y-%m-%d %H:%M:%S')
            }
            
            if include_details:
                return {
                    'available': True,
                    'date': date.strftime('%Y-%m-%d'),
                    'startTime': start_time.strftime('%H:%M'),
                    'endTime': end_time.strftime('%H:%M'),
                    'calculation_details': {
                        'coverage_type': 'minutely',
                        'data_type': 'minutely',
                        'minutely_used': [{
                            'timestamp': record.timestamp.replace(tzinfo=timezone.utc).astimezone(TIMEZONE).strftime('%H:%M'),
                            'precipitation': record.precipitation,
                            'contribution': record.precipitation / 60
                        } for record in minutely_records[:duration_minutes]]
                    },
                    'result': result
                }
            return result
        else:
            logger.info("[WEATHER][TIMEFRAME] Insufficient minutely data, trying hourly")

        # Convert to UTC for consistent database query
        hourly_start = start_datetime.replace(minute=0)
        hourly_end = (end_datetime.replace(minute=0) + timedelta(hours=1))
        hourly_start_utc = hourly_start.astimezone(timezone.utc).replace(tzinfo=None)
        hourly_end_utc = hourly_end.astimezone(timezone.utc).replace(tzinfo=None)
        
        logger.info(f"[WEATHER][TIMEFRAME] Searching hourly records from {hourly_start_utc} to {hourly_end_utc} (UTC)")
        
        hourly_records = Weather.query.filter(
            Weather.timestamp >= hourly_start_utc,
            Weather.timestamp <= hourly_end_utc,
            Weather.forecast_type == 'hourly'
        ).order_by(Weather.timestamp).all()

        if hourly_records:
            logger.info(f"[WEATHER][TIMEFRAME] Found hourly data ({len(hourly_records)} records), checking for overlaps")
            max_pop = 0
            total_precipitation = 0
            hourly_details = []
            
            for record in hourly_records:
                hour_start = record.timestamp
                logger.info(f"[WEATHER][HOURLY] Processing record: {record.timestamp} (tzinfo: {record.timestamp.tzinfo})")
                if hour_start.tzinfo is None:
                    hour_start = hour_start.replace(tzinfo=timezone.utc).astimezone(TIMEZONE)
                    logger.info(f"[WEATHER][HOURLY] Added timezone: {hour_start}")
                hour_end = hour_start + timedelta(hours=1)
                
                logger.info(f"[WEATHER][HOURLY] Checking overlap: hour_start={hour_start}, hour_end={hour_end}")
                logger.info(f"[WEATHER][HOURLY] Target window: start_datetime={start_datetime}, end_datetime={end_datetime}")
                
                if hour_end > start_datetime and hour_start < end_datetime:
                    logger.info(f"[WEATHER][HOURLY] Found overlap for record {record.timestamp}")
                    overlap_start = max(start_datetime, hour_start)
                    overlap_end = min(end_datetime, hour_end)
                    
                    if overlap_end > overlap_start:
                        overlap_minutes = int((overlap_end - overlap_start).total_seconds() / 60)
                        
                        contribution = 0
                        if record.total_precipitation:
                            contribution = record.total_precipitation * (overlap_minutes / 60)
                            total_precipitation += contribution
                        
                        if record.pop > max_pop:
                            max_pop = record.pop
                        
                        hourly_details.append({
                            'timestamp': record.timestamp.strftime('%H:%M'),
                            'total_precipitation': record.total_precipitation,
                            'overlap_minutes': overlap_minutes,
                            'contribution': contribution,
                            'pop': record.pop
                        })
                        logger.info(f"[WEATHER][HOURLY] Added to hourly_details: {record.timestamp.strftime('%H:%M')}")
                    else:
                        logger.info(f"[WEATHER][HOURLY] No valid overlap for record {record.timestamp}")
                else:
                    logger.info(f"[WEATHER][HOURLY] No overlap condition met for record {record.timestamp}")

            # Only use hourly data if we actually found overlapping records
            if hourly_details:
                logger.info(f"[WEATHER][TIMEFRAME] Using hourly data with {len(hourly_details)} overlapping records")
                result = {
                    'icon': hourly_records[0].weather_icon,
                    'pop': max_pop,
                    'precipitation': round(total_precipitation, 2),
                    'created_at': get_current_time().strftime('%Y-%m-%d %H:%M:%S')
                }
                
                if include_details:
                    return {
                        'available': True,
                        'date': date.strftime('%Y-%m-%d'),
                        'startTime': start_time.strftime('%H:%M'),
                        'endTime': end_time.strftime('%H:%M'),
                        'calculation_details': {
                            'coverage_type': 'hourly',
                            'hourly_used': hourly_details,
                            'data_type': 'hourly'
                        },
                        'result': result
                    }
                return result
            else:
                logger.info("[WEATHER][TIMEFRAME] No overlapping hourly data found, falling back to daily")

        logger.info("[WEATHER][TIMEFRAME] No hourly data, falling back to daily")
        # Search for daily record for the given date (convert to UTC)
        date_start = datetime.combine(date, time(0, 0), tzinfo=TIMEZONE)
        date_end = datetime.combine(date, time(23, 59, 59), tzinfo=TIMEZONE)
        date_start_utc = date_start.astimezone(timezone.utc).replace(tzinfo=None)
        date_end_utc = date_end.astimezone(timezone.utc).replace(tzinfo=None)
        
        daily_record = Weather.query.filter(
            Weather.timestamp.between(date_start_utc, date_end_utc),
            Weather.forecast_type == 'daily'
        ).first()

        if daily_record:
            logger.info("[WEATHER][TIMEFRAME] Using daily data as fallback")
            # Calculate 1/24 of daily precipitation
            adjusted_precipitation = daily_record.total_precipitation / 24
            result = {
                'icon': daily_record.weather_icon,
                'pop': daily_record.pop,
                'precipitation': round(adjusted_precipitation, 2),
                'created_at': get_current_time().strftime('%Y-%m-%d %H:%M:%S')
            }
            
            if include_details:
                return {
                    'available': True,
                    'date': date.strftime('%Y-%m-%d'),
                    'startTime': start_time.strftime('%H:%M'),
                    'endTime': end_time.strftime('%H:%M'),
                    'calculation_details': {
                        'coverage_type': 'daily',
                        'data_type': 'daily',
                        'daily_used': {
                            'timestamp': daily_record.timestamp.strftime('%Y-%m-%d %H:%M'),
                            'total_precipitation': daily_record.total_precipitation,
                            'pop': daily_record.pop
                        }
                    },
                    'result': result
                }
            return result

        logger.warning(f"[WEATHER][TIMEFRAME] No weather data available for {date.strftime('%Y-%m-%d')}")
        return None
