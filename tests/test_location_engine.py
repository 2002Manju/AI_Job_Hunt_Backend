from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.jobs import job_to_normalized
from app.collectors.base import VerifiedCompanyTarget
from app.collectors.greenhouse_india_collector import GreenhouseIndiaJobSource
from app.collectors.lever_india_collector import LeverIndiaJobSource
from app.core.database import Base
from app.models.candidate_profile import CandidateProfile
from app.models.job import Job
from app.models.job_preference import JobPreference
from app.schemas.job import NormalizedJob
from app.services.ingestion import JobIngestionService
from app.services.location_engine import location_engine
from app.services.matching.scorer import DeterministicScorer
from app.services.query_generator import query_generator


# 1. Bengaluru — P1
@pytest.mark.parametrize(
    "raw_loc,title,expected_mode",
    [
        ("Bengaluru, Karnataka, India", "Backend Engineer", "ONSITE"),
        ("Bangalore, India (Hybrid)", "Full Stack Developer", "HYBRID"),
        ("Bengaluru - Remote", "Python Developer", "REMOTE"),
    ],
)
def test_p1_bengaluru_all_work_modes(raw_loc, title, expected_mode):
    res = location_engine.evaluate(location=raw_loc, title=title)
    assert res.location_eligibility == "ELIGIBLE"
    assert res.location_priority == "P1"
    assert res.location_score == 10.0
    assert res.city == "Bengaluru"
    assert res.state == "Karnataka"
    assert res.country == "India"
    assert res.work_mode == expected_mode
    assert res.original_location == raw_loc


# 2. Other Karnataka cities — P2
@pytest.mark.parametrize(
    "raw_loc,expected_city",
    [
        ("Mysuru, Karnataka", "Mysuru"),
        ("Mysore, India", "Mysuru"),
        ("Hubballi, Karnataka", "Hubballi"),
        ("Dharwad, Karnataka", "Dharwad"),
        ("Belagavi, Karnataka", "Belagavi"),
        ("Mangaluru, Karnataka", "Mangaluru"),
        ("Tumakuru, Karnataka", "Tumakuru"),
        ("Shivamogga, Karnataka", "Shivamogga"),
        ("Davangere, Karnataka", "Davangere"),
        ("Ballari, Karnataka", "Ballari"),
        ("Udupi, Karnataka", "Udupi"),
        ("Kalaburagi, Karnataka", "Kalaburagi"),
    ],
)
def test_p2_karnataka_cities(raw_loc, expected_city):
    res = location_engine.evaluate(location=raw_loc, title="Software Engineer")
    assert res.location_eligibility == "ELIGIBLE"
    assert res.location_priority == "P2"
    assert res.location_score == 9.0
    assert res.city == expected_city
    assert res.state == "Karnataka"
    assert res.country == "India"


# 3. India-wide remote — P3
@pytest.mark.parametrize(
    "raw_loc",
    [
        "Remote - India",
        "India Remote",
        "Anywhere in India",
        "Pan India (Remote)",
    ],
)
def test_p3_india_wide_remote(raw_loc):
    res = location_engine.evaluate(location=raw_loc, title="Backend Engineer")
    assert res.location_eligibility == "ELIGIBLE"
    assert res.location_priority == "P3"
    assert res.location_score == 8.0
    assert res.work_mode == "REMOTE"
    assert res.remote_scope == "INDIA_REMOTE"
    assert res.country == "India"


# 4. Hybrid outside Karnataka — P4
@pytest.mark.parametrize(
    "raw_loc,expected_city,expected_state",
    [
        ("Hyderabad, Telangana (Hybrid)", "Hyderabad", "Telangana"),
        ("Hybrid - Pune, Maharashtra", "Pune", "Maharashtra"),
        ("Gurugram, India - Hybrid", "Gurugram", "Haryana"),
    ],
)
def test_p4_hybrid_outside_karnataka(raw_loc, expected_city, expected_state):
    res = location_engine.evaluate(location=raw_loc, title="Data Engineer")
    assert res.location_eligibility == "ELIGIBLE"
    assert res.location_priority == "P4"
    assert res.location_score == 6.0
    assert res.work_mode == "HYBRID"
    assert res.city == expected_city
    assert res.state == expected_state
    assert res.country == "India"


