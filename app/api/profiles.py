from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from typing import Optional

from app.core.database import get_db
from app.models.resume import Resume
from app.models.candidate_profile import CandidateProfile
from app.models.user import User
from app.schemas.candidate_profile import CandidateProfileResponse, CandidateProfileUpdate
from app.agents.resume_agent import resume_agent

router = APIRouter(prefix="/profiles", tags=["profiles"])

def get_or_create_default_user(db: Session) -> User:
    user = db.query(User).first()
    if not user:
        user = User(email="default_user@jobhunt.ai", name="Default User")
        db.add(user)
        db.commit()
        db.refresh(user)
    return user

@router.post("/analyze/{resume_id}", response_model=CandidateProfileResponse)
async def analyze_resume_endpoint(resume_id: str, db: Session = Depends(get_db)):
    resume = db.query(Resume).filter(Resume.id == resume_id).first()
    if not resume:
        raise HTTPException(status_code=404, detail="Resume not found.")

    try:
        profile = await resume_agent.analyze_resume(resume=resume, db=db)
        return profile
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"AI Resume Analysis failed: {str(e)}"
        )

@router.get("/me", response_model=CandidateProfileResponse)
def get_my_profile(db: Session = Depends(get_db)):
    user = get_or_create_default_user(db)
    profile = db.query(CandidateProfile).filter(CandidateProfile.user_id == user.id).first()
    if not profile:
        raise HTTPException(status_code=404, detail="Candidate profile has not been created yet. Please analyze a resume first.")
    return profile

@router.put("/me", response_model=CandidateProfileResponse)
def update_my_profile(body: CandidateProfileUpdate, db: Session = Depends(get_db)):
    user = get_or_create_default_user(db)
    profile = db.query(CandidateProfile).filter(CandidateProfile.user_id == user.id).first()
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

    db.commit()
    db.refresh(profile)
    return profile
