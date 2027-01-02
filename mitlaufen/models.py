"""Eigene Datenbank. Die Haupt-App importiert diese Modelle nie."""

import time
import secrets
from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()


def now():
    return int(time.time())


def token():
    return secrets.token_urlsafe(32)


class Admin(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), unique=True, nullable=False)
    password = db.Column(db.Text)
    invite = db.Column(db.String(64), unique=True)
    until = db.Column(db.BigInteger)
    active = db.Column(db.Boolean, default=True)
    totp = db.Column(db.Text)
    last_step = db.Column(db.BigInteger, default=0)
    codes = db.Column(db.JSON, default=list)
    keys = db.relationship("Passkey", cascade="all,delete-orphan")


class Passkey(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    owner = db.Column(db.Integer, db.ForeignKey("admin.id"), nullable=False)
    name = db.Column(db.String(80), nullable=False)
    credential = db.Column(db.Text, unique=True, nullable=False)
    public = db.Column(db.LargeBinary, nullable=False)
    counter = db.Column(db.BigInteger, nullable=False)


class Ticket(db.Model):
    id = db.Column(db.String(64), primary_key=True)
    owner = db.Column(db.Integer, db.ForeignKey("admin.id"))
    until = db.Column(db.BigInteger, nullable=False)
    stage = db.Column(db.String(16))
    verified = db.Column(db.BigInteger, default=0)
    challenge = db.Column(db.JSON)
    seed = db.Column(db.Text)
    password = db.Column(db.Text)


class Attempt(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    bucket = db.Column(db.String(64), index=True)
    at = db.Column(db.BigInteger, default=now)


class LoginPolicy(db.Model):
    """Gemeinsame Anmelderegel, getrennt vom öffentlichen Schulprofil."""

    id = db.Column(db.Integer, primary_key=True)
    require_2fa = db.Column(db.Boolean, nullable=False, default=True)


class Settings(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    profile = db.Column(db.JSON, default=dict)
    whatsapp = db.Column(db.Text)
    version = db.Column(db.Integer, nullable=False)
    __mapper_args__ = {"version_id_col": version}


class Line(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    draft = db.Column(db.JSON, nullable=False)
    published = db.Column(db.JSON(none_as_null=True))
    version = db.Column(db.Integer, nullable=False)
    __mapper_args__ = {"version_id_col": version}


class Child(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    created = db.Column(db.BigInteger, default=now)
    form = db.Column(db.JSON, default=dict)
    notes = db.Column(db.Text, default="")
    symbol = db.Column(db.String(16))
    status = db.Column(db.String(32), default="Neu")
    line = db.Column(db.Integer, db.ForeignKey("line.id"))
    closed_line = db.Column(db.String(100))
    archived = db.Column(db.BigInteger)
    expires = db.Column(db.BigInteger)
    history = db.Column(db.JSON, default=list)
    version = db.Column(db.Integer, nullable=False)
    __mapper_args__ = {"version_id_col": version}

    def log(self, action, actor):
        self.history = [*self.history, dict(at=now(), action=action, actor=actor)]

    def data(self):
        return {key: getattr(self, key) for key in self.__table__.columns.keys()}


class MailConfig(db.Model):
    """Getrennt vom öffentlich sichtbaren Schulprofil."""

    id = db.Column(db.Integer, primary_key=True)
    encrypted = db.Column(db.LargeBinary)
    enabled = db.Column(db.Boolean, nullable=False, default=False)
    revision = db.Column(db.Integer, nullable=False, default=0)
    last_success = db.Column(db.BigInteger)
    last_failure = db.Column(db.BigInteger)
    error = db.Column(db.String(160))


class MailAccount(db.Model):
    owner = db.Column(db.Integer, db.ForeignKey("admin.id"), primary_key=True)
    address = db.Column(db.String(254), unique=True)
    pending = db.Column(db.String(254))
    proof = db.Column(db.String(64))
    expires = db.Column(db.BigInteger)
    lease = db.Column(db.String(64))
    last_review = db.Column(db.BigInteger)
    locked_until = db.Column(db.BigInteger, nullable=False, default=0)


class MailJob(db.Model):
    """Ein Eintrag pro Anmeldung und Empfänger, ohne Nachrichtentext."""

    owner = db.Column(db.Integer, db.ForeignKey("admin.id"), primary_key=True)
    child_id = db.Column(db.Integer, db.ForeignKey("child.id", ondelete="CASCADE"), primary_key=True)
    due = db.Column(db.BigInteger, default=now, nullable=False, index=True)
    attempts = db.Column(db.Integer, default=0, nullable=False)
    review = db.Column(db.String(12))
    summary = db.Column(db.Boolean, default=False, nullable=False)
    sent = db.Column(db.BigInteger)


class SignupTicket(db.Model):
    id = db.Column(db.String(64), primary_key=True)
    browser = db.Column(db.String(64), nullable=False)
    created = db.Column(db.BigInteger, default=now, nullable=False)
    challenge = db.Column(db.String(64))
    fast = db.Column(db.Boolean)
    submission = db.Column(db.String(64))


class SignupEvent(db.Model):
    """Kurzlebige pseudonyme Schlüssel zur Erkennung von Mehrfacheinträgen."""

    fingerprint = db.Column(db.String(64), primary_key=True)
    ip = db.Column(db.String(64), index=True, nullable=False)
    phone = db.Column(db.String(64), index=True, nullable=False)
    phone2 = db.Column(db.String(64))
    child_key = db.Column(db.String(64), nullable=False)
    created = db.Column(db.BigInteger, default=now, nullable=False)


class Protection(db.Model):
    """Optionale Turnstile-Konfiguration pro Installation."""

    id = db.Column(db.Integer, primary_key=True)
    revision = db.Column(db.Integer, default=0, nullable=False)
    mode = db.Column(db.String(12), nullable=False, default="local")
    sitekey = db.Column(db.String(128))
    encrypted = db.Column(db.LargeBinary)
    tested = db.Column(db.BigInteger)
    error = db.Column(db.String(240))
