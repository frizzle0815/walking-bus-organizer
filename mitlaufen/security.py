"""Anmeldung per Passkey oder Passwort mit konfigurierbarer 2FA."""

import base64
import hashlib
import hmac
import io
from ipaddress import ip_address
import json
import re
import secrets
import pyotp
import qrcode
import webauthn as wa
from qrcode.image.pure import PyPNGImage
from webauthn.helpers.exceptions import WebAuthnException
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    ResidentKeyRequirement,
    PublicKeyCredentialDescriptor,
    UserVerificationRequirement,
)
from werkzeug.security import generate_password_hash, check_password_hash
from flask import abort, Blueprint, current_app, request, jsonify, g
from .models import db, Admin, Passkey, Ticket, Attempt, LoginPolicy, token, now

bp = Blueprint("security", __name__)
COOKIE = "__Host-mitlaufen"
PASSKEY_COOKIE = "__Host-mitlaufen-challenge"


def policy():
    # Änderungen und neue Passwort-Sitzungen in derselben Reihenfolge abwickeln.
    return db.session.get(LoginPolicy, 1, with_for_update=True)


def user_handle(admin):
    # Derselbe Handle wie bei bereits eingerichteten Passkeys.
    return hashlib.sha256(str(admin.id).encode()).digest()


def digest(value):
    return hmac.new(current_app.secret_key.encode(), value.encode(), "sha256").hexdigest()


def client_ip():
    peer = ip_address(request.remote_addr)
    trusted = current_app.config["TRUSTED_PROXIES"]
    for raw in reversed(request.access_route):
        if not any(peer in network for network in trusted):
            break
        try:
            peer = ip_address(raw.strip())
        except ValueError:
            break
    return str(peer)


def proxy_status():
    if current_app.config["PROXY_ERROR"]:
        return "Ungültige Proxy-Einstellung. Die App verwendet die direkte Verbindung. In Portainer nur Proxy-IP oder CIDR eintragen."
    forwarded = bool(request.headers.get("X-Forwarded-For"))
    if client_ip() != str(ip_address(request.remote_addr)):
        return ""
    if forwarded or current_app.config["TRUSTED_PROXIES"]:
        return "Keine nutzbare Weiterleitung der Besucher-IP erkannt. Proxy-Adresse und X-Forwarded-For prüfen. Mehrere Familien können sich ein Limit teilen."
    return None


def limit(kind, count=12, *, identity=None):
    bucket = digest(kind + ":" + (identity or client_ip()))
    if db.engine.dialect.name == "postgresql":
        # Auch bei gleichzeitigen Anfragen darf das Limit nicht überschritten werden.
        db.session.execute(db.select(db.func.pg_advisory_xact_lock(int(bucket[:15], 16))))
    if Attempt.query.filter(Attempt.bucket == bucket, Attempt.at > now() - 300).count() >= count:
        abort(429)
    db.session.add(Attempt(bucket=bucket))
    db.session.commit()


def invitation(name, admin=None):
    if admin:
        Ticket.query.filter_by(owner=admin.id).delete()
        from .mail import forget_account

        forget_account(admin.id)
        admin.keys = []
        admin.totp = admin.password = None
        admin.codes = []
        admin.active = True
    else:
        admin = Admin(name=name)
        db.session.add(admin)
    code = token()
    admin.invite = digest(code)
    admin.until = now() + 86400
    db.session.commit()
    return code


def authorize(stages=("full",)):
    t = Ticket.query.filter_by(id=digest(request.cookies.get(COOKIE, ""))).with_for_update().first()
    if not t or t.until <= now() or t.stage not in stages:
        abort(401)
    a = Admin.query.filter_by(id=t.owner, active=True).with_for_update().first()
    if not a or (t.stage == "setup" and (not a.invite or a.until <= now())):
        abort(401)
    return a, t


def fresh(t):
    if t.stage == "full" and t.verified < now() - 300:
        abort(403, "Bitte zur Sicherheit neu anmelden.")


def open_session(a, stage, extra=None, password=None):
    cookie = token()
    t = Ticket(
        id=digest(cookie),
        owner=a.id,
        stage=stage,
        password=password,
        verified=now() if stage == "full" else 0,
        until=now() + (8 * 3600 if stage == "full" else 300),
    )
    db.session.add(t)
    db.session.commit()
    response = jsonify(stage=stage, keys=bool(a.keys), totp=bool(a.totp), **(extra or {}))
    response.set_cookie(COOKIE, cookie, secure=True, httponly=True, samesite="Strict")
    return response


