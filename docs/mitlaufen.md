# Mitlaufen an eurer Schule

Die Seite richtet sich an Familien. Die Elterninitiative betreibt die Anmeldung, verwaltet die Standorte und spricht Familien an. Pro Installation gibt es ein Schulprofil. Für den täglichen Walking Bus allein braucht ihr keinen der folgenden Schritte.

## Update für E-Mail und Spam-Schutz

Wer die eigenständige Registrierung bereits nutzt, sichert die Datenbank und behält `REGISTRATION_SECRET` unverändert bei. Zieht in Portainer das aktuelle Image mit Tag `registration` und erstellt den Dienst neu. Der bestehende Startbefehl legt die zusätzlichen Tabellen an. Der Spam-Schutz ist sofort aktiv. Der Mailversand bleibt bis zur Einrichtung ausgeschaltet. Es kommt kein weiterer Container hinzu.

Ergänzt hinter einem Reverse Proxy im Dienst `registration` die Variable `REGISTRATION_TRUSTED_PROXIES` aus dem Beispiel unten. Gebt nur die tatsächlichen Proxy-Adressen aus Sicht des Containers an. Der äußerste Proxy muss eingehende `X-Forwarded-For`-Angaben durch die tatsächliche Client-IP ersetzen. Weitere vertrauenswürdige Proxys hängen jeweils die Absender-IP an. Schützt den Container-Port vor direktem Zugriff. Ohne diese Einstellung teilen sich alle Familien hinter einem Proxy dessen Limits, auch beim Admin-Login.

## Umstieg von der früheren Registrierung mit Synchronisation

1. Sichert beide Datenbanken. Stoppt und entfernt nur die beiden bisherigen Zusatzcontainer `registration-worker` und `registration-bridge`, damit kein alter Dienst weiter Teilnehmer überträgt. Behaltet Daten und Volumes.
2. Entfernt die beiden Dienste aus dem Stack und streicht `REGISTRATION_ENABLED`, `REGISTRATION_TOKEN` und `REGISTRATION_BRIDGE`. Übernehmt den Dienst `registration` von unten mit eurem bisherigen Host-Port. Aktualisiert die Images von Web, Scheduler und Registrierung gemeinsam. Prüft den Tag `registration` und aktiviert in Portainer das erneute Herunterladen.
3. Behaltet die HTTPS-Adresse, alle Zugangs- und Datenbankschlüssel, die Datenbank `mitlaufen` und die bestehende Rolle. Die folgenden Schritte zur neuen Datenbank und zur ersten Einladung entfallen.
4. Beim Start stellt die App die Daten einmalig um. Offene Anmeldungen bleiben aktiv. Bereits zugeordnete Kinder und bisherige Importe werden ab der Umstellung ein Jahr in der Historie aufbewahrt. Bestehende Archivfristen laufen weiter. Die Haupt-App entfernt nur ihre technischen Übernahmequittungen, alle Teilnehmer bleiben erhalten. Für einen Rückweg zur alten Version sind die Sicherungen erforderlich.

## Installation über Portainer

1. Sichert die Hauptdatenbank vor dem Update. Verwendet für **alle Dienste** dieselbe getestete Version. Auf diesem Branch ist `IMAGE_CONTEXT=ghcr.io/frizzle0815/walking-bus-organizer:registration` das Testimage nach erfolgreichem GitHub-Build. Behaltet die bestehenden Passwörter, Bus-IDs, Speicherorte und Schlüssel der Haupt-App. Bei einer Neuinstallation zuerst den [Basisstack](../README.md) starten.
2. Öffnet die Konsole des laufenden PostgreSQL-Containers. Startet `psql -U walkingbus -d walkingbus` und führt einmalig die folgenden Befehle aus. Vergebt bei der Passwortabfrage ein neues langes Zufallspasswort aus Buchstaben und Ziffern.

```sql
CREATE ROLE mitlaufen LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE;
\password mitlaufen
CREATE DATABASE mitlaufen OWNER mitlaufen TEMPLATE template0;
REVOKE ALL ON DATABASE mitlaufen FROM PUBLIC;
\q
```

3. Richtet den Reverse Proxy für eine zweite, dauerhafte HTTPS-Adresse auf Port 8112 ein. Nutzt ein gültiges Zertifikat. Veröffentlicht den Datenbankport nicht. Beschränkt den direkten Zugriff auf Port 8112 auf den Proxy. Betreibt die Dienste in einem vertrauenswürdigen Docker-Netz.
4. Ergänzt die Variablen in Portainer.

