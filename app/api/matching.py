import logging
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session
from typing import Literal, Optional, List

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
from app.api.jobs import job_to_normalized

logger = logging.getLogger("ai_job_hunt_backend.matching.api")

router = APIRouter(prefix="/matching", tags=["matching"])

_LOCATION_PRIORITY_RANK = {"P1": 1, "P2": 2, "P3": 3, "P4": 4}


def _resolve_pref_for_resume(
    db: Session,
    user_id: str,
    resume_id: str,
    preset_name: Optional[str] = None,
) -> Optional[JobPreference]:
    if preset_name is not None:
        target_preset = preset_name.strip()
        if not target_preset:
            raise HTTPException(status_code=404, detail="Preference preset '' not found.")
        pref = db.query(JobPreference).filter(
            JobPreference.user_id == user_id,
            JobPreference.resume_id == resume_id,
            JobPreference.preset_name == target_preset,
        ).first()
        if not pref:
            pref = db.query(JobPreference).filter(
                JobPreference.user_id == user_id,
                JobPreference.resume_id.is_(None),
                JobPreference.preset_name == target_preset,
            ).first()
        if not pref:
            raise HTTPException(status_code=404, detail=f"Preference preset '{target_preset}' not found.")
        return pref

    pref = db.query(JobPreference).filter(
        JobPreference.user_id == user_id,
        JobPreference.resume_id == resume_id,
        JobPreference.preset_name == "Default Strategy",
    ).first()
    if not pref:
        pref = db.query(JobPreference).filter(
            JobPreference.user_id == user_id,
            JobPreference.resume_id == resume_id,
        ).first()
    if not pref:
        pref = db.query(JobPreference).filter(JobPreference.user_id == user_id).first()
    return pref


@router.post("/calculate/{resume_id}", status_code=status.HTTP_200_OK)
async def calculate_job_matches_for_resume(
    resume_id: str,
    preset_name: Optional[str] = Query(default=None, description="Optional strategy preset name"),
    only_unmatched: bool = Query(default=False, description="When true, score only un-matched fresh jobs"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Run AI job matching engine for a specific resume against ingested jobs."""
    try:
        resume = db.query(Resume).filter(
            Resume.id == resume_id,
            Resume.user_id == current_user.id,
        ).first()
        if not resume:
            raise HTTPException(status_code=404, detail="Resume not found.")
        _resolve_pref_for_resume(db, resume.user_id, resume_id, preset_name)
        result = await matching_engine.match_resume(
            resume_id,
            db,
            preset_name=preset_name,
            only_unmatched=only_unmatched,
        )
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
    preset_name: Optional[str] = Query(default=None, description="Optional strategy preset name"),
    sort_by: Literal["score", "location_priority"] = Query(
        default="score",
        description="Sort order: 'score' (default) or 'location_priority'",
    ),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Get job matches for a specific resume, incrementally scoring any newly arrived fresh jobs."""
    resume = db.query(Resume).filter(
        Resume.id == resume_id,
        Resume.user_id == current_user.id,
    ).first()
    if not resume:
        raise HTTPException(status_code=404, detail="Resume not found.")

    pref = _resolve_pref_for_resume(db, resume.user_id, resume_id, preset_name)
    profile = db.query(CandidateProfile).filter(CandidateProfile.resume_id == resume_id).first()
    cutoff = freshness_cutoff(settings.MAX_JOB_AGE_DAYS)

    # Trigger initial full match if profile/matches are absent, or incremental scoring for new fresh jobs
    if not profile:
        try:
            await matching_engine.match_resume(
                resume_id,
                db,
                preset_name=preset_name,
                only_unmatched=False,
            )
            profile = db.query(CandidateProfile).filter(CandidateProfile.resume_id == resume_id).first()
        except Exception as e:
            logger.warning(f"Auto-matching error for resume '{resume_id}': {e}")
    else:
        existing_count = db.query(JobMatch.id).filter(
            (JobMatch.resume_id == resume_id) | (JobMatch.candidate_profile_id == profile.id)
        ).count()
        matched_job_subq = db.query(JobMatch.job_id).filter(
            (JobMatch.resume_id == resume_id) | (JobMatch.candidate_profile_id == profile.id),
            JobMatch.job_id.isnot(None),
        )
        has_unmatched_fresh = db.query(Job.id).filter(
            Job.posted_at.isnot(None),
            Job.posted_at >= cutoff,
            ~Job.id.in_(matched_job_subq),
        ).first() is not None

        if existing_count == 0 or has_unmatched_fresh:
            try:
                await matching_engine.match_resume(
                    resume_id,
                    db,
                    preset_name=preset_name,
                    only_unmatched=(existing_count > 0),
                )
            except Exception as e:
                logger.warning(f"Incremental auto-matching error for resume '{resume_id}': {e}")

    if not profile:
        return JobMatchListResponse(total=0, resume_id=resume_id, items=[])

    effective_min_score = min_score
    if effective_min_score is None:
        effective_min_score = pref.min_match_score if (pref and pref.min_match_score is not None) else 50

    # Single joined query returns both JobMatch and Job without N+1 per-row queries
    matched_rows = (
        db.query(JobMatch, Job)
        .join(Job, Job.id == JobMatch.job_id)
        .filter(
            (JobMatch.resume_id == resume_id) | (JobMatch.candidate_profile_id == profile.id),
            JobMatch.overall_score >= float(effective_min_score),
            JobMatch.recommendation != "SKIP",
            Job.posted_at.isnot(None),
            Job.posted_at >= cutoff,
        )
        .order_by(JobMatch.overall_score.desc())
        .all()
    )

    items: List[JobMatchResponse] = []
    seen_job_keys = set()
    for m, job in matched_rows:
        norm_job = job_to_normalized(job)
        if norm_job.location_eligibility == "EXCLUDED":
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
            location_priority=norm_job.location_priority,
            location_eligibility=norm_job.location_eligibility,
            score_breakdown=breakdown,
            job=norm_job,
            created_at=m.created_at
        ))

    if sort_by == "location_priority":
        items.sort(
            key=lambda item: (
                _LOCATION_PRIORITY_RANK.get(item.location_priority or "", 99),
                0 if item.location_eligibility == "ELIGIBLE" else 1,
                -item.match_score,
            )
        )

    return JobMatchListResponse(
        total=len(items),
        resume_id=resume_id,
        items=items
    )
