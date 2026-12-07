from datetime import datetime, timezone
import inspect
from types import SimpleNamespace

import pytest
from sqlalchemy import MetaData, Table, Column, String, Boolean, Text, JSON, DateTime, create_engine, func
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.collectors.ashby_collector import AshbyJobSource
from app.collectors.base import VerifiedCompanyTarget
from app.collectors.greenhouse_india_collector import GreenhouseIndiaJobSource
from app.collectors.india_jobs_collector import IndiaJobsCollector
from app.collectors.jobicy_collector import JobicyJobSource
from app.collectors.lever_india_collector import LeverIndiaJobSource
from app.collectors.registry import job_source_registry
from app.collectors.remotive_collector import RemotiveJobSource
from app.core.config import settings
from app.core.database import Base
from app.models.company import Company
from app.models.job import Job
from app.schemas.job import NormalizedJob
from app.services.ingestion import JobIngestionService


class _FakeResp:
    def __init__(self, status_code: int, payload):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


def _fake_client_cls(url_map):
    class FakeClient:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, params=None):
            val = url_map.get(url)
            if isinstance(val, Exception):
                raise val
            return val or _FakeResp(404, {})

    return FakeClient


@pytest.fixture()
def isolated_db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    db = Session()
    try:
        yield db
    finally:
        db.close()
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


# 1. Interface compatibility across ALL registered collectors
def test_all_registered_collectors_match_abstract_interface():
    sources = job_source_registry.get_all()
    assert "ashby" in sources
    for sid, source in sources.items():
        sig = inspect.signature(source.search_jobs)
        params = list(sig.parameters.keys())
        assert params == ["query", "location", "limit", "api_key"], (
            f"Collector '{sid}' search_jobs signature mismatch: {params}"
        )


# 2. Empty registry / unverified companies MUST NOT trigger static fallback crawling
@pytest.mark.asyncio
async def test_unverified_companies_not_collected_and_no_static_fallback(isolated_db, monkeypatch):
    # Add UNVERIFIED and UNREACHABLE companies (including static slugs)
    isolated_db.add_all([
        Company(
            id="c_unv_gh",
            name="Unverified GH Co",
            normalized_name="unverified gh",
            industry="Finance",
            ats_provider="greenhouse",
            ats_slug="slice",
            verification_status="UNVERIFIED",
        ),
        Company(
            id="c_unr_lv",
            name="Unreachable Lever Co",
            normalized_name="unreachable lever",
            industry="Logistics",
            ats_provider="lever",
            ats_slug="porter",
            verification_status="UNREACHABLE",
        ),
        Company(
            id="c_unv_as",
            name="Unverified Ashby Co",
            normalized_name="unverified ashby",
            industry="Healthcare",
            ats_provider="ashby",
            ats_slug="healthco",
            verification_status="UNVERIFIED",
        ),
    ])
    isolated_db.commit()

    called_urls = []

    class RecordingClient:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, **kwargs):
            called_urls.append(url)
            return _FakeResp(200, {"jobs": []})

    monkeypatch.setattr("app.collectors.greenhouse_india_collector.httpx.AsyncClient", RecordingClient)
    monkeypatch.setattr("app.collectors.lever_india_collector.httpx.AsyncClient", RecordingClient)
    monkeypatch.setattr("app.collectors.ashby_collector.httpx.AsyncClient", RecordingClient)

    service = JobIngestionService()
    for src_id in ("greenhouse_india", "lever_india", "ashby"):
        res = await service.ingest_from_source(src_id, isolated_db)
        assert res["fetched"] == 0
        assert res["inserted"] == 0

    assert called_urls == []


