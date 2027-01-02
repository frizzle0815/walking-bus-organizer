"""Private SMTP-Konfiguration und ausfallsichere Benachrichtigungen."""

import base64
import hmac
import ipaddress
import json
import re
import secrets
import smtplib
import socket
import ssl
from datetime import datetime
from email.errors import HeaderParseError
from email.utils import formatdate
from email.headerregistry import Address
from email.message import EmailMessage
from zoneinfo import ZoneInfo

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from flask import Blueprint, abort, current_app, g, request

from .models import Admin, Child, MailAccount, MailConfig, MailJob, Settings, db, now, token
from .security import digest, fresh, limit

bp = Blueprint("mail", __name__)


def cipher(purpose=b"mitlaufen/smtp/v1"):
    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=purpose).derive(
        current_app.secret_key.encode()
    )
    return Fernet(base64.urlsafe_b64encode(key))


def read_config(cfg):
    if not cfg.encrypted:
        return {}
    return json.loads(cipher().decrypt(cfg.encrypted))


def text(data, key, size=254):
    value = data.get(key)
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > size
        or any(ord(c) < 32 for c in value)
    ):
        abort(400, "Bitte die E-Mail-Einstellungen prüfen.")
    return value.strip()


def address(data, key):
    value = text(data, key)
    if not re.fullmatch(r"[a-zA-Z0-9_+.%'-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,63}", value):
        abort(400, "Bitte eine gültige E-Mail-Adresse eingeben.")
    try:
        Address(addr_spec=value)
    except (ValueError, IndexError, HeaderParseError):
        abort(400, "Bitte eine gültige E-Mail-Adresse eingeben.")
    return value.lower()


def settings(owner):
    cfg = db.session.get(MailConfig, 1)
    account = db.session.get(MailAccount, owner)
    try:
        data = read_config(cfg)
    except InvalidToken:
        data = {}
    return dict(
        configured=bool(data),
        unreadable=bool(cfg.encrypted and not data),
        host=data.get("host", ""),
        port=data.get("port", 587),
        username=data.get("username", ""),
        sender=data.get("sender", ""),
        name=data.get("name", "Walking Bus"),
        enabled=cfg.enabled,
        revision=cfg.revision,
        address=account.address if account else None,
        pending=account.pending if account and account.expires and account.expires > now() else None,
        verified=MailAccount.query.filter(MailAccount.address.isnot(None)).count(),
        queued=MailJob.query.filter(
            MailJob.sent.is_(None), db.or_(MailJob.review.is_(None), MailJob.review != "reminder")
        ).count(),
        success=cfg.last_success,
        failure=cfg.last_failure,
        error=cfg.error,
    )


def configure(data):
    cfg = db.session.get(MailConfig, 1, with_for_update=True)
    if data.get("revision") != cfg.revision:
        abort(409, "Einstellungen inzwischen geändert. Bitte aktualisieren.")
    host = text(data, "host", 253).lower()
    if not re.fullmatch(r"(?:[a-z0-9][a-z0-9-]{0,62}\.)+[a-z]{2,63}", host):
        abort(400, "Bitte den öffentlichen SMTP-Hostnamen angeben.")
    port = data.get("port")
    if type(port) is not int or port not in (465, 587) or type(data.get("enabled")) is not bool:
        abort(400)
    username = text(data, "username")
    password = data.get("password", "")
    if password == "" and cfg.encrypted:
        try:
            old = read_config(cfg)
        except InvalidToken:
            abort(400, "Bitte das SMTP-Passwort neu eingeben.")
        if (host, port, username) != (old["host"], old["port"], old["username"]):
            abort(400, "Bei geändertem Server oder Benutzer bitte das Passwort neu eingeben.")
        password = old["password"]
    if (
        not isinstance(password, str)
        or not password
        or len(password) > 1024
        or not password.isprintable()
        or not password.isascii()
        or not username.isascii()
    ):
        abort(400, "SMTP-Benutzer und Passwort in ASCII eingeben, ggf. App-Passwort verwenden.")
    config = dict(
        host=host,
        port=port,
        username=username,
        password=password,
        sender=address(data, "sender"),
        name=text(data, "name", 100),
    )
    cfg.encrypted = cipher().encrypt(json.dumps(config).encode())
    cfg.enabled = data["enabled"]
    cfg.revision += 1
    db.session.commit()


