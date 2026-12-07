import asyncio
from datetime import datetime, timedelta, timezone
import json
from typing import List

from fastapi.testclient import TestClient
from pydantic import BaseModel, ValidationError
import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import settings
from app.core.database import Base, get_db
from app.core.security import create_access_token, hash_password
from app.main import app
from app.models.candidate_profile import CandidateProfile
from app.models.job import Job
from app.models.job_match import JobMatch
from app.models.job_preference import JobPreference
from app.models.resume import Resume
from app.models.user import User
from app.providers.gemini_provider import GeminiProvider
from app.providers.groq_provider import GroqProvider
from app.providers.ollama_provider import OllamaProvider
from app.providers.openrouter_provider import OpenRouterProvider
from app.services.ai_service import AIService
from app.services.matching.engine import matching_engine
from app.services.matching.scorer import deterministic_scorer


class _StructuredTestModel(BaseModel):
    role: str
    years_required: int
    skills: List[str]


@pytest.fixture()
def phase4_env():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    TestingSession = sessionmaker(bind=engine, autocommit=False, autoflush=False)

    db = TestingSession()
    user = User(
        id="p4-user-1",
        email="p4@example.com",
        name="Phase 4 Candidate",
        hashed_password=hash_password("pass-phase4"),
        is_admin=False,
    )
    resume_a = Resume(
        id="p4-resume-a",
        user_id=user.id,
        filename="python_backend.pdf",
        file_type="pdf",
        raw_text="Senior Python Backend Engineer with FastAPI, PostgreSQL, Docker.",
        is_active=True,
    )
    resume_b = Resume(
        id="p4-resume-b",
        user_id=user.id,
        filename="react_frontend.pdf",
        file_type="pdf",
        raw_text="Frontend Engineer skilled in React, TypeScript, Next.js.",
        is_active=False,
    )
    profile_a = CandidateProfile(
        id="p4-profile-a",
        user_id=user.id,
        resume_id=resume_a.id,
        full_name="Phase 4 Candidate",
        skills=["Python", "FastAPI", "PostgreSQL", "Docker"],
        target_roles=["Backend Engineer", "Python Developer"],
        experience=[{"title": "Backend Engineer", "company": "BuildCo"}],
        total_experience_years=4.0,
        education=["B.Tech Computer Science"],
        location="Bengaluru, India",
    )
    profile_b = CandidateProfile(
        id="p4-profile-b",
        user_id=user.id,
        resume_id=resume_b.id,
        full_name="Phase 4 Candidate",
        skills=["React", "TypeScript", "Next.js"],
        target_roles=["Frontend Engineer", "React Developer"],
        experience=[{"title": "Frontend Engineer", "company": "UICo"}],
        total_experience_years=3.0,
        education=["B.Tech Computer Science"],
        location="Bengaluru, India",
    )
    pref_default = JobPreference(
        id="p4-pref-default",
        user_id=user.id,
        resume_id=resume_a.id,
        active_resume_id=resume_a.id,
        preset_name="Default Strategy",
        target_roles=["Backend Engineer"],
        preferred_locations=["Bengaluru", "Remote"],
        excluded_locations=[],
        remote_type="ANY",
        experience_level="MID",
        min_match_score=50,
        excluded_companies=[],
        priority_companies=[],
    )
    db.add_all([user, resume_a, resume_b, profile_a, profile_b, pref_default])
    db.commit()
    db.close()

    def override_get_db():
        test_db = TestingSession()
        try:
            yield test_db
        finally:
            test_db.close()

    app.dependency_overrides[get_db] = override_get_db
    token = create_access_token("p4-user-1", "p4@example.com")
    headers = {"Authorization": f"Bearer {token}"}

    with TestClient(app) as client:
        yield {
            "client": client,
            "headers": headers,
            "TestingSession": TestingSession,
            "engine": engine,
            "user_id": "p4-user-1",
            "resume_a_id": "p4-resume-a",
            "resume_b_id": "p4-resume-b",
            "profile_a_id": "p4-profile-a",
            "profile_b_id": "p4-profile-b",
        }

    app.dependency_overrides.clear()
    Base.metadata.drop_all(bind=engine)
    engine.dispose()


