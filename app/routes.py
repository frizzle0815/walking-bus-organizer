from datetime import datetime, timedelta
from datetime import time as datetime_time
from flask import (
    Blueprint, render_template, session, jsonify, 
    request, Response,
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
from sqlalchemy.orm import selectinload
from .auth import (
    require_auth, SECRET_KEY, is_ip_allowed, 
    record_attempt, get_remaining_lockout_time, 
    get_consistent_hash, login_attempts, 
    MAX_ATTEMPTS, LOCKOUT_TIME, generate_temp_token, 
    temp_login, get_active_temp_tokens, create_auth_token,
    TOKEN_VALIDITY_MINUTES,
    token_usable, valid_until, generate_pwa_temp_token,
    record_activity, cleanup_expired_tokens,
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
    stations = Station.query.filter_by(walking_bus_id=walking_bus_id).order_by(Station.position, Station.id).all()
    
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
            for t in AuthToken.query.filter_by(walking_bus_id=bus.id, is_active=True)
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
                'session_valid': bool(token_usable(token)),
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

            details = log.notification_data
            payload = details.get('data', {})
            ids = payload.get('participantIds') or [payload.get('participantId') or details.get('participant_id')]
            log.participant_names = [participants[i] for i in ids if i in participants]
            log.attempted_send = details.get('attempted_send', True)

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


@bp.route("/api/auth-activity", methods=["POST"])
@require_auth
def auth_activity():
    return record_activity(session["auth_token"])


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
            'expires_at': valid_until(token),
            'is_active': token_usable(token),
            'invalidated_at': token.invalidated_at if not token.is_active else valid_until(token),
            'invalidation_reason': token.invalidation_reason or 'Expired or inactive',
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
    stations = (Station.query.options(selectinload(Station.participants))
               .filter_by(walking_bus_id=walking_bus_id)
               .order_by(Station.position, Station.id)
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

    stations = Station.query.filter_by(walking_bus_id=walking_bus_id).order_by(
        Station.position, Station.id).all()
    participants = Participant.query.filter_by(walking_bus_id=walking_bus_id)
    if not is_admin:
        participants = participants.filter(Participant.station_id.isnot(None))
    # Fetch the selected day's statuses once, including participants without a station.
    statuses = {entry.participant_id: entry.status for entry in CalendarStatus.query.filter_by(
        walking_bus_id=walking_bus_id, date=target_date).order_by(CalendarStatus.id.desc())}
    by_station = {}
    for person in participants.order_by(Participant.position, Participant.id):
        status = statuses.get(person.id, getattr(person, WEEKDAY_MAPPING[target_date.weekday()]))
        by_station.setdefault(person.station_id, []).append(create_participant_data(person, status, is_admin))

    result = []
    if is_admin and None in by_station:
        result.append(dict(id='unassigned', name='Nicht zugeordnete Teilnehmer',
                           position=-1, participants=by_station[None]))
    for station in stations:
        result.append({
            "id": station.id,
            "name": station.name,
            "position": station.position,
            "arrival_time": station.arrival_time.strftime("%H:%M") if station.arrival_time else None,
            "participants": by_station.get(station.id, [])
        })
    return jsonify(result)


def create_participant_data(participant, status, is_admin):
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


def lock_roster(bus_id):
    """Serialize membership and order changes until commit_bus_change commits."""
    WalkingBus.query.filter_by(id=bus_id).with_for_update().first_or_404()


@bp.route("/api/stations", methods=["POST"])
@require_auth
def create_station():
    walking_bus_id = get_current_walking_bus_id()
    lock_roster(walking_bus_id)
    data = request.get_json()
    
    # First update positions of existing stations to make room
    existing_stations = Station.query.filter_by(walking_bus_id=walking_bus_id).filter(Station.position >= 0).order_by(Station.position, Station.id).all()
    for station in existing_stations:
        station.position += 1
    
    # Create new station at position 0
    new_station = Station(name=data['name'], position=0, walking_bus_id=walking_bus_id)
    db.session.add(new_station)
    commit_bus_change(walking_bus_id)
    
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
        lock_roster(walking_bus_id)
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
                
        commit_bus_change(walking_bus_id)
        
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
    lock_roster(walking_bus_id)
    station = Station.query.filter_by(id=station_id, walking_bus_id=walking_bus_id).first_or_404()
    
    db.session.delete(station)
    commit_bus_change(walking_bus_id)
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



def valid_ids(ids):
    return isinstance(ids, list) and all(type(value) is int for value in ids) and len(ids) == len(set(ids))


@bp.route("/api/stations/order", methods=["PUT"])
@require_auth
def update_stations_order():
    bus_id = get_current_walking_bus_id()
    data = request.get_json()
    lock_roster(bus_id)
    stations = Station.query.filter_by(walking_bus_id=bus_id).order_by(Station.position, Station.id).all()
    current = [station.id for station in stations]
    if isinstance(data, list):
        # Older clients send one {id, position} per station, including the hidden template.
        ordered = [item for item in data if isinstance(item, dict) and item.get('id') is not None]
        if any(type(item.get('position')) is not int for item in ordered):
            return jsonify(error="Ungültige Reihenfolge"), 400
        after = [item['id'] for item in sorted(ordered, key=lambda item: item['position'])]
    elif isinstance(data, dict) and valid_ids(data.get('before')):
        if data['before'] != current:
            return jsonify(error="Stationen wurden inzwischen geändert"), 409
        after = data.get('after')
    else:
        return jsonify(error="Ungültige Reihenfolge"), 400
    if not valid_ids(after) or set(after) != set(current):
        return jsonify(error="Ungültige Stationsliste"), 400
    positions = {station_id: index for index, station_id in enumerate(after)}
    for station in stations:
        station.position = positions[station.id]
    commit_bus_change(bus_id)
    return jsonify(success=True)


@bp.route("/api/participants/order", methods=["PUT"])
@require_auth
def update_participants_order():
    """Apply one drag, including both stations, as one transaction."""
    bus_id = get_current_walking_bus_id()
    changes = request.get_json()
    if not isinstance(changes, list) or not 1 <= len(changes) <= 2:
        return jsonify(error="Ungültige Stationsliste"), 400
    groups = {}
    for change in changes:
        if (not isinstance(change, dict) or 'id' not in change
                or (change['id'] is not None and type(change['id']) is not int)
                or change['id'] in groups or not valid_ids(change.get('before'))
                or not valid_ids(change.get('after'))):
            return jsonify(error="Ungültige Reihenfolge"), 400
        groups[change['id']] = change

    lock_roster(bus_id)
    station_ids = set(groups) - {None}
    stations = Station.query.filter_by(walking_bus_id=bus_id).filter(Station.id.in_(station_ids)).all()
    if len(stations) != len(station_ids):
        return jsonify(error="Station nicht gefunden"), 404

    # Compare the exact previous lists so a stale tab cannot overwrite another user's edits.
    condition = Participant.station_id.in_(station_ids)
    if None in groups:
        condition |= Participant.station_id.is_(None)
    current = {key: [] for key in groups}
    people = {}
    for person in Participant.query.filter_by(walking_bus_id=bus_id).filter(condition).order_by(
            Participant.position, Participant.id):
        current[person.station_id].append(person.id)
        people[person.id] = person
    if any(change['before'] != current[key] for key, change in groups.items()):
        return jsonify(error="Teilnehmer wurden inzwischen geändert"), 409
    after = [pid for change in changes for pid in change['after']]
    if len(after) != len(people) or set(after) != people.keys():
        return jsonify(error="Unvollständige Teilnehmerliste"), 400

    for station_id, change in groups.items():
        for position, pid in enumerate(change['after']):
            people[pid].station_id = station_id
            people[pid].position = position
    commit_bus_change(bus_id)
    return jsonify(success=True)


def next_participant_position(bus_id, station_id):
    # Deletions can leave gaps, so the participant count is not a safe position.
    last = db.session.query(db.func.max(Participant.position)).filter_by(
        walking_bus_id=bus_id, station_id=station_id).scalar()
    return last + 1 if last is not None else 0


# Participant Routes
@bp.route("/api/participants", methods=["POST"])
@require_auth
def create_participant():
    walking_bus_id = get_current_walking_bus_id()
    lock_roster(walking_bus_id)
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
        station_id=station.id,
        position=next_participant_position(walking_bus_id, station.id),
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
    commit_bus_change(walking_bus_id)
    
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


@bp.route("/api/participants/<int:participant_id>", methods=["PUT"], defaults={"station_id": None})
@bp.route("/api/stations/<int:station_id>/participants/<int:participant_id>", methods=["PUT"])
@require_auth
def update_participant(station_id, participant_id):
    bus_id = get_current_walking_bus_id()
    data = request.get_json()
    lock_roster(bus_id)
    participant = Participant.query.filter_by(id=participant_id, walking_bus_id=bus_id).first_or_404()

    # Retain support for moving a single participant from older clients.
    destination = participant.station_id
    if 'station_id' in data:
        destination = Station.query.filter_by(id=data['station_id'], walking_bus_id=bus_id).first_or_404().id
    if 'position' in data:
        position = data['position']
        if type(position) is not int or position < 0:
            return jsonify(error="Ungültige Position"), 400
        ordered = Participant.query.filter_by(station_id=destination, walking_bus_id=bus_id).filter(
            Participant.id != participant_id).order_by(Participant.position, Participant.id).all()
        ordered.insert(position, participant)
        for index, person in enumerate(ordered):
            person.position = index
    elif destination != participant.station_id:
        participant.position = next_participant_position(bus_id, destination)
    participant.station_id = destination

    for field in ['name', *WEEKDAY_MAPPING.values()]:
        if field in data:
            setattr(participant, field, data[field])

    commit_bus_change(bus_id)
    return jsonify({"success": True})


@bp.route("/api/participants/<int:participant_id>", methods=["DELETE"])
@require_auth
def delete_participant(participant_id):
    try:
        walking_bus_id = get_current_walking_bus_id()
        lock_roster(walking_bus_id)
        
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
        commit_bus_change(walking_bus_id)
        return jsonify({"success": True})
        
    except Exception as e:
        db.session.rollback()
        return jsonify({"error": str(e)}), 500


def publish_change(bus_id, data):
    try:
        redis_client.publish(f'walking_bus_{bus_id}_updates', json.dumps(data))
    except Exception:
        # Heartbeats also carry the DB revision so clients can recover.
        current_app.logger.exception("Live update failed after commit")


def commit_bus_change(bus_id):
    """Changes to the roster, schedule or notes require a fresh snapshot."""
    revision = db.session.execute(
        db.update(WalkingBus).where(WalkingBus.id == bus_id)
        .values(revision=WalkingBus.revision + 1).returning(WalkingBus.revision)
    ).scalar_one()
    db.session.commit()
    publish_change(bus_id, dict(type='refresh', revision=revision))


def save_participant_status(participant_id, *, attendance=False):
    data = request.get_json(silent=True) or {}
    field = 'attendance' if attendance else 'status'
    if not isinstance(data, dict) or type(data.get(field)) is not bool:
        return jsonify(error="Ungültiger Status"), 400
    try:
        date = datetime.strptime(data['date'], '%Y-%m-%d').date()
    except (ValueError, KeyError, TypeError):
        return jsonify(error="Ungültiges Datum"), 400

    bus_id = get_current_walking_bus_id()
    # Serialize even the first write to an as yet missing calendar entry.
    bus = WalkingBus.query.filter_by(id=bus_id).populate_existing().with_for_update().first_or_404()
    # Read the entry *after* obtaining the bus lock so concurrent first
    # writes see each other's result. Fetch the day's rules in the same trip.
    participant, entry, schedule, override, holiday = (
        db.session.query(Participant, CalendarStatus, WalkingBusSchedule, WalkingBusOverride, SchoolHoliday)
        .select_from(Participant)
        .filter(Participant.id == participant_id, Participant.walking_bus_id == bus_id)
        .outerjoin(CalendarStatus, db.and_(
            CalendarStatus.participant_id == Participant.id,
            CalendarStatus.walking_bus_id == bus_id, CalendarStatus.date == date))
        .outerjoin(WalkingBusSchedule, WalkingBusSchedule.walking_bus_id == bus_id)
        .outerjoin(WalkingBusOverride, db.and_(
            WalkingBusOverride.walking_bus_id == bus_id, WalkingBusOverride.date == date))
        .outerjoin(SchoolHoliday, db.and_(SchoolHoliday.start_date <= date, SchoolHoliday.end_date >= date))
        .order_by(CalendarStatus.id).first_or_404()
    )
    today = get_current_date()
    # Existing notification actions can also be used before a schedule is set.
    active, _, reason = day_status(date, schedule, override, holiday)
    legacy_action = not attendance and 'version' not in data and reason == 'NO_SCHEDULE'
    if date < today or (attendance and date != today) or not (active or legacy_action):
        return jsonify(error="Tag nicht verfügbar"), 409
    if date == today:
        end = getattr(schedule, f"{WEEKDAY_MAPPING[date.weekday()]}_end", None)
        if end and get_current_time().time() > end:
            return jsonify(error="Fahrt beendet"), 409

    status = entry.status if entry else getattr(participant, WEEKDAY_MAPPING[date.weekday()])
    present = bool(entry and entry.attendance)
    version = entry.revision if entry else 0
    if attendance and not status:
        return jsonify(error="Teilnehmer ist abgemeldet"), 409

    changed = data[field] != (present if attendance else status)
    if changed and data.get('version', version) != version:
        return jsonify(error="Status wurde bereits geändert"), 409
    if changed:
        if not entry:
            entry = CalendarStatus(participant_id=participant_id, date=date, walking_bus_id=bus_id,
                                   status=status, attendance=False, is_manual_override=False)
            db.session.add(entry)
        if attendance:
            entry.attendance = data[field]
        else:
            entry.status = data[field]
            entry.is_manual_override = True
            entry.attendance = False
            if date == today:
                participant.status_today = entry.status
        bus.revision += 1
        entry.revision = bus.revision

    result = dict(success=True, type='change', participant_id=participant_id, date=date.isoformat(),
                  status_today=entry.status if entry else status,
                  attendance=bool(entry and entry.attendance),
                  version=entry.revision if entry else 0, revision=bus.revision)
    db.session.commit()
    if changed:
        publish_change(bus_id, result)
    return jsonify(result)


@bp.route("/api/participation/<int:participant_id>", methods=["PATCH"])
@require_auth
def toggle_participation(participant_id):
    return save_participant_status(participant_id)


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
    return save_participant_status(participant_id, attendance=True)


@bp.route("/api/participation/<int:participant_id>/status")
@require_auth
def get_participant_current_status(participant_id):
    date = request.args.get('date')
    walking_bus_id = get_current_walking_bus_id()
    
    target_date = datetime.strptime(date, '%Y-%m-%d').date() if date else get_current_date()
    participant = Participant.query.filter_by(id=participant_id, walking_bus_id=walking_bus_id).first_or_404()
    entry = CalendarStatus.query.filter_by(
        participant_id=participant_id, date=target_date, walking_bus_id=walking_bus_id
    ).order_by(CalendarStatus.id).first()
    return jsonify(status=entry.status if entry else getattr(participant, WEEKDAY_MAPPING[target_date.weekday()]),
                   version=entry.revision if entry else 0)


#################################
#################################

def companion_plans(bus_id, start, end):
    companions = Companion.query.filter_by(walking_bus_id=bus_id).all()
    custom = {}
    plans = CompanionCustomSchedule.query.filter_by(walking_bus_id=bus_id, is_active=True)
    for plan in plans.order_by(CompanionCustomSchedule.created_at.desc()):
        custom.setdefault(plan.companion_id, []).append(plan)
    entries = CompanionSchedule.query.filter_by(walking_bus_id=bus_id).filter(
        CompanionSchedule.date.between(start, end))
    return companions, custom, {(a.date, a.companion_id): a for a in entries}


def scheduled_companions(date, companions, custom, assignments):
    weekday = WEEKDAY_MAPPING[date.weekday()]
    scheduled = []
    for person in companions:
        assignment = assignments.get((date, person.id))
        if assignment:
            include = assignment.is_scheduled
        else:
            include = (getattr(person, weekday) and not person.is_substitute) or any(
                plan.is_date_scheduled(date) for plan in custom.get(person.id, ()))
        if include:
            scheduled.append(dict(id=person.id, name=person.name, is_substitute=person.is_substitute,
                                  is_manual=bool(assignment and assignment.is_manual_override)))
    return scheduled


def build_days(bus_id, dates, now):
    """Load a single day or the mobile six-day view with a fixed set of queries."""
    today = now.date()
    bus = db.session.get(WalkingBus, bus_id)
    schedule = WalkingBusSchedule.query.filter_by(walking_bus_id=bus_id).first()
    participants = Participant.query.filter_by(walking_bus_id=bus_id).all()
    companions, custom, assignments = companion_plans(bus_id, min(dates), max(dates))

    def for_dates(model):
        return model.query.filter_by(walking_bus_id=bus_id).filter(model.date.in_(dates))

    holidays = SchoolHoliday.query.filter(SchoolHoliday.start_date <= max(dates),
                                          SchoolHoliday.end_date >= min(dates)).all()
    overrides = {o.date: o for o in for_dates(WalkingBusOverride)}
    notes = {n.date: n.note for n in for_dates(DailyNote)}
    entries = {(e.date, e.participant_id): e for e in for_dates(CalendarStatus).order_by(CalendarStatus.id.desc())}
    days, week = {}, []
    for date in dates:
        key = date.isoformat()
        weekday = WEEKDAY_MAPPING[date.weekday()]
        start = getattr(schedule, f'{weekday}_start', None)
        end = getattr(schedule, f'{weekday}_end', None)
        holiday = next((h for h in holidays if h.start_date <= date <= h.end_date), None)
        override = overrides.get(date)
        active, reason, kind = day_status(date, schedule, override, holiday)

        states, attendance, versions = {}, {}, {}
        for person in participants:
            entry = entries.get((date, person.id))
            states[person.id] = entry.status if entry else getattr(person, weekday)
            versions[person.id] = entry.revision if entry else 0
            if date == today:
                attendance[person.id] = bool(entry and entry.attendance)

        scheduled = scheduled_companions(date, companions, custom, assignments)
        minimum = bus.min_companions or 0
        days[key] = dict(
            currentDate=key, isWalkingBusDay=active, stateReason=kind, reason=reason,
            holidayData=dict(name=holiday.name, start_date=holiday.start_date.isoformat(),
                             end_date=holiday.end_date.isoformat()) if holiday else None,
            note=notes.get(date), schedule=dict(start=start and start.strftime('%H:%M'),
                                               end=end and end.strftime('%H:%M')) if schedule else None,
            participantStates=states, participantAttendance=attendance, versions=versions,
            companions=scheduled, minCompanions=minimum, companionsWarning=active and len(scheduled) < minimum)
        if date == today and end and now.time() > end:
            active, reason, kind = False, 'Der Walking Bus hat heute bereits stattgefunden.', 'TIME_PASSED'
        week.append(dict(
            date=key, is_active=active, is_schedule_day=schedule and getattr(schedule, weekday),
            reason=reason, reason_type=kind, is_today=date == today, has_override=bool(override),
            has_note=bool((notes.get(date) or '').strip()),
            total_confirmed=sum(bool(states[p.id]) for p in participants if p.station_id is not None) if active else 0,
            companions_count=len(scheduled) if active else 0, min_companions=minimum if active else 0,
            companions_warning=active and len(scheduled) < minimum))
    return days, week


@bp.route('/api/live-state')
@require_auth
def live_state():
    bus_id = get_current_walking_bus_id()
    # Read revision before data. Any concurrent write is covered by the stream.
    revision = db.session.query(WalkingBus.revision).filter_by(id=bus_id).scalar()
    now = get_current_time()
    dates = [now.date() + timedelta(days=i) for i in range(6)]
    days, week = build_days(bus_id, dates, now)
    for date, weather in weather_for_dates(bus_id, dates).items():
        days[date]['weather'] = weather
    response = jsonify(busId=bus_id, revision=revision, today=now.date().isoformat(),
                       owner=session.get('token_identifier'), timezone=str(TIMEZONE),
                       time=now.strftime('%H:%M:%S'), stations=get_stations_data(bus_id), days=days, week=week)
    response.headers['Cache-Control'] = 'private, no-store'
    return response


@bp.route("/api/daily-status", methods=["GET", "POST"])
@require_auth
def get_daily_status():
    data = request.get_json() if request.method == 'POST' else request.args
    now = get_current_time()
    date = datetime.strptime(data['date'], '%Y-%m-%d').date() if data.get('date') else now.date()
    days, _ = build_days(get_current_walking_bus_id(), [date], now)
    return jsonify(days[date.isoformat()])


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


@bp.route("/api/weather/trigger-update", methods=['POST'])
@require_auth
def trigger_weather_update():
    # Older PWAs still send this on startup. Only the scheduler polls OpenWeather.
    return jsonify(status="success")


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


@bp.route('/api/notifications/vapid-key')
def get_vapid_key():
    return current_app.config['VAPID_PUBLIC_KEY']
    

@bp.route('/api/notifications/subscription', methods=['POST'])
@require_auth
def create_push_subscription():
    walking_bus_id = get_current_walking_bus_id()
    data = request.get_json()
    if not isinstance(data, dict) or not isinstance(data.get('subscription'), dict):
        return jsonify(error="Geräteregistrierung fehlt"), 400
    subscription = data['subscription']
    endpoint = subscription.get('endpoint')
    keys = subscription.get('keys') or {}
    if not (isinstance(endpoint, str) and endpoint.startswith('https://')
            and len(endpoint) <= 500 and isinstance(keys, dict) and all(
                isinstance(keys.get(k), str) and 0 < len(keys[k]) <= n
                for k, n in [('p256dh', 200), ('auth', 100)])):
        return jsonify(error="Ungültige Geräteregistrierung"), 400

    identifier = session['token_identifier']
    # Serialize device transfers and explicit saves for this bus.
    WalkingBus.query.filter_by(id=walking_bus_id).with_for_update().one()
    query = PushSubscription.query.filter_by(walking_bus_id=walking_bus_id)
    current = query.filter_by(token_identifier=identifier).order_by(
        PushSubscription.created_at.desc(), PushSubscription.id.desc()
    ).first()
    device = query.filter_by(endpoint=endpoint).first()
    if 'restoreId' in data:
        # A stale background check must never undo a deletion or replace preferences.
        if (not current or current.id != data['restoreId']
                or current.endpoint != data.get('previousEndpoint')
                or (device and device != current)):
            return jsonify(error="Registrierung hat sich geändert"), 409
        participant_ids = current.participant_ids
    else:
        ids = data.get('participantIds')
        if not isinstance(ids, list) or not ids or any(type(i) is not int for i in ids):
            return jsonify(error="Teilnehmer fehlen"), 400
        participant_ids = list(dict.fromkeys(ids))
        if Participant.query.filter(Participant.walking_bus_id == walking_bus_id,
                                    Participant.id.in_(participant_ids)).count() != len(participant_ids):
            return jsonify(error="Ungültige Teilnehmer"), 400

    target = device or current
    if not target:
        target = PushSubscription(walking_bus_id=walking_bus_id)
        db.session.add(target)
    else:
        # Remove superseded device addresses for the same installation.
        query.filter(PushSubscription.token_identifier == identifier,
                     PushSubscription.id != target.id).delete(synchronize_session=False)

    target.token_identifier = identifier
    target.endpoint = endpoint
    target.p256dh = keys['p256dh']
    target.auth = keys['auth']
    target.participant_ids = participant_ids
    target.is_active = True
    target.paused_at = target.pause_reason = target.last_error_code = None
    db.session.commit()
    return jsonify(status='success')


@bp.route('/api/notifications/subscription', methods=['GET'])
@require_auth
def get_subscription_details():
    walking_bus_id = get_current_walking_bus_id()
    identifier = session['token_identifier']

    subscription = PushSubscription.query.filter_by(
        token_identifier=identifier,
        walking_bus_id=walking_bus_id
    ).order_by(PushSubscription.created_at.desc(), PushSubscription.id.desc()).first()

    if subscription:
        return jsonify({
            'subscription': {
                'id': subscription.id,
                'last_error_code': subscription.last_error_code,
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
    identifier = session['token_identifier']

    # Handle user-initiated deletion of specific subscription
    WalkingBus.query.filter_by(id=walking_bus_id).with_for_update().one()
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
        current_app.logger.info(f"[NOTI] Processing system cleanup for token {identifier}")
        
        subscriptions = PushSubscription.query.filter_by(
            token_identifier=identifier,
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
        token_identifier=identifier,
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
    identifier = session['token_identifier']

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
        token_identifier=identifier,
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
        'token_identifier': identifier
    }

    # Store in Redis for scheduler
    job_key = f'test_notification:{walking_bus_id}:{uuid4()}'
    redis_client.setex(
        job_key,
        300,  # 5 minutes TTL
        json.dumps(job_data)
    )

    # Notify scheduler
    listeners = redis_client.publish('test_notification_requests', json.dumps({
        'type': 'new_test_notification',
        'job_key': job_key
    }))

    if not listeners:
        return jsonify(error="Scheduler nicht erreichbar"), 503

    current_app.logger.info(
        f"[TEST] Queued notification for bus {walking_bus_id}, "
        f"user {identifier}, "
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


    return jsonify({
        'status': 'success',
        'results': results,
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
        })

        return response

    except Exception as e:
        current_app.logger.error(f"Error in initialize_daily_status: {str(e)}")
        db.session.rollback()
        return jsonify({"error": str(e)}), 500



@bp.route("/api/week-overview")
@require_auth
def get_week_overview():
    now = get_current_time()
    dates = [now.date() + timedelta(days=i) for i in range(6)]
    _, week = build_days(get_current_walking_bus_id(), dates, now)
    return jsonify(week)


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
    
    commit_bus_change(walking_bus_id)
    current_app.logger.info(f"[SCHEDULE] Schedule update completed for bus {walking_bus_id}")
    
    # Notify scheduler service via Redis
    redis_client.publish('schedule_updates', json.dumps({
        'bus_id': walking_bus_id
    }))
    
    return jsonify({"success": True})


@bp.route("/api/calendar-status", methods=["POST"])
@require_auth
def update_calendar_status():
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or type(data.get('participant_id')) is not int:
        return jsonify(error="Ungültiger Teilnehmer"), 400
    return save_participant_status(data['participant_id'])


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
        ).order_by(CalendarStatus.id).all()
        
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
                'version': calendar_entry.revision if calendar_entry else 0,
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
    bus = WalkingBus.query.filter_by(id=walking_bus_id).populate_existing().with_for_update().first_or_404()
    data = request.get_json()
    participant_id = data['participant_id']
    day = data['day']
    status = data['status']
    
    # Verify participant belongs to current walking bus
    participant = Participant.query.filter_by(
        id=participant_id,
        walking_bus_id=walking_bus_id
    ).first_or_404()
    
    if day not in WEEKDAY_MAPPING.values() or type(status) is not bool:
        return jsonify(error="Ungültiger Wochentag oder Status"), 400

    # Store the weekly default and its 90-day projection together.
    setattr(participant, day, status)
    today = get_current_date()
    future_dates = [today + timedelta(days=i) for i in range(90)
                    if WEEKDAY_MAPPING[(today.weekday() + i) % 7] == day]
    entries = {entry.date: entry for entry in CalendarStatus.query.filter_by(
        participant_id=participant_id, walking_bus_id=walking_bus_id
    ).filter(CalendarStatus.date.in_(future_dates)).order_by(CalendarStatus.id.desc())}
    for date in future_dates:
        calendar_entry = entries.get(date)
        if not calendar_entry or not calendar_entry.is_manual_override:
            if calendar_entry:
                calendar_entry.status = status
                calendar_entry.revision = bus.revision + 1
                if not status:
                    calendar_entry.attendance = False
            else:
                new_entry = CalendarStatus(
                    revision=bus.revision + 1,
                    participant_id=participant_id,
                    walking_bus_id=walking_bus_id,
                    date=date,
                    status=status,
                    is_manual_override=False
                )
                db.session.add(new_entry)
    
    commit_bus_change(walking_bus_id)
    return jsonify({"success": True})


@bp.route('/api/trigger-update', methods=['POST'])
@require_auth
def trigger_update():
    # Older PWAs still call this after the change was already published.
    return jsonify(success=True)


@bp.route('/stream')
@require_auth
def stream():
    bus_id = get_current_walking_bus_id()
    app = current_app._get_current_object()
    channel = f'walking_bus_{bus_id}_updates'

    def heartbeat(kind):
        # No open transaction or checked-out connection while waiting for Redis.
        with app.app_context():
            revision = db.session.query(WalkingBus.revision).filter_by(id=bus_id).scalar()
        now = get_current_time()
        data = dict(type=kind, revision=revision, date=now.date().isoformat(),
                    time=now.strftime('%H:%M:%S'), busId=bus_id)
        return f"data: {json.dumps(data)}\n\n"

    def event_stream():
        with redis_client.pubsub() as pubsub:
            pubsub.subscribe(channel, 'weather_updates')
            # Only mark ready after Redis acknowledged both subscriptions.
            for count in (1, 2):
                response = pubsub.get_message(timeout=5)
                if not response or response['type'] != 'subscribe' or response['data'] != count:
                    return
            yield heartbeat('ready')
            deadline = time.monotonic() + 10
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    yield heartbeat('heartbeat')
                    deadline = time.monotonic() + 10
                    continue
                message = pubsub.get_message(timeout=remaining)
                if message and message['type'] == 'message':
                    yield f"data: {message['data'].decode()}\n\n"

    return Response(event_stream(), mimetype='text/event-stream', headers={
        'Cache-Control': 'no-store, no-transform', 'X-Accel-Buffering': 'no'
    })


@bp.route('/offline-worker.js')
def offline_worker():
    return send_from_directory(current_app.static_folder, 'offline-worker.js', max_age=0)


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
                existing_token_identifier=temp_token.token_identifier, commit=False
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
        
        if not token_usable(token_record):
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
        
        if not token_usable(token_record):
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

    schedule = WalkingBusSchedule.query.filter_by(walking_bus_id=walking_bus_id).first()
    return base_day_status(date, schedule, holiday, include_reason)


def day_status(date, schedule, override, holiday):
    if override:
        return override.is_active, override.reason, 'MANUAL_OVERRIDE'
    return base_day_status(date, schedule, holiday, True)


def base_day_status(date, schedule, holiday, include_reason):
    if holiday:
        short_reason = holiday.name
        full_reason = f"Es sind {holiday.name}."
        return (False, {"short_reason": short_reason, "full_reason": full_reason}, "HOLIDAY") if include_reason else False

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

def calendar_status(base, override):
    """Use the same short labels when loading and editing a calendar day."""
    active, reason, kind = base
    if kind == 'HOLIDAY':
        reason = reason['short_reason']
    else:
        reason = {'NO_SCHEDULE': 'Keine Planung', 'INACTIVE_WEEKDAY': 'Kein Bus',
                  'WEEKEND': 'Wochenende', 'ACTIVE': ''}.get(kind, reason)

    if override:
        return dict(is_active=override.is_active, reason=override.reason,
                    reason_type='MANUAL_OVERRIDE', original_reason=reason)
    return dict(is_active=active, reason=reason, reason_type=kind, original_reason=None)


@bp.route('/api/calendar/months/<int:year>/<int:month>/<int:count>')
@require_auth
def get_calendar_months(year, month, count):
    # The browser uses zero-based months. Stop at the first day after the requested range.
    if not 0 <= month < 12 or not 1 <= count <= 12:
        return jsonify(error="Ungültiger Kalenderzeitraum"), 400
    try:
        start = datetime(year, month + 1, 1).date()
        years, next_month = divmod(month + count, 12)
        end = datetime(year + years, next_month + 1, 1).date()
    except (ValueError, OverflowError):
        return jsonify(error="Ungültiger Kalenderzeitraum"), 400

    bus_id = get_current_walking_bus_id()
    schedule = WalkingBusSchedule.query.filter_by(walking_bus_id=bus_id).first()
    holidays = SchoolHoliday.query.filter(SchoolHoliday.start_date < end,
                                          SchoolHoliday.end_date >= start).all()
    overrides = {o.date: o for o in WalkingBusOverride.query.filter_by(walking_bus_id=bus_id)
                 .filter(WalkingBusOverride.date >= start, WalkingBusOverride.date < end)}
    notes = {n.date: n.note for n in DailyNote.query.filter_by(walking_bus_id=bus_id)
             .filter(DailyNote.date >= start, DailyNote.date < end)}

    days = []
    for offset in range((end - start).days):
        date = start + timedelta(days=offset)
        holiday = next((h for h in holidays if h.start_date <= date <= h.end_date), None)
        base = base_day_status(date, schedule, holiday, True)
        days.append(dict(date=date.isoformat(), note=notes.get(date),
                         **calendar_status(base, overrides.get(date))))
    return jsonify(days)


@bp.route("/api/walking-bus-override", methods=["POST"])
@require_auth
def toggle_walking_bus_override():
    walking_bus_id = get_current_walking_bus_id()
    data = request.get_json()
    date = datetime.strptime(data['date'], '%Y-%m-%d').date()
    base = check_walking_bus_day_base(date, include_reason=True, walking_bus_id=walking_bus_id)
    override = WalkingBusOverride.query.filter_by(date=date, walking_bus_id=walking_bus_id).first()
    if override:
        db.session.delete(override)
        override = None
    else:
        reason = data.get('reason')
        if not isinstance(reason, str) or not reason.strip():
            return jsonify({"error": "Begründung angeben"}), 400
        override = WalkingBusOverride(date=date, is_active=not base[0], reason=reason.strip(),
                                      walking_bus_id=walking_bus_id)
        db.session.add(override)

    result = calendar_status(base, override)
    commit_bus_change(walking_bus_id)
    return jsonify(result)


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
    
    commit_bus_change(walking_bus_id)
    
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

def companion_data(person):
    return dict(id=person.id, name=person.name, position=person.position,
                is_substitute=person.is_substitute,
                **{day: getattr(person, day) for day in WEEKDAY_MAPPING.values()})


@bp.route("/api/companions")
@require_auth
def get_companions():
    """Get all companions for the current walking bus"""
    walking_bus_id = get_current_walking_bus_id()
    companions = Companion.query.filter_by(walking_bus_id=walking_bus_id)\
                               .order_by(Companion.position).all()
    
    return jsonify([companion_data(c) for c in companions])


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
    commit_bus_change(walking_bus_id)
    
    return jsonify(companion_data(companion))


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
    
    commit_bus_change(walking_bus_id)
    
    return jsonify(companion_data(companion))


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
    commit_bus_change(walking_bus_id)
    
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


def companion_schedule_days(bus_id, start, weeks):
    """Read the entire interval in batches, including exceptional bus days."""
    end = start + timedelta(days=7 * weeks - 1)
    schedule = WalkingBusSchedule.query.filter_by(walking_bus_id=bus_id).first()
    companions, custom, assignments = companion_plans(bus_id, start, end)
    overrides = {o.date: o for o in WalkingBusOverride.query.filter_by(walking_bus_id=bus_id)
                 .filter(WalkingBusOverride.date.between(start, end))}
    holidays = SchoolHoliday.query.filter(SchoolHoliday.start_date <= end,
                                          SchoolHoliday.end_date >= start).all()
    days = []
    for offset in range(7 * weeks):
        date = start + timedelta(days=offset)
        holiday = next((h for h in holidays if h.start_date <= date <= h.end_date), None)
        active, reason, kind = day_status(date, schedule, overrides.get(date), holiday)
        reason = {'NO_SCHEDULE': 'Keine Planung', 'INACTIVE_WEEKDAY': 'Kein Bus',
                  'WEEKEND': 'Wochenende'}.get(kind, reason)
        days.append(dict(
            date=date.isoformat(), weekday=date.strftime('%A'), isActive=active, reasonType=kind,
            reasonInfo=None if active else dict(reason=reason, reasonType=kind),
            companions=scheduled_companions(date, companions, custom, assignments) if active else []
        ))
    return days, schedule, companions, custom


@bp.route("/api/companions/schedule/overview")
@require_auth
def get_companion_schedule_overview():
    """Preserve the list response for older clients."""
    today = get_current_date()
    start = today - timedelta(days=today.weekday())
    days, schedule, _, _ = companion_schedule_days(get_current_walking_bus_id(), start, 4)
    if not schedule:
        return jsonify(error="Keine Walking Bus Planung gefunden"), 404
    return jsonify(days)


@bp.route("/api/companions/roster")
@require_auth
def get_companion_roster():
    bus_id = get_current_walking_bus_id()
    today = get_current_date()
    start = today - timedelta(days=today.weekday())
    try:
        weeks = int(request.args.get('weeks', 4))
        if 'start' in request.args:
            start = datetime.strptime(request.args['start'], '%Y-%m-%d').date()
        if not 1 <= weeks <= 12 or start.weekday() != 0:
            raise ValueError
        next_start = start + timedelta(weeks=weeks)
    except (ValueError, OverflowError):
        return jsonify(error="Bitte einen Montag und 1 bis 12 Wochen pro Abruf angeben."), 400

    days, schedule, companions, custom = companion_schedule_days(bus_id, start, weeks)
    result = dict(days=days, nextStart=next_start.isoformat(), today=today.isoformat())
    if 'start' not in request.args:
        # Only the initial page needs the settings and management cards.
        result.update(
            activeWeekdays=[name for name in WEEKDAY_MAPPING.values() if getattr(schedule, name, False)],
            minCompanions=db.session.get(WalkingBus, bus_id).min_companions or 0,
            companions=[dict(companion_data(c), customSchedules=[
                dict(id=p.id, weekday=p.weekday, interval_weeks=p.interval_weeks)
                for p in custom.get(c.id, ())
            ]) for c in companions]
        )
    return jsonify(result)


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
    
    commit_bus_change(walking_bus_id)
    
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
    commit_bus_change(walking_bus_id)
    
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
    commit_bus_change(walking_bus_id)
    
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
    commit_bus_change(walking_bus_id)
    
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
    
    commit_bus_change(walking_bus_id)
    
    return jsonify({"success": True})

