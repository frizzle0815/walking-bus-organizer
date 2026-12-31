"""Öffentliche Anmeldung und strikt getrennte Organisator-Verwaltung."""
import math
import os
import re
import time
from collections import defaultdict, OrderedDict, deque
from datetime import datetime, timezone

from flask import Blueprint, current_app, jsonify, render_template, request
from sqlalchemy.exc import SQLAlchemyError
from werkzeug.exceptions import HTTPException

from app.logging_utils import log_failure
from app.models import db, Prospect, WalkingBusRoute, RegistrationSchoolProfile
from .auth import csrf_token, is_admin, login_admin, logout_admin, require_admin
from .services.geocoding_service import GeocodingService, GeocodingUnavailable
from .services.school_profile import school_profile, environment_defaults, public_school, valid_position

bp = Blueprint('registration', __name__)
ACCOMPANIMENT_TYPES = ('companion', 'substitute', 'undecided')
STATUSES = ('active', 'contacted', 'enrolled', 'declined')
COLOR = re.compile(r'^#[0-9a-fA-F]{6}$')
PHONE = re.compile(r'^\+?[0-9]{5,19}$')
EMAIL = re.compile(r'^[^\s@]+@[^\s@]+\.[^\s@]+$')


class ValidationError(ValueError):
    def __init__(self, message, field=None, manual_location_allowed=False):
        super().__init__(message)
        self.field = field
        self.manual_location_allowed = manual_location_allowed


def data_json():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ValidationError('Bitte gültige Formulardaten senden.')
    return data


def text_field(data, key, label, limit, required=False, default=''):
    value = data.get(key, default)
    if value is None and not required:
        return ''
    if not isinstance(value, str):
        raise ValidationError(f'{label} ist ungültig.', key)
    value = value.strip()
    if required and not value:
        raise ValidationError(f'{label} fehlt.', key)
    if len(value) > limit:
        raise ValidationError(f'{label} darf höchstens {limit} Zeichen lang sein.', key)
    return value


def phone_field(data, key, label, required=False):
    value = text_field(data, key, label, 60, required)
    value = re.sub(r'[\s()/.-]', '', value)
    if value and not PHONE.fullmatch(value):
        raise ValidationError(f'Bitte eine gültige {label} eingeben.', key)
    return value


def choice(data, key, values, label, default=None):
    value = data.get(key, default)
    if value not in values:
        raise ValidationError(f'{label} bitte auswählen.', key)
    return value


def route_id(value, allow_inactive=False):
    if value in (None, '', 'interest_only'):
        return None
    if isinstance(value, bool) or not str(value).isdecimal() or len(str(value)) > 10 or int(value) > 2147483647:
        raise ValidationError('Die gewählte Route ist ungültig.', 'walking_bus_route_id')
    try:
        route = db.session.get(WalkingBusRoute, int(value))
    except OverflowError:
        route = None
    if route is None or (not allow_inactive and not route.is_active):
        raise ValidationError('Die gewählte Route ist nicht mehr verfügbar.', 'walking_bus_route_id')
    return route.id


def show_interest_areas():
    return os.getenv('REGISTRATION_PUBLIC_INTEREST_AREAS', 'false').lower() == 'true'


def public_route(route):
    # Keine Anzahl, Anmeldedaten oder sonstigen aus Interessenten abgeleiteten Details.
    return {'id': route.id, 'name': route.name, 'description': route.description or '',
            'color': route.color if COLOR.fullmatch(route.color or '') else '#1262d6',
            'route_coordinates': route.route_coordinates or [], 'is_active': bool(route.is_active)}


def private_route(route):
    return {**public_route(route), 'prospect_count': len(route.prospects)}


def active_routes():
    return WalkingBusRoute.query.filter_by(is_active=True).order_by(WalkingBusRoute.name, WalkingBusRoute.id).all()


def geocode(address):
    lat, lon, error = GeocodingService(school_profile()).geocode_address(address)
    if not valid_position(lat, lon):
        raise ValidationError(error or 'Adresse nicht gefunden. Bitte Straße, Hausnummer, PLZ und Ort prüfen.', 'address',
                              manual_location_allowed=not (error or '').startswith('Die Adresse liegt außerhalb'))
    return lat, lon