def _make_job(
    job_id: str,
    title: str = "Python Backend Engineer",
    company: str = "Acme India",
    location: str = "Bengaluru, India",
    work_mode: str = "ONSITE",
    location_eligibility: str = "ELIGIBLE",
    location_priority: str | None = "P1",
    skills: List[str] | None = None,
    age_days: int = 0,
    is_remote: bool = False,
) -> Job:
    posted = datetime.now(timezone.utc) - timedelta(days=age_days)
    req_skills = skills if skills is not None else ["Python", "FastAPI", "PostgreSQL", "Docker"]
    return Job(
        id=job_id,
        source_id="greenhouse_india",
        external_id=f"ext_{job_id}",
        title=title,
        company=company,
        location=location,
        is_remote=is_remote,
        work_mode=work_mode,
        location_eligibility=location_eligibility,
        location_priority=location_priority,
        location_reason=f"Classified {location_priority or location_eligibility}",
        job_type="FULL_TIME",
        description=f"{title} using {', '.join(req_skills)} in {location}. B.Tech required.",
        requirements=req_skills,
        posted_at=posted,
        url=f"https://careers.example.com/jobs/{job_id}",
        content_hash=f"hash_{job_id}",
    )


def test_incremental_matching_does_not_rescore_existing_and_filters_expired(phase4_env, monkeypatch):
    client = phase4_env["client"]
    headers = phase4_env["headers"]
    TestingSession = phase4_env["TestingSession"]
    resume_a_id = phase4_env["resume_a_id"]

    db = TestingSession()
    db.add_all([
        _make_job("job_fresh_1", company="AlphaOne"),
        _make_job("job_expired_1", company="OldCorp", age_days=settings.MAX_JOB_AGE_DAYS + 5),
    ])
    db.commit()
    db.close()

    res1 = client.get(f"/api/v1/matching/results/{resume_a_id}", headers=headers)
    assert res1.status_code == 200
    body1 = res1.json()
    assert body1["total"] == 1
    assert body1["items"][0]["job_id"] == "job_fresh_1"

    # Wrap real deterministic_scorer.calculate_score to count how many jobs are scored
    scored_job_ids = []
    orig_calc = deterministic_scorer.calculate_score

    def tracked_calc(profile, preference, job):
        scored_job_ids.append(job.id)
        return orig_calc(profile, preference, job)

    monkeypatch.setattr(deterministic_scorer, "calculate_score", tracked_calc)

    # Ingest a second fresh job directly into DB after initial match
    db = TestingSession()
    db.add(_make_job("job_fresh_2", company="BetaTwo"))
    db.commit()
    db.close()

    res2 = client.get(f"/api/v1/matching/results/{resume_a_id}", headers=headers)
    assert res2.status_code == 200
    body2 = res2.json()
    assert {item["job_id"] for item in body2["items"]} == {"job_fresh_1", "job_fresh_2"}
    assert "job_expired_1" not in {item["job_id"] for item in body2["items"]}
    # Only the newly ingested fresh job should be scored
    assert scored_job_ids == ["job_fresh_2"]

    # Subsequent steady-state GET triggers zero rescoring
    scored_job_ids.clear()
    res3 = client.get(f"/api/v1/matching/results/{resume_a_id}", headers=headers)
    assert res3.status_code == 200
    assert res3.json()["total"] == 2
    assert scored_job_ids == []


