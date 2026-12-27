"""Wetteransichten, Vorhersagen und manuelle Aktualisierung."""

from datetime import datetime, timedelta

from flask import current_app, jsonify, render_template, request

from .. import TIMEZONE, get_current_date, get_current_time
from ..auth import require_auth
from ..models import WalkingBusSchedule, Weather, WeatherCalculation, db
from ..services.weather_service import WeatherService

from . import bp
from .common import get_current_walking_bus_id


@bp.route("/weather")
def weather():
    return render_template("weather.html")


@bp.route('/weather/database')
def weather_database():
    return render_template('weather_database.html')


def weather_for_dates(bus_id, dates):
    calculations = WeatherCalculation.query.filter_by(walking_bus_id=bus_id).filter(
        WeatherCalculation.date.in_(dates))
    return {calc.date.isoformat(): dict(status='success', data=dict(
        icon=calc.icon, precipitation=calc.precipitation, pop=calc.pop,
        calculation_type=calc.calculation_type, last_updated=calc.last_updated and calc.last_updated.isoformat()
    )) for calc in calculations}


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
@require_auth
def update_weather():
    result = WeatherService().update_weather()
    return jsonify(**result, timestamp=get_current_time().strftime("%Y-%m-%d %H:%M:%S"))


@bp.route("/api/weather/clear", methods=["POST"])
@require_auth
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
        current_app.logger.error(f"[DATABASE] Error clearing weather database: {str(e)}")
        db.session.rollback()
        return jsonify({
            "success": False,
            "message": f"Error clearing database: {str(e)}"
        }), 500


@bp.route('/api/weather/all')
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
            'pop': record.pop,
            'weather_icon': record.weather_icon
        } for record in hourly_data]
    })


@bp.route('/api/weather/calculations')
def get_weather_calculations():
    walking_bus_id = get_current_walking_bus_id()
    schedule = WalkingBusSchedule.query.filter_by(walking_bus_id=walking_bus_id).first()
    weather_service = WeatherService()

    # Get latest update timestamp
    latest_calc = WeatherCalculation.query.order_by(
        WeatherCalculation.last_updated.desc()
    ).first()
    latest_weather = Weather.query.order_by(
        Weather.created_at.desc()
    ).first()

    # Get the most recent timestamp
    last_update = None
    if latest_calc and latest_weather:
        last_update = max(latest_calc.last_updated, latest_weather.created_at)
    elif latest_calc:
        last_update = latest_calc.last_updated
    elif latest_weather:
        last_update = latest_weather.created_at

    # Rest of your existing code...

    result = {
        'last_update': last_update.isoformat() if last_update else None
    }

    def serialize_calculation(calc):
        """Helper function to ensure all time objects are converted to strings"""
        if not calc:
            return None

        serialized = dict(calc)

        # Convert all potential time objects in the main dict
        if 'start_time' in serialized:
            serialized['startTime'] = serialized['start_time'].strftime('%H:%M')
            del serialized['start_time']
        if 'end_time' in serialized:
            serialized['endTime'] = serialized['end_time'].strftime('%H:%M')
            del serialized['end_time']

        # Handle nested calculation details
        if 'calculation_details' in serialized:
            details = serialized['calculation_details']
            if 'start_time' in details:
                details['startTime'] = details['start_time'].strftime('%H:%M')
                del details['start_time']
            if 'end_time' in details:
                details['endTime'] = details['end_time'].strftime('%H:%M')
                del details['end_time']

        return serialized

    if not schedule:
        return jsonify({
            'today': {'available': False, 'message': 'No schedule configured'},
            'tomorrow': {'available': False, 'message': 'No schedule configured'},
            'dayAfterTomorrow': {'available': False, 'message': 'No schedule configured'},
            'dayAfterAfterTomorrow': {'available': False, 'message': 'No schedule configured'},
            'dayAfterAfterAfterTomorrow': {'available': False, 'message': 'No schedule configured'}
        })

    current_time = get_current_time()
    dates = [
        current_time.date(),
        (current_time + timedelta(days=1)).date(),
        (current_time + timedelta(days=2)).date(),
        (current_time + timedelta(days=3)).date(),
        (current_time + timedelta(days=4)).date(),
        (current_time + timedelta(days=5)).date(),
    ]

    day_keys = [
        'today',
        'tomorrow',
        'dayAfterTomorrow',
        'dayAfterAfterTomorrow',
        'dayAfterAfterAfterTomorrow',
        'dayAfterAfterAfterAfterTomorrow'
    ]

    for i, date_key in enumerate(day_keys):
        calculation = weather_service.get_weather_for_timeframe(dates[i], schedule, include_details=True)
        if calculation:
            serialized_calc = serialize_calculation(calculation)
            serialized_calc['date'] = dates[i].strftime('%Y-%m-%d')
            result[date_key] = serialized_calc
        else:
            result[date_key] = {
                'available': False,
                'message': 'No weather data available',
                'date': dates[i].strftime('%Y-%m-%d')
            }

    return jsonify(result)


@bp.route('/api/weather/debug')
def weather_debug():
    records = Weather.query.order_by(Weather.timestamp).all()
    calculations = WeatherCalculation.query.all()

    # Filter records to show only current and future data
    current_time = get_current_time()
    future_records = [r for r in records if (r.timestamp.replace(tzinfo=TIMEZONE) if r.timestamp.tzinfo is None else r.timestamp) >= current_time]

    response = {
        'query_timeframe': {
            'oldest': records[0].timestamp.astimezone(TIMEZONE).strftime('%Y-%m-%d %H:%M:%S %Z') if records else 'No records',
            'newest': records[-1].timestamp.astimezone(TIMEZONE).strftime('%Y-%m-%d %H:%M:%S %Z') if records else 'No records'
        },
        'total_records': len(records),
        'types': {
            'minutely': len([r for r in records if r.forecast_type == 'minutely']),
            'hourly': len([r for r in records if r.forecast_type == 'hourly']),
            'daily': len([r for r in records if r.forecast_type == 'daily'])
        },
        'sample_records': [{
            'type': r.forecast_type,
            'timestamp': r.timestamp.astimezone(TIMEZONE).strftime('%Y-%m-%d %H:%M:%S %Z'),
            'precipitation': r.precipitation if r.forecast_type == 'minutely' else r.total_precipitation,
            'pop': r.pop,
            'weather_icon': r.weather_icon
        } for r in future_records[:500]],
        'weather_calculations': [{
            'walking_bus_id': calc.walking_bus_id,
            'date': calc.date.strftime('%Y-%m-%d'),
            'icon': calc.icon,
            'precipitation': calc.precipitation,
            'pop': calc.pop,
            'calculation_type': calc.calculation_type,
            'last_updated': calc.last_updated.astimezone(TIMEZONE).strftime('%Y-%m-%d %H:%M:%S %Z')
        } for calc in calculations]
    }

    return jsonify(response)
