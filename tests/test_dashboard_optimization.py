import pytest
from datetime import datetime, timezone
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.database import Base
from app.models.user import User
from app.models.resume import Resume
from app.models.job import Job
from app.models.job_match import JobMatch
from app.models.job_preference import JobPreference
from app.models.saved_job import SavedJob
from app.models.agent_run import AgentRun
from app.api.dashboard import get_dashboard_stats

@pytest.fixture
def db_session():
    # Allow source_id to be nullable in the test schema to test NULL source handling
    orig_nullable = Job.__table__.c.source_id.nullable
    Job.__table__.c.source_id.nullable = True

    engine = create_engine("sqlite:///:memory:", echo=False)
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)
    session = Session()

    yield session

    session.close()
    Job.__table__.c.source_id.nullable = orig_nullable

def make_job(id: str, source_id: str = "direct", title: str = "Software Engineer", company: str = "Acme Inc", **kwargs) -> Job:
    """Helper to create valid Job instances with all required fields."""
    return Job(
        id=id,
        source_id=source_id,
        title=title,
        company=company,
        location=kwargs.get("location", "Bengaluru, India"),
        description=kwargs.get("description", "Job description for testing"),
        url=kwargs.get("url", f"https://example.com/jobs/{id}"),
        content_hash=kwargs.get("content_hash", f"hash_{id}"),
        posted_at=kwargs.get("posted_at", datetime.now(timezone.utc)),
    )

def test_empty_database_behavior(db_session):
    """Test dashboard stats on an empty database (zero rows)."""
    user = User(id="user_empty", email="empty@example.com", name="Empty User", is_admin=False)
    db_session.add(user)
    db_session.commit()

    res = get_dashboard_stats(user_id=None, db=db_session, current_user=user)
    assert res["status"] == "success"
    assert res["kpi"]["total_jobs"] == 0
    assert res["kpi"]["total_resumes"] == 0
    assert res["kpi"]["high_matches"] == 0
    assert res["kpi"]["active_preferences"] == 0
    assert res["kpi"]["total_applications"] == 0
    assert res["top_matches"] == []
    for portal, count in res["portal_counts"].items():
        assert count == 0

def test_null_source_identifiers(db_session):
    """Test jobs with NULL source_id are handled without error or misclassification."""
    user = User(id="user_null", email="null@example.com", name="Null User", is_admin=False)
    db_session.add(user)

    # Add jobs with None as source_id
    for i in range(3):
        db_session.add(make_job(
            id=f"job_null_{i}",
            source_id=None,
            title=f"Engineer {i}",
            company=f"Company {i}"
        ))
    db_session.commit()

    res = get_dashboard_stats(user_id=None, db=db_session, current_user=user)
    assert res["kpi"]["total_jobs"] == 3
    # None of the portals should match NULL source_id
    for portal, count in res["portal_counts"].items():
        assert count == 0

