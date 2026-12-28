"""Ein gemeinsamer Blueprint erhält alle bisherigen main.*-Endpunktnamen."""

from flask import Blueprint

bp = Blueprint("main", __name__)

# Die Dekoratoren registrieren die Routen beim Import am gemeinsamen Blueprint.
from . import (  # noqa: E402, F401
    app_cache, auth, calendar, companions, live, notifications, participants, pwa, schedule, stations, weather,
)
