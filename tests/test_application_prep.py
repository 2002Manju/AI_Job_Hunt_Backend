from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.core.database import get_db
from app.core.security import create_access_token, hash_password
from app.main import app
from app.models.application import Application
from app.models.candidate_profile import CandidateProfile
from app.models.job import Job
from app.models.job_match import JobMatch
from app.models.resume import Resume
from app.models.user import User
from app.schemas.application import (
    ApplicationPreparationLLMOutput,
    PreparedQuestionAnswer,
)
from app.services.ai_service import ai_service
from app.services.cover_letter_service import cover_letter_service


@pytest.fixture
def phase5_env():
    """Provision clean isolated users, resumes, profiles, and jobs for Phase 5 tests."""
    db_gen = get_db()
    db = next(db_gen)
    try:
        db.query(Application).delete()
        db.query(JobMatch).delete()
        db.query(CandidateProfile).delete()
        db.query(Resume).delete()
        db.query(Job).delete()
        db.query(User).delete()
        db.commit()

        user_a = User(
            id="p5-user-a",
            email="p5a@example.com",
            name="Candidate A",
            hashed_password=hash_password("TestPass123!"),
            is_admin=False,
        )
        user_b = User(
            id="p5-user-b",
            email="p5b@example.com",
            name="Candidate B",
            hashed_password=hash_password("TestPass123!"),
            is_admin=False,
        )
        db.add_all([user_a, user_b])
        db.flush()

        resume_a = Resume(
            id="p5-resume-a",
            user_id=user_a.id,
            filename="candidate_a.pdf",
            file_type="pdf",
            raw_text="Candidate A - 5 years Python, FastAPI, PostgreSQL experience in Bengaluru.",
            is_active=True,
        )
        resume_b = Resume(
            id="p5-resume-b",
            user_id=user_b.id,
            filename="candidate_b.pdf",
            file_type="pdf",
            raw_text="Candidate B - 3 years React and TypeScript.",
            is_active=True,
        )
        db.add_all([resume_a, resume_b])
        db.flush()

        profile_a = CandidateProfile(
            id="p5-profile-a",
            user_id=user_a.id,
            resume_id=resume_a.id,
            full_name="Candidate A",
            email="p5a@example.com",
            location="Bengaluru, Karnataka, India",
            summary="Senior Python Backend Engineer",
            skills=["Python", "FastAPI", "PostgreSQL"],
            total_experience_years=5.0,
        )
        profile_b = CandidateProfile(
            id="p5-profile-b",
            user_id=user_b.id,
            resume_id=resume_b.id,
            full_name="Candidate B",
            email="p5b@example.com",
            location="Mysuru, Karnataka, India",
            summary="Frontend Engineer",
            skills=["React", "TypeScript"],
            total_experience_years=3.0,
        )
        db.add_all([profile_a, profile_b])

        job_1 = Job(
            id="p5-job-1",
            source_id="greenhouse_india",
            title="Senior Python Engineer",
            company="Acme Cloud",
            location="Bengaluru, Karnataka, India",
            work_mode="HYBRID",
            location_priority="P1",
            location_eligibility="ELIGIBLE",
            description="Build scalable Python and FastAPI microservices.",
            url="https://boards.greenhouse.io/acme/jobs/123",
            content_hash="p5-hash-1",
            posted_at=datetime.now(timezone.utc),
        )
        job_2 = Job(
            id="p5-job-2",
            source_id="lever_india",
            title="Backend Platform Engineer",
            company="Beta Systems",
            location="Bengaluru, Karnataka, India",
            work_mode="REMOTE",
            location_priority="P3",
            location_eligibility="ELIGIBLE",
            description="Distributed backend services in Python.",
            url="http://localhost:9000/internal-only",
            content_hash="p5-hash-2",
            posted_at=datetime.now(timezone.utc),
        )
        db.add_all([job_1, job_2])
        db.commit()

        token_a = create_access_token(user_a.id, user_a.email)
        token_b = create_access_token(user_b.id, user_b.email)

        yield {
            "client": TestClient(app),
            "db": db,
            "headers_a": {"Authorization": f"Bearer {token_a}"},
            "headers_b": {"Authorization": f"Bearer {token_b}"},
            "user_a_id": user_a.id,
            "user_b_id": user_b.id,
            "job_1_id": job_1.id,
            "job_2_id": job_2.id,
        }
    finally:
        db_gen.close()