def test_dashboard_statistics_and_source_counts(db_session):
    """Test accurate KPI counts and portal breakdown aggregation."""
    user = User(
        id="user_full",
        email="full@example.com",
        name="Full User",
        is_admin=False,
        portal_usage={"naukri": 12, "linkedin": 8}
    )
    db_session.add(user)

    # Add resume, preference, application
    resume = Resume(id="res_full_1", user_id=user.id, filename="MyCV.pdf", file_type="pdf", raw_text="Sample text")
    db_session.add(resume)
    pref = JobPreference(id="pref_full_1", user_id=user.id, target_roles=["DevOps"])
    db_session.add(pref)

    # Seed portals
    portal_specs = [
        ("naukri_api", 4),
        ("linkedin_scraper", 3),
        ("indeed_portal", 2),
        ("jsearch_api", 1), # should count toward indeed
        ("greenhouse_board", 2),
        ("lever_postings", 2),
        ("wellfound_startups", 3),
        ("foundit_portal", 1),
        ("bengaluru_careers", 2), # should count toward direct
        ("direct_portal", 1),    # should count toward direct
    ]
    all_jobs = []
    job_idx = 0
    for src, count in portal_specs:
        for _ in range(count):
            j = make_job(
                id=f"job_spec_{job_idx}",
                source_id=src,
                title=f"Role {job_idx}",
                company=f"Company {job_idx}"
            )
            db_session.add(j)
            all_jobs.append(j)
            job_idx += 1

    # 1 Saved Job
    db_session.add(SavedJob(id="saved_full_1", user_id=user.id, job_id=all_jobs[0].id))

    # 2 Matches (1 >= 75 score, 1 < 75 score)
    db_session.add(JobMatch(
        id="match_high",
        candidate_profile_id="prof_1",
        resume_id=resume.id,
        job_id=all_jobs[0].id,
        overall_score=82.0
    ))
    db_session.add(JobMatch(
        id="match_low",
        candidate_profile_id="prof_1",
        resume_id=resume.id,
        job_id=all_jobs[1].id,
        overall_score=60.0
    ))

    db_session.commit()

    res = get_dashboard_stats(user_id=None, db=db_session, current_user=user)

    assert res["kpi"]["total_resumes"] == 1
    assert res["kpi"]["total_jobs"] == 21
    assert res["kpi"]["high_matches"] == 1 # only >= 75
    assert res["kpi"]["active_preferences"] == 1
    assert res["kpi"]["total_applications"] == 1

    assert res["portal_counts"]["naukri"] == 4
    assert res["portal_counts"]["linkedin"] == 3
    assert res["portal_counts"]["indeed"] == 3 # 2 indeed + 1 jsearch
    assert res["portal_counts"]["greenhouse"] == 2
    assert res["portal_counts"]["lever"] == 2
    assert res["portal_counts"]["wellfound"] == 3
    assert res["portal_counts"]["foundit"] == 1
    assert res["portal_counts"]["direct"] == 3 # 2 bengaluru + 1 direct

def test_multi_user_isolation(db_session):
    """Test complete candidate data isolation across multiple users."""
    user_a = User(id="user_a", email="a@example.com", name="User A", is_admin=False)
    user_b = User(id="user_b", email="b@example.com", name="User B", is_admin=False)
    db_session.add_all([user_a, user_b])

    res_a = Resume(id="res_a", user_id=user_a.id, filename="A.pdf", file_type="pdf", raw_text="CV A")
    res_b = Resume(id="res_b", user_id=user_b.id, filename="B.pdf", file_type="pdf", raw_text="CV B")
    db_session.add_all([res_a, res_b])

    job = make_job(id="job_shared", source_id="direct", title="Lead", company="Acme")
    db_session.add(job)

    db_session.add(JobMatch(id="match_a", candidate_profile_id="p_a", resume_id=res_a.id, job_id=job.id, overall_score=92.0))
    db_session.add(JobMatch(id="match_b", candidate_profile_id="p_b", resume_id=res_b.id, job_id=job.id, overall_score=88.0))

    db_session.add(SavedJob(id="save_a", user_id=user_a.id, job_id=job.id))
    db_session.commit()

    # User A stats
    stats_a = get_dashboard_stats(user_id=None, db=db_session, current_user=user_a)
    assert stats_a["kpi"]["total_resumes"] == 1
    assert stats_a["kpi"]["total_applications"] == 1
    assert stats_a["kpi"]["high_matches"] == 1
    assert len(stats_a["top_matches"]) == 1
    assert stats_a["top_matches"][0]["match_id"] == "match_a"
    assert stats_a["top_matches"][0]["resume_filename"] == "A.pdf"

    # User B stats
    stats_b = get_dashboard_stats(user_id=None, db=db_session, current_user=user_b)
    assert stats_b["kpi"]["total_resumes"] == 1
    assert stats_b["kpi"]["total_applications"] == 0 # User B has no saved jobs
    assert stats_b["kpi"]["high_matches"] == 1
    assert len(stats_b["top_matches"]) == 1
    assert stats_b["top_matches"][0]["match_id"] == "match_b"
    assert stats_b["top_matches"][0]["resume_filename"] == "B.pdf"

