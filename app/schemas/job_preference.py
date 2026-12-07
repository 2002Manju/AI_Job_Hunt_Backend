from pydantic import BaseModel, ConfigDict, Field, field_validator
from typing import Literal, Optional, List
from datetime import datetime

RemoteTypeLiteral = Literal["ANY", "REMOTE_ONLY", "HYBRID", "ONSITE"]


def _clean_string_list(value) -> List[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        return value
    cleaned: List[str] = []
    seen = set()
    for item in value:
        text = str(item).strip()
        if not text:
            continue
        key = text.casefold()
        if key not in seen:
            seen.add(key)
            cleaned.append(text)
    return cleaned


class JobPreferenceBase(BaseModel):
    resume_id: Optional[str] = Field(default=None, description="Resume ID this preference set is tagged to")
    active_resume_id: Optional[str] = Field(default=None, description="Active resume UUID selected for preference auto-fill")
    preset_name: str = Field(default="Default Strategy", description="Custom name for this preference preset/strategy")
    target_roles: List[str] = Field(default_factory=list, description="Target job titles e.g. Backend Engineer")
    alternative_titles: List[str] = Field(default_factory=list, description="Alternative job titles")
    preferred_locations: List[str] = Field(default_factory=list, description="Target cities or Remote")
    excluded_locations: List[str] = Field(default_factory=list, description="Locations to ignore")
    remote_type: RemoteTypeLiteral = Field(default="ANY", description="REMOTE_ONLY, HYBRID, ONSITE, or ANY")
    min_salary: Optional[int] = Field(default=None, description="Minimum annual/monthly salary threshold")
    max_salary: Optional[int] = Field(default=None, description="Maximum salary expectation")
    currency: str = Field(default="INR", description="Salary currency e.g. INR or USD")
    experience_level: str = Field(default="ANY", description="JUNIOR, MID, SENIOR, LEAD, or ANY")
    min_match_score: int = Field(default=75, ge=0, le=100, description="Minimum match score 0-100 to trigger notifications")
    high_match_threshold: int = Field(default=80, ge=0, le=100, description="Minimum score for high-match Telegram alerts")
    preferred_company_size: Optional[str] = Field(default="ANY", description="STARTUP, MID, ENTERPRISE, ANY")
    excluded_companies: List[str] = Field(default_factory=list, description="Companies to exclude from matching")
    priority_companies: List[str] = Field(default_factory=list, description="Dream companies receiving +5 score bonus")
    notify_jobs: bool = True
    notify_high_matches: bool = True
    notify_applications: bool = True
    notify_browser_assistance: bool = True
    notify_approvals: bool = True
    notify_submissions: bool = True
    notify_daily_summary: bool = True
    notify_scheduler_failures: bool = True
    quiet_hours_start: str = "22:00"
    quiet_hours_end: str = "08:00"
    notification_timezone: str = "Asia/Kolkata"
    max_notifications_per_day: int = Field(default=30, ge=1, le=200)

    @field_validator(
        "target_roles",
        "alternative_titles",
        "preferred_locations",
        "excluded_locations",
        "excluded_companies",
        "priority_companies",
        mode="before",
    )
    @classmethod
    def normalize_lists(cls, v):
        return _clean_string_list(v)

    @field_validator("remote_type", mode="before")
    @classmethod
    def normalize_remote_type(cls, v):
        if v is None:
            return "ANY"
        norm = str(v).strip().upper().replace("-", "_").replace(" ", "_")
        if not norm:
            return "ANY"
        if norm == "REMOTE":
            return "REMOTE_ONLY"
        if norm == "ON_SITE":
            return "ONSITE"
        return norm

class JobPreferenceUpdate(JobPreferenceBase):
    pass

class JobPreferenceResponse(JobPreferenceBase):
    id: str
    user_id: str
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)

class PreferenceSummaryItem(BaseModel):
    id: str
    resume_id: Optional[str] = None
    resume_filename: Optional[str] = None
    preset_name: str
    target_roles: List[str]
    preferred_locations: List[str]
    min_match_score: int
    remote_type: str
    updated_at: Optional[datetime] = None
