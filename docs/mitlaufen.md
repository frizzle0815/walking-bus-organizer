# Mitlaufen an eurer Schule

Die Seite richtet sich an Familien. Die Elterninitiative betreibt die Anmeldung, verwaltet die Standorte und spricht Familien an. Pro Installation gibt es ein Schulprofil. Für den täglichen Walking Bus allein braucht ihr keinen der folgenden Schritte.

## Installation über Portainer

1. Sichert die Hauptdatenbank vor dem Update. Verwendet für **alle Dienste** dieselbe getestete Version. Auf diesem Branch ist `IMAGE_CONTEXT=ghcr.io/frizzle0815/walking-bus-organizer:registration` das Testimage nach erfolgreichem GitHub-Build. Behaltet die bestehenden Passwörter, Bus-IDs, Speicherorte und Schlüssel der Haupt-App. Bei einer Neuinstallation zuerst den [Basisstack](../README.md) starten.
2. Öffnet die Konsole des laufenden PostgreSQL-Containers. Startet `psql -U walkingbus -d walkingbus` und führt einmalig die folgenden Befehle aus. Vergebt bei der Passwortabfrage ein neues langes Zufallspasswort aus Buchstaben und Ziffern.

```sql
CREATE ROLE mitlaufen LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE;
\password mitlaufen
CREATE DATABASE mitlaufen OWNER mitlaufen;
REVOKE ALL ON DATABASE mitlaufen FROM PUBLIC;
\q
```

3. Richtet den Reverse Proxy für eine zweite, dauerhafte HTTPS-Adresse auf Port 8112 ein. Nutzt ein gültiges Zertifikat. Veröffentlicht weder den Datenbankport noch den internen Dienst auf 8002. Beschränkt den direkten Zugriff auf Port 8112 auf den Proxy. Betreibt die Dienste in einem vertrauenswürdigen Docker-Netz.
4. Ergänzt die Variablen in Portainer.

| Variable | Wert |
|---|---|
| `REGISTRATION_ORIGIN` | Die öffentliche Adresse, z. B. `https://mitlaufen.beispiel.de`, ohne Pfad oder abschließenden Schrägstrich. Ein Domainwechsel kann die Passkeys unbrauchbar machen. |
| `REGISTRATION_DB_PASSWORD` | Das neu vergebene Datenbankpasswort |
| `REGISTRATION_SECRET` | Dauerhafter eigener Zufallswert für Sitzungen und Wiederherstellungscodes. Mit `openssl rand -hex 32` erzeugen. |
| `REGISTRATION_TOKEN` | Separater Zufallswert für den internen Dienst. Noch einmal `openssl rand -hex 32` verwenden. |

5. Ergänzt bei `web` und `scheduler` jeweils unter `environment` die Zeile `REGISTRATION_ENABLED: "1"`. Die Haupt-App erfasst dann explizite Löschungen. Fügt die drei folgenden Dienste unter `services` ein. Die Bezeichnungen `db`, `redis` und `web` beziehen sich auf den Basisstack.

