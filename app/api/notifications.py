from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from sqlalchemy import inspect as sa_inspect
from typing import Dict, Any, List, Optional
from pydantic import BaseModel

from app.core.database import get_db
from app.models.notification import Notification
from app.models.user import User
from app.models.job import Job
from app.core.config import settings
from app.core.security import get_current_user
from app.models.job_preference import JobPreference
from app.schemas.job_preference import JobPreferenceResponse, JobPreferenceUpdate

router = APIRouter(prefix="/notifications", tags=["Notifications"])


class LinkTelegramRequest(BaseModel):
    chat_id: str


NOTIFICATION_PREFERENCE_COLUMNS = {
    "notify_jobs", "notify_high_matches", "notify_applications",
    "notify_browser_assistance", "notify_approvals", "notify_submissions",
    "notify_daily_summary", "notify_scheduler_failures", "quiet_hours_start",
    "quiet_hours_end", "notification_timezone", "max_notifications_per_day", "high_match_threshold",
}
NOTIFICATION_EVENT_COLUMNS = {
    "event_type", "event_key", "payload", "attempts", "next_attempt_at", "last_error",
}


def _require_phase8_schema(db: Session) -> None:
    if not NOTIFICATION_PREFERENCE_COLUMNS.issubset(
        {column["name"] for column in sa_inspect(db.get_bind()).get_columns("job_preferences")}
    ):
        raise HTTPException(status_code=409, detail="Phase 8 notification schema migration is required.")


def _require_notification_event_schema(db: Session) -> None:
    if not NOTIFICATION_EVENT_COLUMNS.issubset(
        {column["name"] for column in sa_inspect(db.get_bind()).get_columns("notifications")}
    ):
        raise HTTPException(status_code=409, detail="Phase 8 notification schema migration is required.")


def _default_notification_preferences(db: Session, user_id: str) -> JobPreference:
    pref = db.query(JobPreference).filter(
        JobPreference.user_id == user_id,
        JobPreference.resume_id.is_(None),
        JobPreference.preset_name == "Default Strategy",
    ).first()
    if pref:
        return pref
    pref = JobPreference(user_id=user_id, preset_name="Default Strategy", min_match_score=80)
    db.add(pref)
    db.commit()
    db.refresh(pref)
    return pref


@router.get("/preferences", response_model=JobPreferenceResponse)
def get_notification_preferences(
    db: Session = Depends(get_db), current_user: User = Depends(get_current_user),
):
    _require_phase8_schema(db)
    return _default_notification_preferences(db, current_user.id)


@router.put("/preferences", response_model=JobPreferenceResponse)
def update_notification_preferences(
    body: JobPreferenceUpdate,
    db: Session = Depends(get_db), current_user: User = Depends(get_current_user),
):
    _require_phase8_schema(db)
    pref = _default_notification_preferences(db, current_user.id)
    for field in (
        "notify_jobs", "notify_high_matches", "notify_applications",
        "notify_browser_assistance", "notify_approvals", "notify_submissions",
        "notify_daily_summary", "notify_scheduler_failures", "quiet_hours_start",
        "quiet_hours_end", "notification_timezone", "max_notifications_per_day",
        "min_match_score",
        "high_match_threshold",
    ):
        setattr(pref, field, getattr(body, field))
    db.commit()
    db.refresh(pref)
    return pref


@router.get("/telegram/status")
def get_telegram_status(current_user: User = Depends(get_current_user)):
    """
    Returns candidate Telegram connection status, central bot handle, and one-click join link.
    """
    target_user = current_user

    bot_token = settings.TELEGRAM_BOT_TOKEN
    bot_name = "jobsignal_ai_bot"

    is_connected = bool(target_user and target_user.telegram_chat_id)

    # Deep link to join bot with start payload
    start_payload = target_user.id if target_user else "default"
    join_url = f"https://t.me/{bot_name}?start={start_payload}"

    return {
        "status": "success",
        "bot_name": f"@{bot_name}",
        "bot_active": bool(bot_token),
        "is_connected": is_connected,
        "chat_id": target_user.telegram_chat_id if target_user else None,
        "join_url": join_url
    }


@router.post("/telegram/link")
async def link_telegram_account(
    payload: LinkTelegramRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Links candidate's Telegram Chat ID to their user account."""
    user = current_user

    chat_id_clean = payload.chat_id.strip()
    user.telegram_chat_id = chat_id_clean
    db.commit()

    # Send confirmation message via Telegram Bot
    if settings.TELEGRAM_BOT_TOKEN:
        from app.services.telegram_service import TelegramService
        client = TelegramService(chat_id=chat_id_clean)
        welcome_msg = (
            f"🎉 <b>ACCOUNT LINKED SUCCESSFULLY!</b>\n\n"
            f"Hello <b>{user.name or 'Candidate'}</b>! Your Telegram chat is now connected to <b>{user.email}</b>.\n\n"
            f"⚡ You will receive instant job alert cards here whenever high-matching openings fit your uploaded resume skills!"
        )
        await client.send_message(welcome_msg)

    return {
        "status": "success",
        "message": f"Successfully connected Telegram Bot to account {user.email}",
        "chat_id": chat_id_clean
    }


@router.post("/telegram/unlink")
def unlink_telegram_account(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Unlinks candidate's Telegram Chat ID."""
    user = current_user

    user.telegram_chat_id = None
    db.commit()

    return {
        "status": "success",
        "message": f"Unlinked Telegram Bot from account {user.email}"
    }


@router.post("/test", response_model=Dict[str, Any])
async def send_test_notification(
    current_user: User = Depends(get_current_user),
):
    """Sends a live test notification to the authenticated candidate's chat."""
    if not current_user.telegram_chat_id:
        raise HTTPException(
            status_code=400,
            detail="Connect your Telegram account before sending a test.",
        )

    from app.services.telegram_service import TelegramService
    service = TelegramService(chat_id=current_user.telegram_chat_id)

    test_message = (
        "🤖 <b>AI JOB HUNT AGENT — TELEGRAM TEST ALERT</b>\n\n"
        "✅ Your Telegram Bot connection is successfully active!\n"
        "📍 <b>Location Targeted:</b> Bengaluru, India & Worldwide Remote\n"
        "⭐ <b>Match Alert Threshold:</b> 60%+\n\n"
        "You will receive instant alerts for high-matching roles tailored to your resume."
    )

    success = await service.send_message(test_message)
    if not success:
        return {
            "status": "error",
            "message": "Failed to deliver Telegram notification. Please verify your TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID."
        }

    return {
        "status": "success",
        "message": "Test notification delivered to Telegram successfully!"
    }


@router.get("/", response_model=Dict[str, Any])
def get_notifications(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Retrieves recent notification delivery audit logs."""
    _require_notification_event_schema(db)
    logs = (
        db.query(Notification)
        .filter(Notification.user_id == current_user.id)
        .order_by(Notification.sent_at.desc())
        .limit(20)
        .all()
    )

    items = []
    for log in logs:
        job = db.query(Job).filter(Job.id == log.job_id).first() if log.job_id else None
        items.append({
            "id": log.id,
            "user_id": log.user_id,
            "job_id": log.job_id,
            "job_title": job.title if job else "Software Engineer",
            "company": job.company if job else "Tech Employer",
            "channel": log.channel,
            "status": log.status,
            "sent_at": log.sent_at.isoformat() if log.sent_at else None,
            "event_type": log.event_type,
            "attempts": log.attempts or 0,
            "last_error": log.last_error,
        })

    return {
        "status": "success",
        "total": len(items),
        "items": items
    }
