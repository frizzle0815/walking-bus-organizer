from flask import current_app
import json
import time
from pywebpush import webpush, WebPushException
from requests.exceptions import RequestException
from ..auth import INACTIVITY
from sqlalchemy import or_, and_
from ..models import (
    db,
    PushSubscription,
    Participant,
    CalendarStatus,
    PushNotificationLog,
    AuthToken,
    WeatherCalculation,
    WalkingBusOverride,
    DailyNote,
    SchoolHoliday
)
from urllib.parse import urlparse
from .. import get_or_generate_vapid_keys, get_current_date, get_current_time, WEEKDAY_MAPPING
import os
from datetime import datetime, timedelta


def get_vapid_config():
    vapid_keys = get_or_generate_vapid_keys()
    return {
        'private_key': vapid_keys['private_key'],
        'public_key': vapid_keys['public_key'],
        'claims': {
            "sub": f"mailto:{os.getenv('VAPID_EMAIL', 'default@example.com')}"
        }
    }


VAPID_CONFIG = get_vapid_config()


class PushService:
    def __init__(self, walking_bus_id):
        self.walking_bus_id = walking_bus_id
        self.vapid_claims_sub = VAPID_CONFIG['claims']['sub']

    @staticmethod
    def valid_session():
        now = datetime.now()
        return AuthToken.query.filter(
            AuthToken.walking_bus_id == PushSubscription.walking_bus_id,
            AuthToken.token_identifier == PushSubscription.token_identifier,
            AuthToken.is_active.is_(True),
            AuthToken.expires_at > now,
            db.func.coalesce(AuthToken.last_used, AuthToken.created_at) > now - INACTIVITY
        ).exists()

    def get_subscriptions(self):
        return PushSubscription.query.filter_by(
            walking_bus_id=self.walking_bus_id, is_active=True
        ).filter(self.valid_session()).all()

    def send_notification(self, subscription, notification_data):
        # Check again for queued tests and sessions that ended since scheduling.
        if not PushSubscription.query.filter_by(
            id=subscription.id, walking_bus_id=self.walking_bus_id, is_active=True
        ).filter(self.valid_session()).first():
            return False, "Keine aktive Registrierung", None
        vapid_keys = get_or_generate_vapid_keys()
        try:
            vapid_claims = {
                "sub": self.vapid_claims_sub,
                "exp": int(time.time()) + 12 * 3600,
                "aud": self._get_endpoint_origin(subscription.endpoint)
            }
            current_app.logger.info(f"[PUSH][CONFIG] VAPID claims configured: {vapid_claims}")

            response = webpush(
                subscription_info={
                    "endpoint": subscription.endpoint,
                    "keys": {
                        "p256dh": subscription.p256dh,
                        "auth": subscription.auth
                    }
                },
                data=json.dumps(notification_data),
                vapid_private_key=vapid_keys['private_key'],
                vapid_claims=vapid_claims,
                timeout=10,
                ttl=3000  # 50 Minuten in Sekunden
            )

            enhanced_notification_data = notification_data.copy()
            current_token = subscription.get_current_auth_token()
            enhanced_notification_data['subscription_info'] = {
                'endpoint': subscription.endpoint,
                'client_info': current_token.client_info if current_token else 'Unknown'
            }
            enhanced_notification_data['attempted_send'] = True

            log_entry = PushNotificationLog(
                walking_bus_id=self.walking_bus_id,
                subscription_id=subscription.id,
                status_code=response.status_code,
                notification_type=enhanced_notification_data.get('data', {}).get('type'),
                notification_data=enhanced_notification_data,
                success=True
            )
            db.session.add(log_entry)
            db.session.commit()
            
            current_app.logger.info(f"[PUSH][SUCCESS] Sent notification to endpoint: {subscription.endpoint}")
            return True, None, None

        except (WebPushException, RequestException, ValueError) as error:
            status = getattr(getattr(error, 'response', None), 'status_code', None)
            message = str(error)[:500]
            db.session.add(PushNotificationLog(
                walking_bus_id=self.walking_bus_id,
                subscription_id=subscription.id,
                status_code=status,
                error_message=message,
                notification_type=notification_data.get('data', {}).get('type'),
                notification_data=dict(notification_data, attempted_send=True),
                success=False
            ))
            # Only a missing or expired endpoint invalidates a device.
            if status in (404, 410):
                PushSubscription.query.filter_by(
                    id=subscription.id, endpoint=subscription.endpoint
                ).update(dict(is_active=False, paused_at=get_current_time(),
                              pause_reason=message, last_error_code=status))
            db.session.commit()
            return False, message, None

    @staticmethod
    def cleanup_old_logs():
        """Delete push notification logs older than 7 days"""
        cutoff_date = datetime.now() - timedelta(days=7)
        
        deleted_count = PushNotificationLog.query.filter(
            PushNotificationLog.timestamp < cutoff_date
        ).delete(synchronize_session=False)
        
        db.session.commit()
        current_app.logger.info(f"[PUSH][CLEANUP] Deleted {deleted_count} old notification logs")
        return deleted_count

    def prepare_schedule_notifications(self):
        """Prepare and send individual schedule notifications for each participant"""
        target_date = get_current_date()
        weekday = WEEKDAY_MAPPING[target_date.weekday()]
        subscriptions = self.get_subscriptions()
        results = []

        for subscription in subscriptions:
            participants = Participant.query.filter(
                Participant.id.in_(subscription.participant_ids),
                Participant.walking_bus_id == self.walking_bus_id
            ).all()

            for participant in participants:
                normally_attends = getattr(participant, weekday, True)
                
                # Create base log entry for each check
                log_entry = PushNotificationLog(
                    walking_bus_id=self.walking_bus_id,
                    subscription_id=subscription.id,
                    notification_type='schedule_reminder',
                    success=True,
                    status_code=200,
                    notification_data={
                        'participant_id': participant.id,
                        'participant_name': participant.name,
                        'attempted_send': False,
                        'weekday': weekday,
                        'normally_attends': normally_attends
                    }
                )

                # Get calendar status
                calendar_entry = CalendarStatus.query.filter_by(
                    participant_id=participant.id,
                    date=target_date,
                    walking_bus_id=self.walking_bus_id
                ).first()
                
                if not normally_attends and not (calendar_entry and calendar_entry.status):
                    log_entry.notification_data['reason'] = f"Keine Teilnahme am {weekday}"
                    db.session.add(log_entry)
                    db.session.commit()
                    continue

                is_attending = calendar_entry.status if calendar_entry else normally_attends
                
                # Get additional info
                weather_info = WeatherCalculation.query.filter_by(
                    walking_bus_id=self.walking_bus_id,
                    date=target_date
                ).first()

                bus_override = WalkingBusOverride.query.filter_by(
                    walking_bus_id=self.walking_bus_id,
                    date=target_date
                ).first()

                daily_note = DailyNote.query.filter_by(
                    walking_bus_id=self.walking_bus_id,
                    date=target_date
                ).first()

                # Check for school holidays/vacation (no push notifications during vacation)
                holiday = SchoolHoliday.query\
                    .filter(SchoolHoliday.start_date <= target_date)\
                    .filter(SchoolHoliday.end_date >= target_date)\
                    .first()
                
                if holiday:
                    # Skip push notifications during vacation/holidays
                    log_entry.notification_data['reason'] = f"Keine Push-Benachrichtigung während {holiday.name}"
                    log_entry.notification_data['holiday_name'] = holiday.name
                    db.session.add(log_entry)
                    db.session.commit()
                    continue

                # Build message
                if bus_override and not bus_override.is_active:
                    status_message = f"❌ Heute kein Walking Bus ❌\nGrund: {bus_override.reason}"
                else:
                    base_message = (
                        f"{participant.name} ist für heute angemeldet ✅"
                        if is_attending
                        else f"{participant.name} ist für heute abgemeldet ❌"
                    )
                    
                    message_parts = [base_message]
                    
                    if weather_info:
                        weather_message = "Es bleibt trocken ☀️"
                        if weather_info.precipitation > 0.5:
                            weather_message = f"Starker Regen erwartet 🌧️ ({weather_info.precipitation:.2f}mm)"
                        elif weather_info.precipitation > 0:
                            weather_message = f"Leichter Regen erwartet 🌦️ ({weather_info.precipitation:.2f}mm)"
                        message_parts.append(weather_message)
                    
                    if daily_note:
                        message_parts.append(f"Hinweis: {daily_note.note}")
                        
                    status_message = "\n".join(message_parts)

                notification_data = {
                    'title': 'Walking Bus Erinnerung',
                    'body': status_message,
                    'data': {
                        'type': 'schedule_reminder',
                        'participantId': participant.id,
                        'participantName': participant.name,
                        'currentStatus': is_attending,
                        'date': target_date.isoformat()
                    },
                    'tag': f'schedule-reminder-{participant.id}-{int(time.time())}',
                    'actions': [
                        {
                            'action': 'okay',
                            'title': 'OK'
                        }
                    ] if bus_override and not bus_override.is_active else [
                        {
                            'action': 'toggle_status',
                            'title': 'Abmelden' if is_attending else 'Anmelden'
                        },
                        {
                            'action': 'okay',
                            'title': 'OK'
                        }
                    ],
                    'requireInteraction': True
                }

                success, error, _ = self.send_notification(subscription, notification_data)
                results.append({
                    'subscription_id': subscription.id,
                    'participant': participant.name,
                    'status': 'attending' if is_attending else 'not_attending',
                    'success': success,
                    'error': error
                })

                if not subscription.is_active:
                    break

        return {'notifications_sent': results}

    @staticmethod
    def cleanup_expired_subscriptions():
        # A renewal leaves an inactive predecessor with the same identifier.
        # Only remove orphans or devices that have been paused for 30 days.
        now = get_current_time()
        stale = PushSubscription.query.filter(or_(
            ~PushService.valid_session(),
            and_(PushSubscription.is_active.is_(False),
                 PushSubscription.paused_at <= now - timedelta(days=30))
        )).with_for_update().all()
        if stale:
            ids = [row.id for row in stale]
            PushNotificationLog.query.filter(
                PushNotificationLog.subscription_id.in_(ids)
            ).update(dict(subscription_deleted_at=now), synchronize_session=False)
            PushSubscription.query.filter(PushSubscription.id.in_(ids)).delete(
                synchronize_session=False
            )
        db.session.commit()
        return len(stale)

    @staticmethod
    def _get_endpoint_origin(endpoint):
        """Get origin from endpoint URL"""
        parsed = urlparse(endpoint)
        return f"{parsed.scheme}://{parsed.netloc}"