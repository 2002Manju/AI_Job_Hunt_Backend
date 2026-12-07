import asyncio
import logging
import threading
from typing import Any, Dict, Optional

from app.agents.job_hunt_agent import job_hunt_agent
from app.core.database import SessionLocal


logger = logging.getLogger("ai_job_hunt_backend.scheduled_agent_runner")


class ScheduledAgentRunner:
    """Run the long-lived agent outside the FastAPI request event loop."""

    def __init__(self) -> None:
        self._state_lock = threading.Lock()
        self._running = False
        self._last_result: Optional[Dict[str, Any]] = None

    @property
    def is_running(self) -> bool:
        with self._state_lock:
            return self._running

    @property
    def last_result(self) -> Optional[Dict[str, Any]]:
        with self._state_lock:
            return self._last_result

    def try_start(self) -> bool:
        """Atomically start one worker, or reject an overlapping request."""
        with self._state_lock:
            if self._running:
                return False
            self._running = True

        worker = threading.Thread(
            target=self._run,
            name="scheduled-job-hunt-agent",
            daemon=True,
        )
        try:
            worker.start()
        except Exception:
            with self._state_lock:
                self._running = False
            raise
        return True

    def _run(self) -> None:
        db = SessionLocal()
        try:
            result = asyncio.run(
                job_hunt_agent.run_daily_job_hunt(
                    db=db,
                    trigger_type="scheduler",
                    dry_run=False,
                )
            )
            with self._state_lock:
                self._last_result = result
            logger.info("Scheduled agent worker finished with status '%s'.", result.get("status"))
        except Exception:
            logger.exception("Scheduled agent worker failed unexpectedly.")
            try:
                async def notify_scheduler_failure():
                    from app.models.user import User
                    from app.services.notification_events import emit_notification

                    for candidate in db.query(User).filter(User.telegram_chat_id.is_not(None)).all():
                        await emit_notification(
                            db, candidate.id, "scheduler_failed",
                            f"scheduler_failed:{candidate.id}:{datetime.now(timezone.utc).date().isoformat()}",
                            "The scheduled job search encountered an error. Check the dashboard for run details.",
                            category="scheduler_failures",
                        )

                from datetime import datetime, timezone
                asyncio.run(notify_scheduler_failure())
            except Exception:
                logger.exception("Scheduler failure notifications could not be delivered")
        finally:
            db.close()
            with self._state_lock:
                self._running = False


scheduled_agent_runner = ScheduledAgentRunner()
