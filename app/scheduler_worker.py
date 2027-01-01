from app.logging_utils import log_failure
from app.startup import check_settings
from app import create_app, db, get_current_time, redis_client, WEEKDAY_MAPPING
from app.models import WalkingBusSchedule, SchedulerJob, Participant, PushSubscription
from app.services.cleanup_service import cleanup_companion_schedules, cleanup_past_days
from app.services.push_service import PushService
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.jobstores.sqlalchemy import SQLAlchemyJobStore
from apscheduler.executors.pool import ProcessPoolExecutor
from apscheduler.jobstores.base import JobLookupError
from datetime import datetime, timedelta
from app.services.weather_service import WeatherService
from app.services.scheduler_status import JOB_EVENTS, SchedulerStatus
from app.services.holiday_service import HolidayService
import time
import pytz
import logging
from redis.exceptions import RedisError
from sqlalchemy.exc import SQLAlchemyError
import json
import os

# Configure logging
logging.basicConfig(level=logging.INFO, force=True)
logger = logging.getLogger('scheduler')

if logger.handlers:
    logger.handlers = []
logger.addHandler(logging.StreamHandler())

# Global scheduler instance
scheduler = None
status = SchedulerStatus()


def cleanup_database(app):
    from app.auth import cleanup_expired_auth_tokens, cleanup_expired_tokens, cleanup_old_tokens

    # Jeder Schritt bestätigt seine eigenen Änderungen. Bei einem Fehler sollen
    # die übrigen Fristen weiterhin eingehalten werden.
    tasks = (
        ("Tagesdaten gelöscht", cleanup_past_days),
        ("Temporäre Tokens gelöscht", cleanup_expired_tokens),
        ("Auth-Tokens deaktiviert", cleanup_expired_auth_tokens),
        ("Auth-Tokens gelöscht", cleanup_old_tokens),
        ("Push-Abos gelöscht", PushService.cleanup_expired_subscriptions),
        ("Push-Protokolle gelöscht", PushService.cleanup_old_logs),
    )
    if os.getenv("REGISTRATION_ENABLED") == "1":
        from app.registration_bridge import expire_snapshots
        tasks += (("Abgelaufene Löschmeldungen bereinigt", expire_snapshots),)
    failures = 0
    with app.app_context():
        for label, cleanup in tasks:
            try:
                result = cleanup()
                logger.info("[Bereinigung] %s: %s", label, result)
            except Exception as exc:
                failures += 1
                db.session.rollback()
                log_failure(logger, f"[Bereinigung] Fehler bei {label}", exc)
    if failures:
        return False, f'{failures} von {len(tasks)} Schritten fehlgeschlagen'
    return True, f'Alle {len(tasks)} Schritte abgeschlossen'


def cleanup_roster(app):
    with app.app_context():
        counts = cleanup_companion_schedules()
        logger.info("[Bereinigung] Begleiterpläne gelöscht: %s", counts)
        return True, f'{sum(counts.values())} Einträge gelöscht'


def refresh_holidays(app):
    with app.app_context():
        try:
            if HolidayService().update_holiday_cache():
                logger.info("Ferien und Feiertage aktualisiert")
                return True, 'Daten aktualisiert'
            return True, 'Daten für diesen Monat aktuell'
        except Exception as exc:
            log_failure(logger, "Ferienabruf fehlgeschlagen. Nächster Versuch in einer Stunde.", exc)
            return False, 'Abruf fehlgeschlagen'


def refresh_weather(app):
    with app.app_context():
        result = WeatherService().update_weather()
        if not result.get('skipped'):
            (logger.info if result['success'] else logger.warning)(result['message'])
            return result['success'], result['message']
        if not result.get('rate_limited'):
            return False, result['message']


