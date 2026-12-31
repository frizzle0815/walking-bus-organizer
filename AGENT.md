# Walking Bus Organizer - Agent Guidelines

## Branch workflow
- By default, commit and push completed, tested changes to `develop` without asking again so the user can test them in Portainer.
- Push or merge into `main` only with the user's separate, explicit approval for that change.

## Commands
- **Run**: `flask run` or `python migrate_and_run.py`
- **Docker**: `docker-compose up`  
- **Migrations**: `flask db migrate -m "(what changed)"`  
- **Database**: `flask db upgrade` (migrations)

## Tests
- Run `python -m unittest discover -s tests` and `node --test tests/frontend/*.test.js` from the repository root.
- For a full run, set `TEST_TOKEN_DB` to a disposable PostgreSQL database with permission to create schemas. Each test class creates and removes its own schema. Without this setting, the suite uses in-memory SQLite and skips the two PostgreSQL row-lock tests.
- Run a single area with `python -m unittest tests.backend.test_stations` or `node --test tests/frontend/station-progress.test.js`.
- Backend fixtures in `tests/backend/support.py` provide Flask clients, database isolation and SQL capture. Reuse `BusCase` or `PushCase` for their respective scenarios. Each test must work with fresh data.
- Frontend tests use Node's built-in test runner. Load complete scripts with `tests/frontend/support.js`. Simulated browser APIs do not cover actual mobile OS behavior.

## Architecture
- **Flask web app** with PostgreSQL database, Redis cache, and scheduler service
- **Main components**: `app/` (Flask app), `migrations/` (DB schema), `data/` (runtime data)
- **Key modules**: `app/models.py` (SQLAlchemy ORM), `app/routes/` (HTTP endpoints), `app/services/` (business logic)
- Register route modules in `app/routes/__init__.py` on the shared `main` blueprint. Keep endpoint names stable for `url_for`. The registration app has its own blueprint.
- Per-page assets live in `app/static/css/` and `app/static/js/`. Keep page styles before base styles. The manifest bootstrap and dashboard recovery stay inline so they work before the other scripts load.
- `migrate.py` (Docker) and `migrate_and_run.py` (development) share `app/database_setup.py`. Only the development entry point may generate migrations. `run_migration.py` is a manual legacy table check.
- **Real-time features**: Server-Sent Events (SSE), Redis pub/sub, push notifications
- **PWA support**: Service worker, offline capability, mobile-first design
- **Production enviroment**: gunicorn with several workers

## Code Style
- **Python**: Snake_case for variables/functions, PascalCase for classes
- **Database**: SQLAlchemy ORM with relationship mapping
- **Frontend**: Vanilla JS with Bootstrap 5, Axios for API calls
- **Error handling**: Try/catch blocks with proper logging
- **Imports**: Flask imports grouped, then local imports with relative paths
- **German language** used in UI/comments (this is a German school project)

## Key Features
- Multi-tenant walking bus management with authentication
- Real-time dashboard with participant status updates
- Calendar-based participation planning with overrides
- Weather integration and holiday detection
- Push notifications for mobile devices
- Mobile first strategy

## Documentation
- Limit routine additions to `README.md` to new environment variables relevant to users. Use the existing configuration table.
- Keep technical explanations and maintenance notes in `AGENT.md`.

## Maintenance
- Keep the dashboard read-only until the snapshot and SSE stream agree. Disable proxy buffering for `/stream`. Preserve the offline view and PWA login on reconnect.
- The scheduler handles weather and holidays. Manual and scheduled weather requests share the Redis rate limit. Calendar requests read from the database.
- The large calendar starts with 12 months and appends one month per request. OpenHolidays covers 24 months plus the previous month for overlapping holidays.
- Weather timestamps use naive UTC. Forecast totals cover the local start time up to, but excluding, the end time. One Call 4.0 fetches 1min and the first 15min page per interval, plus up to three more 15min pages and 1day hourly (384 requests/day by default). Minute, quarter-hour and cached legacy hourly rates are in mm/h, daily totals in mm. Snow is part of the total and is expressed as water equivalent. Recalculate from cached records on schedule changes.
- Daily cleanup at 03:00 Europe/Berlin keeps notes, overrides and holidays for both the current month and the current Monday–Sunday week. Participation, attendance and weather expire daily.
- Roster cleanup runs on Mondays at 03:00 Europe/Berlin. Keep the current week's assignments and expired custom plans for read-only display. Keep open-ended plans. Both cleanup jobs also catch up at startup.

