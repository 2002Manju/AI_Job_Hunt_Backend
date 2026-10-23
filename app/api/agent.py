from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session
from sqlalchemy import desc
from typing import Dict, Any, List, Optional

from app.core.database import get_db
from app.agents.job_hunt_agent import job_hunt_agent
from app.models.agent_run import AgentRun
from app.models.user import User
from app.core.security import require_admin, require_scheduler_secret
from app.services.scheduled_agent_runner import scheduled_agent_runner

router = APIRouter(prefix="/agent", tags=["Autonomous Agent"])

@router.post("/run", response_model=Dict[str, Any])
async def trigger_agent_run(
    dry_run: bool = Query(False, description="Set True to skip sending Telegram alerts"),
    trigger_type: str = Query("manual", description="Trigger source: manual, cron, scheduler"),
    db: Session = Depends(get_db),
    admin_user: User = Depends(require_admin),
):
    """Triggers end-to-end autonomous Job Hunt Agent execution (Fetch -> Ingest -> Match -> Notify -> Audit)."""
    res = await job_hunt_agent.run_daily_job_hunt(db=db, trigger_type=trigger_type, dry_run=dry_run)
    return res


@router.post(
    "/scheduled-run",
    response_model=Dict[str, Any],
    status_code=status.HTTP_202_ACCEPTED,
)
async def trigger_scheduled_agent_run(
    _: None = Depends(require_scheduler_secret),
):
    """Queue an authenticated scheduler run without blocking web health checks."""
    if not scheduled_agent_runner.try_start():
        return {
            "status": "skipped",
            "reason": "agent_run_already_in_progress",
        }
    return {
        "status": "accepted",
        "message": "Scheduled agent run started in the background.",
    }

@router.get("/history", response_model=Dict[str, Any])
def get_agent_history(
    db: Session = Depends(get_db),
    admin_user: User = Depends(require_admin),
):
    """Retrieves recent autonomous agent run audit history logs."""
    runs = (
        db.query(AgentRun)
        .order_by(desc(AgentRun.started_at))
        .limit(20)
        .all()
    )

    items = []
    for r in runs:
        items.append({
            "id": r.id,
            "trigger_type": r.trigger_type,
            "status": r.status,
            "jobs_found": r.jobs_found,
            "jobs_matched": r.jobs_matched,
            "notifications_sent": r.notifications_sent,
            "started_at": r.started_at.isoformat() if r.started_at else None,
            "completed_at": r.completed_at.isoformat() if r.completed_at else None,
            "error_log": r.error_log
        })

    return {
        "status": "success",
        "total": len(items),
        "items": items
    }