# 3. Greenhouse real content, no fabricated data, multi-industry, location rules
@pytest.mark.asyncio
async def test_greenhouse_collects_verified_multi_industry_without_fabrication(monkeypatch):
    now_iso = datetime.now(timezone.utc).isoformat()
    gh_url = "https://boards-api.greenhouse.io/v1/boards/finbank/jobs?content=true"
    payload = {
        "jobs": [
            {
                "id": 101,
                "title": "Chartered Accountant",
                "location": {"name": "Mysuru, Karnataka"},
                "updated_at": now_iso,
                "absolute_url": "https://boards.greenhouse.io/finbank/jobs/101",
                "content": "<p>Manage GST &amp; statutory audits in Mysuru.</p>",
            },
            {
                "id": 102,
                "title": "Risk Analyst",
                "location": {"name": "Remote"},
                "updated_at": now_iso,
                "absolute_url": "https://boards.greenhouse.io/finbank/jobs/102",
                "content": "<p>Risk modeling role.</p>",
            },
            {
                "id": 103,
                "title": "Branch Manager",
                "location": {"name": "San Francisco, CA"},
                "updated_at": now_iso,
                "absolute_url": "https://boards.greenhouse.io/finbank/jobs/103",
                "content": "<p>US branch leadership.</p>",
            },
        ]
    }
    monkeypatch.setattr(
        "app.collectors.greenhouse_india_collector.httpx.AsyncClient",
        _fake_client_cls({gh_url: _FakeResp(200, payload)}),
    )

    gh = GreenhouseIndiaJobSource()
    targets = [
        VerifiedCompanyTarget(
            id="comp_fin", name="FinBank India", normalized_name="finbank india",
            ats_provider="greenhouse", ats_slug="finbank", website_url="https://finbank.in",
        )
    ]
    jobs = await gh.search_jobs_for_companies(targets, limit=20)
    assert len(jobs) == 2  # US job excluded; Mysuru (P2) + bare Remote (VERIFICATION_REQUIRED) preserved

    acc_job, rem_job = jobs
    assert acc_job.title == "Chartered Accountant"
    assert acc_job.company == "FinBank India"
    assert acc_job.company_id == "comp_fin"
    assert acc_job.salary_min is None and acc_job.salary_max is None and acc_job.currency is None
    assert acc_job.experience_level is None
    assert acc_job.skills_required == []
    assert "Manage GST & statutory audits" in acc_job.description
    assert acc_job.location_priority == "P2"

    assert rem_job.location == "Remote"
    assert rem_job.location_eligibility == "LOCATION_VERIFICATION_REQUIRED"


# 4. Lever top-level lists parsing & salary preservation
@pytest.mark.asyncio
async def test_lever_top_level_lists_and_optional_salary(monkeypatch):
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    lever_url = "https://api.lever.co/v0/postings/medcare?mode=json"
    payload = [
        {
            "id": "lv1",
            "text": "Clinical Operations Lead",
            "categories": {"location": "Bengaluru, Karnataka", "commitment": "Full-time"},
            "workplaceType": "hybrid",
            "descriptionPlain": "Oversee hospital operations.",
            "lists": [{"text": "Requirements", "content": ["<li>NABH compliance</li>", "<li>Healthcare ops</li>"]}],
            "createdAt": now_ms,
            "hostedUrl": "https://jobs.lever.co/medcare/lv1",
        },
        {
            "id": "lv2",
            "text": "Operations Analyst",
            "categories": {"location": "Remote - India"},
            "workplaceType": "remote",
            "descriptionPlain": "Remote analytics across India.",
            "salaryRange": {"min": 1200000, "max": 1800000, "currency": "INR"},
            "createdAt": now_ms,
            "hostedUrl": "https://jobs.lever.co/medcare/lv2",
        },
    ]
    monkeypatch.setattr(
        "app.collectors.lever_india_collector.httpx.AsyncClient",
        _fake_client_cls({lever_url: _FakeResp(200, payload)}),
    )

    lv = LeverIndiaJobSource()
    targets = [
        VerifiedCompanyTarget(
            id="comp_med", name="MedCare", normalized_name="medcare",
            ats_provider="lever", ats_slug="medcare",
        )
    ]
    jobs = await lv.search_jobs_for_companies(targets, limit=20)
    assert len(jobs) == 2

    j1, j2 = jobs
    assert "NABH compliance" in j1.description
    assert j1.salary_min is None and j1.salary_max is None and j1.currency is None
    assert j1.experience_level is None
    assert j1.work_mode == "HYBRID"
    assert j1.location_priority == "P1"

    assert j2.salary_min == 1200000.0 and j2.salary_max == 1800000.0 and j2.currency == "INR"
    assert j2.location_priority == "P3"


