"""
Application Preparation Service (Phase 5).

Generates, validates, and persists tailored cover letters and screening Q&A drafts
grounded strictly in verified Resume, CandidateProfile, and user-entered
application_facts. Never fabricates missing facts and never auto-submits.
"""
from datetime import datetime, timezone
import ipaddress
import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

from sqlalchemy import inspect as sa_inspect
from sqlalchemy.orm import Session, defer, load_only

from app.core.config import settings
from app.models.application import Application
from app.models.candidate_profile import CandidateProfile
from app.models.job import Job
from app.models.job_match import JobMatch
from app.models.resume import Resume
from app.schemas.application import (
    ApplicationDraftResponse,
    ApplicationDraftUpdateRequest,
    ApplicationPreparationLLMOutput,
    ApplicationPrepareRequest,
    PreparedQuestionAnswer,
)
from app.services.ai_service import ai_service
from app.services.browser_automation.playwright_runner import playwright_form_runner
from app.services.cover_letter_service import cover_letter_service

logger = logging.getLogger("ai_job_hunt_backend.application_prep")

_PHASE5_APPLICATION_COLUMNS = {
    "resume_id",
    "job_match_id",
    "application_url",
    "work_mode_snapshot",
    "cover_letter_text",
    "prepared_answers",
    "missing_fields",
    "status_history",
    "created_at",
}

_PHASE6_APPLICATION_COLUMNS = {
    "form_schema",
    "filled_payload",
    "screenshot_path",
    "automation_mode",
}

_PHASE7_APPLICATION_COLUMNS = {
    "approval_status",
    "approved_at",
    "approval_hash",
    "submitted_at",
    "external_confirmation_id",
    "submission_error",
}

_LEGACY_APPLICATION_COLUMNS = (
    Application.id,
    Application.user_id,
    Application.job_id,
    Application.status,
    Application.notes,
    Application.applied_at,
    Application.updated_at,
)

_LOCKED_APPLICATION_STATUSES = {
    "APPROVED",
    "SUBMITTED",
    "INTERVIEWING",
    "OFFERED",
    "REJECTED",
}

DEFAULT_SCREENING_QUESTIONS: List[Tuple[str, str]] = [
    ("notice_period", "What is your notice period or earliest available start date?"),
    ("expected_ctc", "What is your current and expected compensation (CTC)?"),
    (
        "work_authorization",
        "Are you legally authorized to work in the job's country or region without sponsorship?",
    ),
    (
        "relocation_work_mode",
        "Are you comfortable with this role's location and work mode, or willing to relocate if required?",
    ),
    (
        "relevant_experience",
        "Briefly summarize your relevant experience and key skills for this role.",
    ),
    ("linkedin_portfolio", "Please share your LinkedIn, GitHub, or portfolio URL."),
]

_QA_SYSTEM_PROMPT = """
You are a strict, truthful job application preparation assistant.
Your task is to draft concise, accurate answers to job application screening questions
using ONLY the verified facts provided in the prompt.

CRITICAL RULES:
1. NEVER invent, estimate, or guess any candidate fact (such as notice period, current/expected salary or CTC,
   work authorization/visa status, relocation willingness, LinkedIn/GitHub/portfolio URLs, years of experience,
   companies, degrees, or skills).
2. If a required fact is NOT explicitly present in the verified Resume, CandidateProfile, or application_facts,
   you MUST set:
   - requires_user_input = true
   - confidence = "MISSING"
   - missing_fields = [<missing_field_key>]
   - answer = "[NEEDS USER INPUT] <brief note stating what information the candidate must enter>"
   - source_evidence = "Not found in verified candidate profile or application_facts."
3. For every answered question where verified facts exist, provide a specific source_evidence string
   (e.g., "CandidateProfile.application_facts.notice_period_days" or "CandidateProfile.skills & Resume experience").
4. Output valid JSON matching the requested schema.
"""


class SchemaMigrationRequiredError(RuntimeError):
    """Raised when persistent database tables lack Phase 5 preparation columns."""


class ResourceNotFoundError(LookupError):
    """Raised when a requested job, resume, profile, or application is not found."""


class ApplicationLockedError(ValueError):
    """Raised when attempting to modify an already approved or submitted application."""


def applications_has_phase5_columns(db: Session) -> bool:
    """Safely check if the applications table has Phase 5 preparation columns."""
    bind = db.get_bind()
    if bind is None:
        return False
    inspector = sa_inspect(bind)
    if "applications" not in inspector.get_table_names():
        return False
    existing = {col["name"] for col in inspector.get_columns("applications")}
    return _PHASE5_APPLICATION_COLUMNS.issubset(existing)


def applications_has_phase6_columns(db: Session) -> bool:
    """Safely check if the applications table has Phase 6 browser-assistance columns."""
    bind = db.get_bind()
    if bind is None:
        return False
    inspector = sa_inspect(bind)
    if "applications" not in inspector.get_table_names():
        return False
    existing = {col["name"] for col in inspector.get_columns("applications")}
    return _PHASE6_APPLICATION_COLUMNS.issubset(existing)


