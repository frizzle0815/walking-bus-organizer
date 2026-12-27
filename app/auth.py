from functools import wraps
from flask import request, jsonify, current_app, session, url_for
from datetime import datetime, timedelta
from collections import defaultdict
from hashlib import sha256
from math import ceil
from . import db
from .models import TempToken, AuthToken
import jwt
import os
import qrcode
import io
import base64
import secrets
import string
from . import get_current_time
from sqlalchemy import func, or_

# JWT Configuration
SECRET_KEY = os.getenv('SECRET_KEY', 'dev-secret-key')

# Brute Force Protection Configuration
login_attempts = defaultdict(list)
MAX_ATTEMPTS = 5
LOCKOUT_TIME = timedelta(minutes=30)


def is_ip_allowed():
    ip = request.remote_addr
    now = datetime.now()
    
    # Remove old attempts
    login_attempts[ip] = [attempt for attempt in login_attempts[ip]
                         if now - attempt < LOCKOUT_TIME]
    
    # Check if too many attempts
    if len(login_attempts[ip]) >= MAX_ATTEMPTS:
        newest_attempt = max(login_attempts[ip])
        lockout_end = newest_attempt + LOCKOUT_TIME
        
        current_app.logger.info(
            f"IP {ip} locked out due to too many attempts. "
            f"Next attempt allowed after: {lockout_end.strftime('%H:%M:%S')}"
        )
        return False
    return True


def record_attempt():
    """
    Records a failed login attempt only if the IP is not currently locked out
    """
    ip = request.remote_addr
    if is_ip_allowed():  # Only record if not currently locked out
        login_attempts[ip].append(datetime.now())
        
        # Log the failed attempt
        current_app.logger.info(
            f"Failed login attempt from IP: {ip}. "
            f"Total attempts: {len(login_attempts[ip])}"
        )


def get_remaining_lockout_time(ip):
    """
    Calculate the remaining lockout time for a given IP address
    Returns remaining minutes rounded up to the next full minute
    """
    now = datetime.now()
    if ip in login_attempts and login_attempts[ip]:
        newest_attempt = max(login_attempts[ip])
        lockout_end = newest_attempt + LOCKOUT_TIME
        if now < lockout_end:
            remaining = lockout_end - now
            return ceil(remaining.total_seconds() / 60)
    return 0


def get_consistent_hash(text):
    """
    Creates a consistent SHA-256 hash for the given text
    Returns a hex string representation of the hash
    """
    return sha256(str(text).encode()).hexdigest()


def positive_days(key, default):
    days = int(os.getenv(key, default))
    if days < 1:
        raise ValueError(f"{key} must be a positive number of days")
    return timedelta(days=days)


INACTIVITY = positive_days("AUTH_TOKEN_INACTIVITY_DAYS", 45)
RETENTION = positive_days("AUTH_TOKEN_RETENTION_DAYS", 90)
TOKEN_LIFETIME = max(timedelta(days=60), INACTIVITY + timedelta(days=30))


def valid_until(record):
    return min(record.expires_at, (record.last_used or record.created_at) + INACTIVITY)


def token_usable(record):
    return record and record.is_active and valid_until(record) > datetime.now()


def create_auth_token(walking_bus_id, walking_bus_name, bus_password_hash, client_info=None, existing_token_identifier=None, *, commit=True):
    token_identifier = existing_token_identifier or secrets.token_hex(32)
    current_time = get_current_time()
    exp_time = current_time + TOKEN_LIFETIME
    token_payload = {
        'exp': exp_time,
        'walking_bus_id': walking_bus_id,
        'walking_bus_name': walking_bus_name,
        'bus_password_hash': bus_password_hash,
        'token_identifier': token_identifier,
        'created_at': current_time.isoformat(),
        'type': 'pwa_auth'
    }
    auth_token = jwt.encode(token_payload, SECRET_KEY, algorithm='HS256')
    
    # Store token in database with full tracking info
    token_record = AuthToken(
        id=auth_token,
        walking_bus_id=walking_bus_id,
        token_identifier=token_identifier,
        expires_at=datetime.fromtimestamp(exp_time.timestamp()),
        is_active=True,
        client_info=client_info
    )

    try:
        db.session.add(token_record)
        if commit:
            db.session.commit()
        else:
            db.session.flush()
        current_app.logger.info(f"Token created successfully: {token_identifier}")
        return {
            'token': auth_token,
            'cookie_settings': {
                'key': 'auth_token',
                'value': auth_token,
                'max_age': int(TOKEN_LIFETIME.total_seconds()),
                'secure': True,
                'httponly': True,
                'samesite': 'Strict'
            }
        }
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Token creation failed: {str(e)}")
        raise


