"""Öffentliche Projektion und geschützte Verwaltung."""

import re
from uuid import uuid4
import phonenumbers
from flask import abort, Blueprint, current_app, request, g
from .models import db, Settings, Sync, Child, Admin, Line, now
from .security import limit

bp = Blueprint("api", __name__)
STATES = ["Neu", "Kontaktiert", "In Klärung", "Zugesagt", "Abgesagt"]
PROFILE = ["school", "address", "initiative", "intro", "contact", "legal", "privacy", "faq"]


def field(data, key, size=100, required=False):
    value = data.get(key, "")
    if (
        not isinstance(value, str)
        or len(value) > size
        or (required and not value.strip())
        or "\x00" in value
    ):
        abort(400)
    return value.strip()


def point(p):
    if p is None:
        return
    if (
        not isinstance(p, list)
        or len(p) != 2
        or not all(type(x) in (float, int) and abs(x) <= m for x, m in zip(p, (90, 180)))
    ):
        abort(400)
    return p


def check(obj, d):
    if obj.version != d.get("version"):
        abort(409, "Inzwischen geändert. Bitte neu laden.")


def profile():
    return db.session.get(Settings, 1)


@bp.get("/api/public")
def public():
    # Ausschließlich die freigegebene Projektion ausliefern.
    p = profile().profile
    if not p.get("online"):
        return {"online": False}
    return dict(
        online=True,
        profile=p,
        tiles=current_app.config["TILES"],
        lines=[dict(id=l.id, **l.published) for l in Line.query.all() if l.published],
    )


def phone(d, key, required):
    raw = field(d, key, 35, required)
    if not raw:
        return ""
    try:
        n = phonenumbers.parse(raw, "DE")
        if phonenumbers.is_valid_number(n):
            return phonenumbers.format_number(n, phonenumbers.PhoneNumberFormat.E164)
    except phonenumbers.NumberParseException:
        pass
    abort(400, "Bitte eine gültige Telefonnummer eingeben.")


def form(d, public=False):
    result = {
        k: field(d, k, 200, public and k in ("first", "last", "parent"))
        for k in ("first", "last", "parent", "second", "grade", "address")
    }
    result.update(
        phone=phone(d, "phone", public),
        phone2=phone(d, "phone2", bool(result["second"])),
        point=point(d.get("point")),
        message=field(d, "message", 1500),
        help=field(d, "help", 50),
        wish=field(d, "wish", 100),
    )
    if bool(result["second"]) != bool(result["phone2"]):
        abort(400, "Zweiten Kontakt vollständig eintragen.")
    if public:
        if result["grade"] not in [*profile().profile["grades"], "Noch unbekannt"]:
            abort(400, "Klasse prüfen.")
        if not result["address"] and not result["point"]:
            abort(400, "Bitte Adresse oder Kartenpunkt angeben.")
        if d.get("consent") != True or d.get("website"):
            abort(400)
    return result


@bp.post("/api/apply")
def apply():
    limit("apply", 30)
    p = profile()
    if not p.profile.get("online"):
        abort(404)
    values = form(request.json, True)
    wishes = {l.published["name"] for l in Line.query.all() if l.published}
    if values["wish"] not in wishes | {"", "Keine passende Linie"}:
        abort(400, "Bitte Linienauswahl prüfen.")
    child = Child(form=values, needs_route=values["wish"] == "Keine passende Linie")
    child.history = []
    child.log(f"Interesse angemeldet · Datenschutz bestätigt (Stand {p.version})", "Familie")
    db.session.add(child)
    db.session.commit()
    return {"ok": True}, 201


@bp.get("/api/admin/state")
def state():
    a = g.admin
    s = db.session.get(Sync, 1)
    p = profile()
    return dict(
        profile=p.profile,
        version=p.version,
        tiles=current_app.config["TILES"],
        sync=dict(buses=s.buses, success=s.success, error=s.error),
        states=STATES,
        lines=[
            dict(id=l.id, bus=l.bus, draft=l.draft, published=l.published, version=l.version)
            for l in Line.query.all()
        ],
        children=[c.data() for c in Child.query.order_by(Child.created.desc(), Child.id.desc())],
        admin=dict(
            name=a.name,
            id=a.id,
            keys=[dict(id=k.id, name=k.name) for k in a.keys],
            totp=bool(a.totp),
            codes=len(a.codes),
        ),
        admins=[
            dict(id=u.id, name=u.name, active=u.active, invited=bool(u.invite))
            for u in Admin.query.all()
        ],
    )


