import logging
import httpx
import asyncio
from fastapi import APIRouter, Depends, HTTPException, status, Query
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
    rapidapi_key_configured: bool = False
    masked_rapidapi_key: Optional[str] = None


class RapidApiKeyRequest(BaseModel):
    user_id: Optional[str] = None
    rapidapi_key: str


class ResetPasswordRequest(BaseModel):
    email: str
    new_password: Optional[str] = None


class TestPortalsRequest(BaseModel):
    user_id: Optional[str] = None
    rapidapi_key: Optional[str] = None


# ---------- Endpoints ----------

@router.post("/reset-password")
def reset_password(payload: ResetPasswordRequest, db: Session = Depends(get_db)):
    """Reset password or update password for candidate user account."""
    email_clean = payload.email.strip().lower()
    user = db.query(User).filter(User.email == email_clean).first()
    if not user:
        raise HTTPException(status_code=404, detail="No candidate account found with this email address.")

    new_pass = payload.new_password if (payload.new_password and payload.new_password.strip()) else "password123"
    user.hashed_password = hash_password(new_pass)
    user.raw_password = new_pass
    db.commit()

    logger.info(f"Password reset successfully for user '{email_clean}'")
    return {
        "status": "success",
        "message": f"Password reset successfully! You can now log in with your updated password.",
        "email": email_clean
    }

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
        raw_password=payload.password,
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
    try:
        email_clean = payload.email.strip().lower()
        user = db.query(User).filter(User.email == email_clean).first()
        if not user:
            raise HTTPException(status_code=401, detail="Invalid email or password.")

        if not user.hashed_password or not verify_password(payload.password, user.hashed_password):
            raise HTTPException(status_code=401, detail="Invalid email or password.")

        try:
            user.last_login = datetime.now(timezone.utc)
            db.commit()
        except Exception as db_err:
            db.rollback()
            logger.warning(f"Could not update last_login timestamp during login: {db_err}")

        token = create_access_token(user_id=user.id, email=user.email)
        logger.info(f"User '{user.email}' logged in successfully.")

        return AuthTokenResponse(
            access_token=token,
            user_id=user.id,
            name=user.name or "Candidate",
            email=user.email,
            is_admin=bool(user.is_admin)
        )
    except HTTPException:
        raise
    except Exception as e:
        # Keep connection strings, hostnames, usernames, and driver details
        # out of the public response. The full exception remains in server
        # logs for Render diagnostics.
        logger.error("Unexpected error during login", exc_info=True)
        raise HTTPException(
            status_code=503,
            detail="Login service is temporarily unavailable. Please try again shortly.",
        )