def error_response(error, action):
    db.session.rollback()
    if isinstance(error, ValidationError):
        return jsonify(error=str(error), field=error.field, manual_location_allowed=error.manual_location_allowed), 400
    if isinstance(error, GeocodingUnavailable):
        return jsonify(error='Die Adresssuche ist gerade nicht erreichbar. Deine Eingaben bleiben erhalten. Bitte versuche es später erneut.', field='address'), 503
    if isinstance(error, HTTPException):
        message = 'Eintrag nicht gefunden.' if error.code == 404 else 'Die Anfrage ist zu groß oder ungültig.'
        return jsonify(error=message), error.code
    log_failure(current_app.logger, action, error)
    if isinstance(error, SQLAlchemyError):
        return jsonify(error='Die Datenbank ist gerade nicht verfügbar. Bitte versuche es später erneut oder kontaktiere die Organisation.'), 503
    return jsonify(error='Ein unerwarteter Fehler ist aufgetreten. Bitte versuche es später erneut.'), 500


@bp.app_context_processor
def template_context():
    try:
        profile = school_profile()
    except SQLAlchemyError as error:
        log_failure(current_app.logger, 'Schulprofil konnte nicht geladen werden', error)
        db.session.rollback()
        # Keine falsche Schule oder Position anzeigen, wenn die Datenbank fehlt.
        profile = environment_defaults()
        profile['school_coordinates'] = None
    return {**profile, **public_school(profile), 'interest_areas_enabled': show_interest_areas()}


@bp.route('/')
def index():
    return render_template('registration/map.html')


@bp.route('/register')
def register_form():
    try:
        profile = school_profile()
        routes = [public_route(route) for route in active_routes()]
        try:
            selected = int(request.args.get('route', ''))
        except ValueError:
            selected = None
        return render_template('registration/index.html', school_classes=profile['school_classes'],
                               walking_bus_routes=routes, selected_route=selected, routes_unavailable=False)
    except SQLAlchemyError as error:
        log_failure(current_app.logger, 'Routen für Anmeldung nicht verfügbar', error)
        db.session.rollback()
        return render_template('registration/index.html', school_classes=[], walking_bus_routes=[],
                               selected_route=None, routes_unavailable=True)


@bp.route('/routes')
@bp.route('/admin')
def routes_admin():
    # Schulprofil und weitere Verwaltungsdaten werden nur über geschützte APIs geladen.
    return render_template('registration/routes.html')


@bp.route('/impressum')
def impressum():
    return render_template('registration/impressum.html')


@bp.route('/datenschutz')
def datenschutz():
    return render_template('registration/datenschutz.html',
                           current_date=datetime.now().strftime('%d.%m.%Y'))


def rate_history(channel, window):
    # Pro Prozess und Absender, begrenzter RAM; keine dauerhafte Speicherung der IP.
    attempts = current_app.extensions.setdefault('registration_' + channel + '_attempts', OrderedDict())
    now = time.monotonic()
    key = request.remote_addr or 'unknown'
    history = attempts.setdefault(key, deque())
    attempts.move_to_end(key)
    while len(attempts) > 1024:
        attempts.popitem(last=False)
    while history and now - history[0] >= window:
        history.popleft()
    return attempts, key, history, now


@bp.post('/api/auth/login')
def auth_login():
    try:
        if request.headers.get('Sec-Fetch-Site') == 'cross-site':
            return jsonify(error='Ungültige Anfrage.'), 403
        password = data_json().get('password')
        if not isinstance(password, str) or not password or len(password) > 1024:
            raise ValidationError('Bitte Passwort eingeben.')
        attempts, key, history, now = rate_history('login', 300)
        if len(history) >= 8:
            return jsonify(error='Zu viele Anmeldeversuche. Bitte warte einige Minuten.'), 429
        if not login_admin(password):
            history.append(now)
            return jsonify(error='Falsches Passwort.'), 401
        attempts.pop(key, None)
        return jsonify(is_admin=True, csrf_token=csrf_token())
    except Exception as error:
        return error_response(error, 'Login fehlgeschlagen')


@bp.post('/api/auth/logout')
@require_admin
def auth_logout():
    logout_admin()
    return jsonify(message='Abgemeldet.')


@bp.get('/api/auth/status')
def auth_status():
    return jsonify(is_admin=is_admin(), csrf_token=csrf_token())


@bp.post('/api/geocode')
@require_admin
def geocode_address():
    try:
        address = text_field(data_json(), 'address', 'Adresse', 250, True)
        lat, lon = geocode(address)
        return jsonify(success=True, latitude=lat, longitude=lon)
    except Exception as error:
        return error_response(error, 'Adresssuche fehlgeschlagen')


