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


class Settings(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    profile = db.Column(db.JSON, default=dict)
    version = db.Column(db.Integer, nullable=False)
    __mapper_args__ = {"version_id_col": version}


class Sync(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    buses = db.Column(db.JSON, default=list)
    success = db.Column(db.BigInteger)
    error = db.Column(db.Boolean, default=False)


class Line(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    bus = db.Column(db.Integer, unique=True)
    draft = db.Column(db.JSON, nullable=False)
    published = db.Column(db.JSON(none_as_null=True))
    version = db.Column(db.Integer, nullable=False)
    __mapper_args__ = {"version_id_col": version}


class Child(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    created = db.Column(db.BigInteger, default=now)
    # Private Anmeldung und Betriebsdaten behalten verschiedene Verantwortliche.
    form = db.Column(db.JSON, default=dict)
    notes = db.Column(db.Text, default="")
    status = db.Column(db.String(32), default="Neu")
    line = db.Column(db.Integer, db.ForeignKey("line.id"))
    needs_route = db.Column(db.Boolean, default=False)
    participant = db.Column(db.Integer, unique=True)
    transfer = db.Column(db.String(36), unique=True)
    display = db.Column(db.String(100), default="")
    bus = db.Column(db.Integer)
    stop = db.Column(db.String(100), default="")
    review = db.Column(db.Boolean, default=False)
    archived = db.Column(db.BigInteger)
    history = db.Column(db.JSON, default=list)
    dismissed = db.Column(db.JSON, default=list)
    version = db.Column(db.Integer, nullable=False)
    __mapper_args__ = {"version_id_col": version}

    def log(self, action, actor="Abgleich"):
        self.history = [*self.history, dict(at=now(), action=action, actor=actor)]

    def data(self):
        return {
            key: getattr(self, key) for key in self.__table__.columns.keys() if key != "transfer"
        } | {"pending": bool(self.transfer and not self.participant)}


class Handled(db.Model):
    """Verhindert erneute Archivierung nach Wiederverknüpfung."""

    id = db.Column(db.Integer, primary_key=True)
    deleted = db.Column(db.BigInteger)
