"""Installation, Manifest, Service Worker und automatische PWA-Anmeldung."""

import json
import os
from datetime import datetime, timedelta

from flask import (
    Response, current_app, jsonify, redirect, render_template, request, send_from_directory,
    session, url_for,
)
from sqlalchemy.exc import SQLAlchemyError

from .. import get_current_time
from ..auth import (
    cleanup_expired_auth_tokens, cleanup_expired_tokens, create_auth_token, current_credentials,
    require_auth, token_usable, valid_login_token,
)
from ..logging_utils import log_failure
from ..models import AuthToken, TempToken, db

from . import bp


@bp.route('/favicon.ico')
def favicon():
    return send_from_directory('static/icons', 'walkbus-192.png')


@bp.route("/api/pwa-status", methods=["POST"])
@require_auth
def update_pwa_status():
    data = request.get_json()
    is_installed = data.get('is_installed', False)
    user_agent = data.get('user_agent')

    # Get current token
    token = request.cookies.get('auth_token')
    auth_token = AuthToken.query.filter_by(id=token).first_or_404()

    status_changed = auth_token.is_pwa_installed != is_installed
    agent_changed = auth_token.client_info != user_agent

    # Update token information
    if status_changed or agent_changed:
        auth_token.is_pwa_installed = is_installed
        auth_token.client_info = user_agent
        auth_token.pwa_status_updated_at = get_current_time()
        db.session.commit()

        current_app.logger.info("PWA status updated")

    return jsonify({"success": True})


@bp.route('/static/service-worker.js')
def service_worker():
    return send_from_directory('static', 'service-worker.js')


def get_base_manifest():
    manifest_path = os.path.join(current_app.static_folder, 'manifest.json')
    with open(manifest_path, 'r') as f:
        return json.load(f)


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
    browser_token = request.get_json().get('browser_token')
    if not isinstance(browser_token, str) or not 1 <= len(browser_token) <= 10:
        return jsonify(error="Ungültige Installationskennung"), 400

    # Nach erneuter Anmeldung kann der Browser dieselbe Installationskennung behalten.
    setup = TempToken.query.filter_by(id=browser_token).with_for_update().first()
    if setup and not setup.is_pwa_token:
        return jsonify(error="Kennung bereits vergeben"), 409
    record = db.session.get(AuthToken, session['auth_token'])
    if not token_usable(record):
        return jsonify(error="Bitte erneut anmelden."), 401
    if not setup:
        setup = TempToken(id=browser_token, is_pwa_token=True)
    setup.walking_bus_name = record.walking_bus.name
    setup.walking_bus_id = record.walking_bus_id
    setup.created_by = record.walking_bus_id
    setup.bus_password_hash = session['bus_password_hash']
    setup.token_identifier = record.token_identifier
    setup.expiry = datetime.now() + timedelta(minutes=5)
    db.session.add(setup)
    db.session.commit()
    return jsonify(success=True)


@bp.route("/pwa-login/<token>")
def pwa_login_route(token):
    if request.headers.get('Accept') != 'application/json':
        # Die Start-URL bleibt auch nach Einlösen des Installationslinks bestehen.
        try:
            if valid_login_token(request.cookies.get('auth_token')):
                return redirect(url_for('main.index'))
        except SQLAlchemyError as error:
            db.session.rollback()
            log_failure(current_app.logger, 'PWA-Schnellstart fehlgeschlagen', error)

        # Erst die lokale Sicherung prüfen, dann ggf. den Link per JSON einlösen.
        return render_template('pwa-login.html', hide_menu=True, title='Walking Bus')

    cleanup_expired_tokens()
    cleanup_expired_auth_tokens()
    temp_token = TempToken.query.filter_by(id=token, is_pwa_token=True).with_for_update().first()
    if not temp_token:
        return jsonify(success=False, error="Ungültiger PWA Login Token"), 401

    old_token = AuthToken.query.filter_by(
        walking_bus_id=temp_token.walking_bus_id,
        token_identifier=temp_token.token_identifier,
        is_active=True
    ).with_for_update().first()
    if (temp_token.expiry <= datetime.now() or not token_usable(old_token)
            or not current_credentials(temp_token.walking_bus_id, temp_token.bus_password_hash)):
        db.session.delete(temp_token)
        db.session.commit()
        return jsonify(success=False, error="Bitte erneut anmelden."), 401

    # Create new token with PWA installation info
    client_info = (
        f"PWA Installation | "
        f"Previous Token: {old_token.token_identifier[:8]}... | "
        f"User-Agent: {request.headers.get('User-Agent', 'Unknown')}"
    )

    auth_result = create_auth_token(
        temp_token.walking_bus_id,
        temp_token.bus_password_hash,
        client_info=client_info,
        existing_token_identifier=temp_token.token_identifier, commit=False
    )

    # Set up token renewal relationships
    new_token_record = db.session.get(AuthToken, auth_result['token'])
    old_token.renewed_to = auth_result['token']
    new_token_record.renewed_from = old_token.id
    new_token_record.is_pwa_installed = True

    # Invalidate old token and clean up
    old_token.invalidate("Renewed for PWA installation")
    db.session.delete(temp_token)
    db.session.commit()

    # Set up session
    session['walking_bus_id'] = temp_token.walking_bus_id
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