@bp.post('/api/register')
def register_prospect():
    try:
        if request.headers.get('Sec-Fetch-Site') == 'cross-site':
            return jsonify(error='Ungültige Anfrage.'), 403
        data = data_json()
        if data.get('privacy_acknowledged') is not True:
            raise ValidationError('Bitte bestätige die Datenschutzhinweise und die Kontaktaufnahme.', 'privacy_acknowledged')
        first_name = text_field(data, 'child_first_name', 'Vorname', 100, True)
        last_name = text_field(data, 'child_last_name', 'Nachname', 100, True)
        profile = school_profile()
        if not public_school(profile)['school_configured']:
            return jsonify(error='Die Schule wird noch eingerichtet. Bitte versuche es später erneut.'), 503
        school_class = choice(data, 'school_class', profile['school_classes'], 'Schulklasse')
        phone = phone_field(data, 'phone', 'Telefonnummer', True)
        secondary = phone_field(data, 'phone_secondary', 'zweite Telefonnummer')
        email = text_field(data, 'email', 'E-Mail-Adresse', 100)
        if email and not EMAIL.fullmatch(email):
            raise ValidationError('Bitte eine gültige E-Mail-Adresse eingeben.', 'email')
        address = text_field(data, 'address', 'Wohnadresse', 250, True)
        accompaniment = choice(data, 'accompaniment_type', ACCOMPANIMENT_TYPES, 'Begleitung', 'undecided')
        notes = text_field(data, 'notes', 'Anmerkung', 1000)
        _, _, history, now = rate_history('signup', 600)
        if len(history) >= 30:
            return jsonify(error='Zu viele Anmeldungen in kurzer Zeit. Bitte versuche es in einigen Minuten erneut.'), 429
        history.append(now)
        preferred_route = route_id(data.get('walking_bus_route_id'))
        pending_address = None
        try:
            lat, lon = geocode(address)
        except GeocodingUnavailable:
            # Die Kontaktaufnahme darf nicht von einem externen Dienst abhängen.
            lat, lon, pending_address = None, None, address
        except ValidationError as error:
            if not (error.manual_location_allowed and data.get('allow_manual_location') is True):
                raise
            lat, lon, pending_address = None, None, address
        # Eine erfolgreich zugeordnete Klartextadresse wird nicht gespeichert.
        # Die Route bleibt ein Wunsch bis zur Abstimmung.
        prospect = Prospect(child_first_name=first_name, child_last_name=last_name, school_class=school_class,
                            phone=phone, phone_secondary=secondary or None, email=email or None,
                            latitude=lat, longitude=lon, walking_bus_route_id=preferred_route,
                            accompaniment_type=accompaniment, notes=notes or None, status='active',
                            pending_address=pending_address, share_interest_area=(show_interest_areas() and data.get('share_interest_area') is True),
                            privacy_acknowledged_at=datetime.now(timezone.utc).replace(tzinfo=None))
        db.session.add(prospect)
        db.session.commit()
        current_app.logger.info('Neue Interessensanmeldung gespeichert')
        return jsonify(message='Interesse erfolgreich angemeldet.', location_pending=pending_address is not None), 201
    except Exception as error:
        return error_response(error, 'Registrierung fehlgeschlagen')


@bp.get('/api/prospects')
@require_admin
def get_prospects():
    try:
        prospects = Prospect.query.order_by(Prospect.created_at.desc(), Prospect.id.desc()).all()
        return jsonify([p.to_dict(include_sensitive=True) for p in prospects])
    except Exception as error:
        return error_response(error, 'Interessenten konnten nicht geladen werden')


@bp.get('/api/prospects/<int:prospect_id>')
@require_admin
def get_prospect(prospect_id):
    try:
        return jsonify(db.get_or_404(Prospect, prospect_id).to_dict(include_sensitive=True))
    except Exception as error:
        return error_response(error, 'Interessent konnte nicht geladen werden')


