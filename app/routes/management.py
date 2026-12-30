"""Interne Verwaltung mit eigener Anmeldung, unabhängig vom Bus und der PWA."""

import os
from functools import wraps
from secrets import compare_digest

from flask import current_app, jsonify, redirect, render_template, request, url_for
from itsdangerous import BadSignature, TimestampSigner

from . import bp


COOKIE = '__Host-walkingbus-admin'
LIFETIME = 30 * 24 * 60 * 60

TOOLS = (
    ('main.list_auth_tokens', 'key', 'Zugänge', 'Anmeldetokens prüfen und deaktivieren'),
    ('main.subscription_overview', 'bell', 'Push-Abos', 'Geräte, Versandprotokoll und Rundnachrichten'),
    ('main.scheduler_view', 'clock', 'Zeitplan', 'Wetter, Ferien, Bereinigung und Erinnerungen'),
    ('main.weather', 'cloud-sun', 'Wetter', 'Prognosen und Berechnungen je Buslinie'),
    ('main.weather_database', 'database', 'Wetterdatenbank', 'Gespeicherte Messwerte und Vorhersagen'),
)


def admin_signer(password):
    # Passwortwechsel beendet auch bestehende Admin-Anmeldungen.
    return TimestampSigner(current_app.secret_key, salt='walkingbus.management:' + password)


def signed_in():
    password = os.environ.get('ADMIN_PASSWORD')
    cookie = request.cookies.get(COOKIE)
    if not password or not password.strip() or not cookie:
        return False
    try:
        return admin_signer(password).unsign(cookie, max_age=LIFETIME) == b'admin'
    except BadSignature:
        return False


def require_admin(view):
    @wraps(view)
    def protected(*args, **kwargs):
        api = request.path.startswith('/api/')
        if not signed_in():
            if api:
                return jsonify(error='Bitte erneut als Administrator anmelden.'), 401
            return redirect(url_for('main.management'))
        if api and request.method not in ('GET', 'HEAD') and request.headers.get('X-WB-Admin') != '1':
            return jsonify(error='Ungültige Admin-Anfrage.'), 403
        return view(*args, **kwargs)
    return protected


@bp.get('/verwaltung')
def legacy_management():
    return redirect(url_for('main.management'))


# Auch bereits geöffnete Anmeldeformulare bleiben beim Update gültig.
@bp.post('/verwaltung')
@bp.route('/admin', methods=['GET', 'POST'])
def management():
    password = os.environ.get('ADMIN_PASSWORD')
    if not password or not password.strip():
        return render_template('management.html', disabled=True), 503
    if signed_in():
        return render_template('management.html', tools=TOOLS)
    if request.method == 'POST':
        if not compare_digest(request.form.get('password', '').encode(), password.encode()):
            return render_template('management.html', failed=True), 401
        response = redirect(url_for('main.management'), code=303)
        response.set_cookie(COOKIE, admin_signer(password).sign(b'admin').decode(),
                            max_age=LIFETIME, secure=True, httponly=True, samesite='Strict')
        return response
    return render_template('management.html')


@bp.post('/verwaltung/abmelden')
@bp.post('/admin/abmelden')
def management_logout():
    response = redirect(url_for('main.management'), code=303)
    response.delete_cookie(COOKIE, secure=True, httponly=True, samesite='Strict')
    return response