```yaml
  registration:
    image: ${IMAGE_CONTEXT:-ghcr.io/frizzle0815/walking-bus-organizer:registration}
    command: ["sh", "-ec", "flask --app mitlaufen init-registration && exec gunicorn -c mitlaufen/gunicorn.py -b 0.0.0.0:8001 -w 2 'mitlaufen:create_app()'"]
    environment: &private
      REGISTRATION_DATABASE_URL: postgresql://mitlaufen:${REGISTRATION_DB_PASSWORD:?}@db:5432/mitlaufen
      REGISTRATION_SECRET: ${REGISTRATION_SECRET:?}
      REGISTRATION_ORIGIN: ${REGISTRATION_ORIGIN:?}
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

  registration-bridge:
    image: ${IMAGE_CONTEXT:-ghcr.io/frizzle0815/walking-bus-organizer:registration}
    command: ["gunicorn", "-c", "mitlaufen/gunicorn.py", "-b", "0.0.0.0:8002", "app.registration_bridge:create_app()"]
    environment:
      REGISTRATION_TOKEN: ${REGISTRATION_TOKEN:?}
      DATABASE_URL: postgresql://walkingbus:${POSTGRES_PASSWORD}@db:5432/walkingbus
      REDIS_URL: redis://redis:6379
      WALKING_BUSES: ${WALKING_BUSES:?}
    restart: unless-stopped
    depends_on:
      web:
        condition: service_started

  registration-worker:
    image: ${IMAGE_CONTEXT:-ghcr.io/frizzle0815/walking-bus-organizer:registration}
    command: ["python", "-m", "mitlaufen.worker"]
    environment:
      <<: *private
      REGISTRATION_TOKEN: ${REGISTRATION_TOKEN:?}
      REGISTRATION_BRIDGE: http://registration-bridge:8002
    restart: unless-stopped
    depends_on:
      registration:
        condition: service_healthy
      registration-bridge:
        condition: service_started
```

6. Aktualisiert den Stack. Wartet, bis die Haupt-App ihre Migration beendet hat. Öffnet die Konsole des Containers `registration` und erzeugt eine Einladung mit `flask --app mitlaufen invite anna`. Der Code ist vertraulich, gilt 24 Stunden und wird einmal verwendet.
7. Öffnet die neue Adresse mit `/admin`, wählt **Ich habe eine Einladung** und gebt den Code sowie ein eigenes Passwort ein. Meldet euch künftig mit dem vergebenen Namen und Passwort an. Bestätigt den zweiten Faktor per Passkey oder Authenticator-App. Speichert die acht einmaligen Wiederherstellungscodes getrennt vom Gerät.
8. Hinterlegt die Schule unter **Einstellungen**. Setzt den Kartenpunkt und tragt Klassen durch Kommas getrennt ein. Füllt die Informationen zur Initiative aus und speichert zunächst ohne Freischaltung. Verknüpft unter **Buslinien** die passenden Busse, zeichnet die Wege, prüft die Vorschau und veröffentlicht die gewählten Linien. Schaltet zuletzt die Webseite in den Einstellungen frei. Das ist auch ohne bestehende Linien möglich.

## Betrieb