@bp.put('/api/prospects/<int:prospect_id>')
@require_admin
def update_prospect(prospect_id):
    try:
        data = data_json()
        prospect = db.get_or_404(Prospect, prospect_id)
        for key, label, limit, required in (
            ('child_first_name', 'Vorname', 100, True), ('child_last_name', 'Nachname', 100, True),
            ('email', 'E-Mail-Adresse', 100, False), ('notes', 'Anmerkung', 1000, False),
        ):
            if key in data:
                value = text_field(data, key, label, limit, required)
                if key == 'email' and value and not EMAIL.fullmatch(value):
                    raise ValidationError('Bitte eine gültige E-Mail-Adresse eingeben.', 'email')
                setattr(prospect, key, value or None)
        for key, label, required in (('phone', 'Telefonnummer', True), ('phone_secondary', 'zweite Telefonnummer', False)):
            if key in data:
                setattr(prospect, key, phone_field(data, key, label, required) or None)
        for key, values, label in (('school_class', [*school_profile()['school_classes'], prospect.school_class], 'Schulklasse'),
                                   ('accompaniment_type', ACCOMPANIMENT_TYPES, 'Begleitung'),
                                   ('status', STATUSES, 'Status')):
            if key in data:
                setattr(prospect, key, choice(data, key, values, label))
        if data.get('share_interest_area') is False:
            prospect.share_interest_area = False
        if 'walking_bus_route_id' in data:
            prospect.walking_bus_route_id = route_id(data['walking_bus_route_id'], allow_inactive=True)
        if data.get('address'):
            prospect.latitude, prospect.longitude = geocode(text_field(data, 'address', 'Wohnadresse', 250, True))
            prospect.pending_address = None
        elif 'latitude' in data or 'longitude' in data:
            lat, lon = data.get('latitude'), data.get('longitude')
            if not valid_position(lat, lon):
                raise ValidationError('Bitte einen gültigen Standort wählen.')
            prospect.latitude, prospect.longitude = lat, lon
            prospect.pending_address = None
        db.session.commit()
        return jsonify(message='Interessent gespeichert.')
    except Exception as error:
        return error_response(error, 'Interessent konnte nicht gespeichert werden')


@bp.delete('/api/prospects/<int:prospect_id>')
@require_admin
def delete_prospect(prospect_id):
    try:
        db.session.delete(db.get_or_404(Prospect, prospect_id))
        db.session.commit()
        return jsonify(message='Interessent gelöscht.')
    except Exception as error:
        return error_response(error, 'Interessent konnte nicht gelöscht werden')


@bp.get('/api/interest-areas')
def interest_areas():
    # Feste, grobe Rasterzellen; niemals Einzeldatensätze, IDs oder genaue Anzahl.
    if not show_interest_areas():
        return jsonify([])
    try:
        cells = defaultdict(set)
        phone_cells = set()
        for lat, lon, phone in db.session.query(Prospect.latitude, Prospect.longitude, Prospect.phone).filter(
                Prospect.status.in_(('active', 'contacted')), Prospect.share_interest_area.is_(True)):
            if not valid_position(lat, lon):
                continue
            cell = (math.floor(lat / .01), math.floor(lon / .015))
            normalized = re.sub(r'[^0-9]', '', phone or '')
            if normalized.startswith('0049'):
                normalized = '0' + normalized[4:]
            elif normalized.startswith('49'):
                normalized = '0' + normalized[2:]
            if not normalized or (cell, normalized) in phone_cells:
                continue
            phone_cells.add((cell, normalized))
            # Mehrere Kinder an (annähernd) derselben Adresse zählen nur einmal.
            cells[cell].add((round(lat, 4), round(lon, 4)))
        return jsonify([{'bounds': [[round(i * .01, 6), round(j * .015, 6)],
                                    [round((i + 1) * .01, 6), round((j + 1) * .015, 6)]]}
                        for (i, j), households in sorted(cells.items()) if len(households) >= 5])
    except Exception as error:
        return error_response(error, 'Interessensgebiete konnten nicht geladen werden')


@bp.get('/api/routes')
def get_routes():
    try:
        # Dieser Endpunkt bleibt unabhängig von der Sitzung immer öffentlich.
        return jsonify([public_route(route) for route in active_routes()])
    except Exception as error:
        return error_response(error, 'Routen konnten nicht geladen werden')


@bp.get('/api/admin/routes')
@require_admin
def get_admin_routes():
    try:
        return jsonify([private_route(route) for route in WalkingBusRoute.query.order_by(WalkingBusRoute.name).all()])
    except Exception as error:
        return error_response(error, 'Routen konnten nicht geladen werden')


def apply_route_data(route, data, creating=False):
    if creating or 'name' in data:
        route.name = text_field(data, 'name', 'Routenname', 100, True)
    if creating or 'description' in data:
        route.description = text_field(data, 'description', 'Beschreibung', 1000)
    if creating or 'color' in data:
        color = data.get('color', '#1262d6')
        if not isinstance(color, str) or not COLOR.fullmatch(color):
            raise ValidationError('Bitte eine gültige Routenfarbe auswählen.', 'color')
        route.color = color
    if creating or 'route_coordinates' in data:
        coords = data.get('route_coordinates')
        if (not isinstance(coords, list) or not 2 <= len(coords) <= 2000
                or any(not isinstance(point, list) or len(point) != 2 or not valid_position(*point) for point in coords)):
            raise ValidationError('Bitte mindestens zwei gültige Wegpunkte setzen.', 'route_coordinates')
        route.route_coordinates = coords
    if 'is_active' in data:
        if not isinstance(data['is_active'], bool):
            raise ValidationError('Ungültiger Routenstatus.')
        route.is_active = data['is_active']


