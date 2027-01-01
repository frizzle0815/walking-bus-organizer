"""Verträge zwischen öffentlicher Anmeldung, Admin-Bereich und Busbetrieb."""

import os
import unittest
from unittest.mock import patch
from uuid import uuid4

import pyotp
from flask import Flask

from app import db as main
from app.models import Participant, RegistrationTransfer
from app.registration_bridge import install
from mitlaufen import create_app, initialize, security, worker
from mitlaufen.models import Child, Settings, Sync, Ticket, now, db
from .bus_case import BusCase

ORIGIN = "https://familien.example"
FORM = dict(
    first="Ella",
    last="Musterfrau",
    grade="1a",
    parent="Lisa",
    phone="01711234567",
    address="Am Markt",
    consent=True,
)
BUSES = [dict(id=73, name="Parkbus", stations={"2": "Baum"})]


def person(pid, transfer=None):
    return dict(id=pid, name="Ella", bus=73, station=2, transfer=transfer)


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
        db.session.get(Sync, 1).buses = BUSES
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

    def test_privacy_and_validation(self):
        self.post("apply", 201, **FORM)
        self.post("apply", 201, **{**FORM, "address": "", "point": [51.123, 6.456]})
        for invalid in [
            dict(phone="x"),
            dict(address=""),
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

    def test_draft_transfer_archive_and_manual_relink(self):
        self.setup_factor()
        draft = dict(name="Grün", points=[[51, 6], [51, 7]], color="#208842", bus=73)
        ident = self.post("admin/line", op="save", **draft)["id"]
        self.assertFalse(self.client.get("/api/public").json["lines"])
        self.post("admin/line", id=ident, version=1, op="publish", **draft)
        self.assertEqual(self.client.get("/api/public").json["lines"][0]["name"], "Grün")
        self.post("apply", 201, **FORM)
        c = Child.query.one()
        cid = c.id
        self.post("admin/child", 400, op="transfer", id=cid, version=c.version, display="Ella")
        self.post(
            "admin/child", op="save", id=cid, version=c.version, line=ident, status="Zugesagt", **FORM
        )
        self.post("admin/child", op="transfer", id=cid, version=c.version, display="Ella")
        transfer = c.transfer
        worker.reconcile(BUSES, [person(152, transfer)], [])
        self.assertEqual(c.participant, 152)
        self.assertEqual(c.stop, "Baum")
        worker.reconcile([], [], [])
        self.assertFalse(c.archived)
        deleted = [dict(id=152, deleted=now(), detail=person(152, transfer))]
        worker.reconcile(BUSES, [person(193)], deleted)
        self.assertTrue(c.archived)
        self.assertEqual(Child.query.count(), 2)
        other = Child.query.filter_by(participant=193).one()
        self.post(
            "admin/child",
            op="link",
            id=cid,
            version=c.version,
            other=other.id,
            otherVersion=other.version,
        )
        worker.reconcile(BUSES, [person(193)], deleted)
        self.assertEqual(Child.query.count(), 1)
        self.assertEqual(c.participant, 193)
        self.assertFalse(c.archived)
        self.assertEqual(c.form["last"], "Musterfrau")
        worker.reconcile(BUSES, [{**person(193), "name": "E."}], deleted)
        self.assertTrue(c.review)
        self.assertEqual(c.form["first"], "Ella")

    def test_preserve_wish_suppress_duplicates_and_reject_stale_changes(self):
        self.setup_factor()
        self.post("apply", 201, **FORM, wish="Keine passende Linie")
        c = Child.query.one()
        self.post("admin/child", op="save", id=c.id, version=c.version, status="Kontaktiert", **FORM)
        self.assertEqual(c.form["wish"], "Keine passende Linie")
        self.post("admin/child", 409, op="erase", id=c.id, version=c.version - 1)
        worker.reconcile(BUSES, [person(21)], [])
        other = Child.query.filter_by(participant=21).one()
        self.post(
            "admin/child",
            op="dismiss",
            id=c.id,
            version=c.version,
            other=other.id,
            otherVersion=other.version,
        )
        self.assertIn(c.id, other.dismissed)
        self.assertIn(other.id, c.dismissed)

    def test_expiry_and_no_auto_merge(self):
        self.post("apply", 201, **FORM)
        worker.reconcile(BUSES, [person(1), person(2)], [])
        self.assertEqual(Child.query.count(), 3)
        worker.reconcile(BUSES, [person(1)], [dict(id=2, deleted=now() - 367 * 86400, detail=person(2))])
        worker.cleanup()
        self.assertEqual(Child.query.count(), 2)


class Bridge(BusCase):
    def test_idempotent_transfer_and_explicit_deletion(self):
        key = "a" * 32
        app = Flask("test-bridge")
        app.config.update(self.app.config)
        main.init_app(app)
        engine = main.engine
        with app.app_context():
            main.engines[None] = engine
        with patch.dict(os.environ, REGISTRATION_ENABLED="1", REGISTRATION_TOKEN=key):
            install(app)
            client = app.test_client()
            prefix = "/internal/registration/"
            headers = {"Authorization": "Bearer " + key}
            self.assertEqual(client.get(prefix + "participants").status_code, 403)
            data = dict(transfer=str(uuid4()), name="Ella", bus=73)

            def send():
                return client.post(prefix + "participants", json=data, headers=headers)

            result = send()
            self.assertEqual(result.status_code, 201)
            pid = result.json["id"]
            self.assertEqual(send().json["id"], pid)
            main.session.expire_all()
            self.assertIsNone(main.session.get(Participant, pid).station_id)
            self.assertEqual(self.client.delete(f"/api/participants/{pid}").status_code, 200)
            deleted = client.get(prefix + "changes", headers=headers).json
            self.assertEqual(deleted[0]["id"], pid)
            self.assertEqual(send().json["id"], pid)
            self.assertTrue(send().json["deleted"])
            client.post(prefix + "changes", json={"ack": [pid]}, headers=headers)
            self.assertIsNone(main.session.get(RegistrationTransfer, pid).snapshot)
            self.assertIsNone(main.session.get(Participant, pid))
