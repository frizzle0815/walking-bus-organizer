"""Ein Prozess je Installation. Keine Netzwerkzugriffe aus dem öffentlichen Formular."""

import os
import time
from datetime import datetime, timezone
import requests
from . import create_app
from .models import db, Sync, Child, Ticket, Attempt, Handled, now


def remote(path, data=None):
    url = os.environ["REGISTRATION_BRIDGE"].rstrip("/") + "/internal/registration/" + path
    response = requests.request(
        "GET" if data is None else "POST",
        url,
        headers={"Authorization": "Bearer " + os.environ["REGISTRATION_TOKEN"]},
        json=data,
        timeout=(3, 10),
        allow_redirects=False,
    )
    response.raise_for_status()
    return response.json()


def reconcile(buses, participants, deletions):
    stops = {b["id"]: b["stations"] for b in buses}
    sync = db.session.get(Sync, 1)
    sync.buses = buses
    rows = Child.query.all()
    linked = {c.participant: c for c in rows if c.participant}
    pending = {c.transfer: c for c in rows if c.transfer}
    gone = {d["id"] for d in deletions}
    handled = {i for i, in db.session.query(Handled.id)}
    active = set()

    def resolve(p):
        c = linked.get(p["id"]) or pending.get(p.get("transfer"))
        if c is None:
            c = Child(history=[], status="Zugesagt")
            c.log("Aus Haupt-App eingelesen")
            db.session.add(c)
        if c.display and c.display != p["name"]:
            c.review = True
            c.log("Anzeigename geändert: " + c.display)
        c.display = p["name"]
        c.bus = p["bus"]
        c.stop = p.get("stop", stops.get(c.bus, {}).get(str(p["station"]), ""))
        c.participant = p["id"]
        c.transfer = None
        return c

    for p in participants:
        if p["id"] not in gone:
            active.add(p["id"])
            resolve(p)
    for event in deletions:
        pid = event["id"]
        if pid in handled:
            continue
        c = linked.get(pid) or pending.get(event.get("transfer"))
        if event["detail"]:
            c = resolve(event["detail"])
        if c:
            c.log(f"Teilnehmer {pid} in der Haupt-App gelöscht")
            c.archived = event["deleted"]
            c.participant = c.transfer = None
        db.session.add(Handled(id=pid, deleted=event["deleted"]))
    for pid, c in linked.items():
        if pid not in active | gone and not c.review:
            c.review = True
            c.log("Aktuell nicht im Busbestand. Zuordnung prüfen.")
    sync.success = now()
    sync.error = False
    db.session.commit()


def run():
    # Dieselbe UUID bis zur bestätigten Zustellung verwenden, auch nach einem Absturz.
    failed = False
    for c in Child.query.filter(Child.transfer.isnot(None)).all():
        try:
            remote("participants", dict(bus=c.bus, name=c.display, transfer=c.transfer))
        except requests.RequestException:
            failed = True
    db.session.remove()
    buses = remote("buses")
    participants = remote("participants")
    deleted = remote("changes")
    reconcile(buses, participants, deleted)
    remote("changes", {"ack": [d["id"] for d in deleted if d["detail"]]})
    if failed:
        raise RuntimeError("Übernahme ausstehend")


def cleanup():
    stamp = now()
    d = datetime.fromtimestamp(stamp, timezone.utc)
    try:
        limit = d.replace(year=d.year - 1)
    except ValueError:
        limit = d.replace(year=d.year - 1, day=28)
    expiry = int(limit.timestamp())
    days = os.getenv("REGISTRATION_DECLINED_DAYS", "")
    declined = stamp - int(days) * 86400 if days.isdecimal() and 1 <= int(days) <= 3650 else expiry
    Child.query.filter(Child.status == "Abgesagt", Child.archived <= declined).delete()
    Child.query.filter(Child.status != "Abgesagt", Child.archived <= expiry).delete()
    Handled.query.filter(Handled.deleted < stamp - 367 * 86400).delete()
    Ticket.query.filter(Ticket.until <= stamp).delete()
    Attempt.query.filter(Attempt.at <= stamp - 300).delete()
    db.session.commit()


if __name__ == "__main__":
    app = create_app()
    while True:
        with app.app_context():
            try:
                cleanup()
                run()
            except Exception as exc:
                db.session.rollback()
                app.logger.warning("Abgleich fehlgeschlagen (%s)", type(exc).__name__)
                state = db.session.get(Sync, 1)
                if state:
                    state.error = True
                    db.session.commit()
        time.sleep(60)
