import logging
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from pydantic import BaseModel, EmailStr
from typing import Optional, List
from datetime import datetime, timezone

from app.core.database import get_db
from app.models.user import User
from app.models.resume import Resume
from app.models.candidate_profile import CandidateProfile
from app.core.security import hash_password, verify_password, create_access_token, get_current_user

logger = logging.getLogger("ai_job_hunt_backend.auth")

router = APIRouter(prefix="/auth", tags=["auth"])


# ---------- Schemas ----------

class SignUpRequest(BaseModel):
    name: str
    email: str
    password: str


class LoginRequest(BaseModel):
    email: str
    password: str


class AuthTokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user_id: str
    name: str
    email: str
    is_admin: bool = False


class UserProfileResponse(BaseModel):
    id: str
    name: Optional[str]
    email: str
    is_admin: bool = False
    created_at: Optional[datetime]
    resumes_count: int = 0
    candidate_profile_id: Optional[str] = None


# ---------- Endpoints ----------

@router.post("/signup", response_model=AuthTokenResponse, status_code=status.HTTP_201_CREATED)
def signup(payload: SignUpRequest, db: Session = Depends(get_db)):
    """Register a new candidate user account."""
    email_clean = payload.email.strip().lower()
    if not email_clean or "@" not in email_clean:
        raise HTTPException(status_code=400, detail="Invalid email address.")

    existing = db.query(User).filter(User.email == email_clean).first()
    if existing:
        raise HTTPException(status_code=400, detail="An account with this email already exists.")

    new_user = User(
        name=payload.name.strip(),
        email=email_clean,
        hashed_password=hash_password(payload.password),
        last_login=datetime.now(timezone.utc)
    )
    db.add(new_user)
    db.commit()
    db.refresh(new_user)

    token = create_access_token(user_id=new_user.id, email=new_user.email)
    logger.info(f"Created new candidate user account '{new_user.email}' ({new_user.id})")

    return AuthTokenResponse(
        access_token=token,
        user_id=new_user.id,
        name=new_user.name or "Candidate",
        email=new_user.email,
        is_admin=bool(new_user.is_admin)
    )


@router.post("/login", response_model=AuthTokenResponse)
def login(payload: LoginRequest, db: Session = Depends(get_db)):
    """Log in with existing candidate credentials."""
    email_clean = payload.email.strip().lower()
    user = db.query(User).filter(User.email == email_clean).first()
    if not user:
        raise HTTPException(status_code=401, detail="Invalid email or password.")

    if not user.hashed_password or not verify_password(payload.password, user.hashed_password):
        raise HTTPException(status_code=401, detail="Invalid email or password.")

    user.last_login = datetime.now(timezone.utc)
    db.commit()

    token = create_access_token(user_id=user.id, email=user.email)
    logger.info(f"User '{user.email}' logged in successfully.")

    return AuthTokenResponse(
        access_token=token,
        user_id=user.id,
        name=user.name or "Candidate",
        email=user.email,
        is_admin=bool(user.is_admin)
    )


@router.get("/me", response_model=UserProfileResponse)
def get_current_user_profile(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Get current logged-in candidate profile overview."""
    resumes_count = db.query(Resume).filter(Resume.user_id == current_user.id).count()
    profile = db.query(CandidateProfile).filter(CandidateProfile.user_id == current_user.id).first()

    return UserProfileResponse(
        id=current_user.id,
        name=current_user.name,
        email=current_user.email,
        is_admin=bool(current_user.is_admin),
        created_at=current_user.created_at,
        resumes_count=resumes_count,
        candidate_profile_id=profile.id if profile else None
    )


@router.get("/users", response_model=List[UserProfileResponse])
def list_all_candidate_users(db: Session = Depends(get_db)):
    """List all candidate accounts to allow fast account switching in multi-user mode."""
    users = db.query(User).order_by(User.created_at.desc()).all()
    results = []
    for u in users:
        resumes_count = db.query(Resume).filter(Resume.user_id == u.id).count()
        profile = db.query(CandidateProfile).filter(CandidateProfile.user_id == u.id).first()
        results.append(UserProfileResponse(
            id=u.id,
            name=u.name,
            email=u.email,
            is_admin=bool(u.is_admin),
            created_at=u.created_at,
            resumes_count=resumes_count,
            candidate_profile_id=profile.id if profile else None
        ))
    return results
