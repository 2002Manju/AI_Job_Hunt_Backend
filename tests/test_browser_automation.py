from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.core.database import get_db
from app.core.security import create_access_token, hash_password
from app.main import app
from app.models.application import Application
from app.models.candidate_profile import CandidateProfile
from app.models.job import Job
from app.models.resume import Resume
from app.models.user import User
from app.services.browser_automation.playwright_runner import (
    PlaywrightPrefillResult,
    playwright_form_runner,
    resolve_verified_resume_path,
)
from app.services.browser_automation.url_guard import (
    UnsafeURLError,
    validate_navigation_url,
)


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "file:///etc/passwd",
        "ftp://boards.greenhouse.io/acme",
        "http://localhost:8000/apply",
        "http://127.0.0.1/apply",
        "http://10.0.0.1/apply",
        "http://169.254.169.254/latest/meta-data",
        "https://user:pass@boards.greenhouse.io/acme",
        "https://example.com/apply",
    ],
)
def test_url_guard_rejects_unsafe_and_private_urls(bad_url: str):
    with pytest.raises(UnsafeURLError):
        validate_navigation_url(bad_url)


def test_url_guard_rejects_dns_resolving_to_private_ip(monkeypatch):
    import socket
    from app.services import company_discovery

    monkeypatch.setattr(
        company_discovery.socket,
        "getaddrinfo",
        lambda host, port, type=None: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))
        ],
    )
    with pytest.raises(UnsafeURLError):
        validate_navigation_url("https://careers.acme-test.org/apply")


def test_resolve_verified_resume_path_enforces_uploads_containment(tmp_path: Path):
    uploads_dir = tmp_path / "uploads" / "resumes"
    uploads_dir.mkdir(parents=True)
    valid_pdf = uploads_dir / "resume_1.pdf"
    valid_pdf.write_bytes(b"%PDF-1.4 sample")

    outside_pdf = tmp_path / "outside.pdf"
    outside_pdf.write_bytes(b"%PDF-1.4 outside")

    bad_ext = uploads_dir / "script.exe"
    bad_ext.write_bytes(b"MZ")

    assert resolve_verified_resume_path(str(valid_pdf), approved_uploads_dir=uploads_dir) == valid_pdf.resolve()
    assert resolve_verified_resume_path(str(outside_pdf), approved_uploads_dir=uploads_dir) is None
    assert resolve_verified_resume_path(str(bad_ext), approved_uploads_dir=uploads_dir) is None
    assert resolve_verified_resume_path(str(uploads_dir / "missing.pdf"), approved_uploads_dir=uploads_dir) is None


async def test_real_chromium_prefills_local_html_fixture_without_submitting(tmp_path: Path):
    uploads_dir = tmp_path / "uploads" / "resumes"
    uploads_dir.mkdir(parents=True)
    resume_file = uploads_dir / "candidate.pdf"
    resume_file.write_bytes(b"%PDF-1.4 dummy resume")
    shots_dir = tmp_path / "screenshots"

    local_html = """
    <!doctype html>
    <html>
      <head><title>Acme Cloud Application</title></head>
      <body>
        <h1>Apply for Senior Python Engineer</h1>
        <form id="app-form" onsubmit="window.__SUBMIT_CLICKED__ = true; return false;">
          <label for="full_name">Full Name</label>
          <input id="full_name" name="full_name" type="text" required />

          <label for="email">Email</label>
          <input id="email" name="email" type="email" required />

          <label for="phone">Phone</label>
          <input id="phone" name="phone" type="tel" />

          <label for="linkedin">LinkedIn URL</label>
          <input id="linkedin" name="linkedin_url" type="url" />

          <label for="notice">Notice Period (Days)</label>
          <input id="notice" name="notice_period" type="text" />

          <label for="work_auth">Work Authorization</label>
          <select id="work_auth" name="work_authorization">
            <option value="">Select...</option>
            <option value="indian_citizen">Indian Citizen</option>
          </select>

          <label for="cover">Cover Letter</label>
          <textarea id="cover" name="cover_letter"></textarea>

          <label for="resume_upload">Resume</label>
          <input id="resume_upload" name="resume" type="file" required />

          <button id="submit-btn" type="submit" onclick="window.__SUBMIT_CLICKED__ = true;">
            Submit Application
          </button>
        </form>
      </body>
    </html>
    """

    result = await playwright_form_runner.prefill_application_form(
        user_id="p6-user-1",
        application_id="p6-app-1",
        application_url=None,
        profile_data={
            "full_name": "Asha Rao",
            "email": "asha@example.com",
            "phone": "+91-9876543210",
            "location": "Bengaluru",
        },
        application_facts={
            "linkedin_url": "https://linkedin.com/in/asharao",
            "notice_period_days": 30,
            "work_authorization": "Indian Citizen",
        },
        prepared_answers=[],
        cover_letter_text="Excited to apply for the Senior Python Engineer role at Acme Cloud.",
        resume_file_path=str(resume_file),
        approved_uploads_dir=uploads_dir,
        screenshot_dir=shots_dir,
        html_content=local_html,
    )

    assert result.automation_mode == "ASSISTED_PLAYWRIGHT"
    assert result.gate_detected is None
    assert result.error is None
    assert len(result.form_schema) == 8
    assert result.unmapped_required_fields == []
    assert result.screenshot_path is not None
    shot_file = Path(result.screenshot_path)
    assert shot_file.exists() and shot_file.stat().st_size > 0
    assert shot_file.is_relative_to((shots_dir / "p6-user-1").resolve())
    assert "#resume_upload" in result.filled_payload
    assert result.filled_payload["#resume_upload"]["attached_filename"] == "candidate.pdf"
    assert result.filled_payload["#full_name"]["fact_key"] == "full_name"