@bp.post('/api/routes')
@require_admin
def create_route():
    try:
        route = WalkingBusRoute()
        apply_route_data(route, data_json(), creating=True)
        db.session.add(route)
        db.session.commit()
        return jsonify(private_route(route)), 201
    except Exception as error:
        return error_response(error, 'Route konnte nicht gespeichert werden')


@bp.put('/api/routes/<int:route_id>')
@require_admin
def update_route(route_id):
    try:
        route = db.get_or_404(WalkingBusRoute, route_id)
        apply_route_data(route, data_json())
        db.session.commit()
        return jsonify(private_route(route))
    except Exception as error:
        return error_response(error, 'Route konnte nicht gespeichert werden')


@bp.delete('/api/routes/<int:route_id>')
@require_admin
def delete_route(route_id):
    try:
        route = db.get_or_404(WalkingBusRoute, route_id)
        if route.prospects:
            raise ValidationError('Der Route sind noch Interessenten zugeordnet. Deaktiviere sie oder ordne diese zuerst um.')
        db.session.delete(route)
        db.session.commit()
        return jsonify(message='Route gelöscht.')
    except Exception as error:
        return error_response(error, 'Route konnte nicht gelöscht werden')


@bp.get('/api/config')
def get_config():
    try:
        return jsonify(**public_school(school_profile()), interest_areas_enabled=show_interest_areas())
    except Exception as error:
        return error_response(error, 'Schulprofil konnte nicht geladen werden')


@bp.get('/api/admin/school')
@require_admin
def get_school_profile():
    try:
        return jsonify(school_profile())
    except Exception as error:
        return error_response(error, 'Schulprofil konnte nicht geladen werden')


@bp.put('/api/admin/school')
@require_admin
def save_school_profile():
    try:
        data = data_json()
        profile = school_profile()
        for key, label, limit, required in (
            ('school_name', 'Schulname', 150, True),
            ('school_address', 'Schulanschrift', 250, True),
            ('school_principal', 'Schulleitung', 150, False),
            ('contact_name', 'Verantwortliche Stelle', 150, False),
            ('contact_address', 'Kontaktanschrift', 250, False),
            ('contact_phone', 'Kontakttelefon', 60, False),
            ('contact_email', 'Kontakt-E-Mail', 150, False),
        ):
            profile[key] = text_field(data, key, label, limit, required, profile[key])
        if profile['contact_email'] and not EMAIL.fullmatch(profile['contact_email']):
            raise ValidationError('Bitte eine gültige Kontakt-E-Mail eingeben.', 'contact_email')
        coords = data.get('school_coordinates', profile['school_coordinates'])
        if not isinstance(coords, list) or len(coords) != 2 or not valid_position(*coords):
            raise ValidationError('Bitte einen gültigen Schulstandort auswählen.', 'school_coordinates')
        radius = data.get('school_radius', profile['school_radius'])
        if isinstance(radius, bool) or not isinstance(radius, (int, float)) or not 0 < radius <= 200:
            raise ValidationError('Der Einzugsradius muss größer als 0 und höchstens 200 km sein.', 'school_radius')
        raw_classes = data.get('school_classes', profile['school_classes'])
        if not isinstance(raw_classes, list) or len(raw_classes) > 61:
            raise ValidationError('Bitte bis zu 60 Klassen angeben.', 'school_classes')
        classes, seen = [], set()
        for value in raw_classes:
            if not isinstance(value, str) or not re.fullmatch(r'[\w /.-]{1,5}', value.strip()):
                raise ValidationError('Klassenbezeichnungen dürfen höchstens fünf Zeichen enthalten.', 'school_classes')
            value = value.strip()
            canonical = value.casefold()
            if canonical == 'offen' or canonical in seen:
                continue
            seen.add(canonical)
            classes.append(value)
        profile.update(school_coordinates=coords, school_radius=radius, school_classes=[*classes, 'offen'])
        stored = db.session.get(RegistrationSchoolProfile, 1)
        if stored is None:
            stored = RegistrationSchoolProfile(id=1, settings=profile)
            db.session.add(stored)
        else:
            stored.settings = profile
        db.session.commit()
        return jsonify(message='Schulprofil gespeichert.', profile=profile, config=public_school(profile))
    except Exception as error:
        return error_response(error, 'Schulprofil konnte nicht gespeichert werden')
