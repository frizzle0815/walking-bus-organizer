import os
from ipaddress import ip_network
from pathlib import Path
from urllib.parse import urlparse
import click
from flask import Flask, abort, request, render_template, send_from_directory, g
from sqlalchemy.orm.exc import StaleDataError
from sqlalchemy.exc import IntegrityError
from werkzeug.exceptions import HTTPException

from .models import db, Settings, Admin, LoginPolicy, MailConfig, Protection


def create_app(config=None):
    app = Flask(__name__)
    app.config.update(
        SQLALCHEMY_DATABASE_URI=os.getenv("REGISTRATION_DATABASE_URL"),
        ORIGIN=os.getenv("REGISTRATION_ORIGIN", "").rstrip("/"),
        SECRET_KEY=os.getenv("REGISTRATION_SECRET"),
        TRUSTED_PROXIES=os.getenv("REGISTRATION_TRUSTED_PROXIES", ""),
        MAX_CONTENT_LENGTH=131072,
        TILES=os.getenv("MAP_TILES", "https://tile.openstreetmap.org/{z}/{x}/{y}.png"),
        SQLALCHEMY_ENGINE_OPTIONS={"hide_parameters": True, "pool_pre_ping": True},
    )
    app.config.update(config or {})
    app.config["PROXY_ERROR"] = False
    try:
        networks = tuple(
            ip_network(c.strip()) for c in app.config["TRUSTED_PROXIES"].split(",") if c.strip()
        )
        if any(n.prefixlen == 0 for n in networks):
            raise ValueError
    except ValueError:
        networks = ()
        app.config["PROXY_ERROR"] = True
        app.logger.warning(
            "REGISTRATION_TRUSTED_PROXIES ungültig. Weitergeleitete IP-Adressen werden ignoriert."
        )
    app.config["TRUSTED_PROXIES"] = networks
    origin = urlparse(app.config["ORIGIN"])
    if (
        origin.scheme != "https"
        or not origin.hostname
        or origin.path
        or origin.username
        or origin.query
        or origin.fragment
        or len(app.secret_key or "") < 32
        or urlparse(app.config["TILES"]).scheme != "https"
    ):
        raise ValueError("REGISTRATION_ORIGIN (HTTPS), REGISTRATION_SECRET und MAP_TILES prüfen.")
    app.config["RP_ID"] = origin.hostname
    db.init_app(app)
    from . import security, api, mail, spam, turnstile

    app.register_blueprint(security.bp)
    app.register_blueprint(api.bp)
    app.register_blueprint(mail.bp)
    app.register_blueprint(spam.bp)
    app.register_blueprint(turnstile.bp)

    @app.before_request
    def guard():
        if request.method == "POST":
            if (
                request.headers.get("Origin") != app.config["ORIGIN"]
                or not request.is_json
                or not isinstance(request.json, dict)
            ):
                abort(403)
        if request.path.startswith("/api/admin/"):
            g.admin, g.ticket = security.authorize()

    @app.after_request
    def headers(r):
        r.headers.update(
            {
                "Cache-Control": "no-store",
                "Referrer-Policy": "strict-origin",
                "X-Content-Type-Options": "nosniff",
                "X-Frame-Options": "DENY",
                "Content-Security-Policy": "default-src 'self'; base-uri 'none'; frame-ancestors 'none'; object-src 'none'; style-src 'self' 'unsafe-inline'; img-src 'self' data: https:; form-action 'self'",
            }
        )
        if request.endpoint == "turnstile.widget":
            r.headers["X-Frame-Options"] = "SAMEORIGIN"
            r.headers["Content-Security-Policy"] = (
                "default-src 'none'; script-src 'self' https://challenges.cloudflare.com; "
                "frame-src https://challenges.cloudflare.com; frame-ancestors 'self'; "
                "style-src 'self' 'unsafe-inline'; base-uri 'none'; form-action 'none'"
            )
        return r

    @app.errorhandler(HTTPException)
    def error(e):
        message = (
            e.description
            if e.description != type(e).description
            else {
                401: "Bitte erneut anmelden.",
                403: "Zugriff verweigert.",
                429: "Bitte später nochmals versuchen.",
            }.get(e.code, "Eingaben prüfen.")
        )
        return {"error": message}, e.code

    @app.errorhandler(IntegrityError)
    @app.errorhandler(StaleDataError)
    def conflict(e):
        db.session.rollback()
        return {"error": "Inzwischen geändert oder schon vergeben. Bitte neu laden."}, 409

    @app.get("/")
    @app.get("/admin")
    def index():
        return render_template("index.html", admin=request.path == "/admin")

    @app.get("/assets/<path:name>")
    def assets(name):
        if not name.startswith(
            ("vendor/leaflet-", "vendor/markercluster-", "vendor/libphonenumber-js-", "fonts/")
        ) and name not in (
            "css/walking-scene.css",
            "js/walking-scene.js",
        ):
            abort(404)
        return send_from_directory(Path(app.root_path).parent / "app/static", name)

    @app.cli.command("init-registration")
    def init():
        initialize()

    @app.cli.command("invite")
    @click.argument("name")
    @click.option("--reset", is_flag=True, help="Zugang und alle Sitzungen zurücksetzen")
    def invite(name, reset):
        a = Admin.query.filter_by(name=name).first()
        if bool(a) != reset:
            raise click.ClickException("Konto prüfen. Nur bestehende Konten mit --reset zurücksetzen.")
        if not name.strip() or len(name) > 80:
            raise click.ClickException("Name prüfen")
        click.echo(security.invitation(name, a))

    return app


def initialize():
    from .maintenance import upgrade, cleanup

    db.create_all()
    upgrade()
    if not db.session.get(Protection, 1):
        db.session.add(Protection(id=1))
    if not db.session.get(MailConfig, 1):
        db.session.add(MailConfig(id=1))
    if not db.session.get(LoginPolicy, 1):
        db.session.add(LoginPolicy(id=1))
    if not db.session.get(Settings, 1):
        db.session.add(Settings(id=1))
    cleanup()
