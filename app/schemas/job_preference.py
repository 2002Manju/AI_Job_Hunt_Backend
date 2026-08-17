from pydantic import BaseModel, ConfigDict, Field
from typing import Optional, List
from datetime import datetime

class JobPreferenceBase(BaseModel):
    resume_id: Optional[str] = Field(default=None, description="Resume ID this preference set is tagged to")
    active_resume_id: Optional[str] = Field(default=None, description="Active resume UUID selected for preference auto-fill")
    preset_name: str = Field(default="Default Strategy", description="Custom name for this preference preset/strategy")
    target_roles: List[str] = Field(default_factory=list, description="Target job titles e.g. Backend Engineer")
    alternative_titles: List[str] = Field(default_factory=list, description="Alternative job titles")
    preferred_locations: List[str] = Field(default_factory=list, description="Target cities or Remote")
    excluded_locations: List[str] = Field(default_factory=list, description="Locations to ignore")
    remote_type: str = Field(default="ANY", description="REMOTE_ONLY, HYBRID, ONSITE, or ANY")
    min_salary: Optional[int] = Field(default=None, description="Minimum annual/monthly salary threshold")
    max_salary: Optional[int] = Field(default=None, description="Maximum salary expectation")
    currency: str = Field(default="INR", description="Salary currency e.g. INR or USD")
    experience_level: str = Field(default="ANY", description="JUNIOR, MID, SENIOR, LEAD, or ANY")
    min_match_score: int = Field(default=75, ge=0, le=100, description="Minimum match score 0-100 to trigger notifications")
    preferred_company_size: Optional[str] = Field(default="ANY", description="STARTUP, MID, ENTERPRISE, ANY")
    excluded_companies: List[str] = Field(default_factory=list, description="Companies to exclude from matching")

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
