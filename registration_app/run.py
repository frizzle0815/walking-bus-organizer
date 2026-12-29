"""Startet die Registrierung mit dem vorhandenen Portainer-Startbefehl."""

import os
from pathlib import Path
import sys


if __name__ == '__main__':
    root = Path(__file__).resolve().parents[1]
    port = int(os.environ.get('PORT', '8001'))
    # Gunicorn übernimmt den Prozess und erhält die Stoppsignale von Docker.
    os.chdir(root)
    os.execv(sys.executable, [
        sys.executable, '-m', 'gunicorn', '--config', 'gunicorn.conf.py',
        '--workers', '1', '--bind', f'0.0.0.0:{port}', 'registration_app:create_app()',
    ])
