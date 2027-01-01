"""Optionaler HTTPS-Test mit Playwright und virtuellem Plattform-Authenticator."""

from threading import Thread
from shutil import which
from werkzeug.serving import make_server
from mitlaufen import create_app, initialize, security
from mitlaufen.models import db, Settings, token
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
        errors = []
        page.on("pageerror", lambda error: errors.append(error.stack))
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

        # Nur im Test den aktuellen Zoom der tatsächlichen Leaflet-Instanz auslesen.
        def instrument(route):
            response = route.fetch()
            hook = "L.Map.addInitHook(function(){this.getContainer().testMap=this;});"
            route.fulfill(response=response, body=hook + response.text())

        page.route("**/static/common.js", instrument)

        def zoom(selector, pinch=False):
            el = page.locator(selector)
            el.scroll_into_view_if_needed()
            page.wait_for_timeout(350)
            box = el.bounding_box()
            x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
            start = el.evaluate("e => e.testMap.getZoom()")
            if pinch:
                for distance in (23, 28, 36, 45, 59, 73):
                    c.send(
                        "Input.dispatchTouchEvent",
                        dict(
                            type="touchStart" if distance == 23 else "touchMove",
                            touchPoints=[
                                dict(x=x - distance, y=y, id=1),
                                dict(x=x + distance, y=y, id=2),
                            ],
                        ),
                    )
                    page.wait_for_timeout(40)
                c.send("Input.dispatchTouchEvent", dict(type="touchEnd", touchPoints=[]))
            else:
                page.mouse.move(x, y)
                page.mouse.wheel(0, -180)
            page.wait_for_function(
                "args => document.querySelector(args[0]).testMap.getZoom() > args[1]",
                arg=[selector, start],
                timeout=2500,
            )
            page.wait_for_timeout(300)
            print("Pinch" if pinch else "Mausrad", selector, "OK")

        def locate(selector):
            button = page.locator(selector + " .locate-control")
            button.click()
            page.wait_for_function(
                """selector => {
                    const el = document.querySelector(selector);
                    const map = el.testMap;
                    return el.querySelectorAll('.current-location').length === 1 &&
                        [[50.94, 6.96], [50.982, 6.993]].every(p => {
                            const pt = map.latLngToContainerPoint(p);
                            return pt.x > 18 && pt.y > 18 && pt.x < el.clientWidth-18 && pt.y < el.clientHeight-18;
                        });
                }""",
                arg=selector,
            )

        def keyboard(selector):
            page.locator(selector).focus()
            page.set_viewport_size(dict(width=375, height=360))
            page.wait_for_function(
                """selector => {
                    const input = document.querySelector(selector).getBoundingClientRect();
                    const body = document.querySelector('.signup-body').getBoundingClientRect();
                    const button = document.querySelector('#signup .primary').getBoundingClientRect();
                    return input.top >= body.top && input.bottom <= body.bottom &&
                      button.bottom <= innerHeight && button.top >= body.bottom - 1;
                }""",
                arg=selector,
            )
            page.set_viewport_size(dict(width=375, height=812))

        page.context.grant_permissions(["geolocation"])
        page.context.set_geolocation({"latitude": 50.982, "longitude": 6.993})
        visit("/")
        page.wait_for_selector("#walking-scene svg")
        zoom("#overview")
        locate("#overview")
        c.send("Emulation.setTouchEmulationEnabled", dict(enabled=True, maxTouchPoints=5))
        page.set_viewport_size(dict(width=375, height=812))
        page.reload()
        page.wait_for_selector("#overview .pin")
        zoom("#overview", True)
        locate("#overview")
        click("Mitlaufen →")
        field("first", "  ")
        field("last", "Muster")
        click("Weiter →")
        page.wait_for_selector("#error-first")
        field("first", "Testkind")
        page.locator("[name=first]").press("Enter")
        assert page.locator("[name=last]").evaluate("el => el === document.activeElement")
        page.locator("[name=grade]").select_option("1a")
        click("Weiter →")
        field("parent", "Anna")
        field("phone", "0221 234567")
        page.locator("[name=phone]").press("Tab")
        page.wait_for_selector("#error-phone")
        click("Weiter →")
        assert page.locator("[name=phone]").evaluate("el => el === document.activeElement")
        field("phone", "0171123")
        click("Weiter →")
        page.wait_for_selector("#error-phone")
        field("phone", "0171 1234567")
        click("Zweiter Elternteil (optional)")
        field("second", "Max")
        click("Weiter →")
        page.wait_for_selector("#error-phone2")
        field("phone2", "+49 30 12345678")
        click("Weiter →")
        page.wait_for_selector("#error-phone2")
        field("phone2", "+49 171 1234568")
        field("second", "")
        click("Weiter →")
        page.wait_for_selector("#error-second")
        field("phone2", "")
        assert page.locator("#error-second").count() == 0
        field("second", "Max")
        field("phone2", "+49 171 1234568")
        keyboard("[name=phone2]")
        page.locator("[name=help]").select_option("Gelegentlich")
        click("Weiter →")
        click("Weiter →")
        page.wait_for_selector("#error-point")
        assert page.locator("#signup [name=address], #signup [name=message]").count() == 0
        locate("#location")
        assert page.locator("#location .start-pin").count() == 0
        click("Kartenmitte wählen")
        page.wait_for_selector("#location .start-pin")
        click("Punkt entfernen")
        click("Weiter →")
        page.wait_for_selector("#error-point")
        zoom("#location", True)
        page.locator("#location").click(position={"x": 90, "y": 110})
        click("Weiter →")
        field("message", "Ab September")
        keyboard("[name=message]")
        assert page.locator(".review h3").all_text_contents() == ["Kind", "Kontakt", "Schulweg"]
        assert page.locator("#modal").evaluate("el => el.scrollWidth <= el.clientWidth")
        assert "Gelegentlich" in page.locator(".review").nth(1).inner_text()
        assert "Noch offen" in page.locator(".review").last.inner_text()
        page.get_by_role("button", name="Kind ändern").click()
        field("first", "Verwerfen")
        click("Abbrechen")
        assert "Testkind Muster" in page.locator(".review").first.inner_text()
        page.get_by_role("button", name="Kontakt ändern").click()
        field("phone", "0171 1234569")
        click("Änderungen übernehmen")
        assert "0171 1234569" in page.locator(".review").nth(1).inner_text()
        assert "Auf der Karte markiert" in page.locator(".review").last.inner_text()
        assert page.locator("[name=message]").input_value() == "Ab September"
        page.get_by_role("button", name="Schulweg ändern").click()
        page.wait_for_selector("#location .start-pin")
        assert page.locator("[name=message]").count() == 0
        click("Änderungen übernehmen")
        assert "Auf der Karte markiert" in page.locator(".review").last.inner_text()
        assert "Adresse" not in page.locator(".review").last.inner_text()
        page.locator("#signup button.primary").click()
        page.wait_for_selector("#error-consent")
        page.locator("[name=consent]").check()
        # Eine nachträgliche Serverprüfung muss ohne Umweg zum betroffenen Feld führen.
        page.route(
            "**/api/apply",
            lambda r: r.fulfill(
                status=400, json={"field": "phone2", "error": "Bitte die zweite Nummer prüfen."}
            ),
            times=1,
        )
        page.locator("#signup button.primary").click()
        page.wait_for_selector("#error-phone2")
        assert page.locator("[name=phone2]").input_value() == "+49 171 1234568"
        field("phone2", "+49 171 1234567")
        click("Änderungen übernehmen")
        assert page.locator("[name=consent]").is_checked()
        with page.expect_request("**/api/apply") as submitted:
            page.locator("#signup button.primary").click()
        payload = submitted.value.post_data_json
        assert payload["message"] == "Ab September" and "address" not in payload
        assert len(payload["point"]) == 2 and payload["point"] != [50.982, 6.993]
        click("Schön, dass ihr mitlaufen möchtet!")
        visit("/admin")
        click("Ich habe eine Einladung")
        field("invite", invite)
        field("password", "testpassword12")
        click("Weiter →")
        click("Passkey einrichten")
        click("Gesichert")
        click("Abmelden")
        page.wait_for_selector("#login")
        click("Mit Passkey anmelden")
        page.wait_for_selector("#list .row strong")
        assert page.locator("main h1").inner_text() == "Interessenten"
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        click("Karte")
        zoom("#map", True)
        click("Buslinien")
        click("+ Neue Linie")
        field("name", "Sonnenbus")
        zoom("#editor", True)
        page.locator("#editor").click(position={"x": 90, "y": 70})
        page.locator("#editor").click(position={"x": 165, "y": 125})
        click("Veröffentlichen")
        page.wait_for_selector("text=Veröffentlicht · 2 Wegpunkte")
        click("Interessenten")
        click("Testkind Muster")
        click("Angaben & Standort bearbeiten")
        zoom("#location", True)
        click("Angaben & Standort bearbeiten")
        page.locator("#child [name=line]").select_option("1")
        click("Zuordnen & abschließen")
        page.wait_for_selector("#list p")
        click("Historie")
        click("Testkind Muster")
        click("Wieder öffnen")
        page.wait_for_selector("#list p")
        click("Interessenten")
        page.wait_for_selector("#list .row strong")
        page.set_viewport_size(dict(width=1260, height=920))
        click("Karte")
        zoom("#map")
        click("Einstellungen")
        zoom("#schoolmap")
        click("Einstellungen speichern")
        page.wait_for_selector("text=Gespeichert.")
        click("Sicherheit & Zugänge")
        click("Umbenennen")
        page.wait_for_selector("text=Testgerät")
        click("2FA deaktivieren")
        page.wait_for_selector("text=2FA aktivieren")
        click("Abmelden")
        page.wait_for_selector("#login")
        field("name", "tester")
        field("password", "testpassword12")
        click("Mit Passwort anmelden")
        page.wait_for_selector("#list .row strong")
        click("Einstellungen")
        click("Sicherheit & Zugänge")
        click("2FA aktivieren")
        page.wait_for_selector("#login")
        field("name", "tester")
        field("password", "testpassword12")
        click("Mit Passwort anmelden")
        click("Mit Passkey bestätigen")
        page.wait_for_selector("#list .row strong")
        visit("/")
        click("Sonnenbus")
        page.wait_for_selector(".route.selected")
        click("Alle Linien anzeigen")
        page.wait_for_timeout(350)  # Auch Fehler einer noch laufenden Leaflet-Animation erfassen.
        assert not errors, errors
        assert "Testkind" not in page.content()
        print("browser ok")
        b.close()


if __name__ == "__main__":
    exercise()
