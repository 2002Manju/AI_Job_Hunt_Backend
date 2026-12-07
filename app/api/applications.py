from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import get_current_user
from app.models.user import User
from app.models.application import Application
from app.schemas.application import (
    ApplicationDraftListResponse,
    ApplicationDraftResponse,
    ApplicationDraftUpdateRequest,
    ApplicationApproveRequest,
    ApplicationRejectRequest,
    ApplicationSubmitRequest,
    ApplicationPrepareRequest,
    ManualSubmitConfirmRequest,
)
from app.services.application_prep_service import (
    ApplicationLockedError,
    ResourceNotFoundError,
    SchemaMigrationRequiredError,
    application_prep_service,
)
from app.services.application_workflow_service import (
    ApplicationWorkflowError,
    application_workflow_service,
)

router = APIRouter(prefix="/applications", tags=["applications"])


async def _notify_application_event(db, application, event_type: str, category: str, message: str) -> None:
    try:
        from app.services.notification_events import emit_notification

        history = application.status_history or []
        transition_id = history[-1].get("timestamp", len(history)) if history else len(history)
        await emit_notification(
            db, application.user_id, event_type,
            f"application:{application.id}:{event_type}:{transition_id}",
            message, job_id=application.job_id, category=category,
        )
    except Exception:
        # Notification delivery cannot undo an already committed application transition.
        import logging
        logging.getLogger(__name__).exception("Unable to dispatch application lifecycle notification")


@router.post("/prepare/{job_id}", response_model=ApplicationDraftResponse)
async def prepare_application_draft(
    job_id: str,
    body: Optional[ApplicationPrepareRequest] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Generate or retrieve a fact-grounded application draft (cover letter + screening Q&A)."""
    request_payload = body or ApplicationPrepareRequest()
    try:
        response = await application_prep_service.prepare_application_draft(
            db=db,
            user_id=current_user.id,
            job_id=job_id,
            request=request_payload,
        )
        application = db.query(Application).filter_by(id=response.id, user_id=current_user.id).first()
        if application:
            status_name = (application.status or "").upper()
            event = "application_needs_input" if status_name == "NEEDS_INPUT" else "application_draft_prepared"
            await _notify_application_event(
                db, application, event, "applications",
                "Application draft needs your input." if event == "application_needs_input" else "An application draft is ready for your review.",
            )
        return response
    except ResourceNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    except (SchemaMigrationRequiredError, ApplicationLockedError) as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))




@router.get("", response_model=ApplicationDraftListResponse)
def list_application_drafts(
    status_filter: Optional[str] = Query(default=None, alias="status"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """List prepared application drafts and applications owned by the authenticated user."""
    items = application_prep_service.list_applications(
        db=db,
        user_id=current_user.id,
        status_filter=status_filter,
    )
    return ApplicationDraftListResponse(total=len(items), items=items)


@router.get("/{application_id}", response_model=ApplicationDraftResponse)
def get_application_draft(
    application_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Retrieve a single application draft owned by the authenticated user."""
    try:
        return application_prep_service.get_application(
            db=db,
            user_id=current_user.id,
            application_id=application_id,
        )
    except ResourceNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))


@router.put("/{application_id}", response_model=ApplicationDraftResponse)
def update_application_draft(
    application_id: str,
    body: ApplicationDraftUpdateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Update cover letter, screening answers, or notes for an editable application draft."""
    try:
        return application_prep_service.update_application_draft(
            db=db,
            user_id=current_user.id,
            application_id=application_id,
            request=body,
        )
    except ResourceNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    except (SchemaMigrationRequiredError, ApplicationLockedError) as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))


@router.post("/{application_id}/approve", response_model=ApplicationDraftResponse)
async def approve_application(
    application_id: str,
    body: ApplicationApproveRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Approve the exact persisted application payload for later submission."""
    try:
        response = application_workflow_service.approve(
            db=db,
            user_id=current_user.id,
            application_id=application_id,
            request=body,
        )
        application = db.query(Application).filter_by(id=application_id, user_id=current_user.id).first()
        if application:
            await _notify_application_event(db, application, "application_approved", "approvals", "Application approved. Submission still requires your separate action.")
        return response
    except ResourceNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    except (SchemaMigrationRequiredError, ApplicationWorkflowError) as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))