# 5, 6, 7. Verification required cases
def test_ambiguous_remote_requires_verification():
    for loc in ("Remote", "Work From Home", "Global Remote"):
        res = location_engine.evaluate(location=loc, title="Software Developer")
        assert res.location_eligibility == "LOCATION_VERIFICATION_REQUIRED"
        assert res.location_priority is None
        assert res.location_score == 3.0
        assert res.work_mode == "REMOTE"

    anywhere_res = location_engine.evaluate(location="Anywhere", title="Software Developer")
    assert anywhere_res.location_eligibility == "LOCATION_VERIFICATION_REQUIRED"
    assert anywhere_res.location_priority is None
    assert anywhere_res.location_score == 3.0
    assert anywhere_res.work_mode in ("REMOTE", "UNKNOWN")


def test_ambiguous_hybrid_requires_verification():
    for loc in ("Hybrid - India", "Hybrid"):
        res = location_engine.evaluate(location=loc, title="Backend Engineer")
        assert res.location_eligibility == "LOCATION_VERIFICATION_REQUIRED"
        assert res.location_priority is None
        assert res.location_score == 3.0
        assert res.work_mode == "HYBRID"


def test_missing_location_requires_verification_and_never_invents_location():
    for loc in (None, "", "   "):
        res = location_engine.evaluate(location=loc, title="Software Engineer")
        assert res.original_location == ""
        assert res.work_mode == "UNKNOWN"
        assert res.city is None
        assert res.location_eligibility == "LOCATION_VERIFICATION_REQUIRED"
        assert res.location_priority is None
        assert res.location_score == 3.0


# 8, 9, 10. Excluded cases
def test_other_state_onsite_excluded():
    for loc in ("Hyderabad, Telangana", "Pune, Maharashtra (On-site)", "Mumbai, India"):
        res = location_engine.evaluate(location=loc, title="Software Engineer")
        assert res.location_eligibility == "EXCLUDED"
        assert res.location_priority is None
        assert res.location_score == 0.0
        assert res.work_mode == "ONSITE"


@pytest.mark.parametrize(
    "raw_loc",
    [
        "Remote - US Only",
        "United States Remote",
        "UK Only",
        "Europe Only",
        "EMEA",
        "Canada Remote",
    ],
)
def test_foreign_only_remote_excluded(raw_loc):
    res = location_engine.evaluate(location=raw_loc, title="Backend Developer")
    assert res.location_eligibility == "EXCLUDED"
    assert res.location_priority is None
    assert res.location_score == 0.0


def test_foreign_country_location_excluded():
    for loc in ("San Francisco, CA", "London, UK", "Berlin, Germany", "Singapore"):
        res = location_engine.evaluate(location=loc, title="Software Engineer")
        assert res.location_eligibility == "EXCLUDED"
        assert res.location_priority is None
        assert res.location_score == 0.0


# 11. Multiple office locations safeguard
def test_multiple_office_locations_safeguards():
    # Unclear arrangement -> verification required (do not blindly pick Bengaluru)
    ambiguous = location_engine.evaluate(
        location="Bengaluru / Hyderabad / Pune",
        title="Software Engineer",
        description="Join our engineering team.",
    )
    assert ambiguous.location_eligibility == "LOCATION_VERIFICATION_REQUIRED"
    assert ambiguous.location_priority is None

    # Explicitly selectable offices including Bengaluru -> P1
    selectable = location_engine.evaluate(
        location="Bengaluru / Hyderabad / Pune",
        title="Software Engineer",
        description="Work from any of our offices in Bengaluru, Hyderabad, or Pune.",
    )
    assert selectable.location_eligibility == "ELIGIBLE"
    assert selectable.location_priority == "P1"

    # Single required non-Karnataka office despite multiple cities listed -> EXCLUDED
    required_pune = location_engine.evaluate(
        location="Bengaluru / Hyderabad / Pune",
        title="Software Engineer",
        description="Candidate must be based in Pune for in-office collaboration.",
    )
    assert required_pune.location_eligibility == "EXCLUDED"
    assert required_pune.city == "Pune"