def test_matching_results_eliminates_n_plus_1_queries(phase4_env):
    client = phase4_env["client"]
    headers = phase4_env["headers"]
    TestingSession = phase4_env["TestingSession"]
    engine = phase4_env["engine"]
    resume_a_id = phase4_env["resume_a_id"]

    db = TestingSession()
    for i in range(25):
        db.add(_make_job(f"job_nq_{i}", company=f"ScaleCo {i}"))
    db.commit()
    db.close()

    calc_res = client.post(f"/api/v1/matching/calculate/{resume_a_id}", headers=headers)
    assert calc_res.status_code == 200

    executed_sql = []

    def count_sql(conn, cursor, statement, parameters, context, executemany):
        executed_sql.append(statement)

    event.listen(engine, "before_cursor_execute", count_sql)
    try:
        res = client.get(f"/api/v1/matching/results/{resume_a_id}", headers=headers)
    finally:
        event.remove(engine, "before_cursor_execute", count_sql)

    assert res.status_code == 200
    assert res.json()["total"] == 25
    # Before Phase 4 this emitted 25+ extra `SELECT FROM jobs` queries; now it is constant <= 8 queries
    assert len(executed_sql) <= 8


def test_sort_by_default_score_vs_location_priority_and_weights_unchanged(phase4_env):
    client = phase4_env["client"]
    headers = phase4_env["headers"]
    TestingSession = phase4_env["TestingSession"]
    resume_a_id = phase4_env["resume_a_id"]

    db = TestingSession()
    # Lower skill match in P1 Bengaluru vs higher skill match in P3/P4
    db.add_all([
        _make_job(
            "job_p1",
            title="Python Developer",
            company="BlrFirm",
            location="Bengaluru, India",
            work_mode="ONSITE",
            location_priority="P1",
            skills=["Python", "Kubernetes", "Rust", "Kafka"],
        ),
        _make_job(
            "job_p2",
            title="Backend Engineer",
            company="MysFirm",
            location="Mysuru, Karnataka",
            work_mode="ONSITE",
            location_priority="P2",
            skills=["Python", "FastAPI", "Go"],
        ),
        _make_job(
            "job_p3",
            title="Backend Engineer",
            company="IndiaRemoteFirm",
            location="Remote - India",
            work_mode="REMOTE",
            location_priority="P3",
            skills=["Python", "FastAPI", "PostgreSQL", "Docker"],
            is_remote=True,
        ),
        _make_job(
            "job_p4",
            title="Backend Engineer",
            company="PuneHybridFirm",
            location="Hybrid - Pune, Maharashtra",
            work_mode="HYBRID",
            location_priority="P4",
            skills=["Python", "FastAPI", "PostgreSQL", "Docker"],
        ),
    ])
    db.commit()
    db.close()

    default_res = client.get(f"/api/v1/matching/results/{resume_a_id}", headers=headers)
    assert default_res.status_code == 200
    default_items = default_res.json()["items"]
    default_scores = [item["match_score"] for item in default_items]
    assert default_scores == sorted(default_scores, reverse=True)
    # Top score (100% skills in P3 India Remote) comes first in default sort_by="score"
    assert default_items[0]["job_id"] in {"job_p3", "job_p4"}

    loc_res = client.get(
        f"/api/v1/matching/results/{resume_a_id}?sort_by=location_priority",
        headers=headers,
    )
    assert loc_res.status_code == 200
    loc_items = loc_res.json()["items"]
    assert [item["job_id"] for item in loc_items] == ["job_p1", "job_p2", "job_p3", "job_p4"]
    assert [item["location_priority"] for item in loc_items] == ["P1", "P2", "P3", "P4"]

    # Deterministic weights (30/20/20/10/10/5/5) remain unchanged regardless of sort order
    by_id_default = {i["job_id"]: i for i in default_items}
    by_id_loc = {i["job_id"]: i for i in loc_items}
    for jid in by_id_default:
        assert by_id_default[jid]["match_score"] == by_id_loc[jid]["match_score"]
        bd = by_id_default[jid]["score_breakdown"]
        assert bd == by_id_loc[jid]["score_breakdown"]
        assert 0.0 <= bd["technical_skill_score"] <= 30.0
        assert 0.0 <= bd["role_score"] <= 20.0
        assert 0.0 <= bd["experience_score"] <= 20.0
        assert 0.0 <= bd["seniority_score"] <= 10.0
        assert 0.0 <= bd["location_score"] <= 10.0
        assert 0.0 <= bd["domain_score"] <= 5.0
        assert 0.0 <= bd["education_score"] <= 5.0