@pytest.mark.parametrize(
    "gate_html,expected_gate",
    [
        (
            '<html><body><div class="cf-turnstile" data-sitekey="test-key"></div><input name="email" /></body></html>',
            "CAPTCHA",
        ),
        (
            '<html><body><form><input name="username" /><input type="password" name="password" /></form></body></html>',
            "LOGIN_WALL",
        ),
        (
            '<html><body><form><input autocomplete="one-time-code" name="otp_code" /></form></body></html>',
            "MFA_OTP",
        ),
    ],
)
async def test_real_chromium_halts_immediately_on_security_gates(
    tmp_path: Path, gate_html: str, expected_gate: str
):
    result = await playwright_form_runner.prefill_application_form(
        user_id="p6-user-gate",
        application_id="p6-app-gate",
        application_url=None,
        profile_data={"full_name": "Asha Rao", "email": "asha@example.com"},
        application_facts={},
        prepared_answers=[],
        cover_letter_text="Cover letter",
        resume_file_path=None,
        screenshot_dir=tmp_path / "shots",
        html_content=gate_html,
    )

    assert result.automation_mode == "MANUAL_ASSISTED"
    assert result.gate_detected == expected_gate
    assert result.filled_payload == {}
    assert result.screenshot_path is None


async def test_disabled_browser_automation_uses_manual_assisted(monkeypatch):
    monkeypatch.setattr(settings, "ENABLE_BROWSER_AUTOMATION", False)
    result = await playwright_form_runner.prefill_application_form(
        user_id="u1",
        application_id="a1",
        application_url="https://boards.greenhouse.io/acme/jobs/1",
        profile_data={},
        application_facts={},
        prepared_answers=[],
        cover_letter_text=None,
        resume_file_path=None,
    )
    assert result.automation_mode == "MANUAL_ASSISTED"
    assert result.gate_detected == "DISABLED"


def test_prefill_and_screenshot_endpoints_owner_scoped(tmp_path: Path, monkeypatch):
    db_gen = get_db()
    db = next(db_gen)
    try:
        db.query(Application).delete()
        db.query(CandidateProfile).delete()
        db.query(Resume).delete()
        db.query(Job).delete()
        db.query(User).delete()
        db.commit()

        user_a = User(
            id="p6-api-ua",
            email="p6a@example.com",
            name="User A",
            hashed_password=hash_password("Pass123!"),
        )
        user_b = User(
            id="p6-api-ub",
            email="p6b@example.com",
            name="User B",
            hashed_password=hash_password("Pass123!"),
        )
        db.add_all([user_a, user_b])
        db.flush()

        resume_a = Resume(
            id="p6-api-ra",
            user_id=user_a.id,
            filename="a.pdf",
            file_type="pdf",
            raw_text="Python developer",
            is_active=True,
        )
        db.add(resume_a)
        db.flush()

        profile_a = CandidateProfile(
            id="p6-api-pa",
            user_id=user_a.id,
            resume_id=resume_a.id,
            full_name="User A",
            email="p6a@example.com",
        )
        job = Job(
            id="p6-api-job",
            source_id="greenhouse_india",
            title="Python Dev",
            company="Acme",
            location="Bengaluru",
            description="Backend role",
            url="https://boards.greenhouse.io/acme/jobs/999",
            content_hash="p6-api-hash",
            posted_at=datetime.now(timezone.utc),
        )
        app_a = Application(
            id="p6-api-app",
            user_id=user_a.id,
            job_id=job.id,
            resume_id=resume_a.id,
            status="READY_FOR_REVIEW",
            application_url=job.url,
            cover_letter_text="Tailored cover letter",
            prepared_answers=[],
            missing_fields=[],
            status_history=[],
        )
        db.add_all([profile_a, job, app_a])
        db.commit()

        shot_dir = tmp_path / "screenshots"
        user_shot_dir = shot_dir / user_a.id
        user_shot_dir.mkdir(parents=True)
        fake_png = user_shot_dir / f"{app_a.id}.png"
        fake_png.write_bytes(b"\x89PNG\r\n\x1a\n")

        monkeypatch.setattr(settings, "SCREENSHOT_DIR", str(shot_dir))
        monkeypatch.setattr(
            playwright_form_runner,
            "prefill_application_form",
            AsyncMock(
                return_value=PlaywrightPrefillResult(
                    automation_mode="ASSISTED_PLAYWRIGHT",
                    form_schema=[{"name": "email", "type": "email"}],
                    filled_payload={"#email": {"fact_key": "email", "filled": True}},
                    screenshot_path=str(fake_png),
                )
            ),
        )

        client = TestClient(app)
        headers_a = {"Authorization": f"Bearer {create_access_token(user_a.id, user_a.email)}"}
        headers_b = {"Authorization": f"Bearer {create_access_token(user_b.id, user_b.email)}"}

        # Owner can prefill and fetch screenshot
        prefill_resp = client.post(f"/api/v1/applications/{app_a.id}/prefill", headers=headers_a)
        assert prefill_resp.status_code == 200, prefill_resp.text
        assert prefill_resp.json()["automation_mode"] == "ASSISTED_PLAYWRIGHT"

        shot_resp = client.get(f"/api/v1/applications/{app_a.id}/screenshot", headers=headers_a)
        assert shot_resp.status_code == 200
        assert shot_resp.headers["content-type"].startswith("image/png")

        # Another user cannot prefill or access owner's screenshot
        assert client.post(f"/api/v1/applications/{app_a.id}/prefill", headers=headers_b).status_code == 404
        assert client.get(f"/api/v1/applications/{app_a.id}/screenshot", headers=headers_b).status_code == 404
    finally:
        db_gen.close()