def forget_account(owner):
    MailJob.query.filter_by(owner=owner).delete()
    MailAccount.query.filter_by(owner=owner).delete()


def public_socket(host, port, timeout):
    # Nach der Prüfung dieselbe IP verbinden. Die Zertifikatsprüfung nutzt den Hostnamen.
    answers = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    for family, _, _, _, target in answers:
        ip = ipaddress.ip_address(target[0])
        if not ip.is_global or ip.is_multicast or getattr(ip, "ipv4_mapped", None):
            raise OSError("Unzulässiges SMTP-Ziel")
    for family, _, _, _, target in answers[:3]:
        sock = socket.socket(family, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        try:
            sock.connect(target)
            return sock
        except OSError:
            sock.close()
    raise OSError("SMTP nicht erreichbar")


class StartTLS(smtplib.SMTP):
    def _get_socket(self, host, port, timeout):
        return public_socket(host, port, timeout)


class ImplicitTLS(smtplib.SMTP_SSL):
    def _get_socket(self, host, port, timeout):
        return self.context.wrap_socket(public_socket(host, port, timeout), server_hostname=host)


def send(config, recipient, subject, body, identifier):
    msg = EmailMessage()
    msg["From"] = Address(display_name=config["name"], addr_spec=config["sender"])
    msg["To"] = recipient
    msg["Date"] = formatdate(localtime=False)
    msg["Subject"] = subject
    msg["Message-ID"] = f'<{identifier}@{config["sender"].split("@")[1]}>'
    msg.set_content(body)
    context = ssl.create_default_context()
    host, port = config["host"], config["port"]
    conn = (
        ImplicitTLS(host, port, timeout=10, context=context)
        if port == 465
        else StartTLS(host, port, timeout=10)
    )
    try:
        if port == 587:
            conn.starttls(context=context)
        conn.login(config["username"], config["password"])
        conn.send_message(msg)
    finally:
        conn.close()


def deliver(config, *args):
    try:
        send(config, *args)
    except smtplib.SMTPAuthenticationError:
        return "SMTP-Anmeldung abgelehnt. Zugangsdaten prüfen."
    except (ssl.SSLError, smtplib.SMTPNotSupportedError):
        return "Sichere TLS-Verbindung fehlgeschlagen."
    except (OSError, ValueError, UnicodeError):
        return "Versand fehlgeschlagen. Server, Port und Adressen prüfen."


def record(cfg, error):
    if error:
        cfg.last_failure = now()
        cfg.error = error
    else:
        cfg.last_success = now()


@bp.post("/api/admin/mail")
def manage():
    data = request.json
    op = data.get("op")
    owner = g.admin.id
    if op != "confirm":
        fresh(g.ticket)
    if op in ("verify", "test"):
        limit("mail-send", 3, identity=str(owner))
    if op == "confirm":
        limit("mail-confirm", 5, identity=str(owner))
    if op == "save":
        configure(data)
    elif op == "remove":
        forget_account(owner)
        db.session.commit()
    elif op == "confirm":
        account = db.session.get(MailAccount, owner, with_for_update=True)
        if not account or not account.proof or account.expires <= now():
            abort(400, "Bitte einen neuen Code anfordern.")
        code = text(data, "code", 12)
        if not hmac.compare_digest(account.proof, digest(f"mail:{owner}:{code}")):
            abort(400, "Bestätigungscode ungültig.")
        MailJob.query.filter_by(owner=owner).delete()
        account.address = account.pending
        account.pending = account.proof = account.expires = None
        db.session.commit()
    elif op in ("verify", "test"):
        cfg = db.session.get(MailConfig, 1)
        try:
            config = read_config(cfg)
        except InvalidToken:
            abort(400, "SMTP-Zugangsdaten erneut speichern.")
        if not config:
            abort(400, "Zuerst SMTP einrichten.")
        account = db.session.get(MailAccount, owner)
        if op == "verify":
            recipient = address(data, "address")
            limit("mail-target", 3, identity=recipient)
            code = f"{secrets.randbelow(100000000):08d}"
            subject = "Walking Bus · E-Mail bestätigen"
            body = f"Dein Bestätigungscode ist {code}. Er gilt 15 Minuten.\n\nFalls du ihn nicht angefordert hast, ignoriere diese Nachricht."
            if not account:
                account = MailAccount(owner=owner)
                db.session.add(account)
            account.pending = recipient
            account.proof = digest(f"mail:{owner}:{code}")
            account.expires = now() + 900
        else:
            if not account or not account.address:
                abort(400, "Zuerst die eigene Adresse bestätigen.")
            recipient = account.address
            subject = "Walking Bus · Testmail"
            body = "Der E-Mail-Versand der Registrierungs-App funktioniert."
        db.session.commit()
        error = deliver(config, recipient, subject, body, token())
        record(cfg, error)
        db.session.commit()
        if error:
            abort(502, error)
    else:
        abort(400)
    return {"ok": True, "mail": settings(owner)}


def enqueue(child, review=False):
    """In derselben Transaktion wie die Anmeldung oder Freigabe aufrufen."""
    if not db.session.get(MailConfig, 1).enabled:
        return
    db.session.flush()
    accounts = MailAccount.query.join(Admin).filter(
        Admin.active.is_(True), Admin.invite.is_(None), MailAccount.address.isnot(None)
    )
    for account in accounts:
        db.session.add(MailJob(owner=account.owner, child_id=child.id, review="new" if review else None))


def notification(rows):
    school = db.session.get(Settings, 1).profile.get("school") or "Walking Bus"
    day = lambda t: datetime.fromtimestamp(t, ZoneInfo("Europe/Berlin")).strftime(
        "%d.%m.%Y um %H:%M Uhr"
    )
    if len(rows) == 1:
        title = "Neue Anmeldung beim Walking Bus"
        content = f"Eine neue Familie möchte beim Walking Bus der Schule {school} mitlaufen.\n\nEingegangen am {day(rows[0].created)}."
    else:
        title = f"{len(rows)} neue Anmeldungen beim Walking Bus"
        content = (
            f"{school}\n\n{len(rows)} neue Anmeldungen, zuletzt am {day(max(c.created for c in rows))}."
        )
    body = f"Hallo!\n\n{content}\n\nAnmeldungen ansehen\n{current_app.config['ORIGIN']}/admin\n\nViele Grüße\nEuer Walking Bus"
    return title, body


def send_next(owner):
    """Kurze Datenbanksperre, danach zeitlich begrenzte Reservierung für SMTP."""
    stamp = now()
    account = (
        MailAccount.query.filter(MailAccount.owner == owner, MailAccount.locked_until <= stamp)
        .with_for_update(skip_locked=True)
        .first()
    )
    cfg = db.session.get(MailConfig, 1)
    if not account or not cfg.enabled or not account.address:
        db.session.rollback()
        return False
    admin = db.session.get(Admin, owner)
    if not admin.active or admin.invite:
        db.session.rollback()
        return False
    jobs = MailJob.query.filter_by(owner=owner)
    pending = jobs.filter(MailJob.sent.is_(None)).order_by(MailJob.due, MailJob.child_id)
    first = pending.first()
    if not first or first.due > stamp:
        db.session.rollback()
        return False
    review = first.review is not None
    batch = None
    if review:
        # Die erste Nachricht sofort, weitere Hinweise und Erinnerungen zusammenfassen.
        waiting = pending.filter(MailJob.review.isnot(None), MailJob.due <= stamp)
        if account.last_review and account.last_review + 86400 > stamp:
            waiting.order_by(None).update({"due": account.last_review + 86400})
            db.session.commit()
            return True
        chosen = waiting.all()
    else:
        pending = pending.filter(MailJob.review.is_(None))
        # Auch während einer Störung nur eine Sammelmail je Zeitfenster vorbereiten.
        batch = pending.filter(MailJob.summary.is_(True)).first()
        if batch and batch.due > stamp:
            pending.filter(MailJob.due <= stamp).order_by(None).update(
                {"due": batch.due, "summary": True}
            )
            db.session.commit()
            return False
        if (
            not batch
            and jobs.filter(
                MailJob.review.is_(None), MailJob.sent > stamp - 900, MailJob.summary.is_(False)
            ).count()
            >= 5
        ):
            pending.filter(MailJob.due <= stamp).order_by(None).update(
                {"due": stamp + 900, "summary": True}
            )
            db.session.commit()
            return False
        chosen = pending.filter(MailJob.due <= stamp).all() if batch else [first]
    ids = [job.child_id for job in chosen]
    rows = Child.query.filter(Child.id.in_(ids)).all()
    if not rows:
        jobs.filter(MailJob.child_id.in_(ids)).delete()
        db.session.commit()
        return True
    if review:
        school = db.session.get(Settings, 1).profile.get("school") or "Walking Bus"
        label = (
            "Neue Anmeldung zur Prüfung"
            if any(job.review == "new" for job in chosen)
            else "Erinnerung an offene Prüfung"
        )
        subject = f"Walking Bus · {label}"
        body = (
            f"Hallo!\n\n{school} · Anmeldungen zur Prüfung ({len(rows)})\n\n"
            "Bitte prüft, ob die Einträge von echten Familien stammen. "
            "Die App löscht ungeprüfte Anmeldungen 14 Tage nach Eingang.\n\n"
            f"Jetzt prüfen\n{current_app.config['ORIGIN']}/admin#pruefen\n\nViele Grüße\nEuer Walking Bus"
        )
    else:
        subject, body = notification(rows)
    identifier = digest(f"mail-job:{first.review}:{owner}:{sorted(ids)}:{min(c.created for c in rows)}")
    stamp_created = {r.id: r.created for r in rows}
    recipient = account.address
    lease = account.lease = token()
    account.locked_until = stamp + 180
    try:
        config = read_config(cfg)
    except InvalidToken:
        config = None
    db.session.commit()
    error = (
        deliver(config, recipient, subject, body, identifier)
        if config
        else "SMTP-Konfiguration nicht lesbar."
    )
    account = MailAccount.query.filter_by(owner=owner, lease=lease).with_for_update().first()
    if not account:
        db.session.rollback()
        return False
    account.locked_until = 0
    account.lease = None
    if review and not error:
        account.last_review = now()
    record(db.session.get(MailConfig, 1), error)
    for job in jobs.filter(MailJob.child_id.in_(ids)).all():
        job.summary = bool(batch)
        if error:
            job.attempts += 1
            job.due = now() + min(3600, 60 * 2 ** min(6, job.attempts - 1))
        elif job.review == "new" and now() < stamp_created[job.child_id] + 7 * 86400:
            job.review = "reminder"
            job.attempts = 0
            job.due = stamp_created[job.child_id] + 7 * 86400
        else:
            job.sent = now()
    db.session.commit()
    return not error


def dispatch():
    if not db.session.get(MailConfig, 1).enabled:
        return
    owners = db.session.scalars(
        db.select(MailJob.owner).where(MailJob.sent.is_(None), MailJob.due <= now()).distinct()
    ).all()
    for owner in owners:
        for _ in range(6):
            if not send_next(owner):
                break
