import hashlib
import os
import secrets
import json
import base64
import time
import logging
from typing import Optional
from fastapi import Depends, HTTPException, Header, status
from sqlalchemy.orm import Session
from app.core.database import get_db
from app.models.user import User
from app.core.config import settings

logger = logging.getLogger("ai_job_hunt_backend.security")

SECRET_KEY = settings.SECRET_KEY or os.getenv("SECRET_KEY")
if not SECRET_KEY and settings.APP_ENV.lower() in {"production", "prod"}:
    raise RuntimeError("SECRET_KEY must be configured in production")
SECRET_KEY = SECRET_KEY or "local-development-only-secret"


# ---------- Password Hashing (PBKDF2 SHA-256) ----------

def hash_password(password: str) -> str:
    """Hash password using Python standard library PBKDF2-HMAC-SHA256."""
    salt = secrets.token_hex(16)
    key = hashlib.pbkdf2_hmac(
        'sha256',
        password.encode('utf-8'),
        salt.encode('utf-8'),
        100000
    )
    return f"{salt}${key.hex()}"


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify plain password against PBKDF2 salt$hash string."""
    if not hashed_password or "$" not in hashed_password:
        return False
    try:
        salt, key_hex = hashed_password.split("$", 1)
        expected_key = hashlib.pbkdf2_hmac(
            'sha256',
            plain_password.encode('utf-8'),
            salt.encode('utf-8'),
            100000
        )
        return secrets.compare_digest(expected_key.hex(), key_hex)
    except Exception:
        return False


# ---------- Token Generation & Verification ----------

def create_access_token(user_id: str, email: str, expires_in_seconds: int = 30 * 86400) -> str:
    """Generate lightweight signed token containing user_id and expiration timestamp."""
    payload = {
        "sub": user_id,
        "email": email,
        "exp": int(time.time()) + expires_in_seconds
    }
    payload_bytes = json.dumps(payload).encode('utf-8')
    payload_b64 = base64.urlsafe_b64encode(payload_bytes).decode('utf-8').rstrip('=')
    
    signature = hashlib.sha256(f"{payload_b64}:{SECRET_KEY}".encode('utf-8')).hexdigest()
    return f"{payload_b64}.{signature}"


def decode_access_token(token: str) -> Optional[dict]:
    """Verify signature and return token payload if valid and unexpired."""
    if not token or "." not in token:
        return None
    try:
        parts = token.replace("Bearer ", "").strip().split(".")
        if len(parts) != 2:
            return None
        payload_b64, signature = parts
        
        expected_sig = hashlib.sha256(f"{payload_b64}:{SECRET_KEY}".encode('utf-8')).hexdigest()
        if not secrets.compare_digest(expected_sig, signature):
            return None
        
        # Add back padding
        padded_b64 = payload_b64 + "=" * (-len(payload_b64) % 4)
        payload_bytes = base64.urlsafe_b64decode(padded_b64)
        payload = json.loads(payload_bytes.decode('utf-8'))
        
        if payload.get("exp", 0) < time.time():
            return None
            
        return payload
    except Exception as e:
        logger.warning(f"Failed to decode auth token: {e}")
        return None


# ---------- Current User Dependency ----------

def get_current_user(
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db)
) -> User:
    """
    Extract current authenticated user from Authorization header.
    If no token is provided, returns default user for seamless backward compatibility.
    """
    if authorization:
        token_str = authorization.replace("Bearer ", "").strip()
        payload = decode_access_token(token_str)
        if payload and payload.get("sub"):
            user = db.query(User).filter(User.id == payload["sub"]).first()
            if user:
                return user

    if (
        settings.APP_ENV.lower() in {"production", "prod"}
        or not settings.AUTH_ALLOW_DEFAULT_USER
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )

    # Development-only fallback for the original local demo experience.
    user = db.query(User).first()
    if not user:
        user = User(
            email="default_candidate@jobhunt.ai",
            name="Job Candidate",
            hashed_password=hash_password("password123")
        )
        db.add(user)
        db.commit()
        db.refresh(user)
    return user


def require_admin(current_user: User = Depends(get_current_user)) -> User:
    """Allow system-wide operations only for authenticated administrators."""
    if not current_user.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrator access is required.",
        )
    return current_user


def require_scheduler_secret(
    x_cron_secret: Optional[str] = Header(None, alias="X-Cron-Secret"),
) -> None:
    """Authenticate external schedulers without using an expiring user token."""
    expected_secret = settings.CRON_SECRET
    if not expected_secret or len(expected_secret) < 32:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="External scheduler is not configured.",
        )

    if not x_cron_secret or not secrets.compare_digest(
        x_cron_secret.encode("utf-8"),
        expected_secret.encode("utf-8"),
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid scheduler credential.",
        )
