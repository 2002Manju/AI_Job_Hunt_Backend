from fastapi import APIRouter, Depends, UploadFile, File, HTTPException, status
from sqlalchemy.orm import Session
import hashlib
from typing import List

from app.core.database import get_db
from app.models.resume import Resume
from app.models.user import User
from app.models.candidate_profile import CandidateProfile
from app.models.job_match import JobMatch
from app.models.notification import Notification
from app.models.job_preference import JobPreference
from app.schemas.resume import ResumeResponse, ResumeListResponse
from app.utils.pdf_parser import extract_text_from_pdf
from app.utils.docx_parser import extract_text_from_docx

router = APIRouter(prefix="/resumes", tags=["resumes"])

MAX_FILE_SIZE = 10 * 1024 * 1024  # 10 MB

def get_or_create_default_user(db: Session) -> User:
    user = db.query(User).first()
    if not user:
        user = User(email="default_user@jobhunt.ai", name="Default User")
        db.add(user)
        db.commit()
        db.refresh(user)
    return user

@router.post("/upload", response_model=ResumeResponse, status_code=status.HTTP_201_CREATED)
async def upload_resume(
    file: UploadFile = File(...),
    db: Session = Depends(get_db)
):
    if not file.filename:
        raise HTTPException(status_code=400, detail="Filename missing.")

    filename_lower = file.filename.lower()
    if not (filename_lower.endswith(".pdf") or filename_lower.endswith(".docx")):
        raise HTTPException(
            status_code=400,
            detail="Unsupported file type. Only PDF (.pdf) and DOCX (.docx) files are allowed."
        )

    file_bytes = await file.read()
    if len(file_bytes) > MAX_FILE_SIZE:
        raise HTTPException(status_code=400, detail="File size exceeds maximum allowed limit of 10MB.")

    if len(file_bytes) == 0:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")

    # Determine file type and extract text
    if filename_lower.endswith(".pdf"):
        file_type = "pdf"
        try:
            raw_text = extract_text_from_pdf(file_bytes)
        except Exception as e:
            raise HTTPException(status_code=422, detail=f"Failed to parse PDF document: {str(e)}")
    else:
        file_type = "docx"
        try:
            raw_text = extract_text_from_docx(file_bytes)
        except Exception as e:
            raise HTTPException(status_code=422, detail=f"Failed to parse DOCX document: {str(e)}")

    if not raw_text or not raw_text.strip():
        raise HTTPException(status_code=422, detail="No readable text content could be extracted from the document.")

    # Compute SHA-256 file hash for deduplication tracking
    file_hash = hashlib.sha256(file_bytes).hexdigest()

    user = get_or_create_default_user(db)

    # Save to database
    resume = Resume(
        user_id=user.id,
        filename=file.filename,
        file_type=file_type,
        raw_text=raw_text,
        file_hash=file_hash
    )
    db.add(resume)
    db.commit()
    db.refresh(resume)

    return resume

@router.get("", response_model=ResumeListResponse)
def list_resumes(db: Session = Depends(get_db)):
    resumes = db.query(Resume).order_by(Resume.uploaded_at.desc()).all()
    return {"total": len(resumes), "items": resumes}

@router.get("/{resume_id}", response_model=ResumeResponse)
def get_resume(resume_id: str, db: Session = Depends(get_db)):
    resume = db.query(Resume).filter(Resume.id == resume_id).first()
    if not resume:
        raise HTTPException(status_code=404, detail="Resume not found.")
    return resume

@router.delete("/{resume_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_resume(resume_id: str, db: Session = Depends(get_db)):
    resume = db.query(Resume).filter(Resume.id == resume_id).first()
    if not resume:
        raise HTTPException(status_code=404, detail="Resume not found.")

    # Fast bulk delete of dependent records to avoid slow cascading SQL constraints
    db.query(JobMatch).filter(JobMatch.resume_id == resume_id).delete(synchronize_session=False)
    db.query(CandidateProfile).filter(CandidateProfile.resume_id == resume_id).delete(synchronize_session=False)
    db.query(JobPreference).filter(JobPreference.resume_id == resume_id).delete(synchronize_session=False)
    
    db.delete(resume)
    db.commit()
    return None
