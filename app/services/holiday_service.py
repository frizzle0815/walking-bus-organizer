import os
from datetime import date, timedelta

import requests

from .. import get_current_date
from ..models import SchoolHoliday, WalkingBus, db
from .cleanup_service import calendar_retention_start


class HolidayService:
    def __init__(self):
        self.base_url = "https://openholidaysapi.org"
        self.country = os.getenv('HOLIDAY_COUNTRY') or 'DE'
        self.subdivision = os.getenv('HOLIDAY_SUBDIVISION') or 'NW'

    def _fetch(self, endpoint, params, fallback):
        response = requests.get(f'{self.base_url}/{endpoint}', params=params, timeout=(3, 5))
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, list) or not data:
            raise ValueError(f'Keine gültigen Daten für {endpoint}')
        holidays = []
        for item in data:
            start = date.fromisoformat(item['startDate'])
            end = date.fromisoformat(item['endDate'])
            if end < start:
                raise ValueError(f'Ungültiger Zeitraum für {endpoint}')
            name = next((n['text'] for n in item['name'] if n['language'] == 'DE'), fallback)
            holidays.append((start, end, name))
        return holidays

    @staticmethod
    def coverage_end(month):
        # Zwölf Monate beim Öffnen, zwölf weitere zum Nachladen.
        return month.replace(year=month.year + 2, day=1) - timedelta(days=1)

    @staticmethod
    def read_period(start, end):
        """Zeitraum einschließlich beider Grenzen. Auch ferienfreie Monate haben einen Datenstand."""
        latest = db.session.query(db.func.max(SchoolHoliday.last_update).label('month')).subquery()
        rows = db.session.query(latest.c.month, SchoolHoliday).select_from(latest).outerjoin(
            SchoolHoliday, db.and_(SchoolHoliday.start_date <= end, SchoolHoliday.end_date >= start)
        ).all()
        return [holiday for _, holiday in rows if holiday], rows[0][0]

    @classmethod
    def warning(cls, cached, end, today):
        if not cached or end > cls.coverage_end(cached):
            return 'Ferien und Feiertage sind für diesen Zeitraum nicht vollständig verfügbar.'
        if cached < today.replace(day=1):
            return 'Ferien und Feiertage wurden diesen Monat noch nicht aktualisiert.'
        return None

    def update_holiday_cache(self):
        """Refresh both feeds together in the scheduler, at most once per successful month."""
        today = get_current_date()
        month = today.replace(day=1)
        latest = db.session.query(db.func.max(SchoolHoliday.last_update)).scalar()
        if latest == month:
            return False

        # Release the database connection while waiting for the external service.
        db.session.remove()
        start = (month - timedelta(days=1)).replace(day=1)
        end = self.coverage_end(month)
        params = dict(countryIsoCode=self.country, subdivisionCode=f'{self.country}-{self.subdivision}',
                      validFrom=start.isoformat(), validTo=end.isoformat(), languageIsoCode='DE')
        holidays = self._fetch('SchoolHolidays', params, 'Unbekannte Ferien')
        public = self._fetch('PublicHolidays', params, 'Unbekannter Feiertag')
        for first, last, name in public:
            if not any(a <= last and b >= first for a, b, _ in holidays):
                holidays.append((first, last, name))

        if not any(b >= month for _, b, _ in holidays):
            raise ValueError('Keine aktuellen Ferien oder Feiertage erhalten')
        cutoff = calendar_retention_start(today)
        holidays = [(a, b, name) for a, b, name in holidays if b >= cutoff]

        # Keep the old data until both feeds are complete. A revision change
        # makes connected clients reload on their next heartbeat, even without Redis.
        try:
            SchoolHoliday.query.delete(synchronize_session=False)
            db.session.add_all(SchoolHoliday(start_date=a, end_date=b, name=name, last_update=month)
                               for a, b, name in holidays)
            db.session.execute(db.update(WalkingBus).values(revision=WalkingBus.revision + 1))
            db.session.commit()
            return True
        except Exception:
            db.session.rollback()
            raise
