"""Persönliche Konten mit Passwort und Passkey oder TOTP."""

import base64
import hashlib
import hmac
import io
import json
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
from .models import db, Admin, Passkey, Ticket, Attempt, token, now

bp = Blueprint("security", __name__)
COOKIE = "__Host-mitlaufen"


def digest(value):
    return hmac.new(current_app.secret_key.encode(), value.encode(), "sha256").hexdigest()


def limit(kind, count=12):
    bucket = digest(kind + ":" + str(request.remote_addr))
    if Attempt.query.filter(Attempt.bucket == bucket, Attempt.at > now() - 300).count() >= count:
        abort(429)
    db.session.add(Attempt(bucket=bucket))
    db.session.commit()


def invitation(name, admin=None):
    if admin:
        Ticket.query.filter_by(owner=admin.id).delete()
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
        a = Admin.query.filter_by(invite=digest(str(data["invite"])), active=True).first()
        if not a or a.until <= now():
            abort(403, "Einladung ungültig oder abgelaufen.")
        if len(pw) < 12:
            abort(400, "Bitte mindestens 12 Zeichen wählen.")
        return open_session(a, "setup", password=generate_password_hash(pw))
    a = Admin.query.filter_by(name=str(data.get("name")), active=True).first()
    if not a or not a.password or not check_password_hash(a.password, pw):
        abort(403, "Zugangsdaten prüfen.")
    return open_session(a, "login")


@bp.post("/api/logout")
def logout():
    Ticket.query.filter_by(id=digest(request.cookies.get(COOKIE, ""))).delete()
    db.session.commit()
    response = jsonify(ok=True)
    response.delete_cookie(COOKIE, secure=True, httponly=True, samesite="Strict")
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
            user_id=hashlib.sha256(str(a.id).encode()).digest(),
            exclude_credentials=keys,
            authenticator_selection=AuthenticatorSelectionCriteria(
                resident_key=ResidentKeyRequirement.PREFERRED, user_verification=uv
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
        args = dict(
            credential=cred,
            expected_challenge=wa.base64url_to_bytes(challenge["value"]),
            expected_rp_id=current_app.config["RP_ID"],
            expected_origin=current_app.config["ORIGIN"],
            require_user_verification=True,
        )
        try:
            if t.stage == "login":
                key = next((k for k in a.keys if k.credential == cred.get("id")), None)
                if not key:
                    abort(403)
                auth = wa.verify_authentication_response(
                    **args, credential_public_key=key.public, credential_current_sign_count=key.counter
                )
                key.counter = auth.new_sign_count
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
    if op == "invite" and name:
        return {"invite": invitation(name)}
    if op == "disable":
        other = db.get_or_404(Admin, data.get("id"))
        if other.id == a.id:
            abort(400)
        other.active = False
        Ticket.query.filter_by(owner=other.id).delete()
    elif op == "codes":
        result = codes(a)
        db.session.commit()
        return {"codes": result}
    elif op == "removeTotp":
        if not a.keys:
            abort(400, "Richte zuerst einen Passkey ein.")
        a.totp = None
    elif op in ("remove", "rename"):
        key = Passkey.query.filter_by(owner=a.id, id=data.get("id")).first_or_404()
        if op == "remove":
            if not a.totp and len(a.keys) < 2:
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