@router.post("/{application_id}/reject", response_model=ApplicationDraftResponse)
async def reject_application(
    application_id: str,
    body: ApplicationRejectRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Reject an application draft and clear any prior approval snapshot."""
    try:
        response = application_workflow_service.reject(
            db=db,
            user_id=current_user.id,
            application_id=application_id,
            request=body,
        )
        application = db.query(Application).filter_by(id=application_id, user_id=current_user.id).first()
        if application:
            await _notify_application_event(db, application, "application_rejected", "approvals", "Application draft was rejected.")
        return response
    except ResourceNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    except (SchemaMigrationRequiredError, ApplicationWorkflowError) as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))


@router.post("/{application_id}/submit", response_model=ApplicationDraftResponse)
async def submit_application(
    application_id: str,
    body: ApplicationSubmitRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Submit only after explicit approval and an unchanged payload hash."""
    try:
        response = await application_workflow_service.submit(
            db=db,
            user_id=current_user.id,
            application_id=application_id,
            request=body,
        )
        application = db.query(Application).filter_by(id=application_id, user_id=current_user.id).first()
        if application:
            if application.status == "SUBMITTED":
                await _notify_application_event(db, application, "submission_confirmed", "submissions", "Application submission was confirmed by the employer portal.")
            else:
                history = application.status_history or []
                outcome = history[-1].get("outcome") if history else None
                if outcome == "FAILED":
                    await _notify_application_event(db, application, "submission_failed", "submissions", "Application submission failed. Review the application and portal before retrying.")
                elif application.status == "MANUAL_ASSISTED":
                    await _notify_application_event(db, application, "browser_manual_assistance", "browser_assistance", "A browser security gate requires manual assistance. No submission was confirmed.")
                else:
                    await _notify_application_event(db, application, "submission_unconfirmed", "submissions", "Submission was not confirmed. Check the employer portal before retrying.")
        return response
    except ResourceNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    except ApplicationWorkflowError as exc:
        application = db.query(Application).filter_by(id=application_id, user_id=current_user.id).first()
        history = application.status_history or [] if application else []
        if history and history[-1].get("action") == "approval_invalidated":
            await _notify_application_event(db, application, "approval_invalidated", "approvals", "Application content changed after approval. Review and approve it again.")
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except SchemaMigrationRequiredError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))


@router.post("/{application_id}/manual-confirm", response_model=ApplicationDraftResponse)
async def manually_confirm_submission(
    application_id: str,
    body: ManualSubmitConfirmRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Record a user-confirmed manual submission after the same approval checks."""
    try:
        response = application_workflow_service.manual_confirm(
            db=db,
            user_id=current_user.id,
            application_id=application_id,
            request=body,
        )
        application = db.query(Application).filter_by(id=application_id, user_id=current_user.id).first()
        if application:
            await _notify_application_event(db, application, "manual_submission_confirmed", "submissions", "You confirmed that the application was submitted manually.")
        return response
    except ResourceNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    except (SchemaMigrationRequiredError, ApplicationWorkflowError) as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))


@router.post("/{application_id}/prefill", response_model=ApplicationDraftResponse)
async def prefill_application_form(
    application_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Inspect and prefill an application form using Playwright (prepare-only mode).
    Never clicks Submit/Apply and degrades to MANUAL_ASSISTED on security gates.
    """
    try:
        response = await application_prep_service.prefill_application_draft(
            db=db,
            user_id=current_user.id,
            application_id=application_id,
        )
        application = db.query(Application).filter_by(id=application_id, user_id=current_user.id).first()
        if application:
            assistance = application.automation_mode == "MANUAL_ASSISTED"
            event = "browser_manual_assistance" if assistance else "browser_prefill_completed"
            message = "Browser security gate or unmapped fields require manual assistance." if assistance else "Browser form preparation completed. The application has not been submitted."
            await _notify_application_event(db, application, event, "browser_assistance", message)
        return response
    except ResourceNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    except (SchemaMigrationRequiredError, ApplicationLockedError) as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))


@router.get("/{application_id}/screenshot")
def get_application_screenshot(
    application_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Serve the review screenshot strictly to the owning candidate."""
    try:
        shot_path = application_prep_service.get_owned_screenshot_path(
            db=db,
            user_id=current_user.id,
            application_id=application_id,
        )
        return FileResponse(path=str(shot_path), media_type="image/png")
    except ResourceNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    except SchemaMigrationRequiredError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
