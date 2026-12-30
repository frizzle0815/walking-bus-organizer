"""Niederschlag für die Fahrt. Zeitstempel der Rohdaten sind UTC ohne tzinfo."""

from collections import Counter
from datetime import datetime, timedelta, timezone
from math import fsum

from .. import TIMEZONE, WEEKDAY_MAPPING
from .cleanup_service import weather_day_start


def local_time(utc):
    return utc.replace(tzinfo=timezone.utc).astimezone(TIMEZONE)


def precipitation_kind(total, snow, icon):
    # Alte Datensätze enthalten lediglich die Summe und ein Wettersymbol.
    if snow is None or not total:
        if 'sleet' in (icon or ''):
            return 'mixed'
        if 'snow' in (icon or ''):
            return 'snow'
    if snow and total:
        return 'mixed' if snow < total else 'snow'
    return 'rain'


def _snow_fraction(record):
    if not record:
        return 0
    if record.total_precipitation and record.snow is not None:
        return record.snow / record.total_precipitation
    return float('snow' in (record.weather_icon or ''))


def _icon(icon, total, snow, probability):
    # Ein Schauer außerhalb der Fahrt soll kein Regensymbol erzeugen.
    if 'thunderstorms' in icon:
        if not total and not probability:
            return 'thunderstorms'
        return icon
    if not total and not probability and any(part in icon for part in ('rain', 'drizzle', 'snow', 'sleet')):
        return 'overcast-night' if 'night' in icon else 'overcast-day'
    if total:
        kind = precipitation_kind(total, snow, icon)
        if kind == 'mixed':
            return 'sleet'
        if kind not in icon and not (kind == 'rain' and 'drizzle' in icon):
            return kind
    return icon


class Forecast:
    """Ein gemeinsamer Index pro Aktualisierung für alle Busse und Tage."""

    def __init__(self, records):
        self.minutes, self.quarters, self.hours, self.days = {}, {}, {}, {}
        for record in records:
            if record.forecast_type == 'minutely' and record.precipitation is not None:
                self.minutes[record.timestamp] = record
            elif record.forecast_type == '15min' and record.total_precipitation is not None:
                self.quarters[record.timestamp] = record
            elif record.forecast_type == 'hourly' and record.total_precipitation is not None:
                self.hours[record.timestamp] = record
            elif record.forecast_type == 'daily' and record.total_precipitation is not None:
                # Der Prognosezeitpunkt kann sich beim API-Wechsel verschieben.
                # Für denselben lokalen Tag zählt der neueste erfolgreiche Abruf.
                day = local_time(record.timestamp).date()
                previous = self.days.get(day)
                if previous is None or (record.created_at or datetime.min) > (previous.created_at or datetime.min):
                    self.days[day] = record

    def calculate(self, date, schedule, now):
        weekday = WEEKDAY_MAPPING[date.weekday()]
        # Auch manuell aktivierte Wochentage verwenden die hinterlegten Zeiten.
        start = getattr(schedule, f'{weekday}_start', None)
        end = getattr(schedule, f'{weekday}_end', None)
        if not start or not end or start >= end:
            return None

        def utc(clock):
            return datetime.combine(date, clock, tzinfo=TIMEZONE).astimezone(timezone.utc).replace(tzinfo=None)

        first, stop = utc(start), utc(end)
        if first >= stop:
            return None
        daily = self.days.get(date)
        day_minutes = (weather_day_start(date + timedelta(days=1)) - weather_day_start(date)).total_seconds() / 60
        used = Counter()
        amounts, snow_amounts, probabilities = [], [], []
        icons = Counter()
        temperatures, winds = [], []
        # Halb offenes Intervall [Start, Ende). Jede Minute wird genau einmal
        # abgedeckt, auch bei Lücken, Stundenwechsel und Zeitumstellung.
        cursor = first
        while cursor < stop:
            minute = self.minutes.get(cursor)
            # Bis zum Ablauf vorhandener 3.0-Daten bleiben Stundenwerte als Ersatz verfügbar.
            interval = (self.quarters.get(cursor.replace(minute=cursor.minute // 15 * 15))
                        or self.hours.get(cursor.replace(minute=0)))
            context = interval or daily
            if minute:
                record = minute
                amount = minute.precipitation / 60
            elif interval:
                record = interval
                amount = interval.total_precipitation / 60
            elif daily:
                record = daily
                amount = daily.total_precipitation / day_minutes
            else:
                # Eine Datenlücke ist kein Beleg für trockenes Wetter.
                return None
            used[record] += 1
            amounts.append(amount)
            # Minutenwerte enthalten nur die Summe. Schneeanteil aus dem passenden Intervall.
            snow_amounts.append(amount * _snow_fraction(context))
            if context:
                for values, field in ((temperatures, 'temperature_c'), (winds, 'wind_kmh')):
                    value = getattr(context, field)
                    if value is None and daily is not None:
                        value = getattr(daily, field)
                    if value is not None:
                        values.append(value)
                icons[context.weather_icon or 'overcast-day'] += 1
                if context.pop is not None and (not minute or amount > 0 or date != now.date()):
                    probabilities.append(context.pop)
            cursor += timedelta(minutes=1)

        total, snow = fsum(amounts), fsum(snow_amounts)
        sources = {row.forecast_type for row in used}
        coverage = next(iter(sources)) if len(sources) == 1 else 'combined'
        if coverage == 'combined' and 'daily' in sources:
            coverage = 'combined-daily'
        # Höchstes Risiko der betroffenen Zeiträume. Die API liefert keine
        # gemeinsame Wahrscheinlichkeit für Teilintervalle.
        pop = max(probabilities, default=None)
        if date == now.date() and (now.time() >= start or coverage == 'minutely'):
            pop = float(total > 0)
        icon = icons.most_common(1)[0][0] if icons else 'overcast-day'
        result = dict(icon=_icon(icon, total, snow, pop), precipitation=total, snow=snow,
                      temperature_c=round(fsum(temperatures) / len(temperatures), 1) if temperatures else None,
                      wind_kmh=round(max(winds), 1) if winds else None,
                      pop=pop, created_at=now.isoformat())
        # Der Datenstand ändert sich bei einer reinen Fahrplanänderung nicht.
        updated = max((row.created_at for row in used if row.created_at), default=None)
        details = dict(coverage_type=coverage, records=[])
        for record, count in used.items():
            kind = record.forecast_type
            value = record.precipitation if kind == 'minutely' else record.total_precipitation
            details['records'].append(dict(
                type=kind, timestamp=local_time(record.timestamp).strftime('%H:%M'),
                value=value, minutes=count, pop=record.pop,
                contribution=value * count / (day_minutes if kind == 'daily' else 60)))
        return dict(available=True, date=date.isoformat(), updated=updated, startTime=start.strftime('%H:%M'),
                    endTime=end.strftime('%H:%M'), calculation_details=details, result=result)
