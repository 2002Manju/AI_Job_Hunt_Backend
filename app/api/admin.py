import logging
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session
from sqlalchemy import func
from pydantic import BaseModel
from typing import Dict, Any, List, Optional
from datetime import datetime

from app.core.database import get_db
from app.models.user import User
from app.models.resume import Resume
from app.models.candidate_profile import CandidateProfile
from app.models.job import Job
from app.models.job_match import JobMatch
from app.models.job_preference import JobPreference
from app.models.saved_job import SavedJob
from app.models.application import Application
from app.models.agent_run import AgentRun
from app.collectors.registry import job_source_registry

logger = logging.getLogger("ai_job_hunt_backend.admin")

router = APIRouter(prefix="/admin", tags=["admin"])

@router.get("/analytics")
def get_admin_analytics(db: Session = Depends(get_db)):
    """
    System-wide Admin Analytics & User Metrics Dashboard Endpoint.
    Returns global platform statistics, candidate directory analytics, portal counts, and agent runs.
    """
    total_users = db.query(User).count()
    total_resumes = db.query(Resume).count()
    total_jobs = db.query(Job).count()
    total_matches = db.query(JobMatch).count()
    high_matches = db.query(JobMatch).filter(JobMatch.overall_score >= 75.0).count()
    total_saved_jobs = db.query(SavedJob).count()
    total_applications = db.query(Application).count()

    # Portal breakdown counts
    naukri_count = db.query(Job).filter(Job.source_id.ilike("%naukri%")).count()
    linkedin_count = db.query(Job).filter(Job.source_id.ilike("%linkedin%")).count()
    indeed_count = db.query(Job).filter(Job.source_id.ilike("%indeed%")).count()
    foundit_count = db.query(Job).filter(Job.source_id.ilike("%foundit%")).count()
    greenhouse_count = db.query(Job).filter(Job.source_id.ilike("%greenhouse%")).count()
    lever_count = db.query(Job).filter(Job.source_id.ilike("%lever%")).count()
    remotive_count = db.query(Job).filter(Job.source_id.ilike("%remotive%")).count()
    jobicy_count = db.query(Job).filter(Job.source_id.ilike("%jobicy%")).count()

    # Candidate directory details
    users = db.query(User).order_by(User.created_at.desc()).all()
    user_directory = []

    for u in users:
        u_resumes = db.query(Resume).filter(Resume.user_id == u.id).all()
        u_resume_ids = [r.id for r in u_resumes]
        u_profile = db.query(CandidateProfile).filter(CandidateProfile.user_id == u.id).first()
        
        u_matches = db.query(JobMatch).filter(JobMatch.resume_id.in_(u_resume_ids)).order_by(JobMatch.overall_score.desc()).all() if u_resume_ids else []
        u_matches_count = len(u_matches)
        u_saved_count = db.query(SavedJob).filter(SavedJob.user_id == u.id).count()

        u_top_matches_data = []
        for m in u_matches[:6]:
            job = db.query(Job).filter(Job.id == m.job_id).first()
            if job:
                u_top_matches_data.append({
                    "title": job.title,
                    "company": job.company,
                    "location": job.location,
                    "score": m.overall_score,
                    "recommendation": m.recommendation,
                    "url": job.url
                })

        user_directory.append({
            "id": u.id,
            "name": u.name or "Candidate",
            "email": u.email,
            "is_admin": bool(u.is_admin),
            "created_at": u.created_at.isoformat() if u.created_at else None,
            "last_login": u.last_login.isoformat() if u.last_login else (u.created_at.isoformat() if u.created_at else None),
            "resumes_count": len(u_resumes),
            "resume_filenames": [r.filename for r in u_resumes],
            "total_experience_years": u_profile.total_experience_years if u_profile else None,
            "target_roles": u_profile.target_roles if u_profile else [],
            "skills": u_profile.skills if u_profile else [],
            "summary": u_profile.summary if u_profile else None,
            "matches_count": u_matches_count,
            "saved_jobs_count": u_saved_count,
            "api_requests_estimated": u_matches_count * 2,
            "api_quota_limit": u.api_quota_limit or 200,
            "top_matches": u_top_matches_data
        })

    # Recent agent run audit history
    recent_runs = (
        db.query(AgentRun)
        .order_by(AgentRun.started_at.desc())
        .limit(10)
        .all()
    )

    recent_runs_data = []
    for r in recent_runs:
        recent_runs_data.append({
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

    used_requests = total_jobs * 2
    limit_requests = 200
    remaining_requests = max(0, limit_requests - used_requests)

    return {
        "status": "success",
        "system_kpi": {
            "total_users": total_users,
            "total_resumes": total_resumes,
            "total_jobs_pool": total_jobs,
            "total_matches_generated": total_matches,
            "high_matches_75_plus": high_matches,
            "total_saved_jobs": total_saved_jobs,
            "total_applications": total_applications
        },
        "portal_counts": {
            "naukri": naukri_count,
            "linkedin": linkedin_count,
            "indeed": indeed_count,
            "foundit": foundit_count,
            "greenhouse": greenhouse_count,
            "lever": lever_count,
            "remotive": remotive_count,
            "jobicy": jobicy_count
        },
        "api_usage": {
            "rapidapi_calls_used": used_requests,
            "rapidapi_limit": limit_requests,
            "rapidapi_remaining": remaining_requests
        },
        "user_directory": user_directory,
        "recent_agent_runs": recent_runs_data,
        "active_collectors": job_source_registry.list_sources()
    }


@router.delete("/users/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def admin_delete_user(user_id: str, db: Session = Depends(get_db)):
    """Admin endpoint to remove a user and all their associated data."""
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")
    
    db.delete(user)
    db.commit()
    logger.info(f"Admin deleted user '{user.email}' ({user_id})")
    return None


# ---------- Admin User Control Schemas & Endpoints ----------

class AdminResetPasswordRequest(BaseModel):
    new_password: str


class AdminUpdateQuotaRequest(BaseModel):
    api_quota_limit: int


@router.post("/users/{user_id}/reset-password")
def admin_reset_user_password(user_id: str, payload: AdminResetPasswordRequest, db: Session = Depends(get_db)):
    """Admin control endpoint to reset candidate user password."""
    from app.core.security import hash_password
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")
    
    if len(payload.new_password.strip()) < 4:
        raise HTTPException(status_code=400, detail="Password must be at least 4 characters long.")

    user.hashed_password = hash_password(payload.new_password.strip())
    db.commit()
    logger.info(f"Admin reset password for user '{user.email}' ({user.id})")
    return {"status": "success", "message": f"Password successfully reset for candidate {user.email}"}


@router.patch("/users/{user_id}/quota")
def admin_update_user_quota(user_id: str, payload: AdminUpdateQuotaRequest, db: Session = Depends(get_db)):
    """Admin control endpoint to set custom API request limits for candidate account."""
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")
    
    if payload.api_quota_limit < 1:
        raise HTTPException(status_code=400, detail="API quota limit must be at least 1.")

    user.api_quota_limit = payload.api_quota_limit
    db.commit()
    logger.info(f"Admin set API quota limit to {payload.api_quota_limit} for candidate '{user.email}'")
    return {"status": "success", "user_id": user.id, "api_quota_limit": user.api_quota_limit}
