"""Build the static Pages demo from the same UI sources as the app."""
from pathlib import Path
import shutil
import sys

root = Path(__file__).resolve().parents[2]
out = Path(sys.argv[1])
shutil.copytree(root / 'site', out, dirs_exist_ok=True)

# Allowlist only UI files. No authentication, service worker or live connection.
for asset in (
    'css/base.css', 'css/index.css', 'css/walking-scene.css',
    'js/index.js', 'js/walking-scene.js',
    'fonts/inter-latin.woff2', 'fonts/Inter-OFL.txt',
    'icons/icon-192x192.png',
    'icons/weather/clear-day.svg', 'icons/weather/partly-cloudy-day.svg',
    'icons/weather/rain.svg', 'icons/weather/wind.svg',
):
    target = out / 'static' / asset
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(root / 'app/static' / asset, target)

# The app normally runs at /, GitHub Pages runs under /<repository>/.
script = out / 'static/js/index.js'
script.write_text(script.read_text().replace('/static/icons/weather/', 'static/icons/weather/'))

# Reuse the two plain HTML dialogs without rendering Flask or the base template.
template = (root / 'app/templates/index.html').read_text()
dialogs = template[template.index('<dialog id="guide"'):template.index('{% include "_saved_today.html"')]
if '{%' in dialogs or '{{' in dialogs or '<script' in dialogs:
    raise ValueError('Check the static demo dialogs after the template change.')
demo = out / 'demo.html'
demo.write_text(demo.read_text().replace('<!-- app-dialogs -->', dialogs))
