from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session
from sqlalchemy import func, case, or_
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

    # Consolidated conditional aggregation query for total jobs and all portal counts (1 query)
    source_agg = db.query(
        func.count(Job.id).label("total_jobs"),
        func.coalesce(func.sum(case((Job.source_id.ilike("%naukri%"), 1), else_=0)), 0).label("naukri"),
        func.coalesce(func.sum(case((Job.source_id.ilike("%linkedin%"), 1), else_=0)), 0).label("linkedin"),
        func.coalesce(func.sum(case((or_(Job.source_id.ilike("%indeed%"), Job.source_id.ilike("%jsearch%")), 1), else_=0)), 0).label("indeed"),
        func.coalesce(func.sum(case((Job.source_id.ilike("%greenhouse%"), 1), else_=0)), 0).label("greenhouse"),
        func.coalesce(func.sum(case((Job.source_id.ilike("%lever%"), 1), else_=0)), 0).label("lever"),
        func.coalesce(func.sum(case((Job.source_id.ilike("%wellfound%"), 1), else_=0)), 0).label("wellfound"),
        func.coalesce(func.sum(case((Job.source_id.ilike("%foundit%"), 1), else_=0)), 0).label("foundit"),
        func.coalesce(func.sum(case((or_(Job.source_id.ilike("%bengaluru%"), Job.source_id.ilike("%direct%")), 1), else_=0)), 0).label("direct"),
    ).filter(
        Job.posted_at.isnot(None),
        Job.posted_at >= fresh_cutoff,
    ).one()

    total_jobs = int(source_agg.total_jobs or 0)
    naukri_count = int(source_agg.naukri or 0)
    linkedin_count = int(source_agg.linkedin or 0)
    indeed_count = int(source_agg.indeed or 0)
    greenhouse_count = int(source_agg.greenhouse or 0)
    lever_count = int(source_agg.lever or 0)
    wellfound_count = int(source_agg.wellfound or 0)
    foundit_count = int(source_agg.foundit or 0)
    direct_count = int(source_agg.direct or 0)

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

    # Fetch candidate-isolated top matches with joined Job and outer-joined Resume in a single query
    top_matches_data = []
    if user_resume_ids:
        top_matches_query = (
            db.query(JobMatch, Job, Resume)
            .join(Job, Job.id == JobMatch.job_id)
            .outerjoin(Resume, Resume.id == JobMatch.resume_id)
            .filter(
                JobMatch.resume_id.in_(user_resume_ids),
                JobMatch.overall_score >= 70.0,
                Job.posted_at.isnot(None),
                Job.posted_at >= fresh_cutoff,
            )
            .order_by(JobMatch.overall_score.desc())
            .limit(10)
            .all()
        )

        seen_top_jobs = set()
        for match, job, resume in top_matches_query:
            if len(top_matches_data) >= 5:
                break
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
                        "application_url": job.url,
                    },
                })

    kpi = {
        "total_resumes": total_resumes,
        "total_jobs": total_jobs,
        "high_matches": total_matches,
        "active_preferences": total_preferences,
        "total_applications": total_applications
    }

    # Reuse authenticated current_user if viewing own dashboard; avoid redundant query
    if target_user_id == current_user.id:
        user = current_user
    else:
        user = db.query(User).filter(User.id == target_user_id).first()

    raw_usage = (user.portal_usage if user and isinstance(user.portal_usage, dict) else {})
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
