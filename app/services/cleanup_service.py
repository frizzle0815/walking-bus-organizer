"""Aufbewahrung der Tagesdaten aller Walking Busse."""

from datetime import datetime, time, timezone

from .. import TIMEZONE, db, get_current_date
from ..models import (
    CalendarStatus, CompanionCustomSchedule, CompanionSchedule, DailyNote,
    SchoolHoliday, WalkingBusOverride, Weather, WeatherCalculation,
)


def weather_day_start(today):
    # Die Rohdaten enthalten UTC-Zeitstempel ohne Zeitzoneninformation.
    midnight = datetime.combine(today, time.min, tzinfo=TIMEZONE)
    return midnight.astimezone(timezone.utc).replace(tzinfo=None)


def cleanup_past_days():
    """Der große Kalender zeigt ganze Monate, die Tagesansicht beginnt heute."""
    today = get_current_date()
    month_start = today.replace(day=1)
    cutoffs = (
        (CalendarStatus, CalendarStatus.date < today),
        (WalkingBusOverride, WalkingBusOverride.date < month_start),
        (DailyNote, DailyNote.date < month_start),
        (CompanionSchedule, CompanionSchedule.date < today),
        (CompanionCustomSchedule, CompanionCustomSchedule.end_date < today),
        (SchoolHoliday, SchoolHoliday.end_date < month_start),
        (Weather, Weather.timestamp < weather_day_start(today)),
        (WeatherCalculation, WeatherCalculation.date < today),
    )
    counts = {
        model.__tablename__: model.query.filter(condition).delete(synchronize_session=False)
        for model, condition in cutoffs
    }
    db.session.commit()
    return counts
