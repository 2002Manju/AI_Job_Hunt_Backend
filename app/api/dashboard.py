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
from app.collectors.date_utils import freshness_cutoff
from app.core.config import settings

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
    # A candidate can only view data tied to their signed-in account.  Never
    # trust a browser-provided user ID to select another candidate.
    if user_id and user_id != current_user.id and not current_user.is_admin:
        from fastapi import HTTPException, status
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You cannot view another candidate's dashboard.",
        )
    target_user_id = user_id if (current_user.is_admin and user_id) else current_user.id

    # Candidate-specific counts
    candidate_resumes = db.query(Resume).filter(Resume.user_id == target_user_id).all()
    user_resume_ids = [r.id for r in candidate_resumes]

    total_resumes = len(candidate_resumes)
    fresh_cutoff = freshness_cutoff(settings.MAX_JOB_AGE_DAYS)
    fresh_jobs = db.query(Job).filter(
        Job.posted_at.isnot(None),
        Job.posted_at >= fresh_cutoff,
    )
    total_jobs = fresh_jobs.count()

    if user_resume_ids:
        total_matches = db.query(JobMatch).join(Job, Job.id == JobMatch.job_id).filter(
            JobMatch.resume_id.in_(user_resume_ids),
            JobMatch.overall_score >= 75.0,
            Job.posted_at.isnot(None),
            Job.posted_at >= fresh_cutoff,
        ).count()
    else:
        total_matches = 0

    total_preferences = db.query(JobPreference).filter(JobPreference.user_id == target_user_id).count()
    total_applications = db.query(SavedJob).filter(SavedJob.user_id == target_user_id).count()

    # Portal breakdown counts (global pool)
    naukri_count = fresh_jobs.filter(Job.source_id.ilike("%naukri%")).count()
    linkedin_count = fresh_jobs.filter(Job.source_id.ilike("%linkedin%")).count()
    indeed_count = fresh_jobs.filter(Job.source_id.ilike("%indeed%") | Job.source_id.ilike("%jsearch%")).count()
    greenhouse_count = fresh_jobs.filter(Job.source_id.ilike("%greenhouse%")).count()
    lever_count = fresh_jobs.filter(Job.source_id.ilike("%lever%")).count()
    wellfound_count = fresh_jobs.filter(Job.source_id.ilike("%wellfound%")).count()
    foundit_count = fresh_jobs.filter(Job.source_id.ilike("%foundit%")).count()
    direct_count = fresh_jobs.filter(Job.source_id.ilike("%bengaluru%") | Job.source_id.ilike("%direct%")).count()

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
                "greenhouse": greenhouse_count,
                "lever": lever_count,
                "wellfound": wellfound_count,
                "foundit": foundit_count,
                "direct": direct_count
            }
        })

    # Fetch candidate-isolated top matches for dashboard widget
    top_matches_data = []
    if user_resume_ids:
        top_matches = (
            db.query(JobMatch)
            .join(Job, Job.id == JobMatch.job_id)
            .filter(
                JobMatch.resume_id.in_(user_resume_ids),
                JobMatch.overall_score >= 70.0,
                Job.posted_at.isnot(None),
                Job.posted_at >= fresh_cutoff,
            )
            .order_by(JobMatch.overall_score.desc())
            .limit(5)
            .all()
        )

        seen_top_jobs = set()
        for match in top_matches:
            job = db.query(Job).filter(Job.id == match.job_id).first()
            resume = db.query(Resume).filter(Resume.id == match.resume_id).first()
            if job:
                job_key = (
                    (job.company or "").casefold().strip(),
                    (job.title or "").casefold().strip(),
                )
                if job_key in seen_top_jobs:
                    continue
                seen_top_jobs.add(job_key)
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

    user = db.query(User).filter(User.id == target_user_id).first()
    raw_usage = (user.portal_usage if user and isinstance(user.portal_usage, dict) else {})
    wellfound_count = fresh_jobs.filter(Job.source_id.ilike("%wellfound%")).count()
    jsearch_used = raw_usage.get("jsearch", min(200, total_jobs * 2))
    naukri_used = raw_usage.get("naukri", min(50, naukri_count))
    linkedin_used = raw_usage.get("linkedin", min(20, linkedin_count))
    wellfound_used = raw_usage.get("wellfound", wellfound_count)

    portal_usage_data = {
        "jsearch": {"name": "JSearch API (Google / Indeed)", "used": jsearch_used, "limit": 200, "free_quota": "200 calls/mo"},
        "naukri": {"name": "Naukri Jobs Scraper API", "used": naukri_used, "limit": 50, "free_quota": "50 calls/mo"},
        "linkedin": {"name": "LinkedIn Job Search API", "used": linkedin_used, "limit": 20, "free_quota": "20 calls/mo"},
        "wellfound": {"name": "Wellfound & Career Pages", "used": wellfound_used, "limit": 9999, "free_quota": "Unlimited Free"}
    }

    used_requests = jsearch_used + naukri_used + linkedin_used
    limit_requests = 270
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
            "greenhouse": greenhouse_count,
            "lever": lever_count,
            "wellfound": wellfound_count,
            "foundit": foundit_count,
            "direct": direct_count
        },
        "portal_usage": portal_usage_data,
        "api_usage": {
            "rapidapi_calls_used": used_requests,
            "rapidapi_limit": limit_requests,
            "rapidapi_remaining": remaining_requests,
            "naukri_api_calls": naukri_used,
            "linkedin_api_calls": linkedin_used,
            "indeed_api_calls": jsearch_used,
            "jsearch_api_calls": jsearch_used,
            "foundit_api_calls": raw_usage.get("foundit", min(10, foundit_count)),
            "wellfound_calls": wellfound_used
        },
        "active_collectors": active_sources,
        "recent_agent_runs": recent_runs_data
    }
