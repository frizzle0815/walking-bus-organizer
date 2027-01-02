"""Öffentliche Projektion und geschützte Verwaltung."""

import re
from .maintenance import anniversary
import phonenumbers
from flask import abort, Blueprint, current_app, make_response, request, g
from .models import db, Settings, Child, Admin, Line, LoginPolicy, MailJob, now
from .security import limit
from . import mail, spam, turnstile

bp = Blueprint("api", __name__)
SYMBOLS = {
    "star": "⭐ Stern",
    "moon": "🌙 Mond",
    "sun": "☀️ Sonne",
    "heart": "❤️ Herz",
    "clover": "🍀 Kleeblatt",
    "tree": "🌳 Baum",
    "butterfly": "🦋 Schmetterling",
    "rocket": "🚀 Rakete",
}
GREETING = """Hallo 👋
vielen Dank für eure Anmeldung beim Walking Bus! 😊
Wir freuen uns sehr über euer Interesse und würden gerne gemeinsam mit euch schauen, wie wir euren Schulweg organisieren können.

Wann passt es euch für einen kurzen Austausch?

Liebe Grüße
Euer Walking-Bus-Team"""
STATES = ["Neu", "Kontaktiert", "Warteliste"]
PROFILE = ["school", "address", "initiative", "intro", "contact", "legal", "privacy", "faq"]


def invalid(key, message):
    # Die Familie kann vom letzten Schritt aus direkt das betroffene Feld korrigieren.
    abort(make_response({"field": key, "error": message}, 400))


def field(data, key, size=100, required=False):
    value = data.get(key, "")
    if (
        not isinstance(value, str)
        or len(value) > size
        or (required and not value.strip())
        or "\x00" in value
    ):
        invalid(key, f"Bitte Eingabe prüfen (maximal {size} Zeichen).")
    return value.strip()


def point(p):
    if p is None:
        return
    if (
        not isinstance(p, list)
        or len(p) != 2
        or not all(type(x) in (float, int) and abs(x) <= m for x, m in zip(p, (90, 180)))
    ):
        invalid("point", "Bitte wählt einen gültigen Kartenpunkt.")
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
        turnstile=turnstile.config().mode != "local",
        profile=p,
        tiles=current_app.config["TILES"],
        lines=[dict(id=l.id, **l.published) for l in Line.query.all() if l.published],
    )


def phone(d, key, required):
    raw = field(d, key, 35)
    if not raw:
        if required:
            invalid(key, "Bitte die Handynummer ergänzen.")
        return ""
    message = "Bitte eine gültige Handynummer eingeben, z. B. 0171 1234567."
    if not re.fullmatch(r"(?:0|\+)[0-9 ()/.-]+", raw):
        invalid(key, message)
    try:
        n = phonenumbers.parse(raw, "DE")
        if phonenumbers.number_type(n) != phonenumbers.PhoneNumberType.MOBILE:
            invalid(key, message)
        if phonenumbers.is_valid_number(n):
            return phonenumbers.format_number(n, phonenumbers.PhoneNumberFormat.E164)
    except phonenumbers.NumberParseException:
        pass
    invalid(key, message)


def signup_form(d):
    result = {
        k: field(d, k, 200, k in ("first", "last", "parent"))
        for k in ("first", "last", "parent", "second", "grade")
    }
    result.update(
        phone=phone(d, "phone", True),
        phone2=phone(d, "phone2", bool(result["second"])),
        point=point(d.get("point")),
        message=field(d, "message", 1500),
        help=field(d, "help", 50),
        wish=field(d, "wish", 100),
    )
    if result["phone2"] and not result["second"]:
        invalid("second", "Bitte den Namen zur zweiten Handynummer ergänzen.")
    if result["grade"] not in [*profile().profile["grades"], "Noch unbekannt"]:
        invalid("grade", "Die Klasse ist nicht mehr verfügbar. Bitte neu auswählen.")
    if result["point"] is None:
        invalid("point", "Bitte setzt euren Startpunkt auf der Karte.")
    if d.get("consent") is not True or d.get("website"):
        abort(400)
    return result


@bp.post("/api/apply")
def apply():
    limit("apply", 30)
    p = profile()
    if not p.profile.get("online"):
        abort(404)
    ticket = spam.check_ticket()
    values = signup_form(request.json)
    wishes = {l.published["name"] for l in Line.query.all() if l.published}
    if values["wish"] not in wishes | {"", "Keine passende Linie"}:
        invalid("wish", "Die Wunschlinie ist nicht mehr verfügbar. Bitte neu auswählen.")
    response, reasons = spam.screen(ticket, values)
    if response:
        return response
    child = Child(
        form=values, status="Warteliste" if values["wish"] == "Keine passende Linie" else "Neu"
    )
    child.history = []
    child.log(f"Interesse angemeldet · Datenschutz bestätigt (Stand {p.version})", "Familie")
    db.session.add(child)
    if reasons:
        child.status = spam.REVIEW
        child.expires = now() + 14 * 86400
        child.log(" · ".join(reasons), "Spam-Schutz")
    mail.enqueue(child, review=bool(reasons))
    db.session.commit()
    return {"ok": True}, 201


