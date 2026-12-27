from app import create_app, db
from app.models import WalkingBus, WalkingBusSchedule, SchedulerJob, Participant, PushSubscription
from app.services.push_service import PushService
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.jobstores.sqlalchemy import SQLAlchemyJobStore
from apscheduler.executors.pool import ProcessPoolExecutor
from apscheduler.jobstores.base import JobLookupError
from datetime import datetime, timedelta
from app.services.weather_service import WeatherService
from app.services.holiday_service import HolidayService
import time
import pytz
import logging
from redis import Redis
import json
import os

# Configure logging
logging.basicConfig(level=logging.INFO, force=True)
logger = logging.getLogger('scheduler')

if logger.handlers:
    logger.handlers = []
logger.addHandler(logging.StreamHandler())

redis_url = os.environ.get('REDIS_URL')
redis_client = Redis.from_url(redis_url)

# Global scheduler instance
scheduler = None


def cleanup_tokens(app):
    from app.auth import cleanup_expired_auth_tokens, cleanup_old_tokens
    with app.app_context():
        disabled = cleanup_expired_auth_tokens()
        deleted = cleanup_old_tokens()
        removed = PushService.cleanup_expired_subscriptions()
        logger.info("Push-Abos gelöscht: %d", removed)
        PushService.cleanup_old_logs()
        logger.info("Auth-Tokens deaktiviert: %d, gelöscht: %d", disabled, deleted)


def refresh_holidays(app):
    with app.app_context():
        try:
            if HolidayService().update_holiday_cache():
                logger.info("Ferien und Feiertage aktualisiert")
        except Exception:
            logger.exception("Ferienabruf fehlgeschlagen. Nächster Versuch in einer Stunde.")


def refresh_weather(app):
    with app.app_context():
        result = WeatherService().update_weather()
        if not result.get('skipped'):
            (logger.info if result['success'] else logger.warning)(result['message'])


def init_scheduler(app):
    """Initialize the APScheduler with database job store"""
    global scheduler
    
    if scheduler is None:
        logger.info("Initializing scheduler...")
        database_url = os.environ.get('DATABASE_URL')
        logger.info(f"Using database: {database_url}")
        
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
            cleanup_tokens, 'cron', hour=3, minute=0, id='auth-token-cleanup',
            args=[app], jobstore='maintenance', executor='maintenance',
            next_run_time=datetime.now(pytz.utc), coalesce=True
        )

    return scheduler


def init_redis_listener(app):
    """Initialize Redis listener for schedule changes"""
    logger.info(f"Initializing Redis listener with URL: {redis_url}")
    
    pubsub = redis_client.pubsub()
    pubsub.subscribe('schedule_updates', 'test_notification_requests')
    return pubsub


def initialize_all_schedules():
    """Load and initialize all existing schedules on startup"""
    with app.app_context():
        buses = WalkingBus.query.all()
        for bus in buses:
            update_walking_bus_notifications(app, bus.id)


def handle_schedule_change(app, data):
    """Process schedule change notification"""
    try:
        bus_id = data['bus_id']
        logger.info(f"[REDIS] Received schedule update for bus {bus_id}")
        update_walking_bus_notifications(app, bus_id)
    except Exception as e:
        logger.error(f"[REDIS] Error handling schedule change: {e}")


def update_walking_bus_notifications(app, walking_bus_id=None):
    """Update notification schedules for walking buses with concurrency control"""
    lock_key = f"schedule_update_lock_{walking_bus_id or 'all'}"
    logger.info(f"[SCHEDULER] Starting update_walking_bus_notifications with walking_bus_id: {walking_bus_id}")

    with app.app_context():
        try:
            # Try to acquire lock with 5 minute timeout
            if not redis_client.set(lock_key, "1", ex=300, nx=True):
                logger.info(f"[SCHEDULER] Schedule update already in progress for bus {walking_bus_id}")
                return

            # Query buses with optional filter
            query = WalkingBus.query
            if walking_bus_id:
                query = query.filter_by(id=walking_bus_id)
            buses = query.all()

            for bus in buses:
                try:
                    logger.info(f"[SCHEDULER] Processing bus {bus.id} ({bus.name})")
                    schedule = WalkingBusSchedule.query.filter_by(walking_bus_id=bus.id).first()
                    
                    if not schedule:
                        logger.warning(f"[SCHEDULER] No schedule found for bus {bus.id}, skipping")
                        continue

                    weekdays = ['monday', 'tuesday', 'wednesday', 'thursday', 
                               'friday', 'saturday', 'sunday']
                    
                    for day in weekdays:
                        job_id = f'notify_bus_{bus.id}_{day}'
                        
                        # Handle inactive days
                        if not getattr(schedule, day):
                            try:
                                scheduler.remove_job(job_id)
                                SchedulerJob.query.filter_by(job_id=job_id).delete()
                            except Exception as e:
                                logger.debug(f"[SCHEDULER] No job to remove for {job_id}: {str(e)}")
                            continue
                            
                        start_time = getattr(schedule, f"{day}_start")
                        if not start_time:
                            continue
                            
                        notification_time = (
                            datetime.combine(datetime.today(), start_time) - 
                            timedelta(minutes=55)
                        ).time()
                        
                        # Create or update job
                        try:
                            job = scheduler.add_job(
                                send_walking_bus_notifications,
                                'cron',
                                day_of_week=day[:3],
                                hour=notification_time.hour,
                                minute=notification_time.minute,
                                args=[bus.id],
                                id=job_id,
                                replace_existing=True
                            )
                            
                            # Update database record if scheduler is running
                            if scheduler.running:
                                scheduler_job = SchedulerJob.query.filter_by(job_id=job_id).first()
                                if not scheduler_job:
                                    scheduler_job = SchedulerJob(
                                        walking_bus_id=bus.id,
                                        job_id=job_id,
                                        job_type='walking_bus_notification',
                                        next_run_time=job.next_run_time
                                    )
                                    db.session.add(scheduler_job)
                                else:
                                    scheduler_job.next_run_time = job.next_run_time
                                    
                        except Exception as e:
                            logger.error(f"[SCHEDULER] Failed to update job {job_id}: {str(e)}")
                            continue
                    
                    # Commit changes for each bus
                    db.session.commit()
                    
                except Exception as e:
                    logger.error(f"[SCHEDULER] Error processing bus {bus.id}: {str(e)}")
                    db.session.rollback()
                    continue

            logger.info("[SCHEDULER] Finished update_walking_bus_notifications successfully")
            
        except Exception as e:
            logger.error(f"[SCHEDULER] Critical error in update_walking_bus_notifications: {str(e)}")
            db.session.rollback()
            raise
            
        finally:
            # Always clean up the lock
            redis_client.delete(lock_key)
            
            # Ensure session is cleaned up
            try:
                db.session.remove()
            except Exception as e:
                logger.error(f"[SCHEDULER] Error cleaning up session: {str(e)}")