def test_preferences_priority_companies_bonus_cap_empty_and_remote_validation(phase4_env):
    client = phase4_env["client"]
    headers = phase4_env["headers"]
    TestingSession = phase4_env["TestingSession"]
    resume_a_id = phase4_env["resume_a_id"]

    # Reject invalid remote_type
    bad_pref = client.put(
        "/api/v1/preferences",
        headers=headers,
        json={"resume_id": resume_a_id, "remote_type": "MARS_BASE"},
    )
    assert bad_pref.status_code == 422

    # Valid update with priority_companies + remote_type normalization
    upd_res = client.put(
        "/api/v1/preferences",
        headers=headers,
        json={
            "resume_id": resume_a_id,
            "preset_name": "Default Strategy",
            "target_roles": ["Backend Engineer"],
            "preferred_locations": ["Bengaluru"],
            "remote_type": "remote",
            "min_match_score": 50,
            "priority_companies": ["DreamTech", "DreamTech", "  RocketLabs  "],
        },
    )
    assert upd_res.status_code == 200
    upd_data = upd_res.json()
    assert upd_data["remote_type"] == "REMOTE_ONLY"
    assert upd_data["priority_companies"] == ["DreamTech", "RocketLabs"]

    db = TestingSession()
    db.add_all([
        # Missing 1 skill => would be 93; with +5 priority bonus => 98
        _make_job("job_bonus_under100", company="DreamTech", skills=["Python", "FastAPI", "PostgreSQL", "Go"]),
        # Non-priority with same skills => stays lower by 5 points
        _make_job("job_no_bonus", company="PlainTech", skills=["Python", "FastAPI", "PostgreSQL", "Go"]),
        # Perfect 100 base score + 5 bonus => capped at 100
        _make_job("job_bonus_capped", company="RocketLabs", skills=["Python", "FastAPI", "PostgreSQL", "Docker"]),
    ])
    db.commit()
    db.close()

    calc = client.post(f"/api/v1/matching/calculate/{resume_a_id}", headers=headers)
    assert calc.status_code == 200

    res = client.get(f"/api/v1/matching/results/{resume_a_id}", headers=headers)
    assert res.status_code == 200
    scores = {item["job_id"]: item["match_score"] for item in res.json()["items"]}
    assert scores["job_bonus_under100"] == scores["job_no_bonus"] + 5
    assert scores["job_bonus_capped"] == 100

    # Empty priority_companies update clears previous list cleanly
    clear_res = client.put(
        "/api/v1/preferences",
        headers=headers,
        json={
            "resume_id": resume_a_id,
            "preset_name": "Default Strategy",
            "target_roles": ["Backend Engineer"],
            "preferred_locations": ["Bengaluru"],
            "remote_type": "ANY",
            "min_match_score": 50,
            "priority_companies": [],
        },
    )
    assert clear_res.status_code == 200
    assert clear_res.json()["priority_companies"] == []

    get_res = client.get(f"/api/v1/preferences?resume_id={resume_a_id}", headers=headers)
    assert get_res.status_code == 200
    assert get_res.json()["priority_companies"] == []