def applications_has_phase7_columns(db: Session) -> bool:
    """Safely check if the applications table has Phase 7 approval columns."""
    bind = db.get_bind()
    if bind is None:
        return False
    inspector = sa_inspect(bind)
    if "applications" not in inspector.get_table_names():
        return False
    existing = {col["name"] for col in inspector.get_columns("applications")}
    return _PHASE7_APPLICATION_COLUMNS.issubset(existing)


def _apply_application_column_guards(
    query: Any,
    phase5_enabled: bool,
    phase6_enabled: bool,
    phase7_enabled: bool = False,
) -> Any:
    """Defer or omit unmigrated Application columns so queries never crash on older schemas."""
    if not phase5_enabled:
        return query.options(load_only(*_LEGACY_APPLICATION_COLUMNS))
    if not phase6_enabled:
        query = query.options(
            defer(Application.form_schema),
            defer(Application.filled_payload),
            defer(Application.screenshot_path),
            defer(Application.automation_mode),
        )
    if not phase7_enabled:
        query = query.options(
            defer(Application.approval_status),
            defer(Application.approved_at),
            defer(Application.approval_hash),
            defer(Application.submitted_at),
            defer(Application.external_confirmation_id),
            defer(Application.submission_error),
        )
    return query


def profile_has_application_facts_column(db: Session) -> bool:
    """Safely check if candidate_profiles.application_facts exists."""
    bind = db.get_bind()
    if bind is None:
        return False
    inspector = sa_inspect(bind)
    if "candidate_profiles" not in inspector.get_table_names():
        return False
    existing = {col["name"] for col in inspector.get_columns("candidate_profiles")}
    return "application_facts" in existing


def sanitize_public_application_url(raw_url: Optional[str]) -> Optional[str]:
    """Return a validated public HTTP(S) URL or None; never fabricate placeholder URLs."""
    candidate = (raw_url or "").strip()
    if not candidate:
        return None
    parsed = urlparse(candidate)
    if parsed.scheme not in {"http", "https"}:
        return None
    hostname = (parsed.hostname or "").lower()
    if not hostname or hostname in {"localhost", "localhost.localdomain", "example.com"}:
        return None
    try:
        ip_obj = ipaddress.ip_address(hostname)
        if not ip_obj.is_global:
            return None
    except ValueError:
        pass
    return candidate


def _infer_question_key(question: str) -> Optional[str]:
    """Map a screening question string to a canonical fact key when recognizable."""
    text = question.lower()
    if re.search(r"\b(notice period|earliest.*start|join|availability)\b", text):
        return "notice_period"
    if re.search(r"\b(ctc|salary|compensation|pay|package)\b", text):
        return "expected_ctc"
    if re.search(r"\b(work authorization|visa|sponsor|authorized to work|citizenship)\b", text):
        return "work_authorization"
    if re.search(r"\b(relocat|work mode|hybrid|onsite|on-site|commute)\b", text):
        return "relocation_work_mode"
    if re.search(r"\b(linkedin|github|portfolio|website)\b", text):
        return "linkedin_portfolio"
    if re.search(r"\b(relevant experience|experience|skills|background|fit for this role)\b", text):
        return "relevant_experience"
    return None


def _get_safe_application_facts(profile: CandidateProfile) -> Dict[str, Any]:
    """Read application_facts without triggering lazy-loads on deferred unmigrated columns."""
    try:
        if "application_facts" in sa_inspect(profile).unloaded:
            return {}
    except Exception:
        pass
    facts = getattr(profile, "application_facts", None)
    return dict(facts) if isinstance(facts, dict) else {}


