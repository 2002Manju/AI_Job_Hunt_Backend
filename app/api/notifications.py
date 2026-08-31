from fastapi import APIRouter, Depends, HTTPException, Body, Query
from sqlalchemy.orm import Session
from typing import Dict, Any, List, Optional
from pydantic import BaseModel

from app.core.database import get_db
from app.services.telegram_service import telegram_service
from app.models.notification import Notification
from app.models.user import User
from app.models.job import Job
from app.core.config import settings

router = APIRouter(prefix="/notifications", tags=["Notifications"])


class LinkTelegramRequest(BaseModel):
    user_id: str
    chat_id: str


@router.get("/telegram/status")
def get_telegram_status(
    user_id: Optional[str] = Query(None),
    db: Session = Depends(get_db)
):
    """
    Returns candidate Telegram connection status, central bot handle, and one-click join link.
    """
    target_user = None
    if user_id:
        target_user = db.query(User).filter(User.id == user_id).first()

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
    db: Session = Depends(get_db)
):
    """Links candidate's Telegram Chat ID to their user account."""
    user = db.query(User).filter(User.id == payload.user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User account not found.")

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
    user_id: str = Body(..., embed=True),
    db: Session = Depends(get_db)
):
    """Unlinks candidate's Telegram Chat ID."""
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User account not found.")

    user.telegram_chat_id = None
    db.commit()

    return {
        "status": "success",
        "message": f"Unlinked Telegram Bot from account {user.email}"
    }


@router.post("/test", response_model=Dict[str, Any])
async def send_test_notification(
    bot_token: Optional[str] = Body(None, embed=True),
    chat_id: Optional[str] = Body(None, embed=True)
):
    """Sends a live test notification card to Telegram."""
    service = telegram_service
    if bot_token and chat_id:
        from app.services.telegram_service import TelegramService
        service = TelegramService(bot_token=bot_token, chat_id=chat_id)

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
def get_notifications(db: Session = Depends(get_db)):
    """Retrieves recent notification delivery audit logs."""
    logs = (
        db.query(Notification)
        .order_by(Notification.sent_at.desc())
        .limit(20)
        .all()
    )

    items = []
    for log in logs:
        job = db.query(Job).filter(Job.id == log.job_id).first()
        items.append({
            "id": log.id,
            "user_id": log.user_id,
            "job_id": log.job_id,
            "job_title": job.title if job else "Software Engineer",
            "company": job.company if job else "Tech Employer",
            "channel": log.channel,
            "status": log.status,
            "sent_at": log.sent_at.isoformat() if log.sent_at else None
        })

    return {
        "status": "success",
        "total": len(items),
        "items": items
    }
