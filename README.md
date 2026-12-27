# Walking Bus Organizer

![Walking Bus Organizer - Funktionsübersicht](docs/images/Screenshot_v1.30_Descriptions.png)

Der **Walking Bus Organizer** ist eine Webanwendung von Eltern für Eltern zur Organisation eines oder mehrerer Walking-Bus-Linien. Er koordiniert Begleitpersonen, Abfahrtszeiten, Zusagen und Absagen sowie die Zuordnung der Kinder zu den einzelnen Haltestellen.

Die Anwendung ist für den Betrieb mit Docker und eine Nutzung hinter einem Reverse Proxy vorgesehen. Sie ist **vibe-coded** entwickelt: die Umsetzung entstand in enger Zusammenarbeit mit KI-Unterstützung.

## Beispielinstallation mit Portainer auf einer Synology DiskStation

Das folgende Beispiel verwendet einen Portainer-Stack mit einem bereits veröffentlichten Container-Image. Passe Image, Einstellungen und Zugangsdaten an deine Installation an.

### 1. Datenverzeichnisse auf der DiskStation anlegen

Lege in DSM unter **File Station** folgende Verzeichnisse an (bei einem anderen Volume den Pfad entsprechend anpassen):

```text
/volume1/docker/walking-bus-organizer/instance
/volume1/docker/walking-bus-organizer/postgres
/volume1/docker/walking-bus-organizer/redis
/volume1/docker/walking-bus-organizer/vapid
```

Der Docker-/Portainer-Dienst muss auf diese Verzeichnisse zugreifen können. Die Datenbank erhält absichtlich ein eigenes Verzeichnis; verwende nicht denselben Ordner für PostgreSQL und App-Daten.

### 2. Stack in Portainer erstellen

Öffne in Portainer **Stacks → Add stack**, gib dem Stack einen Namen und füge diesen Compose-Inhalt ein:

