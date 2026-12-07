import json
import socket
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import settings
from app.core.database import Base, get_db
from app.core.security import create_access_token, hash_password
from app.main import app
from app.models.company import Company
from app.models.job import Job
from app.models.user import User
from app.services.company_discovery import (
    CompanyDiscoveryService,
    SafeHttpFetcher,
    UnsafeURLError,
    detect_ats_from_url,
    resolve_and_validate_host,
    validate_public_url,
)
from app.services.company_portal_registry import (
    COMPANY_PORTAL_REGISTRY,
    get_direct_career_url,
    normalize_company_name,
)


def _public_dns(_host, _port, type=None):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]


class _FakeStream:
    def __init__(self, peer_ip: str = "93.184.216.34"):
        self._peer_ip = peer_ip

    def get_extra_info(self, name: str):
        if name == "peername":
            return (self._peer_ip, 443)
        return None


class _FakeHttpResponse:
    def __init__(self, status_code=200, text="", headers=None, peer_ip="93.184.216.34"):
        self.status_code = status_code
        self.text = text
        self.content = text.encode("utf-8")
        self.encoding = "utf-8"
        self.headers = headers or {"content-type": "text/html"}
        self.extensions = {"network_stream": _FakeStream(peer_ip)}


class _FakeStreamCtx:
    def __init__(self, response):
        self._response = response

    async def __aenter__(self):
        return self._response

    async def __aexit__(self, *args):
        return False


def _make_fake_client_factory(route_map):
    class FakeAsyncClient:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, headers=None):
            val = route_map.get(url)
            if isinstance(val, Exception):
                raise val
            if callable(val):
                return val(url)
            return val or _FakeHttpResponse(404, "Not Found")

    return FakeAsyncClient


@pytest.fixture()
def isolated_db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    TestingSession = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    db = TestingSession()
    try:
        yield db
    finally:
        db.close()
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


# 1. Name Normalization & Registry Matching
def test_company_name_normalization_preserves_geography():
    assert normalize_company_name("Razorpay Software Pvt. Ltd.") == "razorpay software"
    assert normalize_company_name("Razorpay Private Limited") == "razorpay"
    assert normalize_company_name("Acme Corp.") == "acme"
    assert normalize_company_name("Acme Inc.") == "acme"
    # Geographic tokens like India must NOT be stripped automatically
    assert normalize_company_name("Amazon India") == "amazon india"
    assert normalize_company_name("Amazon") == "amazon"
    assert normalize_company_name("Amazon India") != normalize_company_name("Amazon")


def test_company_portal_registry_exact_and_token_matching_backward_compatible():
    for key, expected_url in COMPANY_PORTAL_REGISTRY.items():
        assert get_direct_career_url(key) == expected_url

    assert get_direct_career_url("Razorpay Pvt. Ltd.") == "https://razorpay.com/jobs/"
    assert get_direct_career_url("Razorpay India") == "https://razorpay.com/jobs/"
    # Must NOT match unrelated substrings ("ola" inside "Solaris", "go" inside "google")
    assert get_direct_career_url("Solaris Corp") is None
    assert get_direct_career_url("Motorola") is None
    assert get_direct_career_url("Go") is None
    assert get_direct_career_url("") is None


# 2. SSRF Protection Tests
@pytest.mark.parametrize(
    "unsafe_url",
    [
        "",
        "ftp://example.com/careers",
        "file:///etc/passwd",
        "javascript:alert(1)",
        "https://user:pass@example.com/careers",
        "http://localhost/admin",
        "http://localhost.localdomain:8000",
        "http://service.internal/jobs",
        "http://printer.local/jobs",
        "http://127.0.0.1/jobs",
        "http://10.0.0.5/jobs",
        "http://172.16.0.10/jobs",
        "http://192.168.1.1/jobs",
        "http://169.254.169.254/latest/meta-data/",
        "http://0.0.0.0/jobs",
        "http://[::1]/jobs",
        "http://[fe80::1]/jobs",
        "http://[fc00::1]/jobs",
        "http://[::ffff:127.0.0.1]/jobs",
    ],
)
def test_ssrf_blocks_unsafe_urls_and_ips(unsafe_url):
    with pytest.raises(UnsafeURLError):
        validate_public_url(unsafe_url)


def test_ssrf_blocks_dns_resolving_to_private_ip():
    def private_dns(_host, _port, type=None):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.20.30.40", 443))]

    with pytest.raises(UnsafeURLError):
        resolve_and_validate_host("evil-rebind.example", 443, resolver=private_dns)

    ips = resolve_and_validate_host("careers.example.com", 443, resolver=_public_dns)
    assert ips == ["93.184.216.34"]


