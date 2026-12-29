"""Grunddaten für die angemeldete Busansicht und die Verwaltung der Linie."""

from datetime import datetime
from unittest.mock import MagicMock, patch

from app import TIMEZONE, WEEKDAY_MAPPING, auth, db
from app.models import Participant, Station, WalkingBus, WalkingBusSchedule

from .support import DatabaseCase


class BusCase(DatabaseCase):
    environment = {
        'WALKING_BUSES': '73:Test:pw',
        'OPENWEATHER_API_KEY': 'test',
        'WEATHER_LAT': '51',
        'WEATHER_LON': '7',
        'WEATHER_UPDATE_INTERVAL_MINUTES': '1',
    }

    def setUp(self):
        super().setUp()
        bus = WalkingBus(id=73, name='Test', password='pw')
        station = Station(id=73, walking_bus=bus, name='Start')
        schedule = WalkingBusSchedule(walking_bus=bus, **dict.fromkeys(WEEKDAY_MAPPING.values(), True))
        db.session.add_all([bus, station, schedule])
        db.session.add_all([Participant(id=i, walking_bus=bus, station=station, name=str(i))
                            for i in range(100, 130)])
        db.session.commit()

        self.token = auth.create_auth_token(73, auth.get_consistent_hash('pw'))['token']
        self.client.set_cookie('auth_token', self.token)
        self.now = datetime.now(TIMEZONE).replace(hour=7, minute=25, second=0, microsecond=0)
        self.date = self.now.date().isoformat()
        for module in ('live', 'participants', 'companions', 'weather', 'pwa', 'notifications'):
            clock = patch(f'app.routes.{module}.get_current_time', return_value=self.now)
            clock.start()
            self.addCleanup(clock.stop)
        self.redis = MagicMock()
        for module in ('common', 'live', 'schedule', 'notifications'):
            redis = patch(f'app.routes.{module}.redis_client', self.redis)
            redis.start()
            self.addCleanup(redis.stop)

    def make_client(self):
        client = self.app.test_client()
        client.set_cookie('auth_token', self.token)
        return client