```yaml
services:
  web:
    image: ${IMAGE_CONTEXT}
    ports:
      - "8111:8000"
    depends_on:
      db:
        condition: service_healthy
    environment:
      AUTH_TOKEN_INACTIVITY_DAYS: ${AUTH_TOKEN_INACTIVITY_DAYS:-45}
      AUTH_TOKEN_RETENTION_DAYS: ${AUTH_TOKEN_RETENTION_DAYS:-90}
      FLASK_ENV: production
      DATABASE_URL: postgresql://walkingbus:${POSTGRES_PASSWORD}@db:5432/walkingbus
      REDIS_URL: redis://redis:6379
      SECRET_KEY: ${SECRET_KEY}
      WALKING_BUSES: ${WALKING_BUSES}
      OPENWEATHER_API_KEY: ${OPENWEATHER_API_KEY}
      WEATHER_UPDATE_INTERVAL_MINUTES: ${WEATHER_UPDATE_INTERVAL_MINUTES:-10}
      WEATHER_LAT: ${WEATHER_LAT}
      WEATHER_LON: ${WEATHER_LON}
      VAPID_EMAIL: ${VAPID_EMAIL}
      LOGIN_LINK_VALIDITY_MINUTES: ${LOGIN_LINK_VALIDITY_MINUTES}
      PYTHONUNBUFFERED: "1"
      GUNICORN_CMD_ARGS: "--log-level info"
    volumes:
      - walking_bus_instance:/app/instance
      - vapid_keys:/app/data
    restart: on-failure:5

  scheduler:
    image: ${IMAGE_CONTEXT}
    command: ["python", "-m", "app.scheduler_worker"]
    depends_on:
      db:
        condition: service_healthy
      redis:
        condition: service_healthy
      web:
        condition: service_started
    environment:
      AUTH_TOKEN_INACTIVITY_DAYS: ${AUTH_TOKEN_INACTIVITY_DAYS:-45}
      AUTH_TOKEN_RETENTION_DAYS: ${AUTH_TOKEN_RETENTION_DAYS:-90}
      DATABASE_URL: postgresql://walkingbus:${POSTGRES_PASSWORD}@db:5432/walkingbus
      REDIS_URL: redis://redis:6379
      FLASK_ENV: production
      SECRET_KEY: ${SECRET_KEY}
      VAPID_EMAIL: ${VAPID_EMAIL}
      HOLIDAY_COUNTRY: ${HOLIDAY_COUNTRY:-DE}
      HOLIDAY_SUBDIVISION: ${HOLIDAY_SUBDIVISION:-NW}
      OPENWEATHER_API_KEY: ${OPENWEATHER_API_KEY}
      WEATHER_UPDATE_INTERVAL_MINUTES: ${WEATHER_UPDATE_INTERVAL_MINUTES:-10}
      WEATHER_LAT: ${WEATHER_LAT}
      WEATHER_LON: ${WEATHER_LON}
    volumes:
      - vapid_keys:/app/data
    restart: on-failure:5

  registration:
    image: ${IMAGE_CONTEXT}
    command: ["python", "registration_app/run.py"]
    ports:
      - "8112:5001"
    depends_on:
      db:
        condition: service_healthy
    environment:
      DATABASE_URL: postgresql://walkingbus:${POSTGRES_PASSWORD}@db:5432/walkingbus
      SECRET_KEY: ${SECRET_KEY}
      FLASK_ENV: production
      PORT: "5001"
      ADMIN_PASSWORD: ${ADMIN_PASSWORD}
      SCHOOL_COORDINATES: ${SCHOOL_COORDINATES}
      SCHOOL_RADIUS: ${SCHOOL_RADIUS}
      CONTACT_NAME: ${CONTACT_NAME}
      CONTACT_ADDRESS: ${CONTACT_ADDRESS}
      CONTACT_PHONE: ${CONTACT_PHONE}
      CONTACT_EMAIL: ${CONTACT_EMAIL}
      SCHOOL_NAME: ${SCHOOL_NAME}
      SCHOOL_ADDRESS: ${SCHOOL_ADDRESS}
      SCHOOL_PRINCIPAL: ${SCHOOL_PRINCIPAL}
    restart: on-failure:5

  db:
    image: postgres:15
    environment:
      POSTGRES_USER: walkingbus
      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD}
      POSTGRES_DB: walkingbus
    volumes:
      - postgres_data:/var/lib/postgresql/data
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U walkingbus -d walkingbus"]
      interval: 10s
      timeout: 5s
      retries: 5
    restart: on-failure:5

  redis:
    image: redis:7-alpine
    volumes:
      - redis_data:/data
    healthcheck:
      test: ["CMD", "redis-cli", "ping"]
      interval: 10s
      timeout: 5s
      retries: 5
    restart: on-failure:5

volumes:
  walking_bus_instance:
    driver: local
    driver_opts:
      type: none
      device: /volume1/docker/walking-bus-organizer/instance
      o: bind
  postgres_data:
    driver: local
    driver_opts:
      type: none
      device: /volume1/docker/walking-bus-organizer/postgres
      o: bind
  redis_data:
    driver: local
    driver_opts:
      type: none
      device: /volume1/docker/walking-bus-organizer/redis
      o: bind
  vapid_keys:
    driver: local
    driver_opts:
      type: none
      device: /volume1/docker/walking-bus-organizer/vapid
      o: bind
```

Unter **Environment variables** im Stack-Editor legst du die Variablen an. Die Werte unten sind Beispiele und müssen durch deine eigenen Angaben ersetzt werden:

