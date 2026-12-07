import os
import hashlib
from pathlib import Path
from typing import List
from fastapi import APIRouter, Depends, UploadFile, File, HTTPException, status, Query
from fastapi.responses import FileResponse, Response
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.resume import Resume
from app.models.user import User
from app.core.security import get_current_user
from app.models.candidate_profile import CandidateProfile
from app.models.job_match import JobMatch
from app.models.notification import Notification
from app.models.job_preference import JobPreference
from app.schemas.resume import ResumeResponse, ResumeListResponse
from app.utils.pdf_parser import extract_text_from_pdf
from app.utils.docx_parser import extract_text_from_docx

router = APIRouter(prefix="/resumes", tags=["resumes"])

MAX_FILE_SIZE = 10 * 1024 * 1024  # 10 MB

@router.post("/upload", response_model=ResumeResponse, status_code=status.HTTP_201_CREATED)
async def upload_resume(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if not file.filename:
        raise HTTPException(status_code=400, detail="Filename missing.")

    safe_original_filename = Path(file.filename).name
    if not safe_original_filename or safe_original_filename in {".", ".."}:
        raise HTTPException(status_code=400, detail="Invalid filename.")

    filename_lower = safe_original_filename.lower()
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

    # Save to database
    resume = Resume(
        user_id=current_user.id,
        filename=safe_original_filename,
        file_type=file_type,
        raw_text=raw_text,
        file_hash=file_hash
    )
    db.add(resume)
    db.commit()
    db.refresh(resume)

    # Persist physical file on disk for real document viewing
    try:
        upload_dir = os.path.join(os.getcwd(), "uploads", "resumes")
        os.makedirs(upload_dir, exist_ok=True)
        upload_root = Path(upload_dir).resolve()
        file_path_obj = (upload_root / f"{resume.id}_{safe_original_filename}").resolve()
        if not file_path_obj.is_relative_to(upload_root):
            raise ValueError("Invalid upload path.")
        with file_path_obj.open("wb") as f:
            f.write(file_bytes)
        resume.file_path = str(file_path_obj)
        db.commit()
    except Exception as e:
        pass

    return resume

@router.get("/{resume_id}/file")
def get_resume_file(
    resume_id: str,
    download: bool = False,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Serves the real uploaded resume document (PDF/DOCX) for viewing or downloading."""
    resume = db.query(Resume).filter(
        Resume.id == resume_id,
        Resume.user_id == current_user.id,
    ).first()
    if not resume:
        raise HTTPException(status_code=404, detail="Resume not found.")

    if resume.file_path and os.path.exists(resume.file_path):
        media_type = "application/pdf" if resume.file_type == "pdf" else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        if download:
            return FileResponse(
                resume.file_path,
                media_type=media_type,
                content_disposition_type="attachment",
                filename=resume.filename
            )
        else:
            return FileResponse(
                resume.file_path,
                media_type=media_type,
                headers={"Content-Disposition": "inline", "Cache-Control": "no-cache"}
            )

    # Fallback to plain text if binary file is not on disk
    return Response(
        content=resume.raw_text or "No content available.",
        media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": "inline; filename=\"resume.txt\""}
    )

@router.get("", response_model=ResumeListResponse)
def list_resumes(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    resumes = db.query(Resume).filter(
        Resume.user_id == current_user.id,
    ).order_by(Resume.uploaded_at.desc()).all()
    return {"total": len(resumes), "items": resumes}

@router.get("/versions", response_model=ResumeListResponse)
def list_resume_versions(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Lists the authenticated user's resume versions."""
    resumes = db.query(Resume).filter(
        Resume.user_id == current_user.id,
    ).order_by(Resume.uploaded_at.desc()).all()
    return {"total": len(resumes), "items": resumes}


@router.get("/active", response_model=ResumeResponse)
def get_active_resume(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Returns the authenticated user's active resume."""
    resume = db.query(Resume).filter(
        Resume.user_id == current_user.id,
        Resume.is_active.is_(True),
    ).order_by(Resume.uploaded_at.desc()).first()
    if not resume:
        resume = db.query(Resume).filter(
            Resume.user_id == current_user.id,
        ).order_by(Resume.uploaded_at.desc()).first()
    if not resume:
        raise HTTPException(status_code=404, detail="No resume found. Please upload a resume first.")
    return resume

@router.get("/{resume_id}", response_model=ResumeResponse)
def get_resume(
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
    return resume

@router.delete("/{resume_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_resume(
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

    # Fast bulk delete of dependent records to avoid slow cascading SQL constraints
    db.query(JobMatch).filter(JobMatch.resume_id == resume_id).delete(synchronize_session=False)
    db.query(CandidateProfile).filter(CandidateProfile.resume_id == resume_id).delete(synchronize_session=False)
    db.query(JobPreference).filter(JobPreference.resume_id == resume_id).delete(synchronize_session=False)
    
    db.delete(resume)
    db.commit()
    return None

@router.patch("/{resume_id}/label")
def label_resume(
    resume_id: str,
    label: str = Query(..., description="Label for this resume version e.g. 'React Focused', 'Python Backend'"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Sets a label/name for a specific resume version."""
    resume = db.query(Resume).filter(
        Resume.id == resume_id,
        Resume.user_id == current_user.id,
    ).first()
    if not resume:
        raise HTTPException(status_code=404, detail="Resume not found.")
    resume.label = label
    db.commit()
    return {"status": "success", "resume_id": resume_id, "label": label}


@router.patch("/{resume_id}/activate")
def activate_resume(
    resume_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Sets the specified resume as ACTIVE for job hunting.
    All other resumes for the same user are set to inactive.
    Only the active resume runs through the 3x daily job hunt cycle.
    """
    resume = db.query(Resume).filter(
        Resume.id == resume_id,
        Resume.user_id == current_user.id,
    ).first()
    if not resume:
        raise HTTPException(status_code=404, detail="Resume not found.")

    # Deactivate all other resumes for this user
    db.query(Resume).filter(
        Resume.user_id == current_user.id,
        Resume.id != resume_id
    ).update({"is_active": False}, synchronize_session=False)

    # Activate the selected resume
    resume.is_active = True
    db.commit()

    return {
        "status": "success",
        "message": f"Resume '{resume.label or resume.filename}' is now ACTIVE for job hunting.",
        "resume_id": resume_id,
        "label": resume.label,
        "filename": resume.filename
    }