@bp.post("/api/login")
def login():
    limit("login")
    data = request.json
    pw = data.get("password")
    if not isinstance(pw, str) or len(pw) > 256:
        abort(400)
    if data.get("invite"):
        a = (
            Admin.query.filter_by(invite=digest(str(data["invite"])), active=True)
            .with_for_update()
            .first()
        )
        if not a or a.until <= now():
            abort(403, "Einladung ungültig oder abgelaufen.")
        if len(pw) < 12:
            abort(400, "Bitte mindestens 12 Zeichen wählen.")
        password = generate_password_hash(pw)
        if policy().require_2fa:
            return open_session(a, "setup", password=password)
        a.password = password
        a.invite = None
        Ticket.query.filter_by(owner=a.id).delete()
        return open_session(a, "full")
    a = Admin.query.filter_by(name=str(data.get("name")), active=True).with_for_update().first()
    if not a or not a.password or not check_password_hash(a.password, pw):
        abort(403, "Zugangsdaten prüfen.")
    return open_session(a, "login" if policy().require_2fa else "full")


@bp.post("/api/logout")
def logout():
    Ticket.query.filter_by(id=digest(request.cookies.get(COOKIE, ""))).delete()
    db.session.commit()
    response = jsonify(ok=True)
    for cookie in (COOKIE, PASSKEY_COOKIE):
        response.delete_cookie(cookie, secure=True, httponly=True, samesite="Strict")
    return response


def codes(a):
    values = [secrets.token_hex(8) for _ in range(8)]
    a.codes = [digest(x) for x in values]
    return values


def complete(a, t):
    if t.stage == "full":
        t.challenge = t.seed = None
        db.session.commit()
        return {"stage": "full"}
    extra = {}
    if t.stage == "setup":
        a.password = t.password
        a.invite = None
        extra["codes"] = codes(a)
        Ticket.query.filter_by(owner=a.id).delete()
    else:
        db.session.delete(t)
    return open_session(a, "full", extra)


def verification_args(credential, challenge):
    return dict(
        credential=credential,
        expected_challenge=wa.base64url_to_bytes(challenge),
        expected_rp_id=current_app.config["RP_ID"],
        expected_origin=current_app.config["ORIGIN"],
        require_user_verification=True,
    )


def verify_key(key, args):
    auth = wa.verify_authentication_response(
        **args, credential_public_key=key.public, credential_current_sign_count=key.counter
    )
    key.counter = auth.new_sign_count


@bp.post("/api/passkey/start")
def start_signin():
    limit("passkey-start", 30)
    options = wa.generate_authentication_options(
        rp_id=current_app.config["RP_ID"], user_verification=UserVerificationRequirement.REQUIRED
    )
    data = json.loads(wa.options_to_json(options))
    cookie = token()
    db.session.add(
        Ticket(id=digest(cookie), stage="passkey", until=now() + 120, challenge=data["challenge"])
    )
    db.session.commit()
    response = jsonify(data)
    response.set_cookie(
        PASSKEY_COOKIE, cookie, max_age=120, secure=True, httponly=True, samesite="Strict"
    )
    return response


@bp.post("/api/passkey/finish")
def finish_signin():
    limit("passkey-finish", 30)
    # Atomar verbrauchen, auch bei einem ungültigen Anmeldeversuch.
    challenge = db.session.scalar(
        db.delete(Ticket)
        .where(
            Ticket.id == digest(request.cookies.get(PASSKEY_COOKIE, "")),
            Ticket.stage == "passkey",
            Ticket.until > now(),
        )
        .returning(Ticket.challenge)
    )
    db.session.commit()
    if not challenge:
        abort(403, "Passkey bitte erneut anfordern.")
    cred = request.json.get("credential")
    error = "Passkey konnte nicht bestätigt werden."
    if (
        not isinstance(cred, dict)
        or not isinstance(cred.get("id"), str)
        or not re.fullmatch(r"[a-zA-Z0-9_-]+", cred["id"])
        or not isinstance(cred.get("response"), dict)
    ):
        abort(403, error)
    match = (
        db.session.query(Admin, Passkey)
        .join(Passkey)
        .filter(Passkey.credential == cred["id"], Admin.active.is_(True), Admin.invite.is_(None))
        .with_for_update()
        .first()
    )
    if not match:
        abort(403, error)
    a, key = match
    handle = cred["response"].get("userHandle")
    expected = base64.urlsafe_b64encode(user_handle(a)).rstrip(b"=")
    if not isinstance(handle, str) or handle != expected.decode():
        abort(403, error)
    try:
        verify_key(key, verification_args(cred, challenge))
    except (WebAuthnException, ValueError, TypeError, KeyError):
        abort(403, error)
    response = open_session(a, "full")
    response.delete_cookie(PASSKEY_COOKIE, secure=True, httponly=True, samesite="Strict")
    return response