| Variable | Beispielwert / Hinweis |
| --- | --- |
| `IMAGE_CONTEXT` | `ghcr.io/frizzle0815/walking-bus-organizer:main` |
| `POSTGRES_PASSWORD` | Ein starkes, zufälliges Passwort, am besten nur aus Buchstaben und Ziffern (wird auch in der Datenbank-URL verwendet). |
| `SECRET_KEY` | Ein langer Zufallswert, z. B. erzeugt mit `openssl rand -hex 32`. |
| `WALKING_BUSES` | `1:Linie-A:GEHEIM_A,2:Linie-B:GEHEIM_B` – eigene Liniennamen und individuelle Zugangscodes eintragen. |
| `HOLIDAY_COUNTRY` | Ländercode, zum Beispiel `DE`. |
| `HOLIDAY_SUBDIVISION` | Regionscode, zum Beispiel `NW` für Nordrhein-Westfalen. |
| `OPENWEATHER_API_KEY` | Eigener API-Schlüssel; leer lassen, wenn kein Wetterdienst genutzt wird. |
| `WEATHER_LAT`, `WEATHER_LON` | Breitengrad und Längengrad des eigenen Standorts. |
| `WEATHER_UPDATE_INTERVAL_MINUTES` | Standard und Minimum 10 Minuten. In web und scheduler gleich setzen. |
| `VAPID_EMAIL` | Kontaktadresse für Web-Push, z. B. `admin@example.org`. |
| `AUTH_TOKEN_INACTIVITY_DAYS` | Tage ohne sichtbare Nutzung bis zur erneuten Anmeldung (Standard 45). |
| `AUTH_TOKEN_RETENTION_DAYS` | Aufbewahrung ab Deaktivierung (Standard 90 Tage). Der Scheduler bereinigt beim Start und täglich um 03:00 Uhr deutscher Zeit. Beide Werte in web und scheduler gleich setzen. |
| `LOGIN_LINK_VALIDITY_MINUTES` | Zum Beispiel `60`. |
| `ADMIN_PASSWORD` | Ein eigenes, starkes Administrationspasswort. |
| `SCHOOL_COORDINATES` | Koordinaten der Schule, z. B. `52.5200,13.4050`. |
| `SCHOOL_RADIUS` | Zum Beispiel `30` (Meter). |
| `CONTACT_NAME`, `CONTACT_ADDRESS`, `CONTACT_PHONE`, `CONTACT_EMAIL` | Eigene Kontaktdaten für die Registrierungsanwendung. |
| `SCHOOL_NAME`, `SCHOOL_ADDRESS`, `SCHOOL_PRINCIPAL` | Eigene Schulangaben. |

Klicke anschließend auf **Deploy the stack**. PostgreSQL und Redis sind hier nur im internen Docker-Netzwerk erreichbar und werden nicht zusätzlich auf NAS-Ports veröffentlicht.

### 3. Anwendung öffnen

Wenn alle Container laufen, erreichst du die Hauptanwendung unter `http://<IP-DER-DISKSTATION>:8111` und die Registrierungsanwendung unter `http://<IP-DER-DISKSTATION>:8112`. Für den öffentlichen Zugriff empfiehlt sich ein Reverse Proxy mit HTTPS.

### Live-Ansicht und Wetter

Beim Öffnen und bei der Rückkehr zur App startet die Live-Verbindung parallel zum Abruf der nächsten sechs Tage. Grün bedeutet aktuell, Orange steht für den Abgleich, Rot für fehlende Verbindung und Blau für Speichern. Änderungen sind erst nach erfolgreichem Abgleich möglich. Bei unterbrochener Verbindung bleibt die Liste lesbar. Die PWA zeigt bei einem Offline-Neustart nach erfolgreicher Einrichtung den zuletzt gespeicherten Stand des heutigen Tages. Die Abmeldung löscht ihn.

Der Reverse Proxy muss die Antworten von `/stream` ohne Pufferung weiterreichen. Der Server sendet alle zehn Sekunden ein Lebenszeichen. Nach zwanzig Sekunden ohne Signal sperrt die App Änderungen und verbindet sich erneut.

Bei einem Redis-Ausfall bleibt die Startseite im Lesemodus. Der Scheduler gleicht die Zeiten für Benachrichtigungen beim Wiederverbinden und einmal pro Minute mit PostgreSQL ab. So übernimmt er gespeicherte Fahrplanänderungen auch dann, wenn die direkte Meldung ausbleibt. Während des Ausfalls können Push-Nachrichten ausfallen.

