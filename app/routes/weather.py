"""Wetteransichten, Vorhersagen und manuelle Aktualisierung."""

from datetime import datetime, timedelta

from flask import current_app, jsonify, render_template, request

from ..logging_utils import log_failure
from .. import WEEKDAY_MAPPING, get_current_date, get_current_time
from ..auth import require_auth
from ..models import WalkingBus, WalkingBusSchedule, Weather, WeatherCalculation, db
from ..services.weather_service import WeatherService
from ..services.weather_forecast import local_time, precipitation_kind

from . import bp
from .management import require_admin
from .common import get_current_walking_bus_id


@bp.route("/weather")
@require_admin
def weather():
    return render_template("weather.html", buses=WalkingBus.query.order_by(WalkingBus.name).all())


@bp.route('/weather/database')
@require_admin
def weather_database():
    return render_template('weather_database.html')


def weather_for_dates(bus_id, dates):
    rows = db.session.query(WeatherCalculation, WalkingBusSchedule).join(
        WalkingBusSchedule, WalkingBusSchedule.walking_bus_id == WeatherCalculation.walking_bus_id
    ).filter(WeatherCalculation.walking_bus_id == bus_id, WeatherCalculation.date.in_(dates))
    now = get_current_time()
    forecasts = {}
    service = WeatherService()
    for calc, plan in rows:
        weekday = WEEKDAY_MAPPING[calc.date.weekday()]
        start = getattr(plan, f'{weekday}_start')
        end = getattr(plan, f'{weekday}_end')
        # Nach Fahrtende bleibt der letzte Stand bis zum Tageswechsel sichtbar.
        if calc.date == now.date() and end and now.time() >= end:
            expires = datetime.combine(calc.date + timedelta(days=1), datetime.min.time(), tzinfo=now.tzinfo).timestamp()
        else:
            expires = service.expires_at(calc)
        stale = now.timestamp() >= expires
        pop = None if stale else calc.pop
        if not stale and calc.date == now.date() and start and now.time() >= start and calc.precipitation is not None:
            pop = float(calc.precipitation > 0)
        forecasts[calc.date.isoformat()] = dict(status='success', data=dict(
            stale=stale, expires_at=expires,
            temperature_c=calc.temperature_c, wind_kmh=calc.wind_kmh,
            icon=calc.icon, precipitation=calc.precipitation, pop=pop, snow=calc.snow,
            precipitation_type=precipitation_kind(calc.precipitation, calc.snow, calc.icon),
            start=start and start.strftime('%H:%M'), end=end and end.strftime('%H:%M'),
            calculation_type=calc.calculation_type,
            last_updated=calc.last_updated and local_time(calc.last_updated).isoformat()
        ))
    return forecasts


@bp.route('/api/weather/get-calculations')
@require_auth
def get_bus_weather():
    bus_id = get_current_walking_bus_id()
    date = request.args.get('date')
    if not date:
        today = get_current_date()
        return jsonify(weather_for_dates(bus_id, [today + timedelta(days=i) for i in range(6)]))
    try:
        target = datetime.strptime(date, '%Y-%m-%d').date()
    except ValueError:
        return jsonify(status='error', message='Invalid date format'), 400
    return jsonify(weather_for_dates(bus_id, [target]).get(target.isoformat(), dict(status='success', data=None)))


@bp.route("/api/weather/update", methods=["POST"])
@require_admin
def update_weather():
    result = WeatherService().update_weather()
    return jsonify(**result, timestamp=get_current_time().strftime("%Y-%m-%d %H:%M:%S"))