@pytest.mark.asyncio
async def test_ssrf_blocks_unsafe_redirect_and_dns_rebinding_peer_ip(monkeypatch):
    fetcher = SafeHttpFetcher(min_interval_seconds=0.0, dns_resolver=_public_dns)

    routes_redirect = {
        "https://careers.example.com/start": _FakeHttpResponse(
            302, "", headers={"Location": "http://169.254.169.254/latest/meta-data/"}
        )
    }
    monkeypatch.setattr(
        "app.services.company_discovery.httpx.AsyncClient",
        _make_fake_client_factory(routes_redirect),
    )
    with pytest.raises(UnsafeURLError):
        await fetcher.fetch("https://careers.example.com/start")

    routes_rebind = {
        "https://rebind.example.com/jobs": _FakeHttpResponse(
            200, "<html></html>", peer_ip="127.0.0.1"
        )
    }
    monkeypatch.setattr(
        "app.services.company_discovery.httpx.AsyncClient",
        _make_fake_client_factory(routes_rebind),
    )
    with pytest.raises(UnsafeURLError):
        await fetcher.fetch("https://rebind.example.com/jobs")


@pytest.mark.asyncio
async def test_fetcher_enforces_response_size_limit(monkeypatch):
    fetcher = SafeHttpFetcher(min_interval_seconds=0.0, max_bytes=100, dns_resolver=_public_dns)
    routes = {
        "https://big.example.com/careers": _FakeHttpResponse(200, "A" * 500)
    }
    monkeypatch.setattr(
        "app.services.company_discovery.httpx.AsyncClient",
        _make_fake_client_factory(routes),
    )
    res = await fetcher.fetch("https://big.example.com/careers")
    assert len(res.body_text) == 100


# 3. Seed Import & Multi-Industry Registry
def test_seed_companies_multi_industry_and_idempotent(isolated_db):
    service = CompanyDiscoveryService(fetcher=SafeHttpFetcher(min_interval_seconds=0.0))
    summary1 = service.seed_companies(isolated_db)

    assert summary1["inserted"] >= 100
    assert summary1["total_companies"] == summary1["inserted"]
    for required_industry in (
        "Technology",
        "Finance",
        "Healthcare",
        "Manufacturing",
        "Automotive",
        "Retail",
        "FMCG",
        "Logistics",
        "Consulting",
        "Education",
        "Telecommunications",
    ):
        assert summary1["by_industry"].get(required_industry, 0) >= 1

    # Static seeds must NEVER be marked VERIFIED without actual verification
    assert summary1["by_verification_status"].get("VERIFIED", 0) == 0
    assert summary1["by_verification_status"].get("UNVERIFIED", 0) == summary1["total_companies"]

    # Second run is strictly idempotent
    summary2 = service.seed_companies(isolated_db)
    assert summary2["inserted"] == 0
    assert summary2["updated"] == 0
    assert summary2["total_companies"] == summary1["total_companies"]


def test_duplicate_prevention_and_company_job_relationship(isolated_db):
    service = CompanyDiscoveryService()
    c1, created1 = service.create_or_get_company(
        isolated_db, name="Bharat Motors Pvt. Ltd.", industry="Manufacturing", office_locations=["Bengaluru"]
    )
    assert created1 is True
    c2, created2 = service.create_or_get_company(
        isolated_db, name="Bharat Motors Private Limited", industry="Manufacturing"
    )
    assert created2 is False
    assert c2.id == c1.id

    # Distinct geography entity is NOT merged blindly
    c3, created3 = service.create_or_get_company(
        isolated_db, name="Bharat Motors India", industry="Manufacturing"
    )
    assert created3 is True
    assert c3.id != c1.id

    # Optional Job.company_id relationship works
    job = Job(
        company_id=c1.id,
        source_id="custom",
        title="Manufacturing Engineer",
        company=c1.name,
        location="Bengaluru, Karnataka",
        description="Plant engineering role.",
        url="https://bharatmotors.example/jobs/1",
        content_hash="comp_job_1",
    )
    isolated_db.add(job)
    isolated_db.commit()
    isolated_db.refresh(c1)
    assert len(c1.jobs) == 1
    assert c1.jobs[0].id == job.id


