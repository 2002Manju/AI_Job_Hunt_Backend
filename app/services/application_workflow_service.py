"""Phase 7 application approval and submission workflow.

This service is the only application-level entry point allowed to approve,
submit, or manually confirm an application.  Playwright remains responsible
for browser mechanics; this module owns authorization, hashing, state, and
duplicate-submission protection.
"""

from datetime import datetime, timezone
import hashlib
import hmac
import json
import logging
from typing import Any, Dict, Optional, Tuple

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.models.application import Application
from app.models.job import Job
from app.models.resume import Resume
from app.schemas.application import (
    ApplicationApproveRequest,
    ApplicationDraftResponse,
    ApplicationRejectRequest,
    ApplicationSubmitRequest,
    ManualSubmitConfirmRequest,
)
from app.services.application_prep_service import (
    ApplicationLockedError,
    ApplicationPrepService,
    ResourceNotFoundError,
    SchemaMigrationRequiredError,
    _get_safe_application_facts,
    applications_has_phase5_columns,
    applications_has_phase6_columns,
    applications_has_phase7_columns,
)
from app.services.browser_automation.playwright_runner import playwright_form_runner
from app.services.browser_automation.url_guard import UnsafeURLError, validate_navigation_url

logger = logging.getLogger("ai_job_hunt_backend.application_workflow")


class ApplicationWorkflowError(ValueError):
    """Raised when an application cannot transition to the requested state."""


