from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session
from typing import Optional, List
import math

from app.core.database import get_db
from app.models.job import Job
from app.schemas.job import NormalizedJob, JobListResponse
from app.services.ingestion import job_ingestion_service

router = APIRouter(prefix="/jobs", tags=["jobs"])

@router.post("/sync", status_code=status.HTTP_200_OK)
async def sync_jobs_now(
    query: Optional[str] = Query(default=None, description="Target job title or skill filter"),
    location: Optional[str] = Query(default=None, description="Target location filter"),
    source_id: Optional[str] = Query(default=None, description="Target portal filter: naukri, linkedin, indeed, foundit"),
    db: Session = Depends(get_db)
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
    q = db.query(Job)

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