# 4. ATS Detection & Ownership Verification Tests
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "provider,career_url,probe_url,probe_body",
    [
        (
            "greenhouse",
            "https://boards.greenhouse.io/acmecorp",
            "https://boards-api.greenhouse.io/v1/boards/acmecorp/jobs",
            json.dumps({"jobs": [{"id": 1, "title": "Engineer", "company": "Acme Corp"}]}),
        ),
        (
            "lever",
            "https://jobs.lever.co/acmecorp",
            "https://api.lever.co/v0/postings/acmecorp?mode=json",
            json.dumps([{"id": "1", "text": "Backend Engineer", "hostedUrl": "https://jobs.lever.co/acmecorp/1"}]),
        ),
        (
            "ashby",
            "https://jobs.ashbyhq.com/acmecorp",
            "https://api.ashbyhq.com/posting-api/job-board/acmecorp",
            json.dumps({"jobs": [{"id": "a1", "title": "Product Engineer", "organization": "Acme Corp"}]}),
        ),
    ],
)
async def test_ats_detection_and_verified_ownership(
    isolated_db, monkeypatch, provider, career_url, probe_url, probe_body
):
    fetcher = SafeHttpFetcher(min_interval_seconds=0.0, dns_resolver=_public_dns)
    service = CompanyDiscoveryService(fetcher=fetcher)

    routes = {
        "https://acmecorp.com": _FakeHttpResponse(
            200, f'<html><body><a href="{career_url}">Careers</a></body></html>'
        ),
        probe_url: _FakeHttpResponse(
            200, probe_body, headers={"content-type": "application/json"}
        ),
    }
    monkeypatch.setattr(
        "app.services.company_discovery.httpx.AsyncClient",
        _make_fake_client_factory(routes),
    )

    comp = await service.discover_and_verify(
        db=isolated_db,
        name="Acme Corp",
        industry="Technology",
        website_url="https://acmecorp.com",
        office_locations=["Bengaluru"],
    )
    assert comp.ats_provider == provider
    assert comp.ats_slug == "acmecorp"
    assert comp.careers_url == career_url
    assert comp.verification_status == "VERIFIED"
    assert comp.verification_http_status == 200


@pytest.mark.asyncio
async def test_workday_smartrecruiters_and_custom_career_detection(isolated_db, monkeypatch):
    fetcher = SafeHttpFetcher(min_interval_seconds=0.0, dns_resolver=_public_dns)
    service = CompanyDiscoveryService(fetcher=fetcher)

    assert detect_ats_from_url("https://megacorp.wd5.myworkdayjobs.com/MegaCareers") == ("workday", "megacorp")
    assert detect_ats_from_url("https://jobs.smartrecruiters.com/FinBank") == ("smartrecruiters", "finbank")

    routes = {
        "https://megacorp.wd5.myworkdayjobs.com/MegaCareers": _FakeHttpResponse(
            200, "<html><title>MegaCorp Careers</title><body><h1>Open Positions at MegaCorp</h1></body></html>"
        ),
        "https://jobs.smartrecruiters.com/FinBank": _FakeHttpResponse(
            200, "<html><title>FinBank Jobs</title><body><h1>FinBank Open Positions</h1></body></html>"
        ),
        "https://healthplus.in": _FakeHttpResponse(
            200, '<html><body><a href="/careers">Join Our Team</a></body></html>'
        ),
        "https://healthplus.in/careers": _FakeHttpResponse(
            200,
            '<html><title>HealthPlus Careers</title><script type="application/ld+json">{"@type":"JobPosting","hiringOrganization":{"name":"HealthPlus"}}</script><body>Open Positions</body></html>',
        ),
        "https://unrelated.example.com/page": _FakeHttpResponse(200, "<html><body>Hello World</body></html>"),
    }
    monkeypatch.setattr(
        "app.services.company_discovery.httpx.AsyncClient",
        _make_fake_client_factory(routes),
    )

    wd = await service.discover_and_verify(
        isolated_db, name="MegaCorp", industry="Manufacturing",
        careers_url="https://megacorp.wd5.myworkdayjobs.com/MegaCareers",
    )
    assert wd.ats_provider == "workday"
    assert wd.verification_status == "VERIFIED"

    sr = await service.discover_and_verify(
        isolated_db, name="FinBank", industry="Finance",
        careers_url="https://jobs.smartrecruiters.com/FinBank",
    )
    assert sr.ats_provider == "smartrecruiters"
    assert sr.verification_status == "VERIFIED"

    custom = await service.discover_and_verify(
        isolated_db, name="HealthPlus", industry="Healthcare",
        website_url="https://healthplus.in",
    )
    assert custom.ats_provider == "custom"
    assert custom.careers_url == "https://healthplus.in/careers"
    assert custom.verification_status == "VERIFIED"

    # HTTP 200 alone without career/ownership evidence must NOT mark VERIFIED
    no_evidence = await service.discover_and_verify(
        isolated_db, name="TargetBank", industry="Finance",
        careers_url="https://unrelated.example.com/page",
    )
    assert no_evidence.verification_status == "UNVERIFIED"