def record_activity(token):
    # Serialize simultaneous foreground events from multiple tabs.
    record = AuthToken.query.filter_by(id=token).populate_existing().with_for_update().first()
    if not token_usable(record):
        return jsonify({"error": "Token expired", "redirect": True}), 401

    now = datetime.now()
    if record.expires_at > now + INACTIVITY:
        record.last_used = now
        db.session.commit()
        return jsonify(success=True)

    payload = jwt.decode(token, SECRET_KEY, algorithms=["HS256"])
    result = renew_auth_token(token, payload)
    session['auth_token'] = result['token']
    response = jsonify(success=True, new_auth_token=result['token'])
    response.set_cookie(**result['cookie_settings'])
    return response


def renew_auth_token(old_token, verified_payload):
    """
    Creates new token and handles renewal chain
    Returns:
        dict containing new token and cookie settings
    """
    # Get old token record to preserve client_info
    old_token_record = AuthToken.query.get(old_token)
    
    # Create new token with extended expiration and same token_identifier
    auth_result = create_auth_token(
        verified_payload['walking_bus_id'],
        verified_payload['walking_bus_name'],
        verified_payload['bus_password_hash'],
        client_info=old_token_record.client_info if old_token_record else None,
        existing_token_identifier=verified_payload['token_identifier'], commit=False
    )
    
    # Update token chain
    new_token_record = AuthToken.query.get(auth_result['token'])
    
    new_token_record.is_pwa_installed = old_token_record.is_pwa_installed
    new_token_record.pwa_status_updated_at = old_token_record.pwa_status_updated_at
    old_token_record.renewed_to = auth_result['token']
    new_token_record.renewed_from = old_token
    
    # Invalidate old token
    old_token_record.invalidate("Renewed with new token")
    
    db.session.commit()
    return auth_result


def invalidate_all_tokens_for_bus(walking_bus_id, reason="Password changed"):
    """Invalidate all active tokens for a specific walking bus"""
    current_time = get_current_time()
    active_tokens = AuthToken.query.filter_by(
        walking_bus_id=walking_bus_id,
        is_active=True
    ).all()
    
    for token in active_tokens:
        token.invalidated_at = current_time
        token.invalidate(reason)
    
    db.session.commit()


