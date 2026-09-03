import pytest
from fastapi.testclient import TestClient
import pymupdf
import docx
import io

from app.main import app
from app.utils.pdf_parser import extract_text_from_pdf
from app.utils.docx_parser import extract_text_from_docx

client = TestClient(app)

def create_sample_pdf_bytes(text: str) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 50), text)
    pdf_bytes = doc.tobytes()
    doc.close()
    return pdf_bytes

def create_sample_docx_bytes(text: str) -> bytes:
    doc = docx.Document()
    doc.add_paragraph(text)
    stream = io.BytesIO()
    doc.save(stream)
    return stream.getvalue()

def test_pdf_parser_utility():
    sample_text = "John Doe - Senior Full Stack Engineer"
    pdf_bytes = create_sample_pdf_bytes(sample_text)
    extracted = extract_text_from_pdf(pdf_bytes)
    assert sample_text in extracted

def test_docx_parser_utility():
    sample_text = "Jane Smith - AI/ML Systems Specialist"
    docx_bytes = create_sample_docx_bytes(sample_text)
    extracted = extract_text_from_docx(docx_bytes)
    assert sample_text in extracted

def test_upload_resume_pdf_endpoint():
    sample_text = "Alice Johnson - Cloud Solutions Architect"
    pdf_bytes = create_sample_pdf_bytes(sample_text)
    
    response = client.post(
        "/api/v1/resumes/upload",
        files={"file": ("alice_resume.pdf", pdf_bytes, "application/pdf")}
    )
    
    assert response.status_code == 201
    data = response.json()
    assert data["filename"] == "alice_resume.pdf"
    assert data["file_type"] == "pdf"
    assert "Alice Johnson" in data["raw_text"]
    assert "id" in data

    # Clean up test resume immediately so it never pollutes the production database
    resume_id = data.get("id")
    if resume_id:
        from app.core.database import SessionLocal
        from app.models.resume import Resume
        from app.models.candidate_profile import CandidateProfile
        from app.models.job_match import JobMatch
        import os
        db = SessionLocal()
        try:
            r = db.query(Resume).filter(Resume.id == resume_id).first()
            if r:
                fp = r.file_path
                db.query(JobMatch).filter(JobMatch.resume_id == resume_id).delete()
                db.query(CandidateProfile).filter(CandidateProfile.resume_id == resume_id).delete()
                db.delete(r)
                db.commit()
                if fp and os.path.exists(fp):
                    try:
                        os.remove(fp)
                    except Exception:
                        pass
        finally:
            db.close()

def test_upload_resume_invalid_filetype():
    response = client.post(
        "/api/v1/resumes/upload",
        files={"file": ("invalid_script.exe", b"binary content", "application/octet-stream")}
    )
    assert response.status_code == 400
    assert "Unsupported file type" in response.json()["detail"]

def test_list_resumes_endpoint():
    response = client.get("/api/v1/resumes")
    assert response.status_code == 200
    data = response.json()
    assert "total" in data
    assert "items" in data
    assert isinstance(data["items"], list)