@bp.route("/api/weather/clear", methods=["POST"])
@require_admin
def clear_weather_database():
    try:
        # Log the start of operation
        current_app.logger.info("[DATABASE] Starting complete weather database cleanup")

        # Delete all weather records
        weather_count = Weather.query.delete()
        current_app.logger.info(f"[DATABASE] Deleted {weather_count} weather records")

        # Delete ALL weather calculations (removed walking_bus_id filter)
        calc_count = WeatherCalculation.query.delete()
        current_app.logger.info(f"[DATABASE] Deleted {calc_count} weather calculations")

        # Commit the changes
        db.session.commit()

        return jsonify({
            "success": True,
            "message": f"Successfully deleted {weather_count} weather records and {calc_count} calculations",
            "details": {
                "weather_records": weather_count,
                "calculations": calc_count
            }
        })

    except Exception as e:
        log_failure(current_app.logger, "[DATABASE] Error clearing weather database", e)
        db.session.rollback()
        return jsonify({
            "success": False,
            "message": f"Error clearing database: {str(e)}"
        }), 500


@bp.route('/api/weather/all')
@require_admin
def get_all_weather():
    minutely_data = Weather.query.filter_by(forecast_type='minutely').order_by(Weather.timestamp).all()
    hourly_data = Weather.query.filter_by(forecast_type='hourly').order_by(Weather.timestamp).all()

    return jsonify({
        'minutely': [{
            'timestamp': record.timestamp.isoformat() + 'Z',
            'precipitation': record.precipitation
        } for record in minutely_data],
        'hourly': [{
            'timestamp': record.timestamp.isoformat() + 'Z',
            'total_precipitation': record.total_precipitation,
            'snow': record.snow,
            'pop': record.pop,
            'weather_icon': record.weather_icon
        } for record in hourly_data]
    })


@bp.route('/api/weather/calculations')
@require_admin
def get_weather_calculations():
    walking_bus_id = request.args.get('bus', type=int)
    schedule = WalkingBusSchedule.query.filter_by(walking_bus_id=walking_bus_id).first()
    now = get_current_time()
    today = now.date()
    forecasts = WeatherService.forecast_for_dates(today, today + timedelta(days=6))
    updated = db.session.query(db.func.max(Weather.created_at)).scalar()
    result = {'last_update': local_time(updated).isoformat() if updated else None}
    keys = ['today', 'tomorrow', 'dayAfterTomorrow', 'dayAfterAfterTomorrow',
            'dayAfterAfterAfterTomorrow', 'dayAfterAfterAfterAfterTomorrow']
    for offset, key in enumerate(keys):
        date = today + timedelta(days=offset)
        result[key] = forecasts.calculate(date, schedule, now) or dict(available=False, date=date.isoformat())
    return jsonify(result)


@bp.route('/api/weather/debug')
@require_admin
def weather_debug():
    records = Weather.query.order_by(Weather.timestamp).all()
    calculations = WeatherCalculation.query.all()

    # Filter records to show only current and future data
    current_time = get_current_time()
    future_records = [r for r in records if local_time(r.timestamp) >= current_time]

    response = {
        'query_timeframe': {
            'oldest': local_time(records[0].timestamp).strftime('%Y-%m-%d %H:%M:%S %Z') if records else 'No records',
            'newest': local_time(records[-1].timestamp).strftime('%Y-%m-%d %H:%M:%S %Z') if records else 'No records'
        },
        'total_records': len(records),
        'types': {
            'minutely': len([r for r in records if r.forecast_type == 'minutely']),
            'hourly': len([r for r in records if r.forecast_type == 'hourly']),
            'daily': len([r for r in records if r.forecast_type == 'daily'])
        },
        'sample_records': [{
            'type': r.forecast_type,
            'timestamp': local_time(r.timestamp).strftime('%Y-%m-%d %H:%M:%S %Z'),
            'precipitation': r.precipitation if r.forecast_type == 'minutely' else r.total_precipitation,
            'snow': r.snow,
            'pop': r.pop,
            'weather_icon': r.weather_icon
        } for r in future_records[:500]],
        'weather_calculations': [{
            'walking_bus_id': calc.walking_bus_id,
            'date': calc.date.strftime('%Y-%m-%d'),
            'icon': calc.icon,
            'precipitation': calc.precipitation,
            'snow': calc.snow,
            'pop': calc.pop,
            'calculation_type': calc.calculation_type,
            'last_updated': calc.last_updated and local_time(calc.last_updated).strftime('%Y-%m-%d %H:%M:%S %Z')
        } for calc in calculations]
    }

    return jsonify(response)
