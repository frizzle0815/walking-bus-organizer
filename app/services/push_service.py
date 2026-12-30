from collections import deque
from concurrent.futures import ThreadPoolExecutor
from flask import current_app
import json
import time
from pywebpush import webpush, WebPushException
from requests.exceptions import RequestException
from ..auth import INACTIVITY
from .bus_days import day_status
from .weather_forecast import precipitation_kind
from .weather_service import WeatherService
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
    WalkingBusSchedule,
    DailyNote,
    SchoolHoliday
)
from urllib.parse import urlparse
from ..logging_utils import log_failure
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
REMINDER_BODY_LIMIT = 84


def _preview(text, limit):
    text = ' '.join(text.split())
    if len(text) <= limit:
        return text
    head = text[:limit - 1]
    boundary = head.rfind(' ')
    if boundary >= limit - 12:
        head = head[:boundary]
    return head.rstrip() + '…'


def notification_title(name, status):
    name = ' '.join(name.split())
    # Auch bei ähnlichen langen Namen das Ende und den Status sichtbar lassen.
    if len(name) > 20:
        name = name[:12].rstrip() + '…' + name[-7:].lstrip()
    return f'{name} · {status}'


def _weather_summary(weather):
    if not weather or weather.precipitation is None:
        return ''
    total = weather.precipitation
    if not total:
        return f'Niederschlag {weather.pop * 100:.0f} %' if weather.pop else 'Trocken'
    kind = precipitation_kind(total, weather.snow, weather.icon)
    amount = '<0,01' if total < 0.01 else f'{total:.2f}'.replace('.', ',')
    if kind == 'snow':
        return f'Schnee {amount} mm Wasser'
    if kind == 'mixed':
        return f'Regen und Schnee {amount} mm'
    return f'Regen {amount} mm'


