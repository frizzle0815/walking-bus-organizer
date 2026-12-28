"""Regressionstests für die ausgelagerten Skripte und Stylesheets."""

import os
import re
import tempfile
import unittest
from unittest.mock import patch

from flask import Flask, render_template


class PageAssets(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, VAPID_KEY_STORAGE=tmp + "/keys.json"):
            from app.routes import bp
        cls.app = Flask('app')
        cls.app.register_blueprint(bp)
        cls.app.testing = True

    def test_local_styles_and_scripts_are_served(self):
        client = self.app.test_client()
        checked = set()
        with self.app.test_request_context('/'):
            for template in self.app.jinja_env.list_templates():
                with self.subTest(template=template):
                    html = render_template(
                        template, today='2027-01-03', git_revision={}, tokens=[],
                        grouped_subscriptions={}, grouped_logs={}, grouped_jobs={}, token_count=0, max_tokens=5)
                    for url in re.findall(r'(?:src|href)="(/static/(?:css|js)/[^"]+)"', html):
                        if url in checked:
                            continue
                        with client.get(url) as asset:
                            self.assertEqual(asset.status_code, 200, url)
                            self.assertTrue(asset.data.strip(), url)
                        checked.add(url)
        self.assertIn('/static/js/auth.js', checked)
        self.assertIn('/static/css/base.css', checked)

    def test_dashboard_startup_order(self):
        with self.app.test_request_context('/'):
            html = render_template('index.html')
        sequence = ['js/auth.js', 'js/activity.js', 'function showLoadError',
                    'js/live-state.js', 'js/index.js', 'js/base.js']
        positions = [html.index(marker) for marker in sequence]
        self.assertEqual(positions, sorted(positions))
        calendar = self.app.test_client().get('/calendar')
        self.assertRegex(calendar.text, r'id="calendar-container" data-today="\d{4}-\d{2}-\d{2}"')

    def test_side_menu_routes_and_active_page(self):
        paths = ['/', '/admin', '/companions', '/calendar', '/notifications', '/share']
        for path in paths:
            with self.subTest(path=path), self.app.test_request_context(path):
                html = render_template('base.html')
                menu = html.split('<nav aria-label="Hauptmenü">')[1].split('</nav>')[0]
                self.assertEqual(re.findall(r'href="([^"]+)"', menu), paths)
                self.assertEqual(re.findall(r'href="([^"]+)" aria-current="page"', menu), [path])
                self.assertEqual('id="fontSizeSlider"' in html, path == '/')
                self.assertIn('id="darkModeToggle"', html)
                self.assertIn('id="install-app" hidden', html)

        with self.app.test_request_context('/login'):
            html = render_template('login.html', hide_menu=True, git_revision={})
            self.assertNotIn('id="app-menu"', html)
