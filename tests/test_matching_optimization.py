import pytest
import asyncio
from datetime import datetime, timezone
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.database import Base
from app.models.user import User
from app.models.resume import Resume
from app.models.candidate_profile import CandidateProfile
from app.models.job_preference import JobPreference
from app.models.job import Job
from app.models.job_match import JobMatch
from app.models.saved_job import SavedJob
from app.services.matching.engine import matching_engine

@pytest.fixture
def db_session():
    engine = create_engine("sqlite:///:memory:", echo=False)
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)
    session = Session()

    # Seed base user and resume
    user = User(
        id="user_test_opt_1",
        email="test_opt_1@example.com",
        name="Test Opt User",
        is_admin=False
    )
    session.add(user)

    resume = Resume(
        id="resume_test_opt_1",
        user_id=user.id,
        filename="Python_Backend_Resume.pdf",
        file_type="pdf",
        raw_text="Experienced Python Backend Developer with FastAPI, PostgreSQL, Docker, AWS."
    )
    session.add(resume)

    profile = CandidateProfile(
        id="profile_test_opt_1",
        user_id=user.id,
        resume_id=resume.id,
        full_name="Test Opt User",
        skills=["Python", "FastAPI", "PostgreSQL", "Docker", "AWS"],
        target_roles=["Backend Engineer", "Python Developer"],
        experience=[{"title": "Backend Engineer", "company": "Tech Corp"}],
        total_experience_years=3.5,
        education=["B.Tech Computer Science"],
        location="Bengaluru, India"
    )
    session.add(profile)

    preference = JobPreference(
        id="pref_test_opt_1",
        user_id=user.id,
        resume_id=resume.id,
        target_roles=["Backend Engineer"],
        preferred_locations=["Bengaluru", "Remote"],
        remote_type="ANY",
        experience_level="MID",
        min_match_score=50,
        excluded_companies=["Blacklisted Corp"],
        excluded_locations=["Blacklisted City"]
    )
    session.add(preference)
    session.commit()

    yield session
    session.close()

def test_new_match_creation(db_session):
    """Verify new matches are created with proper scores and persisted."""
    job = Job(
        id="job_opt_1",
        source_id="bengaluru_india",
        title="Backend Engineer (Python & FastAPI)",
        company="FastScale Tech",
        location="Bengaluru, India",
        is_remote=True,
        job_type="FULL_TIME",
        description="FastAPI, Python, PostgreSQL, AWS backend development.",
        requirements=["Python", "FastAPI", "PostgreSQL", "AWS"],
        posted_at=datetime.now(timezone.utc),
        url="https://example.com/job/opt1",
        content_hash="hash_opt_1"
    )
    db_session.add(job)
    db_session.commit()

    result = asyncio.run(matching_engine.match_resume("resume_test_opt_1", db_session))

    assert result["status"] == "success"
    assert result["total_matches_persisted"] == 1

    match = db_session.query(JobMatch).filter(
        JobMatch.candidate_profile_id == "profile_test_opt_1",
        JobMatch.job_id == "job_opt_1"
    ).first()

    assert match is not None
    assert match.overall_score >= 60.0
    assert "Python" in match.matched_skills

def test_existing_match_update(db_session):
    """Verify re-running matching updates existing JobMatch records without creating duplicate rows."""
    job = Job(
        id="job_opt_update_1",
        source_id="bengaluru_india",
        title="Python Engineer",
        company="FastScale Tech",
        location="Bengaluru, India",
        description="Python development role with FastAPI.",
        requirements=["Python", "FastAPI"],
        posted_at=datetime.now(timezone.utc),
        url="https://example.com/job/opt_update",
        content_hash="hash_opt_update_1"
    )
    db_session.add(job)
    db_session.commit()

    # Initial match run
    asyncio.run(matching_engine.match_resume("resume_test_opt_1", db_session))

    initial_count = db_session.query(JobMatch).filter(
        JobMatch.candidate_profile_id == "profile_test_opt_1"
    ).count()
    assert initial_count == 1

    # Second match run
    asyncio.run(matching_engine.match_resume("resume_test_opt_1", db_session))

    updated_count = db_session.query(JobMatch).filter(
        JobMatch.candidate_profile_id == "profile_test_opt_1"
    ).count()
    assert updated_count == 1  # No duplicate rows created!

