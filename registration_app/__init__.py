import os
import secrets
from pathlib import Path

from app import db
from app.logging_utils import WalkingBusFlask


def create_app(config=None):
    app = WalkingBusFlask(__name__)
    app.debug = False
    # Dieselben lokal gebündelten Bibliotheken, Icons und Schriften wie die Haupt-App.
    app.static_folder = str(Path(__file__).resolve().parents[1] / 'app' / 'static')
    app.config.update(
        SECRET_KEY=os.getenv('SECRET_KEY') or secrets.token_hex(32),
        SQLALCHEMY_DATABASE_URI=os.getenv('DATABASE_URL', 'postgresql://walkingbus:password@localhost:5432/walkingbus'),
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
        MAX_CONTENT_LENGTH=128 * 1024,
        SESSION_COOKIE_NAME='wb_registration',
        SESSION_COOKIE_SECURE=os.getenv('REGISTRATION_COOKIE_SECURE', 'true').lower() == 'true',
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE='Strict',
        PERMANENT_SESSION_LIFETIME=3600,
        SESSION_REFRESH_EACH_REQUEST=False,
    )
    if config:
        app.config.update(config)
    db.init_app(app)

    from .routes import bp
    app.register_blueprint(bp)

    @app.after_request
    def registration_headers(response):
        from flask import request
        response.headers['Referrer-Policy'] = 'strict-origin-when-cross-origin'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['X-Frame-Options'] = 'DENY'
        response.headers['Content-Security-Policy'] = (
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: https://tile.openstreetmap.org; font-src 'self'; "
            "connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
        )
        if request.endpoint != 'static':
            response.headers['Cache-Control'] = 'no-store'
        return response

    return app
