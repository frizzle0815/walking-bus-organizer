"""Bus-Kontext, gemeinsame Prüfungen und Veröffentlichung von Änderungen."""

import json
from datetime import time
from os import environ

from flask import current_app, session

from ..logging_utils import log_failure
from .. import redis_client
from ..models import WalkingBus, db


def get_platform(user_agent):
    if not user_agent:
        return 'Unknown'

    platforms = {
        'Windows': 'Windows',
        'Android': 'Android',
        'iPhone': 'iOS',
        'iPad': 'iOS',
        'Macintosh': 'macOS',
        'Linux': 'Linux'
    }

    for key, value in platforms.items():
        if key in user_agent:
            return value
    return 'Unknown'


def lock_roster(bus_id):
    """Serialize membership and order changes until commit_bus_change commits."""
    return WalkingBus.query.filter_by(id=bus_id).populate_existing().with_for_update().first_or_404()


def parse_clock(value):
    """Uhrzeit aus dem minutengenauen HTML-Zeitfeld."""
    if not isinstance(value, str) or len(value) != 5 or value[2] != ':':
        return None
    try:
        return time.fromisoformat(value)
    except ValueError:
        return None


def valid_ids(ids):
    return isinstance(ids, list) and all(type(value) is int for value in ids) and len(ids) == len(set(ids))


def publish_change(bus_id, data):
    try:
        redis_client.publish(f'walking_bus_{bus_id}_updates', json.dumps(data))
    except Exception as exc:
        # Heartbeats also carry the DB revision so clients can recover.
        log_failure(current_app.logger, "Live update failed after commit", exc)


def commit_bus_change(bus_id):
    """Changes to the roster, schedule or notes require a fresh snapshot."""
    revision = db.session.execute(
        db.update(WalkingBus).where(WalkingBus.id == bus_id)
        .values(revision=WalkingBus.revision + 1).returning(WalkingBus.revision)
    ).scalar_one()
    db.session.commit()
    publish_change(bus_id, dict(type='refresh', revision=revision))


def get_current_walking_bus_id():
    current_app.logger.debug("Getting current walking bus ID")

    # For single bus mode
    if not environ.get('WALKING_BUSES'):
        current_app.logger.debug("Single bus mode detected")
        default_bus = WalkingBus.query.filter_by(name='Default Bus').first()
        if default_bus:
            current_app.logger.debug(f"Using default bus with ID: {default_bus.id}")
            return default_bus.id
        current_app.logger.error("No default bus found")
        return None

    # For multi bus mode
    bus_id = session.get("walking_bus_id")
    current_app.logger.debug(f"Multi bus mode - Found bus ID in session: {bus_id}")
    return bus_id