Der Scheduler prüft beim Start und danach jede Minute, ob der nächste Abruf der [OpenWeather One Call API 3.0](https://openweathermap.org/api/one-call-3) fällig ist. Bei zehn Minuten Abstand sind das bis zu 144 Abrufe pro Tag und Installation für alle Busse zusammen. Der manuelle Abruf teilt sich das Limit über Redis. Bei gemeinsamem API-Schlüssel zählen die Abrufe aus Test- und Live-Umgebung zusammen. Ohne Schlüssel bleibt der Wetterdienst aus.


### Großer Kalender, Ferien und Feiertage

Der Kalender zeigt zunächst zwölf Monate ab dem Ersten des aktuellen Monats. „Weiteren Monat laden“ hängt jeweils einen Monat an. Vergangene Tage bleiben mit Farben, Begründungen und Notizen sichtbar und sind schreibgeschützt.

Der Scheduler prüft beim Start und danach stündlich, ob der monatliche Abruf von OpenHolidays erfolgreich war. Er lädt 24 Monate ab dem aktuellen Monat sowie den Vormonat für übergreifende Ferien. Bei einem Fehler bleiben die vorhandenen Daten erhalten. Beim Nachladen außerhalb des abgerufenen Zeitraums erscheint ein Hinweis. Der Kalender greift ausschließlich auf die Datenbank zu.

Nach dem Update lädt der Scheduler die Ferien und Feiertage einmal neu. Bereits gelöschte eigene Notizen und Busänderungen können nur aus einem Backup wiederhergestellt werden.

Bei bestehenden Portainer-Stacks gehören `HOLIDAY_COUNTRY` und `HOLIDAY_SUBDIVISION` zum Dienst `scheduler`. Ohne Angaben gelten `DE` und `NW` (Nordrhein-Westfalen).

### Automatische Datenbereinigung

Beim Start und täglich um **03:00 Uhr deutscher Zeit** bereinigt der Scheduler alle Busse. Beim ersten Start nach dem Update löscht er auch ältere Bestände. Der Vorgang benötigt weder Seitenaufrufe noch erfolgreiche Wetter- oder Ferienabrufe. Die Anzahl gelöschter Datensätze steht im Scheduler-Log unter `[Bereinigung]`.

| Daten | Löschzeitpunkt |
|---|---|
| Anmeldungen, Abmeldungen und Anwesenheit pro Tag, Begleitdienste, Wetterdaten und Wetterberechnungen | Beim ersten Lauf nach Ende des jeweiligen Tages in der App-Zeitzone (Standard `Europe/Berlin`) |
| Busausnahmen und Tagesnotizen | Beim ersten Lauf im Folgemonat |
| Ferien und Feiertage | Beim ersten Lauf nach Ende des Monats, in dem der Zeitraum endet |
| Befristete Dienstpläne | Nach Ablauf des letzten gültigen Tages |
| Temporäre Anmelde- und PWA-Tokens | Nach Ablauf der Gültigkeit |
| Inaktive Auth-Tokens | Nach `AUTH_TOKEN_RETENTION_DAYS` ab Deaktivierung, standardmäßig 90 Tage |
| Push-Abos | Ohne gültige Sitzung oder nach 30 Tagen Pause |
| Push-Versandprotokolle | Nach 7 Tagen |

Stammdaten wie Teilnehmer, Begleiter, Interessenten, Stationen und Routen bleiben bis zur manuellen Löschung erhalten. Wiederkehrende Pläne ohne Enddatum bleiben gültig. Vergangene Tage können nicht mehr bearbeitet werden.

PostgreSQL kann den freigewordenen Platz nach dem automatischen Vacuum wiederverwenden. Die Größe des Datenordners auf der Synology muss dadurch nicht sofort sinken.
