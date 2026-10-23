import logging
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session
from typing import Optional, List

from app.core.database import get_db
from app.models.job_match import JobMatch
from app.models.candidate_profile import CandidateProfile
from app.models.job import Job
from app.models.resume import Resume
from app.models.job_preference import JobPreference
from app.schemas.job_match import JobMatchResponse, JobMatchListResponse, ScoreBreakdown
from app.schemas.job import NormalizedJob
from app.services.matching.engine import matching_engine
from app.models.user import User
from app.core.security import get_current_user
from app.collectors.date_utils import freshness_cutoff
from app.core.config import settings

logger = logging.getLogger("ai_job_hunt_backend.matching.api")

router = APIRouter(prefix="/matching", tags=["matching"])

@router.post("/calculate/{resume_id}", status_code=status.HTTP_200_OK)
async def calculate_job_matches_for_resume(
    resume_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Run AI job matching engine for a specific resume against all ingested jobs."""
    try:
        resume = db.query(Resume).filter(
            Resume.id == resume_id,
            Resume.user_id == current_user.id,
        ).first()
        if not resume:
            raise HTTPException(status_code=404, detail="Resume not found.")
        result = await matching_engine.match_resume(resume_id, db)
        return result
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Job matching calculation error for resume '{resume_id}': {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Internal job matching error: {str(e)}")

@router.get("/results/{resume_id}", response_model=JobMatchListResponse)
async def get_job_matches_for_resume(
    resume_id: str,
    min_score: Optional[int] = Query(default=None, ge=0, le=100, description="Minimum match score filter"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Get job matches for a specific resume sorted by match score descending."""
    resume = db.query(Resume).filter(
        Resume.id == resume_id,
        Resume.user_id == current_user.id,
    ).first()
    if not resume:
        raise HTTPException(status_code=404, detail="Resume not found.")

    profile = db.query(CandidateProfile).filter(CandidateProfile.resume_id == resume_id).first()

    # Always ensure matches are calculated for this resume if missing
    existing_count = 0
    if profile:
        existing_count = db.query(JobMatch).filter(
            (JobMatch.resume_id == resume_id) | (JobMatch.candidate_profile_id == profile.id)
        ).count()

    if existing_count == 0 or not profile:
        try:
            await matching_engine.match_resume(resume_id, db)
            profile = db.query(CandidateProfile).filter(CandidateProfile.resume_id == resume_id).first()
        except Exception as e:
            logger.warning(f"Auto-matching error for resume '{resume_id}': {e}")

    if not profile:
        return JobMatchListResponse(total=0, resume_id=resume_id, items=[])

    # Get threshold from preferences if not explicitly supplied
    if min_score is None:
        pref = db.query(JobPreference).filter(
            JobPreference.user_id == resume.user_id,
            JobPreference.resume_id == resume_id
        ).first()
        if not pref:
            pref = db.query(JobPreference).filter(JobPreference.user_id == resume.user_id).first()
        min_score = pref.min_match_score if (pref and pref.min_match_score is not None) else 50

    matches = db.query(JobMatch).join(Job, Job.id == JobMatch.job_id).filter(
        (JobMatch.resume_id == resume_id) | (JobMatch.candidate_profile_id == profile.id),
        JobMatch.overall_score >= float(min_score),
        JobMatch.recommendation != "SKIP",
        Job.posted_at.isnot(None),
        Job.posted_at >= freshness_cutoff(settings.MAX_JOB_AGE_DAYS),
    ).order_by(JobMatch.overall_score.desc()).all()

    items = []
    seen_job_keys = set()
    for m in matches:
        job = db.query(Job).filter(Job.id == m.job_id).first()
        if not job:
            continue
        job_key = (
            (job.company or "").casefold().strip(),
            (job.title or "").casefold().strip(),
        )
        if job_key in seen_job_keys:
            continue
        seen_job_keys.add(job_key)

        breakdown = ScoreBreakdown(
            technical_skill_score=m.skill_score or 0.0,
            role_score=m.role_score or 0.0,
            experience_score=m.experience_score or 0.0,
            seniority_score=m.seniority_score or 0.0,
            location_score=m.location_score or 0.0,
            domain_score=m.domain_score or 0.0,
            education_score=m.education_score or 0.0,
            total_score=int(m.overall_score)
        )

        norm_job = NormalizedJob(
            id=job.id,
            source_id=job.source_id or "remotive",
            source_job_id=job.external_id or job.id,
            title=job.title,
            company=job.company,
            location=job.location or "Remote",
            is_remote=job.is_remote or False,
            job_type=job.job_type or "FULL_TIME",
            description=job.description,
            skills_required=job.requirements or [],
            posted_at=job.posted_at or job.ingested_at,
            application_url=job.url or "https://example.com/apply",
            content_hash=job.content_hash
        )

        items.append(JobMatchResponse(
            id=m.id,
            job_id=m.job_id,
            resume_id=resume_id,
            match_score=int(m.overall_score),
            classification=m.match_grade or "GOOD",
            recommendation=m.recommendation or "APPLY",
            fit_reason=m.ai_reasoning or "Fits target candidate profile",
            matched_skills=m.matched_skills or [],
            missing_skills=m.missing_skills or [],
            score_breakdown=breakdown,
            job=norm_job,
            created_at=m.created_at
        ))

    return JobMatchListResponse(
        total=len(items),
        resume_id=resume_id,
        items=items
    )
