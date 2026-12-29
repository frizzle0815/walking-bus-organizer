"""Protokolle ohne URL-Parameter, Formulardaten oder SQL-Fehlertexte."""

from pathlib import Path
from traceback import walk_tb

from flask import Flask, request


def log_failure(logger, message, error):
    # Auch verkettete DB- und HTTP-Fehler können Zugangsdaten enthalten.
    frames = ' -> '.join(
        f'{Path(frame.f_code.co_filename).name}:{line} ({frame.f_code.co_name})'
        for frame, line in walk_tb(error.__traceback__)
    )
    logger.error('%s [%s] %s', message, type(error).__name__, frames)


class WalkingBusFlask(Flask):
    def __init__(self, import_name):
        super().__init__(import_name)
        self.before_request(self._set_log_route)
        self.config['SQLALCHEMY_ENGINE_OPTIONS'] = {'hide_parameters': True}

    @staticmethod
    def _set_log_route():
        # Gunicorn liest nur die feste Flask-Regel, auch bei unbekannten URLs.
        request.environ['wb.route'] = request.url_rule.rule if request.url_rule else '-'

    def log_exception(self, exc_info):
        # Flask würde hier standardmäßig request.path samt Login-Code ausgeben.
        route = request.environ.get('wb.route', '-')
        log_failure(self.logger, f'{request.method} {route}', exc_info[1])