def require_auth(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        current_app.logger.info("[AUTH] Starting authentication check")
        
        # 1. Check cookie first (new primary method)
        token = request.cookies.get('auth_token')
        
        # 2. Check Authorization header
        if not token:
            token = request.headers.get('Authorization', '').replace('Bearer ', '')

        # 3. Check session as fallback (legacy support, temporary solution for smooth transition from v1.02b)
        if not token and 'auth_token' in session:
            token = session['auth_token']
            current_app.logger.info("[AUTH] Using legacy token from session")
            
        if not token:
            current_app.logger.warning("[AUTH] No token found in cookies or headers")
            return jsonify({"error": "No token provided", "redirect": True}), 401

        try:
            current_app.logger.debug(f"[AUTH] Verifying token: {token[:10]}...")
            payload = jwt.decode(token, SECRET_KEY, algorithms=["HS256"])
            current_app.logger.info("[AUTH] Token signature verified successfully")

            # Database verification
            token_record = AuthToken.query.get(token)
            if not token_usable(token_record):
                current_app.logger.warning(f"[AUTH] Token invalid or inactive. Record exists: {bool(token_record)}")
                return jsonify({"error": "Token invalid or revoked", "redirect": True}), 401

            # Walking bus verification
            walking_bus_id = payload.get('walking_bus_id')
            token_identifier = payload.get('token_identifier')
            buses_env = os.environ.get('WALKING_BUSES', '').strip()
            
            current_app.logger.info(f"[AUTH] Processing walking bus ID: {walking_bus_id}")

            if buses_env:
                current_app.logger.debug("[AUTH] Multi-bus mode detected")
                bus_configs = dict(
                    (int(b.split(':')[0]), get_consistent_hash(b.split(':')[2]))
                    for b in buses_env.split(',')
                    if len(b.split(':')) == 3
                )

                if walking_bus_id not in bus_configs:
                    current_app.logger.error(f"[AUTH] Invalid bus ID: {walking_bus_id}")
                    invalidate_all_tokens_for_bus(walking_bus_id, "Invalid bus ID")
                    return jsonify({"error": "Invalid bus ID", "redirect": True}), 401

                if payload.get('bus_password_hash') != bus_configs[walking_bus_id]:
                    current_app.logger.warning("[AUTH] Password hash mismatch detected")
                    invalidate_all_tokens_for_bus(walking_bus_id, "Password changed")
                    return jsonify({
                        "error": "Password changed",
                        "code": "PASSWORD_CHANGED",
                        "redirect": True
                    }), 401

                if token_identifier != token_record.token_identifier:
                    current_app.logger.warning("[AUTH] Token identifier mismatch")
                    token_record.invalidate("Token identifier mismatch")
                    db.session.commit()
                    return jsonify({"error": "Invalid token", "redirect": True}), 401

            # Only explicit foreground activity updates last_used.
            current_app.logger.info("[AUTH] Updating session and token information")
            session.update({
                'auth_token': token,
                'walking_bus_id': walking_bus_id,
                'walking_bus_name': payload.get('walking_bus_name'),
                'bus_password_hash': payload.get('bus_password_hash'),
                'token_identifier': token_identifier
            })
            
            db.session.commit()
            current_app.logger.info("[AUTH] Authentication successful")

        except jwt.ExpiredSignatureError:
            current_app.logger.warning("[AUTH] Token expired")
            return jsonify({"error": "Token expired", "redirect": True}), 401

        except jwt.InvalidTokenError:
            current_app.logger.warning("[AUTH] Invalid token structure or signature")
            return jsonify({"error": "Invalid token", "redirect": True}), 401

        except Exception as e:
            current_app.logger.error(f"[AUTH] Unexpected error during authentication: {str(e)}", exc_info=True)
            db.session.rollback()
            return jsonify(error="Authentication temporarily unavailable"), 503

        return f(*args, **kwargs)

    return decorated_function




# Configuration constants
MAX_TEMP_TOKENS = 3
TOKEN_VALIDITY_MINUTES = int(os.getenv('LOGIN_LINK_VALIDITY_MINUTES', 60))
TOKEN_LENGTH = 10


def generate_short_token(length=TOKEN_LENGTH):
    """Generate a random token of specified length"""
    alphabet = string.ascii_letters + string.digits
    while True:
        token = ''.join(secrets.choice(alphabet) for _ in range(length))
        # Check database for uniqueness instead of temp_tokens
        if not TempToken.query.get(token):
            return token


def generate_temp_token():
    """Generate a temporary token for sharing"""
    cleanup_expired_tokens()
    
    # Check existing tokens count for current walking bus
    current_tokens = TempToken.query.filter(
        TempToken.walking_bus_id == session['walking_bus_id'],
        TempToken.expiry > datetime.now(),
        TempToken.is_pwa_token == False
    ).count()
    
    if current_tokens >= MAX_TEMP_TOKENS:
        return jsonify({
            "error": f"Die maximale Anzahl von {MAX_TEMP_TOKENS} temporären Links wurde erreicht."
        }), 400
    
    token = generate_short_token()
    expiry_time = datetime.now() + timedelta(minutes=TOKEN_VALIDITY_MINUTES)
    
    # Create new token in database
    new_token = TempToken(
        id=token,
        expiry=expiry_time,
        walking_bus_id=session['walking_bus_id'],
        walking_bus_name=session['walking_bus_name'],
        bus_password_hash=session['bus_password_hash'],
        created_by=session['walking_bus_id']
    )
    db.session.add(new_token)
    db.session.commit()
    
    # Generate share URL and QR code
    share_url = url_for('main.temp_login_route', token=token, _external=True)
    qr = qrcode.QRCode(version=1, box_size=10, border=5)
    qr.add_data(share_url)
    qr.make(fit=True)
    qr_img = qr.make_image(fill_color="black", back_color="white")
    
    buffered = io.BytesIO()
    qr_img.save(buffered, format="PNG")
    qr_code_base64 = base64.b64encode(buffered.getvalue()).decode()
    
    return jsonify({
        'token': token,
        'share_url': share_url,
        'qr_code': qr_code_base64,
        'expires_in': TOKEN_VALIDITY_MINUTES
    })


def get_active_temp_tokens():
    """Get all active temporary tokens with remaining validity time"""
    cleanup_expired_tokens()
    current_time = datetime.now()
    
    tokens = TempToken.query.filter(
        TempToken.walking_bus_id == session['walking_bus_id'],
        TempToken.expiry > current_time,
        TempToken.is_pwa_token == False  # Only get share tokens
    ).all()
    
    active_tokens = []
    for token in tokens:
        remaining_time = (token.expiry - current_time).total_seconds() / 60
        url = url_for('main.temp_login_route', token=token.id, _external=True)
        
        qr = qrcode.QRCode(version=1, box_size=10, border=5)
        qr.add_data(url)
        qr.make(fit=True)
        qr_img = qr.make_image(fill_color="black", back_color="white")
        
        buffered = io.BytesIO()
        qr_img.save(buffered, format="PNG")
        qr_code_base64 = base64.b64encode(buffered.getvalue()).decode()
        
        active_tokens.append({
            'token': token.id,
            'url': url,
            'remaining_minutes': int(remaining_time),
            'created_at': token.created_at,
            'qr_code': qr_code_base64
        })
    
    # Return dictionary instead of jsonify response
    return {
        'tokens': sorted(active_tokens, key=lambda x: x['remaining_minutes'], reverse=True),
        'count': len(tokens),
        'max': MAX_TEMP_TOKENS
    }


def temp_login(token):
    try:
        token_data = TempToken.query.get(token)
        if not token_data:
            return jsonify({"error": "Ungültiger Login Link"}), 401
        
        if datetime.now() > token_data.expiry:
            db.session.delete(token_data)
            db.session.commit()
            return jsonify({"error": "Der Login Link ist bereits abgelaufen"}), 401
        
        # Get user agent info from request
        user_agent = request.headers.get('User-Agent', 'Unknown')
        
        # Create detailed client info string
        client_info = f"Created from temp token: {token} | User-Agent: {user_agent}"
        
        # Create proper auth token with database record
        auth_result = create_auth_token(
            walking_bus_id=token_data.walking_bus_id,
            walking_bus_name=token_data.walking_bus_name,
            bus_password_hash=token_data.bus_password_hash,
            client_info=client_info
        )
        
        response = jsonify({
            "success": True,
            "auth_token": auth_result['token'],
            "redirect_url": "/"
        })
        
        # Set cookie with auth token
        cookie_settings = auth_result['cookie_settings']
        response.set_cookie(**cookie_settings)
        
        return response
        
    except Exception as e:
        current_app.logger.error(f"[TEMP-TOKEN] Temp login error: {str(e)}")
        return jsonify({"error": "Ungültiger Login Link"}), 401


# Temp Token 
def cleanup_expired_tokens():
    """Remove expired temporary tokens from database"""
    deleted = TempToken.query.filter(TempToken.expiry <= datetime.now()).delete()
    db.session.commit()
    return deleted


# Permanent Token 
def cleanup_old_tokens():
    now = datetime.now()
    # Legacy rows without an invalidation date get the full retention period.
    AuthToken.query.filter_by(is_active=False, invalidated_at=None).update(
        {AuthToken.invalidated_at: now}, synchronize_session=False
    )
    cutoff = now - RETENTION
    stale = AuthToken.query.filter(
        AuthToken.is_active.is_(False), AuthToken.invalidated_at <= cutoff
    )
    ids = stale.with_entities(AuthToken.id).statement
    # Both links are foreign keys. Keep surviving sessions intact.
    for link in (AuthToken.renewed_from, AuthToken.renewed_to):
        AuthToken.query.filter(link.in_(ids)).update({link: None}, synchronize_session=False)
    deleted = stale.delete(synchronize_session=False)
    db.session.commit()
    return deleted


def cleanup_expired_auth_tokens():
    now = datetime.now()
    inactive = func.coalesce(AuthToken.last_used, AuthToken.created_at) <= now - INACTIVITY
    count = AuthToken.query.filter(
        AuthToken.is_active.is_(True), or_(AuthToken.expires_at <= now, inactive)
    ).update({
        AuthToken.is_active: False,
        AuthToken.invalidated_at: now,
        AuthToken.invalidation_reason: "Expired or inactive",
    }, synchronize_session=False)
    db.session.commit()
    return count


def generate_pwa_temp_token(auth_token):
    cleanup_expired_tokens()

    # Get bus config from environment
    buses_env = os.environ.get('WALKING_BUSES', '').strip()
    bus_configs = dict(
        (int(b.split(':')[0]), get_consistent_hash(b.split(':')[2]))
        for b in buses_env.split(',')
        if len(b.split(':')) == 3
    )
    
    # Get hash for this bus
    bus_password_hash = bus_configs[auth_token.walking_bus_id]
    
    new_token = TempToken(
        id=generate_short_token(),
        expiry=datetime.now() + timedelta(minutes=5),
        walking_bus_id=auth_token.walking_bus_id,
        walking_bus_name=auth_token.walking_bus.name,
        bus_password_hash=bus_password_hash,  # From bus configs
        created_by=auth_token.walking_bus_id,
        is_pwa_token=True,
        token_identifier=auth_token.token_identifier
    )
    db.session.add(new_token)
    db.session.commit()
    return new_token.id
