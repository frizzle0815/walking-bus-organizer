"""Push-Abos, Testnachrichten und Versandübersicht."""

import json
from datetime import datetime, timedelta
from uuid import uuid4

from flask import current_app, jsonify, render_template, request, session
from redis.exceptions import RedisError

from .. import get_current_time, redis_client
from ..auth import require_auth, token_usable
from ..models import (
    AuthToken, Participant, PushNotificationLog, PushSubscription, Station, WalkingBus, db,
)
from ..services.push_service import PushService

from . import bp
from .management import require_admin
from .common import get_current_walking_bus_id, get_platform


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


@bp.route("/subscriptions")
@require_admin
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

            details = log.notification_data or {}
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
        # Kinder ohne Station fehlen in der Auswahl. Bestehende Erinnerungen
        # bleiben bis zur nächsten Zuordnung beim selben Benutzer gespeichert.
        previous = current.participant_ids if current else []
        stations = dict(db.session.query(Participant.id, Participant.station_id).filter(
            Participant.walking_bus_id == walking_bus_id,
            Participant.id.in_(set(previous).union(participant_ids))
        ).all())
        if any(pid not in stations or (stations[pid] is None and pid not in previous)
               for pid in participant_ids):
            return jsonify(error="Ungültige Teilnehmer"), 400
        participant_ids.extend(pid for pid in previous
                               if pid in stations and stations[pid] is None and pid not in participant_ids)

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
        # Der Hintergrundabgleich des Push-Workers braucht keine Namen.
        paused = []
        if request.args.get('details') == '1':
            paused = [name for name, in db.session.query(Participant.name).filter(
                Participant.walking_bus_id == walking_bus_id, Participant.station_id.is_(None),
                Participant.id.in_(subscription.participant_ids)
            )]
        return jsonify({
            'withoutStation': paused,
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

    if request.json.get('user_initiated'):
        return jsonify(error='Bitte die Verwaltung verwenden.'), 403
    WalkingBus.query.filter_by(id=walking_bus_id).with_for_update().one()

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
        Participant.station_id.is_not(None),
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
        'participant_ids': [person.id for person in participants],
        'token_identifier': identifier
    }

    # Store in Redis for scheduler
    job_key = f'test_notification:{walking_bus_id}:{uuid4()}'
    try:
        redis_client.setex(job_key, 300, json.dumps(job_data))
        listeners = redis_client.publish('test_notification_requests', json.dumps({
            'type': 'new_test_notification', 'job_key': job_key
        }))
    except (RedisError, OSError):
        current_app.logger.warning("Redis für Testbenachrichtigung nicht erreichbar")
        return jsonify(error="Scheduler nicht erreichbar"), 503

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


@bp.delete('/api/verwaltung/abos/<int:subscription_id>')
@require_admin
def remove_paused_subscription(subscription_id):
    sub = PushSubscription.query.filter_by(id=subscription_id).with_for_update().first_or_404()
    if sub.is_active:
        return jsonify(error='Das Gerät ist wieder aktiv.'), 409
    db.session.delete(sub)
    db.session.commit()
    return jsonify(success=True)


@bp.route('/api/notifications/broadcast', methods=['POST'])
@require_admin
def broadcast_notification():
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

    if target_bus_id == 'all':
        buses = WalkingBus.query.all()
    elif type(target_bus_id) is int:
        buses = [WalkingBus.query.filter_by(id=target_bus_id).first_or_404()]
    else:
        return jsonify(error='Bitte die Empfänger auswählen.'), 400
    for bus in buses:
        push_service = PushService(bus.id)
        for subscription in push_service.get_subscriptions():
            success, error, _ = push_service.send_notification(subscription, notification_data)
            results.append({'success': success, 'error': error})

    return jsonify(status='success', results=results)
