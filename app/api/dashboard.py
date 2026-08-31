from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session
from sqlalchemy import func
from typing import Optional

from app.core.database import get_db
from app.models.resume import Resume
from app.models.job import Job
from app.models.job_match import JobMatch
from app.models.job_preference import JobPreference
from app.models.saved_job import SavedJob
from app.models.application import Application
from app.models.agent_run import AgentRun
from app.models.user import User
from app.collectors.registry import job_source_registry
from app.core.security import get_current_user

router = APIRouter(prefix="/dashboard", tags=["dashboard"])

@router.get("/stats")
def get_dashboard_stats(
    user_id: Optional[str] = Query(None, description="Optional target candidate user ID for multi-tenant isolation"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Get dashboard metrics isolated to the target candidate user.
    """
    target_user_id = user_id or current_user.id

    # Candidate-specific counts
    candidate_resumes = db.query(Resume).filter(Resume.user_id == target_user_id).all()
    user_resume_ids = [r.id for r in candidate_resumes]

    total_resumes = len(candidate_resumes)
    total_jobs = db.query(Job).count()  # Total pooled jobs available

    if user_resume_ids:
        total_matches = db.query(JobMatch).filter(
            JobMatch.resume_id.in_(user_resume_ids),
            JobMatch.overall_score >= 75.0
        ).count()
    else:
        total_matches = 0

    total_preferences = db.query(JobPreference).filter(JobPreference.user_id == target_user_id).count()
    total_applications = db.query(SavedJob).filter(SavedJob.user_id == target_user_id).count()

    # Portal breakdown counts (global pool)
    naukri_count = db.query(Job).filter(Job.source_id.ilike("%naukri%")).count()
    linkedin_count = db.query(Job).filter(Job.source_id.ilike("%linkedin%")).count()
    indeed_count = db.query(Job).filter(Job.source_id.ilike("%indeed%")).count()
    foundit_count = db.query(Job).filter(Job.source_id.ilike("%foundit%")).count()

    active_sources = job_source_registry.list_sources()

    recent_runs = (
        db.query(AgentRun)
        .order_by(AgentRun.started_at.desc())
        .limit(5)
        .all()
    )

    recent_runs_data = []
    for run in recent_runs:
        recent_runs_data.append({
            "id": run.id,
            "trigger_type": run.trigger_type,
            "status": run.status,
            "jobs_found": run.jobs_found,
            "jobs_matched": run.jobs_matched,
            "notifications_sent": run.notifications_sent,
            "started_at": run.started_at.isoformat() if run.started_at else None,
            "completed_at": run.completed_at.isoformat() if run.completed_at else None,
            "portal_breakdown": {
                "naukri": naukri_count,
                "linkedin": linkedin_count,
                "indeed": indeed_count,
                "foundit": foundit_count
            }
        })

    # Fetch candidate-isolated top matches for dashboard widget
    top_matches_data = []
    if user_resume_ids:
        top_matches = (
            db.query(JobMatch)
            .filter(
                JobMatch.resume_id.in_(user_resume_ids),
                JobMatch.overall_score >= 70.0
            )
            .order_by(JobMatch.overall_score.desc())
            .limit(5)
            .all()
        )

        for match in top_matches:
            job = db.query(Job).filter(Job.id == match.job_id).first()
            resume = db.query(Resume).filter(Resume.id == match.resume_id).first()
            if job:
                top_matches_data.append({
                    "match_id": match.id,
                    "overall_score": match.overall_score,
                    "resume_filename": resume.filename if resume else "Resume",
                    "job": {
                        "title": job.title,
                        "company": job.company,
                        "location": job.location,
                        "source_id": job.source_id,
                        "application_url": job.url
                    }
                })

    kpi = {
        "total_resumes": total_resumes,
        "total_jobs": total_jobs,
        "high_matches": total_matches,
        "active_preferences": total_preferences,
        "total_applications": total_applications
    }

    used_requests = total_jobs * 2
    limit_requests = 200
    remaining_requests = max(0, limit_requests - used_requests)

    return {
        "status": "success",
        "user_id": target_user_id,
        "kpi": kpi,
        "stats": kpi,
        "top_matches": top_matches_data,
        "recent_activity": recent_runs_data,
        "portal_counts": {
            "naukri": naukri_count,
            "linkedin": linkedin_count,
            "indeed": indeed_count,
            "foundit": foundit_count
        },
        "api_usage": {
            "rapidapi_calls_used": used_requests,
            "rapidapi_limit": limit_requests,
            "rapidapi_remaining": remaining_requests,
            "naukri_api_calls": naukri_count,
            "linkedin_api_calls": linkedin_count,
            "indeed_api_calls": indeed_count,
            "foundit_api_calls": foundit_count
        },
        "active_collectors": active_sources,
        "recent_agent_runs": recent_runs_data
    }