# 12. Work-mode detection avoids tech-term false positives
def test_work_mode_detection_avoids_false_positives():
    res = location_engine.evaluate(
        location="Bengaluru, India",
        title="Cloud Architect",
        description="Build hybrid cloud infrastructure and remote desktop tooling onsite in Bengaluru.",
    )
    assert res.work_mode == "ONSITE"
    assert res.location_priority == "P1"


# 13 & 14. Original location preservation & dynamic classification of NULL records
@pytest.mark.asyncio
async def test_ingestion_preserves_original_location_and_classifies():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    TestingSession = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    db = TestingSession()
    now = datetime.now(timezone.utc)

    raw_jobs = [
        NormalizedJob(
            source_id="test_src",
            source_job_id="j1",
            title="Python Developer",
            company="Karnataka Co",
            location="Mysuru, KA",
            description="Python FastAPI role",
            posted_at=now,
            application_url="https://example.com/1",
        ),
        NormalizedJob(
            source_id="test_src",
            source_job_id="j2",
            title="Backend Engineer",
            company="NoLoc Co",
            location="",
            description="Python role",
            posted_at=now,
            application_url="https://example.com/2",
        ),
    ]

    class FakeSource:
        source_name = "Test"

        async def search_jobs(self, **kwargs):
            return raw_jobs

    try:
        service = JobIngestionService()
        service.registry = SimpleNamespace(get=lambda _sid: FakeSource())
        res = await service.ingest_from_source("test_src", db)
        assert res["inserted"] == 2

        j1 = db.query(Job).filter(Job.external_id == "j1").first()
        j2 = db.query(Job).filter(Job.external_id == "j2").first()
        assert j1.location == "Mysuru, KA"
        assert j1.location_priority == "P2"
        assert j1.location_eligibility == "ELIGIBLE"
        assert j2.location == ""
        assert j2.location_eligibility == "LOCATION_VERIFICATION_REQUIRED"

        # Simulate legacy NULL record and confirm dynamic fallback classification
        j1.location_eligibility = None
        j1.location_priority = None
        norm = job_to_normalized(j1)
        assert norm.location == "Mysuru, KA"
        assert norm.location_eligibility == "ELIGIBLE"
        assert norm.location_priority == "P2"
    finally:
        db.close()
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