class PushService:
    def __init__(self, walking_bus_id):
        self.walking_bus_id = walking_bus_id
        self.vapid_claims_sub = VAPID_CONFIG['claims']['sub']

    @staticmethod
    def _session_conditions():
        now = datetime.now()
        return and_(
            AuthToken.walking_bus_id == PushSubscription.walking_bus_id,
            AuthToken.token_identifier == PushSubscription.token_identifier,
            AuthToken.is_active.is_(True),
            AuthToken.expires_at > now,
            db.func.coalesce(AuthToken.last_used, AuthToken.created_at) > now - INACTIVITY
        )

    @staticmethod
    def valid_session():
        return AuthToken.query.filter(PushService._session_conditions()).exists()

    def get_subscriptions(self):
        return PushSubscription.query.filter_by(
            walking_bus_id=self.walking_bus_id, is_active=True
        ).filter(self.valid_session()).all()

    def _active_devices(self, ids):
        # Scalar rows keep SQLAlchemy sessions out of the network threads.
        rows = db.session.query(
            PushSubscription.id, PushSubscription.token_identifier, PushSubscription.endpoint,
            PushSubscription.p256dh, PushSubscription.auth, PushSubscription.participant_ids,
            AuthToken.client_info
        ).select_from(PushSubscription).join(AuthToken, self._session_conditions()).filter(
            PushSubscription.id.in_(ids), PushSubscription.walking_bus_id == self.walking_bus_id,
            PushSubscription.is_active.is_(True)
        )
        return {row.id: row for row in rows}

    def _deliver(self, device, notification):
        try:
            response = webpush(
                subscription_info={
                    'endpoint': device.endpoint,
                    'keys': {'p256dh': device.p256dh, 'auth': device.auth}
                },
                data=json.dumps(notification),
                vapid_private_key=VAPID_CONFIG['private_key'],
                vapid_claims={
                    'sub': self.vapid_claims_sub,
                    'exp': int(time.time()) + 12 * 3600,
                    'aud': self._get_endpoint_origin(device.endpoint)
                },
                timeout=10,
                ttl=3000
            )
            return response.status_code, None
        except (WebPushException, RequestException, ValueError) as error:
            status = getattr(getattr(error, 'response', None), 'status_code', None)
            return status, str(error)[:500]

    def _record_delivery(self, device, notification, status, error):
        data = dict(notification, attempted_send=True)
        if error is None:
            data['subscription_info'] = {
                'endpoint': device.endpoint, 'client_info': device.client_info
            }
        elif status in (404, 410):
            # Do not pause a new registration if the device changed during delivery.
            PushSubscription.query.filter_by(
                id=device.id, walking_bus_id=self.walking_bus_id, endpoint=device.endpoint,
                token_identifier=device.token_identifier, p256dh=device.p256dh, auth=device.auth
            ).update(dict(is_active=False, paused_at=get_current_time(),
                          pause_reason=error, last_error_code=status))
        # A concurrent unsubscribe must not break the rest of the batch.
        # Resolve the nullable foreign key as part of the INSERT.
        subscription_id = db.session.query(PushSubscription.id).filter_by(
            id=device.id, walking_bus_id=self.walking_bus_id,
            token_identifier=device.token_identifier
        ).scalar_subquery()
        db.session.add(PushNotificationLog(
            walking_bus_id=self.walking_bus_id, subscription_id=subscription_id,
            status_code=status, error_message=error,
            notification_type=data.get('data', {}).get('type'),
            notification_data=data, success=error is None
        ))

    def send_notification(self, subscription, notification_data):
        device = self._active_devices([subscription.id]).get(subscription.id)
        if not device or device.token_identifier != subscription.token_identifier:
            return False, "Keine aktive Registrierung", None
        status, error = self._deliver(device, notification_data)
        self._record_delivery(device, notification_data, status, error)
        db.session.commit()
        return error is None, error, None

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

    @staticmethod
    def _reminder(participant, target_date, is_attending, bus_override, weather_info, daily_note, start):
        cancelled = bus_override and not bus_override.is_active
        status = 'angemeldet' if is_attending else 'abgemeldet'
        if cancelled:
            status = 'Bus abgesagt'
            summary = _preview(bus_override.reason or 'Kein Walking Bus', REMINDER_BODY_LIMIT)
        else:
            summary = f'Start {start:%H:%M}'
            weather = _weather_summary(weather_info)
            if weather:
                summary += f' · {weather}'

        # Zwei kurze Zeilen. Die vollständige Notiz bleibt auf der Startseite.
        detail = daily_note.note if daily_note else None
        if not detail and bus_override and not cancelled:
            detail = bus_override.reason
        remaining = REMINDER_BODY_LIMIT - len(summary) - 1
        if detail and remaining >= 20:
            summary += '\n' + _preview(detail, remaining)

        return {
            'title': notification_title(participant.name, status),
            'body': summary,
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
            ] if cancelled else [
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

    def prepare_schedule_notifications(self, target_date=None):
        target_date = target_date or get_current_date()
        weekday = WEEKDAY_MAPPING[target_date.weekday()]

        def today(model):
            return model.query.filter_by(walking_bus_id=self.walking_bus_id, date=target_date)

        schedule = WalkingBusSchedule.query.filter_by(walking_bus_id=self.walking_bus_id).first()
        override = today(WalkingBusOverride).first()
        if not schedule or (not getattr(schedule, weekday) and not override):
            return {'notifications_sent': []}
        holiday = SchoolHoliday.query.filter(SchoolHoliday.start_date <= target_date,
                                             SchoolHoliday.end_date >= target_date).first()
        active, _, kind = day_status(target_date, schedule, override, holiday)
        # Manuelle Absagen werden weiterhin als Absage verschickt.
        if not active and kind not in ('MANUAL_OVERRIDE', 'HOLIDAY'):
            return {'notifications_sent': []}
        subscriptions = self.get_subscriptions()
        ids = {pid for sub in subscriptions for pid in sub.participant_ids}
        if not ids:
            return {'notifications_sent': []}

        people = {person.id: person for person in Participant.query.filter(
            Participant.id.in_(ids), Participant.walking_bus_id == self.walking_bus_id,
            Participant.station_id.is_not(None)
        )}
        # Match the live view if legacy data contains duplicate entries.
        statuses = {row.participant_id: row.status for row in today(CalendarStatus).filter(
            CalendarStatus.participant_id.in_(ids)
        ).order_by(CalendarStatus.id.desc())}
        start = getattr(schedule, f'{weekday}_start')
        if kind != 'HOLIDAY':
            weather = today(WeatherCalculation).first()
            if weather and get_current_time().timestamp() >= WeatherService().expires_at(weather, start):
                weather = None
            note = today(DailyNote).first()

        reminders = {}
        pending = deque()
        for sub in subscriptions:
            messages = deque()
            for pid in dict.fromkeys(sub.participant_ids):
                person = people.get(pid)
                if not person:
                    continue
                normal = getattr(person, weekday, True)
                attending = statuses.get(pid, normal)
                if not normal and not attending:
                    reason = {'reason': f'Keine Teilnahme am {weekday}'}
                elif kind == 'HOLIDAY':
                    reason = {'reason': f'Keine Push-Benachrichtigung während {holiday.name}',
                              'holiday_name': holiday.name}
                else:
                    if pid not in reminders:
                        reminders[pid] = self._reminder(
                            person, target_date, attending, override, weather, note, start
                        )
                    messages.append(reminders[pid])
                    continue

                db.session.add(PushNotificationLog(
                    walking_bus_id=self.walking_bus_id, subscription_id=sub.id,
                    notification_type='schedule_reminder', success=True, status_code=200,
                    notification_data=dict(participant_id=pid, participant_name=person.name,
                                           attempted_send=False, weekday=weekday,
                                           normally_attends=normal, **reason)
                ))
            if messages:
                pending.append((sub.id, sub.token_identifier, messages))
        db.session.commit()
        return {'notifications_sent': self._send_reminders(pending)}

    def _send_reminders(self, pending):
        # At most one message per device in flight. Recheck session and selection
        # before each round, including after a failed or expired endpoint.
        results = []
        if not pending:
            return results
        workers = min(4, len(pending))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            while pending:
                batch = [pending.popleft() for _ in range(min(workers, len(pending)))]
                devices = self._active_devices([item[0] for item in batch])
                deliveries = []
                for sid, owner, messages in batch:
                    device = devices.get(sid)
                    if not device or device.token_identifier != owner:
                        continue
                    while messages:
                        message = messages.popleft()
                        if message['data']['participantId'] in device.participant_ids:
                            deliveries.append((device, message, messages))
                            break
                # Release the DB connection before waiting for the push provider.
                db.session.commit()
                futures = [pool.submit(self._deliver, device, message)
                           for device, message, _ in deliveries]
                for (device, message, remaining), future in zip(deliveries, futures):
                    try:
                        status, error = future.result()
                    except Exception as exc:
                        log_failure(current_app.logger, f"Push-Versand für Abo {device.id} fehlgeschlagen", exc)
                        status, error = None, str(exc)[:500]
                    self._record_delivery(device, message, status, error)
                    data = message['data']
                    results.append({
                        'subscription_id': device.id,
                        'participant': data['participantName'],
                        'status': 'attending' if data['currentStatus'] else 'not_attending',
                        'success': error is None,
                        'error': error
                    })
                    if remaining and status not in (404, 410):
                        pending.append((device.id, device.token_identifier, remaining))
                db.session.commit()
        return results

    @staticmethod
    def cleanup_expired_subscriptions():
        # A renewal leaves an inactive predecessor with the same identifier.
        # Only remove orphans or devices that have been paused for 30 days.
        now = get_current_time()
        # Legacy paused devices without a timestamp get the full grace period.
        PushSubscription.query.filter_by(is_active=False, paused_at=None).update(
            {PushSubscription.paused_at: now}, synchronize_session=False
        )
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
