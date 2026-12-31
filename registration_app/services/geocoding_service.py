"""Adresssuche – nur beim bewussten Absenden, keine Formular-Autovervollständigung."""
import logging
import math
import os
import threading
import time

import requests

from app.logging_utils import log_failure


class GeocodingUnavailable(RuntimeError):
    """Vorübergehender Ausfall, nicht mit einer ungültigen Adresse verwechseln."""


# Ein externer Dienst soll nicht mit parallelen Adressabfragen überlastet werden.
_lock = threading.Lock()
_last_request = 0.0


class GeocodingService:
    def __init__(self):
        self.base_url = os.getenv('REGISTRATION_GEOCODER_URL', 'https://nominatim.openstreetmap.org').rstrip('/')
        self.logger = logging.getLogger(__name__)
        try:
            self.school_lat, self.school_lon = map(float, os.getenv('SCHOOL_COORDINATES', '52.5200,13.4050').split(','))
            self.max_radius_km = float(os.getenv('SCHOOL_RADIUS', '30'))
            if not (-90 <= self.school_lat <= 90 and -180 <= self.school_lon <= 180
                    and math.isfinite(self.max_radius_km) and self.max_radius_km > 0):
                raise ValueError()
        except ValueError:
            self.logger.error('Ungültige Schulkoordinaten oder ungültiger Radius')
            raise GeocodingUnavailable() from None

    def geocode_address(self, address):
        global _last_request
        # Eine Abfrage pro Sekunde, auch bei mehreren Eltern gleichzeitig.
        try:
            with _lock:
                delay = 1 - (time.monotonic() - _last_request)
                if delay > 0:
                    time.sleep(delay)
                _last_request = time.monotonic()
                response = requests.get(f'{self.base_url}/search',
                                        params={'q': address, 'format': 'json', 'limit': 1, 'countrycodes': 'DE'},
                                        headers={'User-Agent': 'WalkingBusOrganizer/2.0 (registration-app)'},
                                        timeout=(4, 8))
            if response.status_code != 200:
                self.logger.warning('Adressdienst antwortet mit HTTP %s', response.status_code)
                raise GeocodingUnavailable()
            results = response.json()
            if not isinstance(results, list):
                raise ValueError()
            if not results:
                return None, None, 'Adresse nicht gefunden. Bitte Straße, Hausnummer, PLZ und Ort prüfen.'
            lat, lon = float(results[0]['lat']), float(results[0]['lon'])
            if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                raise ValueError()
            distance = self.calculate_distance(lat, lon, self.school_lat, self.school_lon)
            if distance > self.max_radius_km:
                return None, None, f'Die Adresse liegt außerhalb des Einzugsgebiets ({self.max_radius_km:g} km um die Schule).'
            return lat, lon, None
        except (requests.RequestException, ValueError, KeyError, TypeError) as error:
            log_failure(self.logger, 'Adressdienst nicht verfügbar', error)
            raise GeocodingUnavailable() from None

    @staticmethod
    def calculate_distance(lat1, lon1, lat2, lon2):
        a = (math.sin(math.radians(lat2 - lat1) / 2) ** 2
             + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2))
             * math.sin(math.radians(lon2 - lon1) / 2) ** 2)
        return 6371 * 2 * math.asin(math.sqrt(min(1, max(0, a))))
