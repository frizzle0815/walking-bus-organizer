from unittest.mock import patch

from .bus_case import BusCase


class ScheduleTests(BusCase):
    def test_concurrent_schedule_edits_merge_or_reject_atomically(self):
        url = '/api/walking-bus-schedule'
        second = self.make_client()
        first_view = self.client.get(url).json
        other_view = second.get(url).json
        monday = dict(active=True, start='06:51', end='08:00')
        tuesday = dict(active=True, start='06:52', end='08:00')
        self.assertEqual(self.client.put(url, json=dict(first_view, previous=first_view,
                                                        monday=monday)).status_code, 200)
        self.assertEqual(second.put(url, json=dict(other_view, previous=other_view,
                                                   tuesday=tuesday)).status_code, 200)
        merged = dict(first_view, monday=monday, tuesday=tuesday)
        self.assertEqual(second.get(url).json, merged)
        self.redis.publish.reset_mock()
        conflict = second.put(url, json=dict(other_view, previous=other_view,
                                              monday=tuesday, friday=tuesday))
        self.assertEqual(conflict.status_code, 409)
        self.assertIn('Montag', conflict.json['error'])
        self.assertEqual(second.put(url, json=other_view).status_code, 409)
        self.assertEqual(self.client.get(url).json, merged)
        self.redis.publish.assert_not_called()

    def test_schedule_rejects_missing_reversed_or_equal_times(self):
        url = '/api/walking-bus-schedule'
        previous = self.client.get(url).json
        for start, end in [('07:40', '07:40'), ('07:41', '07:40'), ('', ''), ('07:40', None), ('7:aa', '08:00')]:
            data = {**previous, 'sunday': dict(active=True, start=start, end=end)}
            self.assertEqual(self.client.put(url, json=data).status_code, 400)
        self.assertEqual(self.client.get(url).json, previous)
        self.redis.publish.assert_not_called()

    def test_schedule_survives_redis_outage(self):
        from redis.exceptions import ConnectionError as RedisConnectionError
        from app import scheduler_worker as worker
        url = '/api/walking-bus-schedule'
        previous = self.client.get(url).json
        changed = {**previous, 'previous': previous, 'monday': dict(active=True, start='07:22', end='08:30')}
        self.redis.publish.side_effect = RedisConnectionError('offline')
        with self.assertLogs(self.app.logger, level='WARNING'):
            result = self.client.put(url, json=changed)
        self.assertEqual(result.status_code, 200)
        self.assertTrue(result.json['scheduler_pending'])
        self.assertEqual(self.client.get(url).json['monday'], changed['monday'])

        # A missed Redis message must not leave the old notification time in place.
        with patch.object(worker, 'scheduler') as jobs:
            jobs.add_job.return_value.next_run_time = self.now
            known = {}
            worker.sync_schedules(self.app, known)
            monday = next(call.kwargs for call in jobs.add_job.call_args_list
                          if call.kwargs['id'] == 'notify_bus_73_monday')
            self.assertEqual((monday['hour'], monday['minute']), (6, 27))
            jobs.reset_mock()
            worker.sync_schedules(self.app, known)
            jobs.add_job.assert_not_called()
