"""Eigenständige Registrierung ohne Zugriff auf Betriebsdaten."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
from ipaddress import ip_network
import os
import re
from threading import Barrier
import unittest
from unittest.mock import patch
from uuid import uuid4

import pyotp
from sqlalchemy.engine import make_url
from sqlalchemy.schema import CreateSchema, DropSchema

from mitlaufen import create_app, initialize, mail, maintenance, security, turnstile
from mitlaufen.models import (
    Admin,
    Child,
    Line,
    MailAccount,
    MailConfig,
    MailJob,
    Protection,
    Settings,
    SignupEvent,
    SignupTicket,
    Ticket,
    now,
    db,
)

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
        config = dict(
            SECRET_KEY="s" * 32, ORIGIN=ORIGIN, TESTING=True, SQLALCHEMY_DATABASE_URI="sqlite://"
        )
        url = make_url(os.getenv("TEST_TOKEN_DB", "sqlite://"))
        if url.get_backend_name() == "postgresql":
            schema = "mitlaufen_test_" + uuid4().hex
            config.update(
                SQLALCHEMY_DATABASE_URI=url,
                SQLALCHEMY_ENGINE_OPTIONS={"connect_args": {"options": f"-csearch_path={schema}"}},
            )
        app = create_app(config)
        ctx = app.app_context()
        ctx.push()
        self.addCleanup(ctx.pop)
        if db.engine.dialect.name == "postgresql":
            engine = db.engine
            with engine.begin() as conn:
                conn.execute(CreateSchema(schema))
                self.assertEqual(conn.scalar(db.select(db.func.current_schema())), schema)

            def cleanup_schema():
                db.session.remove()
                with engine.begin() as conn:
                    conn.execute(DropSchema(schema, cascade=True))
                engine.dispose()

            self.addCleanup(cleanup_schema)
        initialize()
        self.client = app.test_client()
        self.invite = security.invitation("Admin")
        self.pw = dict(name="Admin", password="test-password")
        db.session.get(Settings, 1).profile = dict(school="Schule", online=True, grades=["1a"])
        db.session.commit()

    def post(self, path, expected=200, **body):
        if path == "apply" and "ticket" not in body:
            body.update(self.post("signup/start"))
        response = self.client.post("/api/" + path, json=body, headers={"Origin": ORIGIN})
        if path == "apply" and response.status_code == 202 and expected == 201:
            check = response.json
            body["proof"] = hashlib.pbkdf2_hmac(
                "sha256", body["ticket"].encode(), check["challenge"].encode(), check["iterations"]
            ).hex()
            response = self.client.post("/api/apply", json=body, headers={"Origin": ORIGIN})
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
            },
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
            conn.exec_driver_sql("ALTER TABLE mail_account DROP COLUMN last_review")
            conn.exec_driver_sql("ALTER TABLE mail_job DROP COLUMN review")
            conn.exec_driver_sql("DROP TABLE protection")
            conn.exec_driver_sql("ALTER TABLE child DROP COLUMN symbol")
            conn.exec_driver_sql("ALTER TABLE settings DROP COLUMN whatsapp")
        initialize()
        initialize()
        self.assertEqual(Protection.query.one().mode, "local")
        self.assertEqual(MailJob.query.all(), [])
        self.assertEqual(MailAccount.query.all(), [])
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

    smtp = dict(
        op="save",
        revision=0,
        host="smtp.example.org",
        port=587,
        username="account",
        password="app-PW-abc",
        name="Laufgruppe",
        sender="team@example.org",
        enabled=True,
    )

    def verify_mail(self):
        self.setup_factor()
        self.post("admin/mail", **self.smtp)
        with patch.object(mail, "send") as send:
            self.post("admin/mail", op="verify", address="someone@example.org")
            code = re.search(r"\d{8}", send.call_args.args[3]).group()
        self.post("admin/mail", op="confirm", code=code)
        return MailAccount.query.one()

    def test_smtp_private_and_fresh(self):
        self.post("admin/mail", 401, **self.smtp)
        self.setup_factor()
        for change in (
            dict(host="127.0.0.1"),
            dict(port=25),
            dict(sender="a@example.org\nBcc: other"),
            dict(password=""),
        ):
            self.post("admin/mail", 400, **(self.smtp | change))
        saved = self.post("admin/mail", **self.smtp)
        self.assertNotIn("password", saved["mail"])
        secret = self.smtp["password"]
        self.assertNotIn(secret, self.client.get("/api/admin/state").text)
        self.assertNotIn("smtp.example.org", self.client.get("/api/public").text)
        cfg = MailConfig.query.one()
        self.assertNotIn(secret.encode(), cfg.encrypted)
        self.assertNotIn(b"smtp.example.org", cfg.encrypted)
        change = self.smtp | dict(revision=1, password="")
        self.post("admin/mail", 400, **(change | dict(host="other.example.org")))
        self.post("admin/mail", **change)
        self.assertEqual(mail.read_config(cfg)["password"], secret)
        self.post("admin/mail", 409, **change)
        Ticket.query.one().verified = now() - 301
        db.session.commit()
        self.post("admin/mail", 403, **(change | dict(revision=2)))
        with patch.object(
            mail.socket, "getaddrinfo", return_value=[(2, 1, 6, "", ("192.168.1.10", 587))]
        ):
            with self.assertRaises(OSError):
                mail.public_socket("smtp.example.org", 587, 1)

    def test_confirmation_expiry_and_limits(self):
        self.setup_factor()
        self.post("admin/mail", **self.smtp)
        with patch.object(mail, "send") as send:
            self.post("admin/mail", 400, op="test")
            self.post("admin/mail", op="verify", address="abc@example.org")
            code = re.search(r"\d{8}", send.call_args.args[3]).group()
            self.post("admin/mail", 400, op="confirm", code="invalid")
            self.post("apply", 201, **FORM)
            self.assertEqual(MailJob.query.count(), 0)
            MailAccount.query.one().expires = now() - 1
            db.session.commit()
            self.post("admin/mail", 400, op="confirm", code=code)
            maintenance.cleanup()
            self.assertIsNone(MailAccount.query.one().pending)
            self.post("admin/mail", op="verify", address="abc@example.org")
            self.post("admin/mail", 429, op="verify", address="abc@example.org")
            self.assertEqual(send.call_count, 2)

    def test_notification_retry_and_privacy(self):
        owner = self.verify_mail().owner
        with patch.object(mail, "send", side_effect=OSError("secret details")) as failed:
            self.post("apply", 201, **FORM)
            self.post("apply", 201, **FORM)
            self.assertEqual(Child.query.count(), 1)
            failed.assert_not_called()
            mail.dispatch()
            mail.dispatch()
            failed.assert_called_once()
        job = MailJob.query.one()
        self.assertEqual(job.attempts, 1)
        self.assertIsNone(job.sent)
        self.assertNotIn("secret details", mail.settings(owner)["error"])
        retry = job.due + 1
        db.session.remove()
        with patch.object(mail, "now", return_value=retry), patch.object(mail, "send") as sent:
            mail.dispatch()
            mail.dispatch()
            sent.assert_called_once()
            _, recipient, subject, body, identifier = sent.call_args.args
            self.assertEqual(identifier, failed.call_args.args[-1])
            self.assertEqual(recipient, "someone@example.org")
            self.assertIn(ORIGIN + "/admin", body)
            for private in ("Ella", "Musterfrau", "Lisa", "1711234567", "51.1"):
                self.assertNotIn(private, subject + body)
        self.assertEqual(mail.settings(owner)["queued"], 0)
        self.post("admin/mail", op="remove")
        self.assertEqual(MailAccount.query.count() + MailJob.query.count(), 0)

    def test_batch_and_admin_recipients(self):
        self.verify_mail()
        for name, active in (("Anna", True), ("Tim", False)):
            person = Admin(name=name, active=active)
            db.session.add(person)
            db.session.flush()
            db.session.add(MailAccount(owner=person.id, address=name + "@example.org"))
        for i in range(7):
            child = Child()
            db.session.add(child)
            mail.enqueue(child)
        db.session.commit()
        self.assertEqual(MailJob.query.count(), 14)
        with patch.object(mail, "send") as send:
            mail.dispatch()
            self.assertEqual(send.call_count, 10)
            self.assertEqual(MailJob.query.filter_by(summary=True).count(), 4)
            with patch.object(mail, "now", return_value=now() + 901):
                mail.dispatch()
                self.assertEqual(send.call_count, 12)
                self.assertIn("2 neue", send.call_args.args[2])
        security.invitation("Anna", Admin.query.filter_by(name="Anna").one())
        self.assertEqual(MailJob.query.count(), 7)

    def test_review_approval_and_expiry(self):
        self.verify_mail()
        self.post("apply", 201, **FORM, message="www.example.org", wish="Keine passende Linie")
        child = Child.query.one()
        self.assertEqual(child.status, "Prüfen")
        self.assertEqual(MailJob.query.one().review, "new")
        with patch.object(mail, "send") as sent:
            mail.dispatch()
            sent.assert_called_once()
            self.assertIn("/admin#pruefen", sent.call_args.args[3])
            self.assertNotIn("Ella", sent.call_args.args[3])
        self.update_child(child, 400, status="Neu")
        data = dict(id=child.id, version=child.version)
        self.post("admin/group", 409, children=[data], symbol="star")
        self.post("admin/child", op="approve", **data)
        self.assertIsNone(child.expires)
        self.assertEqual(child.status, "Warteliste")
        self.assertEqual(MailJob.query.count(), 0)
        with patch.object(mail, "send") as sent:
            mail.dispatch()
            sent.assert_not_called()
        self.post("apply", 201, **FORM, message="Casino")
        self.assertEqual(Child.query.filter_by(status="Prüfen").count(), 1)
        with patch.object(maintenance, "now", return_value=now() + 14 * 86400 + 1):
            maintenance.cleanup()
        self.assertEqual(Child.query.count(), 1)
        self.assertEqual(SignupEvent.query.count(), 0)

    def test_signup_ticket_and_challenge(self):
        self.post("apply", 400, ticket=None, **FORM)
        expired = self.post("signup/start")
        SignupTicket.query.one().created = now() - 3601
        db.session.commit()
        self.post("apply", 410, **expired, **FORM)
        current = self.post("signup/start")
        self.post("apply", 400, **current, **FORM, website="spam")
        self.post("apply", 202, **current, **FORM, message="www.example.org")
        self.post("apply", 400, **current, **FORM, message="www.example.org", proof="wrong")
        self.assertEqual(Child.query.count(), 0)
        current = self.post("signup/start")
        self.post("apply", 201, **current, **FORM)
        self.post("apply", 410, **current, **FORM)
        self.assertEqual(Child.query.count(), 1)

    def test_siblings_and_proxy(self):
        for first in ("Emma", "Paul", "Anna", "Otto"):
            self.post("apply", 201, **(FORM | dict(first=first)))
        self.assertEqual(Child.query.filter_by(status="Neu").count(), 3)
        self.assertEqual(Child.query.filter_by(status="Prüfen").one().form["first"], "Otto")
        event = SignupEvent.query.first()
        self.assertNotIn("1711234567", event.phone)
        self.assertNotIn("127.0.0.1", event.ip)
        app = self.client.application
        with app.test_request_context(
            "/",
            environ_base={"REMOTE_ADDR": "10.1.2.3"},
            headers={"X-Forwarded-For": "1.1.1.1, 198.51.100.42, 10.1.2.2"},
        ):
            self.assertEqual(security.client_ip(), "10.1.2.3")
            app.config["TRUSTED_PROXIES"] = (ip_network("10.1.2.0/24"),)
            self.assertEqual(security.client_ip(), "198.51.100.42")

    def test_concurrent_signup_and_dispatch(self):
        if db.engine.dialect.name != "postgresql":
            self.skipTest("Zeilensperren benötigen PostgreSQL")
        self.verify_mail()
        app = self.client.application
        barrier = Barrier(2, timeout=10)
        clients = [app.test_client(), app.test_client()]
        headers = {"Origin": ORIGIN}
        tickets = [c.post("/api/signup/start", json={}, headers=headers).json for c in clients]
        SignupTicket.query.update({"created": now() - 30})
        db.session.commit()

        def apply(i):
            barrier.wait()
            return clients[i].post("/api/apply", json=FORM | tickets[i], headers=headers).status_code

        def deliver(i):
            with app.app_context():
                barrier.wait()
                mail.dispatch()

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(list(pool.map(apply, range(2))), [201, 201])
            self.assertEqual(Child.query.count(), 1)
            self.assertEqual(MailJob.query.count(), 1)
            with patch.object(mail, "send") as send:
                list(pool.map(deliver, range(2)))
                send.assert_called_once()

    def test_ip_threshold_and_ticket_binding(self):
        for i in range(4):
            self.post("apply", 201, **(FORM | dict(first="Kind" + str(i), phone="0171123456" + str(i))))
        ticket = self.post("signup/start")
        foreign = self.client.application.test_client()
        self.assertEqual(
            foreign.post("/api/apply", json=FORM | ticket, headers={"Origin": ORIGIN}).status_code, 410
        )
        SignupTicket.query.update({"created": now() - 30})
        db.session.commit()
        self.post("apply", 202, **ticket, **FORM)
        self.post("apply", 201, **ticket, **FORM)
        self.assertEqual(Child.query.filter_by(status="Neu").count(), 5)
        self.post("apply", 201, **(FORM | dict(first="Karl")))
        self.assertIn("Netz", Child.query.filter_by(status="Prüfen").one().history[-1]["action"])

    def test_review_digest_reminder_and_regular_delivery(self):
        self.verify_mail()
        with patch.object(mail, "send") as send:
            self.post("apply", 201, **FORM, message="www.example.org")
            mail.dispatch()
            send.assert_called_once()
            self.post("apply", 201, **FORM, message="Casino")
            self.post("apply", 201, **FORM, message="www.example.de")
            self.post("apply", 201, **FORM)
            mail.dispatch()
            self.assertEqual(send.call_count, 2)
            self.assertIn("Neue Anmeldung beim", send.call_args.args[2])
            with patch.object(mail, "now", return_value=now() + 86401):
                mail.dispatch()
            self.assertEqual(send.call_count, 3)
            self.assertIn("(2)", send.call_args.args[3])
            with patch.object(mail, "now", return_value=now() + 7 * 86400 + 60):
                mail.dispatch()
                mail.dispatch()
            self.assertEqual(send.call_count, 4)
            self.assertIn("Erinnerung", send.call_args.args[2])
            self.assertIn("(3)", send.call_args.args[3])

    def test_bad_proxy_config_is_safe(self):
        for bad in ("https://synology.example", "0.0.0.0/0", "::/0", "127.0.0.1,invalid"):
            app = create_app(
                dict(
                    SECRET_KEY="s" * 32,
                    ORIGIN=ORIGIN,
                    TESTING=True,
                    SQLALCHEMY_DATABASE_URI="sqlite://",
                    TRUSTED_PROXIES=bad,
                )
            )
            self.assertEqual(app.config["TRUSTED_PROXIES"], ())
            with app.test_request_context(
                "/", environ_base={"REMOTE_ADDR": "10.1.1.1"}, headers={"X-Forwarded-For": "1.2.3.4"}
            ):
                self.assertEqual(security.client_ip(), "10.1.1.1")
                self.assertIn("Ungültig", security.proxy_status())

    widget = dict(
        op="save", revision=0, mode="always", sitekey="public-widget-key", secret="test-only-secret"
    )

    def test_protection_private_and_test(self):
        self.post("admin/protection", 401, **self.widget)
        self.setup_factor()
        self.assertFalse(self.client.get("/api/public").json["turnstile"])
        self.assertEqual(self.client.get("/turnstile-widget").status_code, 404)
        self.post("admin/protection", 400, **(self.widget | dict(secret="")))
        self.post("admin/protection", **self.widget)
        self.assertNotIn(b"test-only-secret", Protection.query.one().encrypted)
        for path in ("/api/public", "/api/admin/state", "/turnstile-widget"):
            self.assertNotIn("test-only-secret", self.client.get(path).text)
        self.assertNotIn(
            "challenges.cloudflare.com", self.client.get("/admin").headers["Content-Security-Policy"]
        )
        self.assertIn(
            "challenges.cloudflare.com",
            self.client.get("/turnstile-widget").headers["Content-Security-Policy"],
        )
        self.post("admin/protection", 409, **self.widget)
        self.post(
            "admin/protection",
            400,
            **(self.widget | dict(revision=1, sitekey="another-widget", secret="")),
        )
        with patch.object(turnstile.requests, "post") as check:
            check.return_value.status_code = 200
            check.return_value.json.side_effect = [
                dict(success=True, hostname="familien.example", action="setup"),
                {"success": False, "error-codes": ["timeout-or-duplicate"]},
            ]
            result = self.post(
                "admin/protection", op="test", revision=1, **{"cf-turnstile-response": "abc"}
            )
            self.assertIsNotNone(result["protection"]["tested"])
            self.assertEqual(check.call_count, 2)
        self.assertEqual(Child.query.count(), 0)
        self.post("admin/protection", op="save", revision=1, mode="local")
        self.assertFalse(self.client.get("/api/public").json["turnstile"])

    def cf_submit(self, expected, **payload):
        data = FORM | self.post("signup/start") | payload
        answer = self.post("apply", 202, **data)
        self.assertTrue(answer["turnstile"])
        proof = hashlib.pbkdf2_hmac(
            "sha256", data["ticket"].encode(), answer["challenge"].encode(), answer["iterations"]
        ).hex()
        self.post("apply", expected, **data, proof=proof)

    def test_turnstile_server_validation_and_fallback(self):
        self.setup_factor()
        self.post("admin/protection", **self.widget)
        token = {"cf-turnstile-response": "test-token"}
        valid = dict(success=True, action="signup", hostname="familien.example")
        with patch.object(turnstile.requests, "post") as check:
            self.cf_submit(400)
            self.cf_submit(400, **{"cf-turnstile-response": "a" * 2049})
            check.assert_not_called()
            check.return_value.status_code = 200
            for bad in (
                dict(success=False),
                dict(success=1),
                dict(hostname="evil.example"),
                dict(action="setup"),
            ):
                check.return_value.json.return_value = valid | bad
                self.cf_submit(400, **token)
            self.assertEqual(Child.query.count(), 0)
            check.return_value.json.return_value = valid
            self.cf_submit(201, **token)
            self.assertEqual(Child.query.one().status, "Neu")
            self.assertEqual(
                check.call_args.kwargs["data"], dict(secret="test-only-secret", response="test-token")
            )
            self.assertFalse(check.call_args.kwargs["allow_redirects"])
            check.return_value.json.return_value = {
                "success": False,
                "error-codes": ["timeout-or-duplicate"],
            }
            self.cf_submit(410, first="Hans", **token)
            check.side_effect = turnstile.requests.Timeout()
            self.cf_submit(201, first="Hans", **token)
            self.cf_submit(201, first="Anita", turnstileUnavailable=True)
            self.assertEqual(Child.query.filter_by(status="Prüfen").count(), 2)
            self.assertEqual(Protection.query.one().error, turnstile.UNAVAILABLE)

    def test_turnstile_only_for_suspicious_attempts(self):
        self.setup_factor()
        self.post("admin/protection", **(self.widget | dict(mode="auto")))
        ticket = self.post("signup/start")
        SignupTicket.query.update({"created": now() - 30})
        db.session.commit()
        with patch.object(turnstile.requests, "post") as check:
            self.post("apply", 201, **FORM, **ticket)
            check.assert_not_called()
            check.return_value.status_code = 200
            check.return_value.json.return_value = dict(
                success=True, action="signup", hostname="familien.example"
            )
            self.cf_submit(201, message="www.example.org", **{"cf-turnstile-response": "abc"})
            self.assertEqual(Child.query.filter_by(status="Prüfen").count(), 1)
