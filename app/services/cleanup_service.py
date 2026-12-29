"""Aufbewahrung der Tagesdaten aller Walking Busse."""

from datetime import datetime, time, timedelta, timezone

from .. import TIMEZONE, db, get_current_date
from ..models import (
    CalendarStatus, CompanionCustomSchedule, CompanionSchedule, DailyNote,
    SchoolHoliday, WalkingBusOverride, Weather, WeatherCalculation,
)


def weather_day_start(today):
    # Die Rohdaten enthalten UTC-Zeitstempel ohne Zeitzoneninformation.
    midnight = datetime.combine(today, time.min, tzinfo=TIMEZONE)
    return midnight.astimezone(timezone.utc).replace(tzinfo=None)


def week_start(today):
    return today - timedelta(days=today.weekday())


def calendar_retention_start(today):
    # Der Dienstplan kann in den Vormonat hineinreichen.
    return min(today.replace(day=1), week_start(today))


def cleanup_companion_schedules():
    monday = week_start(get_current_date())
    return _delete_before_cutoffs((
        (CompanionSchedule, CompanionSchedule.date < monday),
        (CompanionCustomSchedule, CompanionCustomSchedule.end_date < monday),
    ))


def cleanup_past_days():
    """Notizen, Absagen und Feiertage werden sowohl im Kalender als auch im Dienstplan benötigt."""
    today = get_current_date()
    calendar_start = calendar_retention_start(today)
    return _delete_before_cutoffs((
        (CalendarStatus, CalendarStatus.date < today),
        (WalkingBusOverride, WalkingBusOverride.date < calendar_start),
        (DailyNote, DailyNote.date < calendar_start),
        (SchoolHoliday, SchoolHoliday.end_date < calendar_start),
        (Weather, Weather.timestamp < weather_day_start(today)),
        (WeatherCalculation, WeatherCalculation.date < today),
    ))


def _delete_before_cutoffs(cutoffs):
    counts = {
        model.__tablename__: model.query.filter(condition).delete(synchronize_session=False)
        for model, condition in cutoffs
    }
    db.session.commit()
    return counts
