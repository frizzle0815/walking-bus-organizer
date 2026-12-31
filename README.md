# Walking Bus Organizer

Mit dem **Walking Bus Organizer** organisieren Eltern gemeinsam den Schulweg zu Fuß. Familien sagen für einzelne Tage zu oder ab. Begleiter sehen an jeder Station, welche Kinder erwartet werden, und haken ab, wer schon da ist.

Von Eltern für Eltern entwickelt, mit Unterstützung von KI.

[![Live-Demo ausprobieren](docs/images/live-demo.svg)](https://frizzle0815.github.io/walking-bus-organizer/#demo)

![Mobile Startseite mit Fahrtagen, Begleitung, Stationen und Teilnahme](docs/images/walking-bus-uebersicht.png)

## Installation mit Portainer

Für den täglichen Betrieb reicht die Haupt-App. Über die **optionale Registrierungs-App** können neue Familien ihr Interesse am Walking Bus anmelden.

Für eine **Neuinstallation ab Version 2.00** brauchst du Docker, Portainer und eine HTTPS-Adresse mit gültigem Zertifikat. Das Beispiel verwendet eine Synology DiskStation mit Reverse Proxy.

### 1. Ordner und Adresse vorbereiten

- Lege in der **File Station** unter `/volume1/docker/walking-bus-organizer` die leeren Ordner `postgres`, `redis`, `instance` und `vapid` an. Docker braucht Schreibzugriff. Wenn du einen anderen Speicherort wählst, passe die Pfade im Stack an.
- Leite deine Adresse, etwa `https://bus.mein-proxy.synology.me`, im Reverse Proxy an `http://IP-DER-DISKSTATION:8111` weiter.

### 2. Stack und Zugangsdaten einrichten

Öffne **Stacks → Add stack**, vergib einen Namen und kopiere den Stack in den **Web editor**. Lass die Platzhalter `${…}` stehen.

```yaml
services:
  web:
    image: ${IMAGE_CONTEXT:-ghcr.io/frizzle0815/walking-bus-organizer:latest}
    ports:
      - "8111:8000"
    environment:
      # Zugang
      WALKING_BUSES: ${WALKING_BUSES}
      ADMIN_PASSWORD: ${ADMIN_PASSWORD}
      SECRET_KEY: ${SECRET_KEY}
      AUTH_TOKEN_INACTIVITY_DAYS: ${AUTH_TOKEN_INACTIVITY_DAYS:-45}
      AUTH_TOKEN_RETENTION_DAYS: ${AUTH_TOKEN_RETENTION_DAYS:-90}
      LOGIN_LINK_VALIDITY_MINUTES: ${LOGIN_LINK_VALIDITY_MINUTES:-60}

      # Erinnerungen und Wetter
      VAPID_EMAIL: ${VAPID_EMAIL}
      OPENWEATHER_API_KEY: ${OPENWEATHER_API_KEY:-}
      WEATHER_LAT: ${WEATHER_LAT:-}
      WEATHER_LON: ${WEATHER_LON:-}
      WEATHER_UPDATE_INTERVAL_MINUTES: ${WEATHER_UPDATE_INTERVAL_MINUTES:-10}

      # Interne Verbindungen
      DATABASE_URL: postgresql://walkingbus:${POSTGRES_PASSWORD}@db:5432/walkingbus
      REDIS_URL: redis://redis:6379
    volumes:
      - /volume1/docker/walking-bus-organizer/instance:/app/instance
      - /volume1/docker/walking-bus-organizer/vapid:/app/data
    depends_on:
      db:
        condition: service_healthy
      redis:
        condition: service_healthy
    healthcheck:
      test: ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/favicon.ico', timeout=3)"]
      interval: 30s
      timeout: 5s
      start_period: 60s
    restart: unless-stopped

  scheduler:
    image: ${IMAGE_CONTEXT:-ghcr.io/frizzle0815/walking-bus-organizer:latest}
    command: ["python", "-m", "app.scheduler_worker"]
    environment:
      # Zugang
      SECRET_KEY: ${SECRET_KEY}
      AUTH_TOKEN_INACTIVITY_DAYS: ${AUTH_TOKEN_INACTIVITY_DAYS:-45}
      AUTH_TOKEN_RETENTION_DAYS: ${AUTH_TOKEN_RETENTION_DAYS:-90}

      # Ferien und Feiertage
      HOLIDAY_COUNTRY: ${HOLIDAY_COUNTRY:-DE}
      HOLIDAY_SUBDIVISION: ${HOLIDAY_SUBDIVISION:-NW}

      # Erinnerungen und Wetter
      VAPID_EMAIL: ${VAPID_EMAIL}
      OPENWEATHER_API_KEY: ${OPENWEATHER_API_KEY:-}
      WEATHER_LAT: ${WEATHER_LAT:-}
      WEATHER_LON: ${WEATHER_LON:-}
      WEATHER_UPDATE_INTERVAL_MINUTES: ${WEATHER_UPDATE_INTERVAL_MINUTES:-10}

      # Interne Verbindungen
      DATABASE_URL: postgresql://walkingbus:${POSTGRES_PASSWORD}@db:5432/walkingbus
      REDIS_URL: redis://redis:6379
    volumes:
      - /volume1/docker/walking-bus-organizer/vapid:/app/data
    depends_on:
      web:
        condition: service_healthy
    restart: unless-stopped

  db:
    image: postgres:15
    environment:
      POSTGRES_DB: walkingbus
      POSTGRES_USER: walkingbus
      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD}
    volumes:
      - /volume1/docker/walking-bus-organizer/postgres:/var/lib/postgresql/data
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U walkingbus -d walkingbus"]
      interval: 10s
      timeout: 5s
      retries: 5
    restart: unless-stopped

  redis:
    image: redis:7-alpine
    volumes:
      - /volume1/docker/walking-bus-organizer/redis:/data
    healthcheck:
      test: ["CMD", "redis-cli", "ping"]
      interval: 10s
      timeout: 5s
      retries: 5
    restart: unless-stopped
```

Trage unter **Environment variables** die ersten drei Werte ein. Die letzten beiden brauchst du für Verwaltung und Push-Erinnerungen. Verwende für jedes Passwort und den Schlüssel einen eigenen Zufallswert.

| Variable | Was du einträgst |
| --- | --- |
| `WALKING_BUSES` | Zum Beispiel `1:Schulweg:DeinBuspasswort`. Ersetze den Namen und das Passwort. |
| `SECRET_KEY` | Einen dauerhaften geheimen Schlüssel, z. B. erzeugt mit `openssl rand -hex 32`. |
| `POSTGRES_PASSWORD` | Langes Datenbankpasswort aus Buchstaben und Ziffern, da es Teil einer URL ist. |
| `ADMIN_PASSWORD` | Passwort für `/admin`. Ohne Passwort bleibt der Admin-Bereich gesperrt. |
| `VAPID_EMAIL` | Deine Kontaktadresse für den Push-Dienst, z. B. `bus@beispiel.de`. |

**Mehrere Linien** trennst du mit Kommas, etwa `1:Nord:PasswortA,2:Süd:PasswortB`. Behalte die Nummer jeder Linie bei. Vermeide Kommas und Doppelpunkte in Namen und Passwörtern.

### 3. Region und weitere Einstellungen prüfen

Für Ferien und Feiertage ist **Nordrhein-Westfalen** voreingestellt. Ändere das Bundesland bei Bedarf vor dem ersten Start. Auch diese Werte trägst du unter **Environment variables** ein.

| Variable | Bedeutung und Vorgabe |
| --- | --- |
| `HOLIDAY_COUNTRY` | Land, voreingestellt ist `DE` für Deutschland. |
| `HOLIDAY_SUBDIVISION` | Bundesland, z. B. `NW` für NRW oder `BY` für Bayern. |
| `OPENWEATHER_API_KEY` | Für die Wetteranzeige benötigst du einen Schlüssel für die OpenWeather One Call API 4.0 und beide Koordinaten. |
| `WEATHER_LAT` | Breitengrad der Schule, z. B. `50.65`. |
| `WEATHER_LON` | Längengrad der Schule, z. B. `6.78`. |
| `WEATHER_UPDATE_INTERVAL_MINUTES` | Kurzfristige Prognosen alle `10` Minuten (Vorgabe und Minimum), weiter entfernte höchstens einmal pro Stunde. |
| `LOGIN_LINK_VALIDITY_MINUTES` | Ein Login-Link gilt `60` Minuten. |
| `AUTH_TOKEN_INACTIVITY_DAYS` | Nach `45` Tagen ohne Nutzung ist eine neue Anmeldung nötig. |
| `AUTH_TOKEN_RETENTION_DAYS` | Deaktivierte Zugänge werden nach `90` Tagen gelöscht. |
| `IMAGE_CONTEXT` | Ohne Angabe verwendet der Stack die zuletzt veröffentlichte Version (`latest`). |

<details>
<summary>Optional – Registrierungs-App für interessierte Familien einrichten</summary>

Füge den Block unter `services:` direkt vor dem Datenbankdienst (`db:` mit `image: postgres:15`) ein. Behalte die Einrückung bei. Richte eine zweite HTTPS-Adresse für Port `8112` ein. Anmeldungen und Routen liegen in der gemeinsamen Datenbank.

```yaml
  registration:
    image: ${IMAGE_CONTEXT:-ghcr.io/frizzle0815/walking-bus-organizer:latest}
    command: ["python", "registration_app/run.py"]
    ports:
      - "8112:5001"
    environment:
      # Schule und Einzugsgebiet
      SCHOOL_NAME: ${SCHOOL_NAME:-}
      SCHOOL_ADDRESS: ${SCHOOL_ADDRESS:-}
      SCHOOL_PRINCIPAL: ${SCHOOL_PRINCIPAL:-}
      SCHOOL_COORDINATES: ${SCHOOL_COORDINATES:-}
      SCHOOL_RADIUS: ${SCHOOL_RADIUS:-30}
      REGISTRATION_PUBLIC_INTEREST_AREAS: ${REGISTRATION_PUBLIC_INTEREST_AREAS:-false}
      REGISTRATION_GEOCODER_URL: ${REGISTRATION_GEOCODER_URL:-https://nominatim.openstreetmap.org}

      # Kontakt für Impressum und Datenschutz
      CONTACT_NAME: ${CONTACT_NAME:-}
      CONTACT_ADDRESS: ${CONTACT_ADDRESS:-}
      CONTACT_PHONE: ${CONTACT_PHONE:-}
      CONTACT_EMAIL: ${CONTACT_EMAIL:-}

      # Zugang und Verbindung
      SECRET_KEY: ${SECRET_KEY}
      ADMIN_PASSWORD: ${ADMIN_PASSWORD}
      DATABASE_URL: postgresql://walkingbus:${POSTGRES_PASSWORD}@db:5432/walkingbus
      PORT: "5001"
    depends_on:
      web:
        condition: service_healthy
    restart: unless-stopped
```

Je Schule ist eine eigene Installation vorgesehen. Melde dich auf der Registrierungsseite unter **Verwaltung → Schule** an und richte dort Schulname, Anschrift, Standort, Klassen und öffentliche Kontaktangaben ein. Die Schul- und Kontaktvariablen in Portainer sind optionale Startwerte. Nach dem ersten Speichern gilt das Schulprofil in der Datenbank. Ohne Schulkoordinaten bleibt die öffentliche Anmeldung deaktiviert, bis der Standort konfiguriert wurde.

Mit dem Einzugsradius im Schulprofil (Startwert `SCHOOL_RADIUS`) legst du fest, wie weit die angegebene Adresse für eine Registrierung höchstens von der Schule entfernt sein darf. Standardmäßig sind das **30 Kilometer Luftlinie**.

| Variable | Beschreibung |
| --- | --- |
| `REGISTRATION_PUBLIC_INTEREST_AREAS` | Standard `false`: keine Interessensgebiete öffentlich. `true` zeigt nur grobe Rastergebiete mit mindestens fünf freiwillig freigegebenen unterschiedlichen Standorten und Telefonnummern, ohne einzelne Meldungen oder Anzahl. Erst nach individueller Datenschutzprüfung aktivieren. |
| `REGISTRATION_GEOCODER_URL` | Nominatim-kompatible Adresssuche; Standard `https://nominatim.openstreetmap.org`. Eine eigene Instanz ist möglich. |
| `REGISTRATION_COOKIE_SECURE` | Standard `true`: Admin-Cookie nur über HTTPS. Nur in einer isolierten lokalen HTTP-Testumgebung auf `false` setzen. |

</details>

### 4. Starten und Eltern einladen

1. Klicke auf **Deploy the stack**. Falls ein Dienst nicht startet, öffne in Portainer **Containers → Logs** für den betroffenen Container. Prüfe bei Datenbankproblemen zuerst `db` und `POSTGRES_PASSWORD`.
2. Öffne deine HTTPS-Adresse und melde dich mit dem **Buspasswort** aus `WALKING_BUSES` an.
3. Richte unter **Teilnehmer** zuerst Fahrplan und Stationen ein. Füge dann die Kinder hinzu und trage unter **Begleiter** die Eltern ein.
4. Erstelle unter **Login-Link** einen Einladungslink und teile ihn nur mit eurer Gruppe. Die Eltern können die App direkt im Browser nutzen oder zum Home-Bildschirm hinzufügen.
