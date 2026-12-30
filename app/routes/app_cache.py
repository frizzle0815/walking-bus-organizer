"""Versionierte Dateien und explizit freigegebene, unpersönliche Menügerüste."""

from hashlib import sha256
import json
from pathlib import Path

from flask import Response, render_template, request, url_for

from .. import TIMEZONE
from ..auth import TOKEN_VALIDITY_MINUTES
from . import bp


ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / 'static'
# Der Image-Build hinterlegt Release-Tag bzw. Branch und Build-Nummer.
VERSION_FILE = ROOT / 'VERSION'
APP_VERSION = VERSION_FILE.read_text(encoding='utf-8').strip() if VERSION_FILE.is_file() else ''
PAGE_NAMES = {
    'main.index': 'Start',
    'main.admin': 'Teilnehmer',  # Historischer Endpunkt für /teilnehmer. /admin ist main.management.
    'main.companions': 'Begleiter',
    'main.calendar_view': 'Kalender',
    'main.notifications_view': 'Erinnerungen',
    'main.share': 'Login-Link'
}
# /notifications enthält Namen. Dort nur die Dateien vorladen.
SHELLS = ('main.index', 'main.admin', 'main.companions', 'main.calendar_view', 'main.share')
MENU_FILES = {
    'css/base.css', 'js/base.js', 'js/auth.js', 'js/activity.js',
    'js/companion-route.js', 'js/live-state.js', 'js/push-device.js', 'css/walking-scene.css', 'js/walking-scene.js',
    'css/day-editor.css', 'js/day-editor.js',
    *(f'{ext}/{page}.{ext}' for ext in ('css', 'js')
      for page in ('index', 'admin', 'companions', 'calendar', 'share', 'notifications')),
}

# Einmal beim Prozessstart, unabhängig von Git und identisch auf allen Workern.
FILE_VERSIONS = {
    path.relative_to(STATIC).as_posix(): sha256(path.read_bytes()).hexdigest()[:16]
    for pattern in ('css/*.css', 'js/*.js') for path in STATIC.glob(pattern)
}

# Die Versionsnummer im Ordner gilt auch für relative Schriftpfade aus den Stylesheets.
VENDOR_FILES = {
    path.relative_to(STATIC).as_posix()
    for path in (STATIC / 'vendor').rglob('*') if path.is_file()
}

PUSH_VERSION = sha256((STATIC / 'service-worker.js').read_bytes() +
                      (STATIC / 'js/push-device.js').read_bytes()).hexdigest()[:16]


def build_version():
    digest = sha256(json.dumps(FILE_VERSIONS, sort_keys=True).encode())
    digest.update(json.dumps([PAGE_NAMES, SHELLS, sorted(MENU_FILES)]).encode())
    digest.update(f'{TIMEZONE}:{TOKEN_VALIDITY_MINUTES}:{APP_VERSION}:{PUSH_VERSION}'.encode())
    for path in sorted((ROOT / 'templates').glob('*.html')):
        digest.update(path.name.encode())
        digest.update(path.read_bytes())
    digest.update((STATIC / 'offline-worker.js').read_bytes())
    return digest.hexdigest()[:16]


VERSION = build_version()


@bp.app_context_processor
def menu_version():
    return {'app_version': APP_VERSION or f'Build {VERSION[:7]}',
            'menu_version': VERSION, 'push_version': PUSH_VERSION, 'page_names': PAGE_NAMES}


@bp.app_url_defaults
def version_static_url(endpoint, values):
    if endpoint == 'static' and values.get('filename') in FILE_VERSIONS:
        values['v'] = FILE_VERSIONS[values['filename']]


@bp.after_app_request
def cache_policy(response):
    if request.endpoint == 'static':
        filename = request.view_args.get('filename')
        version = FILE_VERSIONS.get(filename)
        if response.status_code == 200 and (
                filename in VENDOR_FILES or (version and request.args.get('v') == version)):
            response.headers['Cache-Control'] = 'public, max-age=31536000, immutable'
    elif request.blueprint == bp.name:
        if request.endpoint in ('main.live_state', 'main.check_auth'):
            response.headers['X-WB-Version'] = VERSION
        if (request.endpoint in SHELLS
                and request.method == 'GET' and not request.query_string
                and not request.cookies and not request.headers.get('Authorization')
                and request.headers.get('X-WB-Shell') == VERSION
                and response.status_code == 200 and response.mimetype == 'text/html'):
            response.headers['X-WB-Shell'] = VERSION
            response.headers['Cache-Control'] = 'private, no-cache'
        elif (response.mimetype == 'text/html' or request.path.startswith('/api/')
              or request.endpoint in ('main.manifest', 'main.pwa_login_route')):
            response.cache_control.private = True
            response.cache_control.no_store = True
    return response


@bp.route('/static/offline.html')
def offline_page():
    return render_template('offline.html')


@bp.route('/offline-worker.js')
def offline_worker():
    config = dict(version=VERSION, pages=[url_for(name) for name in SHELLS],
                  assets=[url_for('static', filename=name) for name in sorted(MENU_FILES)])
    script = (STATIC / 'offline-worker.js').read_text(encoding='utf-8')
    return Response(f'const menuCache = {json.dumps(config)};\n{script}',
                    mimetype='application/javascript', headers={'Cache-Control': 'no-cache'})
