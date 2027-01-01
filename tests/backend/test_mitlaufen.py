"""Eigenständige Registrierung ohne Zugriff auf Betriebsdaten."""

from datetime import datetime, timezone
import unittest
from unittest.mock import patch

import pyotp
from mitlaufen import create_app, initialize, security, maintenance
from mitlaufen.models import Child, Settings, Line, Ticket, now, db

ORIGIN = "https://familien.example"
FORM = dict(
    first="Ella",
    last="Musterfrau",
    grade="1a",
    parent="Lisa",
    phone="01711234567",
    point=[51.1, 6.4],
    consent=True,
)


class Families(unittest.TestCase):
    def setUp(self):
        app = create_app(
            dict(SECRET_KEY="s" * 32, ORIGIN=ORIGIN, TESTING=True, SQLALCHEMY_DATABASE_URI="sqlite://")
        )
        ctx = app.app_context()
        ctx.push()
        self.addCleanup(ctx.pop)
        initialize()
        self.client = app.test_client()
        self.invite = security.invitation("Admin")
        self.pw = dict(name="Admin", password="test-password")
        db.session.get(Settings, 1).profile = dict(school="Schule", online=True, grades=["1a"])
        db.session.commit()

    def post(self, path, expected=200, **body):
        response = self.client.post("/api/" + path, json=body, headers={"Origin": ORIGIN})
        self.assertEqual(response.status_code, expected, response.get_json())
        return response.get_json()

    def setup_factor(self):
        self.post("login", invite=self.invite, **self.pw)
        seed = self.post("factor/start", method="totp")["secret"]
        self.code = pyotp.TOTP(seed).now()
        return self.post("factor/finish", code=self.code)["codes"]

    def test_second_factor_recovery_and_revocation(self):
        codes = self.setup_factor()
        self.post("admin/security", 400, op="removeTotp")
        self.post("logout")
        self.post("login", 403, invite=self.invite, **self.pw)
        self.post("login", **self.pw)
        self.assertEqual(self.client.get("/api/admin/state").status_code, 401)
        self.post("factor/finish", 403, code=self.code)
        self.post("factor/finish", code=codes[0])
        self.assertEqual(self.client.get("/api/admin/state").status_code, 200)
        self.post("logout")
        self.post("login", **self.pw)
        self.post("factor/finish", 403, code=codes[0])
        self.assertEqual(self.client.get("/api/admin/state").status_code, 401)

    def test_passkey_bound_to_origin_session_and_expiry(self):
        self.post("login", invite=self.invite, **self.pw)
        opts = self.post("factor/start")
        self.assertEqual(opts["rp"]["id"], "familien.example")
        self.assertEqual(opts["authenticatorSelection"]["userVerification"], "required")
        self.assertEqual(opts["authenticatorSelection"]["residentKey"], "required")
        self.assertEqual(
            self.client.post(
                "/api/factor/start", json={}, headers={"Origin": "https://other.example"}
            ).status_code,
            403,
        )
        self.post("factor/finish", 403, credential={})
        self.assertEqual(self.client.get("/api/admin/state").status_code, 401)
        self.post("factor/start")
        t = Ticket.query.one()
        t.challenge = {**t.challenge, "until": now() - 1}
        db.session.commit()
        self.post("factor/finish", 403, credential={})

    def test_optional_2fa_and_session_revocation(self):
        off = dict(op="policy", required=False)
        self.post("admin/security", 401, **off)
        self.setup_factor()
        self.assertTrue(self.client.get("/api/admin/state").json["require2fa"])
        self.post("admin/security", 400, op="policy", required="false")
        self.post("admin/security", **off)
        initialize()
        self.post("logout")
        self.post("login", 403, name="Admin", password="wrong")
        self.assertEqual(self.post("login", **self.pw)["stage"], "full")
        state = self.client.get("/api/admin/state").json
        self.assertFalse(state["require2fa"])
        self.assertTrue(state["admin"]["totp"])
        self.post("admin/security", op="policy", required=True)
        self.assertEqual(self.client.get("/api/admin/state").status_code, 401)
        self.assertEqual(self.post("login", **self.pw)["stage"], "login")
        self.post("admin/security", 401, **off)

    def test_password_only_invitation_and_lockout_guard(self):
        self.setup_factor()
        self.post("admin/security", op="policy", required=False)
        invite = self.post("admin/security", op="invite", name="Anna")["invite"]
        self.post("logout")
        self.assertEqual(self.post("login", invite=invite, password="new-password")["stage"], "full")
        self.post("login", 403, invite=invite, password="new-password")
        self.post("logout")
        self.post("login", **self.pw)
        error = self.post("admin/security", 409, op="policy", required=True)
        self.assertIn("Anna", error["error"])
        self.post("admin/security", op="removeTotp")
        error = self.post("admin/security", 409, op="policy", required=True)
        self.assertIn("Admin", error["error"])

    def test_direct_passkey_requires_fresh_challenge(self):
        options = self.post("passkey/start")
        self.assertFalse(options.get("allowCredentials"))
        self.assertEqual(options["userVerification"], "required")
        self.assertEqual(options["rpId"], "familien.example")
        self.assertIsNone(Ticket.query.one().owner)
        self.assertEqual(self.client.get("/api/admin/state").status_code, 401)
        self.post("passkey/finish", 403, credential={"id": "unknown", "response": {}})
        self.assertEqual(Ticket.query.count(), 0)
        self.post("passkey/finish", 403, credential={})
        self.post("passkey/start")
        Ticket.query.one().until = now() - 1
        db.session.commit()
        self.post("passkey/finish", 403, credential={})
        self.assertEqual(self.client.get("/api/admin/state").status_code, 401)

    def test_signup_errors_identify_the_field_without_storing_a_child(self):
        for key, changes in [
            ("phone", dict(phone="1234")),
            ("phone2", dict(second="Pia")),
            ("second", dict(phone2="01711234568")),
            ("phone2", dict(second="Pia", phone2="1234")),
            ("grade", dict(grade="Alte Klasse")),
            ("point", dict(point=None, address="Am Markt")),
            ("wish", dict(wish="Alte Linie")),
            ("message", dict(message="x" * 1501)),
        ]:
            with self.subTest(field=key):
                error = self.post("apply", 400, **{**FORM, **changes})
                self.assertEqual(error["field"], key)
                self.assertTrue(error["error"])
        self.assertEqual(Child.query.count(), 0)
        self.post("apply", 201, **FORM, second="Pia", phone2="+49 171 1234568")
        self.assertEqual(Child.query.one().form["phone2"], "+491711234568")

    def test_mobile_numbers_and_marker_only(self):
        for number in (
            "123456",
            "221234567",
            "0221 234567",
            "+49 30 12345678",
            "0800 1234567",
            "0171123",
            "017112345678901",
            "Tel. 0171 1234567",
            "0171 1234567 ext 3",
        ):
            for key in ("phone", "phone2"):
                with self.subTest(key=key, number=number):
                    changes = {key: number}
                    if key == "phone2":
                        changes["second"] = "Pia"
                    self.assertEqual(self.post("apply", 400, **{**FORM, **changes})["field"], key)
        self.assertEqual(Child.query.count(), 0)
        self.post(
            "apply",
            201,
            **{
                **FORM,
                "phone": "0049 171 1234567",
                "second": "Pia",
                "phone2": "+43 664 1234567",
                "address": "Am Markt",
                "message": "Ab Mai",
            }
        )
        values = Child.query.one().form
        self.assertNotIn("address", values)
        self.assertEqual(values["point"], FORM["point"])
        self.assertEqual(values["message"], "Ab Mai")
        self.assertEqual(values["phone"], "+491711234567")
        self.assertEqual(values["phone2"], "+436641234567")

    def test_privacy_and_validation(self):
        self.post("apply", 201, **FORM)
        self.post("apply", 201, **{**FORM, "address": "", "point": [51.123, 6.456]})
        for invalid in [
            dict(phone="x"),
            dict(point=None),
            dict(first=""),
            dict(consent=False),
            dict(point=[100, 2]),
        ]:
            self.post("apply", 400, **{**FORM, **invalid})
        self.assertEqual(Child.query.count(), 2)
        data = self.client.get("/api/public").get_data(as_text=True)
        for word in ("Musterfrau", "Lisa", "Markt", "1711234567", "51.123"):
            self.assertNotIn(word, data)
        self.client.set_cookie("auth_token", "bus")
        self.assertEqual(self.client.get("/api/admin/state").status_code, 401)
        self.post("admin/child", 401, op="erase", id=1)

    def setup_line(self):
        self.setup_factor()
        draft = dict(name="Grün", points=[[51, 6], [51, 7]], color="#208842")
        ident = self.post("admin/line", op="save", **draft)["id"]
        self.assertFalse(self.client.get("/api/public").json["lines"])
        self.post("admin/line", id=ident, version=1, op="publish", **draft)
        self.assertEqual(self.client.get("/api/public").json["lines"][0]["name"], "Grün")
        self.post("apply", 201, **FORM, wish="Grün")
        return Child.query.one(), Line.query.one()

    def update_child(self, child, expected=200, **changes):
        return self.post(
            "admin/child", expected, id=child.id, version=child.version, op="update", **changes
        )

    def assign(self, child, line):
        self.update_child(child, notes="Angerufen", status="Kontaktiert")
        self.post(
            "admin/child",
            op="assign",
            id=child.id,
            version=child.version,
            line=line.id,
            lineVersion=line.version,
        )

    def test_private_inline_changes_and_conflict(self):
        child, _ = self.setup_line()
        original = dict(child.form)
        v = child.version
        result = self.update_child(child, notes="Teamnotiz", symbol="star")
        self.assertGreater(result["child"]["version"], v)
        self.post("admin/child", 409, op="update", id=child.id, version=v, notes="Andere Notiz")
        self.update_child(child, status="Kontaktiert")
        self.assertEqual(child.notes, "Teamnotiz")
        self.assertEqual(child.symbol, "star")
        for change in (
            dict(first="Neu"),
            dict(form={}),
            dict(point=None),
            dict(line=1),
            dict(symbol="invalid"),
            dict(status="Zugeordnet"),
            dict(notes="x" * 4001),
        ):
            self.update_child(child, 400, **change)
        self.assertEqual(child.form, original)
        self.update_child(child, symbol="")
        self.assertIsNone(child.symbol)
        self.assertNotIn("Teamnotiz", self.client.get("/api/public").text)

    def test_group_changes_are_atomic_and_private(self):
        child, line = self.setup_line()
        self.post("apply", 201, **FORM)
        other = Child.query.filter(Child.id != child.id).one()

        def selected():
            return [dict(id=c.id, version=c.version) for c in [child, other]]

        stale = selected()
        self.update_child(other, notes="Hallo")
        self.post("admin/group", 409, children=stale, symbol="heart")
        self.assertIsNone(child.symbol)
        self.post("admin/group", children=selected(), symbol="moon")
        self.assertEqual([child.symbol, other.symbol], ["moon", "moon"])
        self.assertNotIn("moon", self.client.get("/api/public").text)
        self.assign(child, line)
        self.post("admin/group", 409, children=selected(), symbol="tree")
        self.update_child(child, 400, notes="Nicht erlaubt")
        self.assertEqual(other.symbol, "moon")

    def test_communication_is_private_and_versioned(self):
        self.setup_factor()
        state = self.client.get("/api/admin/state").json
        self.assertIn("Walking Bus", state["whatsapp"])
        msg = "Privater Text für {Elternname} & {Kind} 👋"
        self.post("admin/communication", version=state["version"], whatsapp=msg)
        self.post("admin/communication", 409, version=state["version"], whatsapp="Alt")
        self.assertEqual(self.client.get("/api/admin/state").json["whatsapp"], msg)
        self.assertNotIn("Privater Text", self.client.get("/api/public").text)
        self.assertNotIn("whatsapp", self.client.get("/api/public").json["profile"])

    def test_upgrade_preserves_registrations_and_settings(self):
        self.post("apply", 201, **FORM)
        db.session.remove()
        with db.engine.begin() as conn:
            conn.exec_driver_sql("ALTER TABLE child DROP COLUMN symbol")
            conn.exec_driver_sql("ALTER TABLE settings DROP COLUMN whatsapp")
        initialize()
        initialize()
        self.assertIsNone(Child.query.one().symbol)
        self.assertEqual(Child.query.one().form["phone"], "+491711234567")
        self.assertIsNone(Settings.query.one().whatsapp)
        self.assertTrue(Settings.query.one().profile["online"])

    def test_assignment_archives_restore_preserves_contact(self):
        child, line = self.setup_line()
        self.assertIsNone(child.archived)
        self.assertIsNone(child.line)
        initial = child.version
        self.assign(child, line)
        self.assertEqual(child.closed_line, "Grün")
        self.assertEqual(child.expires, maintenance.anniversary(child.archived))
        self.assertEqual(child.form["wish"], "Grün")
        state = self.client.get("/api/admin/state").json
        self.assertNotIn("sync", state)
        self.assertNotIn("participant", state["children"][0])
        self.assertNotIn("bus", state["lines"][0])
        self.post("admin/child", 409, op="restore", id=child.id, version=initial)
        self.post("admin/child", op="restore", id=child.id, version=child.version)
        self.assertIsNone(child.line)
        self.assertIsNone(child.archived)
        self.assertIsNone(child.expires)
        self.assertEqual(child.notes, "Angerufen")
        self.assertEqual(child.form["phone"], "+491711234567")
        self.assertEqual(child.status, "Neu")

    def test_expiry_erases_whole_record_and_retains_open_records(self):
        child, line = self.setup_line()
        self.assign(child, line)
        deadline = child.expires
        self.post("apply", 201, **FORM, wish="Keine passende Linie")
        with patch.object(maintenance, "now", return_value=deadline - 1):
            maintenance.cleanup()
            self.assertEqual(Child.query.count(), 2)
        with patch.object(maintenance, "now", return_value=deadline):
            maintenance.cleanup()
            maintenance.cleanup()
            self.assertEqual(Child.query.one().status, "Warteliste")
            self.assertIsNone(Child.query.one().archived)
            self.assertEqual(Line.query.count(), 1)

    def test_legacy_registration_can_be_edited_without_changing_contact(self):
        child, line = self.setup_line()
        old = {**child.form, "address": "Am Markt", "point": None, "phone": "+49221234567"}
        child.form = old
        db.session.commit()
        self.update_child(child, status="Kontaktiert")
        self.assertEqual(child.form["address"], "Am Markt")
        self.assertEqual(child.form["phone"], "+49221234567")
        self.assertIsNone(child.form["point"])

    def test_calendar_anniversary(self):
        stamp = datetime(2024, 2, 29, 11, 45, tzinfo=timezone.utc)
        self.assertEqual(
            maintenance.anniversary(stamp.timestamp()), stamp.replace(year=2025, day=28).timestamp()
        )

    def test_stale_line_and_unsupported_commands_cannot_close_a_child(self):
        child, line = self.setup_line()
        d = dict(id=child.id, version=child.version)
        self.post("admin/child", 409, op="assign", **d, line=line.id, lineVersion=0)
        self.post("admin/child", 404, op="assign", **d, line=999, lineVersion=1)
        self.post("admin/child", 400, op="transfer", **d)
        self.assertIsNone(child.archived)