def send_walking_bus_notifications(bus_id):
    """Execute notifications for a specific walking bus"""
    logger.info(f"[SCHEDULER] Starting notifications for bus {bus_id}")
    
    # Create lock key specific to this bus
    lock_key = f"walking_bus_lock_{bus_id}"
    
    # Create app context since this runs in a separate thread
    app = create_app()

    with app.app_context():
        try:
            # Try to acquire lock with 5 minute expiry
            if not redis_client.set(lock_key, "1", ex=300, nx=True):
                logger.info(f"[SCHEDULER] Bus {bus_id} already being processed")
                return False
                
            push_service = PushService(bus_id)
            result = push_service.prepare_schedule_notifications()
            logger.info(f"[SCHEDULER] Notification completed for bus {bus_id}: {result}")
            return True
            
        except Exception as e:
            logger.error(f"[SCHEDULER] Error sending notifications for bus {bus_id}: {str(e)}")
            return False
            
        finally:
            # Always clean up the lock
            redis_client.delete(lock_key)
            db.session.remove()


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
                logger.error(f"[TEST] No active subscription found for token {token_identifier}")
                return False
            
            # Get participants
            participants = Participant.query.filter(
                Participant.id.in_(participant_ids),
                Participant.walking_bus_id == walking_bus_id
            ).all()
            
            results = []
            for participant in participants:
                notification_data = {
                    'title': 'Walking Bus Test',
                    'body': f'Test Benachrichtigung erfolgreich für: {participant.name}',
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
            
            logger.info(f"[TEST] Notification results: {results}")
            return results
            
        except Exception as e:
            logger.error(f"[TEST] Error sending notifications: {str(e)}")
            return False
        finally:
            db.session.remove()


def initialize_all_schedules():
    """Initialize notification schedules for all existing walking buses on startup"""
    logger.info("[INIT] Starting initial schedule setup")
    
    with app.app_context():
        # Get all walking buses with active schedules
        buses = WalkingBus.query.join(WalkingBusSchedule).all()
        
        for bus in buses:
            logger.info(f"[INIT] Setting up notifications for bus: {bus.id} - {bus.name}")
            update_walking_bus_notifications(app, bus.id)
            
        logger.info(f"[INIT] Completed initial setup for {len(buses)} buses")


if __name__ == '__main__':
    # Create Flask app instance with enhanced configuration
    app = create_app()
    
    with app.app_context():
        try:
            scheduler = init_scheduler(app)
            scheduler.start()
            initialize_all_schedules()
            logger.info('Scheduler started with all existing schedules initialized')
            
            pubsub = init_redis_listener(app)
            logger.info('Redis listener initialized')
            
            for message in pubsub.listen():
                if message['type'] == 'message':
                    data = json.loads(message['data'])
                    logger.info(f"[REDIS] Received message: {data}")
                    
                    channel = message.get('channel', b'').decode('utf-8')
                    if channel == 'test_notification_requests':
                        handle_test_notification(app, data['job_key'])
                    elif channel == 'schedule_updates':
                        handle_schedule_change(app, data)
                    
        except Exception as e:
            logger.error(f"Critical error in scheduler worker: {e}")
            raise
        finally:
            if scheduler and scheduler.running:
                scheduler.shutdown()
            if 'pubsub' in locals():
                pubsub.close()
