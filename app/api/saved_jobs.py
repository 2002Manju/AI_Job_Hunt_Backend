import logging
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from typing import Optional, List
from pydantic import BaseModel
from datetime import datetime

from app.core.database import get_db
from app.models.saved_job import SavedJob
from app.models.application import Application
from app.models.job import Job
from app.models.user import User
from app.models.resume import Resume
from app.core.security import get_current_user

logger = logging.getLogger("ai_job_hunt_backend.saved_jobs")

router = APIRouter(prefix="/saved-jobs", tags=["saved-jobs"])


# ---------- Schemas ----------

class SaveJobRequest(BaseModel):
    job_id: str
    notes: Optional[str] = None


class UpdateSavedJobRequest(BaseModel):
    status: Optional[str] = None   # saved | applied | interviewing | offered | rejected
    notes: Optional[str] = None


class SavedJobResponse(BaseModel):
    id: str
    user_id: str
    job_id: str
    status: str
    notes: Optional[str]
    created_at: Optional[datetime]
    # Denormalized job fields for display
    job_title: Optional[str]
    job_company: Optional[str]
    job_location: Optional[str]
    job_url: Optional[str]
    job_source_id: Optional[str]
    job_is_remote: Optional[bool]
    match_score: Optional[float] = None

    class Config:
        from_attributes = True


def _build_response(sv: SavedJob, db: Session) -> dict:
    job = db.query(Job).filter(Job.id == sv.job_id).first()
    return {
        "id": sv.id,
        "user_id": sv.user_id,
        "job_id": sv.job_id,
        "status": sv.status or "saved",
        "notes": sv.notes,
        "created_at": sv.created_at,
        "job_title": job.title if job else None,
        "job_company": job.company if job else None,
        "job_location": job.location if job else None,
        "job_url": job.url if job else None,
        "job_source_id": job.source_id if job else None,
        "job_is_remote": job.is_remote if job else None,
    }


# ---------- Routes ----------

@router.post("", status_code=status.HTTP_201_CREATED)
def save_job(
    payload: SaveJobRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Save a matched job so the user can apply later."""
    # Verify job exists
    job = db.query(Job).filter(Job.id == payload.job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job not found.")

    # Idempotent — don't duplicate
    existing = db.query(SavedJob).filter(
        SavedJob.user_id == current_user.id,
        SavedJob.job_id == payload.job_id
    ).first()
    if existing:
        return _build_response(existing, db)

    sv = SavedJob(
        user_id=current_user.id,
        job_id=payload.job_id,
        status="saved",
        notes=payload.notes
    )
    db.add(sv)
    db.commit()
    db.refresh(sv)
    logger.info(f"Saved job '{job.title}' for user '{current_user.id}'")
    return _build_response(sv, db)


@router.get("")
def list_saved_jobs(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Return all saved jobs for the current user."""
    saved = (
        db.query(SavedJob)
        .filter(SavedJob.user_id == current_user.id)
        .order_by(SavedJob.created_at.desc())
        .all()
    )
    items = [_build_response(sv, db) for sv in saved]
    return {"total": len(items), "items": items}


@router.patch("/{saved_job_id}")
def update_saved_job(
    saved_job_id: str,
    payload: UpdateSavedJobRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Update the status or notes of a saved job (e.g. mark as applied)."""
    sv = db.query(SavedJob).filter(
        SavedJob.id == saved_job_id,
        SavedJob.user_id == current_user.id
    ).first()
    if not sv:
        raise HTTPException(status_code=404, detail="Saved job not found.")

    VALID_STATUSES = {"saved", "applied", "interviewing", "offered", "rejected", "skipped"}
    if payload.status and payload.status not in VALID_STATUSES:
        raise HTTPException(status_code=400, detail=f"Invalid status. Must be one of: {VALID_STATUSES}")

    if payload.status is not None:
        sv.status = payload.status
    if payload.notes is not None:
        sv.notes = payload.notes

    db.commit()
    db.refresh(sv)
    return _build_response(sv, db)


@router.delete("/{saved_job_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_saved_job(
    saved_job_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Remove a saved job."""
    sv = db.query(SavedJob).filter(
        SavedJob.id == saved_job_id,
        SavedJob.user_id == current_user.id
    ).first()
    if not sv:
        raise HTTPException(status_code=404, detail="Saved job not found.")
    db.delete(sv)
    db.commit()
    return None


@router.get("/check/{job_id}")
def check_if_saved(
    job_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Check if a specific job is already saved by the current user."""
    sv = db.query(SavedJob).filter(
        SavedJob.user_id == current_user.id,
        SavedJob.job_id == job_id
    ).first()
    return {"saved": sv is not None, "saved_job_id": sv.id if sv else None, "status": sv.status if sv else None}
