from datetime import datetime, timedelta
from datetime import time as datetime_time
from flask import (
    Blueprint, render_template, session, jsonify, 
    request, Response, stream_with_context,
    send_from_directory, current_app, 
    redirect, url_for
)
from .models import (
    db, WalkingBus, Station, Participant, 
    CalendarStatus, WalkingBusSchedule, 
    SchoolHoliday, WalkingBusOverride, 
    DailyNote, TempToken, AuthToken,
    Weather, WeatherCalculation,
    PushSubscription, SchedulerJob,
    PushNotificationLog, Companion,
    CompanionSchedule, CompanionCustomSchedule
)
from .services.holiday_service import HolidayService
from .services.weather_service import WeatherService
from .services.push_service import PushService
from . import get_current_time, get_current_date, TIMEZONE, WEEKDAY_MAPPING
from . import get_git_revision
from sqlalchemy.exc import SQLAlchemyError
from .auth import (
    require_auth, SECRET_KEY, is_ip_allowed, 
    record_attempt, get_remaining_lockout_time, 
    get_consistent_hash, login_attempts, 
    MAX_ATTEMPTS, LOCKOUT_TIME, generate_temp_token, 
    temp_login, get_active_temp_tokens, create_auth_token,
    TOKEN_VALIDITY_MINUTES,
    renew_auth_token, generate_pwa_temp_token,
    check_and_renew_token, cleanup_expired_tokens,
    cleanup_expired_auth_tokens, cleanup_old_tokens
)
import jwt
import json
import time
import os
from os import environ
from .init_buses import init_walking_buses
from . import redis_client
from pywebpush import webpush, WebPushException
from uuid import uuid4
from urllib.parse import urlparse

# Create Blueprint
bp = Blueprint("main", __name__)

@bp.route('/favicon.ico')
def favicon():
    return send_from_directory('static/icons', 'favicon.ico')

# Frontend Routes
@bp.route('/')
def index():
    return render_template('index.html')


@bp.route("/admin")
def admin():
    return render_template("admin.html")


@bp.route("/companions")
def companions():
    return render_template("companions.html")


@bp.route("/calendar")
def calendar_view():
    return render_template("calendar.html")


@bp.route("/weather")
def weather():
    return render_template("weather.html")


@bp.route('/weather/database')
def weather_database():
    return render_template('weather_database.html')


@bp.route("/notifications")
def notifications_view():
    walking_bus_id = get_current_walking_bus_id()
    stations = Station.query.filter_by(walking_bus_id=walking_bus_id).order_by(Station.position).all()
    
    # Add logging to verify data
    current_app.logger.info(f"[NOTIFICATIONS] Loading data for walking_bus_id: {walking_bus_id}")
    current_app.logger.info(f"[NOTIFICATIONS] Found stations: {[s.name for s in stations]}")
    for station in stations:
        current_app.logger.info(f"[NOTIFICATIONS] Station {station.name} has {len(station.participants)} participants")
    
    return render_template(
        "notifications.html",
        stations=stations
    )

def get_platform(user_agent):
    if not user_agent:
        return 'Unknown'
        
    platforms = {
        'Windows': 'Windows',
        'Android': 'Android',
        'iPhone': 'iOS',
        'iPad': 'iOS',
        'Macintosh': 'macOS',
        'Linux': 'Linux'
    }
    
    for key, value in platforms.items():
        if key in user_agent:
            return value
    return 'Unknown'

@bp.route("/subscriptions")
def subscription_overview():
    total_subs = PushSubscription.query.count()
    current_app.logger.info(f"[SUBS][VIEW] Total subscriptions found: {total_subs}")
    
    walking_buses = WalkingBus.query.order_by(WalkingBus.id).all()
    grouped_subscriptions = {}
    all_participants = {}
    all_auth_tokens = {}
    grouped_logs = {}
    
    for bus in walking_buses:
        # Get subscriptions for this bus
        subscriptions = PushSubscription.query\
            .filter_by(walking_bus_id=bus.id)\
            .order_by(PushSubscription.created_at.desc())\
            .all()
        
        # Get participants for this bus
        participants = {
            p.id: p.name 
            for p in Participant.query.filter_by(walking_bus_id=bus.id)
        }
        all_participants.update(participants)
        
        # Get auth tokens for this bus
        auth_tokens = {
            t.token_identifier: t
            for t in AuthToken.query.filter_by(walking_bus_id=bus.id)
        }
        all_auth_tokens.update(auth_tokens)
        
        # Process subscriptions
        subscription_data = []
        for sub in subscriptions:
            token = all_auth_tokens.get(sub.token_identifier)
            participant_names = [
                all_participants.get(pid)
                for pid in sub.participant_ids
            ]
            
            subscription_data.append({
                'id': sub.id,
                'token_identifier': sub.token_identifier,
                'endpoint': sub.endpoint,
                'created_at': sub.created_at,
                'last_used': token.last_used if token else None,
                'platform': get_platform(token.client_info) if token else 'Unknown',
                'participants': participant_names,
                'is_active': sub.is_active,
                'paused_at': sub.paused_at,
                'pause_reason': sub.pause_reason,
                'last_error_code': sub.last_error_code
            })
        
        grouped_subscriptions[bus.id] = {
            'bus_name': bus.name,
            'subscriptions': subscription_data
        }

        # Get and process logs
        cutoff_date = datetime.now() - timedelta(days=7)
        logs = PushNotificationLog.query\
            .filter_by(walking_bus_id=bus.id)\
            .filter(PushNotificationLog.timestamp >= cutoff_date)\
            .order_by(PushNotificationLog.timestamp.desc())\
            .all()

        current_app.logger.info(f"""
            [LOGS][DEBUG] Processing logs for bus {bus.id}:
            Total count: {len(logs)}
            Data sample: {[log.notification_data for log in logs[:2]]}
        """)

        for log in logs:
            # Set platform info
            if log.subscription:
                current_token = log.subscription.get_current_auth_token()
                client_info = current_token.client_info if current_token else 'Unknown'
                log.platform = get_platform(client_info)
                log.historical_endpoint = log.subscription.endpoint
                log.historical_client_info = get_platform(client_info)
            elif log.notification_data and 'subscription_info' in log.notification_data:
                subscription_info = log.notification_data['subscription_info']
                client_info = subscription_info.get('client_info', {})
                log.platform = get_platform(client_info)
                log.historical_endpoint = subscription_info.get('endpoint', 'Unknown')
                log.historical_client_info = get_platform(client_info)
            else:
                log.platform = 'Unknown'
                log.historical_endpoint = 'Unknown'
                log.historical_client_info = 'Unknown'

            # Add participant name processing
            participant_id = log.notification_data.get('participant_id')
            log.participant_name = participants.get(participant_id, '-')

            # Determine attempted_send status
            log.attempted_send = any([
                log.notification_data.get('attempted_send', False),
                log.success,
                log.status_code == 201
            ])

            current_app.logger.info(f"""
                [LOG][DEBUG] Log entry {log.id}:
                - Attempted: {log.attempted_send}
                - Success: {log.success}
                - Status: {log.status_code}
                - Data: {log.notification_data}
            """)

        grouped_logs[bus.id] = {
            'bus_name': bus.name,
            'logs': logs
        }

    return render_template(
        'subscriptions.html',
        grouped_subscriptions=grouped_subscriptions,
        grouped_logs=grouped_logs
    )





@bp.route("/share")
def share():
    """Template route that uses dictionary directly"""
    token_data = get_active_temp_tokens()
    return render_template("share.html",
                         active_tokens=token_data['tokens'],
                         token_count=token_data['count'],
                         max_tokens=token_data['max'],
                         login_link_validity_minutes=TOKEN_VALIDITY_MINUTES)


@bp.route("/scheduler")
def scheduler_view():
    # Define day order mapping
    day_order = {
        'Monday': 0,
        'Tuesday': 1,
        'Wednesday': 2,
        'Thursday': 3,
        'Friday': 4,
        'Saturday': 5,
        'Sunday': 6
    }

    # Get all scheduler jobs from database
    jobs = SchedulerJob.query.order_by(SchedulerJob.next_run_time).all()
    
    # Group jobs by walking bus
    grouped_jobs = {}
    for job in jobs:
        if job.walking_bus_id not in grouped_jobs:
            grouped_jobs[job.walking_bus_id] = {
                'bus_name': job.walking_bus.name,
                'bus_id': job.walking_bus_id,
                'jobs': []
            }
        
        # Parse job_id to get day info (format: notify_bus_1_monday)
        day = job.job_id.split('_')[-1].capitalize()
        
        grouped_jobs[job.walking_bus_id]['jobs'].append({
            'id': job.job_id,
            'day': day,
            'day_order': day_order[day], # Add numeric order value
            'next_run': job.next_run_time,
            'type': job.job_type,
            'function_name': 'send_walking_bus_notifications',
            'function_description': 'Sends push notifications 1h before bus start'
        })
        
        # Sort jobs by day_order
        grouped_jobs[job.walking_bus_id]['jobs'].sort(key=lambda x: x['day_order'])
    
    return render_template('scheduler.html', grouped_jobs=grouped_jobs)


@bp.route("/api/temp-tokens")
@require_auth
def get_active_temp_tokens_route():
    """API endpoint that returns JSON response"""
    return jsonify(get_active_temp_tokens())


@bp.route("/api/generate-temp-token")
@require_auth
def generate_temp_token_route():
    return generate_temp_token()

# No require_auth !! #
@bp.route("/temp-login/<token>")
def temp_login_route(token):
    if request.headers.get('Accept') == 'application/json':
        temp_token = TempToken.query.get(token)
        
        if not temp_token or datetime.now() > temp_token.expiry:
            return jsonify({
                "success": False,
                "error": "Ungültiger oder abgelaufener Login Link"
            }), 401

        # Regular share token flow
        current_app.logger.info(f"[TEMP-LOGIN] Processing share token: {token}")
        auth_result = create_auth_token(
            temp_token.walking_bus_id,
            temp_token.walking_bus_name,
            temp_token.bus_password_hash,
            client_info=request.headers.get('User-Agent')
        )

        # Set up session
        session['walking_bus_id'] = temp_token.walking_bus_id
        session['walking_bus_name'] = temp_token.walking_bus_name
        session['bus_password_hash'] = temp_token.bus_password_hash
        session.permanent = True

        # Token bleibt bestehen bis zum Ablauf (mehrfach verwendbar)
        # db.session.delete(temp_token) - REMOVED: Token soll mehrfach verwendbar sein
        db.session.commit()  # Commit nur für Session-Updates

        response = jsonify({
            'success': True,
            'auth_token': auth_result['token'],
            'redirect_url': url_for('main.index')
        })

        # Set cookie using standardized settings
        response.set_cookie(**auth_result['cookie_settings'])

        return response

    # Initial page load
    return render_template('temp-login.html')




@bp.route("/api/temp-token/<token>", methods=["DELETE"])
@require_auth
def delete_temp_token(token):
    try:
        current_app.logger.info(f"Attempting to delete token: {token}")
        token_data = TempToken.query.get(token)
        
        if token_data and token_data.walking_bus_id == session['walking_bus_id']:
            db.session.delete(token_data)
            db.session.commit()
            current_app.logger.info(f"Token {token} successfully deleted")
            return jsonify({"success": True})
        else:
            current_app.logger.warning(f"Token {token} not found")
            return jsonify({"error": "Token not found"}), 404
            
    except Exception as e:
        current_app.logger.error(f"Error deleting token: {str(e)}")
        db.session.rollback()
        return jsonify({"error": str(e)}), 500


@bp.route("/auth-tokens")
def list_auth_tokens():
    tokens = AuthToken.query.order_by(AuthToken.last_used.desc()).all()
    temp_tokens = TempToken.query.order_by(TempToken.created_at.desc()).all()
    
    # Get all participants for name lookup
    participants = Participant.query.all()
    participant_map = {p.id: p.name for p in participants}
    
    # Get all push subscriptions for lookup
    subscriptions = PushSubscription.query.all()
    subscription_map = {}
    for sub in subscriptions:
        if sub.token_identifier not in subscription_map:
            subscription_map[sub.token_identifier] = []
        # Map participant IDs to names
        participant_names = [participant_map.get(pid) for pid in sub.participant_ids if pid in participant_map]
        subscription_map[sub.token_identifier].append({
            'participants': participant_names,
            'is_active': sub.is_active,
            'endpoint': sub.endpoint
        })
       
    enhanced_tokens = []
    for token in tokens:
        token_dict = {
            'id': token.id,
            'token_identifier': token.token_identifier,
            'platform': get_platform(token.client_info),
            'created_at': token.created_at,
            'last_used': token.last_used,
            'expires_at': token.expires_at,
            'is_active': token.is_active,
            'invalidated_at': token.invalidated_at,
            'invalidation_reason': token.invalidation_reason,
            'walking_bus_id': token.walking_bus_id,
            'is_pwa_installed': token.is_pwa_installed,
            'pwa_status_updated_at': token.pwa_status_updated_at,
            'subscriptions': subscription_map.get(token.token_identifier, [])
        }
        enhanced_tokens.append(token_dict)
    
    current_time = datetime.now()
    
    return render_template(
        "auth_tokens.html",
        tokens=enhanced_tokens,
        temp_tokens=temp_tokens,
        current_time=current_time
    )


@bp.route("/api/cleanup-tokens", methods=["POST"])
@require_auth
def cleanup_tokens():
    """Manually cleanup expired tokens"""
    try:
        cleanup_expired_tokens()
        cleaned_auth_tokens = cleanup_expired_auth_tokens()
        cleanup_old_tokens()
        return jsonify({
            "success": True,
            "cleaned_auth_tokens": cleaned_auth_tokens,
            "message": "Expired and old inactive tokens cleaned up"
        })
    except Exception as e:
        current_app.logger.error(f"Error during token cleanup: {str(e)}")
        return jsonify({"error": str(e)}), 500


@bp.route("/api/auth-token/<token_id>", methods=["DELETE"])
@require_auth
def revoke_auth_token(token_id):
    token = AuthToken.query.get(token_id)
    if token and token.walking_bus_id == session['walking_bus_id']:
        token.invalidate("Manually revoked")
        db.session.commit()
        return jsonify({"success": True})
    return jsonify({"error": "Token not found"}), 404

########################################
########################################


@bp.route("/api/initial-load")
@require_auth
def get_initial_load():
    try:
        walking_bus_id = get_current_walking_bus_id()
        stations_data = get_stations_data(walking_bus_id)
        return jsonify({"stations": stations_data})
    except Exception as e:
        current_app.logger.error(f"[INITIAL_LOAD] Error: {str(e)}")
        return jsonify({"error": str(e)}), 500


def get_stations_data(walking_bus_id):
    """Helper function to get stations with participants"""
    stations = (Station.query
               .filter_by(walking_bus_id=walking_bus_id)
               .order_by(Station.position)
               .all())

    return [{
        "id": station.id,
        "name": station.name,
        "position": station.position,
        "arrival_time": station.arrival_time.strftime("%H:%M") if station.arrival_time else None,
        "participants": [{
            "id": p.id,
            "name": p.name
        } for p in station.participants]
    } for station in stations]




