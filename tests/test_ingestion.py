import pytest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.services.ingestion import clean_text_or_html, compute_content_hash, JobIngestionService
from app.schemas.job import NormalizedJob
from app.core.database import Base
from app.collectors.date_utils import is_fresh_posting, parse_posted_at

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


def test_posted_date_parser_supports_relative_and_epoch_values():
    now = datetime(2026, 10, 23, 12, 0, tzinfo=timezone.utc)

    assert parse_posted_at("9 days ago", now=now) == now - timedelta(days=9)
    assert parse_posted_at("2 hours ago", now=now) == now - timedelta(hours=2)
    assert parse_posted_at(1761217200000) == datetime.fromtimestamp(
        1761217200, tz=timezone.utc
    )


def test_freshness_policy_accepts_only_known_dates_within_two_days():
    now = datetime(2026, 10, 23, 12, 0, tzinfo=timezone.utc)

    assert is_fresh_posting(now - timedelta(hours=47), 2, now=now) is True
    assert is_fresh_posting(now - timedelta(days=2, minutes=1), 2, now=now) is False
    assert is_fresh_posting(None, 2, now=now) is False
    assert is_fresh_posting(now + timedelta(hours=1), 2, now=now) is False

@pytest.mark.asyncio
async def test_job_ingestion_and_deduplication():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    testing_session = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    db = testing_session()
    now = datetime.now(timezone.utc)

    def make_job(source_job_id, posted_at):
        return NormalizedJob(
            source_id="freshness-test",
            source_job_id=source_job_id,
            title=f"Backend Engineer {source_job_id}",
            company="Example",
            location="Bengaluru",
            description="Python FastAPI role",
            posted_at=posted_at,
            application_url=f"https://jobs.example.org/{source_job_id}",
        )

    jobs = [
        make_job("recent", now - timedelta(hours=12)),
        make_job("stale", now - timedelta(days=3)),
        make_job("unknown", None),
    ]

    class FakeSource:
        source_name = "Freshness Test"

        async def search_jobs(self, **kwargs):
            return jobs

    fake_source = FakeSource()
    try:
        service = JobIngestionService()
        service.registry = SimpleNamespace(get=lambda source_id: fake_source)
        
        res1 = await service.ingest_from_source("freshness-test", db)
        assert res1["fetched"] == 3
        assert res1["inserted"] == 1
        assert res1["skipped_stale_or_unknown"] == 2
        assert res1["skipped_duplicates"] == 0

        res2 = await service.ingest_from_source("freshness-test", db)
        assert res2["fetched"] == 3
        assert res2["inserted"] == 0
        assert res2["skipped_duplicates"] == 1
        assert res2["skipped_stale_or_unknown"] == 2
    finally:
        db.close()
        Base.metadata.drop_all(bind=engine)
        engine.dispose()
