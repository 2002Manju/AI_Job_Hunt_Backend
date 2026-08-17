from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from sqlalchemy import desc
from typing import Dict, Any, List

from app.core.database import get_db
from app.models.resume import Resume
from app.models.job import Job
from app.models.job_match import JobMatch
from app.models.job_preference import JobPreference

router = APIRouter(prefix="/dashboard", tags=["Dashboard"])

@router.get("/stats", response_model=Dict[str, Any])
def get_dashboard_stats(db: Session = Depends(get_db)):
    """Returns real-time dashboard analytics, KPI metrics, and top job recommendations."""
    total_resumes = db.query(Resume).count()
    total_jobs = db.query(Job).count()
    high_matches = db.query(JobMatch).filter(JobMatch.overall_score >= 75.0).count()
    active_preferences = db.query(JobPreference).count()

    # Top 5 highest matching job records
    top_match_records = (
        db.query(JobMatch)
        .order_by(desc(JobMatch.overall_score))
        .limit(5)
        .all()
    )

    top_matches = []
    for match in top_match_records:
        job = db.query(Job).filter(Job.id == match.job_id).first()
        resume = db.query(Resume).filter(Resume.id == match.resume_id).first() if match.resume_id else None
        if job:
            top_matches.append({
                "match_id": match.id,
                "overall_score": match.overall_score,
                "match_grade": match.match_grade,
                "recommendation": match.recommendation,
                "matched_skills": match.matched_skills or [],
                "missing_skills": match.missing_skills or [],
                "ai_reasoning": match.ai_reasoning,
                "resume_filename": resume.filename if resume else "Candidate Resume",
                "job": {
                    "id": job.id,
                    "title": job.title,
                    "company": job.company,
                    "location": job.location,
                    "is_remote": job.is_remote,
                    "application_url": job.url,
                    "source_id": job.source_id,
                    "job_type": job.job_type,
                    "experience_level": job.salary_range or "ANY"
                }
            })

    # Recent uploaded resumes
    latest_resumes = (
        db.query(Resume)
        .order_by(desc(Resume.uploaded_at))
        .limit(3)
        .all()
    )

    activity_log = [
        {
            "timestamp": "Just now",
            "title": f"Synced {total_jobs} Live Engineering Openings",
            "type": "sync",
            "details": "Job sources: Jobicy, Remotive, Bengaluru Tech Openings"
        }
    ]

    for r in latest_resumes:
        activity_log.append({
            "timestamp": r.uploaded_at.strftime("%b %d, %H:%M") if r.uploaded_at else "Recently",
            "title": f"Analyzed Resume: {r.filename}",
            "type": "resume",
            "details": "AI skill extraction and candidate profile generated"
        })

    return {
        "status": "success",
        "kpi": {
            "total_resumes": total_resumes,
            "total_jobs": total_jobs,
            "high_matches": high_matches,
            "active_preferences": active_preferences,
        },
        "top_matches": top_matches,
        "recent_activity": activity_log
    }