@bp.get("/api/admin/state")
def state():
    a = g.admin
    p = profile()
    return dict(
        profile=p.profile,
        version=p.version,
        tiles=current_app.config["TILES"],
        states=STATES,
        mail=mail.settings(a.id),
        protection=turnstile.settings(),
        symbols=SYMBOLS,
        whatsapp=p.whatsapp or GREETING,
        defaultWhatsapp=GREETING,
        require2fa=db.session.get(LoginPolicy, 1).require_2fa,
        lines=[
            dict(id=l.id, draft=l.draft, published=l.published, version=l.version)
            for l in Line.query.all()
        ],
        children=[
            c.data()
            for c in Child.query.filter(db.or_(Child.expires.is_(None), Child.expires > now())).order_by(
                Child.created.desc(), Child.id.desc()
            )
        ],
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


@bp.post("/api/admin/communication")
def communication():
    p = profile()
    check(p, request.json)
    p.whatsapp = field(request.json, "whatsapp", 2000) or None
    db.session.commit()
    return {"ok": True}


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


def symbol_value(d):
    symbol = field(d, "symbol", 16)
    if symbol and symbol not in SYMBOLS:
        abort(400)
    return symbol or None


def set_symbol(c, symbol):
    if c.symbol != symbol:
        c.symbol = symbol
        c.log("Gruppe · " + SYMBOLS.get(symbol, "Ohne Gruppe"), g.admin.name)


@bp.post("/api/admin/group")
def group():
    d = request.json
    items = d.get("children")
    if not isinstance(items, list) or not items or "symbol" not in d:
        abort(400)
    symbol = symbol_value(d)
    versions = {}
    for item in items:
        if not isinstance(item, dict) or type(item.get("id")) is not int or item["id"] in versions:
            abort(400)
        versions[item["id"]] = item
    # In fester Reihenfolge sperren und erst nach vollständiger Prüfung schreiben.
    children = (
        Child.query.filter(Child.id.in_(versions), Child.archived.is_(None), Child.status != spam.REVIEW)
        .order_by(Child.id)
        .with_for_update()
        .all()
    )
    if len(children) != len(versions):
        abort(409, "Auswahl inzwischen geändert. Bitte aktualisieren.")
    for c in children:
        check(c, versions[c.id])
    for c in children:
        set_symbol(c, symbol)
    db.session.commit()
    return {"children": [c.data() for c in children]}


@bp.post("/api/admin/child")
def child():
    d = request.json
    op = d.get("op")
    allowed = {
        "update": {"status", "notes", "symbol"},
        "assign": {"line", "lineVersion"},
        "restore": set(),
        "approve": set(),
        "erase": set(),
    }
    if not isinstance(op, str) or op not in allowed or type(d.get("id")) is not int:
        abort(400)
    if d.keys() - {"id", "version", "op"} - allowed[op]:
        abort(400, "Die Angaben der Familie können nicht geändert werden.")
    c = db.get_or_404(Child, d["id"], with_for_update=True)
    check(c, d)
    actor = g.admin.name
    if c.expires is not None and c.expires <= now():
        abort(404)
    if op == "erase":
        MailJob.query.filter_by(child_id=c.id).delete()
        db.session.delete(c)
        db.session.commit()
        return {"ok": True}
    if c.status == spam.REVIEW:
        if op != "approve":
            abort(400)
        c.status = "Warteliste" if c.form.get("wish") == "Keine passende Linie" else "Neu"
        c.expires = None
        c.log("Freigegeben", actor)
        MailJob.query.filter_by(child_id=c.id).delete()
    elif op == "restore" and c.archived is not None:
        c.status = "Neu"
        c.line = c.closed_line = c.archived = c.expires = None
        c.log("Wieder geöffnet", actor)
    elif op == "update" and c.archived is None:
        if "status" in d:
            if d["status"] not in STATES:
                abort(400)
            if c.status != d["status"]:
                c.status = d["status"]
                c.log("Status · " + c.status, actor)
        if "symbol" in d:
            set_symbol(c, symbol_value(d))
        if "notes" in d:
            c.notes = field(d, "notes", 4000)
    elif op == "assign" and c.archived is None:
        if type(d.get("line")) is not int:
            abort(400)
        route = db.get_or_404(Line, d["line"], with_for_update=True)
        check(route, {"version": d.get("lineVersion")})
        c.line = route.id
        c.closed_line = route.draft["name"]
        c.status = "Zugeordnet"
        c.archived = now()
        c.expires = anniversary(c.archived)
        c.log(f"Zugeordnet · {c.closed_line}", actor)
    else:
        abort(400)
    db.session.commit()
    return {"ok": True, "child": c.data()}
