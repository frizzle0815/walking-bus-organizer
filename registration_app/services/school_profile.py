"""Schuldaten aus der Verwaltung; Umgebungsvariablen dienen als Startwerte."""
import math
import os

from app.models import RegistrationSchoolProfile, db

DEFAULT_CLASSES = [f'{year}{letter}' for year in range(1, 5) for letter in 'abc']
TEXT_FIELDS = ('school_name', 'school_address', 'school_principal', 'contact_name',
               'contact_address', 'contact_phone', 'contact_email')


def valid_position(lat, lon):
    return (isinstance(lat, (int, float)) and not isinstance(lat, bool)
            and isinstance(lon, (int, float)) and not isinstance(lon, bool)
            and -90 <= lat <= 90 and -180 <= lon <= 180)


def environment_defaults():
    defaults = {field: os.getenv(field.upper(), '').strip() for field in TEXT_FIELDS}
    try:
        lat, lon = map(float, os.getenv('SCHOOL_COORDINATES', '').split(','))
        coordinates = [lat, lon] if valid_position(lat, lon) else None
    except (ValueError, TypeError):
        coordinates = None
    try:
        radius = float(os.getenv('SCHOOL_RADIUS', '30'))
        if not math.isfinite(radius) or radius <= 0 or radius > 200:
            radius = 30
    except ValueError:
        radius = 30
    defaults.update(school_coordinates=coordinates, school_radius=radius,
                    school_classes=[*DEFAULT_CLASSES, 'offen'])
    return defaults


def school_profile():
    defaults = environment_defaults()
    stored = db.session.get(RegistrationSchoolProfile, 1)
    if stored is not None:
        # Vollständig gespeicherte Einstellungen überschreiben die Startwerte,
        # auch absichtlich geleerte optionale Felder.
        defaults.update(stored.settings)
    return defaults


def public_school(profile):
    coords = profile.get('school_coordinates')
    configured = isinstance(coords, list) and len(coords) == 2 and valid_position(*coords)
    return {
        'school_name': profile['school_name'] or 'unsere Schule',
        'school_address': profile['school_address'],
        'school_coordinates': coords if configured else None,
        'school_configured': configured,
        'school_classes': profile['school_classes'],
    }
