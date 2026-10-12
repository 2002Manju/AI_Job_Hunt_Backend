from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session
from typing import Optional, List

from app.core.database import get_db
from app.models.job_preference import JobPreference
from app.models.candidate_profile import CandidateProfile
from app.models.resume import Resume
from app.models.user import User
from app.core.security import get_current_user
from app.schemas.job_preference import JobPreferenceResponse, JobPreferenceUpdate, PreferenceSummaryItem
from app.agents.resume_agent import resume_agent

router = APIRouter(prefix="/preferences", tags=["preferences"])

def _require_owned_resume(db: Session, user_id: str, resume_id: Optional[str]) -> None:
    if resume_id and not db.query(Resume).filter(
        Resume.id == resume_id,
        Resume.user_id == user_id,
    ).first():
        raise HTTPException(status_code=404, detail="Resume not found.")

@router.get("/all", response_model=List[PreferenceSummaryItem])
def list_all_user_preferences(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    prefs = db.query(JobPreference).filter(JobPreference.user_id == current_user.id).all()
    
    resumes_map = {r.id: r.filename for r in db.query(Resume).filter(Resume.user_id == current_user.id).all()}

    results = []
    for p in prefs:
        results.append(PreferenceSummaryItem(
            id=p.id,
            resume_id=p.resume_id,
            resume_filename=resumes_map.get(p.resume_id, "General / Default Resume") if p.resume_id else "General / Default",
            preset_name=p.preset_name or "Default Strategy",
            target_roles=p.target_roles or [],
            preferred_locations=p.preferred_locations or [],
            min_match_score=p.min_match_score or 75,
            remote_type=p.remote_type or "ANY",
            updated_at=p.updated_at
        ))
    return results

@router.get("", response_model=JobPreferenceResponse)
def get_preferences(
    resume_id: Optional[str] = Query(default=None, description="Optional resume_id to fetch tagged preferences"),
    preset_name: Optional[str] = Query(default=None, description="Optional strategy preset name"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _require_owned_resume(db, current_user.id, resume_id)
    
    query = db.query(JobPreference).filter(JobPreference.user_id == current_user.id)
    if resume_id:
        query = query.filter(JobPreference.resume_id == resume_id)
    if preset_name:
        query = query.filter(JobPreference.preset_name == preset_name)

    pref = query.first()

    if not pref:
        profile = db.query(CandidateProfile).filter(
            CandidateProfile.resume_id == resume_id,
            CandidateProfile.user_id == current_user.id,
        ).first() if resume_id else None
        default_roles = profile.target_roles if (profile and profile.target_roles) else ["Software Engineer"]
        default_locs = [profile.location] if (profile and profile.location) else ["Bengaluru", "Remote", "India"]

        pref = JobPreference(
            user_id=current_user.id,
            resume_id=resume_id,
            active_resume_id=resume_id,
            preset_name=preset_name or "Default Strategy",
            target_roles=default_roles,
            alternative_titles=["Developer", "Engineer"],
            preferred_locations=default_locs,
            excluded_locations=[],
            remote_type="ANY",
            min_salary=None,
            max_salary=None,
            currency="INR",
            experience_level="ANY",
            min_match_score=75,
            preferred_company_size="ANY",
            excluded_companies=[]
        )
        db.add(pref)
        db.commit()
        db.refresh(pref)

    return pref

@router.put("", response_model=JobPreferenceResponse)
def update_preferences(
    body: JobPreferenceUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    target_resume_id = body.resume_id or body.active_resume_id
    _require_owned_resume(db, current_user.id, target_resume_id)
    target_preset = body.preset_name or "Default Strategy"

    query = db.query(JobPreference).filter(JobPreference.user_id == current_user.id)
    if target_resume_id:
        query = query.filter(JobPreference.resume_id == target_resume_id)
    if target_preset:
        query = query.filter(JobPreference.preset_name == target_preset)

    pref = query.first()

    if not pref:
        pref = JobPreference(
            user_id=current_user.id,
            resume_id=target_resume_id,
            active_resume_id=target_resume_id,
            preset_name=target_preset,
            target_roles=body.target_roles,
            alternative_titles=body.alternative_titles,
            preferred_locations=body.preferred_locations,
            excluded_locations=body.excluded_locations,
            remote_type=body.remote_type,
            min_salary=body.min_salary,
            max_salary=body.max_salary,
            currency=body.currency,
            experience_level=body.experience_level,
            min_match_score=body.min_match_score,
            preferred_company_size=body.preferred_company_size,
            excluded_companies=body.excluded_companies
        )
        db.add(pref)
    else:
        pref.resume_id = target_resume_id or pref.resume_id
        pref.active_resume_id = target_resume_id or pref.active_resume_id
        pref.preset_name = target_preset
        pref.target_roles = body.target_roles
        pref.alternative_titles = body.alternative_titles
        pref.preferred_locations = body.preferred_locations
        pref.excluded_locations = body.excluded_locations
        pref.remote_type = body.remote_type
        pref.min_salary = body.min_salary
        pref.max_salary = body.max_salary
        pref.currency = body.currency
        pref.experience_level = body.experience_level
        pref.min_match_score = body.min_match_score
        pref.preferred_company_size = body.preferred_company_size
        pref.excluded_companies = body.excluded_companies

    db.commit()
    db.refresh(pref)
    return pref

@router.delete("/preset/{preference_id}")
def delete_preference_preset(
    preference_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    pref = db.query(JobPreference).filter(
        JobPreference.id == preference_id,
        JobPreference.user_id == current_user.id,
    ).first()
    if not pref:
        raise HTTPException(status_code=404, detail="Preference preset not found.")
    
    db.delete(pref)
    db.commit()
    return {"status": "success", "message": f"Deleted preference preset ID '{preference_id}'"}