| Variable | Wert |
|---|---|
| `REGISTRATION_ORIGIN` | Die öffentliche Adresse, z. B. `https://mitlaufen.beispiel.de`, ohne Pfad oder abschließenden Schrägstrich. Ein Domainwechsel kann die Passkeys unbrauchbar machen. |
| `REGISTRATION_DB_PASSWORD` | Das neu vergebene Datenbankpasswort |
| `REGISTRATION_SECRET` | Dauerhafter eigener Zufallswert für Sitzungen, Wiederherstellungscodes und SMTP-Verschlüsselung. Bei Erstinstallation mit `openssl rand -hex 32` erzeugen und getrennt vom Datenbankbackup sichern. |
| `REGISTRATION_TRUSTED_PROXIES` | Optional. Kommagetrennte Liste vertrauenswürdiger Proxy-IPs oder enger CIDR-Netze, zum Beispiel `172.20.0.4/32`. Ohne Proxy leer lassen. |

5. Fügt in Portainer unter `services` den folgenden Dienst ein. `db` bezeichnet den PostgreSQL-Dienst des Basisstacks.

```yaml
  registration:
    image: ghcr.io/frizzle0815/walking-bus-organizer:registration
    command: ["sh", "-ec", "flask --app mitlaufen init-registration && exec gunicorn -c mitlaufen/gunicorn.py -b 0.0.0.0:8001 'mitlaufen:create_app()'"]
    environment:
      REGISTRATION_DATABASE_URL: postgresql://mitlaufen:${REGISTRATION_DB_PASSWORD:?}@db:5432/mitlaufen
      REGISTRATION_SECRET: ${REGISTRATION_SECRET:?}
      REGISTRATION_ORIGIN: ${REGISTRATION_ORIGIN:?}
      REGISTRATION_TRUSTED_PROXIES: ${REGISTRATION_TRUSTED_PROXIES:-}
    ports:
      - "8112:8001"
    restart: unless-stopped
    depends_on:
      db:
        condition: service_healthy
    healthcheck:
      test: ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://localhost:8001/api/public',timeout=3)"]
      interval: 15s
      timeout: 5s
      retries: 5
```

6. Aktualisiert den Stack. Wartet, bis die Haupt-App ihre Migration beendet hat. Öffnet die Konsole des Containers `registration` und erzeugt eine Einladung mit `flask --app mitlaufen invite anna`. Der Code ist vertraulich, gilt 24 Stunden und wird einmal verwendet.
7. Öffnet die neue Adresse mit `/admin`, wählt **Ich habe eine Einladung** und gebt den Code sowie ein eigenes Passwort ein. Standardmäßig richtet ihr dann einen Passkey oder eine Authenticator-App ein. Speichert die angezeigten Wiederherstellungscodes getrennt vom Gerät.
8. Hinterlegt die Schule unter **Einstellungen**. Setzt den Kartenpunkt und tragt Klassen durch Kommas getrennt ein. Füllt die Informationen zur Initiative aus und speichert zunächst ohne Freischaltung. Zeichnet unter **Buslinien** die Wege, prüft die Vorschau und veröffentlicht die gewählten Linien. Schaltet zuletzt die Webseite in den Einstellungen frei. Das ist auch ohne bestehende Linien möglich.

## E-Mail an das Organisationsteam

1. Öffnet innerhalb von fünf Minuten nach dem Login **Einstellungen → Kommunikation → SMTP einrichten**. Hinterlegt einen öffentlichen SMTP-Hostnamen, Port 587 mit STARTTLS oder 465 mit direktem TLS, Benutzername und Passwort bzw. App-Passwort sowie Absendername und Absenderadresse. Das Zertifikat muss zum Hostnamen passen. Private Netzadressen und lokale Mailserver sind gesperrt.
2. Aktiviert die Benachrichtigungen und speichert. Die App verschlüsselt die gesamte SMTP-Konfiguration mit einem aus `REGISTRATION_SECRET` abgeleiteten Schlüssel. Beim Bearbeiten bleibt das Passwortfeld leer. Beim Wechsel von Server, Port oder Benutzer ist das Passwort erneut erforderlich.
3. Jedes aktive Teammitglied bestätigt die eigene Adresse mit dem achtstelligen Code aus der E-Mail. Der Code gilt 15 Minuten. Anschließend könnt ihr eine **Testmail senden**. Bei einem Fehler prüft den Versandstatus und die ausgehende Verbindung des Containers. Pro Konto sind in fünf Minuten drei Versandtests oder Codeanforderungen und fünf Codeversuche möglich.
4. Bei einer neuen Anmeldung geht an jede bestätigte Adresse eine eigene Nachricht mit Schule, Zeitpunkt und Link zum geschützten Adminbereich. Namen, Telefonnummern, Kartenpunkte und Notizen bleiben in der App. Frühere Anmeldungen werden nicht nachträglich gemeldet.