@bp.post("/api/factor/start")
def start():
    a, t = authorize(("full", "setup", "login"))
    fresh(t)
    if request.json.get("method") == "totp":
        if t.stage == "login" or a.totp:
            abort(400)
        t.seed = pyotp.random_base32()
        uri = pyotp.TOTP(t.seed).provisioning_uri(name=a.name, issuer_name="Walking Bus")
        image = io.BytesIO()
        qrcode.make(uri, image_factory=PyPNGImage).save(image)
        db.session.commit()
        return {"qr": base64.b64encode(image.getvalue()).decode(), "secret": t.seed}
    keys = [PublicKeyCredentialDescriptor(id=wa.base64url_to_bytes(k.credential)) for k in a.keys]
    rp = current_app.config["RP_ID"]
    uv = UserVerificationRequirement.REQUIRED
    if t.stage == "login":
        if not keys:
            abort(400)
        options = wa.generate_authentication_options(
            rp_id=rp, allow_credentials=keys, user_verification=uv
        )
    else:
        options = wa.generate_registration_options(
            rp_id=rp,
            rp_name="Walking Bus",
            user_name=a.name,
            user_id=user_handle(a),
            exclude_credentials=keys,
            authenticator_selection=AuthenticatorSelectionCriteria(
                resident_key=ResidentKeyRequirement.REQUIRED,
                require_resident_key=True,
                user_verification=uv,
            ),
        )
    result = json.loads(wa.options_to_json(options))
    t.challenge = {"value": result["challenge"], "until": now() + 120}
    db.session.commit()
    return result


@bp.post("/api/factor/finish")
def finish():
    limit("factor", 20)
    a, t = authorize(("full", "setup", "login"))
    fresh(t)
    data = request.json
    code = str(data.get("code", "")).strip()
    if code and t.stage == "login" and digest(code) in a.codes:
        a.codes = [c for c in a.codes if c != digest(code)]
    elif code:
        seed = a.totp if t.stage == "login" else t.seed
        step = now() // 30
        if (
            not seed
            or not code.isascii()
            or not pyotp.TOTP(seed).verify(code)
            or (t.stage == "login" and step <= a.last_step)
        ):
            abort(403, "Code ungültig oder verbraucht.")
        a.last_step = step
        a.totp = seed
    else:
        challenge = t.challenge
        if not challenge or challenge["until"] <= now():
            abort(403, "Passkey bitte erneut anfordern.")
        t.challenge = None
        cred = data.get("credential")
        if not isinstance(cred, dict):
            abort(400)
        args = verification_args(cred, challenge["value"])
        try:
            if t.stage == "login":
                key = next((k for k in a.keys if k.credential == cred.get("id")), None)
                if not key:
                    abort(403)
                verify_key(key, args)
            else:
                verified = wa.verify_registration_response(**args)
                identifier = base64.urlsafe_b64encode(verified.credential_id).decode().rstrip("=")
                a.keys.append(
                    Passkey(
                        name=str(data.get("name") or "Passkey")[:80],
                        credential=identifier,
                        public=verified.credential_public_key,
                        counter=verified.sign_count,
                    )
                )
        except (WebAuthnException, ValueError, TypeError, KeyError):
            db.session.commit()
            abort(403, "Passkey konnte nicht bestätigt werden.")
    return complete(a, t)


@bp.post("/api/admin/security")
def manage():
    fresh(g.ticket)
    a = g.admin
    data = request.json
    op = data.get("op")
    name = str(data.get("name", "")).strip()[:80]
    if op == "policy":
        required = data.get("required")
        if type(required) is not bool:
            abort(400)
        rule = policy()
        if required and not rule.require_2fa:
            missing = Admin.query.filter(
                Admin.active.is_(True), Admin.invite.is_(None), Admin.totp.is_(None), ~Admin.keys.any()
            ).all()
            if missing:
                abort(
                    409,
                    "Zuerst Passkey oder Authenticator einrichten für "
                    + ", ".join(u.name for u in missing),
                )
            # Nach der Umstellung muss sich auch eine reine Passwort-Sitzung neu anmelden.
            Ticket.query.filter_by(stage="full").delete()
        rule.require_2fa = required
        db.session.commit()
        return {"ok": True, "signOut": required}
    if op == "invite" and name:
        return {"invite": invitation(name)}
    if op == "disable":
        other = db.get_or_404(Admin, data.get("id"))
        if other.id == a.id:
            abort(400)
        from .mail import forget_account

        forget_account(other.id)
        other.active = False
        Ticket.query.filter_by(owner=other.id).delete()
    elif op == "codes":
        result = codes(a)
        db.session.commit()
        return {"codes": result}
    elif op == "removeTotp":
        if not a.keys and policy().require_2fa:
            abort(400, "Richte zuerst einen Passkey ein.")
        a.totp = None
    elif op in ("remove", "rename"):
        key = Passkey.query.filter_by(owner=a.id, id=data.get("id")).first_or_404()
        if op == "remove":
            if not a.totp and len(a.keys) < 2 and policy().require_2fa:
                abort(400, "Ein zweiter Faktor muss erhalten bleiben.")
            db.session.delete(key)
        elif name:
            key.name = name
    elif op == "password":
        password = data.get("password")
        if not isinstance(password, str) or not 12 <= len(password) <= 256:
            abort(400)
        a.password = generate_password_hash(password)
        Ticket.query.filter(Ticket.owner == a.id, Ticket.id != g.ticket.id).delete()
    else:
        abort(400)
    db.session.commit()
    return {"ok": True}
