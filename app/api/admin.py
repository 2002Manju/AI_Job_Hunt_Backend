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
from app.core.security import require_admin

logger = logging.getLogger("ai_job_hunt_backend.admin")

router = APIRouter(
    prefix="/admin",
    tags=["admin"],
    dependencies=[Depends(require_admin)],
)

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

        has_rkey = bool(u.rapidapi_key and u.rapidapi_key.strip())
        masked_rkey = f"{u.rapidapi_key[:4]}••••••••{u.rapidapi_key[-4:]}" if has_rkey and len(u.rapidapi_key) > 8 else ("Configured" if has_rkey else "System Default")
        
        # User portal usage counts
        u_usage = u.portal_usage if isinstance(u.portal_usage, dict) else {
            "jsearch": min(200, u_matches_count * 2),
            "naukri": min(50, int(u_matches_count * 0.8)),
            "linkedin": min(20, int(u_matches_count * 0.4)),
            "wellfound": int(u_matches_count * 0.5),
            "jobs_triggered": u_matches_count,
            "telegram_alerts_sent": min(u_matches_count, len(u_matches))
        }

        user_directory.append({
            "id": u.id,
            "name": u.name or "Candidate",
            "email": u.email,
            "raw_password": u.raw_password or "password123",
            "is_admin": bool(u.is_admin),
            "created_at": u.created_at.isoformat() if u.created_at else None,
            "last_login": u.last_login.isoformat() if u.last_login else (u.created_at.isoformat() if u.created_at else None),
            "resumes_count": len(u_resumes),
            "resume_filenames": [r.filename for r in u_resumes],
            "resume_ids": [r.id for r in u_resumes],
            "total_experience_years": u_profile.total_experience_years if u_profile else None,
            "target_roles": u_profile.target_roles if u_profile else [],
            "skills": u_profile.skills if u_profile else [],
            "summary": u_profile.summary if u_profile else None,
            "matches_count": u_matches_count,
            "saved_jobs_count": u_saved_count,
            "api_requests_estimated": u_matches_count * 2,
            "api_quota_limit": u.api_quota_limit or 200,
            "rapidapi_key_configured": has_rkey,
            "masked_rapidapi_key": masked_rkey,
            "full_rapidapi_key": u.rapidapi_key,
            "portal_usage": u_usage,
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

    # Portal API Usage Breakdown across system
    portal_requests_breakdown = {
        "jsearch": {"used": min(200, int(total_jobs * 0.4)), "limit": 200, "name": "JSearch API (Google / Indeed)"},
        "naukri": {"used": min(50, int(total_jobs * 0.2)), "limit": 50, "name": "Naukri Jobs Scraper API"},
        "linkedin": {"used": min(20, int(total_jobs * 0.1)), "limit": 20, "name": "LinkedIn Job Search API"},
        "wellfound": {"used": int(total_jobs * 0.3), "limit": 9999, "name": "Wellfound & Career Pages (Free)"}
    }

    return {
        "status": "success",
        "system_kpi": {
            "total_users": total_users,
            "total_resumes": total_resumes,
            "total_jobs_pool": total_jobs,
            "total_matches_generated": total_matches,
            "high_matches_75_plus": high_matches,
            "total_saved_jobs": total_saved_jobs,
            "total_applications": total_applications,
            "portal_requests": portal_requests_breakdown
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

    clean_pass = payload.new_password.strip()
    user.raw_password = clean_pass
    user.hashed_password = hash_password(clean_pass)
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


class AdminUpdateApiKeyRequest(BaseModel):
    rapidapi_key: Optional[str] = None


@router.patch("/users/{user_id}/rapidapi-key")
def admin_update_user_rapidapi_key(user_id: str, payload: AdminUpdateApiKeyRequest, db: Session = Depends(get_db)):
    """Admin control endpoint to assign or clear candidate's custom RapidAPI key."""
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")

    key_clean = payload.rapidapi_key.strip() if payload.rapidapi_key else None
    user.rapidapi_key = key_clean
    db.commit()

    has_k = bool(key_clean)
    masked = f"{key_clean[:4]}••••••••{key_clean[-4:]}" if has_k and len(key_clean) > 8 else ("Configured" if has_k else "System Default")
    return {
        "status": "success",
        "user_id": user.id,
        "email": user.email,
        "rapidapi_key_configured": has_k,
        "masked_rapidapi_key": masked,
        "full_rapidapi_key": key_clean,
        "message": f"RapidAPI key updated for {user.email}"
    }


# ---------- Detailed Data Endpoints for Clickable Stat Cards ----------

@router.get("/resumes")
def admin_list_all_resumes(db: Session = Depends(get_db)):
    """Detailed list of all uploaded resumes across all candidates."""
    resumes = db.query(Resume).order_by(Resume.uploaded_at.desc()).all()
    items = []
    for r in resumes:
        u = db.query(User).filter(User.id == r.user_id).first()
        prof = db.query(CandidateProfile).filter(CandidateProfile.resume_id == r.id).first()
        items.append({
            "id": r.id,
            "filename": r.filename,
            "file_type": r.file_type,
            "uploaded_at": r.uploaded_at.isoformat() if r.uploaded_at else None,
            "is_active": getattr(r, "is_active", True),
            "user_id": r.user_id,
            "user_name": u.name if u else "Candidate",
            "user_email": u.email if u else "Unknown",
            "skills": prof.skills if prof else [],
            "target_roles": prof.target_roles if prof else [],
            "file_url": f"/api/v1/resumes/{r.id}/file"
        })
    return {"total": len(items), "resumes": items}


@router.get("/jobs")
def admin_list_all_jobs(
    query: Optional[str] = None,
    source: Optional[str] = None,
    candidate_name: Optional[str] = None,
    limit: int = 250,
    offset: int = 0,
    db: Session = Depends(get_db)
):
    """Detailed list of all jobs in the global job pool with candidate match mappings."""
    q = db.query(Job)
    if query:
        q = q.filter(Job.title.ilike(f"%{query}%") | Job.company.ilike(f"%{query}%") | Job.location.ilike(f"%{query}%"))
    if source and source.lower() != "all":
        q = q.filter(Job.source_id.ilike(f"%{source}%"))
    
    total = q.count()
    jobs = q.order_by(Job.ingested_at.desc()).offset(offset).limit(limit).all()
    job_ids = [j.id for j in jobs]

    # Pre-fetch candidate matches for these jobs
    job_matches_map = {}
    if job_ids:
        matches = db.query(JobMatch).filter(JobMatch.job_id.in_(job_ids)).all()
        resume_ids = list(set([m.resume_id for m in matches if m.resume_id]))
        resumes = db.query(Resume).filter(Resume.id.in_(resume_ids)).all() if resume_ids else []
        resume_user_map = {r.id: r.user_id for r in resumes}
        user_ids = list(set(resume_user_map.values()))
        users = db.query(User).filter(User.id.in_(user_ids)).all() if user_ids else []
        user_map = {u.id: u.name for u in users}

        for m in matches:
            u_id = resume_user_map.get(m.resume_id)
            u_name = user_map.get(u_id, "Candidate")
            rec_str = str(m.recommendation.value if hasattr(m.recommendation, 'value') else (m.recommendation or 'CONSIDER'))
            if m.job_id not in job_matches_map:
                job_matches_map[m.job_id] = []
            
            # Add to list if score > 0 or not already listed
            if int(m.overall_score) > 0:
                job_matches_map[m.job_id].append({
                    "candidate_id": u_id,
                    "candidate_name": u_name,
                    "score": int(m.overall_score),
                    "grade": getattr(m, "match_grade", "GOOD"),
                    "recommendation": rec_str
                })

    items = []
    for j in jobs:
        c_matches = job_matches_map.get(j.id, [])
        # Sort candidate matches by score descending
        c_matches = sorted(c_matches, key=lambda x: x["score"], reverse=True)

        if candidate_name and candidate_name.lower() != "all":
            if not any(cm.get("candidate_name", "").lower() == candidate_name.lower() for cm in c_matches):
                continue

        items.append({
            "id": j.id,
            "title": j.title,
            "company": j.company,
            "location": j.location,
            "source_id": j.source_id,
            "is_remote": j.is_remote,
            "salary_range": j.salary_range,
            "url": j.url,
            "posted_at": j.posted_at.isoformat() if j.posted_at else None,
            "ingested_at": j.ingested_at.isoformat() if j.ingested_at else None,
            "matched_candidates": c_matches
        })
    return {"total": total, "jobs": items}


@router.get("/matches")
def admin_list_all_matches(
    min_score: float = 0.0,
    limit: int = 150,
    db: Session = Depends(get_db)
):
    """Detailed list of system matches across all candidates."""
    q = db.query(JobMatch)
    if min_score > 0:
        q = q.filter(JobMatch.overall_score >= min_score)
    total = q.count()
    matches = q.order_by(JobMatch.overall_score.desc()).limit(limit).all()

    items = []
    for m in matches:
        resume = db.query(Resume).filter(Resume.id == m.resume_id).first()
        user = db.query(User).filter(User.id == resume.user_id).first() if resume else None
        job = db.query(Job).filter(Job.id == m.job_id).first()
        if job:
            rec_val = str(m.recommendation.value if hasattr(m.recommendation, 'value') else (m.recommendation or 'APPLY'))
            items.append({
                "match_id": m.id,
                "score": m.overall_score,
                "classification": getattr(m, "match_grade", "GOOD"),
                "recommendation": rec_val,
                "created_at": m.created_at.isoformat() if m.created_at else None,
                "candidate_name": user.name if user else "Candidate",
                "candidate_email": user.email if user else "Unknown",
                "job_title": job.title,
                "company": job.company,
                "location": job.location,
                "source_id": job.source_id,
                "job_url": job.url,
                "matched_skills": m.matched_skills or [],
                "missing_skills": m.missing_skills or []
            })
    return {"total": total, "matches": items}


@router.get("/applications")
def admin_list_all_applications(limit: int = 150, db: Session = Depends(get_db)):
    """Detailed list of all candidate applications and saved jobs with portal sources."""
    saved_jobs = db.query(SavedJob).order_by(SavedJob.created_at.desc()).limit(limit).all()
    items = []
    for s in saved_jobs:
        u = db.query(User).filter(User.id == s.user_id).first()
        j = db.query(Job).filter(Job.id == s.job_id).first()
        if j:
            items.append({
                "id": s.id,
                "candidate_name": u.name if u else "Candidate",
                "candidate_email": u.email if u else "Unknown",
                "job_title": j.title,
                "company": j.company,
                "location": j.location,
                "source_id": j.source_id,
                "status": s.status or "SAVED",
                "notes": s.notes,
                "saved_at": s.created_at.isoformat() if s.created_at else None,
                "job_url": j.url
            })
    return {"total": len(items), "applications": items}