Die Datenbank speichert die Versandaufträge gemeinsam mit der Anmeldung. Der Registrierungsdienst prüft sie alle zehn Sekunden. Nach fünf Einzelmeldungen je Empfänger in 15 Minuten sammelt er weitere Meldungen für 15 Minuten. Bei Störungen wiederholt er den Versand nach einer Minute, dann mit wachsendem Abstand bis zu einer Stunde. Bei einem Abbruch nach SMTP-Annahme kann eine Nachricht doppelt ankommen. Erfolgreiche Aufträge werden nach 24 Stunden entfernt. Ausschalten pausiert offene Aufträge. Entfernen oder Wechseln der Adresse, Zurücksetzen oder Deaktivieren des Kontos löscht die zugehörigen Aufträge.

## Spam-Schutz und Freigabe

- Für Familien läuft die Prüfung automatisch und ohne externen CAPTCHA-Dienst. Ein unsichtbares Kontrollfeld, ein an den Browser gebundener Einmalcode und Anfragelimits erschweren automatische Einträge. Ein abgelaufenes Formular erneuert sich beim Absenden. Identische Eingaben innerhalb von 24 Stunden erzeugen keinen zweiten Eintrag.
- Bei sehr schnellen Anmeldungen, ab der fünften Anmeldung einer IP in 15 Minuten oder bei anderen Auffälligkeiten führt der Browser eine zusätzliche lokale Berechnung aus. Pro IP gelten in fünf Minuten maximal 60 Formularstarts und 30 Sendeanfragen einschließlich der Antworten auf Browserprüfungen.
- **Interessenten → Prüfen** zeigt Einträge mit Werbesignalen, Weblinks, auffällig schnellen Serien oder ab dem vierten unterschiedlichen Kind unter derselben Handynummer innerhalb von 24 Stunden. Prüft diese Liste regelmäßig. Auch echte Anmeldungen können betroffen sein. Erst **Freigeben** macht die Familie für Liste, Karte und Routenplanung sichtbar und löst den Versand aus. **Spam löschen** entfernt den Eintrag sofort. Ungeprüfte Einträge werden nach 14 Tagen gelöscht.
- Ergänzt eure Datenschutzhinweise um Mailanbieter, Empfänger und Schutzmaßnahmen. Der technische Formular-Cookie gilt zwei Stunden. Die App löscht Formularcodes nach einer Stunde, Anfragelimits nach fünf Minuten und pseudonymisierte Vergleichswerte für IP, Telefonnummern, Namen und Formularinhalt nach 24 Stunden. Protokolle des Reverse Proxys separat prüfen. Die Handynummer wird formal geprüft, die Inhaberschaft bleibt ungeprüft.

## Betrieb