def test_prepare_application_success_with_verified_facts_and_custom_questions(phase5_env, monkeypatch):
    client = phase5_env["client"]
    headers_a = phase5_env["headers_a"]
    job_1_id = phase5_env["job_1_id"]

    # Persist verified application_facts on CandidateProfile first
    put_resp = client.put(
        "/api/v1/profiles/me",
        headers=headers_a,
        json={
            "application_facts": {
                "notice_period_days": 30,
                "current_ctc": "24 LPA",
                "expected_ctc": "30 LPA",
                "work_authorization": "Indian Citizen - No sponsorship needed",
                "willing_to_relocate": True,
                "preferred_work_modes": ["HYBRID", "REMOTE"],
                "linkedin_url": "https://linkedin.com/in/candidate-a",
            }
        },
    )
    assert put_resp.status_code == 200, put_resp.text
    assert put_resp.json()["application_facts"]["notice_period_days"] == 30

    monkeypatch.setattr(
        cover_letter_service,
        "generate",
        AsyncMock(return_value="Dear Acme Cloud team, I bring 5 years of Python & FastAPI experience."),
    )
    monkeypatch.setattr(
        ai_service,
        "generate_structured",
        AsyncMock(
            return_value=ApplicationPreparationLLMOutput(
                answers=[
                    PreparedQuestionAnswer(
                        question_key="relevant_experience",
                        question="Briefly summarize your relevant experience and key skills for this role.",
                        answer="5 years building Python, FastAPI, and PostgreSQL backend systems.",
                        source_evidence="CandidateProfile.skills & total_experience_years",
                        confidence="HIGH",
                        requires_user_input=False,
                    ),
                    PreparedQuestionAnswer(
                        question="Why do you want to join Acme Cloud?",
                        answer="Acme Cloud's Python and FastAPI microservices align with my 5 years of backend work.",
                        source_evidence="CandidateProfile.summary & Job.description",
                        confidence="MEDIUM",
                        requires_user_input=False,
                    ),
                ]
            )
        ),
    )

    resp = client.post(
        f"/api/v1/applications/prepare/{job_1_id}",
        headers=headers_a,
        json={"questions": ["Why do you want to join Acme Cloud?"]},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["status"] == "READY_FOR_REVIEW"
    assert data["missing_fields"] == []
    assert "Acme Cloud" in data["cover_letter_text"]
    assert data["application_url"] == "https://boards.greenhouse.io/acme/jobs/123"
    assert len(data["prepared_answers"]) == 7  # 6 built-in + 1 custom
    assert all(ans["source_evidence"] for ans in data["prepared_answers"])


def test_missing_facts_and_anti_hallucination_override(phase5_env, monkeypatch):
    client = phase5_env["client"]
    headers_a = phase5_env["headers_a"]
    job_2_id = phase5_env["job_2_id"]

    monkeypatch.setattr(
        cover_letter_service,
        "generate",
        AsyncMock(return_value="Tailored cover letter for Beta Systems."),
    )
    # Simulate an LLM trying to hallucinate notice_period & expected_ctc even though facts are missing!
    monkeypatch.setattr(
        ai_service,
        "generate_structured",
        AsyncMock(
            return_value=ApplicationPreparationLLMOutput(
                answers=[
                    PreparedQuestionAnswer(
                        question_key="notice_period",
                        question="What is your notice period or earliest available start date?",
                        answer="15 days",  # Hallucinated!
                        source_evidence="Assumed standard notice",
                        confidence="HIGH",
                        requires_user_input=False,
                    ),
                    PreparedQuestionAnswer(
                        question_key="expected_ctc",
                        question="What is your current and expected compensation (CTC)?",
                        answer="35 LPA",  # Hallucinated!
                        source_evidence="Estimated market rate",
                        confidence="HIGH",
                        requires_user_input=False,
                    ),
                ]
            )
        ),
    )

    resp = client.post(f"/api/v1/applications/prepare/{job_2_id}", headers=headers_a)
    assert resp.status_code == 200, resp.text
    data = resp.json()

    assert data["status"] == "NEEDS_INPUT"
    # Private/localhost job_2 URL must be stripped (never fabricated)
    assert data["application_url"] is None
    for key in ("notice_period_days", "expected_ctc", "work_authorization", "willing_to_relocate", "linkedin_url"):
        assert key in data["missing_fields"]

    by_key = {a["question_key"]: a for a in data["prepared_answers"]}
    assert by_key["notice_period"]["requires_user_input"] is True
    assert "[NEEDS USER INPUT]" in by_key["notice_period"]["answer"]
    assert "15 days" not in by_key["notice_period"]["answer"]
    assert by_key["expected_ctc"]["requires_user_input"] is True
    assert "35 LPA" not in by_key["expected_ctc"]["answer"]


def test_application_facts_persistence_and_draft_edit_transitions(phase5_env, monkeypatch):
    client = phase5_env["client"]
    headers_a = phase5_env["headers_a"]
    job_1_id = phase5_env["job_1_id"]
    db = phase5_env["db"]

    monkeypatch.setattr(
        cover_letter_service,
        "generate",
        AsyncMock(return_value="Initial cover letter."),
    )
    monkeypatch.setattr(ai_service, "generate_structured", AsyncMock(return_value=None))

    # First prepare with no application_facts -> NEEDS_INPUT
    prep_resp = client.post(f"/api/v1/applications/prepare/{job_1_id}", headers=headers_a)
    assert prep_resp.status_code == 200
    draft = prep_resp.json()
    assert draft["status"] == "NEEDS_INPUT"
    app_id = draft["id"]

    # Fill all missing answers via PUT /api/v1/applications/{id} -> transitions to READY_FOR_REVIEW
    filled_answers = []
    for item in draft["prepared_answers"]:
        updated = dict(item)
        if updated["requires_user_input"]:
            updated["answer"] = "Candidate confirmed answer"
            updated["requires_user_input"] = False
            updated["confidence"] = "HIGH"
            updated["missing_fields"] = []
        filled_answers.append(updated)

    edit_resp = client.put(
        f"/api/v1/applications/{app_id}",
        headers=headers_a,
        json={
            "cover_letter_text": "Edited cover letter text.",
            "prepared_answers": filled_answers,
            "notes": "Reviewed by candidate",
        },
    )
    assert edit_resp.status_code == 200, edit_resp.text
    edited = edit_resp.json()
    assert edited["status"] == "READY_FOR_REVIEW"
    assert edited["missing_fields"] == []
    assert edited["cover_letter_text"] == "Edited cover letter text."
    assert len(edited["status_history"]) >= 2

    # Locked statuses (e.g. SUBMITTED) cannot be edited or overwritten
    row = db.query(Application).filter(Application.id == app_id).first()
    row.status = "SUBMITTED"
    db.commit()

    locked_edit = client.put(
        f"/api/v1/applications/{app_id}",
        headers=headers_a,
        json={"notes": "Should fail"},
    )
    assert locked_edit.status_code == 409


def test_duplicate_draft_prevention_and_regenerate(phase5_env, monkeypatch):
    client = phase5_env["client"]
    headers_a = phase5_env["headers_a"]
    job_1_id = phase5_env["job_1_id"]
    db = phase5_env["db"]

    monkeypatch.setattr(cover_letter_service, "generate", AsyncMock(return_value="Draft v1"))
    monkeypatch.setattr(ai_service, "generate_structured", AsyncMock(return_value=None))

    r1 = client.post(f"/api/v1/applications/prepare/{job_1_id}", headers=headers_a)
    assert r1.status_code == 200
    r2 = client.post(f"/api/v1/applications/prepare/{job_1_id}", headers=headers_a)
    assert r2.status_code == 200
    assert r1.json()["id"] == r2.json()["id"]
    assert db.query(Application).filter(Application.user_id == phase5_env["user_a_id"]).count() == 1

    # Regenerate updates the existing row in place
    monkeypatch.setattr(cover_letter_service, "generate", AsyncMock(return_value="Draft v2"))
    r3 = client.post(
        f"/api/v1/applications/prepare/{job_1_id}",
        headers=headers_a,
        json={"regenerate": True},
    )
    assert r3.status_code == 200
    assert r3.json()["id"] == r1.json()["id"]
    assert r3.json()["cover_letter_text"] == "Draft v2"
    assert db.query(Application).filter(Application.user_id == phase5_env["user_a_id"]).count() == 1


def test_user_ownership_isolation(phase5_env, monkeypatch):
    client = phase5_env["client"]
    headers_a = phase5_env["headers_a"]
    headers_b = phase5_env["headers_b"]
    job_1_id = phase5_env["job_1_id"]

    monkeypatch.setattr(cover_letter_service, "generate", AsyncMock(return_value="User A letter"))
    monkeypatch.setattr(ai_service, "generate_structured", AsyncMock(return_value=None))

    prep_a = client.post(f"/api/v1/applications/prepare/{job_1_id}", headers=headers_a)
    assert prep_a.status_code == 200
    app_a_id = prep_a.json()["id"]

    # User B cannot read, list, or edit User A's draft
    assert client.get(f"/api/v1/applications/{app_a_id}", headers=headers_b).status_code == 404
    assert (
        client.put(
            f"/api/v1/applications/{app_a_id}",
            headers=headers_b,
            json={"notes": "Unauthorized"},
        ).status_code
        == 404
    )
    list_b = client.get("/api/v1/applications", headers=headers_b)
    assert list_b.status_code == 200
    assert list_b.json()["total"] == 0


def test_ai_failure_graceful_deterministic_fallback(phase5_env, monkeypatch):
    client = phase5_env["client"]
    headers_a = phase5_env["headers_a"]
    job_1_id = phase5_env["job_1_id"]

    client.put(
        "/api/v1/profiles/me",
        headers=headers_a,
        json={"application_facts": {"notice_period_days": 15}},
    )

    monkeypatch.setattr(cover_letter_service, "generate", AsyncMock(return_value=None))
    monkeypatch.setattr(
        ai_service,
        "generate_structured",
        AsyncMock(side_effect=RuntimeError("All AI providers failed")),
    )

    resp = client.post(f"/api/v1/applications/prepare/{job_1_id}", headers=headers_a)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["status"] == "NEEDS_INPUT"

    by_key = {a["question_key"]: a for a in data["prepared_answers"]}
    assert by_key["notice_period"]["answer"] == "15 days"
    assert by_key["notice_period"]["requires_user_input"] is False
    assert "5.0 years" in by_key["relevant_experience"]["answer"]
    assert by_key["expected_ctc"]["requires_user_input"] is True


def test_cover_letter_endpoint_compatibility_and_save_draft(phase5_env, monkeypatch):
    client = phase5_env["client"]
    headers_a = phase5_env["headers_a"]
    job_1_id = phase5_env["job_1_id"]
    db = phase5_env["db"]

    monkeypatch.setattr(
        cover_letter_service,
        "generate",
        AsyncMock(return_value="Tailored cover letter saved via jobs endpoint."),
    )

    # Default save_draft=false preserves legacy payload and creates no Application row
    resp_default = client.post(
        f"/api/v1/jobs/{job_1_id}/cover-letter?send_telegram=false",
        headers=headers_a,
    )
    assert resp_default.status_code == 200, resp_default.text
    payload_default = resp_default.json()
    assert payload_default["status"] == "success"
    assert payload_default["cover_letter"] == "Tailored cover letter saved via jobs endpoint."
    assert "application_id" not in payload_default
    assert db.query(Application).count() == 0

    # With save_draft=true, persists the cover letter into an Application draft
    resp_saved = client.post(
        f"/api/v1/jobs/{job_1_id}/cover-letter?send_telegram=false&save_draft=true",
        headers=headers_a,
    )
    assert resp_saved.status_code == 200, resp_saved.text
    payload_saved = resp_saved.json()
    assert payload_saved["application_id"]
    assert payload_saved["draft_status"] == "READY_FOR_REVIEW"
    assert db.query(Application).count() == 1


def test_existing_profile_endpoint_compatibility(phase5_env):
    client = phase5_env["client"]
    headers_a = phase5_env["headers_a"]

    get_resp = client.get("/api/v1/profiles/me", headers=headers_a)
    assert get_resp.status_code == 200
    assert get_resp.json()["full_name"] == "Candidate A"

    put_resp = client.put(
        "/api/v1/profiles/me",
        headers=headers_a,
        json={"summary": "Updated summary without application_facts"},
    )
    assert put_resp.status_code == 200
    assert put_resp.json()["summary"] == "Updated summary without application_facts"


def test_unmigrated_database_compatibility(tmp_path: Path):
    """Verify legacy DB schemas without Phase 5 columns degrade cleanly without 500 errors."""
    legacy_db_path = tmp_path / "legacy_unmigrated.db"
    legacy_engine = create_engine(
        f"sqlite:///{legacy_db_path.as_posix()}",
        connect_args={"check_same_thread": False},
    )
    LegacySessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=legacy_engine)

    with legacy_engine.begin() as conn:
        conn.execute(text(
            "CREATE TABLE users ("
            "id VARCHAR PRIMARY KEY, email VARCHAR, name VARCHAR, hashed_password VARCHAR, "
            "raw_password VARCHAR, is_admin BOOLEAN DEFAULT 0, api_quota_limit INTEGER DEFAULT 200, "
            "rapidapi_key VARCHAR, portal_usage JSON, telegram_chat_id VARCHAR, "
            "last_login DATETIME, created_at DATETIME, updated_at DATETIME)"
        ))
        conn.execute(text("CREATE TABLE resumes (id VARCHAR PRIMARY KEY, user_id VARCHAR, filename VARCHAR, file_type VARCHAR, raw_text TEXT, is_active BOOLEAN DEFAULT 1, uploaded_at DATETIME)"))
        conn.execute(text(
            "CREATE TABLE candidate_profiles ("
            "id VARCHAR PRIMARY KEY, user_id VARCHAR, resume_id VARCHAR, full_name VARCHAR, "
            "email VARCHAR, phone VARCHAR, location VARCHAR, summary TEXT, skills JSON, "
            "experience JSON, education JSON, target_roles JSON, total_experience_years FLOAT, "
            "vector_embedding JSON, created_at DATETIME, updated_at DATETIME)"
        ))
        conn.execute(text(
            "CREATE TABLE jobs ("
            "id VARCHAR PRIMARY KEY, company_id VARCHAR, source_id VARCHAR, external_id VARCHAR, "
            "title VARCHAR, company VARCHAR, location VARCHAR, is_remote BOOLEAN, work_mode VARCHAR, "
            "city VARCHAR, state VARCHAR, country VARCHAR, remote_scope VARCHAR, "
            "location_eligibility VARCHAR, location_priority VARCHAR, location_reason TEXT, "
            "job_type VARCHAR, salary_range VARCHAR, description TEXT, requirements JSON, "
            "url VARCHAR, content_hash VARCHAR, vector_embedding JSON, posted_at DATETIME, ingested_at DATETIME)"
        ))
        conn.execute(text(
            "CREATE TABLE applications ("
            "id VARCHAR PRIMARY KEY, user_id VARCHAR, job_id VARCHAR, status VARCHAR, "
            "notes TEXT, applied_at DATETIME, updated_at DATETIME)"
        ))
        conn.execute(text("INSERT INTO users (id, email, name, hashed_password) VALUES ('leg-u1', 'leg@example.com', 'Legacy User', 'hash')"))
        conn.execute(text("INSERT INTO candidate_profiles (id, user_id, full_name, summary) VALUES ('leg-p1', 'leg-u1', 'Legacy User', 'Old summary')"))
        conn.execute(text("INSERT INTO jobs (id, source_id, title, company, description, url, content_hash) VALUES ('leg-j1', 'lever_india', 'Engineer', 'LegacyCo', 'Desc', 'https://jobs.lever.co/legacy/1', 'lh1')"))
        conn.execute(text("INSERT INTO applications (id, user_id, job_id, status, notes) VALUES ('leg-a1', 'leg-u1', 'leg-j1', 'applied', 'Legacy note')"))

    def _override_get_db():
        s = LegacySessionLocal()
        try:
            yield s
        finally:
            s.close()

    token = create_access_token("leg-u1", "leg@example.com")
    headers = {"Authorization": f"Bearer {token}"}
    app.dependency_overrides[get_db] = _override_get_db
    try:
        client = TestClient(app)

        # Profile GET & standard PUT work cleanly without application_facts column
        p_get = client.get("/api/v1/profiles/me", headers=headers)
        assert p_get.status_code == 200, p_get.text
        assert p_get.json()["application_facts"] is None

        p_put_ok = client.put("/api/v1/profiles/me", headers=headers, json={"summary": "Updated legacy"})
        assert p_put_ok.status_code == 200

        # Updating application_facts on unmigrated DB fails cleanly with 409 (not 500)
        p_put_facts = client.put(
            "/api/v1/profiles/me",
            headers=headers,
            json={"application_facts": {"notice_period_days": 30}},
        )
        assert p_put_facts.status_code == 409

        # Listing legacy applications works cleanly
        a_list = client.get("/api/v1/applications", headers=headers)
        assert a_list.status_code == 200, a_list.text
        assert a_list.json()["total"] == 1
        assert a_list.json()["items"][0]["notes"] == "Legacy note"

        # Preparing a new draft on unmigrated DB returns clean 409
        a_prep = client.post("/api/v1/applications/prepare/leg-j1", headers=headers)
        assert a_prep.status_code == 409
    finally:
        app.dependency_overrides.pop(get_db, None)
        legacy_engine.dispose()