## PWA updates and menu cache
- The root worker /offline-worker.js preloads anonymous menu HTML and versioned CSS/JS after the dashboard loads. Only add pages without personal data to SHELLS in app/routes/app_cache.py. Keep /notifications, login URLs, the manifest and API responses out of the menu cache. The calendar expires at local midnight. Test launch, resume and one reload on updates. Keep the push registration under /static/ separate.
- For upgrades, retain the origin, database, SECRET_KEY, bus IDs and passwords, inactivity window and VAPID volume. Do not clear browser storage or unregister workers during an update. Only explicit logout resets the device.
- The live snapshot and cookie check return X-WB-Version. Use the versioned worker URLs with the existing scopes. Wait for saves before reloading. The one-time v1.07b exception in upgradeLegacyDashboard requires the unversioned worker, its old cache and a single dashboard window. That page reloads immediately on controllerchange and cannot signal a pending save. Verify the upgrade with a valid cookie, local backup, expired PWA installation link, token renewal and an existing subscription.

## Dependency updates and publication
- Always bundle browser libraries locally for the Walking Bus PWA and management pages, including new dependencies and updates. Serve scripts, stylesheets, fonts and icons from the app's own origin. Avoid runtime CDN requests in templates, CSS, scripts and service workers. In a real iPhone test, serving these libraries locally resolved the long cold start after several hours in the background. Verify startup with external hosts blocked.
- Store third-party libraries in `app/static/vendor/`. Use the npm distributions of `axios`, `bootstrap`, `bootstrap-icons`, `@fortawesome/fontawesome-free` and `pwacompat` with their licenses. Copy the minified files and referenced fonts, omitting source maps and their links. Keep relative font paths. Always use a new versioned folder on updates and change the paths in `base.html` and `_management_base.html` because those URLs are cached as immutable. Vendored files require manual updates.
- `requirements.txt` pins the direct and indirect Python packages. The test job and Dockerfile install with `--no-deps` and run `pip check`. Add any newly required package explicitly. Use the Python image pinned in the Dockerfile to verify the environment.
- Run `python3 -m unittest discover -s .github/scripts` to check the Dependabot merge policy without accessing GitHub.
- The image workflow tests pushes and pull requests with PostgreSQL 15. Only successful pushes outside Dependabot branches and manual dispatches publish images.
- Dependabot reads its configuration on the default branch. Enable vulnerability alerts and Dependabot security updates in repository settings for immediate security proposals. Weekly updates are configured separately.
- The privileged workflow runs only on the default branch after successful tests. Never check out PR code in this job. It accepts only numeric patch and minor increases in requirements.txt from Dependabot. A squash merge with GITHUB_TOKEN needs an explicit workflow dispatch for the new image.

## Registrierung
- Lokale Vorschau: `python tests/registration_preview.py --port 8001`, Smoke-Test: `python tests/registration_preview.py --test`. HTML-Export: `python tests/export_registration_preview.py /pfad/Walking-Bus-Vorschau.html`. Alle verwenden eine temporäre SQLite-Datenbank, fiktive Adressen und keinen externen Geocoding-Dienst. Die produktive Registrierung teilt die PostgreSQL-Migrationen der Haupt-App, insbesondere die nullable Koordinaten und internen offenen Adressen.
- Persönliche Interessentendaten werden nur über geschützte Admin-APIs übertragen. `/api/routes` enthält unabhängig von der Sitzung ausschließlich öffentliche Routendaten; `/api/admin/routes` liefert Verwaltungsinformationen. Kein öffentliches Einzelobjekt, keine Teilnehmerzahlen je Route, keine Adressmarker für Gäste.
- Die optionalen Interessensgebiete sind standardmäßig aus; selbst bei Aktivierung nur explizit freigegebene Meldungen in festen groben Rasterzellen mit mindestens fünf unterschiedlichen Telefonnummern und Standorten. Keine vermeintlich anonymisierten Einzelpunkte. Für die spätere Aufnahme in die Haupt-App bleiben Interessenten und Haupt-App-Teilnehmer getrennte Entitäten.
- Adressen werden nur beim Absenden abgefragt. Bei einem Ausfall oder explizit gewählter manueller Zuordnung wird die Adresse intern bis zur Zuordnung gespeichert und anschließend entfernt. Keine unkontrollierten Drittanbieter-Aufrufe während der Eingabe. Leaflet und übrige Assets lokal; der OSM-Kartenhintergrund wird bewusst geladen.

- Eine Installation pro Schule: Das Singleton-JSON-Profil in `registration_school_profile` (Migration `79e8a1627d30`) speichert die Schul- und Kontaktangaben. Umgebungsvariablen sind Startwerte, gespeicherte Einstellungen überschreiben sie. Ohne Standort bleibt die öffentliche Registrierung gesperrt. Änderungen am Profil verändern bestehende Routen und Interessenten nicht.
