"""Optionaler HTTPS-Test mit Playwright und virtuellem Plattform-Authenticator."""

from threading import Thread
from shutil import which
from werkzeug.serving import make_server
from mitlaufen import create_app, initialize, security
from mitlaufen.models import db, Settings, Sync, token
from playwright.sync_api import sync_playwright


def exercise():
    app = create_app(
        dict(
            SECRET_KEY=token(),
            ORIGIN="https://localhost:5043",
            SQLALCHEMY_DATABASE_URI="sqlite://",
            TESTING=True,
        )
    )
    with app.app_context():
        initialize()
        invite = security.invitation("tester")
        db.session.get(Settings, 1).profile = dict(
            school="Grundschule am Park",
            online=True,
            point=[50.94, 6.96],
            grades=["1a", "2b"],
            initiative="Laufgruppe",
            address="Am Park 7",
            contact="Team",
            legal="Impressum",
            privacy="Privat",
        )
        db.session.get(Sync, 1).buses = [dict(id=1, name="Parkbus")]
        db.session.commit()
    server = make_server("127.0.0.1", 5043, app, ssl_context="adhoc")
    Thread(target=server.serve_forever, daemon=True).start()
    try:
        browser(invite)
    finally:
        server.shutdown()
        server.server_close()


def browser(invite):
    with sync_playwright() as pw:
        b = pw.chromium.launch(executable_path=which("chromium"))
        page = b.new_page(ignore_https_errors=True, viewport={"width": 1260, "height": 920})
        page.set_default_timeout(8000)
        page.route("https://tile.openstreetmap.org/**", lambda r: r.fulfill(status=204))
        c = page.context.new_cdp_session(page)
        c.send("WebAuthn.enable")
        c.send(
            "WebAuthn.addVirtualAuthenticator",
            {
                "options": dict(
                    protocol="ctap2",
                    transport="internal",
                    hasResidentKey=True,
                    hasUserVerification=True,
                    isUserVerified=True,
                    automaticPresenceSimulation=True,
                )
            },
        )
        page.on("dialog", lambda d: d.accept("Testgerät") if d.type == "prompt" else d.accept())

        def click(text):
            page.get_by_text(text, exact=True).first.click()

        def field(key, text):
            page.locator("[name=" + key + "]").fill(text)

        def visit(url):
            page.goto("https://localhost:5043" + url)

        visit("/")
        page.wait_for_selector("#walking-scene svg")
        page.set_viewport_size(dict(width=375, height=812))
        click("Mitlaufen →")
        field("first", "Testkind")
        field("last", "Muster")
        click("Weiter →")
        field("parent", "Anna")
        field("phone", "01711234567")
        click("Weiter →")
        field("address", "Musterstr. 1")
        click("Weiter →")
        page.locator("[name=consent]").check()
        page.locator("#signup button.primary").click()
        click("Schön, dass ihr mitlaufen möchtet!")
        visit("/admin")
        click("Ich habe eine Einladung")
        field("invite", invite)
        field("password", "testpassword12")
        click("Weiter →")
        click("Passkey einrichten")
        click("Gesichert")
        click("Abmelden")
        field("name", "tester")
        field("password", "testpassword12")
        click("Weiter →")
        click("Mit Passkey bestätigen")
        click("Buslinien")
        click("+ Neue Linie")
        field("name", "Sonnenbus")
        page.locator("[name=bus]").select_option("1")
        page.locator("#editor").click(position={"x": 90, "y": 70})
        page.locator("#editor").click(position={"x": 165, "y": 125})
        click("Veröffentlichen")
        page.wait_for_selector("text=Veröffentlicht · Parkbus")
        click("Interessenten")
        click("Testkind Muster")
        page.locator("#child [name=status]").select_option("Zugesagt")
        page.locator("#child [name=line]").select_option("1")
        click("Speichern")
        click("In Haupt-App übernehmen")
        page.wait_for_selector('.badge:text("Übernahme läuft")')
        click("Karte")
        page.wait_for_selector("#map .pin")
        click("Einstellungen")
        page.wait_for_selector("#schoolmap .pin")
        click("Einstellungen speichern")
        page.wait_for_selector("text=Gespeichert.")
        click("Sicherheit")
        click("Umbenennen")
        page.wait_for_selector("text=Testgerät")
        visit("/")
        click("Sonnenbus")
        page.wait_for_selector(".route.selected")
        assert "Testkind" not in page.content()
        print("browser ok")
        b.close()


if __name__ == "__main__":
    exercise()