# 5. Ashby collector normalization
@pytest.mark.asyncio
async def test_ashby_collector_normalization_and_location_rules(monkeypatch):
    now_iso = datetime.now(timezone.utc).isoformat()
    ashby_url = "https://api.ashbyhq.com/posting-api/job-board/logitechco?includeCompensation=true"
    payload = {
        "jobs": [
            {
                "id": "ab1",
                "title": "Supply Chain Planner",
                "location": "Hubballi, Karnataka",
                "workplaceType": "OnSite",
                "isRemote": False,
                "employmentType": "FullTime",
                "descriptionPlain": "Manage Karnataka distribution hubs.",
                "publishedAt": now_iso,
                "applyUrl": "https://jobs.ashbyhq.com/logitechco/ab1/application",
            },
            {
                "id": "ab2",
                "title": "Remote Support Specialist",
                "location": "Remote",
                "isRemote": True,
                "descriptionPlain": "Customer support.",
                "publishedAt": now_iso,
                "jobUrl": "https://jobs.ashbyhq.com/logitechco/ab2",
            },
            {
                "id": "ab3",
                "title": "US Logistics Manager",
                "location": "Austin, TX",
                "isRemote": False,
                "descriptionPlain": "US warehouse ops.",
                "publishedAt": now_iso,
                "jobUrl": "https://jobs.ashbyhq.com/logitechco/ab3",
            },
        ]
    }
    monkeypatch.setattr(
        "app.collectors.ashby_collector.httpx.AsyncClient",
        _fake_client_cls({ashby_url: _FakeResp(200, payload)}),
    )

    ashby = AshbyJobSource()
    targets = [
        VerifiedCompanyTarget(
            id="comp_log", name="LogiTechCo", normalized_name="logitechco",
            ats_provider="ashby", ats_slug="logitechco",
        )
    ]
    jobs = await ashby.search_jobs_for_companies(targets, limit=20)
    assert len(jobs) == 2
    assert jobs[0].location_priority == "P2"
    assert jobs[0].salary_min is None and jobs[0].currency is None
    assert jobs[1].location_eligibility == "LOCATION_VERIFICATION_REQUIRED"


# 6. Remotive & Jobicy multi-industry + verification preservation
@pytest.mark.asyncio
async def test_remotive_and_jobicy_preserve_verification_required_and_no_fake_skills(monkeypatch):
    now_iso = datetime.now(timezone.utc).isoformat()
    rem_payload = {
        "jobs": [
            {
                "id": 1,
                "title": "Financial Controller",
                "company_name": "GlobalFin",
                "candidate_required_location": "Worldwide",
                "description": "<p>Finance leadership</p>",
                "publication_date": now_iso,
                "url": "https://remotive.com/remote-jobs/1",
            },
            {
                "id": 2,
                "title": "US Tax Manager",
                "company_name": "USTax",
                "candidate_required_location": "USA Only",
                "description": "<p>US tax</p>",
                "publication_date": now_iso,
                "url": "https://remotive.com/remote-jobs/2",
            },
        ]
    }
    jobicy_payload = {
        "jobs": [
            {
                "id": 9,
                "jobTitle": "HR Operations Specialist",
                "companyName": "PeopleFirst",
                "jobGeo": "India",
                "jobDescription": "<p>Remote across India</p>",
                "pubDate": now_iso,
                "url": "https://jobicy.com/jobs/9",
            }
        ]
    }
    monkeypatch.setattr(
        "app.collectors.remotive_collector.httpx.AsyncClient",
        _fake_client_cls(
            {
                "https://remotive.com/api/remote-jobs": _FakeResp(200, rem_payload),
                "https://jobicy.com/api/v2/remote-jobs": _FakeResp(200, jobicy_payload),
            }
        ),
    )

    rem_jobs = await RemotiveJobSource().search_jobs(limit=10)
    assert len(rem_jobs) == 1
    assert rem_jobs[0].title == "Financial Controller"
    assert rem_jobs[0].location_eligibility == "LOCATION_VERIFICATION_REQUIRED"
    assert rem_jobs[0].skills_required == []
    assert rem_jobs[0].experience_level is None
    assert rem_jobs[0].currency is None

    jobicy_jobs = await JobicyJobSource().search_jobs(limit=10)
    assert len(jobicy_jobs) == 1
    assert jobicy_jobs[0].title == "HR Operations Specialist"
    assert jobicy_jobs[0].location_priority == "P3"
    assert jobicy_jobs[0].skills_required == []
    assert jobicy_jobs[0].salary_min is None and jobicy_jobs[0].currency is None


# 7. Mock collector restricted out of production
@pytest.mark.asyncio
async def test_india_jobs_mock_collector_disabled_in_production(monkeypatch):
    collector = IndiaJobsCollector()
    monkeypatch.setattr(settings, "APP_ENV", "production")
    assert await collector.search_jobs(limit=5) == []
    assert await collector.health_check() is False

    monkeypatch.setattr(settings, "APP_ENV", "development")
    assert len(await collector.search_jobs(limit=5)) > 0


