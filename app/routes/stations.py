"""Verwaltung der Stationen und Stationsübersicht."""

from datetime import datetime, time as datetime_time

from flask import current_app, jsonify, render_template, request
from sqlalchemy.orm import selectinload

from .. import WEEKDAY_MAPPING, get_current_date
from ..auth import require_auth
from ..models import CalendarStatus, Participant, Station, db

from . import bp
from .calendar import check_walking_bus_day
from .common import commit_bus_change, get_current_walking_bus_id, lock_roster, valid_ids


@bp.route("/admin")
def admin():
    return render_template("admin.html")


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
