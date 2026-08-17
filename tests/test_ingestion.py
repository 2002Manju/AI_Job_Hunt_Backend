import pytest
from app.services.ingestion import clean_text_or_html, compute_content_hash, JobIngestionService
from app.schemas.job import NormalizedJob
from app.models.job import Job
from app.core.database import SessionLocal, init_db

def test_clean_html_utility():
    raw_html = "<p>We are hiring a <b>Senior Python Engineer</b> with <i>FastAPI</i> experience.</p><br/>"
    cleaned = clean_text_or_html(raw_html)
    assert "<p>" not in cleaned
    assert "<b>" not in cleaned
    assert cleaned == "We are hiring a Senior Python Engineer with FastAPI experience."

def test_content_hash_calculation():
    job1 = NormalizedJob(
        source_id="remotive",
        source_job_id="test_001",
        title="Backend Engineer",
        company="Acme Corp",
        location="Bengaluru",
        description="Build Python microservices with FastAPI and PostgreSQL.",
        application_url="https://example.com/apply"
    )
    job2 = NormalizedJob(
        source_id="remotive",
        source_job_id="test_001",
        title="Backend Engineer",
        company="Acme Corp",
        location="Bengaluru",
        description="Build Python microservices with FastAPI and PostgreSQL.",
        application_url="https://example.com/apply"
    )
    
    hash1 = compute_content_hash(job1)
    hash2 = compute_content_hash(job2)
    
    assert len(hash1) == 64
    assert hash1 == hash2

@pytest.mark.asyncio
async def test_job_ingestion_and_deduplication():
    init_db()
    db = SessionLocal()
    try:
        service = JobIngestionService()
        
        # Run first ingestion run
        res1 = await service.ingest_from_source("bengaluru_india", db)
        assert res1["fetched"] > 0
        assert res1["inserted"] >= 0

        # Run second ingestion run (Deduplication Check)
        res2 = await service.ingest_from_source("bengaluru_india", db)
        assert res2["fetched"] == res1["fetched"]
        assert res2["inserted"] == 0
        assert res2["skipped_duplicates"] == res1["fetched"]
    finally:
        db.close()
