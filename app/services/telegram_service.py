import httpx
import logging
import ipaddress
from typing import Optional, List, Dict, Any
from urllib.parse import quote_plus, urlparse
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.notification import Notification
from app.models.job import Job
from app.models.job_match import JobMatch

logger = logging.getLogger("ai_job_hunt_backend.services.telegram")


def resolve_application_url(job: Job) -> str:
    """Return a public HTTP(S) application URL suitable for Telegram clients."""
    application_url = (job.url or "").strip()
    parsed_url = urlparse(application_url)
    hostname = (parsed_url.hostname or "").lower()
    host_is_public = bool(hostname) and hostname not in {"localhost", "localhost.localdomain"}
    try:
        host_is_public = host_is_public and ipaddress.ip_address(hostname).is_global
    except ValueError:
        pass
    if parsed_url.scheme in {"http", "https"} and host_is_public:
        return application_url

    search_terms = quote_plus(f"{job.company} {job.title} {job.location or ''} jobs")
    return f"https://www.google.com/search?q={search_terms}"


class TelegramService:
    """Service for dispatching Telegram Bot notifications and daily job digests."""

    def __init__(self, bot_token: Optional[str] = None, chat_id: Optional[str] = None):
        self.bot_token = bot_token or settings.TELEGRAM_BOT_TOKEN
        self.chat_id = chat_id or settings.TELEGRAM_CHAT_ID
        self.enabled = settings.TELEGRAM_NOTIFICATIONS_ENABLED and bool(self.bot_token and self.chat_id)

    def _get_api_url(self) -> str:
        return f"https://api.telegram.org/bot{self.bot_token}/sendMessage"

    async def send_message(
        self,
        text: str,
        parse_mode: str = "HTML",
        chat_id: Optional[str] = None,
        reply_markup: Optional[Dict[str, Any]] = None,
    ) -> bool:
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
                if reply_markup:
                    payload["reply_markup"] = reply_markup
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

        # Check duplicate notification in DB by job_id OR by matching (company, title)
        existing = db.query(Notification).join(Job, Notification.job_id == Job.id).filter(
            Notification.user_id == user_id,
            Notification.channel == "telegram",
            (
                (Notification.job_id == job.id) |
                (
                    (func.lower(func.trim(Job.company)) == (job.company or "").casefold().strip())
                    & (func.lower(func.trim(Job.title)) == (job.title or "").casefold().strip())
                )
            )
        ).first()

        if existing:
            logger.info(f"Notification already sent for job '{job.title}' at '{job.company}' to user '{user_id}'. Skipping duplicate.")
            return False

        skills_str = ", ".join(match.matched_skills[:5]) if match.matched_skills else "General Tech Stack"
        missing_str = ", ".join(match.missing_skills[:3]) if match.missing_skills else "None"

        count_badge = f"[{current_index} of {total_count}]" if total_count > 1 else ""

        raw_src = (job.source_id or "").lower()
        if "naukri" in raw_src:
            portal_name = "Naukri.com"
            portal_emoji = "💼"
        elif "linkedin" in raw_src:
            portal_name = "LinkedIn"
            portal_emoji = "🔷"
        elif "indeed" in raw_src:
            portal_name = "Indeed"
            portal_emoji = "🔍"
        elif "foundit" in raw_src:
            portal_name = "Foundit"
            portal_emoji = "🌐"
        elif "greenhouse" in raw_src:
            portal_name = "Greenhouse"
            portal_emoji = "🌱"
        elif "lever" in raw_src:
            portal_name = "Lever"
            portal_emoji = "⚡"
        elif "remotive" in raw_src:
            portal_name = "Remotive"
            portal_emoji = "✈️"
        elif "jobicy" in raw_src:
            portal_name = "Jobicy"
            portal_emoji = "💻"
        else:
            portal_name = f"{job.company} Career Portal"
            portal_emoji = "🏢"

        # Telegram clients cannot open a localhost URL from the deployed bot.
        # Prefer the employer's public application URL and provide a safe search fallback.
        application_url = resolve_application_url(job)
        tracking_apply_url = application_url

        salary_line = ""
        if getattr(job, "salary_range", None):
            salary_line = f"\n💰 <b>Salary:</b> {job.salary_range}"
        elif getattr(job, "salary_min", None) or getattr(job, "salary_max", None):
            min_val = getattr(job, "salary_min", 0) or 0
            max_val = getattr(job, "salary_max", 0) or 0
            salary_min_l = round(min_val / 100000, 1)
            salary_max_l = round(max_val / 100000, 1)
            if salary_min_l > 0 and salary_max_l > 0:
                salary_line = f"\n💰 <b>Salary:</b> ₹{salary_min_l}L – ₹{salary_max_l}L PA"
            elif salary_max_l > 0:
                salary_line = f"\n💰 <b>Salary:</b> Up to ₹{salary_max_l}L PA"
            elif salary_min_l > 0:
                salary_line = f"\n💰 <b>Salary:</b> ₹{salary_min_l}L+ PA"

        card_html = (
            f"🎯 <b>NEW HIGH MATCH JOB ALERT {count_badge}</b>\n"
            f"{portal_emoji} <b>Source Portal:</b> <b>[{portal_name}]</b>\n\n"
            f"💼 <b>Title:</b> {job.title}\n"
            f"🏢 <b>Company:</b> {job.company}\n"
            f"📍 <b>Location:</b> {job.location}\n"
            f"⭐ <b>Match Score:</b> <b>{int(match.overall_score)}% ({match.match_grade})</b>\n\n"
            f"💡 <b>AI Reasoning:</b>\n{match.ai_reasoning}\n\n"
            f"✅ <b>Matched Skills:</b> {skills_str}\n"
            f"⚠️ <b>Missing Skills:</b> {missing_str}\n"
            f"{salary_line}\n\n"
            f"🔗 <a href='{tracking_apply_url}'><b>Click Here to Apply on {portal_name}</b></a>"
        )

        apply_button = {
            "inline_keyboard": [[
                {"text": f"Apply on {portal_name}", "url": application_url}
            ]]
        }
        sent = await self.send_message(
            card_html,
            chat_id=target_chat_id,
            reply_markup=apply_button,
        )
        if not sent and target_chat_id != self.chat_id:
            logger.info("User-specific Telegram chat_id failed. Retrying with default TELEGRAM_CHAT_ID fallback...")
            sent = await self.send_message(
                card_html,
                chat_id=self.chat_id,
                reply_markup=apply_button,
            )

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

    async def send_daily_digest_old(self, total_evaluated: int, top_matches: List[Dict[str, Any]]) -> bool:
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

    async def send_daily_digest(
        self,
        user_id: str,
        stats: dict,
        top_jobs: list,
        skill_gaps: list,
        db
    ) -> bool:
        """
        Sends a formatted Daily Job Hunt Digest card to Telegram at end of day.
        stats: dict with keys: new_jobs, high_matches, disqualified_exp, disqualified_location
        top_jobs: list of (job_title, company, score) tuples
        skill_gaps: list of (skill_name, count) tuples — skills you're missing most
        """
        from app.models.user import User
        from datetime import datetime
        import pytz

        user = db.query(User).filter(User.id == user_id).first()
        target_chat_id = user.telegram_chat_id if (user and user.telegram_chat_id) else self.chat_id

        if not self.bot_token or not target_chat_id:
            return False

        now_ist = datetime.now(pytz.timezone('Asia/Kolkata'))
        date_str = now_ist.strftime("%B %d, %Y")

        top_jobs_lines = ""
        for i, (title, company, score) in enumerate(top_jobs[:3], 1):
            top_jobs_lines += f"  {i}. {company} — {title} ({score}%)\n"

        skill_gap_lines = ""
        for skill, count in skill_gaps[:5]:
            skill_gap_lines += f"  • {skill} (needed in {count} jobs)\n"

        digest_html = (
            f"📊 <b>DAILY JOB HUNT DIGEST</b>\n"
            f"📅 {date_str}\n"
            f"{'─' * 28}\n\n"
            f"🟢 <b>New Jobs Scanned Today:</b> {stats.get('new_jobs', 0)}\n"
            f"⭐ <b>High Matches (≥80%):</b> {stats.get('high_matches', 0)} jobs\n"
            f"❌ <b>Disqualified (Experience):</b> {stats.get('disqualified_exp', 0)} jobs\n"
            f"📍 <b>Disqualified (Location):</b> {stats.get('disqualified_location', 0)} jobs\n\n"
        )

        if top_jobs_lines:
            digest_html += f"🏆 <b>Today's Top Matches:</b>\n{top_jobs_lines}\n"

        if skill_gap_lines:
            digest_html += f"📚 <b>Skills You're Missing Most:</b>\n{skill_gap_lines}\n"

        digest_html += f"🌅 <b>Next sync:</b> Tomorrow 8:00 AM IST"

        return await self.send_message(digest_html, chat_id=target_chat_id)

    async def send_cover_letter(
        self,
        user_id: str,
        job: Job,
        cover_letter_text: str,
        db
    ) -> bool:
        """Sends a formatted cover letter to Telegram as a follow-up to an EXCELLENT job alert."""
        from app.models.user import User
        user = db.query(User).filter(User.id == user_id).first()
        target_chat_id = user.telegram_chat_id if (user and user.telegram_chat_id) else self.chat_id

        if not self.bot_token or not target_chat_id:
            return False

        card_html = (
            f"📝 <b>AUTO-GENERATED COVER LETTER</b>\n"
            f"🏢 <b>For:</b> {job.title} at {job.company}\n"
            f"{chr(8212) * 28}\n\n"
            f"{cover_letter_text}\n\n"
            f"<i>✏️ Tip: Copy, personalise slightly, and paste into the application form!</i>"
        )

        return await self.send_message(card_html, chat_id=target_chat_id)

telegram_service = TelegramService()