- **Zugänge.** Unter Sicherheit kann jedes Mitglied des Organisationsteams weitere persönliche Zugänge einladen, deaktivieren und eigene Passkeys verwalten. Für Änderungen innerhalb von fünf Minuten nach Anmeldung handeln oder neu anmelden. Nach Verlust aller Faktoren kann der Serverbetreiber `flask --app mitlaufen invite anna --reset` in der Containerkonsole ausführen. Dadurch werden bisherige Sitzungen, Passwort, Faktoren und Codes dieses Kontos ungültig. Identität vor Weitergabe des neuen Codes prüfen.
- **Abgleich.** Ein einzelner Worker ruft den Bestand ungefähr jede Minute ab. Die Übersicht zeigt den letzten Erfolg. Für die neueste Ansicht auf Aktualisieren tippen. Vor einer Übernahme auf vorhandene Teilnehmer prüfen, eine mit einem Bus verbundene Linie und „Zugesagt“ speichern. Erst dann „In Haupt-App übernehmen“ wählen. Prüft den sichtbaren Rufnamen. In der Haupt-App wird die Station unter Teilnehmer manuell gewählt. Ein ausbleibender Abgleich löscht keine Teilnehmer. Bei geänderten Bussen die Konfiguration der beiden Dienste `web` und `registration-bridge` gemeinsam aktualisieren, IDs dauerhaft beibehalten.
- **Dubletten.** Bei einer Neuanlage nach einer Löschung die Identität mit der Familie abgleichen. „Wieder verknüpfen“ verbindet die private Akte mit dem neuen Teilnehmer. Bei abweichendem Namen das Kind manuell über „Mit vorhandenem Kind verknüpfen“ auswählen. Die Zusammenführung übernimmt einen reinen Haupt-App-Eintrag. Bereits ergänzte Akten getrennt prüfen. Alte Tagespläne oder Anwesenheiten lassen sich darüber nicht wiederherstellen.
- **Datenschutz.** Nur die Admins sehen die eingegangenen Angaben. Die Schule und veröffentlichte Linien sind öffentlich. Bei Änderungen an den Karten zwischen Entwurf und Veröffentlichung unterscheiden. Die Standardkarte verwendet OpenStreetMap. Der Kacheldienst sieht IP-Adresse, Ursprung und angeforderten Kartenausschnitt. Vor Freischaltung die [Nutzungsbedingungen](https://operations.osmfoundation.org/policies/tiles/) und die datenschutzrechtlichen Anforderungen prüfen. Für eigene OSM-Kacheln im Registrierungsdienst `MAP_TILES` auf eine HTTPS-URL mit `{z}/{x}/{y}` setzen. Wohnadressen werden nicht extern geocodiert. Adressen ohne Punkt unter „Ohne Kartenpunkt“ nachtragen. WhatsApp öffnet sich erst nach Klick und erhält dann die Telefonnummer.
- **Aufbewahrung.** Dokumentiert in den eigenen Datenschutzhinweisen insbesondere Verantwortliche, Kontakt, Zweck und Rechtsgrundlage, Empfänger, Kartendienst, WhatsApp, Löschfristen und Betroffenenrechte. Die Informationsseite ersetzt keine rechtliche Prüfung. Abgesagte und in der Haupt-App gelöschte Kinder bleiben ein Kalenderjahr im geschützten Archiv. Die Frist für Absagen kann im Worker über `REGISTRATION_DECLINED_DAYS` (1 bis 3650 Tage) angepasst werden. Offene Anmeldungen regelmäßig prüfen. Der Worker bereinigt beim Start und in jedem Durchlauf. Vorzeitiges Löschen ist bei unverknüpften oder archivierten Akten möglich. Bei aktiven Kindern entfernt „Private Angaben löschen“ die vertraulichen Angaben und lässt den Betriebsdatensatz bestehen. „Auskunft herunterladen“ exportiert die Anmeldeangaben lokal als JSON. Prüft die Datei vor der Weitergabe und ergänzt relevante interne Informationen nach Prüfung.
- **Sicherung.** Sichert beide Datenbanken sowie die zugehörigen Schlüssel verschlüsselt, zugriffsbeschränkt und zeitlich begrenzt. Vor einer Wiederherstellung den Worker anhalten, beide Bestände zum selben Zeitpunkt wiederherstellen, seither erfolgte Löschungen nachziehen und erst danach den Abgleich starten. Ausfälle des Workers überwachen, da dann Archivbereinigung und Synchronisation ruhen.
- **Rückbau.** Die drei Zusatzdienste und die beiden Aktivierungsvariablen entfernen. Die separate Datenbank wird dabei nicht gelöscht. Vor einem endgültigen Rückbau Löschfristen und offene Löschmeldungen berücksichtigen.

## Entwicklung

Für den lokalen Basisstack die Datenbank wie oben einrichten und mit gesetzten Variablen sowie `WALKING_BUSES` das Overlay starten.

```sh
docker compose -f docker-compose.yml -f docker-compose.registration.yml up --build
```

Den optionalen Browser-Test mit installiertem Playwright und Chromium aus dem Projektverzeichnis ausführen.

```sh
PYTHONPATH=. python tests/browser/check_registration.py
```

Der Test nutzt eine temporäre HTTPS-Seite auf localhost, einen virtuellen Passkey, fiktive Familien und SQLite im Arbeitsspeicher. Er lädt keine Kartenkacheln. Die regulären Tests stehen in [AGENT.md](../AGENT.md).