def init_scheduler(app):
    """Initialize the APScheduler with database job store"""
    global scheduler
    
    if scheduler is None:
        logger.info("Initializing scheduler...")
        database_url = os.environ.get('DATABASE_URL')
        
        jobstores = {
            'default': SQLAlchemyJobStore(url=database_url)
        }
        
        executors = {
            'default': ProcessPoolExecutor(
                max_workers=1  # no more than one to avoid race conditions
            )
        }
        
        scheduler = BackgroundScheduler(
            jobstores=jobstores,
            executors=executors,
            timezone=pytz.timezone('Europe/Berlin'),
            job_defaults={
                'max_instances': 1,
                'misfire_grace_time': 300  # 5 minute timeout
            }
        )
    
        # Lokaler Job ohne serialisierte Flask-Instanz im persistenten Jobstore.
        scheduler.add_listener(status.completed, JOB_EVENTS)
        scheduler.add_jobstore('memory', alias='maintenance')
        scheduler.add_executor('threadpool', alias='maintenance', max_workers=2)
        scheduler.add_job(
            refresh_holidays, 'interval', hours=1, id='holiday-refresh',
            args=[app], jobstore='maintenance', executor='maintenance',
            next_run_time=datetime.now(pytz.utc), coalesce=True
        )
        scheduler.add_job(
            refresh_weather, 'interval', minutes=1, id='weather-refresh',
            args=[app], jobstore='maintenance', executor='maintenance',
            next_run_time=datetime.now(pytz.utc), coalesce=True
        )
        scheduler.add_job(
            cleanup_database, 'cron', hour=3, minute=0, id='database-cleanup',
            misfire_grace_time=None,
            args=[app], jobstore='maintenance', executor='maintenance',
            next_run_time=datetime.now(pytz.utc), coalesce=True
        )
        # Beim Start auch einen verpassten Wochenwechsel nachholen.
        scheduler.add_job(
            cleanup_roster, 'cron', day_of_week='mon', hour=3, minute=0, id='roster-cleanup',
            misfire_grace_time=None,
            args=[app], jobstore='maintenance', executor='maintenance',
            next_run_time=datetime.now(pytz.utc), coalesce=True
        )

    return scheduler


def sync_schedules(app, known):
    """Single scheduler loop. Reconcile missed Pub/Sub events using PostgreSQL."""
    with app.app_context():
        try:
            schedules = WalkingBusSchedule.query.all()
        except SQLAlchemyError as exc:
            log_failure(logger, "Fahrpläne nicht abrufbar. Erneuter Abgleich in einer Minute.", exc)
            return False
        success = True
        for schedule in schedules:
            bus_id = schedule.walking_bus_id
            # Auch an freien Tagen zur hinterlegten Zeit auf eine Sonderfahrt prüfen.
            # Ein gemeinsamer Job verhindert Doppelversand bei aktivierten Ferientagen.
            starts = {day: (getattr(schedule, f'{day}_start'), getattr(schedule, day))
                      for day in WEEKDAY_MAPPING.values()}
            if known.get(bus_id) == starts:
                continue
            try:
                for number, day in WEEKDAY_MAPPING.items():
                    start, regular = starts[day]
                    job_id = f'notify_bus_{bus_id}_{day}'
                    if not start:
                        try:
                            scheduler.remove_job(job_id)
                        except JobLookupError:
                            pass
                        SchedulerJob.query.filter_by(job_id=job_id).delete()
                        continue

                    ride = datetime.combine(datetime.today(), start)
                    reminder = ride - timedelta(minutes=55)
                    send_day = (number + (reminder.date() - ride.date()).days) % 7
                    job = scheduler.add_job(
                        send_walking_bus_notifications, 'cron', day_of_week=send_day,
                        hour=reminder.hour, minute=reminder.minute, args=[bus_id],
                        id=job_id, replace_existing=True
                    )
                    record = SchedulerJob.query.filter_by(job_id=job_id).first()
                    if not record:
                        record = SchedulerJob(walking_bus_id=bus_id, job_id=job_id)
                        db.session.add(record)
                    record.job_type = 'walking_bus_notification' if regular else 'extra_day_check'
                    record.next_run_time = job.next_run_time
                db.session.commit()
                known[bus_id] = starts
            except Exception as exc:
                db.session.rollback()
                success = False
                known.pop(bus_id, None)
                log_failure(logger, f"Fahrplan für Bus {bus_id} konnte nicht abgeglichen werden", exc)
        return success