class ApplicationWorkflowService:
    """Owner-scoped, hash-protected application lifecycle operations."""

    def __init__(self, prep_service: Optional[ApplicationPrepService] = None) -> None:
        self.prep_service = prep_service or ApplicationPrepService()

    def _require_phase7_schema(self, db: Session) -> None:
        if not applications_has_phase7_columns(db):
            raise SchemaMigrationRequiredError(
                "Application approval and submission require the Phase 7 database schema migration."
            )

    def _load_owned(self, db: Session, user_id: str, application_id: str) -> Tuple[Application, Optional[Job]]:
        self._require_phase7_schema(db)
        row = (
            db.query(Application, Job)
            .outerjoin(Job, Job.id == Application.job_id)
            .filter(Application.id == application_id, Application.user_id == user_id)
            .first()
        )
        if not row:
            raise ResourceNotFoundError("Application draft not found.")
        return row

    @staticmethod
    def _resume_identity(resume: Optional[Resume]) -> Optional[str]:
        if resume is None:
            return None
        if resume.file_hash:
            return f"sha256:{resume.file_hash}"
        return f"resume:{resume.id}:path:{resume.file_path or ''}"

    def build_approval_snapshot(
        self,
        application: Application,
        resume: Optional[Resume],
    ) -> Dict[str, Any]:
        """Build the exact persisted content that the user approves."""
        return {
            "job_id": application.job_id,
            "resume_id": application.resume_id,
            "resume_identity": self._resume_identity(resume),
            "application_url": application.application_url,
            "cover_letter_text": application.cover_letter_text,
            "prepared_answers": application.prepared_answers or [],
            "filled_payload": application.filled_payload or {},
        }

    def compute_approval_hash(
        self,
        application: Application,
        resume: Optional[Resume],
    ) -> str:
        snapshot = self.build_approval_snapshot(application, resume)
        canonical = json.dumps(snapshot, sort_keys=True, separators=(",", ":"), default=str)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def _load_resume(self, db: Session, application: Application, user_id: str) -> Optional[Resume]:
        if not application.resume_id:
            return None
        resume = db.query(Resume).filter(
            Resume.id == application.resume_id,
            Resume.user_id == user_id,
        ).first()
        if not resume:
            raise ResourceNotFoundError("The approved resume is no longer available.")
        return resume

    @staticmethod
    def _append_history(application: Application, action: str, **details: Any) -> None:
        entry = {
            "status": application.status,
            "action": action,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        entry.update(details)
        application.status_history = list(application.status_history or []) + [entry]

    @staticmethod
    def _commit(db: Session) -> None:
        try:
            db.commit()
        except SQLAlchemyError:
            db.rollback()
            raise

    def _serialize(
        self,
        db: Session,
        application: Application,
        job: Optional[Job],
    ) -> ApplicationDraftResponse:
        return self.prep_service._serialize_application(
            application,
            job,
            phase5_enabled=applications_has_phase5_columns(db),
            phase6_enabled=applications_has_phase6_columns(db),
            phase7_enabled=True,
        )

    def approve(
        self,
        db: Session,
        user_id: str,
        application_id: str,
        request: ApplicationApproveRequest,
    ) -> ApplicationDraftResponse:
        application, job = self._load_owned(db, user_id, application_id)
        current_status = (application.status or "").upper()
        if application.submitted_at or current_status == "SUBMITTED":
            raise ApplicationWorkflowError("A submitted application cannot be approved again.")
        if current_status == "REJECTED":
            raise ApplicationWorkflowError("A rejected application must be prepared again before approval.")
        if application.missing_fields:
            raise ApplicationWorkflowError(
                "Application cannot be approved while required candidate information is missing."
            )
        resume = self._load_resume(db, application, user_id)
        application.approval_status = "APPROVED"
        application.approved_at = datetime.now(timezone.utc)
        application.approval_hash = self.compute_approval_hash(application, resume)
        application.submission_error = None
        application.status = "APPROVED"
        if request.notes is not None:
            application.notes = request.notes
        self._append_history(application, "approved", approval_hash=application.approval_hash)
        self._commit(db)
        db.refresh(application)
        return self._serialize(db, application, job)

    def reject(
        self,
        db: Session,
        user_id: str,
        application_id: str,
        request: ApplicationRejectRequest,
    ) -> ApplicationDraftResponse:
        application, job = self._load_owned(db, user_id, application_id)
        if application.submitted_at or (application.status or "").upper() == "SUBMITTED":
            raise ApplicationWorkflowError("A submitted application cannot be rejected.")
        application.approval_status = "REJECTED"
        application.approved_at = None
        application.approval_hash = None
        application.status = "REJECTED"
        application.submission_error = request.reason
        if request.reason:
            application.notes = request.reason
        self._append_history(application, "rejected", reason=request.reason)
        self._commit(db)
        db.refresh(application)
        return self._serialize(db, application, job)

    def _assert_approved_and_current(
        self,
        db: Session,
        user_id: str,
        application: Application,
    ) -> Resume:
        if application.approval_status != "APPROVED" or not application.approval_hash:
            raise ApplicationWorkflowError("Explicit application approval is required before submission.")
        if application.submitted_at or (application.status or "").upper() == "SUBMITTED":
            raise ApplicationWorkflowError("This application has already been submitted.")
        resume = self._load_resume(db, application, user_id)
        current_hash = self.compute_approval_hash(application, resume)
        if not hmac.compare_digest(current_hash, application.approval_hash):
            application.approval_status = "PENDING"
            application.approval_hash = None
            application.approved_at = None
            application.status = "READY_FOR_REVIEW"
            self._append_history(application, "approval_invalidated", reason="approved_payload_changed")
            self._commit(db)
            raise ApplicationWorkflowError(
                "The approved application content changed. Review and approve it again."
            )
        return resume

    async def submit(
        self,
        db: Session,
        user_id: str,
        application_id: str,
        request: ApplicationSubmitRequest,
    ) -> ApplicationDraftResponse:
        if not request.confirm_submit:
            raise ApplicationWorkflowError("confirm_submit must be true to submit an application.")
        application, job = self._load_owned(db, user_id, application_id)
        resume = self._assert_approved_and_current(db, user_id, application)
        if not application.application_url:
            raise ApplicationWorkflowError("A public application URL is required for automated submission.")
        try:
            validate_navigation_url(application.application_url)
        except UnsafeURLError as exc:
            raise ApplicationWorkflowError(str(exc)) from exc

        from app.models.candidate_profile import CandidateProfile

        profile = db.query(CandidateProfile).filter(
            CandidateProfile.user_id == user_id,
            CandidateProfile.resume_id == application.resume_id,
        ).first()
        if not profile:
            raise ResourceNotFoundError("Candidate profile for the approved resume was not found.")

        result = await playwright_form_runner.submit_approved_form(
            user_id=user_id,
            application_id=application.id,
            application_url=application.application_url,
            profile_data={
                "full_name": profile.full_name,
                "email": profile.email,
                "phone": profile.phone,
                "location": profile.location,
            },
            application_facts=_get_safe_application_facts(profile),
            prepared_answers=list(application.prepared_answers or []),
            cover_letter_text=application.cover_letter_text,
            resume_file_path=resume.file_path,
        )

        application.automation_mode = result.automation_mode
        application.submission_error = result.error or result.gate_reason
        if result.submission_outcome == "SUBMITTED":
            application.status = "SUBMITTED"
            application.submitted_at = datetime.now(timezone.utc)
            application.applied_at = application.submitted_at
            application.external_confirmation_id = result.external_confirmation_id
            application.submission_error = None
            self._append_history(
                application,
                "submitted",
                external_confirmation_id=result.external_confirmation_id,
            )
        else:
            # Never claim submission when the browser did not produce confirmation.
            if result.submission_outcome == "MANUAL_ASSISTED":
                application.status = "MANUAL_ASSISTED"
            elif result.submission_outcome == "FAILED":
                application.status = "SUBMISSION_FAILED"
            else:
                application.status = "SUBMIT_UNCONFIRMED"
            self._append_history(
                application,
                "submission_not_confirmed",
                outcome=result.submission_outcome,
                gate_detected=result.gate_detected,
            )
        self._commit(db)
        db.refresh(application)
        return self._serialize(db, application, job)

    def manual_confirm(
        self,
        db: Session,
        user_id: str,
        application_id: str,
        request: ManualSubmitConfirmRequest,
    ) -> ApplicationDraftResponse:
        if not request.confirmed_submitted:
            raise ApplicationWorkflowError("confirmed_submitted must be true to record manual submission.")
        application, job = self._load_owned(db, user_id, application_id)
        self._assert_approved_and_current(db, user_id, application)
        application.status = "SUBMITTED"
        application.submitted_at = datetime.now(timezone.utc)
        application.applied_at = application.submitted_at
        application.external_confirmation_id = request.external_confirmation_id
        application.automation_mode = "MANUAL_ASSISTED"
        application.submission_error = None
        if request.notes is not None:
            application.notes = request.notes
        self._append_history(
            application,
            "manual_submission_confirmed",
            external_confirmation_id=request.external_confirmation_id,
        )
        self._commit(db)
        db.refresh(application)
        return self._serialize(db, application, job)


application_workflow_service = ApplicationWorkflowService()
