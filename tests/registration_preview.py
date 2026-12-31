"""Lokale Registrierungs-Vorschau mit fiktiven Daten und ohne externes Geocoding.

Aus dem Repository-Stamm:
    python tests/registration_preview.py --test
    python tests/registration_preview.py --port 8001

Voraussetzung: installierte requirements.txt. Die Datenbank ist temporär.
Der Server ist nur lokal erreichbar (127.0.0.1); Admin-Passwort: preview-only.
Nicht als Produktionsserver verwenden.
"""
import argparse
import os
from pathlib import Path
import secrets
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

def create_preview(database):
    # Force isolated settings even when production environment variables exist.
    os.environ.update(
        DATABASE_URL=f'sqlite:///{database}',
        SECRET_KEY=secrets.token_hex(32),
        ADMIN_PASSWORD='preview-only',
        REGISTRATION_COOKIE_SECURE='false',
        REGISTRATION_PUBLIC_INTEREST_AREAS='true',
        SCHOOL_COORDINATES='52.5200,13.4050',
        SCHOOL_RADIUS='5',
        SCHOOL_NAME='Beispielschule (Test)',
        SCHOOL_ADDRESS='Musterstraße 1, 10115 Beispielstadt',
        CONTACT_NAME='Testkontakt',
        CONTACT_ADDRESS='Musterstraße 1, 10115 Beispielstadt',
        CONTACT_EMAIL='test@example.invalid',
        CONTACT_PHONE='000000000',
        SCHOOL_PRINCIPAL='Testperson',
        REDIS_URL='redis://localhost:6379',
    )
    from registration_app import create_app
    from app.models import db, Prospect, WalkingBusRoute
    from registration_app.services.geocoding_service import GeocodingService
    # Return fictional locations only; no real addresses reach an external provider.
    def fake_geocode(self, address):
        if not address or not address.lower().startswith(('muster', 'test', 'beispiel')):
            return None, None, 'Testumgebung: Bitte eine Musteradresse verwenden.'
        return 52.5180, 13.4020, 'Musteradresse (Test)'
    GeocodingService.geocode_address = fake_geocode
    app = create_app()
    with app.app_context():
        db.create_all()
        if not WalkingBusRoute.query.first():
            north = WalkingBusRoute(name='Route Nord', description='Fiktive Teststrecke', color='#198754',
                                    route_coordinates=[[52.524,13.397],[52.522,13.401],[52.520,13.405]])
            south = WalkingBusRoute(name='Route Süd', description='Fiktive Teststrecke', color='#0d6efd',
                                    route_coordinates=[[52.515,13.411],[52.517,13.408],[52.520,13.405]])
            db.session.add_all([north, south])
            db.session.flush()
            db.session.add_all([
                Prospect(child_first_name='Testkind A', child_last_name='Muster', school_class='1a',
                         phone='00000001', email='a@example.invalid', latitude=52.523, longitude=13.399,
                         walking_bus_route_id=north.id, accompaniment_type='companion'),
                Prospect(child_first_name='Testkind B', child_last_name='Muster', school_class='2b',
                         phone='00000002', email='b@example.invalid', latitude=52.516, longitude=13.410,
                         walking_bus_route_id=south.id, accompaniment_type='substitute', status='contacted'),
                Prospect(child_first_name='Testkind C', child_last_name='Muster', school_class='3a',
                         phone='00000003', latitude=52.519, longitude=13.401, accompaniment_type='companion'),
                Prospect(child_first_name='Jona', child_last_name='Beispiel', school_class='2a',
                         phone='00000004', pending_address='Musterweg 3, Beispielstadt', accompaniment_type='undecided'),
                *[Prospect(child_first_name=['Mia','Felix','Lou','Nora','Emil'][index-1], child_last_name='Muster', school_class='1b',
                           phone=f'000001{index:02}', latitude=52.523 + index * .0008, longitude=13.417 + index * .0004,
                           status='contacted' if index in (2,4) else 'active',
                           accompaniment_type='undecided', share_interest_area=True) for index in range(1, 6)],
            ])
            db.session.commit()
    return app

def smoke_test():
    with tempfile.TemporaryDirectory() as tmp:
        app = create_preview(Path(tmp) / 'smoke.sqlite')
        app.config['TESTING'] = True
        client = app.test_client()
        for path in ('/', '/register', '/impressum', '/datenschutz', '/admin', '/api/config', '/api/routes', '/api/interest-areas'):
            response = client.get(path)
            assert response.status_code == 200, (path, response.status_code)
            print(f'PASS {path}')
        assert client.get('/api/prospects').status_code == 403
        assert client.get('/api/admin/routes').status_code == 403
        assert 'prospect_count' not in client.get('/api/routes').get_json()[0]
        assert client.post('/api/auth/login', json={'password':'wrong'}).status_code == 401
        auth = client.post('/api/auth/login', json={'password':'preview-only'})
        assert auth.status_code == 200
        headers = {'X-CSRF-Token': auth.get_json()['csrf_token']}
        assert 'latitude' in client.get('/api/prospects').get_json()[0]
        assert client.post('/api/auth/logout', headers=headers).status_code == 200
        assert client.get('/api/prospects').status_code == 403
        print('PASS Admin login/logout and access control')
        created = client.post('/api/register', json={'child_first_name':'Testkind D','child_last_name':'Muster','school_class':'2a',
                 'phone':'00000004','address':'Musterstraße 10','accompaniment_type':'companion','walking_bus_route_id':1,
                 'privacy_acknowledged': True})
        assert created.status_code == 201, created.get_json()
        print('PASS mocked geocoding and registration')
        print('All smoke tests passed.')

if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--test', action='store_true')
    parser.add_argument('--port', type=int, default=8001)
    args = parser.parse_args()
    if args.test:
        smoke_test()
    else:
        with tempfile.TemporaryDirectory() as tmp:
            app = create_preview(Path(tmp) / 'preview.sqlite')
            app.run(host='127.0.0.1', port=args.port, debug=False, use_reloader=False)