def test_top_matches_ordering_and_deduplication(db_session):
    """Test top matches are sorted desc by score, deduplicated by company+title, and capped at 5."""
    user = User(id="user_top", email="top@example.com", name="Top User", is_admin=False)
    resume = Resume(id="res_top", user_id=user.id, filename="TopCV.pdf", file_type="pdf", raw_text="Top CV")
    db_session.add_all([user, resume])

    # Create 7 jobs
    # Jobs 0 & 1 have duplicate company & title
    jobs = []
    for i in range(7):
        company = "Acme Corp" if i in (0, 1) else f"Company {i}"
        title = "Senior Architect" if i in (0, 1) else f"Title {i}"
        j = make_job(id=f"job_top_{i}", source_id="direct", title=title, company=company)
        db_session.add(j)
        jobs.append(j)

    scores = [95.0, 93.0, 90.0, 85.0, 82.0, 80.0, 78.0]
    for i in range(7):
        db_session.add(JobMatch(
            id=f"match_top_{i}",
            candidate_profile_id="p_top",
            resume_id=resume.id,
            job_id=jobs[i].id,
            overall_score=scores[i]
        ))
    db_session.commit()

    res = get_dashboard_stats(user_id=None, db=db_session, current_user=user)
    top_matches = res["top_matches"]

    # Deduplicated: Acme Corp / Senior Architect should only appear once (highest score 95.0)
    assert len(top_matches) == 5
    assert top_matches[0]["overall_score"] == 95.0
    assert top_matches[0]["job"]["company"] == "Acme Corp"

    # Verify score ordering is descending
    returned_scores = [m["overall_score"] for m in top_matches]
    assert returned_scores == sorted(returned_scores, reverse=True)
    # The duplicate (score 93.0) was excluded
    assert 93.0 not in returned_scores

def test_missing_related_records_outer_join(db_session):
    """Test that a match pointing to a deleted or non-existent resume handles gracefully."""
    user = User(id="user_orphan", email="orphan@example.com", name="Orphan User", is_admin=False)
    resume = Resume(id="res_valid", user_id=user.id, filename="Valid.pdf", file_type="pdf", raw_text="Valid CV")
    db_session.add_all([user, resume])

    job = make_job(id="job_orphan", source_id="direct", title="Dev", company="Tech")
    db_session.add(job)

    # Match has resume_id that exists in user_resume_ids list, but Resume row is deleted
    db_session.add(JobMatch(
        id="match_orphan",
        candidate_profile_id="p_orph",
        resume_id="res_valid",
        job_id=job.id,
        overall_score=88.0
    ))
    db_session.commit()

    # Delete resume row directly to simulate orphan match
    db_session.delete(resume)
    db_session.commit()

    # Pass target_user_id; candidate_resumes is empty so user_resume_ids is empty
    # Verify no crash
    res = get_dashboard_stats(user_id=None, db=db_session, current_user=user)
    assert res["status"] == "success"
    assert res["top_matches"] == []

def test_authorization_cross_user_forbidden(db_session):
    """Test candidate cannot request another candidate's dashboard."""
    user_alice = User(id="alice_1", email="alice@example.com", name="Alice", is_admin=False)
    user_bob = User(id="bob_2", email="bob@example.com", name="Bob", is_admin=False)
    db_session.add_all([user_alice, user_bob])
    db_session.commit()

    with pytest.raises(HTTPException) as excinfo:
        get_dashboard_stats(user_id="bob_2", db=db_session, current_user=user_alice)
    assert excinfo.value.status_code == 403
    assert "You cannot view another candidate's dashboard" in excinfo.value.detail

def test_admin_viewing_candidate_dashboard(db_session):
    """Test admin user can view any candidate's dashboard."""
    admin = User(id="admin_1", email="admin@example.com", name="Admin", is_admin=True)
    candidate = User(id="cand_1", email="cand@example.com", name="Cand", is_admin=False)
    db_session.add_all([admin, candidate])

    cand_res = Resume(id="res_cand", user_id=candidate.id, filename="CandCV.pdf", file_type="pdf", raw_text="Cand CV")
    db_session.add(cand_res)
    db_session.commit()

    res = get_dashboard_stats(user_id="cand_1", db=db_session, current_user=admin)
    assert res["status"] == "success"
    assert res["user_id"] == "cand_1"
    assert res["kpi"]["total_resumes"] == 1