- **Mit Passkey anmelden** öffnet den Adminbereich nach Bestätigung am Gerät ohne Benutzername und Passwort. Falls ein älterer Schlüssel nicht angeboten wird, meldet euch wie bisher mit Passwort und zweitem Faktor an und richtet einen neuen Passkey ein.
- Unter **Einstellungen → Sicherheit & Zugänge → Passwort-Anmeldung** könnt ihr die Zwei-Faktor-Authentifizierung (2FA) für das ganze Team deaktivieren. Dann genügen Benutzername und Passwort. Auch neue Mitglieder müssen keinen zweiten Faktor einrichten. Vorhandene Passkeys und Authenticator-Einträge bleiben gespeichert. Zum erneuten Aktivieren braucht jedes aktive Teammitglied einen Passkey oder eine Authenticator-App. Dabei werden alle abgemeldet.
- **Zugänge.** Unter Sicherheit kann jedes Mitglied des Organisationsteams weitere persönliche Zugänge einladen, deaktivieren und eigene Passkeys verwalten. Für Änderungen innerhalb von fünf Minuten nach Anmeldung handeln oder neu anmelden. Nach Verlust aller Faktoren kann der Serverbetreiber `flask --app mitlaufen invite anna --reset` in der Containerkonsole ausführen. Dadurch werden bisherige Sitzungen, Passwort, Faktoren und Codes dieses Kontos ungültig. Identität vor Weitergabe des neuen Codes prüfen.
- **Interessenten.** Das Datum unter dem Namen zeigt die Anmeldung. Ein Klick auf den Namen öffnet Angaben und Verlauf in der Zeile. Die Angaben der Familien sind schreibgeschützt. Status, Gruppe und gemeinsame Notiz speichern automatisch. Bei Konflikten bleibt der eigene Entwurf zum Vergleich im offenen Browser. Die Wunschlinie bleibt unverbindlich. Wählt eine Linie und bestätigt „Zuordnen & abschließen“, um die Anmeldung für ein Jahr zu archivieren. „Wieder öffnen“ holt sie zurück. Die Aufnahme in die Haupt-App erfolgt bei Bedarf von Hand.
- **WhatsApp.** Unter **Einstellungen → Kommunikation** könnt ihr für alle Admins eine Begrüßung vorbereiten. Die Platzhalter `{Elternname}`, `{Kind}`, `{Schule}` und `{Initiative}` übernehmen den gewählten Elternkontakt, den Vornamen des Kindes, die Schule und die Elterninitiative. Der WhatsApp-Link öffnet den bearbeitbaren Entwurf. Senden und den Status auf „Kontaktiert“ setzen müsst ihr selbst.
- **Karten.** Die Luftlinie öffnet den Kartenausschnitt mit Schule und Startpunkt. Auf der Karte könnt ihr durch zwei gegenüberliegende Ecken einen Bereich auswählen und allen gefilterten Kindern darin ein Gruppensymbol geben. Bei „Linie planen“ wird diese Auswahl übernommen. Sonst zeigt der Editor alle offenen Anmeldungen mit Kartenpunkt. Gruppe und Status filtern die Marker. Die Vorschau blendet private Startpunkte aus. Tippen setzt Wegpunkte, Ziehen verschiebt sie, Antippen löscht sie. Über „+“ fügt ihr Zwischenpunkte ein.
- **Datenschutz.** Nur die Admins sehen die eingegangenen Angaben. Die Schule und veröffentlichte Linien sind öffentlich. Bei Änderungen an den Karten zwischen Entwurf und Veröffentlichung unterscheiden. Die Standardkarte verwendet OpenStreetMap. Der Kacheldienst sieht IP-Adresse, Ursprung und angeforderten Kartenausschnitt. Vor Freischaltung die [Nutzungsbedingungen](https://operations.osmfoundation.org/policies/tiles/) und die datenschutzrechtlichen Anforderungen prüfen. Für eigene OSM-Kacheln im Registrierungsdienst `MAP_TILES` auf eine HTTPS-URL mit `{z}/{x}/{y}` setzen. Bei neuen Anmeldungen markieren Eltern ihren ungefähren Wohnort oder einen frei gewählten Startpunkt selbst. „Mein Standort“ zeigt nur die eigene Position und die Schule an. Die App übernimmt die GPS-Position nicht automatisch. Ältere Anmeldungen ohne Punkt bleiben in der Liste. Beim Öffnen des WhatsApp-Links werden Telefonnummer und vorbereiteter Text an WhatsApp übermittelt.
- **Aufbewahrung.** Dokumentiert in den eigenen Datenschutzhinweisen insbesondere Verantwortliche, Kontakt, Zweck und Rechtsgrundlage, Empfänger, Kartendienst, WhatsApp, Löschfristen und Betroffenenrechte. Die Informationsseite ersetzt keine rechtliche Prüfung. Die Registrierung löscht nach einem Kalenderjahr ab Zuordnung die gesamte archivierte Anmeldung einschließlich Kontakten, Standort, Notizen und Verlauf. Fristprüfung beim Start und minütlich innerhalb des Registrierungsdiensts. Offene Anmeldungen regelmäßig prüfen. „Dauerhaft löschen“ entfernt die Anmeldung vorzeitig. „Auskunft herunterladen“ exportiert die Anmeldeangaben als JSON.
- **Sicherung.** Sichert Datenbanken und Schlüssel verschlüsselt, zugriffsbeschränkt und zeitlich begrenzt. Bei einer Wiederherstellung zwischenzeitliche Löschungen vor der Freigabe nachziehen.

## Entwicklung

Für den lokalen Basisstack die Datenbank wie oben einrichten und mit gesetzten Variablen das Overlay starten.

```sh
docker compose -f docker-compose.yml -f docker-compose.registration.yml up --build
```

Den optionalen Browser-Test mit installiertem Playwright und Chromium aus dem Projektverzeichnis ausführen.

```sh
PYTHONPATH=. python tests/browser/check_registration.py
PYTHONPATH=. python tests/browser/check_smtp.py
```

Der SMTP-Test prüft beide TLS-Varianten gegen einen lokalen Testserver. Der Browsertest nutzt eine temporäre HTTPS-Seite auf localhost, einen virtuellen Passkey, fiktive Familien und SQLite im Arbeitsspeicher. Er lädt keine Kartenkacheln. Die regulären Tests stehen in [AGENT.md](../AGENT.md).
