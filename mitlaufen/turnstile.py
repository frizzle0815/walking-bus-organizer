"""Cloudflare Turnstile als zusätzliche Prüfung für die öffentliche Anmeldung."""

import re
import requests
from cryptography.fernet import InvalidToken
from flask import Blueprint, abort, current_app, g, render_template, request

from .mail import cipher
from .models import Protection, db, now
from .security import fresh, limit, proxy_status

bp = Blueprint("turnstile", __name__)
PURPOSE = b"mitlaufen/turnstile/v1"
URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
UNAVAILABLE = "Cloudflare nicht erreichbar. Verbindung prüfen und erneut testen."
KEY_ERROR = "Turnstile-Schlüssel prüfen und bei Bedarf neu eingeben."
DOMAIN_ERROR = "Die Antwort passt nicht zur Adresse oder Aktion. Bitte die Domain bei Cloudflare prüfen."
REPLAY = "Prüfcode bereits verwendet oder abgelaufen. Bitte erneut absenden."
INVALID = "Prüfung ungültig oder abgelaufen. Bitte erneut absenden."
BLOCKED = "Turnstile konnte im Browser nicht geladen werden. Bitte Domain und Site Key prüfen."


def config():
    return db.session.get(Protection, 1)


def settings():
    cfg = config()
    return dict(
        mode=cfg.mode,
        sitekey=cfg.sitekey,
        configured=bool(cfg.encrypted),
        revision=cfg.revision,
        tested=cfg.tested,
        error=cfg.error,
        host=current_app.config["RP_ID"],
        proxy=proxy_status(),
    )


@bp.get("/turnstile-widget")
def widget():
    # Ausschließlich das Widget darf das externe Skript laden.
    cfg = config()
    if cfg.mode == "local" or not cfg.sitekey:
        abort(404)
    return render_template(
        "turnstile.html",
        sitekey=cfg.sitekey,
        action="setup" if request.args.get("test") == "1" else "signup",
    )


def verify(cfg, value, action):
    if (
        not isinstance(value, str)
        or not 1 <= len(value) <= 2048
        or not value.isascii()
        or not value.strip()
    ):
        return INVALID
    if not cfg.encrypted:
        return KEY_ERROR
    try:
        secret = cipher(PURPOSE).decrypt(cfg.encrypted).decode()
    except InvalidToken:
        return KEY_ERROR
    try:
        response = requests.post(
            URL, data={"secret": secret, "response": value}, timeout=(3, 6), allow_redirects=False
        )
        if response.status_code != 200:
            return UNAVAILABLE
        result = response.json()
    except (requests.RequestException, ValueError):
        return UNAVAILABLE
    if not isinstance(result, dict):
        return UNAVAILABLE
    if result.get("success") is not True:
        errors = result.get("error-codes") or []
        if not isinstance(errors, list):
            return INVALID
        if "invalid-input-secret" in errors or "missing-input-secret" in errors:
            return KEY_ERROR
        if "timeout-or-duplicate" in errors:
            return REPLAY
        if "internal-error" in errors:
            return UNAVAILABLE
        return INVALID
    if result.get("hostname") != current_app.config["RP_ID"] or result.get("action") != action:
        return DOMAIN_ERROR
    return None


@bp.post("/api/admin/protection")
def manage():
    data = request.json
    test = data.get("op") == "test"
    if test:
        limit("turnstile-test", 6, identity=str(g.admin.id))
    else:
        fresh(g.ticket)
    cfg = db.session.get(Protection, 1, with_for_update=not test)
    if data.get("revision") != cfg.revision:
        abort(409, "Einstellungen geändert. Bitte aktualisieren.")
    if test:
        if cfg.mode == "local":
            abort(400, "Zuerst Turnstile aktivieren und speichern.")
        value = data.get("cf-turnstile-response")
        error = BLOCKED if data.get("unavailable") is True else verify(cfg, value, "setup")
        if not error:
            # Ein zweites Einlösen muss Cloudflare explizit verweigern.
            replay = verify(cfg, value, "setup")
            if replay != REPLAY:
                error = replay or "Der Testcode war mehrfach verwendbar. Schlüssel prüfen."
        updated = Protection.query.filter_by(id=1, revision=data["revision"]).update(
            {"error": error, "tested": None if error else now()}
        )
        if not updated:
            abort(409, "Einstellungen geändert. Bitte aktualisieren.")
    elif data.get("op") == "save":
        mode = data.get("mode")
        if mode not in ("local", "auto", "always"):
            abort(400)
        if mode != "local":
            sitekey = data.get("sitekey")
            secret = data.get("secret", "")
            if not isinstance(sitekey, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{10,32}", sitekey):
                abort(400, "Bitte den öffentlichen Site Key eintragen.")
            if not secret and (not cfg.encrypted or sitekey != cfg.sitekey):
                abort(400, "Für diesen Site Key bitte auch den Secret Key eingeben.")
            if secret:
                if not isinstance(secret, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{10,256}", secret):
                    abort(400, KEY_ERROR)
                if (
                    sitekey == secret
                    or re.match(r"^[123]x0{15}", secret)
                    or re.match(r"^[123]x0{15}", sitekey)
                ):
                    abort(400, "Bitte zwei unterschiedliche, produktive Schlüssel verwenden.")
                cfg.encrypted = cipher(PURPOSE).encrypt(secret.encode())
                cfg.tested = cfg.error = None
            cfg.sitekey = sitekey
        cfg.mode = mode
        cfg.revision += 1
    else:
        abort(400)
    db.session.commit()
    return {"protection": settings()}