def _deterministic_answer_for_key(
    question_key: Optional[str],
    question: str,
    profile: CandidateProfile,
    facts: Dict[str, Any],
    job: Job,
) -> PreparedQuestionAnswer:
    """Build a strictly verified deterministic answer or [NEEDS USER INPUT] marker."""
    if question_key == "notice_period":
        notice_days = facts.get("notice_period_days")
        if notice_days is not None:
            return PreparedQuestionAnswer(
                question_key="notice_period",
                question=question,
                answer=f"{notice_days} days" if int(notice_days) > 0 else "Immediate / 0 days",
                source_evidence="CandidateProfile.application_facts.notice_period_days",
                confidence="HIGH",
                requires_user_input=False,
                missing_fields=[],
            )
        return PreparedQuestionAnswer(
            question_key="notice_period",
            question=question,
            answer="[NEEDS USER INPUT] Please provide your notice period (in days) in application facts.",
            source_evidence="Not found in Resume, CandidateProfile, or application_facts.",
            confidence="MISSING",
            requires_user_input=True,
            missing_fields=["notice_period_days"],
        )

    if question_key == "expected_ctc":
        expected = facts.get("expected_ctc")
        current = facts.get("current_ctc")
        if expected:
            answer_text = (
                f"Current CTC: {current}; Expected CTC: {expected}"
                if current
                else f"Expected CTC: {expected}"
            )
            evidence = (
                "CandidateProfile.application_facts (current_ctc, expected_ctc)"
                if current
                else "CandidateProfile.application_facts.expected_ctc"
            )
            return PreparedQuestionAnswer(
                question_key="expected_ctc",
                question=question,
                answer=answer_text,
                source_evidence=evidence,
                confidence="HIGH",
                requires_user_input=False,
                missing_fields=[],
            )
        return PreparedQuestionAnswer(
            question_key="expected_ctc",
            question=question,
            answer="[NEEDS USER INPUT] Please provide your expected compensation (CTC) in application facts.",
            source_evidence="Not found in Resume, CandidateProfile, or application_facts.",
            confidence="MISSING",
            requires_user_input=True,
            missing_fields=["expected_ctc"],
        )

    if question_key == "work_authorization":
        work_auth = facts.get("work_authorization")
        if work_auth:
            return PreparedQuestionAnswer(
                question_key="work_authorization",
                question=question,
                answer=str(work_auth),
                source_evidence="CandidateProfile.application_facts.work_authorization",
                confidence="HIGH",
                requires_user_input=False,
                missing_fields=[],
            )
        return PreparedQuestionAnswer(
            question_key="work_authorization",
            question=question,
            answer="[NEEDS USER INPUT] Please confirm your work authorization / sponsorship status.",
            source_evidence="Not found in Resume, CandidateProfile, or application_facts.",
            confidence="MISSING",
            requires_user_input=True,
            missing_fields=["work_authorization"],
        )

    if question_key == "relocation_work_mode":
        relocate = facts.get("willing_to_relocate")
        modes = facts.get("preferred_work_modes") or []
        current_city = facts.get("current_city") or profile.location
        if relocate is not None or modes:
            parts = []
            if current_city:
                parts.append(f"Current location: {current_city}.")
            if relocate is not None:
                parts.append("Willing to relocate." if relocate else "Not open to relocation.")
            if modes:
                parts.append(f"Preferred work modes: {', '.join(modes)}.")
            return PreparedQuestionAnswer(
                question_key="relocation_work_mode",
                question=question,
                answer=" ".join(parts),
                source_evidence="CandidateProfile.application_facts (willing_to_relocate / preferred_work_modes)",
                confidence="HIGH",
                requires_user_input=False,
                missing_fields=[],
            )
        return PreparedQuestionAnswer(
            question_key="relocation_work_mode",
            question=question,
            answer="[NEEDS USER INPUT] Please specify relocation willingness or preferred work modes.",
            source_evidence="Not found in Resume, CandidateProfile, or application_facts.",
            confidence="MISSING",
            requires_user_input=True,
            missing_fields=["willing_to_relocate"],
        )

    if question_key == "linkedin_portfolio":
        links = []
        evidence_keys = []
        for field_name, label in (
            ("linkedin_url", "LinkedIn"),
            ("github_url", "GitHub"),
            ("portfolio_url", "Portfolio"),
        ):
            val = facts.get(field_name)
            if val:
                links.append(f"{label}: {val}")
                evidence_keys.append(field_name)
        if links:
            return PreparedQuestionAnswer(
                question_key="linkedin_portfolio",
                question=question,
                answer="; ".join(links),
                source_evidence=f"CandidateProfile.application_facts ({', '.join(evidence_keys)})",
                confidence="HIGH",
                requires_user_input=False,
                missing_fields=[],
            )
        return PreparedQuestionAnswer(
            question_key="linkedin_portfolio",
            question=question,
            answer="[NEEDS USER INPUT] Please add your LinkedIn, GitHub, or portfolio URL.",
            source_evidence="Not found in Resume, CandidateProfile, or application_facts.",
            confidence="MISSING",
            requires_user_input=True,
            missing_fields=["linkedin_url"],
        )

    if question_key == "relevant_experience":
        skills = [str(s) for s in (profile.skills or [])[:8] if s]
        years = profile.total_experience_years
        if skills or years is not None or profile.summary:
            parts = []
            if years is not None:
                parts.append(f"{years} years of experience")
            if skills:
                parts.append(f"core skills in {', '.join(skills)}")
            summary_tail = f" ({profile.summary[:180]})" if profile.summary else ""
            answer_text = (
                f"Verified background for {job.title}: " + ", ".join(parts) + summary_tail
                if parts
                else str(profile.summary)
            )
            return PreparedQuestionAnswer(
                question_key="relevant_experience",
                question=question,
                answer=answer_text,
                source_evidence="CandidateProfile (skills, total_experience_years, summary)",
                confidence="MEDIUM",
                requires_user_input=False,
                missing_fields=[],
            )

    return PreparedQuestionAnswer(
        question_key=question_key,
        question=question,
        answer="[NEEDS USER INPUT] Verified answer not available in resume or profile facts.",
        source_evidence="Not found in Resume, CandidateProfile, or application_facts.",
        confidence="MISSING",
        requires_user_input=True,
        missing_fields=[question_key or "custom_question_answer"],
    )


