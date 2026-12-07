from datetime import datetime, timezone
import uuid

import pytest

from app.core.database import get_db
from app.models.application import Application
from app.models.candidate_profile import CandidateProfile
from app.models.job import Job
from app.models.resume import Resume
from app.models.user import User
from app.schemas.application import (
    ApplicationApproveRequest,
    ApplicationRejectRequest,
    ApplicationSubmitRequest,
    ManualSubmitConfirmRequest,
)
from app.services.application_workflow_service import (
    ApplicationWorkflowError,
    application_workflow_service,
)
from app.services.browser_automation.playwright_runner import PlaywrightSubmitResult


@pytest.fixture()
def workflow_records():
    db_gen = get_db()
    db = next(db_gen)
    suffix = uuid.uuid4().hex
    user = User(id=f"p7-user-{suffix}", email=f"p7-{suffix}@example.com", name="Phase Seven")
    resume = Resume(
        id=f"p7-resume-{suffix}",
        user_id=user.id,
        filename="resume.pdf",
        file_type="pdf",
        raw_text="Python engineer",
        file_hash=f"resume-hash-{suffix}",
    )
    profile = CandidateProfile(
        id=f"p7-profile-{suffix}",
        user_id=user.id,
        resume_id=resume.id,
        full_name="Phase Seven",
        email=user.email,
        skills=["Python"],
        application_facts={"work_authorization": "India"},
    )
    job = Job(
        id=f"p7-job-{suffix}",
        source_id="phase7-test",
        title="Python Engineer",
        company="Phase Seven Labs",
        location="Bengaluru",
        description="Python role",
        url="https://jobs.example.org/phase7",
        content_hash=f"p7-job-hash-{suffix}",
        posted_at=datetime.now(timezone.utc),
    )
    application = Application(
        id=f"p7-app-{suffix}",
        user_id=user.id,
        job_id=job.id,
        resume_id=resume.id,
        status="READY_FOR_REVIEW",
        application_url=job.url,
        cover_letter_text="Approved cover letter",
        prepared_answers=[],
        missing_fields=[],
        form_schema=[],
        filled_payload={"email": user.email},
        status_history=[],
    )
    db.add_all([user, resume, profile, job, application])
    db.commit()
    try:
        yield db, user, application
    finally:
        db.query(Application).filter(Application.id == application.id).delete()
        db.query(CandidateProfile).filter(CandidateProfile.id == profile.id).delete()
        db.query(Job).filter(Job.id == job.id).delete()
        db.query(Resume).filter(Resume.id == resume.id).delete()
        db.query(User).filter(User.id == user.id).delete()
        db.commit()
        db_gen.close()


def test_approval_creates_sha256_snapshot_and_requires_no_missing_fields(workflow_records):
    db, user, application = workflow_records

    response = application_workflow_service.approve(
        db=db,
        user_id=user.id,
        application_id=application.id,
        request=ApplicationApproveRequest(notes="Reviewed"),
    )

    assert response.approval_status == "APPROVED"
    assert response.approval_hash is not None
    assert len(response.approval_hash) == 64
    assert application.status == "APPROVED"


def test_submit_requires_approval(workflow_records):
    db, user, application = workflow_records

    with pytest.raises(ApplicationWorkflowError, match="approval"):
        import asyncio

        asyncio.run(
            application_workflow_service.submit(
                db=db,
                user_id=user.id,
                application_id=application.id,
                request=ApplicationSubmitRequest(),
            )
        )


def test_payload_drift_invalidates_approval(workflow_records):
    db, user, application = workflow_records
    application_workflow_service.approve(
        db=db,
        user_id=user.id,
        application_id=application.id,
        request=ApplicationApproveRequest(),
    )
    application.cover_letter_text = "Changed after approval"
    db.commit()

    with pytest.raises(ApplicationWorkflowError, match="changed"):
        application_workflow_service.manual_confirm(
            db=db,
            user_id=user.id,
            application_id=application.id,
            request=ManualSubmitConfirmRequest(),
        )

    assert application.approval_status == "PENDING"
    assert application.approval_hash is None


def test_manual_confirmation_requires_approval_and_prevents_duplicates(workflow_records):
    db, user, application = workflow_records
    application_workflow_service.approve(
        db=db,
        user_id=user.id,
        application_id=application.id,
        request=ApplicationApproveRequest(),
    )

    response = application_workflow_service.manual_confirm(
        db=db,
        user_id=user.id,
        application_id=application.id,
        request=ManualSubmitConfirmRequest(
            external_confirmation_id="external-123",
            notes="Confirmed on employer portal",
        ),
    )

    assert response.status == "SUBMITTED"
    assert response.external_confirmation_id == "external-123"
    assert response.submitted_at is not None

    with pytest.raises(ApplicationWorkflowError, match="already been submitted"):
        application_workflow_service.manual_confirm(
            db=db,
            user_id=user.id,
            application_id=application.id,
            request=ManualSubmitConfirmRequest(),
        )


@pytest.mark.asyncio
async def test_automated_submit_records_only_real_confirmation(workflow_records, monkeypatch):
    db, user, application = workflow_records
    application_workflow_service.approve(
        db=db,
        user_id=user.id,
        application_id=application.id,
        request=ApplicationApproveRequest(),
    )

    async def fake_submit(**kwargs):
        return PlaywrightSubmitResult(
            submission_outcome="SUBMITTED",
            automation_mode="ASSISTED_PLAYWRIGHT",
            external_confirmation_id="browser-confirmed",
        )

    monkeypatch.setattr(
        "app.services.application_workflow_service.playwright_form_runner.submit_approved_form",
        fake_submit,
    )
    monkeypatch.setattr(
        "app.services.application_workflow_service.validate_navigation_url",
        lambda url: url,
    )
    response = await application_workflow_service.submit(
        db=db,
        user_id=user.id,
        application_id=application.id,
        request=ApplicationSubmitRequest(),
    )

    assert response.status == "SUBMITTED"
    assert response.external_confirmation_id == "browser-confirmed"
    assert response.submitted_at is not None
