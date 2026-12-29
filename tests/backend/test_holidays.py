from datetime import datetime, timedelta
from unittest.mock import Mock, patch

from requests import HTTPError

from app import db
from app.models import SchoolHoliday, WalkingBus

from .bus_case import BusCase


class HolidayTests(BusCase):
    def test_holiday_warnings_in_all_plans(self):
        today = self.now.date()
        month = today.replace(day=1)
        SchoolHoliday.query.delete()
        calendar = f'/api/calendar/months/{month.year}/{month.month - 1}/12'
        def warnings():
            return [
                self.client.get('/api/live-state').json['days'][self.date]['holidayWarning'],
                self.client.get('/api/calendar-data/117').json[0]['holidayWarning'],
                self.client.get('/api/companions/roster').json['days'][0]['holidayWarning'],
                self.client.get(calendar).json[0]['holidayWarning'],
            ]
        for message in warnings():
            self.assertIn('nicht vollständig', message)
        # Ein erfolgreicher Abruf gilt auch für Wochen ganz ohne Feiertage.
        later = today + timedelta(days=100)
        holiday = SchoolHoliday(start_date=later, end_date=later, name='Test',
                                last_update=(month - timedelta(days=1)).replace(day=1))
        db.session.add(holiday)
        for message in warnings():
            self.assertIn('noch nicht aktualisiert', message)
        holiday.last_update = month
        self.assertEqual(warnings(), [None] * 4)
        boundary = self.client.get(f'/api/calendar/months/{month.year + 1}/{month.month - 1}/12')
        self.assertNotIn('X-Holiday-Coverage', boundary.headers)
        partial = self.client.get(f'/api/calendar/months/{month.year + 1}/{month.month % 12}/12'
                                  if month.month < 12 else f'/api/calendar/months/{month.year + 2}/0/12')
        self.assertEqual(partial.headers['X-Holiday-Coverage'], 'unknown')
        self.assertEqual(sum(bool(day.get('holidayWarning')) for day in partial.json), 1)

    @patch('app.services.holiday_service.get_current_date')
    @patch('app.services.holiday_service.requests.get')
    def test_holiday_job(self, get, clock):
        from app.scheduler_worker import refresh_holidays
        clock.return_value = datetime(2027, 1, 2).date()

        def feed(start, end, name):
            response = Mock()
            response.json.return_value = [dict(startDate=start, endDate=end,
                                               name=[dict(language='DE', text=name)])]
            return response

        school = feed('2026-12-30', '2027-01-05', 'Ferien')
        public = feed('2027-01-01', '2027-01-01', 'Neujahr')
        public.json.return_value.extend(feed('2026-12-28', '2026-12-28', 'Wochenstart').json())
        public.json.return_value.extend(feed('2026-12-01', '2026-12-01', 'Vergangen').json())
        public.json.return_value.extend(feed('2027-05-01', '2027-05-01', 'Mai').json())
        public.json.return_value.extend(feed('2027-01-06', '2027-01-06', 'Feiertag').json())
        public.json.return_value.extend(feed('2028-02-29', '2028-02-29', 'Schalttag').json())
        get.side_effect = [school, public]
        before = db.session.get(WalkingBus, 73).revision

        refresh_holidays(self.app)
        refresh_holidays(self.app)
        self.assertEqual(get.call_count, 2)
        params = get.call_args.kwargs['params']
        self.assertEqual(params['validFrom'], '2026-12-01')
        self.assertEqual(params['validTo'], '2028-12-31')
        self.assertEqual({h.name for h in SchoolHoliday.query.all()},
                         {'Wochenstart', 'Ferien', 'Feiertag', 'Mai', 'Schalttag'})
        february = self.client.get('/api/calendar/months/2028/1/1')
        self.assertEqual(len(february.json), 29)
        self.assertEqual(february.json[-1]['reason'], 'Schalttag')
        self.assertNotIn('X-Holiday-Coverage', february.headers)
        later = self.client.get('/api/calendar/months/2029/0/1')
        self.assertEqual(later.headers['X-Holiday-Coverage'], 'unknown')
        self.assertEqual(get.call_count, 2)
        self.assertEqual(db.session.get(WalkingBus, 73).revision, before + 1)

        clock.return_value = datetime(2027, 2, 1).date()
        get.side_effect = [school, HTTPError('offline'), school, public]
        with self.assertLogs('scheduler', level='ERROR'):
            refresh_holidays(self.app)
        self.assertEqual({h.last_update.month for h in SchoolHoliday.query.all()}, {1})
        refresh_holidays(self.app)
        self.assertEqual({h.last_update.month for h in SchoolHoliday.query.all()}, {2})
        self.assertEqual({h.name for h in SchoolHoliday.query.all()}, {'Mai', 'Schalttag'})