# 15. Exact matching weight preservation & priority company bonus
def test_exact_matching_weights_and_priority_bonus_preserved():
    scorer = DeterministicScorer()
    profile = CandidateProfile(
        target_roles=["Backend Engineer"],
        skills=["Python", "FastAPI", "PostgreSQL", "Docker", "AWS"],
        experience=[{"title": "Software Engineer", "company": "Acme"}],
        total_experience_years=4.0,
        education=["B.Tech in Computer Science"],
        location="Bengaluru, India",
    )
    pref = JobPreference(
        target_roles=["Backend Engineer"],
        preferred_locations=["Bengaluru"],
        remote_type="ANY",
        priority_companies=["DreamCorp"],
    )

    def make_job(loc: str, company: str = "RegularCorp") -> Job:
        return Job(
            source_id="greenhouse_india",
            title="Backend Engineer",
            company=company,
            location=loc,
            description="Python FastAPI PostgreSQL Docker AWS with B.Tech degree.",
            requirements=["Python", "FastAPI", "PostgreSQL", "Docker", "AWS"],
            url="https://example.com/job",
            content_hash=f"h_{loc}_{company}",
        )

    # P1: 30 + 20 + 20 + 10 + 10 + 5 + 5 = 100
    b_p1, _, _, _, rec_p1, _ = scorer.calculate_score(profile, pref, make_job("Bengaluru, India"))
    assert b_p1.technical_skill_score == 30.0
    assert b_p1.role_score == 20.0
    assert b_p1.experience_score == 20.0
    assert b_p1.seniority_score == 10.0
    assert b_p1.location_score == 10.0
    assert b_p1.domain_score == 5.0
    assert b_p1.education_score == 5.0
    assert b_p1.total_score == 100
    assert rec_p1 == "APPLY_NOW"

    # P2: 99, P3: 98, P4: 96, Verification Required: 93 (capped at CONSIDER), Excluded: 0 (SKIP)
    b_p2, _, _, _, _, _ = scorer.calculate_score(profile, pref, make_job("Mysuru, Karnataka"))
    assert b_p2.location_score == 9.0
    assert b_p2.total_score == 99

    b_p3, _, _, _, _, _ = scorer.calculate_score(profile, pref, make_job("India Remote"))
    assert b_p3.location_score == 8.0
    assert b_p3.total_score == 98

    b_p4, _, _, _, _, _ = scorer.calculate_score(profile, pref, make_job("Hyderabad, India (Hybrid)"))
    assert b_p4.location_score == 6.0
    assert b_p4.total_score == 96

    b_ver, _, _, _, rec_ver, reason_ver = scorer.calculate_score(profile, pref, make_job("Remote"))
    assert b_ver.location_score == 3.0
    assert b_ver.total_score == 93
    assert rec_ver == "CONSIDER"
    assert "[Location Verification Required]" in reason_ver

    b_excl, _, _, _, rec_excl, _ = scorer.calculate_score(profile, pref, make_job("Hyderabad, India"))
    assert b_excl.location_score == 0.0
    assert b_excl.total_score == 0
    assert rec_excl == "SKIP"

    # Priority company +5 bonus still applies (96 -> 100 capped, or P4 + missing 1 skill)
    b_p4_pri, _, _, _, _, _ = scorer.calculate_score(
        profile, pref, make_job("Hyderabad, India (Hybrid)", company="DreamCorp")
    )
    assert b_p4_pri.total_score == 100


# 16. Non-tech candidate role matching
def test_non_tech_candidate_role_matching_not_falsely_disqualified():
    scorer = DeterministicScorer()
    profile = CandidateProfile(
        target_roles=["Senior Accountant", "Financial Analyst"],
        skills=["Tally", "GST", "Financial Reporting", "Excel", "Auditing"],
        total_experience_years=4.0,
        education=["B.Com"],
        location="Bengaluru, India",
    )
    job = Job(
        source_id="naukri",
        title="Accountant - Financial Reporting",
        company="FinCorp India",
        location="Bengaluru, Karnataka",
        description="Seeking Accountant skilled in Tally, GST, Financial Reporting, and Auditing.",
        requirements=["Tally", "GST", "Financial Reporting", "Auditing"],
        url="https://example.com/acc",
        content_hash="h_acc_1",
    )
    breakdown, matched, _, _, rec, _ = scorer.calculate_score(profile, None, job)
    assert breakdown.role_score == 20.0
    assert breakdown.domain_score == 5.0
    assert breakdown.total_score >= 85
    assert rec == "APPLY_NOW"
    assert len(matched) >= 3


