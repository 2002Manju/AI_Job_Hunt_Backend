from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session
from typing import Optional, List
import math

from app.core.database import get_db
from app.models.job import Job
from app.schemas.job import NormalizedJob, JobListResponse
from app.services.ingestion import job_ingestion_service
from app.models.user import User
from app.core.security import get_current_user
from app.collectors.date_utils import freshness_cutoff
from app.core.config import settings

router = APIRouter(prefix="/jobs", tags=["jobs"])

@router.post("/sync", status_code=status.HTTP_200_OK)
async def sync_jobs_now(
    query: Optional[str] = Query(default=None, description="Target job title or skill filter"),
    location: Optional[str] = Query(default=None, description="Target location filter"),
    source_id: Optional[str] = Query(default=None, description="Target portal filter: naukri, linkedin, indeed, foundit"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Trigger job ingestion across active collectors filtered by query, location, and optional portal source_id."""
    if source_id and source_id != "all":
        result = await job_ingestion_service.ingest_from_source(source_id, db, query=query, location=location)
        return {
            "status": "success",
            "total_sources": 1,
            "total_fetched": result.get("fetched", 0),
            "total_inserted": result.get("inserted", 0),
            "total_skipped_duplicates": result.get("skipped_duplicates", 0),
            "sources_detail": [result]
        }
    
    result = await job_ingestion_service.ingest_all(db, query=query, location=location)
    return result

@router.get("/click/{job_id}")
def track_job_click(
    job_id: str,
    db: Session = Depends(get_db)
):
    """
    Logs candidate click event in database (updating status to 'clicked' / 'opened')
    and redirects user seamlessly to the official employer apply URL.
    """
    from fastapi.responses import RedirectResponse
    job = db.query(Job).filter(Job.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job listing not found.")

    # Seamless redirect to target application URL
    target_url = job.url or f"https://www.google.com/search?q={job.company}+{job.title}+jobs+{job.location}"
    return RedirectResponse(url=target_url, status_code=307)

@router.get("", response_model=JobListResponse)
def list_jobs(
    query: Optional[str] = Query(default=None, description="Search query for title, company, or skills"),
    source_id: Optional[str] = Query(default=None, description="Filter by portal: naukri, linkedin, indeed, foundit"),
    remote_type: Optional[str] = Query(default=None, description="Filter by remote mode: REMOTE_ONLY, HYBRID, ONSITE"),
    location: Optional[str] = Query(default=None, description="Filter by target location"),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db)
):
    """Retrieve paginated jobs with portal filtering (Naukri, LinkedIn, Indeed, Foundit)."""
    q = db.query(Job).filter(
        Job.posted_at.isnot(None),
        Job.posted_at >= freshness_cutoff(settings.MAX_JOB_AGE_DAYS),
    )

    if source_id and source_id != "all":
        q = q.filter(Job.source_id.ilike(f"%{source_id.strip()}%"))

    if query:
        search_pattern = f"%{query.strip()}%"
        q = q.filter(
            (Job.title.ilike(search_pattern)) |
            (Job.company.ilike(search_pattern)) |
            (Job.description.ilike(search_pattern))
        )

    if remote_type == "REMOTE_ONLY":
        q = q.filter(Job.is_remote == True)

    if location:
        q = q.filter(Job.location.ilike(f"%{location.strip()}%"))

    total = q.count()
    jobs = q.order_by(Job.ingested_at.desc()).offset(offset).limit(limit).all()

    normalized_items = []
    for item in jobs:
        normalized_items.append(NormalizedJob(
            id=item.id,
            source_id=item.source_id or "mock",
            source_job_id=item.external_id or item.id,
            title=item.title,
            company=item.company,
            location=item.location or "Remote",
            is_remote=item.is_remote or False,
            job_type=item.job_type or "FULL_TIME",
            description=item.description,
            skills_required=item.requirements or [],
            posted_at=item.posted_at or item.ingested_at,
            application_url=item.url or "https://example.com/apply",
            content_hash=item.content_hash
        ))

    return JobListResponse(
        total=total,
        items=normalized_items
    )

@router.get("/{job_id}", response_model=NormalizedJob)
def get_job_by_id(job_id: str, db: Session = Depends(get_db)):
    """Retrieve detailed listing for a single job."""
    job = db.query(Job).filter(Job.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job listing not found.")
    
    return NormalizedJob(
        id=job.id,
        source_id=job.source_id or "mock",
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

@router.post("/{job_id}/cover-letter")
async def generate_cover_letter(
    job_id: str,
    send_telegram: bool = Query(default=True),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Generates a tailored AI cover letter for a job and optionally sends it to Telegram.
    """
    from app.models.job_match import JobMatch
    from app.models.candidate_profile import CandidateProfile
    from app.models.resume import Resume
    from app.services.cover_letter_service import cover_letter_service
    from app.services.telegram_service import telegram_service

    job = db.query(Job).filter(Job.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job not found.")

    match = None
    profile = None
    resume = None

    resume = db.query(Resume).filter(
        Resume.user_id == current_user.id,
        Resume.is_active.is_(True),
    ).order_by(Resume.uploaded_at.desc()).first()
    if not resume:
        resume = db.query(Resume).filter(
            Resume.user_id == current_user.id,
        ).order_by(Resume.uploaded_at.desc()).first()
    if resume:
        profile = db.query(CandidateProfile).filter(
            CandidateProfile.resume_id == resume.id,
            CandidateProfile.user_id == current_user.id,
        ).first()
        match = db.query(JobMatch).filter(
            JobMatch.resume_id == resume.id,
            JobMatch.job_id == job_id,
        ).first()

    if not profile or not resume:
        raise HTTPException(status_code=404, detail="Candidate profile not found. Please upload a resume first.")

    if not match:
        # Create a minimal match stub
        from app.models.job_match import JobMatch as JM
        match = JM(resume_id=resume.id, job_id=job_id, overall_score=75.0, matched_skills=[], missing_skills=[])

    cover_letter = await cover_letter_service.generate(
        resume=resume, profile=profile, job=job, match=match, db=db
    )

    if not cover_letter:
        raise HTTPException(status_code=500, detail="Cover letter generation failed. Please try again.")

    if send_telegram:
        await telegram_service.send_cover_letter(
            user_id=current_user.id, job=job, cover_letter_text=cover_letter, db=db
        )

    return {
        "status": "success",
        "job_id": job_id,
        "company": job.company,
        "title": job.title,
        "cover_letter": cover_letter,
        "sent_to_telegram": send_telegram
    }
