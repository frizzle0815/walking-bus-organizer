"""Konfigurationsprüfung für die einzelnen Dienste beim Containerstart."""

import logging
import os

from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError


logger = logging.getLogger(__name__)


def _valid_buses(value):
    ids = set()
    for entry in value.split(','):
        parts = entry.split(':')
        if len(parts) != 3:
            return False
        number, name, password = parts
        if not number.strip().isdecimal() or not name.strip() or not password.strip():
            return False
        bus_id = int(number)
        if bus_id in ids:
            return False
        ids.add(bus_id)
    return True


def _valid_coordinates(value):
    try:
        lat, lon = map(float, value.split(','))
    except ValueError:
        return False
    return -90 <= lat <= 90 and -180 <= lon <= 180


def check_settings(service):
    """Nur Variablennamen und Hinweise ausgeben, niemals die eingegebenen Werte."""
    errors = []
    if not os.getenv('SECRET_KEY', '').strip():
        errors.append('SECRET_KEY – einen dauerhaften geheimen Schlüssel eintragen.')

    try:
        url = make_url(os.getenv('DATABASE_URL', '').strip())
    except (ArgumentError, ValueError):
        errors.append('DATABASE_URL – Datenbankverbindung prüfen.')
    else:
        # Im Portainer-Stack wird das Passwort direkt in die URL eingesetzt.
        if url.get_backend_name() == 'postgresql' and url.password is not None and not url.password.strip():
            errors.append('POSTGRES_PASSWORD – Datenbankpasswort eintragen.')

    if service == 'web' and not _valid_buses(os.getenv('WALKING_BUSES', '').strip()):
        errors.append('WALKING_BUSES – pro Linie Nummer:Name:Passwort mit eigener Nummer eintragen.')
    if service == 'registration' and not _valid_coordinates(os.getenv('SCHOOL_COORDINATES', '')):
        logger.warning('[registration] Kein gültiger SCHOOL_COORDINATES-Startwert. Der Schulstandort kann in der Verwaltung eingerichtet werden.')

    if service in ('web', 'registration') and not os.getenv('ADMIN_PASSWORD', '').strip():
        logger.warning('[%s] Ohne ADMIN_PASSWORD bleibt die Verwaltung gesperrt.', service)
    if service in ('web', 'scheduler') and not os.getenv('VAPID_EMAIL', '').strip():
        logger.warning('[%s] Für Push-Erinnerungen bitte VAPID_EMAIL eintragen.', service)

    if errors:
        raise SystemExit(f'[{service}] Start abgebrochen. Bitte die Umgebungsvariablen prüfen.\n'
                         + '\n'.join(f'  - {error}' for error in errors))