def listen_for_updates(app):
    # The maintenance jobs run independently, even during a Redis outage.
    known = {}
    weather_minutes = WeatherService().interval // 60
    next_check = 0
    delay = 1
    while True:
        try:
            with redis_client.pubsub() as pubsub:
                pubsub.subscribe('schedule_updates', 'test_notification_requests')
                next_check = 0  # Re-read the DB after each reconnect.
                while True:
                    if time.monotonic() >= next_check:
                        ok = sync_schedules(app, known)
                        next_check = time.monotonic() + 60
                        status.record('schedule-sync', bool(ok), 'Abgeglichen' if ok else 'Abgleich fehlgeschlagen')
                        status.changed.set()
                    if scheduler and status.changed.is_set():
                        next_sync = time.time() + max(0, next_check - time.monotonic())
                        status.publish(scheduler, redis_client, next_sync, weather_minutes)
                    message = pubsub.get_message(timeout=min(10, max(0, next_check - time.monotonic())))
                    delay = 1
                    if not message or message['type'] != 'message':
                        continue
                    if message['channel'] == b'schedule_updates':
                        next_check = 0
                    elif message['channel'] == b'test_notification_requests':
                        try:
                            handle_test_notification(app, json.loads(message['data'])['job_key'])
                            status.changed.set()
                        except (KeyError, ValueError, TypeError):
                            logger.warning("Ungültige Testbenachrichtigung verworfen")
        except (RedisError, OSError):
            logger.warning("Redis nicht erreichbar, neuer Versuch in %s Sekunden", delay)
            if time.monotonic() >= next_check:
                sync_schedules(app, known)
                next_check = time.monotonic() + 60
            time.sleep(min(delay, max(0, next_check - time.monotonic())))
            delay = min(delay * 2, 30)


def send_walking_bus_notifications(bus_id):
    app = create_app()
    with app.app_context():
        try:
            # Release only our own lock, including after a connection loss.
            with redis_client.lock(f"walking_bus_lock_{bus_id}", timeout=300, blocking=False):
                ride_date = (get_current_time() + timedelta(minutes=55)).date()
                PushService(bus_id).prepare_schedule_notifications(ride_date)
                return True
        except Exception as exc:
            log_failure(logger, f"Benachrichtigungen für Bus {bus_id} fehlgeschlagen", exc)
            return False


def handle_test_notification(app, job_key):
    """Process a test notification job from Redis"""
    logger.info(f"[TEST] Processing notification job: {job_key}")
    
    # Get job data from Redis
    job_data = redis_client.get(job_key)
    if not job_data:
        logger.warning(f"[TEST] Job data not found for key: {job_key}")
        return
    
    job_data = json.loads(job_data)
    scheduled_time = datetime.now(pytz.timezone('Europe/Berlin')) + timedelta(minutes=2)
    
    # Create unique job ID
    job_id = job_key
    
    # Schedule the job with token_identifier
    scheduler.add_job(
        send_test_notifications,
        'date',
        run_date=scheduled_time,
        id=job_id,
        args=[job_data['walking_bus_id'], job_data['participant_ids'], job_data['token_identifier']],
        replace_existing=True
    )
    
    logger.info(f"[TEST] Scheduled job {job_id} for {scheduled_time}")


def send_test_notifications(walking_bus_id, participant_ids, token_identifier):
    """Execute test notifications"""
    logger.info(f"[TEST] Executing test notifications for bus {walking_bus_id}")
    
    app = create_app()
    with app.app_context():
        try:
            push_service = PushService(walking_bus_id)
            
            # Get only the subscription for this token
            subscription = PushSubscription.query.filter_by(
                token_identifier=token_identifier,
                walking_bus_id=walking_bus_id,
                is_active=True
            ).first()
            
            if not subscription:
                logger.error("[TEST] No active subscription found")
                return False
            
            # Get participants
            participants = Participant.query.filter(
                Participant.id.in_(set(participant_ids).intersection(subscription.participant_ids)),
                Participant.station_id.is_not(None),
                Participant.walking_bus_id == walking_bus_id
            ).all()
            
            results = []
            for participant in participants:
                notification_data = {
                    'title': 'Walking Bus Test',
                    'body': f'Testbenachrichtigung erfolgreich für {participant.name} ✅',
                    'data': {
                        'type': 'test',
                        'participantIds': [participant.id]
                    },
                    'tag': f'test-notification-{participant.id}-{int(time.time())}',
                    'actions': [{
                        'action': 'okay',
                        'title': 'OK'
                    }],
                    'requireInteraction': True
                }
                
                success, error, _ = push_service.send_notification(subscription, notification_data)
                results.append({
                    'participant': participant.name,
                    'success': success,
                    'error': error
                })
            
            logger.info("[TEST] Notifications sent: %d/%d", sum(bool(r["success"]) for r in results), len(results))
            return results
            
        except Exception as e:
            log_failure(logger, "[TEST] Error sending notifications", e)
            return False
        finally:
            db.session.remove()


if __name__ == '__main__':
    check_settings('scheduler')
    app = create_app()
    scheduler = init_scheduler(app)
    scheduler.start()
    try:
        listen_for_updates(app)
    finally:
        scheduler.shutdown()
