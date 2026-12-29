from flask import request
from .logging_utils import WalkingBusFlask
from flask_sqlalchemy import SQLAlchemy
from flask_migrate import Migrate
from datetime import datetime, timedelta
import os
import pytz
import logging
import secrets
from logging.handlers import RotatingFileHandler
from zoneinfo import ZoneInfo
from redis import Redis
from redis.backoff import NoBackoff
from redis.retry import Retry
from pywebpush import webpush, WebPushException
import json
import base64
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from py_vapid import Vapid


db = SQLAlchemy()
migrate = Migrate()


# Define the application's timezone
DEFAULT_TIMEZONE = 'Europe/Berlin'
DEFAULT_REDIS_URL = 'redis://localhost:6379'
timezone_name = os.getenv('APP_TIMEZONE', DEFAULT_TIMEZONE)
redis_url = os.getenv('REDIS_URL', DEFAULT_REDIS_URL)
# Never hold up an already committed change for repeated Redis retries.
redis_client = Redis.from_url(redis_url, socket_connect_timeout=1, socket_timeout=2,
                              retry=Retry(NoBackoff(), 0), health_check_interval=30)

try:
    TIMEZONE = ZoneInfo(timezone_name)
except Exception:
    TIMEZONE = pytz.timezone(timezone_name)

# Centralized weekday mapping
WEEKDAY_MAPPING = {
    0: 'monday',
    1: 'tuesday',
    2: 'wednesday',
    3: 'thursday',
    4: 'friday',
    5: 'saturday',
    6: 'sunday'
}


def _public_key_bytes(vapid):
    return vapid.public_key.public_bytes(
        encoding=serialization.Encoding.X962,
        format=serialization.PublicFormat.UncompressedPoint
    )


def generate_vapid_keys():
    vapid = Vapid()
    vapid.generate_keys()
    private_key = vapid.private_key.private_bytes(
        encoding=serialization.Encoding.DER,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption()
    )
    return {
        "private_key": base64.urlsafe_b64encode(private_key).decode('ascii').rstrip('='),
        "public_key": base64.urlsafe_b64encode(_public_key_bytes(vapid)).decode('ascii').rstrip('=')
    }


def verify_vapid_keys(keys):
    try:
        # Wie pywebpush sowohl PKCS#8 (v2.01) als auch rohe VAPID-Schlüssel laden.
        vapid = Vapid.from_string(keys['private_key'])
        return (isinstance(vapid.private_key.curve, ec.SECP256R1)
                and _public_key_bytes(vapid) == base64.urlsafe_b64decode(keys['public_key'] + '=='))
    except (ValueError, KeyError, TypeError, AttributeError):
        return False


def get_or_generate_vapid_keys():
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    key_path = os.getenv('VAPID_KEY_STORAGE', os.path.join(base_dir, 'data', 'vapid_keys.json'))
    if os.path.exists(key_path):
        with open(key_path) as f:
            keys = json.load(f)
        if not verify_vapid_keys(keys):
            raise ValueError(f'Ungültiges VAPID-Schlüsselpaar in {key_path}. '
                             'Bitte die bisherige Schlüsseldatei aus dem Backup wiederherstellen.')
        return keys

    keys = generate_vapid_keys()
    os.makedirs(os.path.dirname(os.path.abspath(key_path)), exist_ok=True)
    with open(key_path, 'x') as f:
        json.dump(keys, f)
    logging.getLogger('vapid').info('Neue VAPID-Schlüssel gespeichert.')
    return keys


def get_current_time():
    """Get current time in application timezone"""
    return datetime.now(TIMEZONE)


def get_current_date():
    """Get current date in application timezone"""
    return get_current_time().date()


def create_app():
    app = WalkingBusFlask(__name__)

    # Security Configuration
    app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY') or secrets.token_hex(32)
    app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(days=365)
    app.config['SESSION_COOKIE_SECURE'] = True
    app.config['SESSION_COOKIE_HTTPONLY'] = True
    app.config['SESSION_COOKIE_SAMESITE'] = 'Strict'
    
    # Add bus configuration timestamp
    app.config['BUS_CONFIG_TIMESTAMP'] = datetime.now(TIMEZONE).timestamp()
    
    # Database Configuration
    database_url = os.getenv('DATABASE_URL', 'postgresql://walkingbus:password@localhost:5432/walkingbus')
    app.config['SQLALCHEMY_DATABASE_URI'] = database_url
    app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

    # Session validation middleware
    @app.before_request
    def validate_session():
        # Only check for PWA resources
        pwa_paths = {
            'manifest.json',
            'service-worker.js',
            'static/icons/',
            'static/manifest.json'
        }
        
        if any(path in request.path for path in pwa_paths) or \
           (request.endpoint and 'static' in request.endpoint):
            return None

    # Auth token capture middleware
    @app.after_request
    def capture_auth_token(response):
        if 'X-Auth-Token' in response.headers:
            response.headers['Access-Control-Expose-Headers'] = 'X-Auth-Token'
        return response

    # Configure logging
    if not app.debug:
        if not os.path.exists('logs'):
            os.mkdir('logs')
        
        file_handler = RotatingFileHandler('logs/walking_bus.log', maxBytes=10240, backupCount=10)
        file_handler.setFormatter(logging.Formatter(
            '%(asctime)s %(levelname)s: %(message)s [in %(pathname)s:%(lineno)d]'
        ))
        file_handler.setLevel(logging.INFO)
        
        console_handler = logging.StreamHandler()
        console_handler.setLevel(logging.INFO)
        console_formatter = logging.Formatter('%(asctime)s - %(name)s - %(levelname)s - %(message)s')
        console_handler.setFormatter(console_formatter)
        
        app.logger.addHandler(file_handler)
        app.logger.addHandler(console_handler)
        app.logger.setLevel(logging.INFO)
        app.logger.info('Walking Bus startup')

    # Initialize extensions
    db.init_app(app)
    migrate.init_app(app, db)

    # Register blueprints
    from .routes import bp
    app.register_blueprint(bp)

    # Add VAPID public key to app config for frontend access
    from .services.push_service import VAPID_CONFIG
    app.config['VAPID_PUBLIC_KEY'] = VAPID_CONFIG['public_key']
    app.config['VAPID_EMAIL'] = os.getenv('VAPID_EMAIL', 'default@example.com')

    # Add assetlinks fingerprint setup
    if os.environ.get('SHA256_FINGERPRINT'):
        assetlinks_path = os.path.join(app.root_path, '.well-known/assetlinks.json')
        with open(assetlinks_path, 'r') as f:
            data = json.load(f)
            
        data[0]['target']['sha256_cert_fingerprints'] = [os.environ.get('SHA256_FINGERPRINT')]
        
        with open(assetlinks_path, 'w') as f:
            json.dump(data, f, indent=2)
            
        app.logger.info('Updated assetlinks.json with fingerprint')

    return app