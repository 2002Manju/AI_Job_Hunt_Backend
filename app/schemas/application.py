from datetime import datetime
from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, ConfigDict, Field, field_validator


DraftStatusLiteral = Literal["DRAFT", "NEEDS_INPUT", "READY_FOR_REVIEW"]


class ApplicationFacts(BaseModel):
    """User-verified supplemental facts used for truthful application preparation."""

    linkedin_url: Optional[str] = None
    github_url: Optional[str] = None
    portfolio_url: Optional[str] = None
    current_city: Optional[str] = None
    notice_period_days: Optional[int] = Field(default=None, ge=0, le=365)
    current_ctc: Optional[str] = None
    expected_ctc: Optional[str] = None
    work_authorization: Optional[str] = None
    willing_to_relocate: Optional[bool] = None
    preferred_work_modes: List[str] = Field(default_factory=list)
    additional_notes: Optional[str] = None

    @field_validator(
        "linkedin_url",
        "github_url",
        "portfolio_url",
        "current_city",
        "current_ctc",
        "expected_ctc",
        "work_authorization",
        "additional_notes",
        mode="before",
    )
    @classmethod
    def _strip_optional_text(cls, value: Any) -> Optional[str]:
        if value is None:
            return None
        cleaned = str(value).strip()
        return cleaned or None

    @field_validator("preferred_work_modes", mode="before")
    @classmethod
    def _normalize_work_modes(cls, value: Any) -> List[str]:
        if not value:
            return []
        if isinstance(value, str):
            value = [value]
        seen = set()
        normalized: List[str] = []
        for item in value:
            text = str(item).strip()
            if text and text.lower() not in seen:
                seen.add(text.lower())
                normalized.append(text)
        return normalized


class PreparedQuestionAnswer(BaseModel):
    """A single screening question with a fact-grounded answer and missing-input flag."""

    question_key: Optional[str] = None
    question: str
    answer: str
    source_evidence: str
    confidence: Literal["HIGH", "MEDIUM", "LOW", "MISSING"] = "HIGH"
    requires_user_input: bool = False
    missing_fields: List[str] = Field(default_factory=list)

    @field_validator("question", "answer", "source_evidence", mode="before")
    @classmethod
    def _clean_text(cls, value: Any) -> str:
        return str(value or "").strip()

    @field_validator("missing_fields", mode="before")
    @classmethod
    def _dedup_missing_fields(cls, value: Any) -> List[str]:
        if not value:
            return []
        seen = set()
        result: List[str] = []
        for item in value:
            key = str(item).strip()
            if key and key not in seen:
                seen.add(key)
                result.append(key)
        return result


class ApplicationPreparationLLMOutput(BaseModel):
    """Strict structured output expected from AIService for screening Q&A generation."""

    answers: List[PreparedQuestionAnswer] = Field(default_factory=list)


class ApplicationPrepareRequest(BaseModel):
    """Request body for POST /api/v1/applications/prepare/{job_id}."""

    resume_id: Optional[str] = None
    questions: List[str] = Field(default_factory=list)
    regenerate: bool = False
    include_cover_letter: bool = True

    @field_validator("questions", mode="before")
    @classmethod
    def _clean_questions(cls, value: Any) -> List[str]:
        if not value:
            return []
        seen = set()
        cleaned: List[str] = []
        for q in value:
            text = str(q).strip()
            if text and text.lower() not in seen:
                seen.add(text.lower())
                cleaned.append(text)
        return cleaned


class ApplicationDraftUpdateRequest(BaseModel):
    """Request body for PUT /api/v1/applications/{application_id}."""

    cover_letter_text: Optional[str] = None
    prepared_answers: Optional[List[PreparedQuestionAnswer]] = None
    notes: Optional[str] = None


class ApplicationApproveRequest(BaseModel):
    """Request body for POST /api/v1/applications/{application_id}/approve."""

    notes: Optional[str] = None


class ApplicationRejectRequest(BaseModel):
    """Request body for POST /api/v1/applications/{application_id}/reject."""

    reason: Optional[str] = None


class ApplicationSubmitRequest(BaseModel):
    """Explicit deliberate authorization for POST /api/v1/applications/{application_id}/submit."""

    confirm_submit: bool = True


class ManualSubmitConfirmRequest(BaseModel):
    """Explicit confirmation for POST /api/v1/applications/{application_id}/manual-confirm."""

    confirmed_submitted: bool = True
    external_confirmation_id: Optional[str] = None
    notes: Optional[str] = None


class ApplicationDraftResponse(BaseModel):
    """Serialized prepared application draft returned by /api/v1/applications endpoints."""

    id: str
    user_id: str
    job_id: str
    resume_id: Optional[str] = None
    job_match_id: Optional[str] = None
    status: str
    application_url: Optional[str] = None
    work_mode_snapshot: Optional[str] = None
    cover_letter_text: Optional[str] = None
    prepared_answers: List[PreparedQuestionAnswer] = Field(default_factory=list)
    missing_fields: List[str] = Field(default_factory=list)
    form_schema: List[Dict[str, Any]] = Field(default_factory=list)
    filled_payload: Dict[str, Any] = Field(default_factory=dict)
    screenshot_path: Optional[str] = None
    automation_mode: Optional[Literal["ASSISTED_PLAYWRIGHT", "MANUAL_ASSISTED"]] = None
    approval_status: Optional[Literal["PENDING", "APPROVED", "REJECTED"]] = None
    approved_at: Optional[datetime] = None
    approval_hash: Optional[str] = None
    submitted_at: Optional[datetime] = None
    external_confirmation_id: Optional[str] = None
    submission_error: Optional[str] = None
    status_history: List[Dict[str, Any]] = Field(default_factory=list)
    notes: Optional[str] = None
    job_title: Optional[str] = None
    company: Optional[str] = None
    location: Optional[str] = None
    location_priority: Optional[str] = None
    location_eligibility: Optional[str] = None
    created_at: Optional[datetime] = None
    applied_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


class ApplicationDraftListResponse(BaseModel):
    total: int
    items: List[ApplicationDraftResponse]
