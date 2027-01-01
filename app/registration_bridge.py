"""Nur im privaten Docker-Netz starten. Keine Bus-Cookies oder Admin-Sitzungen."""

import os
import secrets
import time
from uuid import UUID

from flask import Flask, abort, request
from . import db
from .models import WalkingBus, Participant, Station, RegistrationTransfer


def person(child, receipt):
    return dict(
        id=child.id,
        name=child.name,
        bus=child.walking_bus_id,
        station=child.station_id,
        transfer=receipt.transfer if receipt else None,
    )


def record_deletion(child):
    if os.getenv("REGISTRATION_ENABLED") != "1":
        return
    entry = db.session.get(RegistrationTransfer, child.id) or RegistrationTransfer(
        participant_id=child.id
    )
    entry.deleted = int(time.time())
    entry.snapshot = dict(person(child, entry), stop=child.station.name if child.station else "")
    db.session.add(entry)


def expire_snapshots():
    """Auch bei längerem Ausfall des Registrierungsdiensts keine Namen aufbewahren."""
    count = RegistrationTransfer.query.filter(
        RegistrationTransfer.deleted < int(time.time()) - 365 * 86400,
        RegistrationTransfer.snapshot.isnot(None),
    ).update({"snapshot": None})
    db.session.commit()
    return count


def install(app):
    from .routes.common import lock_roster, commit_bus_change
    from .routes.participants import next_participant_position

    root = "/internal/registration"
    key = os.environ["REGISTRATION_TOKEN"]
    if len(key) < 32 or not key.isascii():
        raise ValueError("REGISTRATION_TOKEN prüfen.")
    ids = {int(line.split(":")[0]) for line in os.environ["WALKING_BUSES"].split(",")}

    @app.before_request
    def authorize():
        if not secrets.compare_digest(
            request.headers.get("Authorization", "").encode(), ("Bearer " + key).encode()
        ):
            abort(403)

    @app.get(root + "/buses")
    def buses():
        return [
            dict(id=b.id, name=b.name, stations={s.id: s.name for s in b.stations})
            for b in WalkingBus.query.filter(WalkingBus.id.in_(ids))
        ]

    @app.get(root + "/participants")
    def people():
        return [
            person(c, r)
            for c, r in db.session.query(Participant, RegistrationTransfer)
            .outerjoin(RegistrationTransfer, RegistrationTransfer.participant_id == Participant.id)
            .filter(Participant.walking_bus_id.in_(ids))
        ]

    @app.route(root + "/changes", methods=["GET", "POST"])
    def changes():
        # Nach Empfang bleibt nur eine technische Löschmarke gegen erneute Zustellung.
        deleted = RegistrationTransfer.query.filter(RegistrationTransfer.deleted.isnot(None))
        if request.method == "POST":
            deleted.filter(RegistrationTransfer.participant_id.in_(request.json["ack"])).update(
                {"snapshot": None}
            )
            deleted.filter(RegistrationTransfer.deleted < int(time.time()) - 366 * 86400).delete()
            db.session.commit()
            return {}, 200
        return [
            dict(id=r.participant_id, deleted=r.deleted, transfer=r.transfer, detail=r.snapshot)
            for r in deleted
        ]

    @app.post(root + "/participants")
    def accept():
        data = request.json
        bus = data.get("bus")
        name = data.get("name")
        try:
            token = str(UUID(str(data.get("transfer"))))
        except ValueError:
            abort(400)
        if (
            type(bus) != int
            or bus not in ids
            or not isinstance(name, str)
            or not 1 <= len(name.strip()) <= 100
        ):
            abort(400)
        lock_roster(bus)
        prior = RegistrationTransfer.query.filter_by(transfer=token).first()
        if prior:
            return dict(id=prior.participant_id, deleted=prior.deleted)
        child = Participant(
            name=name.strip(),
            walking_bus_id=bus,
            station_id=None,
            position=next_participant_position(bus, None),
        )
        db.session.add(child)
        db.session.flush()
        db.session.add(RegistrationTransfer(participant_id=child.id, transfer=token))
        commit_bus_change(bus)
        return dict(id=child.id, deleted=None), 201


def create_app():
    app = Flask(__name__, static_folder=None)
    app.config.update(SQLALCHEMY_DATABASE_URI=os.environ["DATABASE_URL"], MAX_CONTENT_LENGTH=65536)
    db.init_app(app)
    install(app)
    return app
