import httpx
import logging
from typing import Optional, List, Dict, Any
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.notification import Notification
from app.models.job import Job
from app.models.job_match import JobMatch

logger = logging.getLogger("ai_job_hunt_backend.services.telegram")

class TelegramService:
    """Service for dispatching Telegram Bot notifications and daily job digests."""

    def __init__(self, bot_token: Optional[str] = None, chat_id: Optional[str] = None):
        self.bot_token = bot_token or settings.TELEGRAM_BOT_TOKEN
        self.chat_id = chat_id or settings.TELEGRAM_CHAT_ID
        self.enabled = settings.TELEGRAM_NOTIFICATIONS_ENABLED and bool(self.bot_token and self.chat_id)

    def _get_api_url(self) -> str:
        return f"https://api.telegram.org/bot{self.bot_token}/sendMessage"

    async def send_message(self, text: str, parse_mode: str = "HTML", chat_id: Optional[str] = None) -> bool:
        """Sends a message via Telegram Bot API."""
        dest_chat_id = chat_id or self.chat_id
        if not self.bot_token or not dest_chat_id:
            logger.warning("Telegram Bot Token or Chat ID missing. Skipping message send.")
            return False

        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                payload = {
                    "chat_id": dest_chat_id,
                    "text": text,
                    "parse_mode": parse_mode,
                    "disable_web_page_preview": False
                }
                response = await client.post(self._get_api_url(), json=payload)
                if response.status_code == 200:
                    logger.info(f"Successfully dispatched Telegram notification to chat '{dest_chat_id}'.")
                    return True
                else:
                    logger.error(f"Telegram API failed with HTTP {response.status_code}: {response.text}")
                    return False
        except Exception as e:
            logger.error(f"Error calling Telegram Bot API: {e}")
            return False

    async def send_job_alert(
        self, user_id: str, job: Job, match: JobMatch, db: Session, current_index: int = 1, total_count: int = 1
    ) -> bool:
        """Formats and sends a high-match job alert card to Telegram with count numbers."""
        from app.models.user import User
        user = db.query(User).filter(User.id == user_id).first()
        target_chat_id = user.telegram_chat_id if (user and user.telegram_chat_id) else self.chat_id

        if not self.bot_token or not target_chat_id:
            logger.warning(f"Telegram Bot Token or Chat ID missing for user '{user_id}'. Skipping alert send.")
            return False

        # Check duplicate notification in DB
        existing = db.query(Notification).filter(
            Notification.user_id == user_id,
            Notification.job_id == job.id,
            Notification.channel == "telegram"
        ).first()

        if existing:
            logger.info(f"Notification already sent for job '{job.title}' to user '{user_id}'. Skipping duplicate.")
            return True

        skills_str = ", ".join(match.matched_skills[:5]) if match.matched_skills else "General Tech Stack"
        missing_str = ", ".join(match.missing_skills[:3]) if match.missing_skills else "None"

        count_badge = f"[{current_index} of {total_count}]" if total_count > 1 else ""

        card_html = (
            f"🎯 <b>NEW HIGH MATCH JOB ALERT {count_badge}</b>\n\n"
            f"💼 <b>Title:</b> {job.title}\n"
            f"🏢 <b>Company:</b> {job.company}\n"
            f"📍 <b>Location:</b> {job.location}\n"
            f"⭐ <b>Match Score:</b> <b>{int(match.overall_score)}% ({match.match_grade})</b>\n\n"
            f"💡 <b>AI Reasoning:</b>\n{match.ai_reasoning}\n\n"
            f"✅ <b>Matched Skills:</b> {skills_str}\n"
            f"⚠️ <b>Missing Skills:</b> {missing_str}\n\n"
            f"🔗 <a href='{job.url}'><b>Click Here to Apply on Portal</b></a>"
        )

        sent = await self.send_message(card_html, chat_id=target_chat_id)
        if sent:
            notif = Notification(
                user_id=user_id,
                job_id=job.id,
                match_id=match.id,
                channel="telegram",
                status="sent"
            )
            db.add(notif)
            db.commit()

        return sent

    async def send_daily_digest(self, total_evaluated: int, top_matches: List[Dict[str, Any]]) -> bool:
        """Formats and dispatches a daily job hunt summary digest card."""
        if not top_matches:
            msg = f"📊 <b>DAILY AI JOB HUNT DIGEST</b>\n\nEvaluated {total_evaluated} live postings today. No high-confidence matches found matching your candidate criteria."
            return await self.send_message(msg)

        msg_lines = [
            f"📊 <b>DAILY AI JOB HUNT DIGEST</b>\n",
            f"Found <b>{len(top_matches)} High-Match Openings</b> today!\n"
        ]

        for i, item in enumerate(top_matches[:5], 1):
            msg_lines.append(
                f"{i}. <b>{item['title']}</b> at {item['company']}\n"
                f"   📍 {item['location']} | ⭐ <b>{int(item['overall_score'])}% Match</b>\n"
                f"   🔗 <a href='{item['application_url']}'>Apply Now</a>\n"
            )

        return await self.send_message("\n".join(msg_lines))

telegram_service = TelegramService()