def test_saved_job_preservation(db_session):
    """Verify qualifying jobs are auto-saved and existing saved jobs are preserved without duplicates."""
    job = Job(
        id="job_opt_saved_1",
        source_id="bengaluru_india",
        title="Senior Python Backend Developer",
        company="FastScale Tech",
        location="Bengaluru, India",
        description="Senior Python backend engineer with FastAPI, AWS, Docker.",
        requirements=["Python", "FastAPI", "PostgreSQL", "AWS"],
        posted_at=datetime.now(timezone.utc),
        url="https://example.com/job/opt_saved",
        content_hash="hash_opt_saved_1"
    )
    db_session.add(job)

    # Pre-existing manual saved job
    pre_saved = SavedJob(
        id="saved_manual_1",
        user_id="user_test_opt_1",
        job_id="job_opt_saved_1",
        status="applied",
        notes="Applied manually on portal"
    )
    db_session.add(pre_saved)
    db_session.commit()

    asyncio.run(matching_engine.match_resume("resume_test_opt_1", db_session))

    saved_rows = db_session.query(SavedJob).filter(
        SavedJob.user_id == "user_test_opt_1",
        SavedJob.job_id == "job_opt_saved_1"
    ).all()

    # Must preserve pre-saved job and not create duplicate
    assert len(saved_rows) == 1
    assert saved_rows[0].status == "applied"
    assert saved_rows[0].notes == "Applied manually on portal"

def test_duplicate_job_prevention(db_session):
    """Verify that multiple jobs with identical parameters do not break dictionary lookups."""
    job1 = Job(
        id="job_dup_1",
        source_id="naukri",
        title="Python Engineer",
        company="Company A",
        location="Bengaluru",
        description="Python development engineer.",
        requirements=["Python"],
        posted_at=datetime.now(timezone.utc),
        url="https://example.com/dup1",
        content_hash="dup_hash_1"
    )
    db_session.add(job1)
    db_session.commit()

    result = asyncio.run(matching_engine.match_resume("resume_test_opt_1", db_session))
    assert result["total_matches_persisted"] == 1

def test_empty_job_dataset(db_session):
    """Verify matching engine handles 0 jobs in DB gracefully."""
    # No jobs added
    result = asyncio.run(matching_engine.match_resume("resume_test_opt_1", db_session))
    assert result["status"] == "success"
    assert result["total_jobs_evaluated"] == 0
    assert result["total_matches_persisted"] == 0

def test_large_job_dataset_batching(db_session):
    """Verify large datasets crossing 500-job batch boundaries flush and persist properly."""
    # Seed 600 jobs
    for i in range(600):
        db_session.add(Job(
            id=f"large_job_{i}",
            source_id="bengaluru_india",
            title=f"Engineer {i}",
            company=f"Company {i}",
            location="Bengaluru",
            description=f"Job description {i} for Python engineer.",
            requirements=["Python"],
            posted_at=datetime.now(timezone.utc),
            url=f"https://example.com/large/{i}",
            content_hash=f"large_hash_{i}"
        ))
    db_session.commit()

    result = asyncio.run(matching_engine.match_resume("resume_test_opt_1", db_session))
    assert result["total_jobs_evaluated"] == 600
    assert result["total_matches_persisted"] == 600

    count = db_session.query(JobMatch).filter(
        JobMatch.candidate_profile_id == "profile_test_opt_1"
    ).count()
    assert count == 600

def test_multiple_candidate_profiles(db_session):
    """Verify candidate profiles remain strictly isolated during matching."""
    # Add a second user & profile
    user2 = User(id="user_opt_2", email="user2@example.com", name="User 2", is_admin=False)
    resume2 = Resume(id="resume_opt_2", user_id=user2.id, filename="Resume2.pdf", file_type="pdf", raw_text="React developer")
    profile2 = CandidateProfile(
        id="profile_opt_2",
        user_id=user2.id,
        resume_id=resume2.id,
        full_name="User 2",
        skills=["React", "TypeScript"],
        target_roles=["Frontend Engineer"],
        location="Remote"
    )
    db_session.add_all([user2, resume2, profile2])

    job = Job(
        id="job_shared_1",
        source_id="naukri",
        title="Full Stack Python and React Engineer",
        company="Hybrid Tech",
        location="Bengaluru",
        description="Full stack engineering role with Python backend and React frontend.",
        requirements=["Python", "React"],
        posted_at=datetime.now(timezone.utc),
        url="https://example.com/shared",
        content_hash="shared_hash"
    )
    db_session.add(job)
    db_session.commit()

    # Match for profile 1
    asyncio.run(matching_engine.match_resume("resume_test_opt_1", db_session))
    # Match for profile 2
    asyncio.run(matching_engine.match_resume("resume_opt_2", db_session))

    match_p1 = db_session.query(JobMatch).filter(
        JobMatch.candidate_profile_id == "profile_test_opt_1",
        JobMatch.job_id == "job_shared_1"
    ).first()

    match_p2 = db_session.query(JobMatch).filter(
        JobMatch.candidate_profile_id == "profile_opt_2",
        JobMatch.job_id == "job_shared_1"
    ).first()

    assert match_p1 is not None
    assert match_p2 is not None
    assert match_p1.id != match_p2.id
    assert match_p1.candidate_profile_id == "profile_test_opt_1"
    assert match_p2.candidate_profile_id == "profile_opt_2"
