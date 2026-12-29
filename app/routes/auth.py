"""Anmeldung, Freigabelinks und Tokenverwaltung."""

from datetime import datetime

import jwt
from flask import current_app, jsonify, render_template, request, session, url_for

from ..auth import (
    LOCKOUT_TIME, MAX_ATTEMPTS, SECRET_KEY, TOKEN_VALIDITY_MINUTES, cleanup_expired_auth_tokens,
    cleanup_expired_tokens, cleanup_old_tokens, create_auth_token, current_credentials, generate_temp_token,
    get_active_temp_tokens, get_consistent_hash, get_remaining_lockout_time, is_ip_allowed,
    login_attempts, record_activity, record_attempt, require_auth, token_usable, valid_until,
)
from ..init_buses import init_walking_buses
from ..models import AuthToken, Participant, PushSubscription, TempToken, WalkingBus, db

from . import bp
from .management import require_admin
from .common import get_platform


@bp.route("/share")
def share():
    return render_template("share.html", login_link_validity_minutes=TOKEN_VALIDITY_MINUTES)


@bp.route("/api/temp-tokens")
@require_auth
def get_active_temp_tokens_route():
    """API endpoint that returns JSON response"""
    return jsonify(get_active_temp_tokens())


@bp.route("/api/generate-temp-token")
@require_auth
def generate_temp_token_route():
    return generate_temp_token()


@bp.route("/temp-login/<token>")
def temp_login_route(token):
    if request.headers.get('Accept') == 'application/json':
        temp_token = TempToken.query.get(token)

        if (not temp_token or temp_token.is_pwa_token or datetime.now() > temp_token.expiry
                or not current_credentials(temp_token.walking_bus_id, temp_token.bus_password_hash)):
            return jsonify({
                "success": False,
                "error": "Der Login-Link ist ungültig oder abgelaufen."
            }), 401

        # Regular share token flow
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
    return render_template('temp-login.html', hide_menu=True, title='Login-Link · Walking Bus')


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
@require_admin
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
@require_admin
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


@bp.route("/api/auth-token/<int:bus_id>/<identifier>", methods=["DELETE"])
@require_admin
def revoke_auth_token(bus_id, identifier):
    # Erneuerungen teilen sich die Kennung. Historische Tokens unverändert lassen.
    active = AuthToken.query.filter_by(walking_bus_id=bus_id, token_identifier=identifier,
                                       is_active=True).with_for_update().all()
    if not active:
        return jsonify(error='Dieser Zugang ist nicht mehr aktiv.'), 404
    for token in active:
        token.invalidate("Manually revoked")
    db.session.commit()
    return jsonify(success=True)


@bp.route('/api/check-auth-cookie', methods=['GET'])
def check_auth():
    token = request.cookies.get('auth_token')
    if not token:
        return jsonify({"authenticated": False})

    try:
        # Nur Validierung, kein neuer Token
        payload = jwt.decode(token, SECRET_KEY, algorithms=["HS256"])
        token_record = AuthToken.query.get(token)

        if not token_usable(token_record) or not current_credentials(
                payload.get('walking_bus_id'), payload.get('bus_password_hash')):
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

        if not token_usable(token_record) or not current_credentials(
                payload.get('walking_bus_id'), payload.get('bus_password_hash')):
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


@bp.route("/login", methods=["GET", "POST"])
def login():
    ip = request.remote_addr
    init_walking_buses()
    configured_bus_ids = current_app.config.get('CONFIGURED_BUS_IDS', [])
    buses = WalkingBus.query.filter(
        WalkingBus.id.in_(configured_bus_ids)
    ).order_by(WalkingBus.id).all()
    is_multi_bus = len(buses) > 1

    common_data = {
        'is_multi_bus': is_multi_bus,
        'buses': [{'id': bus.id, 'name': bus.name} for bus in buses],
        'selected_bus_id': None
    }

    if request.method == 'GET':
        return render_template('login.html', hide_menu=True, title='Anmelden · Walking Bus', **common_data)

    # Handle POST requests
    if not is_ip_allowed():
        remaining_minutes = get_remaining_lockout_time(ip)
        if remaining_minutes > 0:
            return jsonify({
                'success': False,
                'error': f"Zu viele Versuche. Bitte warte noch {remaining_minutes} Min.",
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

    bus = next((b for b in buses if not is_multi_bus or str(b.id) == selected_bus_id), None)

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