def _compute_missing_fields(answers: List[PreparedQuestionAnswer]) -> List[str]:
    """Aggregate unique missing field keys from all prepared answers."""
    seen = set()
    missing: List[str] = []
    for item in answers:
        if item.requires_user_input:
            keys = item.missing_fields or [item.question_key or "custom_question_answer"]
            for key in keys:
                if key not in seen:
                    seen.add(key)
                    missing.append(key)
    return missing


def _compute_draft_status(
    cover_letter_text: Optional[str],
    answers: List[PreparedQuestionAnswer],
    missing_fields: List[str],
) -> str:
    """Determine Phase 5 draft readiness status."""
    if missing_fields or any(item.requires_user_input for item in answers):
        return "NEEDS_INPUT"
    if (cover_letter_text or "").strip() or answers:
        return "READY_FOR_REVIEW"
    return "DRAFT"


class ApplicationPrepService:
    """Service layer for truthful application draft preparation and management."""

    def _resolve_resume_and_profile(
        self,
        db: Session,
        user_id: str,
        resume_id: Optional[str],
    ) -> Tuple[Resume, CandidateProfile]:
        resume_query = db.query(Resume).filter(Resume.user_id == user_id)
        if resume_id:
            resume = resume_query.filter(Resume.id == resume_id).first()
        else:
            resume = (
                resume_query.filter(Resume.is_active.is_(True))
                .order_by(Resume.uploaded_at.desc())
                .first()
                or resume_query.order_by(Resume.uploaded_at.desc()).first()
            )
        if not resume:
            raise ResourceNotFoundError("Resume not found. Please upload a resume first.")

        has_facts_col = profile_has_application_facts_column(db)
        profile_query = db.query(CandidateProfile).filter(
            CandidateProfile.user_id == user_id,
            CandidateProfile.resume_id == resume.id,
        )
        if not has_facts_col:
            profile_query = profile_query.options(defer(CandidateProfile.application_facts))
        profile = profile_query.first()
        if not profile:
            fallback_query = db.query(CandidateProfile).filter(CandidateProfile.user_id == user_id)
            if not has_facts_col:
                fallback_query = fallback_query.options(defer(CandidateProfile.application_facts))
            profile = fallback_query.first()
        if not profile:
            raise ResourceNotFoundError(
                "Candidate profile not found. Please analyze your resume first."
            )
        return resume, profile

    def _build_question_list(
        self, custom_questions: List[str]
    ) -> List[Tuple[Optional[str], str]]:
        questions: List[Tuple[Optional[str], str]] = list(DEFAULT_SCREENING_QUESTIONS)
        seen = {q_text.lower() for _, q_text in questions}
        for raw_q in custom_questions:
            cleaned = raw_q.strip()
            if cleaned and cleaned.lower() not in seen:
                seen.add(cleaned.lower())
                questions.append((_infer_question_key(cleaned), cleaned))
        return questions

    async def _generate_screening_answers(
        self,
        resume: Resume,
        profile: CandidateProfile,
        job: Job,
        question_items: List[Tuple[Optional[str], str]],
    ) -> List[PreparedQuestionAnswer]:
        facts = _get_safe_application_facts(profile)
        deterministic_map = {
            q_text: _deterministic_answer_for_key(q_key, q_text, profile, facts, job)
            for q_key, q_text in question_items
        }

        facts_prompt_lines = [
            f"- {k}: {v}" for k, v in facts.items() if v is not None and v != [] and v != ""
        ]
        facts_block = "\n".join(facts_prompt_lines) if facts_prompt_lines else "- None provided"

        questions_block = "\n".join(
            f"{idx + 1}. [{q_key or 'custom'}] {q_text}"
            for idx, (q_key, q_text) in enumerate(question_items)
        )

        prompt = f"""
Verified Candidate Facts:
- Name: {profile.full_name or 'Not provided'}
- Location: {profile.location or 'Not provided'}
- Total Experience Years: {profile.total_experience_years if profile.total_experience_years is not None else 'Not provided'}
- Skills: {', '.join((profile.skills or [])[:15]) or 'Not provided'}
- Summary: {profile.summary or 'Not provided'}
- Resume Excerpt: {(resume.raw_text or '')[:1500]}

Verified User-Entered Application Facts:
{facts_block}

Target Job:
- Title: {job.title}
- Company: {job.company}
- Location: {job.location or 'Not specified'}
- Work Mode: {job.work_mode or 'UNKNOWN'}
- Description Excerpt: {(job.description or '')[:800]}

Screening Questions to Answer:
{questions_block}
"""

        ai_by_question: Dict[str, PreparedQuestionAnswer] = {}
        try:
            ai_output = await ai_service.generate_structured(
                prompt=prompt,
                response_schema=ApplicationPreparationLLMOutput,
                system_instruction=_QA_SYSTEM_PROMPT,
            )
            if ai_output and getattr(ai_output, "answers", None):
                for ans in ai_output.answers:
                    ai_by_question[ans.question.strip().lower()] = ans
        except Exception as exc:
            logger.warning(
                "AI screening Q&A generation failed for job '%s'; using deterministic fallback (%s).",
                job.id,
                type(exc).__name__,
            )

        final_answers: List[PreparedQuestionAnswer] = []
        for q_key, q_text in question_items:
            det = deterministic_map[q_text]
            # Anti-hallucination enforcement: if deterministic verification proves
            # a required fact is missing, NEVER accept a guessed AI answer.
            if q_key in {
                "notice_period",
                "expected_ctc",
                "work_authorization",
                "relocation_work_mode",
                "linkedin_portfolio",
            } and det.requires_user_input:
                final_answers.append(det)
                continue

            ai_candidate = ai_by_question.get(q_text.strip().lower())
            if ai_candidate is None:
                final_answers.append(det)
                continue

            # Ensure AI answer carries valid evidence and respects [NEEDS USER INPUT] markers
            answer_text = ai_candidate.answer
            evidence = ai_candidate.source_evidence
            requires_input = ai_candidate.requires_user_input
            confidence = ai_candidate.confidence
            missing = list(ai_candidate.missing_fields)

            if "[needs user input]" in answer_text.lower() or confidence == "MISSING":
                requires_input = True
                confidence = "MISSING"
                if not missing:
                    missing = [q_key or "custom_question_answer"]
            elif not evidence:
                # Never allow an un-evidenced answer through
                final_answers.append(det)
                continue

            final_answers.append(
                PreparedQuestionAnswer(
                    question_key=q_key or ai_candidate.question_key,
                    question=q_text,
                    answer=answer_text,
                    source_evidence=evidence,
                    confidence=confidence,
                    requires_user_input=requires_input,
                    missing_fields=missing,
                )
            )

        return final_answers

    def _serialize_application(
        self,
        application: Application,
        job: Optional[Job],
        phase5_enabled: bool,
        phase6_enabled: bool = False,
        phase7_enabled: bool = False,
    ) -> ApplicationDraftResponse:
        if not phase5_enabled:
            return ApplicationDraftResponse(
                id=application.id,
                user_id=application.user_id,
                job_id=application.job_id,
                status=application.status or "DRAFT",
                notes=application.notes,
                job_title=job.title if job else None,
                company=job.company if job else None,
                location=job.location if job else None,
                location_priority=job.location_priority if job else None,
                location_eligibility=job.location_eligibility if job else None,
                applied_at=application.applied_at,
                updated_at=application.updated_at,
            )

        raw_answers = application.prepared_answers or []
        parsed_answers = [
            item if isinstance(item, PreparedQuestionAnswer) else PreparedQuestionAnswer(**item)
            for item in raw_answers
        ]
        return ApplicationDraftResponse(
            id=application.id,
            user_id=application.user_id,
            job_id=application.job_id,
            resume_id=application.resume_id,
            job_match_id=application.job_match_id,
            status=application.status or "DRAFT",
            application_url=application.application_url,
            work_mode_snapshot=application.work_mode_snapshot,
            cover_letter_text=application.cover_letter_text,
            prepared_answers=parsed_answers,
            missing_fields=list(application.missing_fields or []),
            form_schema=list(application.form_schema or []) if phase6_enabled else [],
            filled_payload=dict(application.filled_payload or {}) if phase6_enabled else {},
            screenshot_path=application.screenshot_path if phase6_enabled else None,
            automation_mode=application.automation_mode if phase6_enabled else None,
            approval_status=application.approval_status if phase7_enabled else None,
            approved_at=application.approved_at if phase7_enabled else None,
            approval_hash=application.approval_hash if phase7_enabled else None,
            submitted_at=application.submitted_at if phase7_enabled else None,
            external_confirmation_id=application.external_confirmation_id if phase7_enabled else None,
            submission_error=application.submission_error if phase7_enabled else None,
            status_history=list(application.status_history or []),
            notes=application.notes,
            job_title=job.title if job else None,
            company=job.company if job else None,
            location=job.location if job else None,
            location_priority=job.location_priority if job else None,
            location_eligibility=job.location_eligibility if job else None,
            created_at=application.created_at,
            applied_at=application.applied_at,
            updated_at=application.updated_at,
        )

    async def prepare_application_draft(
        self,
        db: Session,
        user_id: str,
        job_id: str,
        request: ApplicationPrepareRequest,
    ) -> ApplicationDraftResponse:
        if not applications_has_phase5_columns(db):
            raise SchemaMigrationRequiredError(
                "Application preparation requires the Phase 5 database schema migration."
            )

        job = db.query(Job).filter(Job.id == job_id).first()
        if not job:
            raise ResourceNotFoundError("Job not found.")

        phase7_enabled = applications_has_phase7_columns(db)
        existing_query = db.query(Application)
        existing_query = _apply_application_column_guards(
            existing_query,
            phase5_enabled=True,
            phase6_enabled=applications_has_phase6_columns(db),
            phase7_enabled=phase7_enabled,
        )
        existing = (
            existing_query
            .filter(Application.user_id == user_id, Application.job_id == job_id)
            .order_by(Application.created_at.desc())
            .first()
        )
        if existing and (existing.status or "").upper() in _LOCKED_APPLICATION_STATUSES:
            raise ApplicationLockedError(
                f"Application is already in locked state '{existing.status}' and cannot be overwritten."
            )

        if existing and not request.regenerate:
            return self._serialize_application(
                existing, job, phase5_enabled=True, phase7_enabled=phase7_enabled
            )

        resume, profile = self._resolve_resume_and_profile(db, user_id, request.resume_id)
        match = (
            db.query(JobMatch)
            .filter(JobMatch.resume_id == resume.id, JobMatch.job_id == job.id)
            .first()
        )

        cover_letter_text = existing.cover_letter_text if existing else None
        if request.include_cover_letter:
            generated_letter = await cover_letter_service.generate(
                resume=resume,
                profile=profile,
                job=job,
                match=match,
                db=db,
            )
            if generated_letter:
                cover_letter_text = generated_letter

        question_items = self._build_question_list(request.questions)
        answers = await self._generate_screening_answers(resume, profile, job, question_items)
        missing_fields = _compute_missing_fields(answers)
        new_status = _compute_draft_status(cover_letter_text, answers, missing_fields)
        now_iso = datetime.now(timezone.utc).isoformat()

        if existing:
            history = list(existing.status_history or [])
            history.append(
                {
                    "status": new_status,
                    "action": "regenerated_draft",
                    "timestamp": now_iso,
                }
            )
            existing.resume_id = resume.id
            existing.job_match_id = match.id if match else existing.job_match_id
            existing.application_url = sanitize_public_application_url(job.url)
            existing.work_mode_snapshot = job.work_mode
            existing.cover_letter_text = cover_letter_text
            existing.prepared_answers = [ans.model_dump() for ans in answers]
            existing.missing_fields = missing_fields
            existing.status = new_status
            existing.status_history = history
            db.commit()
            db.refresh(existing)
            return self._serialize_application(
                existing, job, phase5_enabled=True, phase7_enabled=phase7_enabled
            )

        draft = Application(
            user_id=user_id,
            job_id=job.id,
            resume_id=resume.id,
            job_match_id=match.id if match else None,
            status=new_status,
            application_url=sanitize_public_application_url(job.url),
            work_mode_snapshot=job.work_mode,
            cover_letter_text=cover_letter_text,
            prepared_answers=[ans.model_dump() for ans in answers],
            missing_fields=missing_fields,
            status_history=[
                {
                    "status": new_status,
                    "action": "prepared_draft",
                    "timestamp": now_iso,
                }
            ],
        )
        db.add(draft)
        db.commit()
        db.refresh(draft)
        return self._serialize_application(
            draft, job, phase5_enabled=True, phase7_enabled=phase7_enabled
        )

    def save_cover_letter_draft(
        self,
        db: Session,
        user_id: str,
        job: Job,
        resume: Resume,
        cover_letter_text: str,
        match: Optional[JobMatch] = None,
    ) -> ApplicationDraftResponse:
        """Persist or update a draft's cover letter without altering screening answers."""
        if not applications_has_phase5_columns(db):
            raise SchemaMigrationRequiredError(
                "Saving cover letter drafts requires the Phase 5 database schema migration."
            )

        phase7_enabled = applications_has_phase7_columns(db)
        existing_query = db.query(Application)
        existing_query = _apply_application_column_guards(
            existing_query,
            phase5_enabled=True,
            phase6_enabled=applications_has_phase6_columns(db),
            phase7_enabled=phase7_enabled,
        )
        existing = (
            existing_query
            .filter(Application.user_id == user_id, Application.job_id == job.id)
            .order_by(Application.created_at.desc())
            .first()
        )
        now_iso = datetime.now(timezone.utc).isoformat()
        if existing:
            if (existing.status or "").upper() in _LOCKED_APPLICATION_STATUSES:
                raise ApplicationLockedError(
                    f"Application is already '{existing.status}' and cannot be modified."
                )
            answers = [
                PreparedQuestionAnswer(**item) for item in (existing.prepared_answers or [])
            ]
            missing = _compute_missing_fields(answers)
            new_status = _compute_draft_status(cover_letter_text, answers, missing)
            history = list(existing.status_history or [])
            history.append(
                {
                    "status": new_status,
                    "action": "saved_cover_letter",
                    "timestamp": now_iso,
                }
            )
            existing.resume_id = resume.id
            existing.job_match_id = match.id if match else existing.job_match_id
            existing.cover_letter_text = cover_letter_text
            existing.missing_fields = missing
            existing.status = new_status
            existing.status_history = history
            db.commit()
            db.refresh(existing)
            return self._serialize_application(
                existing, job, phase5_enabled=True, phase7_enabled=phase7_enabled
            )

        draft = Application(
            user_id=user_id,
            job_id=job.id,
            resume_id=resume.id,
            job_match_id=match.id if match else None,
            status="READY_FOR_REVIEW",
            application_url=sanitize_public_application_url(job.url),
            work_mode_snapshot=job.work_mode,
            cover_letter_text=cover_letter_text,
            prepared_answers=[],
            missing_fields=[],
            status_history=[
                {
                    "status": "READY_FOR_REVIEW",
                    "action": "saved_cover_letter",
                    "timestamp": now_iso,
                }
            ],
        )
        db.add(draft)
        db.commit()
        db.refresh(draft)
        return self._serialize_application(
            draft, job, phase5_enabled=True, phase7_enabled=phase7_enabled
        )

    def list_applications(
        self,
        db: Session,
        user_id: str,
        status_filter: Optional[str] = None,
    ) -> List[ApplicationDraftResponse]:
        phase5_enabled = applications_has_phase5_columns(db)
        phase6_enabled = applications_has_phase6_columns(db) if phase5_enabled else False
        phase7_enabled = applications_has_phase7_columns(db) if phase5_enabled else False
        query = db.query(Application, Job).outerjoin(Job, Job.id == Application.job_id).filter(
            Application.user_id == user_id
        )
        query = _apply_application_column_guards(
            query, phase5_enabled, phase6_enabled, phase7_enabled
        )
        if status_filter:
            query = query.filter(Application.status == status_filter.strip())

        order_col = Application.created_at.desc() if phase5_enabled else Application.applied_at.desc()
        rows = query.order_by(order_col).all()
        return [
            self._serialize_application(
                app_row,
                job_row,
                phase5_enabled=phase5_enabled,
                phase6_enabled=phase6_enabled,
                phase7_enabled=phase7_enabled,
            )
            for app_row, job_row in rows
        ]

    def get_application(
        self,
        db: Session,
        user_id: str,
        application_id: str,
    ) -> ApplicationDraftResponse:
        phase5_enabled = applications_has_phase5_columns(db)
        phase6_enabled = applications_has_phase6_columns(db) if phase5_enabled else False
        phase7_enabled = applications_has_phase7_columns(db) if phase5_enabled else False
        query = (
            db.query(Application, Job)
            .outerjoin(Job, Job.id == Application.job_id)
            .filter(Application.id == application_id, Application.user_id == user_id)
        )
        query = _apply_application_column_guards(
            query, phase5_enabled, phase6_enabled, phase7_enabled
        )
        row = query.first()
        if not row:
            raise ResourceNotFoundError("Application draft not found.")
        app_row, job_row = row
        return self._serialize_application(
            app_row,
            job_row,
            phase5_enabled=phase5_enabled,
            phase6_enabled=phase6_enabled,
            phase7_enabled=phase7_enabled,
        )

    def update_application_draft(
        self,
        db: Session,
        user_id: str,
        application_id: str,
        request: ApplicationDraftUpdateRequest,
    ) -> ApplicationDraftResponse:
        if not applications_has_phase5_columns(db):
            raise SchemaMigrationRequiredError(
                "Updating application drafts requires the Phase 5 database schema migration."
            )

        phase6_enabled = applications_has_phase6_columns(db)
        phase7_enabled = applications_has_phase7_columns(db)
        row_query = (
            db.query(Application, Job)
            .outerjoin(Job, Job.id == Application.job_id)
            .filter(Application.id == application_id, Application.user_id == user_id)
        )
        row = _apply_application_column_guards(
            row_query, phase5_enabled=True, phase6_enabled=phase6_enabled,
            phase7_enabled=phase7_enabled,
        ).first()
        if not row:
            raise ResourceNotFoundError("Application draft not found.")

        application, job = row
        if (application.status or "").upper() in _LOCKED_APPLICATION_STATUSES:
            raise ApplicationLockedError(
                f"Application is already '{application.status}' and cannot be edited."
            )

        if request.cover_letter_text is not None:
            application.cover_letter_text = request.cover_letter_text.strip()

        if request.prepared_answers is not None:
            normalized_answers: List[PreparedQuestionAnswer] = []
            for item in request.prepared_answers:
                # Treat a non-empty, non-placeholder answer as user-supplied unless
                # the request explicitly keeps requires_user_input enabled.
                ans_text = item.answer.strip()
                still_missing = (
                    not ans_text
                    or "[needs user input]" in ans_text.lower()
                    or item.requires_user_input
                )
                normalized_answers.append(
                    PreparedQuestionAnswer(
                        question_key=item.question_key,
                        question=item.question,
                        answer=ans_text,
                        source_evidence=item.source_evidence or "Candidate edited draft",
                        confidence=(
                            "MISSING" if still_missing
                            else "HIGH" if item.confidence == "MISSING"
                            else item.confidence
                        ),
                        requires_user_input=still_missing,
                        missing_fields=item.missing_fields if still_missing else [],
                    )
                )
            application.prepared_answers = [ans.model_dump() for ans in normalized_answers]
        else:
            normalized_answers = [
                PreparedQuestionAnswer(**item) for item in (application.prepared_answers or [])
            ]

        if request.notes is not None:
            application.notes = request.notes

        missing = _compute_missing_fields(normalized_answers)
        new_status = _compute_draft_status(application.cover_letter_text, normalized_answers, missing)
        history = list(application.status_history or [])
        history.append(
            {
                "status": new_status,
                "action": "edited_draft",
                "timestamp": datetime.now(timezone.utc).isoformat(),
            }
        )
        application.missing_fields = missing
        application.status = new_status
        application.status_history = history

        db.commit()
        db.refresh(application)
        return self._serialize_application(
            application,
            job,
            phase5_enabled=True,
            phase6_enabled=phase6_enabled,
            phase7_enabled=phase7_enabled,
        )

    async def prefill_application_draft(
        self,
        db: Session,
        user_id: str,
        application_id: str,
        *,
        html_content: Optional[str] = None,
        approved_uploads_dir: Optional[Path] = None,
        screenshot_dir: Optional[Path] = None,
    ) -> ApplicationDraftResponse:
        """
        Run prepare-only Playwright form prefill for an owned application draft.
        Never clicks Submit/Apply and falls back to MANUAL_ASSISTED on security gates.
        """
        if not applications_has_phase5_columns(db) or not applications_has_phase6_columns(db):
            raise SchemaMigrationRequiredError(
                "Browser form prefill requires Phase 5 & Phase 6 database schema columns."
            )

        phase7_enabled = applications_has_phase7_columns(db)
        row_query = (
            db.query(Application, Job)
            .outerjoin(Job, Job.id == Application.job_id)
            .filter(Application.id == application_id, Application.user_id == user_id)
        )
        row = _apply_application_column_guards(
            row_query, phase5_enabled=True, phase6_enabled=True,
            phase7_enabled=phase7_enabled,
        ).first()
        if not row:
            raise ResourceNotFoundError("Application draft not found.")

        application, job = row
        if (application.status or "").upper() in _LOCKED_APPLICATION_STATUSES:
            raise ApplicationLockedError(
                f"Application is already '{application.status}' and cannot be prefilled."
            )

        resume, profile = self._resolve_resume_and_profile(db, user_id, application.resume_id)
        facts = _get_safe_application_facts(profile)
        profile_data = {
            "full_name": profile.full_name,
            "email": profile.email,
            "phone": profile.phone,
            "location": profile.location,
        }

        target_url = application.application_url or sanitize_public_application_url(
            job.url if job else None
        )
        result = await playwright_form_runner.prefill_application_form(
            user_id=user_id,
            application_id=application.id,
            application_url=target_url,
            profile_data=profile_data,
            application_facts=facts,
            prepared_answers=list(application.prepared_answers or []),
            cover_letter_text=application.cover_letter_text,
            resume_file_path=resume.file_path,
            approved_uploads_dir=approved_uploads_dir,
            screenshot_dir=screenshot_dir,
            html_content=html_content,
        )

        application.form_schema = result.form_schema
        application.filled_payload = result.filled_payload
        application.screenshot_path = result.screenshot_path
        application.automation_mode = result.automation_mode

        history = list(application.status_history or [])
        history.append(
            {
                "status": application.status,
                "action": "playwright_prefill",
                "automation_mode": result.automation_mode,
                "gate_detected": result.gate_detected,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            }
        )
        application.status_history = history
        db.commit()
        db.refresh(application)

        return self._serialize_application(
            application,
            job,
            phase5_enabled=True,
            phase6_enabled=True,
            phase7_enabled=phase7_enabled,
        )

    def get_owned_screenshot_path(
        self,
        db: Session,
        user_id: str,
        application_id: str,
        screenshot_dir: Optional[Path] = None,
    ) -> Path:
        """Return validated screenshot Path only when owned by user_id and inside SCREENSHOT_DIR."""
        if not applications_has_phase6_columns(db):
            raise SchemaMigrationRequiredError(
                "Screenshot retrieval requires Phase 6 database schema columns."
            )

        phase7_enabled = applications_has_phase7_columns(db)
        application_query = _apply_application_column_guards(
            db.query(Application), phase5_enabled=True,
            phase6_enabled=True, phase7_enabled=phase7_enabled,
        )
        application = (
            application_query
            .filter(Application.id == application_id, Application.user_id == user_id)
            .first()
        )
        if not application or not application.screenshot_path:
            raise ResourceNotFoundError("Screenshot not found.")

        base_dir = (
            Path(screenshot_dir)
            if screenshot_dir is not None
            else Path(settings.SCREENSHOT_DIR)
        ).resolve()
        user_dir = (base_dir / user_id).resolve()
        candidate = Path(application.screenshot_path).resolve()
        if not candidate.is_relative_to(user_dir) or not candidate.is_file():
            raise ResourceNotFoundError("Screenshot file not found.")
        return candidate


application_prep_service = ApplicationPrepService()
