import hmac
import os
import secrets
from functools import wraps

from flask import jsonify, request, session


def is_admin():
    return session.get('registration_admin') is True and bool(os.getenv('ADMIN_PASSWORD', '').strip())


def login_admin(password):
    expected = os.getenv('ADMIN_PASSWORD', '')
    if not expected.strip() or not isinstance(password, str):
        return False
    if not hmac.compare_digest(password.encode(), expected.encode()):
        return False
    session.clear()
    session['registration_admin'] = True
    session['registration_csrf'] = secrets.token_urlsafe(32)
    session.permanent = True
    return True


def logout_admin():
    session.clear()


def csrf_token():
    return session.get('registration_csrf', '') if is_admin() else ''


def require_admin(func):
    @wraps(func)
    def decorated(*args, **kwargs):
        if not is_admin():
            return jsonify({'error': 'Bitte zuerst als Organisator anmelden.'}), 403
        if request.method not in ('GET', 'HEAD', 'OPTIONS'):
            supplied = request.headers.get('X-CSRF-Token', '')
            if not supplied or not hmac.compare_digest(supplied.encode(), csrf_token().encode()):
                return jsonify({'error': 'Sitzung abgelaufen. Bitte die Seite neu laden.'}), 403
        return func(*args, **kwargs)
    return decorated
