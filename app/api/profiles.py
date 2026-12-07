from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import inspect
from sqlalchemy.orm import Session, defer
from typing import Optional

from app.core.database import get_db
from app.models.resume import Resume
from app.models.candidate_profile import CandidateProfile
from app.models.user import User
from app.core.security import get_current_user
from app.schemas.candidate_profile import CandidateProfileResponse, CandidateProfileUpdate
from app.agents.resume_agent import resume_agent

router = APIRouter(prefix="/profiles", tags=["profiles"])


def _profile_has_application_facts_column(db: Session) -> bool:
    """Safely check whether candidate_profiles.application_facts exists in the active DB."""
    bind = db.get_bind()
    if bind is None:
        return False
    inspector = inspect(bind)
    if "candidate_profiles" not in inspector.get_table_names():
        return False
    columns = {col["name"] for col in inspector.get_columns("candidate_profiles")}
    return "application_facts" in columns


def _serialize_profile(profile: CandidateProfile, has_app_facts_col: bool) -> CandidateProfileResponse:
    """Serialize CandidateProfile safely even when application_facts column is absent."""
    return CandidateProfileResponse(
        id=profile.id,
        user_id=profile.user_id,
        resume_id=profile.resume_id,
        full_name=profile.full_name,
        email=profile.email,
        phone=profile.phone,
        location=profile.location,
        summary=profile.summary,
        skills=profile.skills or [],
        experience=profile.experience or [],
        education=profile.education or [],
        target_roles=profile.target_roles or [],
        total_experience_years=profile.total_experience_years,
        application_facts=profile.application_facts if has_app_facts_col else None,
        created_at=profile.created_at,
        updated_at=profile.updated_at,
    )

@router.post("/analyze/{resume_id}", response_model=CandidateProfileResponse)
async def analyze_resume_endpoint(
    resume_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    resume = db.query(Resume).filter(
        Resume.id == resume_id,
        Resume.user_id == current_user.id,
    ).first()
    if not resume:
        raise HTTPException(status_code=404, detail="Resume not found.")

    try:
        has_app_facts_col = _profile_has_application_facts_column(db)
        profile = await resume_agent.analyze_resume(resume=resume, db=db)
        return _serialize_profile(profile, has_app_facts_col)
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"AI Resume Analysis failed: {str(e)}"
        )

@router.get("/me", response_model=CandidateProfileResponse)
def get_my_profile(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    has_app_facts_col = _profile_has_application_facts_column(db)
    query = db.query(CandidateProfile).filter(CandidateProfile.user_id == current_user.id)
    if not has_app_facts_col:
        query = query.options(defer(CandidateProfile.application_facts))
    profile = query.first()
    if not profile:
        raise HTTPException(status_code=404, detail="Candidate profile has not been created yet. Please analyze a resume first.")
    return _serialize_profile(profile, has_app_facts_col)

@router.put("/me", response_model=CandidateProfileResponse)
def update_my_profile(
    body: CandidateProfileUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    has_app_facts_col = _profile_has_application_facts_column(db)
    if body.application_facts is not None and not has_app_facts_col:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Database schema migration required before storing application_facts.",
        )

    query = db.query(CandidateProfile).filter(CandidateProfile.user_id == current_user.id)
    if not has_app_facts_col:
        query = query.options(defer(CandidateProfile.application_facts))
    profile = query.first()
    if not profile:
        raise HTTPException(status_code=404, detail="Candidate profile not found. Upload and analyze a resume first.")

    if body.full_name is not None:
        profile.full_name = body.full_name
    if body.email is not None:
        profile.email = body.email
    if body.phone is not None:
        profile.phone = body.phone
    if body.location is not None:
        profile.location = body.location
    if body.summary is not None:
        profile.summary = body.summary
    if body.skills is not None:
        profile.skills = body.skills
    if body.target_roles is not None:
        profile.target_roles = body.target_roles
    if body.application_facts is not None:
        merged_facts = dict(profile.application_facts or {})
        incoming_updates = body.application_facts.model_dump(exclude_unset=True)
        merged_facts.update(incoming_updates)
        profile.application_facts = merged_facts

    db.commit()
    db.refresh(profile)
    return _serialize_profile(profile, has_app_facts_col)