@bp.post("/api/admin/profile")
def save_profile():
    d = request.json
    p = profile()
    check(p, d)
    values = {k: field(d, k, 10000 if k in ("faq", "privacy", "legal") else 1000) for k in PROFILE}
    values.update(
        online=d.get("online") is True,
        point=point(d.get("point")),
        grades=list(dict.fromkeys(x.strip() for x in field(d, "grades", 1200).split(",") if x.strip())),
    )
    if values["online"] and not all(
        values[k] for k in ["school", "address", "contact", "privacy", "legal", "point", "initiative"]
    ):
        abort(
            400,
            "Vor Veröffentlichung Schule, Adresse, Kartenpunkt, Initiative, Kontakt, Datenschutz und Impressum ergänzen.",
        )
    p.profile = values
    db.session.commit()
    return {"ok": True}


@bp.post("/api/admin/line")
def line():
    d = request.json
    if d.get("id"):
        l = db.get_or_404(Line, d["id"])
        check(l, d)
    else:
        l = Line()
    points = d.get("points")
    color = field(d, "color")
    if (
        not re.fullmatch("#[0-9a-fA-F]{6}", color)
        or not isinstance(points, list)
        or len(points) > 1000
        or not all(point(p) for p in points)
    ):
        abort(400)
    bus = d.get("bus")
    if bus != l.bus and bus is not None and bus not in [b["id"] for b in db.session.get(Sync, 1).buses]:
        abort(400)
    l.bus = bus
    db.session.add(l)
    l.draft = dict(
        name=field(d, "name", 100, True),
        description=field(d, "description", 1000),
        points=points,
        color=color,
        planned=d.get("planned") is True,
    )
    if d.get("op") == "publish":
        if len(points) < 2:
            abort(400, "Mindestens zwei Wegpunkte setzen.")
        l.published = l.draft
    if d.get("op") == "hide":
        l.published = None
    db.session.commit()
    return {"ok": True, "id": l.id}


@bp.post("/api/admin/child")
def child():
    d = request.json
    c = db.get_or_404(Child, d.get("id"), with_for_update=True)
    check(c, d)
    op = d.get("op")
    actor = g.admin.name
    if c.transfer and not c.participant:
        abort(409, "Die Übernahme läuft bereits.")
    if op == "redact" and c.participant:
        c.form = {}
        c.notes = ""
        c.history = []
        c.dismissed = []
        c.line = None
        c.log("Private Angaben gelöscht", actor)
        db.session.commit()
        return {"ok": True}
    if op == "erase":
        if c.participant:
            abort(400, "Aktive Teilnehmer zuerst in der Haupt-App entfernen.")
        db.session.delete(c)
        db.session.commit()
        return {"ok": True}
    if op in ("link", "dismiss"):
        other = db.get_or_404(Child, d.get("other"), with_for_update=True)
        if other.id == c.id or other.version != d.get("otherVersion"):
            abort(409)
        if op == "dismiss":
            c.dismissed = [*c.dismissed, other.id]
            other.dismissed = [*other.dismissed, c.id]
            c.log("Als unterschiedliche Kinder bestätigt", actor)
        else:
            # Geschützten Datensatz behalten. Nur einen reinen Betriebsdatensatz aufnehmen.
            if c.participant or not other.participant or other.form or other.notes or other.archived:
                abort(400)
            if c.archived:
                c.log("Historie reaktiviert", actor)
            c.archived = None
            c.line = None
            c.needs_route = False
            c.status = "Zugesagt"
            c.display, c.bus, c.stop = other.display, other.bus, other.stop
            pid = other.participant
            db.session.delete(other)
            db.session.flush()
            c.participant = pid
            c.log(f"Mit Teilnehmer {pid} verknüpft", actor)
    elif c.archived:
        abort(400)
    elif op == "transfer":
        if c.participant or not c.line or c.status != "Zugesagt":
            abort(400, "Bitte zuerst Zusage und Linie speichern.")
        bus = db.get_or_404(Line, c.line).bus
        if bus is None or bus not in [b["id"] for b in db.session.get(Sync, 1).buses]:
            abort(400, "Bitte die Linie mit einem aktiven Bus verbinden.")
        c.display = field(d, "display", 100, True)
        c.transfer = str(uuid4())
        c.bus = bus
        c.log("Zur Übernahme freigegeben", actor)
    elif op == "save":
        values = form(d)
        values["wish"] = c.form.get("wish", "")
        if not c.form and values["grade"] == "Noch unbekannt":
            values["grade"] = ""
        if c.form or any(values.values()):
            c.form = values
        c.notes = field(d, "notes", 4000)
        if not c.participant:
            c.status = field(d, "status")
            if c.status not in STATES:
                abort(400)
            c.line = d.get("line")
            if c.line is not None:
                db.get_or_404(Line, c.line)
            c.needs_route = not c.line and d.get("needs_route") is True
            if c.status == "Abgesagt":
                c.archived = now()
        if d.get("reviewed"):
            c.review = False
        c.log(f"Bearbeitet · {c.status}", actor)
    else:
        abort(400)
    db.session.commit()
    return {"ok": True}
