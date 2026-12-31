"""Regression tests for the separate registration app and its privacy boundaries."""
import os
import unittest
from unittest.mock import patch
from uuid import uuid4
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.schema import CreateSchema, DropSchema

from app.models import db, Prospect, WalkingBusRoute, RegistrationSchoolProfile
from registration_app import create_app
from registration_app.services.geocoding_service import GeocodingService, GeocodingUnavailable


class RegistrationTest(unittest.TestCase):
    def setUp(self):
        url = make_url(os.getenv('TEST_TOKEN_DB', 'sqlite://'))
        settings = {}
        if url.get_backend_name() == 'postgresql':
            schema = 'wb_registration_test_' + uuid4().hex
            engine = create_engine(url)
            self.addCleanup(engine.dispose)
            with engine.begin() as conn:
                conn.execute(CreateSchema(schema))
            def drop_schema():
                with engine.begin() as conn:
                    conn.execute(DropSchema(schema, cascade=True))
            self.addCleanup(drop_schema)
            settings['SQLALCHEMY_ENGINE_OPTIONS'] = {'hide_parameters':True, 'connect_args':{'options':f'-csearch_path={schema}'}}
        elif url.get_backend_name() != 'sqlite' or url.database not in (None, '', ':memory:'):
            raise ValueError('Nur temporäre SQLite- oder PostgreSQL-Testdatenbanken verwenden.')
        env = patch.dict(os.environ, {
            'DATABASE_URL': url.render_as_string(hide_password=False),
            'SECRET_KEY': 'registration-test-key',
            'ADMIN_PASSWORD': 'test-admin',
            'REGISTRATION_COOKIE_SECURE': 'false',
            'REGISTRATION_PUBLIC_INTEREST_AREAS': 'false',
            'SCHOOL_COORDINATES': '52.52,13.405',
            'SCHOOL_NAME': 'Testschule',
            'SCHOOL_ADDRESS': 'Musterstraße 1, Musterstadt',
            'CONTACT_EMAIL': 'startwert@example.invalid',
        })
        env.start()
        self.addCleanup(env.stop)
        self.app = create_app(settings)
        self.app.config['TESTING'] = True
        self.ctx = self.app.app_context()
        self.ctx.push()
        self.addCleanup(self.ctx.pop)
        self.addCleanup(db.engine.dispose)
        if url.get_backend_name() == 'postgresql':
            with db.engine.connect() as conn:
                self.assertEqual(conn.scalar(text('SELECT current_schema()')), schema)
        db.create_all()
        self.addCleanup(db.drop_all)
        self.addCleanup(db.session.remove)
        self.client = self.app.test_client()
        self.route = WalkingBusRoute(name='Route Nord', route_coordinates=[[52.52,13.4],[52.52,13.405]], color='#1262d6')
        db.session.add(self.route)
        db.session.commit()

    def payload(self, **kw):
        return dict(child_first_name='Testkind', child_last_name='Muster', school_class='offen',
                    phone='+49 (176) 12345678', phone_secondary='0176 23456789',
                    address='Musterstraße 7, 12345 Musterstadt', email='test@example.invalid',
                    accompaniment_type='undecided', privacy_acknowledged=True,
                    walking_bus_route_id=self.route.id, **kw) if not kw else self.payload() | kw

    def login(self):
        response = self.client.post('/api/auth/login', json={'password':'test-admin'})
        self.assertEqual(response.status_code, 200)
        return {'X-CSRF-Token': response.json['csrf_token']}

    def register(self, **kw):
        with patch.object(GeocodingService, 'geocode_address', return_value=(52.521,13.405,None)):
            return self.client.post('/api/register', json=self.payload(**kw))

    def test_registration_valid_and_no_public_identity(self):
        response = self.register()
        self.assertEqual(response.status_code, 201)
        self.assertNotIn('prospect_id', response.json)
        p = Prospect.query.one()
        self.assertEqual(p.phone, '+4917612345678')
        self.assertEqual(p.phone_secondary, '017623456789')
        self.assertIsNone(p.pending_address)
        self.assertIsNotNone(p.privacy_acknowledged_at)
        self.assertEqual(p.to_dict(), {})
        self.assertEqual(self.client.get('/api/prospects').status_code, 403)
        self.assertEqual(self.client.get(f'/api/prospects/{p.id}').status_code, 403)
        self.assertEqual(self.client.get('/api/admin/routes').status_code, 403)
        self.assertNotIn('prospect_count', self.client.get('/api/routes').json[0])
        self.assertNotIn('Testkind', self.client.get('/').text)
        self.assertEqual(self.client.get('/api/interest-areas').json, [])
        self.assertEqual(self.client.get('/api/auth/status').headers.get('Set-Cookie'), None)

    def test_validation_before_geocoding(self):
        for fields, field in [
            ({'privacy_acknowledged': False}, 'privacy_acknowledged'),
            ({'child_first_name': 'x' * 101}, 'child_first_name'),
            ({'phone': '+' + '1' * 30}, 'phone'),
            ({'phone': 'abc'}, 'phone'),
            ({'walking_bus_route_id': 9999999999}, 'walking_bus_route_id'),
            ({'school_class': '5z'}, 'school_class'),
            ({'email': 'not email'}, 'email'),
        ]:
            with self.subTest(field=field), patch.object(GeocodingService, 'geocode_address') as geocoder:
                response = self.client.post('/api/register', json=self.payload(**fields))
                self.assertEqual(response.status_code, 400, response.json)
                self.assertEqual(response.json['field'], field)
                geocoder.assert_not_called()
        self.assertEqual(self.client.post('/api/register', json=[]).status_code, 400)
        self.assertEqual(Prospect.query.count(), 0)

    def test_invalid_address_and_geocoder_outage(self):
        with patch.object(GeocodingService, 'geocode_address', return_value=(None,None,'Adresse nicht gefunden')):
            response = self.client.post('/api/register', json=self.payload())
        self.assertEqual(response.status_code, 400)
        self.assertEqual(Prospect.query.count(), 0)
        with patch.object(GeocodingService, 'geocode_address', side_effect=GeocodingUnavailable()):
            response = self.client.post('/api/register', json=self.payload())
        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.json['location_pending'])
        p = Prospect.query.one()
        self.assertIsNone(p.latitude)
        self.assertEqual(p.pending_address, self.payload()['address'])
        self.assertEqual(self.client.get('/api/prospects').status_code, 403)
        headers = self.login()
        self.assertEqual(self.client.get('/api/prospects').json[0]['pending_address'], p.pending_address)
        self.assertEqual(self.client.put(f'/api/prospects/{p.id}', json={'latitude':52.5,'longitude':13.4}, headers=headers).status_code, 200)
        db.session.refresh(p)
        self.assertIsNone(p.pending_address)
        self.assertAlmostEqual(p.latitude, 52.5)

    def test_manual_location_after_unresolved_address(self):
        with patch.object(GeocodingService, 'geocode_address', return_value=(None,None,'Adresse nicht gefunden')):
            response = self.client.post('/api/register', json=self.payload())
            self.assertEqual(response.status_code, 400)
            self.assertTrue(response.json['manual_location_allowed'])
            response = self.client.post('/api/register', json=self.payload(allow_manual_location=True))
            self.assertEqual(response.status_code, 201)
            self.assertTrue(response.json['location_pending'])
        with patch.object(GeocodingService, 'geocode_address', return_value=(None,None,'Die Adresse liegt außerhalb des Einzugsgebiets')):
            response = self.client.post('/api/register', json=self.payload(allow_manual_location=True))
            self.assertEqual(response.status_code, 400)
            self.assertFalse(response.json['manual_location_allowed'])

    def test_area_sharing_opt_in_and_admin_revocation(self):
        with patch.dict(os.environ, {'REGISTRATION_PUBLIC_INTEREST_AREAS':'true'}):
            self.assertEqual(self.register().status_code, 201)
            self.assertEqual(self.register(share_interest_area=True).status_code, 201)
            first, second = Prospect.query.order_by(Prospect.id).all()
            self.assertFalse(first.share_interest_area)
            self.assertTrue(second.share_interest_area)
            headers = self.login()
            self.assertEqual(self.client.put(f'/api/prospects/{second.id}', json={'share_interest_area':False}, headers=headers).status_code, 200)
            db.session.refresh(second)
            self.assertFalse(second.share_interest_area)
            self.assertEqual(self.client.put(f'/api/prospects/{second.id}', json={'share_interest_area':True}, headers=headers).status_code, 200)
            db.session.refresh(second)
            self.assertFalse(second.share_interest_area)

    def test_admin_auth_csrf_and_lifecycle(self):
        self.register()
        p = Prospect.query.one()
        self.assertEqual(self.client.get('/admin').status_code, 200)
        self.assertEqual(self.client.post('/api/auth/login', json={'password':'incorrect'}).status_code, 401)
        headers = self.login()
        self.assertIn('csrf_token', self.client.get('/api/auth/status').json)
        self.assertEqual(self.client.get('/api/prospects').json[0]['child_last_name'], 'Muster')
        self.assertEqual(self.client.get('/api/admin/routes').json[0]['prospect_count'], 1)
        self.assertNotIn('prospect_count', self.client.get('/api/routes').json[0])
        self.assertEqual(self.client.put(f'/api/prospects/{p.id}', json={'status':'contacted'}).status_code, 403)
        self.assertEqual(self.client.put(f'/api/prospects/{p.id}', json={'status':'contacted'}, headers=headers).status_code, 200)
        self.assertEqual(self.client.put(f'/api/prospects/{p.id}', json={'status':'enrolled'}, headers=headers).status_code, 200)
        self.assertEqual(self.client.get('/api/prospects').json[0]['status'], 'enrolled')
        self.assertEqual(self.client.delete(f'/api/prospects/{p.id}', headers=headers).status_code, 200)
        self.assertEqual(self.client.post('/api/auth/logout', headers=headers).status_code, 200)
        self.assertEqual(self.client.get('/api/prospects').status_code, 403)

    def test_route_crud_and_filter(self):
        headers = self.login()
        payload = {'name':'Neue Route', 'color':'#ff6600', 'route_coordinates':[[52.52,13.39],[52.52,13.405]], 'is_active':False}
        self.assertEqual(self.client.post('/api/routes', json=payload).status_code, 403)
        self.assertEqual(self.client.post('/api/routes', headers=headers, json=payload | {'route_coordinates':[[100,13]]}).status_code, 400)
        response = self.client.post('/api/routes', headers=headers, json=payload)
        self.assertEqual(response.status_code, 201)
        rid = response.json['id']
        self.assertEqual(len(self.client.get('/api/routes').json), 1)
        self.assertEqual(self.client.put(f'/api/routes/{rid}', headers=headers, json={'is_active':True}).status_code, 200)
        self.assertEqual(len(self.client.get('/api/routes').json), 2)
        self.assertEqual(self.client.delete(f'/api/routes/{rid}', headers=headers).status_code, 200)

    def test_interest_areas_are_opt_in_coarse_and_thresholded(self):
        with patch.dict(os.environ, {'REGISTRATION_PUBLIC_INTEREST_AREAS':'true'}):
            for i in range(5):
                db.session.add(Prospect(child_first_name='Privat', child_last_name='Muster', school_class='1a',
                    phone=f'0176000000{i}', latitude=52.521 + i * .001, longitude=13.412 + i * .0003,
                    accompaniment_type='companion', status='active', share_interest_area=True))
            db.session.commit()
            areas = self.client.get('/api/interest-areas').json
            self.assertEqual(len(areas), 1)
            self.assertEqual(set(areas[0]), {'bounds'})
            self.assertAlmostEqual(areas[0]['bounds'][1][0] - areas[0]['bounds'][0][0], .01)
            self.assertNotIn('Privat', str(areas))
            Prospect.query.first().status = 'declined'
            db.session.commit()
            self.assertEqual(self.client.get('/api/interest-areas').json, [])
        self.assertEqual(self.client.get('/api/interest-areas').json, [])

    def test_pages_local_assets_and_security_headers(self):
        for url in ('/', '/register', '/admin', '/routes', '/datenschutz', '/impressum'):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200)
            self.assertNotIn('cdn.jsdelivr', response.text)
            self.assertEqual(response.headers['Cache-Control'], 'no-store')
            self.assertIn("frame-ancestors 'none'", response.headers['Content-Security-Policy'])
        for url in ('/static/css/registration.css', '/static/js/registration-admin.js',
                    '/static/vendor/leaflet-1.9.4/dist/leaflet.js', '/static/icons/walkbus-192.png'):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200, url)
            response.close()

    def test_editable_school_profile_and_legacy_data(self):
        self.assertEqual(self.register(school_class='1a').status_code, 201)
        p = Prospect.query.one()
        self.assertEqual(self.client.get('/api/admin/school').status_code, 403)
        self.assertEqual(self.client.put('/api/admin/school', json={}).status_code, 403)
        headers = self.login()
        defaults = self.client.get('/api/admin/school').json
        self.assertEqual(defaults['school_name'], 'Testschule')
        self.assertEqual(defaults['contact_email'], 'startwert@example.invalid')
        payload = {'school_name':'Neue Beispielschule', 'school_address':'Neuer Schulweg 7',
                   'school_coordinates':[50.65,6.78], 'school_radius':8, 'school_classes':['1d','2d','1D','offen'],
                   'contact_email':'', 'contact_name':'Testorganisation'}
        self.assertEqual(self.client.put('/api/admin/school', json=payload).status_code, 403)
        for key,value in [('school_coordinates',[91,6.78]),('school_radius',0),('school_classes',['viel zu lang']),('school_name','')]:
            with self.subTest(key=key):
                self.assertEqual(self.client.put('/api/admin/school', headers=headers, json=payload | {key:value}).status_code, 400)
        response = self.client.put('/api/admin/school', headers=headers, json=payload)
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(RegistrationSchoolProfile.query.count(), 1)
        self.assertEqual(self.client.get('/api/admin/school').json['contact_email'], '')
        self.assertEqual(self.client.get('/api/config').json['school_classes'], ['1d','2d','offen'])
        self.assertNotIn('contact_name', self.client.get('/api/config').json)
        self.assertIn('Neue Beispielschule', self.client.get('/').text)
        self.assertIn('Neuer Schulweg 7', self.client.get('/').text)
        self.assertIn('Testorganisation', self.client.get('/impressum').text)
        self.assertIn('Testorganisation', self.client.get('/datenschutz').text)
        self.assertNotIn('startwert@example.invalid', self.client.get('/impressum').text)
        self.assertIn('value="1d"', self.client.get('/register').text)
        self.assertNotIn('value="1a"', self.client.get('/register').text)
        self.assertEqual(self.client.put(f'/api/prospects/{p.id}', headers=headers, json={'school_class':'1a','status':'contacted'}).status_code, 200)
        self.assertEqual(self.register(school_class='1a').status_code, 400)
        with patch.object(GeocodingService, 'geocode_address', autospec=True, return_value=(50.651,6.78,None)) as geocoder:
            self.assertEqual(self.client.post('/api/register', json=self.payload(school_class='1d')).status_code, 201)
            instance = geocoder.call_args.args[0]
            self.assertEqual((instance.school_lat,instance.school_lon,instance.max_radius_km), (50.65,6.78,8))
        self.assertEqual(Prospect.query.count(), 2)
        self.assertEqual(WalkingBusRoute.query.count(), 1)
        with patch.dict(os.environ, {'SCHOOL_NAME':'Anderer Startwert', 'CONTACT_EMAIL':'old@example.invalid'}):
            self.assertEqual(self.client.get('/api/config').json['school_name'], 'Neue Beispielschule')
            self.assertEqual(self.client.get('/api/admin/school').json['contact_email'], '')

    def test_fresh_installation_without_coordinates(self):
        with patch.dict(os.environ, {'SCHOOL_COORDINATES':'', 'SCHOOL_NAME':'', 'SCHOOL_ADDRESS':''}):
            config = self.client.get('/api/config').json
            self.assertFalse(config['school_configured'])
            self.assertIsNone(config['school_coordinates'])
            self.assertNotIn('id="public-map"', self.client.get('/').text)
            self.assertNotIn('id="registration-form"', self.client.get('/register').text)
            self.assertEqual(self.register().status_code, 503)
            self.assertEqual(self.client.get('/admin').status_code, 200)
            headers = self.login()
            response = self.client.put('/api/admin/school', headers=headers, json={
                'school_name':'Neue Schule','school_address':'Musterweg 1','school_coordinates':[50.65,6.78]})
            self.assertEqual(response.status_code, 200, response.json)
            self.assertTrue(self.client.get('/api/config').json['school_configured'])
            self.assertIn('id="public-map"', self.client.get('/').text)
            self.assertIn('id="registration-form"', self.client.get('/register').text)
