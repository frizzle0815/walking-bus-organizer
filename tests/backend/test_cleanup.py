from datetime import datetime, timedelta
from unittest.mock import patch

from app import db
from app.models import (CalendarStatus, Companion, CompanionCustomSchedule, CompanionSchedule, DailyNote,
                        SchoolHoliday, WalkingBusOverride, Weather, WeatherCalculation)

from .bus_case import BusCase


class CleanupTests(BusCase):
    @patch('app.services.cleanup_service.get_current_date', return_value=datetime(2027, 1, 15).date())
    def test_cleanup_keeps_today_future_and_ongoing_periods(self, clock):
        from app.services.cleanup_service import cleanup_past_days, weather_day_start
        today = clock.return_value
        first = today.replace(day=1)
        previous = first - timedelta(days=1)
        yesterday, tomorrow = today - timedelta(days=1), today + timedelta(days=1)
        midnight = weather_day_start(today)
        for day in [yesterday, today, tomorrow]:
            db.session.add_all([
                CalendarStatus(walking_bus_id=73, date=day, participant_id=100, status=True,
                               attendance=True, is_manual_override=True),
                DailyNote(walking_bus_id=73, date=day, note='Test'),
                WalkingBusOverride(walking_bus_id=73, date=day, is_active=False, reason='Test'),
                WeatherCalculation(walking_bus_id=73, date=day),
                SchoolHoliday(start_date=yesterday, end_date=day, name='Test', last_update=today),
            ])
        for day in (previous, first):
            db.session.add_all([
                DailyNote(walking_bus_id=73, date=day, note='Monatswechsel'),
                WalkingBusOverride(walking_bus_id=73, date=day, is_active=True, reason='Extra'),
                SchoolHoliday(start_date=previous, end_date=day, name='Test', last_update=first),
            ])
        for offset in (-1, 0, 1):
            db.session.add(Weather(timestamp=midnight + timedelta(seconds=offset), forecast_type='hourly'))
        db.session.flush()

        counts = cleanup_past_days()
        self.assertEqual(len(counts), 6)
        self.assertTrue(all(n >= 1 for n in counts.values()), counts)
        self.assertFalse(any(cleanup_past_days().values()))
        days = self.client.get('/api/calendar/months/2027/0/1').json
        for model in (CalendarStatus, WeatherCalculation):
            dates = {row.date for row in model.query.filter_by(walking_bus_id=73)}
            self.assertEqual(dates, {today, tomorrow}, model.__name__)
        self.assertTrue(CalendarStatus.query.filter_by(participant_id=100, date=today).one().attendance)
        kept = {first, yesterday, today, tomorrow}
        for model in (DailyNote, WalkingBusOverride):
            self.assertEqual({row.date for row in model.query.filter_by(walking_bus_id=73)}, kept)
        self.assertEqual({row.end_date for row in SchoolHoliday.query.filter_by(name='Test')}, kept)
        self.assertEqual(days[0]['reason'], 'Extra')
        self.assertEqual(days[0]['note'], 'Monatswechsel')
        self.assertEqual(days[13]['reason'], 'Test')
        self.assertFalse(days[13]['is_active'])
        self.assertEqual({row.timestamp for row in Weather.query.filter_by(forecast_type='hourly')},
                         {midnight, midnight + timedelta(seconds=1)})
        clock.return_value = datetime(2027, 2, 1).date()
        cleanup_past_days()
        for model in (DailyNote, WalkingBusOverride):
            self.assertFalse(model.query.filter_by(walking_bus_id=73).count())
        self.assertFalse(SchoolHoliday.query.filter_by(name='Test').count())

    def test_roster_cleanup_across_new_year(self):
        from app.services.cleanup_service import cleanup_companion_schedules, cleanup_past_days
        monday = datetime(2026, 12, 28).date()
        previous = monday - timedelta(days=1)
        tuesday, wednesday, thursday, sunday, following = [
            monday + timedelta(days=n) for n in (1, 2, 3, 6, 7)]
        person = Companion(id=772, walking_bus_id=73, name='Test', is_substitute=True)
        regular = Companion(walking_bus_id=73, name='Regulär', monday=True)
        db.session.add_all([
            person, regular,
            CompanionSchedule(walking_bus_id=73, companion=regular, date=monday,
                              is_scheduled=False, is_manual_override=True),
            DailyNote(walking_bus_id=73, date=previous, note='Vorwoche'),
            DailyNote(walking_bus_id=73, date=monday, note='Warnweste'),
            DailyNote(walking_bus_id=73, date=sunday, note='Januar'),
            WalkingBusOverride(walking_bus_id=73, date=wednesday, is_active=False, reason='Sturm'),
            SchoolHoliday(start_date=thursday, end_date=thursday, name='Ferien', last_update=sunday),
        ])
        for day in (previous, monday, sunday, following):
            db.session.add(CompanionSchedule(walking_bus_id=73, companion=person, date=day,
                                             is_scheduled=True, is_manual_override=True))
        for end in (previous, tuesday, None):
            db.session.add(CompanionCustomSchedule(walking_bus_id=73, companion=person,
                           pattern_type='weekly', weekday=1 if end else 4,
                           start_date=previous - timedelta(days=7), end_date=end))
        db.session.flush()
        assignments = CompanionSchedule.query.filter_by(companion_id=772)
        plans = CompanionCustomSchedule.query.filter_by(companion_id=772)
        with patch('app.services.cleanup_service.get_current_date', return_value=sunday) as clock, \
                patch('app.routes.companions.get_current_date', return_value=sunday):
            cleanup_past_days()
            self.assertEqual(assignments.count(), 4)
            cleanup_companion_schedules()
            self.assertEqual({a.date for a in assignments}, {monday, sunday, following})
            self.assertEqual({p.end_date for p in plans}, {tuesday, None})
            self.assertFalse(any(cleanup_companion_schedules().values()))
            roster = self.client.get('/api/companions/roster').json
            days = roster['days']
            self.assertEqual(days[0]['date'], monday.isoformat())
            self.assertEqual(days[0]['note'], 'Warnweste')
            self.assertEqual(days[6]['note'], 'Januar')
            self.assertFalse(DailyNote.query.filter_by(walking_bus_id=73, date=previous).count())
            self.assertEqual([c['name'] for c in days[0]['companions']], ['Test'])
            self.assertTrue(days[0]['companions'][0]['is_manual'])
            self.assertEqual(days[1]['companions'][0]['name'], 'Test')
            self.assertEqual(days[2]['reasonInfo']['reason'], 'Sturm')
            self.assertEqual(days[3]['reasonType'], 'HOLIDAY')
            self.assertEqual(days[8]['companions'], [])
            card = next(c for c in roster['companions'] if c['id'] == 772)
            self.assertEqual([p['weekday'] for p in card['customSchedules']], [4])
            self.assertEqual([p['weekday'] for p in self.client.get(
                '/api/companions/772/custom-schedules').json], [4])

            clock.return_value = following
            cleanup_companion_schedules()
            cleanup_past_days()
            self.assertEqual([a.date for a in assignments], [following])
            self.assertEqual([p.end_date for p in plans], [None])
            self.assertFalse(DailyNote.query.filter_by(walking_bus_id=73, date=monday).count())
            self.assertEqual(DailyNote.query.filter_by(walking_bus_id=73, date=sunday).one().note, 'Januar')
            self.assertFalse(WalkingBusOverride.query.filter_by(date=wednesday).count())
            self.assertFalse(SchoolHoliday.query.filter_by(end_date=thursday).count())

    def test_retained_plan_does_not_block_explicit_companion_deletion(self):
        person = Companion(walking_bus_id=73, name='Test')
        db.session.add(CompanionCustomSchedule(
            walking_bus_id=73, companion=person, pattern_type='weekly', weekday=0,
            start_date=self.now.date() - timedelta(days=14), end_date=self.now.date() - timedelta(days=1)))
        db.session.flush()
        person_id = person.id
        self.assertEqual(self.client.delete(f'/api/companions/{person_id}').status_code, 200)
        self.assertFalse(CompanionCustomSchedule.query.filter_by(companion_id=person_id).count())

    def test_weather_cleanup_uses_local_midnight_on_dst_changes(self):
        from zoneinfo import ZoneInfo
        from app.services.cleanup_service import weather_day_start
        with patch('app.services.cleanup_service.TIMEZONE', ZoneInfo('Europe/Berlin')):
            self.assertEqual(weather_day_start(datetime(2027, 3, 28).date()), datetime(2027, 3, 27, 23))
            self.assertEqual(weather_day_start(datetime(2027, 10, 31).date()), datetime(2027, 10, 30, 22))
