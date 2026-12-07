"""User-scoped, idempotent Telegram event delivery using notification history."""
from datetime import datetime, timedelta, timezone as utc_timezone, time as time_of_day
from html import escape
import logging
from typing import Any, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy.exc import IntegrityError
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.orm import Session

from app.models.notification import Notification
from app.models.user import User
from app.services.telegram_service import TelegramService

logger = logging.getLogger("ai_job_hunt_backend.notification_events")
MAX_ATTEMPTS = 5
CRITICAL_EVENTS = {"submission_failed", "scheduler_failed"}
EVENT_COLUMNS = {"event_type", "event_key", "payload", "attempts", "next_attempt_at", "last_error"}
PREFERENCE_COLUMNS = {
    "notify_jobs", "notify_high_matches", "notify_applications", "notify_browser_assistance",
    "notify_approvals", "notify_submissions", "notify_daily_summary", "notify_scheduler_failures",
    "quiet_hours_start", "quiet_hours_end", "notification_timezone", "max_notifications_per_day",
    "high_match_threshold",
}


def _schema_ready(db: Session) -> bool:
    return EVENT_COLUMNS.issubset(
        {column["name"] for column in sa_inspect(db.get_bind()).get_columns("notifications")}
    )


def _preference(db: Session, user_id: str):
    from app.models.job_preference import JobPreference

    if not PREFERENCE_COLUMNS.issubset(
        {column["name"] for column in sa_inspect(db.get_bind()).get_columns("job_preferences")}
    ):
        return None

    return db.query(JobPreference).filter(
        JobPreference.user_id == user_id,
        JobPreference.preset_name == "Default Strategy",
        JobPreference.resume_id.is_(None),
    ).first()


def _get_timezone(timezone_name: str):
    try:
        return ZoneInfo(timezone_name or "Asia/Kolkata")
    except ZoneInfoNotFoundError:
        # Windows Python installations may not ship the IANA zone database.
        if (timezone_name or "Asia/Kolkata") in {"Asia/Kolkata", "Asia/Calcutta"}:
            return utc_timezone(timedelta(hours=5, minutes=30))
        else:
            logger.warning("Timezone '%s' unavailable; using UTC for notification quiet hours", timezone_name)
            return utc_timezone.utc


def _quiet_until(now: datetime, start: str, end: str, timezone_name: str) -> Optional[datetime]:
    tz = _get_timezone(timezone_name)
    local_now = now.astimezone(tz)
    start_hour, start_minute = map(int, (start or "22:00").split(":"))
    end_hour, end_minute = map(int, (end or "08:00").split(":"))
    start_time = local_now.replace(hour=start_hour, minute=start_minute, second=0, microsecond=0)
    end_time = local_now.replace(hour=end_hour, minute=end_minute, second=0, microsecond=0)
    if (start_hour, start_minute) <= (end_hour, end_minute):
        quiet = start_time <= local_now < end_time
        due = end_time
    else:
        quiet = local_now >= start_time or local_now < end_time
        due = end_time if local_now < end_time else end_time + timedelta(days=1)
    return due.astimezone(utc_timezone.utc) if quiet else None


