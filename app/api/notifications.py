from fastapi import APIRouter, Depends, HTTPException, Body
from sqlalchemy.orm import Session
from typing import Dict, Any, List, Optional

from app.core.database import get_db
from app.services.telegram_service import telegram_service
from app.models.notification import Notification
from app.models.job import Job
from app.models.job_match import JobMatch

router = APIRouter(prefix="/notifications", tags=["Notifications"])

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
        "⭐ <b>Match Alert Threshold:</b> 75%+\n\n"
        "You will receive instant alerts for high-matching software engineering roles."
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
