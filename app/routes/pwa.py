"""Installation, Manifest, Service Worker und automatische PWA-Anmeldung."""

import json
import os
from datetime import datetime, timedelta

import jwt
from flask import (
    Response, current_app, jsonify, render_template, request, send_from_directory, session,
    url_for,
)

from .. import get_current_time
from ..auth import (
    cleanup_expired_auth_tokens, cleanup_expired_tokens, create_auth_token, require_auth,
)
from ..models import AuthToken, TempToken, db

from . import bp


@bp.route('/favicon.ico')
def favicon():
    return send_from_directory('static/icons', 'favicon.ico')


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