def get_week_overview_data(walking_bus_id):
    """Helper function to get week overview"""
    today = get_current_date()
    week_data = []
    
    for i in range(6):
        current_date = today + timedelta(days=i)
        is_active, reason, reason_type = check_walking_bus_day(
            current_date,
            include_reason=True,
            walking_bus_id=walking_bus_id
        )
        
        week_data.append({
            'date': current_date.isoformat(),
            'is_active': is_active,
            'reason': reason,
            'reason_type': reason_type,
            'total_confirmed': calculate_total_confirmed(walking_bus_id, current_date, is_active)
        })
    
    return week_data


def calculate_total_confirmed(walking_bus_id, target_date, is_active):
    """
    Calculate total confirmed participants for a specific date
    Args:
        walking_bus_id: ID of the walking bus
        target_date: Date to check
        is_active: Whether walking bus operates on this date
    Returns:
        int: Number of confirmed participants
    """
    if not is_active:
        return 0
        
    # Get all participants with stations
    participants = Participant.query.filter(
        Participant.walking_bus_id == walking_bus_id,
        Participant.station_id.isnot(None)
    ).all()
    
    # Get calendar entries for this date
    calendar_entries = CalendarStatus.query.filter_by(
        walking_bus_id=walking_bus_id,
        date=target_date
    ).all()
    
    # Create lookup dictionary for quick access
    calendar_lookup = {entry.participant_id: entry.status for entry in calendar_entries}
    
    # Count confirmed participants
    total_confirmed = 0
    weekday = WEEKDAY_MAPPING[target_date.weekday()]
    
    for participant in participants:
        # Check calendar override first, then default weekday setting
        if participant.id in calendar_lookup:
            if calendar_lookup[participant.id]:
                total_confirmed += 1
        elif getattr(participant, weekday, True):
            total_confirmed += 1
            
    current_app.logger.debug(f"[TOTAL_CONFIRMED] Date: {target_date}, Active: {is_active}, Count: {total_confirmed}")
    return total_confirmed



########################################
########################################




# Station Routes
@bp.route("/api/stations", methods=["GET"])
@require_auth
def get_stations():
    walking_bus_id = get_current_walking_bus_id()
    selected_date = request.args.get('date')
    is_admin = request.args.get('admin', '0') == '1'
    
    if selected_date:
        target_date = datetime.strptime(selected_date, '%Y-%m-%d').date()
    else:
        target_date = get_current_date()

    # Get regular stations with eager loading of participants
    stations = (Station.query
               .filter_by(walking_bus_id=walking_bus_id)
               .order_by(Station.position)
               .all())

    result = []

    # Add unassigned section only for admin view
    if is_admin:
        unassigned_participants = Participant.query.filter_by(
            walking_bus_id=walking_bus_id,
            station_id=None
        ).order_by(Participant.position).all()

        if unassigned_participants:
            result.append(create_unassigned_section(unassigned_participants, target_date))

    # Process regular stations
    for station in stations:
        station_data = {
            "id": station.id,
            "name": station.name,
            "position": station.position,
            "arrival_time": station.arrival_time.strftime("%H:%M") if station.arrival_time else None,
            "participants": create_participant_list(station.participants, target_date, is_admin)
        }
        result.append(station_data)

    return jsonify(result)


def create_unassigned_section(participants, target_date):
    """Helper function to create unassigned section data"""
    unassigned_data = []
    for p in participants:
        participant_data = create_participant_data(p, target_date, True)
        unassigned_data.append(participant_data)
    
    return {
        "id": "unassigned",
        "name": "Nicht zugeordnete Teilnehmer",
        "position": -1,
        "participants": unassigned_data
    }


def create_participant_list(participants, target_date, is_admin):
    """Helper function to create participant list with appropriate data"""
    return [create_participant_data(p, target_date, is_admin) for p in participants]


def create_participant_data(participant, target_date, is_admin):
    """Helper function to create participant data based on view type"""
    calendar_entry = CalendarStatus.query.filter_by(
        participant_id=participant.id,
        date=target_date,
        walking_bus_id=participant.walking_bus_id
    ).first()
    
    status = calendar_entry.status if calendar_entry else getattr(
        participant, 
        WEEKDAY_MAPPING[target_date.weekday()], 
        True
    )
    
    # Base data for both views
    data = {
        "id": participant.id,
        "name": participant.name,
        "status": status
    }
    
    # Additional data for admin view
    if is_admin:
        data.update({
            "monday": participant.monday,
            "tuesday": participant.tuesday,
            "wednesday": participant.wednesday,
            "thursday": participant.thursday,
            "friday": participant.friday,
            "saturday": participant.saturday,
            "sunday": participant.sunday,
            "position": participant.position
        })
    
    return data


@bp.route("/api/stations", methods=["POST"])
@require_auth
def create_station():
    walking_bus_id = get_current_walking_bus_id()
    data = request.get_json()
    
    # First update positions of existing stations to make room
    existing_stations = Station.query.filter(Station.position >= 0).order_by(Station.position).all()
    for station in existing_stations:
        station.position += 1
    
    # Create new station at position 0
    new_station = Station(name=data['name'], position=0, walking_bus_id=walking_bus_id)
    db.session.add(new_station)
    db.session.commit()
    
    current_app.logger.info(f"Neue Haltestelle erstellt: {new_station.name} (ID: {new_station.id})")
    return jsonify({
        "id": new_station.id,
        "name": new_station.name,
        "position": new_station.position,
        "participants": []
    })



@bp.route("/api/stations/<int:station_id>", methods=["PUT"])
@require_auth
def update_station(station_id):
    try:
        walking_bus_id = get_current_walking_bus_id()
        station = Station.query.filter_by(id=station_id, walking_bus_id=walking_bus_id).first_or_404()
        
        data = request.get_json()
        old_name = station.name
        
        # Add debug logging
        current_app.logger.debug(f"Received update data: {data}")
        
        if 'name' in data:
            station.name = data['name']
            
        if 'arrival_time' in data:
            current_app.logger.debug(f"Processing arrival time: {data['arrival_time']}")
            if data['arrival_time']:
                hours, minutes = map(int, data['arrival_time'].split(':'))
                station.arrival_time = datetime_time(hours, minutes)
                current_app.logger.debug(f"Set arrival time to: {station.arrival_time}")
            else:
                station.arrival_time = None
                
        db.session.commit()
        
        # Log the final state
        current_app.logger.info(f"Station updated - Name: {station.name}, Time: {station.arrival_time}")
        return jsonify({'status': 'success'})
        
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Error updating station: {str(e)}")
        return jsonify({'error': str(e)}), 400



@bp.route("/api/stations/<int:station_id>", methods=["DELETE"])
@require_auth
def delete_station(station_id):
    walking_bus_id = get_current_walking_bus_id()
    station = Station.query.filter_by(id=station_id, walking_bus_id=walking_bus_id).first_or_404()
    
    db.session.delete(station)
    db.session.commit()
    return jsonify({"success": True})