# 8. Strict company association & missing schema resilience
@pytest.mark.asyncio
async def test_ingestion_company_association_strict_and_missing_schema_safe(isolated_db):
    now = datetime.now(timezone.utc)
    verified_comp = Company(
        id="comp_verified",
        name="Razorpay",
        normalized_name="razorpay",
        industry="Finance",
        website_url="https://razorpay.com",
        careers_url="https://boards.greenhouse.io/razorpay",
        ats_provider="greenhouse",
        ats_slug="razorpay",
        verification_status="VERIFIED",
    )
    unverified_comp = Company(
        id="comp_unverified",
        name="Unverified Labs",
        normalized_name="unverified labs",
        industry="Technology",
        website_url="https://unverifiedlabs.com",
        ats_provider="lever",
        ats_slug="unverifiedlabs",
        verification_status="UNVERIFIED",
    )
    isolated_db.add_all([verified_comp, unverified_comp])
    isolated_db.commit()

    incoming = [
        # Valid ATS slug + compatible name -> linked
        NormalizedJob(
            source_id="naukri",
            source_job_id="j_slug_ok",
            title="Product Analyst",
            company="Razorpay",
            location="Bengaluru, Karnataka",
            description="Analytics role",
            posted_at=now,
            application_url="https://boards.greenhouse.io/razorpay/jobs/999",
        ),
        # Conflicting company name on same ATS slug -> NOT linked (company_id=None)
        NormalizedJob(
            source_id="naukri",
            source_job_id="j_conflict",
            title="Product Analyst",
            company="Completely Different Corp",
            location="Bengaluru, Karnataka",
            description="Analytics role",
            posted_at=now,
            application_url="https://boards.greenhouse.io/razorpay/jobs/1000",
        ),
        # Unverified company -> NOT linked (company_id=None)
        NormalizedJob(
            source_id="naukri",
            source_job_id="j_unv",
            title="Backend Engineer",
            company="Unverified Labs",
            location="Bengaluru, Karnataka",
            description="Python role",
            posted_at=now,
            application_url="https://unverifiedlabs.com/jobs/1",
        ),
    ]

    class FakeSource:
        source_name = "Fake"

        async def search_jobs(self, **kwargs):
            return incoming

    service = JobIngestionService()
    service.registry = SimpleNamespace(get=lambda _sid: FakeSource())
    res = await service.ingest_from_source("naukri", isolated_db)
    assert res["inserted"] == 3

    j_ok = isolated_db.query(Job).filter(Job.external_id == "j_slug_ok").first()
    j_conflict = isolated_db.query(Job).filter(Job.external_id == "j_conflict").first()
    j_unv = isolated_db.query(Job).filter(Job.external_id == "j_unv").first()

    assert j_ok.company_id == "comp_verified"
    assert j_conflict.company_id is None
    assert j_unv.company_id is None


@pytest.mark.asyncio
async def test_ingestion_handles_missing_companies_table_without_poisoning_tx():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    # Create all tables except companies to simulate pre-Phase-2 schema
    for table in Base.metadata.sorted_tables:
        if table.name != Company.__tablename__:
            table.create(bind=engine)
    Session = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    db = Session()
    now = datetime.now(timezone.utc)

    class FakeSource:
        source_name = "Test"

        async def search_jobs(self, **kwargs):
            return [
                NormalizedJob(
                    source_id="remotive",
                    source_job_id="no_comp_tbl_1",
                    title="Operations Lead",
                    company="AnyCo",
                    location="Bengaluru, India",
                    description="Ops role",
                    posted_at=now,
                    application_url="https://anyco.example/jobs/1",
                )
            ]

    try:
        service = JobIngestionService()
        service.registry = SimpleNamespace(get=lambda _sid: FakeSource())
        res = await service.ingest_from_source("remotive", db)
        assert res["inserted"] == 1
        saved = db.query(Job).filter(Job.external_id == "no_comp_tbl_1").first()
        assert saved is not None
        assert saved.company_id is None
    finally:
        db.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_collector_health_check_reflects_actual_reachability(monkeypatch):
    gh = GreenhouseIndiaJobSource()
    monkeypatch.setattr(
        "app.collectors.base.httpx.AsyncClient",
        _fake_client_cls({"https://boards.greenhouse.io/": _FakeResp(200, "OK")}),
    )
    assert await gh.health_check() is True

    monkeypatch.setattr(
        "app.collectors.base.httpx.AsyncClient",
        _fake_client_cls({"https://boards.greenhouse.io/": _FakeResp(403, "Forbidden")}),
    )
    assert await gh.health_check() is False