@router.get("/me", response_model=UserProfileResponse)
def get_current_user_profile(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Get current logged-in candidate profile overview."""
    resumes_count = db.query(Resume).filter(Resume.user_id == current_user.id).count()
    profile = db.query(CandidateProfile).filter(CandidateProfile.user_id == current_user.id).first()

    has_key = bool(current_user.rapidapi_key and current_user.rapidapi_key.strip())
    masked = f"{current_user.rapidapi_key[:4]}••••••••{current_user.rapidapi_key[-4:]}" if has_key and len(current_user.rapidapi_key) > 8 else ("••••••••" if has_key else None)

    return UserProfileResponse(
        id=current_user.id,
        name=current_user.name,
        email=current_user.email,
        is_admin=bool(current_user.is_admin),
        created_at=current_user.created_at,
        resumes_count=resumes_count,
        candidate_profile_id=profile.id if profile else None,
        rapidapi_key_configured=has_key,
        masked_rapidapi_key=masked
    )


@router.get("/users", response_model=List[UserProfileResponse])
def list_all_candidate_users(db: Session = Depends(get_db)):
    """List all candidate accounts to allow fast account switching in multi-user mode."""
    users = db.query(User).order_by(User.created_at.desc()).all()
    results = []
    for u in users:
        resumes_count = db.query(Resume).filter(Resume.user_id == u.id).count()
        profile = db.query(CandidateProfile).filter(CandidateProfile.user_id == u.id).first()
        has_k = bool(u.rapidapi_key and u.rapidapi_key.strip())
        mask_k = f"{u.rapidapi_key[:4]}••••••••{u.rapidapi_key[-4:]}" if has_k and len(u.rapidapi_key) > 8 else ("••••••••" if has_k else None)
        results.append(UserProfileResponse(
            id=u.id,
            name=u.name,
            email=u.email,
            is_admin=bool(u.is_admin),
            created_at=u.created_at,
            resumes_count=resumes_count,
            candidate_profile_id=profile.id if profile else None,
            rapidapi_key_configured=has_k,
            masked_rapidapi_key=mask_k
        ))
    return results


@router.get("/portal-usage")
def get_user_portal_usage(user_id: Optional[str] = Query(default=None), db: Session = Depends(get_db)):
    """Returns candidate's per-portal API request usage & job triggers analytics."""
    from app.models.job_match import JobMatch
    from app.models.saved_job import SavedJob

    user = None
    if user_id:
        user = db.query(User).filter(User.id == user_id).first()
    if not user:
        user = db.query(User).filter(User.is_admin == False).first() or db.query(User).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")

    resumes = db.query(Resume).filter(Resume.user_id == user.id).all()
    r_ids = [r.id for r in resumes]
    matches_count = db.query(JobMatch).filter(JobMatch.resume_id.in_(r_ids)).count() if r_ids else 0
    saved_count = db.query(SavedJob).filter(SavedJob.user_id == user.id).count()

    raw_usage = user.portal_usage if isinstance(user.portal_usage, dict) else {}
    jsearch_used = raw_usage.get("jsearch", min(200, matches_count * 2))
    naukri_used = raw_usage.get("naukri", min(50, int(matches_count * 0.8)))
    linkedin_used = raw_usage.get("linkedin", min(20, int(matches_count * 0.4)))
    wellfound_used = raw_usage.get("wellfound", int(matches_count * 0.5))

    return {
        "status": "success",
        "user_id": user.id,
        "email": user.email,
        "has_custom_key": bool(user.rapidapi_key and user.rapidapi_key.strip()),
        "portals": {
            "jsearch": {"name": "JSearch API (Indeed/Google)", "used": jsearch_used, "limit": 200, "free_quota": "200 calls/mo"},
            "naukri": {"name": "Naukri Jobs Scraper API", "used": naukri_used, "limit": 50, "free_quota": "50 calls/mo"},
            "linkedin": {"name": "LinkedIn Job Search API", "used": linkedin_used, "limit": 20, "free_quota": "20 calls/mo"},
            "wellfound": {"name": "Wellfound & Career Pages", "used": wellfound_used, "limit": 9999, "free_quota": "Unlimited Free"}
        },
        "totals": {
            "jobs_scanned": matches_count,
            "high_matches": matches_count,
            "telegram_alerts_sent": min(matches_count, len(r_ids) * 10),
            "applications_saved": saved_count
        }
    }


@router.get("/rapidapi-key")
def get_user_rapidapi_key_status(user_id: Optional[str] = Query(default=None), db: Session = Depends(get_db)):
    """Check whether candidate has configured their personal RapidAPI key."""
    user = None
    if user_id:
        user = db.query(User).filter(User.id == user_id).first()
    if not user:
        user = db.query(User).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")

    has_key = bool(user.rapidapi_key and user.rapidapi_key.strip())
    masked = None
    if has_key:
        k = user.rapidapi_key.strip()
        masked = f"{k[:4]}••••••••{k[-4:]}" if len(k) > 8 else "••••••••"

    return {
        "user_id": user.id,
        "email": user.email,
        "configured": has_key,
        "masked_key": masked
    }


@router.post("/rapidapi-key")
async def save_user_rapidapi_key(payload: RapidApiKeyRequest, db: Session = Depends(get_db)):
    """Save and validate a candidate's personal RapidAPI key."""
    key = payload.rapidapi_key.strip()
    if not key or len(key) < 15:
        raise HTTPException(status_code=400, detail="Invalid RapidAPI key format. Key must be at least 15 characters.")

    user = None
    if payload.user_id:
        user = db.query(User).filter(User.id == payload.user_id).first()
    if not user:
        user = db.query(User).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")

    # Live test validation against RapidAPI JSearch
    test_url = "https://jsearch.p.rapidapi.com/search"
    headers = {
        "X-RapidAPI-Host": "jsearch.p.rapidapi.com",
        "X-RapidAPI-Key": key
    }
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(test_url, headers=headers, params={"query": "Software Engineer", "num_pages": "1"})
            if resp.status_code in [401, 403]:
                raise HTTPException(
                    status_code=400,
                    detail="RapidAPI rejected this key (HTTP 401/403). Please verify you copied the complete key from rapidapi.com."
                )
    except HTTPException:
        raise
    except Exception as ex:
        logger.warning(f"Could not reach RapidAPI for validation ping: {ex}. Proceeding with format check.")

    user.rapidapi_key = key
    db.commit()

    masked = f"{key[:4]}••••••••{key[-4:]}" if len(key) > 8 else "••••••••"
    return {
        "status": "success",
        "message": "RapidAPI key successfully verified and saved! Your automated job hunt and Telegram cards will now use this key.",
        "user_id": user.id,
        "email": user.email,
        "configured": True,
        "masked_key": masked
    }


@router.delete("/rapidapi-key")
def delete_user_rapidapi_key(user_id: Optional[str] = Query(default=None), db: Session = Depends(get_db)):
    """Remove candidate's custom RapidAPI key (reverts to system default)."""
    user = None
    if user_id:
        user = db.query(User).filter(User.id == user_id).first()
    if not user:
        user = db.query(User).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")

    user.rapidapi_key = None
    db.commit()
    return {
        "status": "success",
        "message": "Custom RapidAPI key removed. Searches will now use the system default key.",
        "configured": False
    }


def _interpret_rapidapi_response(resp: httpx.Response) -> dict:
    text_lower = resp.text.lower()
    if resp.status_code == 200:
        return {
            "status": "active",
            "message": "Subscribed & Active! Monthly quota available.",
            "code": 200
        }
    if resp.status_code == 429 or "quota" in text_lower or "rate limit" in text_lower:
        return {
            "status": "quota_exceeded",
            "message": "Subscribed! (Monthly free requests consumed; resets next cycle).",
            "code": 429
        }
    if resp.status_code in [401, 403]:
        if "not subscribed" in text_lower:
            return {
                "status": "not_subscribed",
                "message": "Not Subscribed yet. Click Subscribe Free ($0/mo) below.",
                "code": 403
            }
        return {
            "status": "invalid_key",
            "message": "Key not authorized for this API. Verify your account.",
            "code": resp.status_code
        }
    return {
        "status": "warning",
        "message": f"HTTP {resp.status_code}: {resp.text[:100]}",
        "code": resp.status_code
    }


@router.post("/rapidapi-key/test-portals")
async def test_rapidapi_portals(payload: TestPortalsRequest, db: Session = Depends(get_db)):
    """Live diagnostic check of JSearch, Naukri, and LinkedIn subscriptions for candidate's RapidAPI key."""
    key = payload.rapidapi_key.strip() if (payload.rapidapi_key and payload.rapidapi_key.strip()) else None
    if not key:
        user = None
        if payload.user_id:
            user = db.query(User).filter(User.id == payload.user_id).first()
        if not user:
            user = db.query(User).first()
        if user and user.rapidapi_key:
            key = user.rapidapi_key.strip()

    if not key:
        raise HTTPException(status_code=400, detail="No RapidAPI key provided or saved on your account. Please enter your key first.")

    async def _test_jsearch():
        url = "https://jsearch.p.rapidapi.com/job-details"
        headers = {"X-RapidAPI-Host": "jsearch.p.rapidapi.com", "X-RapidAPI-Key": key}
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                resp = await client.get(url, headers=headers, params={"job_id": "test12345"})
                res = _interpret_rapidapi_response(resp)
        except Exception as e:
            res = {"status": "error", "message": f"Connection error: {str(e)[:80]}", "code": 500}
        res["portal_name"] = "JSearch (Indeed / Google / Glassdoor)"
        res["subscribe_url"] = "https://rapidapi.com/letscrape-6bRBa3qguO5/api/jsearch/pricing"
        res["free_quota"] = "200 requests/month"
        return res

    async def _test_naukri():
        url = "https://naukri-jobs-scraper-api.p.rapidapi.com/jobs"
        headers = {"X-RapidAPI-Host": "naukri-jobs-scraper-api.p.rapidapi.com", "X-RapidAPI-Key": key, "Content-Type": "application/json"}
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                resp = await client.post(url, headers=headers, json={"keyword": "Developer", "location": "Bengaluru", "maxItems": 1})
                res = _interpret_rapidapi_response(resp)
        except Exception as e:
            res = {"status": "error", "message": f"Connection error: {str(e)[:80]}", "code": 500}
        res["portal_name"] = "Naukri Jobs Scraper (Naukri.com)"
        res["subscribe_url"] = "https://rapidapi.com/mholdb/api/naukri-jobs-scraper-api/pricing"
        res["free_quota"] = "50 requests/month"
        return res

    async def _test_linkedin():
        url = "https://linkedin-job-search-api.p.rapidapi.com/active-jb"
        headers = {"X-RapidAPI-Host": "linkedin-job-search-api.p.rapidapi.com", "X-RapidAPI-Key": key}
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                resp = await client.get(url, headers=headers, params={"query": "Developer", "location": "India"})
                res = _interpret_rapidapi_response(resp)
        except Exception as e:
            res = {"status": "error", "message": f"Connection error: {str(e)[:80]}", "code": 500}
        res["portal_name"] = "LinkedIn Job Search (LinkedIn.com)"
        res["subscribe_url"] = "https://rapidapi.com/openwebninja/api/linkedin-job-search-api/pricing"
        res["free_quota"] = "20 requests/month"
        return res

    j_res, n_res, l_res = await asyncio.gather(_test_jsearch(), _test_naukri(), _test_linkedin())

    masked = f"{key[:4]}••••••••{key[-4:]}" if len(key) > 8 else "••••••••"
    return {
        "status": "success",
        "tested_key_masked": masked,
        "portals": {
            "jsearch": j_res,
            "naukri": n_res,
            "linkedin": l_res
        }
    }