async def emit_notification(
    db: Session,
    user_id: str,
    event_type: str,
    event_key: str,
    message: str,
    *,
    job_id: Optional[str] = None,
    match_id: Optional[str] = None,
    category: str = "application",
    reply_markup: Optional[dict] = None,
    now: Optional[datetime] = None,
) -> bool:
    """Persist once before delivery; defer ordinary quiet-hour alerts; bound retries."""
    if not _schema_ready(db):
        logger.warning("Phase 8 notification schema is not applied; event was not delivered")
        return False
    if len(message) > 4000:
        message = message[:3990] + "…"
    prefs = _preference(db, user_id)
    enabled = getattr(prefs, f"notify_{category}", True) if prefs else True
    if not enabled and event_type not in CRITICAL_EVENTS:
        return False
    existing = db.query(Notification).filter(
        Notification.user_id == user_id,
        Notification.event_key == event_key,
    ).with_for_update().first()
    if existing and (existing.status == "sent" or existing.attempts >= MAX_ATTEMPTS):
        return existing.status == "sent"
    user = db.query(User).filter(User.id == user_id).first()
    chat_id = user.telegram_chat_id if user else None
    now = now or datetime.now(utc_timezone.utc)
    due = None if event_type in CRITICAL_EVENTS else _quiet_until(
        now, getattr(prefs, "quiet_hours_start", "22:00") if prefs else "22:00",
        getattr(prefs, "quiet_hours_end", "08:00") if prefs else "08:00",
        getattr(prefs, "notification_timezone", "Asia/Kolkata") if prefs else "Asia/Kolkata",
    )
    if due is None and prefs and event_type not in CRITICAL_EVENTS:
        cap = getattr(prefs, "max_notifications_per_day", None) or 30
        user_tz = _get_timezone(getattr(prefs, "notification_timezone", "Asia/Kolkata"))
        local_now = now.astimezone(user_tz)
        day_start = datetime.combine(local_now.date(), time_of_day.min, user_tz).astimezone(utc_timezone.utc)
        sent_today = db.query(Notification.id).filter(
            Notification.user_id == user_id,
            Notification.status == "sent",
            Notification.sent_at >= day_start,
        ).count()
        if sent_today >= cap:
            due = datetime.combine(local_now.date() + timedelta(days=1), time_of_day.min, user_tz).astimezone(utc_timezone.utc)
    row = existing
    if row is None:
        row = Notification(
            user_id=user_id, job_id=job_id, match_id=match_id, channel="telegram",
            status="deferred" if due else "pending", event_type=event_type,
            event_key=event_key, payload={"message": message, "reply_markup": reply_markup}, attempts=0,
            next_attempt_at=due,
        )
        db.add(row)
        try:
            db.commit()
            db.refresh(row)
        except IntegrityError:
            db.rollback()
            return False
    if due:
        return False
    if not chat_id:
        row.status = "deferred"
        row.last_error = "Telegram account is not linked"
        row.next_attempt_at = now + timedelta(hours=1)
        db.commit()
        return False
    row.status = "pending"
    row.attempts = (row.attempts or 0) + 1
    try:
        sent = await TelegramService().send_message(message, chat_id=chat_id, reply_markup=reply_markup)
    except Exception:
        sent = False
    if sent:
        row.status = "sent"
        row.sent_at = datetime.now(utc_timezone.utc)
        row.next_attempt_at = None
        row.last_error = None
    else:
        row.status = "failed" if row.attempts >= MAX_ATTEMPTS else "deferred"
        row.last_error = "Telegram delivery failed"
        if row.status == "deferred":
            row.next_attempt_at = datetime.now(utc_timezone.utc) + timedelta(seconds=min(3600, 30 * 2 ** (row.attempts - 1)))
    db.commit()
    return sent


async def dispatch_due_notifications(db: Session, limit: int = 100) -> int:
    if not _schema_ready(db):
        return 0
    now = datetime.now(utc_timezone.utc)
    rows = db.query(Notification).filter(
        Notification.channel == "telegram",
        Notification.status.in_(["pending", "deferred"]),
        Notification.next_attempt_at.is_not(None),
        Notification.next_attempt_at <= now,
        Notification.attempts < MAX_ATTEMPTS,
    ).order_by(Notification.next_attempt_at).limit(limit).all()
    delivered = 0
    for row in rows:
        user = db.query(User).filter(User.id == row.user_id).first()
        if not user or not user.telegram_chat_id:
            continue
        row.attempts = (row.attempts or 0) + 1
        try:
            sent = await TelegramService().send_message(
                (row.payload or {}).get("message", ""), chat_id=user.telegram_chat_id,
                reply_markup=(row.payload or {}).get("reply_markup"),
            )
        except Exception:
            logger.exception("Deferred notification delivery failed")
            sent = False
        if sent:
            row.status = "sent"
            row.sent_at = now
            row.next_attempt_at = None
            row.last_error = None
            delivered += 1
        else:
            row.status = "failed" if row.attempts >= MAX_ATTEMPTS else "deferred"
            row.last_error = "Telegram delivery failed"
            row.next_attempt_at = now + timedelta(seconds=min(3600, 30 * 2 ** (row.attempts - 1)))
    db.commit()
    return delivered


def safe_html(value: Any) -> str:
    return escape(str(value or ""))
