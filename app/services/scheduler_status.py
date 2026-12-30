"""Kompakter Status des separaten Scheduler-Prozesses für die Verwaltung."""

import json
import logging
from threading import Event
from time import time

from apscheduler.events import (
    EVENT_JOB_ERROR, EVENT_JOB_EXECUTED, EVENT_JOB_MAX_INSTANCES, EVENT_JOB_MISSED,
)
from redis.exceptions import RedisError

from ..logging_utils import log_failure

STATUS_KEY = 'scheduler:overview:v1'
STATUS_TTL = 150
MAINTENANCE = {
    'weather-refresh': ('Wetter', 'cloud-sun', 'Prüfung jede Minute'),
    'holiday-refresh': ('Ferien und Feiertage', 'calendar-event', 'Stündlich'),
    'database-cleanup': ('Datenbank bereinigen', 'database', 'Täglich um 03:00 Uhr'),
    'roster-cleanup': ('Begleiterpläne bereinigen', 'people', 'Montags um 03:00 Uhr'),
}
JOB_EVENTS = EVENT_JOB_EXECUTED | EVENT_JOB_ERROR | EVENT_JOB_MISSED | EVENT_JOB_MAX_INSTANCES


def read_status(redis):
    try:
        raw = redis.get(STATUS_KEY)
        status = json.loads(raw) if raw else None
        if status and status['at'] > time() - STATUS_TTL:
            return status
        return None
    except (RedisError, OSError, ValueError, TypeError, KeyError):
        return None


class SchedulerStatus:
    def __init__(self):
        self.results = {}
        self.changed = Event()

    def completed(self, event):
        # Listener laufen auch in anderen Threads. Kein Netzwerkzugriff im Listener.
        if event.job_id in MAINTENANCE:
            if event.code == EVENT_JOB_EXECUTED:
                result = event.retval
            elif event.code == EVENT_JOB_ERROR:
                result = (False, 'Ausführung fehlgeschlagen')
            else:
                result = (False, 'Ausführung verpasst')
            # Die minütliche Intervallprüfung soll den letzten Wetterabruf nicht verdecken.
            if result is not None:
                self.record(event.job_id, *result)
        self.changed.set()

    def record(self, job_id, ok, message):
        self.results[job_id] = dict(at=time(), ok=ok, message=message)

    def publish(self, scheduler, redis, next_sync, weather_minutes):
        # Nur ein kurzlebiger Stand, ohne Jobargumente, Tokens oder Teilnehmer.
        self.changed.clear()
        try:
            jobs = {'schedule-sync': next_sync}
            tests = []
            for job in scheduler.get_jobs():
                due = job.next_run_time.timestamp() if job.next_run_time else None
                if job.id.startswith('test_notification:'):
                    tests.append(dict(bus=job.args[0], due=due))
                else:
                    jobs[job.id] = due
            status = dict(at=time(), jobs=jobs, tests=tests, results=self.results.copy(),
                          weather_minutes=weather_minutes)
            redis.setex(STATUS_KEY, STATUS_TTL, json.dumps(status))
        except Exception as exc:
            # Die Anzeige darf Erinnerungen und Wartung nicht unterbrechen.
            log_failure(logging.getLogger('scheduler'), 'Zeitplan nicht übermittelt', exc)