@bp.route("/api/stations/<int:station_id>/stats")
@require_auth
def get_station_stats(station_id):
    try:
        walking_bus_id = get_current_walking_bus_id()
        station = Station.query.filter_by(id=station_id, walking_bus_id=walking_bus_id).first_or_404()
        total = len(station.participants)
        today = get_current_date()
        
        # Use a different variable name to avoid conflict with function name
        is_active_day = check_walking_bus_day(today)
        
        active = sum(1 for p in station.participants if p.status_today) if is_active_day else 0
        
        return jsonify({
            "total": total,
            "active": active
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500



@bp.route("/api/stations/stats/total")
@require_auth
def get_stations_total_stats():
    try:
        walking_bus_id = get_current_walking_bus_id()
        # Get all stations for current walking bus
        stations = Station.query.filter_by(walking_bus_id=walking_bus_id).all()
        
        # Sum up all participants across stations
        total = sum(len(station.participants) for station in stations)
        
        today = get_current_date()
        is_active_day = check_walking_bus_day(today)
        
        # Sum up active participants across all stations
        active = sum(sum(1 for p in station.participants if p.status_today) 
                    for station in stations) if is_active_day else 0
        
        return jsonify({
            "total": total,
            "active": active
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500



@bp.route("/api/stations/order", methods=["PUT"])
@require_auth
def update_stations_order():
    try:
        walking_bus_id = get_current_walking_bus_id()
        data = request.get_json()
        if not isinstance(data, list):
            return jsonify({"error": "Invalid data format. Expected a list."}), 400

        # Validate all station IDs exist before updating
        station_ids = [station_data['id'] for station_data in data]
        stations = Station.query.filter(
            Station.id.in_(station_ids),
            Station.walking_bus_id == walking_bus_id
        ).all()
        
        # Create a mapping of id to station for efficient updates
        station_map = {station.id: station for station in stations}
        
        # Update positions
        for station_data in data:
            station_id = station_data['id']
            if station_id in station_map:
                station_map[station_id].position = station_data['position']
        
        db.session.commit()
        return jsonify({"success": True}), 200
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Error updating station order: {str(e)}")
        return jsonify({"error": str(e)}), 500



# Participant Routes
@bp.route("/api/participants", methods=["POST"])
@require_auth
def create_participant():
    walking_bus_id = get_current_walking_bus_id()
    data = request.get_json()
    today = get_current_date()
    weekday = WEEKDAY_MAPPING[today.weekday()]
    
    # Verify station belongs to current walking bus
    station = Station.query.filter_by(
        id=data['station_id'], 
        walking_bus_id=walking_bus_id
    ).first_or_404()
    
    new_participant = Participant(
        name=data['name'],
        station_id=data['station_id'],
        position=data['position'],
        walking_bus_id=walking_bus_id  # Add walking bus association
    )
    db.session.add(new_participant)
    db.session.flush()
    current_app.logger.info(f"Neuer Teilnehmer erstellt: {new_participant.name} (ID: {new_participant.id})")
    
    calendar_entry = CalendarStatus(
        participant_id=new_participant.id,
        date=today,
        status=getattr(new_participant, weekday, True),
        is_manual_override=False,
        walking_bus_id=walking_bus_id  # Add walking bus association
    )
    db.session.add(calendar_entry)
    
    new_participant.status_today = calendar_entry.status
    db.session.commit()
    
    return jsonify({
        "id": new_participant.id,
        "name": new_participant.name,
        "position": new_participant.position,
        "monday": new_participant.monday,
        "tuesday": new_participant.tuesday,
        "wednesday": new_participant.wednesday,
        "thursday": new_participant.thursday,
        "friday": new_participant.friday,
        "saturday": new_participant.saturday,
        "sunday": new_participant.sunday,
        "status_today": new_participant.status_today
    })


@bp.route("/api/stations/<int:station_id>/participants/<int:participant_id>", methods=["PUT"])
@require_auth
def update_participant(station_id, participant_id):
    walking_bus_id = get_current_walking_bus_id()
    
    participant = Participant.query.filter_by(
        id=participant_id,
        walking_bus_id=walking_bus_id
    ).first_or_404()
    
    data = request.get_json()
    old_name = participant.name
    old_station_id = participant.station_id
    
    # Verify new station belongs to same walking bus if station_id is being updated
    if 'station_id' in data:
        Station.query.filter_by(
            id=data['station_id'],
            walking_bus_id=walking_bus_id
        ).first_or_404()
    
    # Handle position updates
    if 'position' in data:
        new_position = data['position']
        new_station_id = data.get('station_id', old_station_id)
        
        # Update positions in new station
        station_participants = Participant.query.filter_by(
            station_id=new_station_id,
            walking_bus_id=walking_bus_id
        ).order_by(Participant.position).all()
        
        # Remove participant from list if it exists
        station_participants = [p for p in station_participants if p.id != participant_id]
        
        # Insert participant at new position
        station_participants.insert(new_position, participant)
        
        # Update all positions
        for idx, p in enumerate(station_participants):
            p.position = idx
    
    # Update participant fields
    for field in ['name', 'station_id', 'monday', 'tuesday', 'wednesday',
                 'thursday', 'friday', 'saturday', 'sunday']:
        if field in data:
            setattr(participant, field, data[field])
    
    db.session.commit()
    return jsonify({"success": True})


@bp.route("/api/participants/<int:participant_id>", methods=["DELETE"])
@require_auth
def delete_participant(participant_id):
    try:
        walking_bus_id = get_current_walking_bus_id()
        
        # Delete calendar entries for this participant within the walking bus
        CalendarStatus.query.filter_by(
            participant_id=participant_id,
            walking_bus_id=walking_bus_id
        ).delete()
        
        # Get and verify participant belongs to current walking bus
        participant = Participant.query.filter_by(
            id=participant_id,
            walking_bus_id=walking_bus_id
        ).first_or_404()
        
        name = participant.name  # Store name before deletion
        current_app.logger.info(f"Lösche Teilnehmer {name} (ID: {participant_id})")
        
        db.session.delete(participant)
        db.session.commit()
        return jsonify({"success": True})
        
    except Exception as e:
        db.session.rollback()
        return jsonify({"error": str(e)}), 500


@bp.route("/api/participation/<int:participant_id>", methods=["PATCH"])
@require_auth
def toggle_participation(participant_id):
    walking_bus_id = get_current_walking_bus_id()
    data = request.get_json()
    target_date = datetime.strptime(data['date'], '%Y-%m-%d').date() if data.get('date') else get_current_date()
    
    participant = Participant.query.filter_by(
        id=participant_id,
        walking_bus_id=walking_bus_id
    ).first_or_404()
    
    calendar_entry = CalendarStatus.query.filter_by(
        participant_id=participant_id,
        date=target_date,
        walking_bus_id=walking_bus_id
    ).first()

    new_status = not (calendar_entry.status if calendar_entry else getattr(participant, WEEKDAY_MAPPING[target_date.weekday()], True))
    
    if calendar_entry:
        calendar_entry.status = new_status
        calendar_entry.is_manual_override = True
    else:
        calendar_entry = CalendarStatus(
            participant_id=participant_id,
            date=target_date,
            status=new_status,
            is_manual_override=True,
            walking_bus_id=walking_bus_id
        )
        db.session.add(calendar_entry)

    if target_date == get_current_date():
        participant.status_today = new_status
    
    db.session.commit()
    
    return jsonify({
        "status_today": new_status,
        "participant_id": participant.id,
        "date": target_date.isoformat()
    })


@bp.route("/api/participant/<int:participant_id>/weekday-status/<string:weekday>")
@require_auth
def get_participant_weekday_status(participant_id, weekday):
    walking_bus_id = get_current_walking_bus_id()
    
    participant = Participant.query.filter_by(
        id=participant_id,
        walking_bus_id=walking_bus_id
    ).first_or_404()
    
    status = getattr(participant, weekday, True)
    return jsonify({"status": status})


@bp.route("/api/attendance/<int:participant_id>", methods=["PATCH"])
@require_auth
def toggle_attendance(participant_id):
    walking_bus_id = get_current_walking_bus_id()
    current_date = get_current_date()
    
    # Nur für aktuellen Tag möglich
    participant = Participant.query.filter_by(
        id=participant_id,
        walking_bus_id=walking_bus_id
    ).first_or_404()
    
    # Prüfe ob Teilnehmer heute zugesagt hat
    calendar_entry = CalendarStatus.query.filter_by(
        participant_id=participant_id,
        date=current_date,
        walking_bus_id=walking_bus_id
    ).first()
    
    # Bestimme den aktuellen Teilnahme-Status
    current_participation = calendar_entry.status if calendar_entry else getattr(
        participant, WEEKDAY_MAPPING[current_date.weekday()], True
    )
    
    # Nur für Teilnehmer die zugesagt haben
    if not current_participation:
        return jsonify({"error": "Anwesenheit kann nur für teilnehmende Personen geändert werden"}), 400
    
    # Erstelle Calendar Entry wenn nicht vorhanden
    if not calendar_entry:
        calendar_entry = CalendarStatus(
            participant_id=participant_id,
            date=current_date,
            status=True,  # Implizit durch Teilnahme
            is_manual_override=False,
            attendance=False,
            walking_bus_id=walking_bus_id
        )
        db.session.add(calendar_entry)
    
    # Toggle Anwesenheit
    calendar_entry.attendance = not calendar_entry.attendance
    db.session.commit()
    
    # Redis Event senden
    redis_client.publish(f'walking_bus_{walking_bus_id}_attendance', json.dumps({
        'participant_id': participant_id,
        'attendance': calendar_entry.attendance,
        'date': current_date.isoformat()
    }))
    
    return jsonify({
        "attendance": calendar_entry.attendance,
        "participant_id": participant.id,
        "date": current_date.isoformat()
    })


@bp.route("/api/participation/<int:participant_id>/status")
@require_auth
def get_participant_current_status(participant_id):
    date = request.args.get('date')
    walking_bus_id = get_current_walking_bus_id()
    
    # Get calendar entry for this specific date
    calendar_entry = CalendarStatus.query.filter_by(
        participant_id=participant_id,
        date=date,
        walking_bus_id=walking_bus_id
    ).first()
    
    # Return calendar status if it exists, otherwise return default True
    return jsonify({
        "status": calendar_entry.status if calendar_entry else True
    })

#################################
#################################

@bp.route("/api/daily-status", methods=["GET", "POST"])
@require_auth
def get_daily_status():
    # Get token from cookie and check for renewal
    token = request.cookies.get('auth_token')
    auth_result = check_and_renew_token(token) if token else None
    
    walking_bus_id = get_current_walking_bus_id()

    # Handle both GET and POST parameters
    if request.method == "POST":
        data = request.get_json()
        date_str = data.get('date')
    else:
        date_str = request.args.get('date')
        
    target_date = datetime.strptime(date_str, '%Y-%m-%d').date() if date_str else get_current_date()

    # Get schedule information
    schedule = WalkingBusSchedule.query.filter_by(walking_bus_id=walking_bus_id).first()
    weekday = WEEKDAY_MAPPING[target_date.weekday()]
    
    schedule_data = None
    if schedule:
        start_time = getattr(schedule, f"{weekday}_start", None)
        end_time = getattr(schedule, f"{weekday}_end", None)
        schedule_data = {
            "start": start_time.strftime("%H:%M") if start_time else None,
            "end": end_time.strftime("%H:%M") if end_time else None
        }

    # Get walking bus status with reason
    is_active, reason, reason_type = check_walking_bus_day(
        target_date,
        include_reason=True,
        walking_bus_id=walking_bus_id
    )

    # Get holiday information
    holiday = SchoolHoliday.query.filter(
        SchoolHoliday.start_date <= target_date,
        SchoolHoliday.end_date >= target_date
    ).first()

    holiday_data = {
        "name": holiday.name,
        "start_date": holiday.start_date.isoformat(),
        "end_date": holiday.end_date.isoformat()
    } if holiday else None

    # Get daily note
    daily_note = DailyNote.query.filter_by(
        date=target_date,
        walking_bus_id=walking_bus_id
    ).first()

    # Get participant states for this date
    participants = Participant.query.filter_by(walking_bus_id=walking_bus_id).all()
    participant_states = {}
    participant_attendance = {}
    
    for participant in participants:
        calendar_entry = CalendarStatus.query.filter_by(
            participant_id=participant.id,
            date=target_date,
            walking_bus_id=walking_bus_id
        ).first()
        
        participant_states[participant.id] = calendar_entry.status if calendar_entry else getattr(
            participant,
            weekday,
            True
        )
        
        # Anwesenheit nur für aktuellen Tag laden
        if target_date == get_current_date():
            participant_attendance[participant.id] = calendar_entry.attendance if calendar_entry else False

    # Get companions for this date
    companions = Companion.query.filter_by(walking_bus_id=walking_bus_id).all()
    scheduled_companions = []
    
    for companion in companions:
        # Check if companion is normally scheduled for this day
        # Springer are not automatically scheduled - only manually
        is_normally_scheduled = getattr(companion, weekday, False) and not companion.is_substitute

        # Check individual schedules for recurring or otherwise complex plans
        custom_schedules = CompanionCustomSchedule.query.filter_by(
            companion_id=companion.id,
            walking_bus_id=walking_bus_id,
            is_active=True
        ).all()

        if any(custom_schedule.is_date_scheduled(target_date) for custom_schedule in custom_schedules):
            is_normally_scheduled = True
        
        # Check for manual overrides
        schedule_entry = CompanionSchedule.query.filter_by(
            companion_id=companion.id,
            date=target_date
        ).first()
        
        is_scheduled = is_normally_scheduled
        is_manual = False
        
        if schedule_entry:
            is_scheduled = schedule_entry.is_scheduled
            is_manual = schedule_entry.is_manual_override
        
        if is_scheduled:
            scheduled_companions.append({
                'id': companion.id,
                'name': companion.name,
                'is_substitute': companion.is_substitute,
                'is_manual': is_manual
            })

    # Get walking bus settings
    walking_bus = WalkingBus.query.filter_by(id=walking_bus_id).first()
    min_companions = walking_bus.min_companions if walking_bus and walking_bus.min_companions is not None else 2

    response = jsonify({
        "currentDate": target_date.isoformat(),
        "isWalkingBusDay": is_active,
        "stateReason": reason_type,
        "reason": reason,
        "holidayData": holiday_data,
        "note": daily_note.note if daily_note else None,
        "schedule": schedule_data,
        "participantStates": participant_states,
        "participantAttendance": participant_attendance if target_date == get_current_date() else {},
        "companions": scheduled_companions,
        "minCompanions": min_companions,
        "companionsWarning": len(scheduled_companions) < min_companions and is_active and (reason_type == 'ACTIVE' or reason_type == 'MANUAL_OVERRIDE'),
        "new_auth_token": auth_result['token'] if auth_result else None
    })

    # Set new cookie if token was renewed
    if auth_result:
        response.set_cookie(**auth_result['cookie_settings'])

    return response


@bp.route('/api/weather/get-calculations')
@require_auth
def get_bus_weather():
    bus_id = get_current_walking_bus_id()
    date = request.args.get('date')
    
    print(f"[WEATHER] Fetching for bus_id: {bus_id}, date: {date}")
    
    try:
        date_obj = datetime.strptime(date, '%Y-%m-%d').date()
        
        calculation = WeatherCalculation.query.filter_by(
            walking_bus_id=bus_id,
            date=date_obj
        ).order_by(WeatherCalculation.last_updated.desc()).first()
        
        if calculation:
            print(f"[WEATHER] Found: type={calculation.calculation_type}, "
                  f"precip={calculation.precipitation}, pop={calculation.pop}")
            
            return jsonify({
                'status': 'success',
                'data': {
                    'icon': calculation.icon,
                    'precipitation': calculation.precipitation,
                    'pop': calculation.pop,
                    'calculation_type': calculation.calculation_type,
                    'last_updated': calculation.last_updated.isoformat()
                }
            })
        
        # No calculation found - try to create one from available data
        print(f"[WEATHER] No calculation found, trying to create one from available data")
        from app.services.weather_service import WeatherService
        from app.models import WalkingBusSchedule
        
        schedule = WalkingBusSchedule.query.filter_by(walking_bus_id=bus_id).first()
        if schedule:
            weather_service = WeatherService()
            weather_data = weather_service.get_weather_for_timeframe(date_obj, schedule, include_details=True)
            
            if weather_data:
                # Create and save the calculation
                calc = WeatherCalculation(
                    walking_bus_id=bus_id,
                    date=date_obj,
                    icon=weather_data['result']['icon'],
                    precipitation=weather_data['result']['precipitation'],
                    pop=weather_data['result']['pop'],
                    calculation_type=weather_data['calculation_details']['coverage_type'],
                    last_updated=get_current_time()
                )
                db.session.add(calc)
                db.session.commit()
                
                print(f"[WEATHER] Created calculation: type={calc.calculation_type}, "
                      f"precip={calc.precipitation}, pop={calc.pop}")
                
                return jsonify({
                    'status': 'success',
                    'data': {
                        'icon': calc.icon,
                        'precipitation': calc.precipitation,
                        'pop': calc.pop,
                        'calculation_type': calc.calculation_type,
                        'last_updated': calc.last_updated.isoformat()
                    }
                })
        
        print(f"[WEATHER] No data for bus {bus_id} on {date_obj}")
        return jsonify({
            'status': 'success',
            'data': None,
            'message': 'No weather data available yet'
        })
        
    except ValueError:
        print(f"[WEATHER] Invalid date format: {date}")
        return jsonify({
            'status': 'error',
            'message': 'Invalid date format'
        }), 400


@bp.route("/api/weather/trigger-update", methods=['POST'])
@require_auth
def trigger_weather_update():
    try:
        weather_service = WeatherService()
        update_result = weather_service.update_weather()
        
        if update_result["success"]:
            weather_service.update_weather_calculations()
            
        return jsonify({"status": "success"})
    except Exception as e:
        current_app.logger.error(f"[WEATHER] Update error: {str(e)}")
        return jsonify({"error": str(e)}), 500



@bp.route("/api/weather/update", methods=["POST"])
@require_auth
def update_weather():
    current_app.logger.info("[WEATHER_UPDATE] Starting manual weather update sequence")
    
    weather_service = WeatherService()
    
    # First step: Update weather data
    update_result = weather_service.update_weather()
    
    # Only proceed with calculations if weather update was successful
    if update_result["success"]:
        current_app.logger.info("[WEATHER_UPDATE] Weather data update successful, proceeding with calculations")
        
        try:
            # Perform weather calculations
            calc_result = weather_service.update_weather_calculations()
            
            if calc_result["success"]:
                final_message = "Weather update and calculations completed successfully"
                success = True
            else:
                final_message = f"Weather update succeeded but calculations failed: {calc_result['message']}"
                success = False
                
        except Exception as e:
            current_app.logger.error(f"[WEATHER_UPDATE] Calculation error: {str(e)}")
            final_message = f"Weather update succeeded but calculations failed: {str(e)}"
            success = False
    else:
        final_message = f"Weather update failed: {update_result['message']}"
        success = False
    
    current_app.logger.info(f"[WEATHER_UPDATE] Complete sequence finished. Status: {success}")
    
    return jsonify({
        "success": success,
        "message": final_message,
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    })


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
            'timestamp': record.timestamp.isoformat(),
            'precipitation': record.precipitation
        } for record in minutely_data],
        'hourly': [{
            'timestamp': record.timestamp.isoformat(),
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


@bp.route('/api/notifications/vapid-key')
def get_vapid_key():
    return current_app.config['VAPID_PUBLIC_KEY']
    

@bp.route('/api/notifications/subscription', methods=['POST'])
@require_auth
def create_push_subscription():
    walking_bus_id = get_current_walking_bus_id()
    data = request.json
    subscription = data['subscription']
    participant_ids = data['participantIds']
    
    token = request.cookies.get('auth_token')
    auth_token = AuthToken.query.filter_by(id=token).first_or_404()
    
    # Find existing subscriptions
    existing_subscription = PushSubscription.query.filter_by(
        token_identifier=auth_token.token_identifier,
        walking_bus_id=walking_bus_id
    ).first()
    
    if existing_subscription:
        # Update existing subscription
        existing_subscription.endpoint = subscription['endpoint']
        existing_subscription.p256dh = subscription['keys']['p256dh']
        existing_subscription.auth = subscription['keys']['auth']
        existing_subscription.participant_ids = participant_ids
        existing_subscription.is_active = True  # Reactivate
        existing_subscription.paused_at = None  # Clear pause timestamp
        existing_subscription.pause_reason = None  # Clear pause reason
        existing_subscription.last_error_code = None  # Clear error code
    else:
        # Create new subscription
        new_subscription = PushSubscription(
            token_identifier=auth_token.token_identifier,
            endpoint=subscription['endpoint'],
            p256dh=subscription['keys']['p256dh'],
            auth=subscription['keys']['auth'],
            walking_bus_id=walking_bus_id,
            participant_ids=participant_ids,
            is_active=True
        )
        db.session.add(new_subscription)
    
    try:
        db.session.commit()
        return jsonify({'status': 'success'})
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f'[NOTI] Error saving subscription: {str(e)}')
        return jsonify({'error': 'Failed to save subscription'}), 500


def cleanup_duplicate_subscriptions():
    """Remove duplicate subscriptions keeping only the latest per token_identifier"""
    try:
        # Get all token_identifiers that have multiple subscriptions
        query = db.session.query(PushSubscription.token_identifier)\
            .group_by(PushSubscription.token_identifier)\
            .having(db.func.count() > 1)
        
        duplicate_tokens = [row[0] for row in query.all()]
        
        for token_id in duplicate_tokens:
            # Get all subscriptions for this token ordered by creation date
            subs = PushSubscription.query\
                .filter_by(token_identifier=token_id)\
                .order_by(PushSubscription.created_at.desc())\
                .all()
            
            # Keep the newest, delete the rest
            for sub in subs[1:]:
                db.session.delete(sub)
        
        db.session.commit()
        current_app.logger.info(f"Cleaned up {len(duplicate_tokens)} duplicate subscriptions")
        
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Error cleaning up duplicates: {str(e)}")



@bp.route('/api/notifications/subscription', methods=['GET'])
@require_auth
def get_subscription_details():
    walking_bus_id = get_current_walking_bus_id()
    token = request.cookies.get('auth_token')
    auth_token = AuthToken.query.filter_by(id=token).first_or_404()

    subscription = PushSubscription.query.filter_by(
        token_identifier=auth_token.token_identifier,
        walking_bus_id=walking_bus_id
    ).order_by(PushSubscription.created_at.desc()).first()

    if subscription:
        return jsonify({
            'subscription': {
                'endpoint': subscription.endpoint,
                'keys': {
                    'p256dh': subscription.p256dh,
                    'auth': subscription.auth
                },
                'is_active': subscription.is_active
            },
            'participantIds': subscription.participant_ids
        })
    
    return jsonify({'participantIds': []})


@bp.route('/api/notifications/subscription', methods=['DELETE'])
@require_auth
def delete_push_subscription():
    walking_bus_id = get_current_walking_bus_id()
    token = request.cookies.get('auth_token')
    auth_token = AuthToken.query.filter_by(id=token).first_or_404()

    # Handle user-initiated deletion of specific subscription
    if request.json.get('user_initiated'):
        token_identifier = request.json.get('token_identifier')
        endpoint = request.json.get('endpoint')
        current_app.logger.info(f"[NOTI] Processing user deletion for token {token_identifier}")
        
        subscription = PushSubscription.query.filter_by(
            token_identifier=token_identifier,
            endpoint=endpoint,
            walking_bus_id=walking_bus_id
        ).first()
        
        if subscription:
            db.session.delete(subscription)
            db.session.commit()
            current_app.logger.info(f"[NOTI] Successfully deleted user-specified subscription")
            return jsonify({'status': 'success', 'removed_count': 1})
        
        return jsonify({'status': 'success', 'removed_count': 0})

    # Handle system cleanup (scheduler worker)
    if request.json.get('complete_removal'):
        current_app.logger.info(f"[NOTI] Processing system cleanup for token {auth_token.token_identifier}")
        
        subscriptions = PushSubscription.query.filter_by(
            token_identifier=auth_token.token_identifier,
            walking_bus_id=walking_bus_id
        ).all()
        
        for subscription in subscriptions:
            db.session.delete(subscription)
        
        db.session.commit()
        current_app.logger.info(f"[NOTI] Removed {len(subscriptions)} subscriptions")
        return jsonify({'status': 'success', 'removed_count': len(subscriptions)})

    # Handle single subscription removal/deactivation
    endpoint = request.json['endpoint']
    subscription = PushSubscription.query.filter_by(
        endpoint=endpoint,
        token_identifier=auth_token.token_identifier,
        walking_bus_id=walking_bus_id
    ).first()
    
    if subscription:
        subscription.is_active = False
        subscription.paused_at = get_current_time()
        current_app.logger.info(f"[NOTI] System paused subscription {subscription.id}")
        db.session.commit()
    
    return jsonify({'status': 'success'})


@bp.route('/api/notifications/test', methods=['POST'])
@require_auth
def test_notification():
    walking_bus_id = get_current_walking_bus_id()
    data = request.json
    participant_ids = data['participantIds']
    
    # Get current user's auth token
    token = request.cookies.get('auth_token')
    auth_token = AuthToken.query.filter_by(id=token).first_or_404()

    # Validate participants
    participants = Participant.query.filter(
        Participant.id.in_(participant_ids),
        Participant.walking_bus_id == walking_bus_id
    ).all()

    if not participants:
        return jsonify({
            'status': 'error',
            'message': 'Keine gültigen Teilnehmer gefunden'
        }), 400

    # Verify user has active subscription
    subscription = PushSubscription.query.filter_by(
        token_identifier=auth_token.token_identifier,
        walking_bus_id=walking_bus_id,
        is_active=True
    ).first()

    if not subscription:
        return jsonify({
            'status': 'error',
            'message': 'Keine aktive Push-Subscription gefunden'
        }), 400

    # Create job data with user identifier
    job_data = {
        'type': 'test_notification',
        'walking_bus_id': walking_bus_id,
        'participant_ids': participant_ids,
        'token_identifier': auth_token.token_identifier
    }

    # Store in Redis for scheduler
    job_key = f'test_notification:{walking_bus_id}:{int(time.time())}'
    redis_client.setex(
        job_key,
        300,  # 5 minutes TTL
        json.dumps(job_data)
    )

    # Notify scheduler
    redis_client.publish('test_notification_requests', json.dumps({
        'type': 'new_test_notification',
        'job_key': job_key
    }))

    current_app.logger.info(
        f"[TEST] Queued notification for bus {walking_bus_id}, "
        f"user {auth_token.token_identifier}, "
        f"with {len(participants)} participants"
    )

    return jsonify({
        'status': 'success',
        'message': 'Test-Benachrichtigung wird in 2 Minuten zugestellt',
        'participants': [
            {'id': p.id, 'name': p.name}
            for p in participants
        ]
    })



@bp.route('/api/notifications/broadcast', methods=['POST'])
@require_auth 
def broadcast_notification():
    walking_bus_id = get_current_walking_bus_id()
    push_service = PushService(walking_bus_id)
    
    data = request.json
    message = data.get('message', '').strip()
    target_bus_id = data.get('target_bus_id')
    
    if not message:
        return jsonify({'error': 'Message cannot be empty'}), 400

    unique_id = str(uuid4())
    results = []

    notification_data = {
        'title': 'Walking Bus Nachricht',
        'body': message,
        'data': {
            'type': 'broadcast',
            'messageId': unique_id
        },
        'tag': f'broadcast-{unique_id}',
        'actions': [{
            'action': 'okay',
            'title': 'OK'
        }],
        'requireInteraction': True
    }

    # Get subscriptions based on target
    subscriptions = push_service.get_subscriptions()
    if target_bus_id:
        subscriptions = [s for s in subscriptions if s.walking_bus_id == target_bus_id]

    for subscription in subscriptions:
        success, error, _ = push_service.send_notification(subscription, notification_data)
        results.append({
            'endpoint': subscription.endpoint,
            'success': success,
            'error': error
        })

    cleanup_result = push_service.cleanup_expired_subscriptions()

    return jsonify({
        'status': 'success',
        'results': results,
        'cleanup': cleanup_result
    })


@bp.route("/api/pwa-status", methods=["POST"])
@require_auth
def update_pwa_status():
    data = request.get_json()
    is_installed = data.get('is_installed', False)
    user_agent = data.get('user_agent')

    # Get current token
    token = request.cookies.get('auth_token')
    auth_token = AuthToken.query.filter_by(id=token).first_or_404()

    # Track changes for logging
    status_changed = auth_token.is_pwa_installed != is_installed
    agent_changed = auth_token.client_info != user_agent

    # Update token information
    if status_changed or agent_changed:
        auth_token.is_pwa_installed = is_installed
        auth_token.client_info = user_agent
        auth_token.pwa_status_updated_at = get_current_time()
        db.session.commit()

        current_app.logger.info(
            f"Updated PWA status for token {auth_token.token_identifier}: "
            f"installed={is_installed}, agent={user_agent}"
        )

    return jsonify({"success": True})


#####################################################
######################################################



# Schedule and Calendar Routes
@bp.route("/api/initialize-daily-status", methods=["POST"])
@require_auth
def initialize_daily_status():
    try:
        # Get and validate date from request
        data = request.get_json()
        requested_date = None
        if data and 'date' in data:
            try:
                requested_date = datetime.strptime(data['date'], '%Y-%m-%d').date()
            except ValueError:
                return jsonify({"error": "Invalid date format. Use YYYY-MM-DD"}), 400

        # Token handling
        token = request.cookies.get('auth_token')
        auth_result = check_and_renew_token(token) if token else None

        walking_bus_id = get_current_walking_bus_id()
        target_date = requested_date if requested_date else get_current_date()
        current_time = get_current_time().time()
        
        current_app.logger.info(f"Initializing daily status for {target_date} at {current_time}")

        # Update holiday cache
        refresh_calendar_holidays()

        # Clean up past entries for current date only
        if not requested_date:
            deleted_count = CalendarStatus.query.filter(
                CalendarStatus.date < target_date,
                CalendarStatus.walking_bus_id == walking_bus_id
            ).delete()
            current_app.logger.info(f"Deleted {deleted_count} past calendar entries")
            db.session.commit()

        # Get schedule information
        schedule = WalkingBusSchedule.query.filter_by(walking_bus_id=walking_bus_id).first()
        schedule_data = None
        if schedule:
            weekday = target_date.weekday()
            weekday_name = WEEKDAY_MAPPING[weekday]
            start_time = getattr(schedule, f"{weekday_name}_start", None)
            end_time = getattr(schedule, f"{weekday_name}_end", None)
            
            schedule_data = {
                "active": getattr(schedule, weekday_name, False),
                "start": start_time.strftime("%H:%M") if start_time else None,
                "end": end_time.strftime("%H:%M") if end_time else None
            }

        # Get daily note
        daily_note = DailyNote.query.filter_by(
            date=target_date,
            walking_bus_id=walking_bus_id
        ).first()

        # Check walking bus status with reason
        walking_bus_day, reason, reason_type = check_walking_bus_day(
            target_date, 
            include_reason=True,
            walking_bus_id=walking_bus_id
        )

        # Time check for current day
        time_passed = False
        today = get_current_date()

        if walking_bus_day and schedule_data and schedule_data["end"]:
            end_time = datetime.strptime(schedule_data["end"], "%H:%M").time()
            
            if target_date == today and current_time > end_time:
                walking_bus_day = False
                reason = "Der Walking Bus hat heute bereits stattgefunden."
                reason_type = "TIME_PASSED"
                time_passed = True

        # Handle reason formatting
        display_reason = (
            reason if time_passed
            else reason.get("full_reason", "") if reason_type == "HOLIDAY" and isinstance(reason, dict)
            else str(reason)
        )

        # Create response
        response = jsonify({
            "success": True,
            "currentDate": target_date.isoformat(),
            "isWalkingBusDay": walking_bus_day,
            "reason": display_reason,
            "reason_type": reason_type,
            "note": daily_note.note if daily_note else None,
            "schedule": schedule_data,
            "new_auth_token": auth_result['token'] if auth_result else None
        })

        # Set new cookie if token was renewed
        if auth_result:
            response.set_cookie(**auth_result['cookie_settings'])

        return response

    except Exception as e:
        current_app.logger.error(f"Error in initialize_daily_status: {str(e)}")
        db.session.rollback()
        return jsonify({"error": str(e)}), 500



@bp.route("/api/week-overview")
@require_auth
def get_week_overview():
    walking_bus_id = get_current_walking_bus_id()
    today = get_current_date()
    current_time = get_current_time().time()
    
    week_data = []
    
    for i in range(6):
        current_date = today + timedelta(days=i)
        # Get full walking bus day info including reason and reason_type
        is_active, reason, reason_type = check_walking_bus_day(
            current_date,
            include_reason=True,
            walking_bus_id=walking_bus_id
        )
        
        # Check if time has passed for today
        if current_date == today:
            schedule = WalkingBusSchedule.query.filter_by(walking_bus_id=walking_bus_id).first()
            if schedule:
                weekday = WEEKDAY_MAPPING[current_date.weekday()]
                end_time = getattr(schedule, f"{weekday}_end", None)
                if end_time and current_time > end_time:
                    is_active = False
                    reason = "Der Walking Bus hat heute bereits stattgefunden."
                    reason_type = "TIME_PASSED"
        
        # Get schedule information
        schedule = WalkingBusSchedule.query.filter_by(walking_bus_id=walking_bus_id).first()
        weekday = WEEKDAY_MAPPING[current_date.weekday()]
        is_schedule_day = schedule and getattr(schedule, weekday, False)
        
        # Check for manual override
        override = WalkingBusOverride.query.filter_by(
            date=current_date,
            walking_bus_id=walking_bus_id
        ).first()
        
        # Check for notes
        note = DailyNote.query.filter_by(
            date=current_date,
            walking_bus_id=walking_bus_id
        ).first()
        
        # Calculate total confirmed participants
        total_confirmed = 0
        if is_active:
            participants = Participant.query.filter(
                Participant.walking_bus_id == walking_bus_id,
                Participant.station_id.isnot(None)
            ).all()
            
            calendar_entries = CalendarStatus.query.filter_by(
                walking_bus_id=walking_bus_id,
                date=current_date
            ).all()
            
            calendar_lookup = {entry.participant_id: entry.status for entry in calendar_entries}
            
            for participant in participants:
                if participant.id in calendar_lookup:
                    if calendar_lookup[participant.id]:
                        total_confirmed += 1
                elif getattr(participant, weekday, True):
                    total_confirmed += 1

        # Get companions data for this date
        companions_count = 0
        min_companions = 0  # Default
        companions_warning = False
        
        if is_active:
            # Get walking bus config for min companions
            walking_bus = WalkingBus.query.get(walking_bus_id)
            if walking_bus:
                min_companions = walking_bus.min_companions if walking_bus.min_companions is not None else 0
            
            # Get companions scheduled for this date
            companions = Companion.query.filter_by(walking_bus_id=walking_bus_id).all()
            
            # Check companion schedules
            companion_schedule_entries = CompanionSchedule.query.filter_by(
                date=current_date,
                walking_bus_id=walking_bus_id
            ).all()
            
            schedule_lookup = {entry.companion_id: entry.is_scheduled for entry in companion_schedule_entries}
            
            for companion in companions:
                # Check if this companion is scheduled for this weekday
                if companion.id in schedule_lookup:
                    # Use explicit schedule entry
                    if schedule_lookup[companion.id]:
                        companions_count += 1
                else:
                    # Use default weekday schedule
                    is_normally_scheduled = getattr(companion, weekday, False) and not companion.is_substitute

                    # Include recurring individual schedules in the count
                    custom_schedules = CompanionCustomSchedule.query.filter_by(
                        companion_id=companion.id,
                        walking_bus_id=walking_bus_id,
                        is_active=True
                    ).all()

                    if any(custom_schedule.is_date_scheduled(current_date)
                           for custom_schedule in custom_schedules):
                        is_normally_scheduled = True

                    if is_normally_scheduled:
                        companions_count += 1
            
            companions_warning = min_companions > 0 and companions_count < min_companions
        
        week_data.append({
            'date': current_date.isoformat(),
            'is_active': is_active,
            'is_schedule_day': is_schedule_day,
            'reason': reason,
            'reason_type': reason_type,
            'total_confirmed': total_confirmed,
            'is_today': current_date == today,
            'has_override': override is not None,
            'has_note': note is not None and note.note.strip() != '',
            'companions_count': companions_count,
            'min_companions': min_companions,
            'companions_warning': companions_warning
        })
    
    return jsonify(week_data)


@bp.route("/api/walking-bus-schedule", methods=["GET"])
@require_auth
def get_schedule():
    current_app.logger.info("Starting get_schedule request")
    
    walking_bus_id = get_current_walking_bus_id()
    current_app.logger.debug(f"Current walking_bus_id: {walking_bus_id}")
    
    if not walking_bus_id:
        current_app.logger.error("No walking bus ID found in session")
        return jsonify({
            "error": "No walking bus selected",
            "redirect": True
        }), 401

    try:
        schedule = WalkingBusSchedule.query.filter_by(walking_bus_id=walking_bus_id).first()
        current_app.logger.debug(f"Found schedule: {schedule is not None}")
        
        if not schedule:
            current_app.logger.info(f"Creating new schedule for walking_bus_id: {walking_bus_id}")
            schedule = WalkingBusSchedule(
                walking_bus_id=walking_bus_id,
                monday_start=WalkingBusSchedule.DEFAULT_START,
                monday_end=WalkingBusSchedule.DEFAULT_END,
                tuesday_start=WalkingBusSchedule.DEFAULT_START,
                tuesday_end=WalkingBusSchedule.DEFAULT_END,
                wednesday_start=WalkingBusSchedule.DEFAULT_START,
                wednesday_end=WalkingBusSchedule.DEFAULT_END,
                thursday_start=WalkingBusSchedule.DEFAULT_START,
                thursday_end=WalkingBusSchedule.DEFAULT_END,
                friday_start=WalkingBusSchedule.DEFAULT_START,
                friday_end=WalkingBusSchedule.DEFAULT_END,
                saturday_start=WalkingBusSchedule.DEFAULT_START,
                saturday_end=WalkingBusSchedule.DEFAULT_END,
                sunday_start=WalkingBusSchedule.DEFAULT_START,
                sunday_end=WalkingBusSchedule.DEFAULT_END
            )
            db.session.add(schedule)
            db.session.commit()
            current_app.logger.info("New schedule created successfully")

        response_data = {
            "monday": {
                "active": schedule.monday,
                "start": schedule.monday_start.strftime("%H:%M") if schedule.monday_start else None,
                "end": schedule.monday_end.strftime("%H:%M") if schedule.monday_end else None
            },
            "tuesday": {
                "active": schedule.tuesday,
                "start": schedule.tuesday_start.strftime("%H:%M") if schedule.tuesday_start else None,
                "end": schedule.tuesday_end.strftime("%H:%M") if schedule.tuesday_end else None
            },
            "wednesday": {
                "active": schedule.wednesday,
                "start": schedule.wednesday_start.strftime("%H:%M") if schedule.wednesday_start else None,
                "end": schedule.wednesday_end.strftime("%H:%M") if schedule.wednesday_end else None
            },
            "thursday": {
                "active": schedule.thursday,
                "start": schedule.thursday_start.strftime("%H:%M") if schedule.thursday_start else None,
                "end": schedule.thursday_end.strftime("%H:%M") if schedule.thursday_end else None
            },
            "friday": {
                "active": schedule.friday,
                "start": schedule.friday_start.strftime("%H:%M") if schedule.friday_start else None,
                "end": schedule.friday_end.strftime("%H:%M") if schedule.friday_end else None
            },
            "saturday": {
                "active": schedule.saturday,
                "start": schedule.saturday_start.strftime("%H:%M") if schedule.saturday_start else None,
                "end": schedule.saturday_end.strftime("%H:%M") if schedule.saturday_end else None
            },
            "sunday": {
                "active": schedule.sunday,
                "start": schedule.sunday_start.strftime("%H:%M") if schedule.sunday_start else None,
                "end": schedule.sunday_end.strftime("%H:%M") if schedule.sunday_end else None
            }
        }
        current_app.logger.debug(f"Returning response data: {response_data}")
        return jsonify(response_data)
        
    except Exception as e:
        current_app.logger.error(f"Error in get_schedule: {str(e)}", exc_info=True)
        return jsonify({
            "error": "Internal server error",
            "details": str(e)
        }), 500


@bp.route("/api/walking-bus-schedule", methods=["PUT"])
@require_auth
def update_schedule():
    walking_bus_id = get_current_walking_bus_id()
    data = request.get_json()
    
    current_app.logger.info(f"[SCHEDULE] Starting schedule update for bus {walking_bus_id}")
    
    schedule = WalkingBusSchedule.query.filter_by(walking_bus_id=walking_bus_id).first()
    if not schedule:
        schedule = WalkingBusSchedule(walking_bus_id=walking_bus_id)
        db.session.add(schedule)
    
    for day in ['monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday']:
        day_data = data.get(day, {})
        setattr(schedule, day, day_data.get('active', False))
        
        start_time = day_data.get('start')
        end_time = day_data.get('end')
        
        # Time validation
        if start_time and end_time:
            start = datetime.strptime(start_time, "%H:%M").time()
            end = datetime.strptime(end_time, "%H:%M").time()
            
            if start >= end:
                return jsonify({
                    "error": f"Die Startzeit muss vor der Endzeit liegen ({day})"
                }), 400
                
            setattr(schedule, f"{day}_start", start)
            setattr(schedule, f"{day}_end", end)
    
    db.session.commit()
    current_app.logger.info(f"[SCHEDULE] Schedule update completed for bus {walking_bus_id}")
    
    # Notify scheduler service via Redis
    redis_client.publish('schedule_updates', json.dumps({
        'bus_id': walking_bus_id
    }))
    
    return jsonify({"success": True})


@bp.route("/api/calendar-status", methods=["POST"])
@require_auth
def update_calendar_status():
    walking_bus_id = get_current_walking_bus_id()
    data = request.get_json()
    participant_id = data['participant_id']
    
    # Get participant information with walking bus verification
    participant = Participant.query.filter_by(
        id=participant_id,
        walking_bus_id=walking_bus_id
    ).first_or_404()
    
    # Correct way to handle timezone with zoneinfo
    naive_date = datetime.strptime(data['date'], '%Y-%m-%d')
    aware_date = datetime.combine(naive_date.date(), datetime.min.time(), tzinfo=TIMEZONE)
    date = aware_date.date()
    
    status = data['status']
    
    calendar_entry = CalendarStatus.query.filter_by(
        participant_id=participant_id,
        date=date,
        walking_bus_id=walking_bus_id
    ).first()
    
    if calendar_entry:
        calendar_entry.status = status
        calendar_entry.is_manual_override = True
    else:
        calendar_entry = CalendarStatus(
            participant_id=participant_id,
            date=date,
            status=status,
            is_manual_override=True,
            walking_bus_id=walking_bus_id
        )
        db.session.add(calendar_entry)
    
    if date == get_current_date():
        participant.status_today = status
    
    db.session.commit()
    current_app.logger.info(f"Kalenderstatus für {participant.name} (ID: {participant_id}) am {date} auf {status} gesetzt")
    return jsonify({"success": True})



@bp.route("/api/calendar-status/<int:participant_id>", methods=["GET"])
@require_auth
def get_calendar_status(participant_id):
    walking_bus_id = get_current_walking_bus_id()
    
    entries = CalendarStatus.query.filter_by(
        participant_id=participant_id,
        walking_bus_id=walking_bus_id
    ).all()
    
    return jsonify([{
        'date': entry.date.isoformat(),
        'status': entry.status
    } for entry in entries])



def refresh_calendar_holidays():
    try:
        HolidayService().update_holiday_cache()
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Holiday refresh failed, using stored holidays")


@bp.route("/api/calendar-data/<int:participant_id>", methods=["GET"])
@require_auth
def get_calendar_data(participant_id):
    try:
        walking_bus_id = get_current_walking_bus_id()
        if not walking_bus_id:
            return jsonify({"error": "No walking bus selected", "redirect": True}), 401
        current_app.logger.info(f"Fetching calendar data for participant {participant_id}")
        
        # Verify participant belongs to current walking bus
        participant = Participant.query.filter_by(
            id=participant_id,
            walking_bus_id=walking_bus_id
        ).first_or_404()
        
        refresh_calendar_holidays()
        today = get_current_date()
        schedule = WalkingBusSchedule.query.filter_by(walking_bus_id=walking_bus_id).first()
        end_time = getattr(schedule, f"{WEEKDAY_MAPPING[today.weekday()]}_end", None)
        time_passed = end_time is not None and get_current_time().time() > end_time

        
        # Calculate dates for next 28 days starting from beginning of current week
        week_start = today - timedelta(days=today.weekday())
        dates_to_check = [week_start + timedelta(days=x) for x in range(28)]
        
        current_app.logger.info(f"Checking dates from {dates_to_check[0]} to {dates_to_check[-1]}")

        # Get existing calendar entries for the participant within walking bus
        calendar_entries = CalendarStatus.query.filter(
            CalendarStatus.participant_id == participant_id,
            CalendarStatus.walking_bus_id == walking_bus_id,
            CalendarStatus.date.in_(dates_to_check)
        ).all()
        
        current_app.logger.info(f"Found {len(calendar_entries)} existing calendar entries")
        
        calendar_data = []
        for date in dates_to_check:
            weekday = WEEKDAY_MAPPING[date.weekday()]
            default_status = getattr(participant, weekday, False)
            
            # Find existing calendar entry if any
            calendar_entry = next(
                (entry for entry in calendar_entries if entry.date == date),
                None
            )
            
            # Get walking bus status from central function
            is_active, reason, reason_type = check_walking_bus_day(date, include_reason=True)
            
            if date == today and is_active and time_passed:
                is_active = False
                reason = "Der Walking Bus hat heute bereits stattgefunden."
                reason_type = "TIME_PASSED"

            entry_data = {
                'date': date.isoformat(),
                'weekday': weekday,
                'is_schedule_day': is_active,
                'reason': reason,
                'reason_type': reason_type,
                'is_past': date < today,
                'status': calendar_entry.status if calendar_entry else default_status,
                'is_today': date == today
            }
            calendar_data.append(entry_data)
            current_app.logger.debug(f"Processed date {date}: {entry_data}")
        
        current_app.logger.info(f"Successfully compiled calendar data with {len(calendar_data)} entries")
        return jsonify(calendar_data)
        
    except Exception as e:
        current_app.logger.error(f"Error in get_calendar_data: {str(e)}")
        return jsonify({'error': str(e)}), 500





@bp.route("/api/update-future-entries", methods=["PUT"])
@require_auth
def update_future_entries():
    walking_bus_id = get_current_walking_bus_id()
    data = request.get_json()
    participant_id = data['participant_id']
    day = data['day']
    status = data['status']
    
    # Verify participant belongs to current walking bus
    participant = Participant.query.filter_by(
        id=participant_id,
        walking_bus_id=walking_bus_id
    ).first_or_404()
    
    today = get_current_date()
    
    day_mapping = {
        'monday': 0,
        'tuesday': 1,
        'wednesday': 2,
        'thursday': 3,
        'friday': 4,
        'saturday': 5,
        'sunday': 6
    }
    
    target_weekday = day_mapping[day]
    
    future_dates = []
    current_date = today
    for _ in range(90):
        if current_date.weekday() == target_weekday:
            future_dates.append(current_date)
        current_date += timedelta(days=1)
    
    for date in future_dates:
        calendar_entry = CalendarStatus.query.filter_by(
            participant_id=participant_id,
            walking_bus_id=walking_bus_id,
            date=date
        ).first()
        
        if not calendar_entry or not calendar_entry.is_manual_override:
            if calendar_entry:
                calendar_entry.status = status
            else:
                new_entry = CalendarStatus(
                    participant_id=participant_id,
                    walking_bus_id=walking_bus_id,
                    date=date,
                    status=status,
                    is_manual_override=False
                )
                db.session.add(new_entry)
    
    db.session.commit()
    return jsonify({"success": True})


@bp.route('/api/trigger-update', methods=['POST'])
@require_auth
def trigger_update():
    walking_bus_id = get_current_walking_bus_id()
    data = request.get_json()
    
    # Convert string date to datetime object
    if data and 'date' in data:
        update_date = datetime.strptime(data['date'], '%Y-%m-%d').date()
    else:
        update_date = get_current_date()

    # Get walking bus status with reason
    is_active, reason, reason_type = check_walking_bus_day(
        update_date,
        include_reason=True,
        walking_bus_id=walking_bus_id
    )
    
    current_status = get_current_status(walking_bus_id, update_date)
    
    status_data = {
        "type": "status_change",
        "date": update_date.isoformat(),
        "stations": current_status['stations'],
        "isWalkingBusDay": is_active,
        "reason": reason,
        "reason_type": reason_type
    }
    
    current_app.logger.info(f"[TRIGGER] Publishing status update for date: {update_date}")
    current_app.logger.debug(f"[TRIGGER] Status data: {status_data}")
    
    redis_client.publish('status_updates', json.dumps(status_data))
    current_app.logger.info("[TRIGGER] Status update published to Redis")
    
    return jsonify({"success": True})


def get_current_status(walking_bus_id, target_date):
    stations = Station.query.filter_by(walking_bus_id=walking_bus_id).all()
    
    stations_data = []
    for station in stations:
        participants_data = []
        for p in station.participants:
            calendar_entry = CalendarStatus.query.filter_by(
                participant_id=p.id,
                date=target_date,
                walking_bus_id=walking_bus_id
            ).first()
            
            status = calendar_entry.status if calendar_entry else getattr(
                p, 
                WEEKDAY_MAPPING[target_date.weekday()], 
                True
            )
            
            participants_data.append({
                "id": p.id,
                "status": status,
                "date": target_date.isoformat()
            })
        
        stations_data.append({
            "id": station.id,
            "participants": participants_data
        })

    return {
        "date": target_date.isoformat(),
        "stations": stations_data
    }


@bp.route('/stream')
def stream():
    def event_stream():
        walking_bus_id = get_current_walking_bus_id()
        pubsub = redis_client.pubsub(ignore_subscribe_messages=True)
        pubsub.subscribe('status_updates')
        pubsub.subscribe(f'walking_bus_{walking_bus_id}_attendance')
        last_time = None
        
        while True:
            try:
                # Time updates (check current minute)
                current_time = get_current_time().strftime("%H:%M")
                if current_time != last_time:
                    yield f"data: {json.dumps({'type': 'time_update', 'time': current_time})}\n\n"
                    last_time = current_time

                # Get Redis messages - this is blocking until message arrives
                message = pubsub.get_message(timeout=60.0)  # Block until message or next minute
                if message and message['type'] == 'message':
                    channel = message['channel'].decode()
                    if channel == 'status_updates':
                        yield f"data: {message['data'].decode()}\n\n"
                    elif channel == f'walking_bus_{walking_bus_id}_attendance':
                        # Transform attendance message to SSE format
                        attendance_data = json.loads(message['data'].decode())
                        sse_message = {
                            'type': 'attendance_update',
                            'participant_id': attendance_data['participant_id'],
                            'attendance': attendance_data['attendance'],
                            'date': attendance_data['date']
                        }
                        yield f"data: {json.dumps(sse_message)}\n\n"

            except Exception as e:
                current_app.logger.error(f"[STREAM] Error: {e}")
                yield "event: error\ndata: Connection error\n\n"
                break

        pubsub.unsubscribe()
        pubsub.close()

    return Response(
        stream_with_context(event_stream()),
        mimetype='text/event-stream',
        headers={
            'Cache-Control': 'no-cache',
            'Connection': 'keep-alive'
        }
    )


@bp.route('/ALT_stream')
def ALT_stream():
    def event_stream():
        retry_count = 0
        max_retries = 3
        retry_delay = 2

        while retry_count < max_retries:
            walking_bus_id = get_current_walking_bus_id()
            if walking_bus_id:
                try:
                    last_data = None
                    while True:
                        with db.session.begin():
                            current_time = get_current_time()
                            current_date = get_current_date()
                            
                            # Get schedule for time check
                            schedule = WalkingBusSchedule.query.filter_by(walking_bus_id=walking_bus_id).first()
                            weekday = WEEKDAY_MAPPING[current_date.weekday()]
                            schedule_data = None

                            if schedule:
                                start_time = getattr(schedule, f"{weekday}_start", None)
                                end_time = getattr(schedule, f"{weekday}_end", None)
                                
                                schedule_data = {
                                    "active": getattr(schedule, weekday, False),
                                    "start": start_time.strftime("%H:%M") if start_time else None,
                                    "end": end_time.strftime("%H:%M") if end_time else None
                                }

                            # Get stations data
                            stations = Station.query.filter_by(
                                walking_bus_id=walking_bus_id
                            ).order_by(Station.position).all()
                            
                            # Get week overview data
                            week_data = []
                            today = get_current_date()
                            
                            # Pre-fetch all participants and calendar entries
                            participants = Participant.query.filter(
                                Participant.walking_bus_id == walking_bus_id,
                                Participant.station_id.isnot(None)
                            ).all()
                            
                            calendar_entries = CalendarStatus.query.filter(
                                CalendarStatus.walking_bus_id == walking_bus_id,
                                CalendarStatus.date >= today,
                                CalendarStatus.date <= today + timedelta(days=5)
                            ).all()
                            
                            # Create lookup dictionary
                            calendar_lookup = {}
                            for entry in calendar_entries:
                                if entry.date not in calendar_lookup:
                                    calendar_lookup[entry.date] = {}
                                calendar_lookup[entry.date][entry.participant_id] = entry.status

                            # Process each day
                            for i in range(6):
                                check_date = today + timedelta(days=i)
                                is_active, reason, reason_type = check_walking_bus_day(
                                    check_date,
                                    include_reason=True,
                                    walking_bus_id=walking_bus_id
                                )
                                
                                # Check for TIME_PASSED specifically for today
                                if check_date == today and is_active and schedule:
                                    weekday = WEEKDAY_MAPPING[today.weekday()]
                                    end_time = getattr(schedule, f"{weekday}_end", None)
                                    if end_time:
                                        current_time_obj = current_time.time()
                                        if current_time_obj > end_time:
                                            is_active = False
                                            reason = "Der Walking Bus hat heute bereits stattgefunden."
                                            reason_type = "TIME_PASSED"
                                
                                # Calculate confirmed participants
                                total_confirmed = 0
                                if is_active and reason_type != 'TIME_PASSED':
                                    weekday = WEEKDAY_MAPPING[check_date.weekday()]
                                    for participant in participants:
                                        if check_date in calendar_lookup and participant.id in calendar_lookup[check_date]:
                                            if calendar_lookup[check_date][participant.id]:
                                                total_confirmed += 1
                                        elif getattr(participant, weekday, True):
                                            total_confirmed += 1
                                
                                week_data.append({
                                    'date': check_date.isoformat(),
                                    'total_confirmed': total_confirmed,
                                    'is_active': is_active,
                                    'reason': reason,
                                    'reason_type': reason_type
                                })

                            # Combine all data
                            current_data = {
                                "time": current_time.strftime("%H:%M"),
                                "date": current_date.isoformat(),
                                "stations": [
                                    {
                                        "id": station.id,
                                        "name": station.name,
                                        "arrival_time": station.arrival_time.strftime("%H:%M") if station.arrival_time else None,
                                        "participants": [
                                            {
                                                "id": p.id,
                                                "name": p.name,
                                                "status_today": p.status_today
                                            } for p in station.participants
                                        ]
                                    } for station in stations
                                ],
                                "week_overview": week_data,
                                "dailyStatus": {
                                    "schedule": schedule_data,
                                    "isWalkingBusDay": is_active
                                }
                            }
                            
                            current_data_str = json.dumps(current_data)
                            
                            if current_data_str != last_data:
                                yield f"data: {current_data_str}\n\n"
                                last_data = current_data_str
                            else:
                                yield f"event: check\ndata: No changes detected at {datetime.now().strftime('%H:%M:%S')}\n\n"
                        
                        time.sleep(5)
                        
                except Exception as e:
                    print(f"Stream error: {e}")
                    db.session.remove()
                    yield f"event: error\ndata: Connection error occurred\n\n"
            else:
                retry_count += 1
                time.sleep(retry_delay)
                yield f"event: retry\ndata: Waiting for authentication...\n\n"
                continue
        
        # After max retries without successful authentication
        yield f"event: unauthorized\ndata: Authentication failed\n\n"

    return Response(
        stream_with_context(event_stream()),
        mimetype='text/event-stream',
        headers={
            'Cache-Control': 'no-cache, no-transform',
            'Connection': 'keep-alive',
            'X-Accel-Buffering': 'no',
            'Access-Control-Allow-Origin': '*'
        }
    )


# Progressive Web App (PWA) Funktionalität
@bp.route('/static/service-worker.js')
def service_worker():
    return send_from_directory('static', 'service-worker.js')


def get_base_manifest():
    manifest_path = os.path.join(current_app.static_folder, 'manifest.json')
    with open(manifest_path, 'r') as f:
        return json.load(f)

# We need this since we use start_url in manifest.json 
# to get rid of adress bar showing
@bp.route('/.well-known/<path:filename>')
def well_known(filename):
    return send_from_directory('.well-known', filename, mimetype='application/json')


@bp.route('/manifest')
def manifest():
    browser_token = request.args.get('token')
    manifest_data = get_base_manifest()

    manifest_data["start_url"] = f"/pwa-login/{browser_token}"

    return Response(
        json.dumps(manifest_data),
        mimetype='application/manifest+json'
    )


@bp.route("/api/pwa-setup", methods=["POST"])
@require_auth
def setup_pwa_token():
    cleanup_expired_tokens()
    cleanup_expired_auth_tokens()
    data = request.get_json()
    browser_token = data.get('browser_token')

    current_app.logger.info(f"[PWA-SETUP] Processing setup request for browser token: {browser_token}")
    
    # Check if token already exists
    existing_token = TempToken.query.get(browser_token)
    if existing_token:
        # Update expiry if token exists
        old_expiry = existing_token.expiry
        existing_token.expiry = datetime.now() + timedelta(minutes=5)
        db.session.commit()
        current_app.logger.info(
            f"[PWA-SETUP] Extended existing token expiry: {browser_token}\n"
            f"[PWA-SETUP] Old expiry: {old_expiry}\n"
            f"[PWA-SETUP] New expiry: {existing_token.expiry}"
        )
        return jsonify({"success": True})
    
    # Get token and decode payload
    token = request.cookies.get('auth_token')
    auth_token = AuthToken.query.get(token)
    payload = jwt.decode(token, current_app.config['SECRET_KEY'], algorithms=["HS256"])
    
    # Create new token only if it doesn't exist
    new_token = TempToken(
        id=browser_token,
        expiry=datetime.now() + timedelta(minutes=5),
        walking_bus_id=auth_token.walking_bus_id,
        walking_bus_name=auth_token.walking_bus.name,
        bus_password_hash=payload['bus_password_hash'],
        created_by=auth_token.walking_bus_id,
        is_pwa_token=True,
        token_identifier=auth_token.token_identifier
    )
    
    db.session.add(new_token)
    db.session.commit()

    current_app.logger.info(
        f"[PWA-SETUP] Created new PWA token:\n"
        f"[PWA-SETUP] Browser Token: {browser_token}\n"
        f"[PWA-SETUP] Walking Bus: {new_token.walking_bus_name} (ID: {new_token.walking_bus_id})\n"
        f"[PWA-SETUP] Expiry: {new_token.expiry}\n"
        f"[PWA-SETUP] Token Identifier: {new_token.token_identifier}"
    )
    
    return jsonify({"success": True})


# No require_auth !! #
@bp.route("/pwa-login/<token>")
def pwa_login_route(token):
    cleanup_expired_tokens()
    cleanup_expired_auth_tokens()
    if request.headers.get('Accept') == 'application/json':
        temp_token = TempToken.query.get(token)
        
        # Validate PWA token
        if not temp_token or not temp_token.is_pwa_token:
            return jsonify({
                "success": False,
                "error": "Ungültiger PWA Login Token"
            }), 401
            
        if datetime.now() > temp_token.expiry:
            db.session.delete(temp_token)
            db.session.commit()
            return jsonify({
                "success": False,
                "error": "Der PWA Login Token ist abgelaufen"
            }), 401

        # Get existing auth token
        old_token = AuthToken.query.filter_by(
            token_identifier=temp_token.token_identifier,
            is_active=True
        ).first()
        
        if old_token:
            # Create new token with PWA installation info
            client_info = (
                f"PWA Installation | "
                f"Previous Token: {old_token.token_identifier[:8]}... | "
                f"User-Agent: {request.headers.get('User-Agent', 'Unknown')}"
            )

            auth_result = create_auth_token(
                temp_token.walking_bus_id,
                temp_token.walking_bus_name,
                temp_token.bus_password_hash,
                client_info=client_info,
                token_identifier=temp_token.token_identifier
            )
            
            # Set up token renewal relationships
            new_token_record = AuthToken.query.get(auth_result['token'])
            old_token.renewed_to = auth_result['token']
            new_token_record.renewed_from = old_token.id
            new_token_record.is_pwa_installed = True
            
            # Invalidate old token and clean up
            old_token.invalidate("Renewed for PWA installation")
            db.session.delete(temp_token)
            db.session.commit()

            # Set up session
            session['walking_bus_id'] = temp_token.walking_bus_id
            session['walking_bus_name'] = temp_token.walking_bus_name
            session['bus_password_hash'] = temp_token.bus_password_hash
            session.permanent = True

            response = jsonify({
                'success': True,
                'auth_token': auth_result['token'],
                'redirect_url': url_for('main.index')
            })

            # Set cookie using standardized settings
            response.set_cookie(**auth_result['cookie_settings'])

            return response

    # Initial page load
    return render_template('pwa-login.html')


@bp.route('/api/check-auth-cookie', methods=['GET'])
def check_auth():
    token = request.cookies.get('auth_token')
    if not token:
        return jsonify({"authenticated": False})
    
    try:
        # Nur Validierung, kein neuer Token
        payload = jwt.decode(token, SECRET_KEY, algorithms=["HS256"])
        token_record = AuthToken.query.get(token)
        
        if not token_record or not token_record.is_active:
            return jsonify({"authenticated": False})
        
        return jsonify({
            "authenticated": True,
            "auth_token": token,  # Bestehender Token
            "redirect_url": "/"
        })
        
    except jwt.InvalidTokenError:
        return jsonify({"authenticated": False})


@bp.route('/api/check-auth-localstorage', methods=['POST'])
def validate_token():
    token = request.json.get('token')
    if not token:
        return jsonify({"success": False})
    
    try:
        # Nur Validierung durchführen
        payload = jwt.decode(token, SECRET_KEY, algorithms=["HS256"])
        token_record = AuthToken.query.get(token)
        
        if not token_record or not token_record.is_active:
            return jsonify({"success": False})
        
        response = jsonify({
            "success": True,
            "auth_token": token,  # Bestehender Token
            "redirect_url": "/"
        })
        
        # Cookie wiederherstellen
        response.set_cookie(
            'auth_token', 
            token,
            httponly=True,
            secure=True,
            samesite='Strict'
        )
        return response
        
    except jwt.InvalidTokenError:
        return jsonify({"success": False})

# @bp.route('/static/manifest.json')
# def manifest():
#     return send_from_directory('static', 'manifest.json')


# @bp.route('/api/manifest')
# @require_auth
# def auth_manifest():
#     token = request.headers.get('Authorization', '').replace('Bearer ', '')
#     if not token and 'auth_token' in session:
#         token = session['auth_token']
    
#     auth_token = AuthToken.query.filter_by(id=token).first()
    
#     # Load base manifest
#     manifest_path = os.path.join(current_app.static_folder, 'manifest.json')
#     with open(manifest_path, 'r') as f:
#         manifest_data = json.load(f)
    
#     if not auth_token.is_pwa_installed:
#         current_app.logger.info(f"[MANIFEST] Generating manifest for non-installed PWA. Token identifier: {auth_token.token_identifier}")
        
#         existing_token = TempToken.query.filter_by(
#             token_identifier=auth_token.token_identifier,
#             is_pwa_token=True
#         ).first()
        
#         if existing_token:
#             current_app.logger.info(f"[MANIFEST] Found existing PWA token: {existing_token.id}")
#             existing_token.expiry = datetime.now() + timedelta(minutes=5)
#             db.session.commit()
#             token = existing_token.id
#         else:
#             current_app.logger.info("[MANIFEST] No existing token found, generating new one")
#             token = generate_pwa_temp_token(auth_token)
            
#         start_url = url_for('main.temp_login_route', token=token, _external=True)
#         manifest_data["start_url"] = start_url
        
#         for icon in manifest_data["icons"]:
#             icon["src"] = url_for('static',
#                                 filename=icon["src"].replace('/static/', ''),
#                                 _external=True)
                                
#         # Write modified manifest back to file
#         with open(manifest_path, 'w') as f:
#             json.dump(manifest_data, f, indent=2)
            
#         current_app.logger.info(f"[MANIFEST] Updated manifest file with new start_url: {start_url}")
    
#     return jsonify({"success": True})



def check_walking_bus_day_base(date, include_reason=False, walking_bus_id=None):
    """
    Helper function to determine base Walking Bus status (without overrides)
    """
    if walking_bus_id is None:
        walking_bus_id = get_current_walking_bus_id()

    # Check for school holidays
    holiday = SchoolHoliday.query\
        .filter(SchoolHoliday.start_date <= date)\
        .filter(SchoolHoliday.end_date >= date)\
        .first()

    if holiday:
        short_reason = holiday.name
        full_reason = f"Es sind {holiday.name}."
        return (False, {"short_reason": short_reason, "full_reason": full_reason}, "HOLIDAY") if include_reason else False

    # Get base schedule for specific walking bus
    schedule = WalkingBusSchedule.query.filter_by(walking_bus_id=walking_bus_id).first()
    if not schedule:
        return (False, "Achtung: Keine Planung angelegt!", "NO_SCHEDULE") if include_reason else False
    
    # Check weekday schedule
    weekday = date.weekday()
    weekday_names = ['Montags', 'Dienstags', 'Mittwochs', 'Donnerstags', 'Freitags', 'Samstags', 'Sonntags']
    if not getattr(schedule, WEEKDAY_MAPPING[weekday], False):
        if weekday < 5:
            return (False, f"{weekday_names[weekday]} findet kein Walking Bus statt.", "INACTIVE_WEEKDAY") if include_reason else False
        else:
            return (False, "Am Wochenende findet kein Walking Bus statt.", "WEEKEND") if include_reason else False
  
    # Base case: Walking Bus is active
    return (True, "Active", "ACTIVE") if include_reason else True


def check_walking_bus_day(date, include_reason=False, walking_bus_id=None):
    """
    Central function to determine if Walking Bus operates on a given date
    Args:
        date: The date to check
        include_reason: If True, returns tuple (is_active, reason, reason_type), otherwise just boolean
        walking_bus_id: ID of the walking bus to check. If None, gets current from session.
    Returns:
        bool or (bool, str, str) depending on include_reason parameter
    """
    if walking_bus_id is None:
        walking_bus_id = get_current_walking_bus_id()

    # Check for manual override first
    override = WalkingBusOverride.query.filter_by(
        date=date,
        walking_bus_id=walking_bus_id
    ).first()
    if override:
        return (override.is_active, 
                override.reason,
                "MANUAL_OVERRIDE") if include_reason else override.is_active

    return check_walking_bus_day_base(date, include_reason, walking_bus_id)


def update_holiday_cache():
    service = HolidayService()
    service.update_holiday_cache()


@bp.route('/api/calendar/schedule-overview')
@require_auth
def get_schedule_overview():
    """Lädt Kalenderdaten für die nächsten 4 Wochen ab heute"""
    walking_bus_id = get_current_walking_bus_id()
    
    today = get_current_date()
    
    # Berechne Wochenstart (Montag) der aktuellen Woche
    days_since_monday = today.weekday()
    week_start = today - timedelta(days=days_since_monday)
    
    # Ende der 4. Woche (Sonntag)
    week_end = week_start + timedelta(days=27)  # 4 Wochen = 28 Tage, -1 für Ende
    
    calendar_data = []
    current_date = week_start
    
    while current_date <= week_end:
        is_active, reason, reason_type = check_walking_bus_day(
            current_date, 
            include_reason=True,
            walking_bus_id=walking_bus_id
        )
        daily_note = DailyNote.query.filter_by(
            date=current_date,
            walking_bus_id=walking_bus_id
        ).first()
        
        # Map reason types to display text - keeping the original mapping
        display_reason = {
            "NO_SCHEDULE": "Keine Planung",
            "INACTIVE_WEEKDAY": "Kein Bus",
            "WEEKEND": "Wochenende",
            "HOLIDAY": reason,
            "VACATION_BREAK": reason,
            "WEATHER": reason,
            "CUSTOM_NOTE": reason,
            "NORMAL": None
        }.get(reason_type, reason)
        
        calendar_data.append({
            'date': current_date.isoformat(),
            'isActive': is_active,
            'reason': display_reason,
            'reasonType': reason_type,
            'hasNote': daily_note is not None,
            'noteText': daily_note.note if daily_note else None,
            'isToday': current_date == today,
            'isPast': current_date < today
        })
        
        current_date += timedelta(days=1)
    
    return jsonify(calendar_data)

@bp.route('/api/calendar/months/<int:year>/<int:month>/<int:count>')
@require_auth
def get_calendar_months(year, month, count):
    walking_bus_id = get_current_walking_bus_id()
    
    # Calculate start and end date for exactly one month
    start_date = datetime(year, month + 1, 1).date()
    
    if month == 11:  # December
        end_date = datetime(year + 1, 1, 1).date() - timedelta(days=1)
    else:
        end_date = datetime(year, month + 2, 1).date() - timedelta(days=1)
    
    calendar_data = []
    current_date = start_date
    
    while current_date <= end_date:
        is_active, reason, reason_type = check_walking_bus_day(
            current_date, 
            include_reason=True,
            walking_bus_id=walking_bus_id
        )
        daily_note = DailyNote.query.filter_by(
            date=current_date,
            walking_bus_id=walking_bus_id
        ).first()
        
        # For overrides, get original reason
        original_reason = None
        if reason_type == "MANUAL_OVERRIDE":
            _, orig_reason, orig_type = check_walking_bus_day_base(
                current_date,
                include_reason=True,
                walking_bus_id=walking_bus_id
            )
            # Map original reason to display text
            original_reason = {
                "NO_SCHEDULE": "Keine Planung",
                "INACTIVE_WEEKDAY": "Kein Bus",
                "WEEKEND": "Wochenende",
                "HOLIDAY": orig_reason["short_reason"] if orig_type == "HOLIDAY" else orig_reason,
                "ACTIVE": ""
            }.get(orig_type, orig_reason)
        
        # Map reason types to display text - keeping the original mapping
        display_reason = {
            "NO_SCHEDULE": "Keine Planung",
            "INACTIVE_WEEKDAY": "Kein Bus",
            "WEEKEND": "Wochenende",
            "HOLIDAY": reason["short_reason"] if reason_type == "HOLIDAY" else reason,
            "MANUAL_OVERRIDE": reason,
            "ACTIVE": ""
        }.get(reason_type, "")
        
        calendar_data.append({
            'date': current_date.isoformat(),
            'is_active': is_active,
            'reason': display_reason,
            'reason_type': reason_type,
            'original_reason': original_reason,
            'note': daily_note.note if daily_note else None
        })
        current_date += timedelta(days=1)
    
    return jsonify(calendar_data)


@bp.route("/api/walking-bus-override", methods=["POST"])
@require_auth
def toggle_walking_bus_override():
    walking_bus_id = get_current_walking_bus_id()
    data = request.get_json()
    date = datetime.strptime(data['date'], '%Y-%m-%d').date()
    reason = data.get('reason')
    
    # Get original state with walking bus context (without overrides)
    original_state, original_reason, original_type = check_walking_bus_day_base(
        date, 
        include_reason=True,
        walking_bus_id=walking_bus_id
    )
    
    # Check for existing override within walking bus context
    override = WalkingBusOverride.query.filter_by(
        date=date,
        walking_bus_id=walking_bus_id
    ).first()
    
    if override:
        # Removing override - restore original state
        db.session.delete(override)
        new_state = original_state
        display_reason = original_reason
        reason_type = original_type
    else:
        # Creating new override
        if not reason:
            return jsonify({"error": "Begründung angeben"}), 400
            
        override = WalkingBusOverride(
            date=date,
            is_active=not original_state,
            reason=reason,
            walking_bus_id=walking_bus_id
        )
        db.session.add(override)
        new_state = not original_state
        display_reason = reason
        reason_type = "MANUAL_OVERRIDE"
    
    db.session.commit()
    
    return jsonify({
        "is_active": new_state,
        "reason": display_reason,
        "original_reason": original_reason,
        "reason_type": reason_type
    })


@bp.route("/api/daily-note", methods=["POST"])
@require_auth
def update_daily_note():
    walking_bus_id = get_current_walking_bus_id()
    data = request.get_json()
    date = datetime.strptime(data['date'], '%Y-%m-%d').date()
    note = data.get('note', '').strip()
    
    daily_note = DailyNote.query.filter_by(
        date=date,
        walking_bus_id=walking_bus_id
    ).first()
    
    if note:
        if daily_note:
            daily_note.note = note
        else:
            daily_note = DailyNote(
                date=date, 
                note=note,
                walking_bus_id=walking_bus_id
            )
            db.session.add(daily_note)
    else:
        if daily_note:
            db.session.delete(daily_note)
    
    db.session.commit()
    
    return jsonify({
        "date": date.isoformat(),
        "note": note if note else None
    })


def get_current_walking_bus_id():
    current_app.logger.debug("Getting current walking bus ID")
    
    # For single bus mode
    if not environ.get('WALKING_BUSES'):
        current_app.logger.debug("Single bus mode detected")
        default_bus = WalkingBus.query.filter_by(name='Default Bus').first()
        if default_bus:
            current_app.logger.debug(f"Using default bus with ID: {default_bus.id}")
            return default_bus.id
        current_app.logger.error("No default bus found")
        return None
    
    # For multi bus mode
    bus_id = session.get("walking_bus_id")
    current_app.logger.debug(f"Multi bus mode - Found bus ID in session: {bus_id}")
    return bus_id


@bp.route("/login", methods=["GET", "POST"])
def login():
    ip = request.remote_addr
    is_multi_bus = init_walking_buses()
    configured_bus_ids = current_app.config.get('CONFIGURED_BUS_IDS', [])
    buses = WalkingBus.query.filter(
        WalkingBus.id.in_(configured_bus_ids)
    ).order_by(WalkingBus.id).all() if is_multi_bus else None

    common_data = {
        'git_revision': get_git_revision(),
        'is_multi_bus': is_multi_bus,
        'buses': [{'id': bus.id, 'name': bus.name} for bus in (buses or [])],
        'selected_bus_id': None
    }

    if request.method == 'GET':
        return render_template('login.html',
                     hide_menu=True,
                     **common_data)

    # Handle POST requests
    if not is_ip_allowed():
        remaining_minutes = get_remaining_lockout_time(ip)
        if remaining_minutes > 0:
            return jsonify({
                'success': False,
                'error': f"Zu viele Versuche. Bitte warten Sie {remaining_minutes} Minuten.",
                **common_data
            }), 401

    password = request.form.get('password')
    selected_bus_id = request.form.get('walking_bus')
    common_data['selected_bus_id'] = selected_bus_id

    if is_multi_bus and not selected_bus_id:
        return jsonify({
            'success': False,
            'error': "Bitte Walking Bus und Passwort eingeben",
            **common_data
        }), 400

    bus = (WalkingBus.query.get(selected_bus_id) if is_multi_bus
           else WalkingBus.query.filter(WalkingBus.id.in_(configured_bus_ids)).first())

    if bus and bus.password == password:
        # Success case - create token and session
        user_agent = request.headers.get('User-Agent')
        password_hash = get_consistent_hash(bus.password)
        auth_result = create_auth_token(
            bus.id,
            bus.name,
            password_hash,
            client_info=user_agent
        )
           
        session['walking_bus_id'] = bus.id
        session['walking_bus_name'] = bus.name
        session['bus_password_hash'] = password_hash
        session.permanent = True

        response = jsonify({
            'success': True,
            'auth_token': auth_result['token'],
            'redirect_url': url_for('main.index')
        })

        # Set cookie using settings from auth_result
        response.set_cookie(**auth_result['cookie_settings'])
        
        return response

    # Handle failed login
    record_attempt()
    remaining_attempts = MAX_ATTEMPTS - len(login_attempts[ip])
    lockout_minutes = LOCKOUT_TIME.total_seconds() / 60
   
    return jsonify({
        'success': False,
        'error': f"Ungültiges Passwort. Noch {remaining_attempts} Versuche innerhalb von {int(lockout_minutes)} Minuten übrig.",
        **common_data
    }), 401


@bp.route("/logout")
def logout():
    # Get token from cookie
    token = request.cookies.get('auth_token')
    if token:
        token_record = AuthToken.query.get(token)
        if token_record:
            token_record.invalidate("User logout")
            db.session.commit()
    
    # Clear session
    session.clear()
    
    response = jsonify({
        "message": "Logged out successfully",
        "clear_cache": True,
        "unregister_worker": True  # Signal for frontend to unregister SW
    })
    
    # Clear all site data - this handles cookies, cache and storage in one go
    response.headers['Clear-Site-Data'] = '"cookies", "cache", "storage"'
    
    # Set additional cache prevention headers
    response.headers.update({
        'Cache-Control': 'no-cache, no-store, must-revalidate, private',
        'Pragma': 'no-cache',
        'Expires': '-1'
    })
    
    return response


# ========================================
# COMPANION API ROUTES
# ========================================

@bp.route("/api/companions")
@require_auth
def get_companions():
    """Get all companions for the current walking bus"""
    walking_bus_id = get_current_walking_bus_id()
    companions = Companion.query.filter_by(walking_bus_id=walking_bus_id)\
                               .order_by(Companion.position).all()
    
    return jsonify([{
        'id': c.id,
        'name': c.name,
        'position': c.position,
        'monday': c.monday,
        'tuesday': c.tuesday,
        'wednesday': c.wednesday,
        'thursday': c.thursday,
        'friday': c.friday,
        'saturday': c.saturday,
        'sunday': c.sunday,
        'is_substitute': c.is_substitute
    } for c in companions])


@bp.route("/api/companions", methods=["POST"])
@require_auth
def create_companion():
    """Create a new companion"""
    walking_bus_id = get_current_walking_bus_id()
    data = request.get_json()
    
    # Get the next position for this walking bus
    max_position = db.session.query(db.func.max(Companion.position))\
                             .filter_by(walking_bus_id=walking_bus_id).scalar() or 0
    next_position = max_position + 1
    
    companion = Companion(
        walking_bus_id=walking_bus_id,
        name=data.get('name', 'Neuer Begleiter'),
        position=data.get('position', next_position),
        monday=data.get('monday', False),
        tuesday=data.get('tuesday', False),
        wednesday=data.get('wednesday', False),
        thursday=data.get('thursday', False),
        friday=data.get('friday', False),
        saturday=data.get('saturday', False),
        sunday=data.get('sunday', False),
        is_substitute=data.get('is_substitute', False)
    )
    
    db.session.add(companion)
    db.session.commit()
    
    return jsonify({
        'id': companion.id,
        'name': companion.name,
        'position': companion.position,
        'monday': companion.monday,
        'tuesday': companion.tuesday,
        'wednesday': companion.wednesday,
        'thursday': companion.thursday,
        'friday': companion.friday,
        'saturday': companion.saturday,
        'sunday': companion.sunday,
        'is_substitute': companion.is_substitute
    })


@bp.route("/api/companions/<int:companion_id>", methods=["PUT"])
@require_auth
def update_companion(companion_id):
    """Update a companion"""
    walking_bus_id = get_current_walking_bus_id()
    companion = Companion.query.filter_by(id=companion_id, walking_bus_id=walking_bus_id).first()
    
    if not companion:
        return jsonify({"error": "Begleiter nicht gefunden"}), 404
    
    data = request.get_json()
    
    companion.name = data.get('name', companion.name)
    companion.monday = data.get('monday', companion.monday)
    companion.tuesday = data.get('tuesday', companion.tuesday)
    companion.wednesday = data.get('wednesday', companion.wednesday)
    companion.thursday = data.get('thursday', companion.thursday)
    companion.friday = data.get('friday', companion.friday)
    companion.saturday = data.get('saturday', companion.saturday)
    companion.sunday = data.get('sunday', companion.sunday)
    companion.is_substitute = data.get('is_substitute', companion.is_substitute)
    
    db.session.commit()
    
    return jsonify({
        'id': companion.id,
        'name': companion.name,
        'position': companion.position,
        'monday': companion.monday,
        'tuesday': companion.tuesday,
        'wednesday': companion.wednesday,
        'thursday': companion.thursday,
        'friday': companion.friday,
        'saturday': companion.saturday,
        'sunday': companion.sunday,
        'is_substitute': companion.is_substitute
    })


@bp.route("/api/companions/<int:companion_id>", methods=["DELETE"])
@require_auth
def delete_companion(companion_id):
    """Delete a companion"""
    walking_bus_id = get_current_walking_bus_id()
    companion = Companion.query.filter_by(id=companion_id, walking_bus_id=walking_bus_id).first()
    
    if not companion:
        return jsonify({"error": "Begleiter nicht gefunden"}), 404
    
    # Delete associated schedules
    CompanionSchedule.query.filter_by(companion_id=companion_id).delete()
    
    db.session.delete(companion)
    db.session.commit()
    
    return jsonify({"success": True})


@bp.route("/api/companions/schedule/<int:year>/<int:month>")
@require_auth
def get_companion_schedule(year, month):
    """Get companion schedule for specified month"""
    from datetime import date, timedelta
    
    walking_bus_id = get_current_walking_bus_id()
    
    # Calculate start and end date for the entire month
    start_date = date(year, month, 1)  # month is 1-indexed from frontend
    
    # Calculate end date (end of month)
    if month == 12:
        end_date = date(year + 1, 1, 1)
    else:
        end_date = date(year, month + 1, 1)
    
    # Get schedule and walking bus schedule
    schedule = WalkingBusSchedule.query.filter_by(walking_bus_id=walking_bus_id).first()
    if not schedule:
        return jsonify({"error": "Keine Walking Bus Planung gefunden"}), 404
    
    companions = Companion.query.filter_by(walking_bus_id=walking_bus_id).all()
    
    # Generate schedule data for the entire month
    schedule_data = []
    current_date = start_date
    
    while current_date < end_date:
        # Check if walking bus is active on this day
        is_active = check_walking_bus_day(current_date, walking_bus_id=walking_bus_id)
        
        if is_active:
            weekday = current_date.weekday()
            weekday_attr = WEEKDAY_MAPPING[weekday]
            
            # Get companions scheduled for this weekday
            scheduled_companions = []
            for companion in companions:
                # Check if companion is normally scheduled for this day
                # Springer are not automatically scheduled - only manually
                is_normally_scheduled = getattr(companion, weekday_attr, False) and not companion.is_substitute
                
                # Check for manual overrides
                schedule_entry = CompanionSchedule.query.filter_by(
                    companion_id=companion.id,
                    date=current_date
                ).first()
                
                is_scheduled = is_normally_scheduled
                is_manual = False
                
                if schedule_entry:
                    is_scheduled = schedule_entry.is_scheduled
                    is_manual = schedule_entry.is_manual_override
                
                if is_scheduled:
                    scheduled_companions.append({
                        'id': companion.id,
                        'name': companion.name,
                        'is_substitute': companion.is_substitute,
                        'is_manual': is_manual
                    })
            
            schedule_data.append({
                'date': current_date.isoformat(),
                'weekday': current_date.strftime('%A'),
                'companions': scheduled_companions
            })
        
        current_date += timedelta(days=1)
    
    return jsonify(schedule_data)


@bp.route("/api/companions/schedule/overview")
@require_auth
def get_companion_schedule_overview():
    """Get companion schedule for the next 4 weeks"""
    from datetime import date, timedelta
    
    walking_bus_id = get_current_walking_bus_id()
    today = get_current_date()
    
    # Berechne Wochenstart (Montag) der aktuellen Woche
    days_since_monday = today.weekday()
    week_start = today - timedelta(days=days_since_monday)
    
    # Ende der 4. Woche (Sonntag)
    week_end = week_start + timedelta(days=27)  # 4 Wochen = 28 Tage, -1 für Ende
    
    # Get schedule and walking bus schedule
    schedule = WalkingBusSchedule.query.filter_by(walking_bus_id=walking_bus_id).first()
    if not schedule:
        return jsonify({"error": "Keine Walking Bus Planung gefunden"}), 404
    
    companions = Companion.query.filter_by(walking_bus_id=walking_bus_id).all()
    
    # Generate schedule data for the 4 weeks
    schedule_data = []
    current_date = week_start
    
    while current_date <= week_end:
        # Check if walking bus is active on this day
        is_active, reason, reason_type = check_walking_bus_day(
            current_date, 
            include_reason=True,
            walking_bus_id=walking_bus_id
        )
        
        scheduled_companions = []
        reason_info = None
        
        if is_active:
            weekday = current_date.weekday()
            weekday_attr = WEEKDAY_MAPPING[weekday]
            
            # Get companions scheduled for this weekday
            for companion in companions:
                # Check if companion is normally scheduled for this day
                # Springer are not automatically scheduled - only manually
                is_normally_scheduled = getattr(companion, weekday_attr, False) and not companion.is_substitute
                
                # Check custom schedules
                custom_schedules = CompanionCustomSchedule.query.filter_by(
                    companion_id=companion.id,
                    walking_bus_id=walking_bus_id,
                    is_active=True
                ).all()
                
                for custom_schedule in custom_schedules:
                    if custom_schedule.is_date_scheduled(current_date):
                        is_normally_scheduled = True
                        break
                
                # Check for manual overrides
                schedule_entry = CompanionSchedule.query.filter_by(
                    companion_id=companion.id,
                    date=current_date
                ).first()
                
                is_scheduled = is_normally_scheduled
                is_manual = False
                
                if schedule_entry:
                    is_scheduled = schedule_entry.is_scheduled
                    is_manual = schedule_entry.is_manual_override
                
                if is_scheduled:
                    scheduled_companions.append({
                        'id': companion.id,
                        'name': companion.name,
                        'is_substitute': companion.is_substitute,
                        'is_manual': is_manual
                    })
        else:
            # For inactive days, show the reason
            display_reason = {
                "NO_SCHEDULE": "Keine Planung",
                "INACTIVE_WEEKDAY": "Kein Bus",
                "WEEKEND": "Wochenende",
                "HOLIDAY": reason,
                "VACATION_BREAK": reason,
                "WEATHER": reason,
                "CUSTOM_NOTE": reason,
                "NORMAL": None
            }.get(reason_type, reason)
            
            reason_info = {
                'reason': display_reason,
                'reasonType': reason_type
            }
        
        schedule_data.append({
            'date': current_date.isoformat(),
            'weekday': current_date.strftime('%A'),
            'companions': scheduled_companions,
            'isActive': is_active,
            'reasonInfo': reason_info
        })
        
        current_date += timedelta(days=1)
    
    return jsonify(schedule_data)


@bp.route("/api/companions/schedule", methods=["POST"])
@require_auth
def update_companion_schedule():
    """Add or remove companion from a specific date"""
    from datetime import datetime
    
    walking_bus_id = get_current_walking_bus_id()
    data = request.get_json()
    
    companion_id = data.get('companion_id')
    date_str = data.get('date')
    action = data.get('action')  # 'add' or 'remove'
    
    if not all([companion_id, date_str, action]):
        return jsonify({"error": "Fehlende Parameter"}), 400
    
    try:
        schedule_date = datetime.strptime(date_str, '%Y-%m-%d').date()
    except ValueError:
        return jsonify({"error": "Ungültiges Datum"}), 400
    
    # Check if companion exists and belongs to current walking bus
    companion = Companion.query.filter_by(id=companion_id, walking_bus_id=walking_bus_id).first()
    if not companion:
        return jsonify({"error": "Begleiter nicht gefunden"}), 404
    
    # Find or create schedule entry
    schedule_entry = CompanionSchedule.query.filter_by(
        companion_id=companion_id,
        date=schedule_date
    ).first()
    
    if action == 'add':
        if schedule_entry:
            schedule_entry.is_scheduled = True
            schedule_entry.is_manual_override = True
        else:
            schedule_entry = CompanionSchedule(
                walking_bus_id=walking_bus_id,
                companion_id=companion_id,
                date=schedule_date,
                is_scheduled=True,
                is_manual_override=True
            )
            db.session.add(schedule_entry)
    
    elif action == 'remove':
        if schedule_entry:
            schedule_entry.is_scheduled = False
            schedule_entry.is_manual_override = True
        else:
            schedule_entry = CompanionSchedule(
                walking_bus_id=walking_bus_id,
                companion_id=companion_id,
                date=schedule_date,
                is_scheduled=False,
                is_manual_override=True
            )
            db.session.add(schedule_entry)
    
    else:
        return jsonify({"error": "Ungültige Aktion"}), 400
    
    db.session.commit()
    
    return jsonify({"success": True})


@bp.route("/api/companions/for-date/<date_str>")
@require_auth
def get_companions_for_date(date_str):
    """Get companions scheduled for a specific date"""
    from datetime import datetime
    
    walking_bus_id = get_current_walking_bus_id()
    
    try:
        target_date = datetime.strptime(date_str, '%Y-%m-%d').date()
    except ValueError:
        return jsonify({"error": "Ungültiges Datum"}), 400
    
    # Get weekday (Monday = 0, Sunday = 6)
    weekday = target_date.weekday()
    weekday_mapping = {
        0: 'monday', 1: 'tuesday', 2: 'wednesday', 3: 'thursday',
        4: 'friday', 5: 'saturday', 6: 'sunday'
    }
    weekday_attr = weekday_mapping[weekday]
    
    # Get all companions for this walking bus
    companions = Companion.query.filter_by(walking_bus_id=walking_bus_id).all()
    
    scheduled_companions = []
    
    for companion in companions:
        # Check if companion is normally scheduled for this day
        # Springer are not automatically scheduled - only manually
        is_normally_scheduled = getattr(companion, weekday_attr, False) and not companion.is_substitute
        
        # Check custom schedules
        custom_schedules = CompanionCustomSchedule.query.filter_by(
            companion_id=companion.id,
            walking_bus_id=walking_bus_id,
            is_active=True
        ).all()
        
        for custom_schedule in custom_schedules:
            if custom_schedule.is_date_scheduled(target_date):
                is_normally_scheduled = True
                break
        
        # Check for manual overrides
        schedule_entry = CompanionSchedule.query.filter_by(
            companion_id=companion.id,
            date=target_date
        ).first()
        
        is_scheduled = is_normally_scheduled
        is_manual = False
        
        if schedule_entry:
            is_scheduled = schedule_entry.is_scheduled
            is_manual = schedule_entry.is_manual_override
        
        if is_scheduled:
            scheduled_companions.append({
                'id': companion.id,
                'name': companion.name,
                'is_substitute': companion.is_substitute,
                'is_manual': is_manual
            })
    
    return jsonify({
        'date': date_str,
        'weekday': target_date.strftime('%A'),
        'companions': scheduled_companions
    })


# ========================================
# COMPANION CUSTOM SCHEDULE API ROUTES
# ========================================

@bp.route("/api/companions/<int:companion_id>/custom-schedules", methods=["GET"])
@require_auth
def get_companion_custom_schedules(companion_id):
    """Get all custom schedules for a companion"""
    walking_bus_id = get_current_walking_bus_id()
    
    # Verify companion belongs to this walking bus
    companion = Companion.query.filter_by(id=companion_id, walking_bus_id=walking_bus_id).first()
    if not companion:
        return jsonify({"error": "Begleiter nicht gefunden"}), 404
    
    custom_schedules = CompanionCustomSchedule.query.filter_by(
        companion_id=companion_id, 
        walking_bus_id=walking_bus_id,
        is_active=True
    ).order_by(CompanionCustomSchedule.created_at.desc()).all()
    
    return jsonify([{
        'id': cs.id,
        'pattern_type': cs.pattern_type,
        'weekday': cs.weekday,
        'interval_weeks': cs.interval_weeks,
        'start_date': cs.start_date.isoformat(),
        'end_date': cs.end_date.isoformat() if cs.end_date else None,
        'is_active': cs.is_active,
        'created_at': cs.created_at.isoformat(),
        'updated_at': cs.updated_at.isoformat()
    } for cs in custom_schedules])


@bp.route("/api/companions/<int:companion_id>/custom-schedules", methods=["POST"])
@require_auth
def create_companion_custom_schedule(companion_id):
    """Create a new custom schedule for a companion"""
    walking_bus_id = get_current_walking_bus_id()
    data = request.get_json()
    
    # Verify companion belongs to this walking bus
    companion = Companion.query.filter_by(id=companion_id, walking_bus_id=walking_bus_id).first()
    if not companion:
        return jsonify({"error": "Begleiter nicht gefunden"}), 404
    
    # Validate required fields
    required_fields = ['pattern_type', 'weekday', 'start_date']
    for field in required_fields:
        if field not in data:
            return jsonify({"error": f"Feld '{field}' fehlt"}), 400
    
    try:
        start_date = datetime.strptime(data['start_date'], '%Y-%m-%d').date()
        end_date = None
        if data.get('end_date'):
            end_date = datetime.strptime(data['end_date'], '%Y-%m-%d').date()
            if end_date <= start_date:
                return jsonify({"error": "Enddatum muss nach Startdatum liegen"}), 400
    except ValueError:
        return jsonify({"error": "Ungültiges Datumsformat"}), 400
    
    # Validate pattern_type
    valid_patterns = ['weekly', 'biweekly', 'custom']
    if data['pattern_type'] not in valid_patterns:
        return jsonify({"error": f"Ungültiger Pattern-Typ. Erlaubt: {valid_patterns}"}), 400
    
    # Validate weekday (0=Monday, 6=Sunday)
    if not (0 <= data['weekday'] <= 6):
        return jsonify({"error": "Wochentag muss zwischen 0 (Montag) und 6 (Sonntag) liegen"}), 400
    
    custom_schedule = CompanionCustomSchedule(
        companion_id=companion_id,
        walking_bus_id=walking_bus_id,
        pattern_type=data['pattern_type'],
        weekday=data['weekday'],
        interval_weeks=data.get('interval_weeks', 1),
        start_date=start_date,
        end_date=end_date
    )
    
    db.session.add(custom_schedule)
    db.session.commit()
    
    return jsonify({
        'id': custom_schedule.id,
        'pattern_type': custom_schedule.pattern_type,
        'weekday': custom_schedule.weekday,
        'interval_weeks': custom_schedule.interval_weeks,
        'start_date': custom_schedule.start_date.isoformat(),
        'end_date': custom_schedule.end_date.isoformat() if custom_schedule.end_date else None,
        'is_active': custom_schedule.is_active,
        'created_at': custom_schedule.created_at.isoformat(),
        'updated_at': custom_schedule.updated_at.isoformat()
    })


@bp.route("/api/companions/<int:companion_id>/custom-schedules/<int:schedule_id>", methods=["PUT"])
@require_auth
def update_companion_custom_schedule(companion_id, schedule_id):
    """Update a custom schedule"""
    walking_bus_id = get_current_walking_bus_id()
    data = request.get_json()
    
    # Verify companion and schedule belong to this walking bus
    custom_schedule = CompanionCustomSchedule.query.filter_by(
        id=schedule_id,
        companion_id=companion_id,
        walking_bus_id=walking_bus_id
    ).first()
    
    if not custom_schedule:
        return jsonify({"error": "Individueller Zeitplan nicht gefunden"}), 404
    
    # Update fields if provided
    if 'pattern_type' in data:
        if data['pattern_type'] not in ['weekly', 'biweekly', 'custom']:
            return jsonify({"error": "Ungültiger Pattern-Typ"}), 400
        custom_schedule.pattern_type = data['pattern_type']
    
    if 'weekday' in data:
        if not (0 <= data['weekday'] <= 6):
            return jsonify({"error": "Ungültiger Wochentag"}), 400
        custom_schedule.weekday = data['weekday']
    
    if 'interval_weeks' in data:
        custom_schedule.interval_weeks = data['interval_weeks']
    
    if 'start_date' in data:
        try:
            start_date = datetime.strptime(data['start_date'], '%Y-%m-%d').date()
            custom_schedule.start_date = start_date
        except ValueError:
            return jsonify({"error": "Ungültiges Startdatum"}), 400
    
    if 'end_date' in data:
        if data['end_date']:
            try:
                end_date = datetime.strptime(data['end_date'], '%Y-%m-%d').date()
                if end_date <= custom_schedule.start_date:
                    return jsonify({"error": "Enddatum muss nach Startdatum liegen"}), 400
                custom_schedule.end_date = end_date
            except ValueError:
                return jsonify({"error": "Ungültiges Enddatum"}), 400
        else:
            custom_schedule.end_date = None
    
    if 'is_active' in data:
        custom_schedule.is_active = bool(data['is_active'])
    
    custom_schedule.updated_at = get_current_time()
    db.session.commit()
    
    return jsonify({
        'id': custom_schedule.id,
        'pattern_type': custom_schedule.pattern_type,
        'weekday': custom_schedule.weekday,
        'interval_weeks': custom_schedule.interval_weeks,
        'start_date': custom_schedule.start_date.isoformat(),
        'end_date': custom_schedule.end_date.isoformat() if custom_schedule.end_date else None,
        'is_active': custom_schedule.is_active,
        'created_at': custom_schedule.created_at.isoformat(),
        'updated_at': custom_schedule.updated_at.isoformat()
    })


@bp.route("/api/companions/<int:companion_id>/custom-schedules/<int:schedule_id>", methods=["DELETE"])
@require_auth
def delete_companion_custom_schedule(companion_id, schedule_id):
    """Delete a custom schedule"""
    walking_bus_id = get_current_walking_bus_id()
    
    custom_schedule = CompanionCustomSchedule.query.filter_by(
        id=schedule_id,
        companion_id=companion_id,
        walking_bus_id=walking_bus_id
    ).first()
    
    if not custom_schedule:
        return jsonify({"error": "Individueller Zeitplan nicht gefunden"}), 404
    
    db.session.delete(custom_schedule)
    db.session.commit()
    
    return jsonify({"success": True})


@bp.route("/api/walking-bus-settings")
@require_auth
def get_walking_bus_settings():
    """Get Walking Bus settings like min_companions"""
    walking_bus_id = get_current_walking_bus_id()
    walking_bus = WalkingBus.query.filter_by(id=walking_bus_id).first()
    
    if not walking_bus:
        return jsonify({"error": "Walking Bus nicht gefunden"}), 404
    
    return jsonify({
        'min_companions': walking_bus.min_companions if walking_bus.min_companions is not None else 0
    })


@bp.route("/api/walking-bus-settings", methods=["POST"])
@require_auth
def update_walking_bus_settings():
    """Update Walking Bus settings like min_companions"""
    walking_bus_id = get_current_walking_bus_id()
    data = request.get_json()
    
    walking_bus = WalkingBus.query.filter_by(id=walking_bus_id).first()
    if not walking_bus:
        return jsonify({"error": "Walking Bus nicht gefunden"}), 404
    
    if 'min_companions' in data:
        min_companions = data['min_companions']
        if not isinstance(min_companions, int) or min_companions < 0 or min_companions > 5:
            return jsonify({"error": "min_companions muss zwischen 0 und 5 liegen"}), 400
        walking_bus.min_companions = min_companions
    
    db.session.commit()
    
    return jsonify({"success": True})