@pytest.mark.asyncio
async def test_unreachable_404_403_captcha_and_login_blocks(isolated_db, monkeypatch):
    fetcher = SafeHttpFetcher(min_interval_seconds=0.0, dns_resolver=_public_dns)
    service = CompanyDiscoveryService(fetcher=fetcher)

    routes = {
        "https://missing.example.com/careers": _FakeHttpResponse(404, "Not Found"),
        "https://forbidden.example.com/careers": _FakeHttpResponse(403, "Forbidden"),
        "https://captcha.example.com/careers": _FakeHttpResponse(
            200, '<html><div class="g-recaptcha">Verify you are human</div></html>'
        ),
        "https://login.example.com/careers": _FakeHttpResponse(
            200, '<html><form><input type="password" />Sign in to continue</form></html>'
        ),
        "https://timeout.example.com/careers": httpx.ConnectError("connection refused"),
    }
    monkeypatch.setattr(
        "app.services.company_discovery.httpx.AsyncClient",
        _make_fake_client_factory(routes),
    )

    c404 = await service.discover_and_verify(isolated_db, name="MissingCo", careers_url="https://missing.example.com/careers")
    assert c404.verification_status == "UNREACHABLE"
    assert c404.verification_http_status == 404

    c403 = await service.discover_and_verify(isolated_db, name="ForbiddenCo", careers_url="https://forbidden.example.com/careers")
    assert c403.verification_status == "UNVERIFIED"
    assert c403.verification_http_status == 403

    ccap = await service.discover_and_verify(isolated_db, name="CaptchaCo", careers_url="https://captcha.example.com/careers")
    assert ccap.verification_status == "UNVERIFIED"
    assert "captcha" in (ccap.verification_notes or "").lower()

    clogin = await service.discover_and_verify(isolated_db, name="LoginCo", careers_url="https://login.example.com/careers")
    assert clogin.verification_status == "UNVERIFIED"
    assert "login" in (clogin.verification_notes or "").lower()

    ctimeout = await service.discover_and_verify(isolated_db, name="TimeoutCo", careers_url="https://timeout.example.com/careers")
    assert ctimeout.verification_status == "UNREACHABLE"


# 5. API Endpoint & Authorization Tests
def test_companies_api_auth_admin_and_crud_filtering(monkeypatch):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    TestingSession = sessionmaker(bind=engine, autocommit=False, autoflush=False)

    db = TestingSession()
    cand = User(
        id="cand-1", email="cand@example.com", name="Candidate",
        hashed_password=hash_password("pass123456"), is_admin=False,
    )
    admin = User(
        id="adm-1", email="adm@example.com", name="Admin",
        hashed_password=hash_password("admin123456"), is_admin=True,
    )
    db.add_all([cand, admin])
    db.commit()
    db.close()

    def override_get_db():
        s = TestingSession()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = override_get_db
    monkeypatch.setattr(settings, "APP_ENV", "production")
    monkeypatch.setattr(settings, "AUTH_ALLOW_DEFAULT_USER", False)

    cand_headers = {"Authorization": f"Bearer {create_access_token('cand-1', 'cand@example.com')}"}
    admin_headers = {"Authorization": f"Bearer {create_access_token('adm-1', 'adm@example.com')}"}

    try:
        with TestClient(app) as client:
            # Unauthenticated rejected
            assert client.get("/api/v1/companies").status_code == 401

            # Non-admin blocked from seed endpoint
            assert client.post("/api/v1/companies/seed", headers=cand_headers).status_code == 403

            # Admin can seed
            seed_res = client.post("/api/v1/companies/seed", headers=admin_headers)
            assert seed_res.status_code == 200
            assert seed_res.json()["inserted"] >= 100

            # Candidate can create a new multi-industry company
            create_res = client.post(
                "/api/v1/companies",
                headers=cand_headers,
                json={
                    "name": "Mysuru Precision Tools",
                    "industry": "Manufacturing",
                    "office_locations": ["Mysuru", "Bengaluru"],
                },
            )
            assert create_res.status_code == 201
            comp_id = create_res.json()["id"]

            # Duplicate returns 409
            dup_res = client.post(
                "/api/v1/companies",
                headers=cand_headers,
                json={"name": "Mysuru Precision Tools Pvt. Ltd.", "industry": "Manufacturing"},
            )
            assert dup_res.status_code == 409

            # Unsafe SSRF URL rejected cleanly on API
            ssrf_res = client.post(
                "/api/v1/companies",
                headers=cand_headers,
                json={
                    "name": "BadLocalCo",
                    "industry": "Technology",
                    "website_url": "http://127.0.0.1/admin",
                },
            )
            assert ssrf_res.status_code == 400

            # Search & filter by industry & location
            list_res = client.get(
                "/api/v1/companies?industry=Manufacturing&location=Mysuru",
                headers=cand_headers,
            )
            assert list_res.status_code == 200
            assert list_res.json()["total"] == 1
            assert list_res.json()["items"][0]["id"] == comp_id

            # Get single company
            get_res = client.get(f"/api/v1/companies/{comp_id}", headers=cand_headers)
            assert get_res.status_code == 200
            assert get_res.json()["name"] == "Mysuru Precision Tools"
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(bind=engine)
        engine.dispose()