def test_multiple_presets_and_invalid_preset_name(phase4_env):
    client = phase4_env["client"]
    headers = phase4_env["headers"]
    TestingSession = phase4_env["TestingSession"]
    resume_a_id = phase4_env["resume_a_id"]

    # Create a second strategy preset for the same resume
    p2_res = client.put(
        "/api/v1/preferences",
        headers=headers,
        json={
            "resume_id": resume_a_id,
            "preset_name": "Strict Dream Co",
            "target_roles": ["Backend Engineer"],
            "preferred_locations": ["Bengaluru"],
            "remote_type": "ANY",
            "min_match_score": 85,
            "excluded_companies": ["AvoidCo"],
            "priority_companies": ["StarCo"],
        },
    )
    assert p2_res.status_code == 200

    db = TestingSession()
    db.add_all([
        _make_job("job_preset_avoid", company="AvoidCo", skills=["Python", "FastAPI", "PostgreSQL", "Docker"]),
        _make_job("job_preset_star", company="StarCo", skills=["Python", "FastAPI"]),
    ])
    db.commit()
    db.close()

    # Invalid preset names fail explicitly instead of silently falling back
    bad1 = client.post(
        f"/api/v1/matching/calculate/{resume_a_id}?preset_name=DoesNotExist",
        headers=headers,
    )
    assert bad1.status_code == 404

    bad2 = client.get(
        f"/api/v1/matching/results/{resume_a_id}?preset_name=",
        headers=headers,
    )
    assert bad2.status_code == 404

    # Using second preset enforces its min_match_score and excluded_companies
    calc_strict = client.post(
        f"/api/v1/matching/calculate/{resume_a_id}?preset_name=Strict%20Dream%20Co",
        headers=headers,
    )
    assert calc_strict.status_code == 200
    assert calc_strict.json()["skipped_excluded"] == 1

    res_strict = client.get(
        f"/api/v1/matching/results/{resume_a_id}?preset_name=Strict%20Dream%20Co",
        headers=headers,
    )
    assert res_strict.status_code == 200
    ids_strict = {item["job_id"] for item in res_strict.json()["items"]}
    assert "job_preset_star" in ids_strict
    assert "job_preset_avoid" not in ids_strict


def test_multiple_resumes_and_profiles_for_same_user(phase4_env):
    client = phase4_env["client"]
    headers = phase4_env["headers"]
    TestingSession = phase4_env["TestingSession"]
    resume_a_id = phase4_env["resume_a_id"]
    resume_b_id = phase4_env["resume_b_id"]

    # Give resume_b its own preference preset
    pref_b = client.put(
        "/api/v1/preferences",
        headers=headers,
        json={
            "resume_id": resume_b_id,
            "preset_name": "Default Strategy",
            "target_roles": ["Frontend Engineer"],
            "preferred_locations": ["Bengaluru"],
            "remote_type": "ANY",
            "min_match_score": 50,
        },
    )
    assert pref_b.status_code == 200

    db = TestingSession()
    db.add_all([
        _make_job("job_for_a", title="Backend Engineer", company="BackCo", skills=["Python", "FastAPI", "PostgreSQL", "Docker"]),
        _make_job("job_for_b", title="Frontend Engineer", company="FrontCo", skills=["React", "TypeScript", "Next.js"]),
    ])
    db.commit()
    db.close()

    res_a = client.get(f"/api/v1/matching/results/{resume_a_id}", headers=headers)
    res_b = client.get(f"/api/v1/matching/results/{resume_b_id}", headers=headers)
    assert res_a.status_code == 200 and res_b.status_code == 200

    a_ids = {item["job_id"] for item in res_a.json()["items"]}
    b_ids = {item["job_id"] for item in res_b.json()["items"]}
    assert "job_for_a" in a_ids
    assert "job_for_b" in b_ids
    assert all(item["resume_id"] == resume_a_id for item in res_a.json()["items"])
    assert all(item["resume_id"] == resume_b_id for item in res_b.json()["items"])


