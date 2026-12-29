from datetime import datetime, timedelta
from unittest.mock import patch

from app import db
from app.models import (CalendarStatus, Companion, CompanionSchedule, DailyNote, SchoolHoliday,
                        WalkingBusOverride)

from .bus_case import BusCase
from .support import capture_sql


class CalendarTests(BusCase):
    def test_closed_days_cannot_be_recreated(self):
        past = (self.now.date() - timedelta(days=1)).isoformat()
        for path, data in [
            ('/api/daily-note', dict(note='Test')),
            ('/api/walking-bus-override', dict(reason='Test')),
            ('/api/companions/schedule', dict(companion_id=1, action='add')),
        ]:
            with self.subTest(path=path):
                self.assertEqual(self.client.post(path, json=dict(date=past, **data)).status_code, 409)

    @patch('requests.get')
    def test_participant_calendar(self, get):
        today = datetime(2026, 12, 30).date()
        start = today - timedelta(days=2)
        holiday = SchoolHoliday(start_date=start - timedelta(days=1), end_date=start + timedelta(days=1),
                                name='Ferien', last_update=start)
        override = WalkingBusOverride(walking_bus_id=73, date=start, is_active=True, reason='Extra')
        entry = CalendarStatus(walking_bus_id=73, participant_id=117, date=start + timedelta(days=27),
                               status=False, revision=19, is_manual_override=True)
        db.session.add_all([holiday, override, entry])
        db.session.commit()

        with patch('app.routes.participants.get_current_date', return_value=today), patch(
                'app.routes.participants.get_current_time', return_value=self.now.replace(hour=22)):
            with capture_sql(selects_only=False) as statements:
                days = self.client.get('/api/calendar-data/117').json
        queries = [sql.split()[0] for sql in statements]
        get.assert_not_called()
        self.assertLessEqual(queries.count('SELECT'), 6)
        self.assertEqual(set(queries), {'SELECT'})
        self.assertEqual(len(days), 28)
        self.assertEqual(days[0]['reason_type'], 'MANUAL_OVERRIDE')
        self.assertTrue(days[0]['is_schedule_day'])
        self.assertEqual(days[1]['reason']['short_reason'], 'Ferien')
        self.assertTrue(days[1]['is_past'])
        self.assertTrue(days[2]['is_today'])
        self.assertEqual(days[2]['reason_type'], 'TIME_PASSED')
        self.assertTrue(days[3]['status'])
        self.assertEqual(days[3]['version'], 0)
        self.assertEqual(days[-1]['date'], '2027-01-24')
        self.assertFalse(days[-1]['status'])
        self.assertEqual(days[-1]['version'], 19)
        self.assertEqual(self.client.get('/api/calendar-data/99999').status_code, 404)

    @patch('app.routes.calendar.get_current_date', return_value=datetime(2027, 12, 1).date())
    def test_calendar_year_and_overrides(self, clock):
        start = datetime(2027, 12, 1).date()
        holiday = SchoolHoliday(start_date=start - timedelta(days=1), end_date=start,
                                name='Ferien', last_update=start)
        note = DailyNote(walking_bus_id=73, date=start, note='Bitte "Licht" mitbringen')
        db.session.add_all([holiday, note])
        db.session.commit()


        url = '/api/calendar/months/2027/11/'
        with capture_sql() as queries:
            days = self.client.get(url + '12').json
        self.assertLessEqual(len(queries), 7)
        self.assertEqual(len(days), 366)
        self.assertEqual(days[0]['date'], '2027-12-01')
        self.assertEqual(days[90]['date'], '2028-02-29')
        self.assertEqual(days[-1]['date'], '2028-11-30')
        self.assertEqual(days[0]['note'], note.note)
        self.assertEqual(days[0]['reason'], 'Ferien')
        self.assertEqual(days[1]['reason'], '')
        self.assertEqual(self.client.get(url + '1').json, days[:31])

        for index, reason in [(0, 'Sonderfahrt'), (1, 'Sturm')]:
            day = days[index]
            for change in (reason, ''):
                response = self.client.post('/api/walking-bus-override',
                                            json=dict(date=day['date'], reason=change))
                self.assertEqual(response.status_code, 200)
                after = self.client.get(url + '1').json[index]
                self.assertEqual({**day, **response.json}, after)
                if change:
                    self.assertEqual(after['reason'], reason)
                    self.assertEqual(after['original_reason'], day['reason'])
                    self.assertNotEqual(after['is_active'], day['is_active'])
                else:
                    self.assertEqual(after, day)

    def test_invalid_calendar_range(self):
        for path in ('2027/12/1', '2027/0/0', '2027/0/13', '9999/11/1'):
            with self.subTest(path=path):
                self.assertEqual(self.client.get('/api/calendar/months/' + path).status_code, 400)

    @patch('app.routes.calendar.get_current_date', return_value=datetime(2027, 3, 1).date())
    def test_calendar_and_roster_share_status_notes_and_reject_stale_edits(self, clock):
        start = clock.return_value
        date = start.isoformat()
        roster_url = f'/api/companions/roster?weeks=1&start={date}'
        bus_url = '/api/walking-bus-override'
        note_url = '/api/daily-note'

        def compare():
            calendar = self.client.get('/api/calendar/months/2027/2/1').json[0]
            day = self.client.get(roster_url).json['days'][0]
            self.assertEqual(day['isActive'], calendar['is_active'])
            self.assertEqual(day['reasonType'], calendar['reason_type'])
            self.assertEqual((day['reasonInfo'] or {}).get('reason', ''), calendar['reason'])
            self.assertEqual(day['originalReason'], calendar['original_reason'])
            self.assertEqual(day['note'], calendar['note'])
            return day

        person = Companion(walking_bus_id=73, name='Ersatz', is_substitute=True)
        db.session.add(CompanionSchedule(walking_bus_id=73, companion=person, date=start,
                                         is_scheduled=True, is_manual_override=True))
        db.session.commit()
        original = compare()
        self.assertEqual(original['companions'][0]['name'], 'Ersatz')
        first = dict(date=date, note='Treffpunkt', previous=None)
        self.assertEqual(self.client.post(note_url, json=first).status_code, 200)
        self.assertEqual(self.client.post(note_url, json={**first, 'note': 'Veraltet'}).status_code, 409)
        previous = dict(is_active=True, reason='', reason_type='ACTIVE', original_reason=None)
        cancel = dict(date=date, reason='Sturm', previous=previous)
        result = self.client.post(bus_url, json=cancel)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(self.client.post(bus_url, json=cancel).status_code, 409)
        cancelled = compare()
        self.assertFalse(cancelled['isActive'])
        self.assertEqual(cancelled['reasonType'], 'MANUAL_OVERRIDE')
        self.assertEqual(cancelled['companions'], [])
        self.assertEqual(cancelled['note'], 'Treffpunkt')
        self.assertEqual(self.client.post(bus_url, json=dict(date=date, reason='', previous=result.json)).status_code, 200)
        self.assertEqual(self.client.post(note_url, json=dict(date=date, note='', previous='Treffpunkt')).status_code, 200)
        self.assertEqual(compare(), original)
