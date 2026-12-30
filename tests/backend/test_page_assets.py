"""Regressionstests für die ausgelagerten Skripte und Stylesheets."""

import json
import re
import struct
from datetime import date, datetime
from unittest.mock import patch
from urllib.parse import urljoin

from flask import render_template

from .support import AppCase


class PageAssets(AppCase):
    def test_local_styles_and_scripts_are_served(self):
        checked = set()
        with self.app.test_request_context('/'):
            for template in self.app.jinja_env.list_templates():
                with self.subTest(template=template):
                    html = render_template(
                        template, today='2027-01-03', tokens=[],
                        grouped_subscriptions={}, grouped_logs={}, system={}, groups={},
                        token_count=0, max_tokens=5)
                    self.assertNotRegex(html, r'<(?:script|link)\b[^>]+(?:src|href)="(?:https?:)?//')
                    for url in re.findall(r'(?:src|href)="(/static/(?:css|js)/[^"]+)"', html):
                        if url.split('?')[0] in checked:
                            continue
                        with self.client.get(url) as asset:
                            self.assertEqual(asset.status_code, 200, url)
                            self.assertTrue(asset.data.strip(), url)
                            self.assertRegex(url, r'\?v=[0-9a-f]{16}$')
                            self.assertTrue(asset.cache_control.immutable)
                        checked.add(url.split('?')[0])
        self.assertIn('/static/js/auth.js', checked)
        self.assertIn('/static/css/base.css', checked)

    def test_bundled_libraries_and_icon_fonts_are_local_and_cacheable(self):
        html = self.client.get('/').text
        files = re.findall(r'(?:src|href)="(/static/vendor/[^"]+)"', html)
        self.assertEqual({url.rsplit('/', 1)[1] for url in files}, {
            'bootstrap.min.css', 'bootstrap.bundle.min.js', 'bootstrap-icons.min.css',
            'all.min.css', 'axios.min.js', 'pwacompat.min.js',
        })
        fonts = set()
        for url in files:
            with self.client.get(url) as asset:
                self.assertEqual(asset.status_code, 200, url)
                self.assertTrue(asset.cache_control.immutable, url)
                if url.endswith('.css'):
                    for ref in re.findall(r"""url\(["']?([^"')]+)""", asset.text):
                        if not ref.startswith('data:'):
                            fonts.add(urljoin(url, ref))
        self.assertTrue(any('bootstrap-icons.woff2' in font for font in fonts))
        self.assertTrue(any('fa-solid-900.woff2' in font for font in fonts))
        for url in fonts:
            self.assertTrue(url.startswith('/static/vendor/'), url)
            with self.client.get(url) as font:
                self.assertEqual(font.status_code, 200, url)
                self.assertTrue(font.cache_control.immutable, url)
                if '.woff2' in url:
                    self.assertEqual(font.data[:4], b'wOF2')

    def test_offline_fallback_is_self_contained(self):
        offline = self.client.get('/static/offline.html')
        self.assertEqual(offline.status_code, 200)
        self.assertNotIn('<script src=', offline.text)
        self.assertIn('function showSavedToday(', offline.text)
        self.assertIn('function showSavedToday(', self.client.get('/').text)

    def test_dashboard_startup_order(self):
        with self.app.test_request_context('/'):
            html = render_template('index.html')
        self.assertNotIn('loading-overlay', html)
        self.assertNotIn('Lade Walking Bus', html)
        sequence = ['js/auth.js', 'js/activity.js', 'function showLoadError',
                    'js/live-state.js', 'js/index.js', 'js/base.js']
        positions = [html.index(marker) for marker in sequence]
        self.assertEqual(positions, sorted(positions))
        calendar = self.client.get('/calendar')
        self.assertRegex(calendar.text, r'id="calendar-container" data-today="\d{4}-\d{2}-\d{2}"')

    def test_side_menu_routes_and_active_page(self):
        paths = ['/', '/teilnehmer', '/companions', '/calendar', '/notifications', '/share']
        labels = ['Start', 'Teilnehmer', 'Begleiter', 'Kalender', 'Erinnerungen', 'Login-Link']
        for path, label in zip(paths, labels):
            with self.subTest(path=path), self.app.test_request_context(path):
                html = render_template('base.html')
                self.assertIn(f'<title>{label} · Walking Bus</title>', html)
                self.assertIn(f'property="og:title" content="{label} · Walking Bus"', html)
                self.assertIn('property="og:image" content="http://localhost/static/icons/walkbus-512.png"', html)
                self.assertIn('name="theme-color" content="#ffffff"', html)
                menu = html.split('<nav aria-label="Hauptmenü">')[1].split('</nav>')[0]
                self.assertEqual(re.findall(r'href="([^"]+)"', menu), paths)
                settings = html.split('<div class="menu-settings">')[1].split('</div>')[0]
                self.assertIn('id="open-guide" href="/#anleitung"', settings)
                version = html.split('<a class="menu-version"')[1].split('</a>')[0]
                self.assertIn('href="https://github.com/frizzle0815/walking-bus-organizer"', version)
                self.assertIn('target="_blank" rel="noopener noreferrer"', version)
                self.assertIn('auf GitHub öffnen', version)
                self.assertEqual(re.findall(r'href="([^"]+)" aria-current="page"', menu), [path])
                self.assertEqual('id="fontSizeSlider"' in html, path == '/')
                for element in ('connection-status', 'notification-status', 'current-time'):
                    self.assertEqual(f'id="{element}"' in html, path == '/')
                self.assertIn('id="darkModeToggle"', html)
                self.assertIn('id="install-app" hidden', html)

        with self.app.test_request_context('/login'):
            html = render_template('login.html', hide_menu=True)
            self.assertNotIn('id="app-menu"', html)

    def test_menu_version_changes_with_the_build_and_invalidates_cached_pages(self):
        from app.routes import app_cache
        with patch.object(app_cache, 'APP_VERSION', 'develop · Build 23'):
            self.assertIn('develop · Build 23', self.client.get('/').text)
            development = app_cache.build_version()
        with patch.object(app_cache, 'APP_VERSION', 'v1.07b'):
            self.assertIn('v1.07b', self.client.get('/calendar').text)
            self.assertNotEqual(development, app_cache.build_version())

    def test_temp_login_link_preview_without_session(self):
        client = self.app.test_client(use_cookies=False)
        url = 'https://example.test/temp-login/Example123'
        page = client.get(url, headers={'User-Agent': 'WhatsApp', 'Accept': 'text/html'})
        self.assertEqual(page.status_code, 200)
        self.assertNotIn('Set-Cookie', page.headers)
        tags = re.findall(r'<meta property="og:([^"]+)" content="([^"]+)"', page.text)
        preview = dict(tags)
        self.assertEqual(len(tags), len(preview))
        self.assertEqual(preview['url'], url)
        self.assertEqual(preview['title'], 'Walking Bus')
        self.assertEqual(preview['description'], 'Dein persönlicher Zugang zur Walking Bus App.')
        self.assertEqual(preview['image'], 'https://example.test/static/icons/walkbus-512.png')
        with client.get(preview['image']) as image:
            self.assertEqual(image.status_code, 200)
            self.assertEqual(image.mimetype, preview['image:type'])
            self.assertEqual(struct.unpack('>II', image.data[16:24]),
                             (int(preview['image:width']), int(preview['image:height'])))
        self.assertIn('content="Plane deinen Walking Bus"', self.client.get('/').text)

    def test_pwa_launch_icons_and_token_url(self):
        manifest = self.client.get('/manifest?token=Example123').json
        self.assertEqual(manifest['start_url'], '/pwa-login/Example123')
        self.assertEqual(manifest['display'], 'standalone')
        self.assertEqual(manifest['theme_color'], '#ffffff')
        icons = manifest['icons']
        self.assertEqual({(icon['sizes'], icon.get('purpose', 'any')) for icon in icons},
                         {('192x192', 'any'), ('512x512', 'any'), ('512x512', 'maskable')})
        for icon in icons:
            with self.subTest(path=icon['src']), self.client.get(icon['src']) as response:
                self.assertEqual(response.mimetype, 'image/png')
                width, height = struct.unpack('>II', response.data[16:24])
                self.assertEqual(icon['sizes'], f'{width}x{height}')
        self.assertIn('rel="apple-touch-icon" href="/static/icons/walkbus-192.png"', self.client.get('/').text)

    def test_worker_preloads_only_generic_pages_and_versioned_assets(self):
        worker = self.client.get('/offline-worker.js')
        self.assertTrue(worker.cache_control.no_cache)
        assignment = re.search(r'\bconst\s+menuCache\s*=\s*', worker.text)
        self.assertIsNotNone(assignment)
        config, _ = json.JSONDecoder().raw_decode(worker.text, assignment.end())
        for url in ['/api/live-state', '/api/check-auth-cookie']:
            self.assertEqual(self.client.get(url).headers['X-WB-Version'], config['version'])
        self.assertEqual(config['pages'], ['/', '/teilnehmer', '/companions', '/calendar', '/share'])
        for url in config['assets']:
            self.assertRegex(url, r'^/static/(css|js)/[\w.-]+\?v=[0-9a-f]{16}$')
            with self.client.get(url) as asset:
                self.assertTrue(asset.cache_control.immutable, url)
        with self.client.get('/static/js/admin.js?v=old') as asset:
            self.assertFalse(asset.cache_control.immutable)

        headers = {'X-WB-Shell': config['version']}
        for url in config['pages']:
            shell = self.client.get(url, headers=headers)
            self.assertEqual(shell.headers.get('X-WB-Shell'), config['version'], url)
            self.assertIn(f'data-menu-version="{config["version"]}"', shell.text)
            self.assertRegex(shell.text, r'data-push-version="[a-f0-9]{16}"')
            self.assertNotIn('Set-Cookie', shell.headers)
            self.assertTrue(self.client.get(url).cache_control.no_store)

        for url in ['/admin', '/verwaltung', '/teilnehmer?token=example', '/api/check-auth-cookie', '/manifest?token=example']:
            response = self.client.get(url, headers=headers)
            self.assertTrue(response.cache_control.no_store, url)
            self.assertNotIn('X-WB-Shell', response.headers)
        self.client.set_cookie('auth_token', 'example')
        self.assertNotIn('X-WB-Shell', self.client.get('/', headers=headers).headers)

    def test_calendar_expires_at_next_local_midnight(self):
        from app import TIMEZONE
        with patch('app.routes.calendar.get_current_date', return_value=date(2026, 3, 29)):
            response = self.client.get('/calendar')
        expiry = datetime.fromtimestamp(int(response.headers['X-WB-Expires']) / 1000, TIMEZONE)
        self.assertEqual(expiry.isoformat()[:19], '2026-03-30T00:00:00')