@pytest.mark.asyncio
async def test_concurrent_matching_requests_prevent_duplicate_job_matches(phase4_env):
    TestingSession = phase4_env["TestingSession"]
    resume_a_id = phase4_env["resume_a_id"]
    profile_a_id = phase4_env["profile_a_id"]

    db_seed = TestingSession()
    db_seed.add_all([
        _make_job("job_conc_1", company="ConcOne"),
        _make_job("job_conc_2", company="ConcTwo"),
    ])
    db_seed.commit()
    db_seed.close()

    db1 = TestingSession()
    db2 = TestingSession()
    db3 = TestingSession()
    try:
        results = await asyncio.gather(
            matching_engine.match_resume(resume_a_id, db1),
            matching_engine.match_resume(resume_a_id, db2, only_unmatched=True),
            matching_engine.match_resume(resume_a_id, db3, only_unmatched=True),
        )
        assert len(results) == 3
    finally:
        db1.close()
        db2.close()
        db3.close()

    db_check = TestingSession()
    rows = db_check.query(JobMatch).filter(
        (JobMatch.resume_id == resume_a_id) | (JobMatch.candidate_profile_id == profile_a_id)
    ).all()
    db_check.close()

    assert len(rows) == 2
    assert len({r.job_id for r in rows}) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "provider_cls",
    [GroqProvider, OllamaProvider, GeminiProvider, OpenRouterProvider],
)
async def test_all_providers_json_repair_syntax_and_pydantic_single_retry(provider_cls, monkeypatch):
    valid_json = '{"role": "Backend Engineer", "years_required": 3, "skills": ["Python", "FastAPI"]}'

    # Case 1: Invalid JSON syntax on 1st call -> repaired valid JSON on 2nd call
    p1 = provider_cls()
    calls_syntax = []

    async def mock_syntax(prompt, system_instruction=None):
        calls_syntax.append(prompt)
        if len(calls_syntax) == 1:
            return "```json\n{role: broken syntax\n```"
        return valid_json

    monkeypatch.setattr(p1, "generate_text", mock_syntax)
    parsed1 = await p1.generate_structured("Extract", _StructuredTestModel)
    assert isinstance(parsed1, _StructuredTestModel)
    assert parsed1.role == "Backend Engineer"
    assert len(calls_syntax) == 2

    # Case 2: Valid JSON failing Pydantic validation on 1st call -> repaired on 2nd call
    p2 = provider_cls()
    calls_val = []

    async def mock_pydantic(prompt, system_instruction=None):
        calls_val.append(prompt)
        if len(calls_val) == 1:
            return '{"role": "Backend Engineer", "years_required": "not_an_int"}'
        return valid_json

    monkeypatch.setattr(p2, "generate_text", mock_pydantic)
    parsed2 = await p2.generate_structured("Extract", _StructuredTestModel)
    assert parsed2.years_required == 3
    assert len(calls_val) == 2

    # Case 3: Repair also fails -> strictly ONE repair attempt (total 2 calls), then exception propagates
    p3 = provider_cls()
    calls_fail = []

    async def mock_double_fail(prompt, system_instruction=None):
        calls_fail.append(prompt)
        return '{"role": "Backend Engineer", "years_required": "still_invalid"}'

    monkeypatch.setattr(p3, "generate_text", mock_double_fail)
    with pytest.raises((ValidationError, json.JSONDecodeError, ValueError)):
        await p3.generate_structured("Extract", _StructuredTestModel)
    assert len(calls_fail) == 2


@pytest.mark.asyncio
async def test_ai_service_preserves_failover_order_after_failed_json_repair(monkeypatch):
    service = AIService(primary_name="groq", fallback_name="gemini")
    chain_names = [p.provider_name for p in service._get_provider_chain()]
    assert chain_names == ["groq", "gemini", "openrouter", "ollama"]

    visited_providers = []

    async def groq_fail(prompt, system_instruction=None):
        visited_providers.append("groq")
        return "not json at all"

    async def gemini_ok(prompt, system_instruction=None):
        visited_providers.append("gemini")
        return '{"role": "Data Engineer", "years_required": 2, "skills": ["SQL"]}'

    monkeypatch.setattr(service.get_provider("groq"), "generate_text", groq_fail)
    monkeypatch.setattr(service.get_provider("gemini"), "generate_text", gemini_ok)

    result = await service.generate_structured("Parse job", _StructuredTestModel)
    assert result.role == "Data Engineer"
    # Groq tries initial + 1 repair (2 calls) before AIService fails over to Gemini
    assert visited_providers == ["groq", "groq", "gemini"]
