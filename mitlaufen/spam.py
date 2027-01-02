"""Formularschutz ohne externen Dienst. Keine Rohdaten in den Prüftabellen."""

import hashlib
import hmac
import json
import re
from flask import Blueprint, abort, jsonify, request

from . import turnstile
from .models import Settings, SignupEvent, SignupTicket, db, now, token
from .security import client_ip, digest, limit

bp = Blueprint("signup", __name__)
COOKIE = "__Host-mitlaufen-signup"
REVIEW = "Prüfen"
LINK = re.compile(r"https?://|www\.|(?:^|\s)[\w-]+\.(?:com|net|org|de|ru|xyz|shop|top)\b", re.I)
AD = re.compile(
    r"\b(?:casino|viagra|poker|bitcoin|krypto|crypto|forex|backlinks|payday loans?|schnell geld verdienen)\b",
    re.I,
)
ROUNDS = 300_000


@bp.post("/api/signup/start")
def start():
    limit("signup-start", 60)
    if not db.session.get(Settings, 1).profile.get("online"):
        abort(404)
    browser = request.cookies.get(COOKIE) or token()
    value = token()
    db.session.add(SignupTicket(id=digest(value), browser=digest(browser)))
    db.session.commit()
    response = jsonify(ticket=value)
    response.set_cookie(COOKIE, browser, max_age=7200, httponly=True, secure=True, samesite="Strict")
    return response


def check_ticket():
    ticket = request.json.get("ticket")
    if not isinstance(ticket, str) or len(ticket) > 64 or not ticket.isascii():
        abort(400, "Anmeldeformular bitte erneut öffnen.")
    item = db.session.get(SignupTicket, digest(ticket), with_for_update=True)
    if (
        not item
        or item.created <= now() - 3600
        or item.browser != digest(request.cookies.get(COOKIE, ""))
    ):
        abort(410, "Formular abgelaufen. Bitte erneut versuchen.")
    return item


def screen(item, values):
    """Ergebnis: frühzeitige Antwort oder Liste der Gründe für manuelle Prüfung."""
    stamp = now()
    ip = digest("signup-ip:" + client_ip())
    phones = [digest("signup-phone:" + p) for p in (values["phone"], values["phone2"]) if p]
    child_key = digest(
        "signup-name:" + json.dumps([" ".join(values[k].casefold().split()) for k in ("first", "last")])
    )
    fingerprint = digest("signup-form:" + json.dumps(values, sort_keys=True))
    proof = request.json.get("proof")
    verified = item.challenge and item.submission == fingerprint and proof is not None
    if verified:
        expected = hashlib.pbkdf2_hmac(
            "sha256", request.json["ticket"].encode(), item.challenge.encode(), ROUNDS, dklen=32
        ).hex()
        if not isinstance(proof, str) or not proof.isascii() or not hmac.compare_digest(proof, expected):
            db.session.delete(item)
            db.session.commit()
            abort(400, "Browserprüfung fehlgeschlagen. Bitte erneut versuchen.")
    cfg = turnstile.config()
    checked = verified and item.challenge.startswith("cf-") and cfg.mode != "local"
    review = None
    if checked:
        # Keine gemeinsame Sperre während des externen Requests halten.
        unavailable = request.json.get("turnstileUnavailable") is True
        error = (
            turnstile.BLOCKED
            if unavailable
            else turnstile.verify(cfg, request.json.get("cf-turnstile-response"), "signup")
        )
        if error in (turnstile.INVALID, turnstile.REPLAY, turnstile.DOMAIN_ERROR):
            db.session.delete(item)
            db.session.commit()
            abort(410 if error == turnstile.REPLAY else 400, error)
        if error:
            review = "Zusatzprüfung nicht verfügbar"
            if not unavailable:
                cfg.error = error
    # Kurze Serialisierung pro Installation verhindert parallele Doubletten.
    db.session.get(Settings, 1, with_for_update=True)
    if item.fast is None:
        item.fast = stamp - item.created < 3
    events = SignupEvent.query.filter(SignupEvent.created > stamp - 86400)
    count_ip = events.filter(SignupEvent.ip == ip, SignupEvent.created > stamp - 900).count()
    count_phone = (
        events.filter(
            db.or_(SignupEvent.phone.in_(phones), SignupEvent.phone2.in_(phones)),
            SignupEvent.child_key != child_key,
        )
        .with_entities(SignupEvent.child_key)
        .distinct()
        .count()
    )
    reasons = []
    text = " ".join(values[k] for k in ("first", "last", "parent", "second", "message", "help"))
    if LINK.search(text) or AD.search(text):
        reasons.append("Werbeinhalt oder Weblink")
    if count_phone >= 3:
        reasons.append("Mindestens vier Kinder mit derselben Nummer in 24 Stunden")
    if count_ip >= 4 and item.fast:
        reasons.append("Viele sehr schnelle Anmeldungen im selben Netz")
    # Nur bei Auffälligkeiten muss der Browser lokal eine zusätzliche Berechnung ausführen.
    suspicious = bool(reasons or item.fast or count_ip >= 4)
    require_cloud = cfg.mode == "always" or (cfg.mode == "auto" and suspicious)
    if (not verified and (item.challenge or suspicious)) or (require_cloud and not checked):
        item.challenge = ("cf-" if require_cloud else "") + token()
        item.submission = fingerprint
        db.session.commit()
        return ({"challenge": item.challenge, "iterations": ROUNDS, "turnstile": require_cloud}, 202), []
    if review:
        reasons.append(review)
    db.session.delete(item)
    prior = db.session.get(SignupEvent, fingerprint)
    if prior and prior.created > stamp - 86400:
        db.session.commit()
        return ({"ok": True}, 201), []
    event = prior or SignupEvent(fingerprint=fingerprint)
    event.ip = ip
    event.created = stamp
    event.phone = phones[0]
    event.phone2 = phones[1] if len(phones) > 1 else None
    event.child_key = child_key
    db.session.add(event)
    return None, reasons