# 17. Query generator uses preference.remote_type and dynamic candidate skills
def test_query_generator_uses_remote_type_and_dynamic_skills():
    profile = CandidateProfile(
        target_roles=["Mechanical Design Engineer"],
        skills=["SolidWorks", "AutoCAD", "ANSYS", "GD&T"],
        total_experience_years=3.0,
        location="Mysuru, Karnataka",
    )
    pref_onsite = JobPreference(
        target_roles=["Mechanical Design Engineer"],
        preferred_locations=["Mysuru, Karnataka"],
        remote_type="ONSITE",
    )

    search_profile = query_generator.build_candidate_search_profile(profile, pref_onsite)
    assert search_profile.remote_type == "ONSITE"
    assert search_profile.remote_preference is False

    queries = query_generator.generate_query_matrix(search_profile)
    joined = " ".join(q["clean_query"] for q in queries)
    assert "SolidWorks" in joined
    assert "Mechanical Design Engineer" in joined
    assert "React" not in joined
    assert "Node.js" not in joined
    assert "India Remote" not in joined

    pref_remote = JobPreference(
        target_roles=["Mechanical Design Engineer"],
        preferred_locations=["Bengaluru"],
        remote_type="REMOTE_ONLY",
    )
    sp_remote = query_generator.build_candidate_search_profile(profile, pref_remote)
    assert sp_remote.remote_type == "REMOTE_ONLY"
    assert sp_remote.remote_preference is True
    q_remote = query_generator.generate_query_matrix(sp_remote)
    assert any(q["location"] == "India Remote" for q in q_remote)


# Bonus: Verify Greenhouse & Lever collectors preserve missing/P2/foreign locations without fabrication
@pytest.mark.asyncio
async def test_greenhouse_and_lever_preserve_locations_without_fabrication(monkeypatch):
    gh_payload = {
        "jobs": [
            {"id": 1, "title": "Backend Engineer", "location": {"name": ""}, "absolute_url": "https://gh/1"},
            {"id": 2, "title": "Software Engineer", "location": {"name": "Mysuru, Karnataka"}, "absolute_url": "https://gh/2"},
            {"id": 3, "title": "Software Engineer", "location": {"name": "San Francisco, CA"}, "absolute_url": "https://gh/3"},
        ]
    }
    lever_payload = [
        {"id": "a", "text": "Python Engineer", "categories": {"location": ""}, "workplaceType": "remote", "hostedUrl": "https://lv/a"},
        {"id": "b", "text": "Python Engineer", "categories": {"location": "Remote - US Only"}, "workplaceType": "remote", "hostedUrl": "https://lv/b"},
        {"id": "c", "text": "Python Engineer", "categories": {"location": "Hubballi, Karnataka"}, "workplaceType": "onsite", "hostedUrl": "https://lv/c"},
    ]

    class FakeResp:
        def __init__(self, payload):
            self.status_code = 200
            self._payload = payload

        def json(self):
            return self._payload

    class FakeClient:
        def __init__(self, payload):
            self._payload = payload

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, _url):
            return FakeResp(self._payload)

    gh = GreenhouseIndiaJobSource()
    gh_target = [
        VerifiedCompanyTarget(
            id="c_gh", name="TestCo", normalized_name="testco",
            ats_provider="greenhouse", ats_slug="testco",
        )
    ]
    monkeypatch.setattr("app.collectors.greenhouse_india_collector.httpx.AsyncClient", lambda **kw: FakeClient(gh_payload))
    # Without verified targets, static lists are never collected
    assert await gh.search_jobs(limit=10) == []
    gh_jobs = await gh.search_jobs_for_companies(gh_target, limit=10)
    assert [j.location for j in gh_jobs] == ["", "Mysuru, Karnataka"]

    lv = LeverIndiaJobSource()
    lv_target = [
        VerifiedCompanyTarget(
            id="c_lv", name="TestCo", normalized_name="testco",
            ats_provider="lever", ats_slug="testco",
        )
    ]
    monkeypatch.setattr("app.collectors.lever_india_collector.httpx.AsyncClient", lambda **kw: FakeClient(lever_payload))
    assert await lv.search_jobs(limit=10) == []
    lv_jobs = await lv.search_jobs_for_companies(lv_target, limit=10)
    assert [j.location for j in lv_jobs] == ["", "Hubballi, Karnataka"]
