from pydantic import BaseModel, ConfigDict, Field
from typing import Optional, List
from datetime import datetime

class NormalizedJob(BaseModel):
    id: Optional[str] = Field(default=None, description="Database UUID if persisted")
    company_id: Optional[str] = Field(default=None, description="Verified Company UUID if confidently linked")
    ats_slug: Optional[str] = Field(default=None, description="Verified ATS board slug if from ATS collector")
    source_id: str = Field(description="Collector source ID e.g. mock, greenhouse, lever, ashby")
    source_job_id: str = Field(description="Original job ID from the source")
    title: str = Field(description="Normalized job title")
    company: str = Field(description="Company or employer name")
    company_url: Optional[str] = Field(default=None, description="Company website URL")
    location: str = Field(default="", description="Original job location string (empty if missing)")
    is_remote: bool = Field(default=False, description="Whether position is 100% remote")
    work_mode: Optional[str] = Field(default=None, description="REMOTE, HYBRID, ONSITE, UNKNOWN")
    city: Optional[str] = Field(default=None, description="Normalized city")
    state: Optional[str] = Field(default=None, description="Normalized state")
    country: Optional[str] = Field(default=None, description="Normalized country")
    remote_scope: Optional[str] = Field(default=None, description="INDIA_REMOTE, GLOBAL_REMOTE, FOREIGN_ONLY, UNKNOWN")
    location_eligibility: Optional[str] = Field(default=None, description="ELIGIBLE, LOCATION_VERIFICATION_REQUIRED, EXCLUDED")
    location_priority: Optional[str] = Field(default=None, description="P1, P2, P3, P4, or None")
    location_reason: Optional[str] = Field(default=None, description="Human-readable location classification explanation")
    job_type: str = Field(default="FULL_TIME", description="FULL_TIME, CONTRACT, INTERNSHIP, PART_TIME")
    experience_level: Optional[str] = Field(default=None, description="JUNIOR, MID, SENIOR, LEAD, or None if unknown")
    salary_min: Optional[float] = Field(default=None, description="Minimum salary threshold")
    salary_max: Optional[float] = Field(default=None, description="Maximum salary threshold")
    currency: Optional[str] = Field(default=None, description="Salary currency e.g. INR or USD when salary is provided")
    description: str = Field(description="Full or plain-text job description")
    skills_required: List[str] = Field(default_factory=list, description="Extracted or declared required skills")
    posted_at: Optional[datetime] = Field(default=None, description="Original posting date")
    application_url: str = Field(description="Direct link to apply for job")
    content_hash: Optional[str] = Field(default=None, description="SHA-256 hash for deduplication")

    model_config = ConfigDict(from_attributes=True)

class JobListResponse(BaseModel):
    total: int
    items: List[NormalizedJob]

    model_config = ConfigDict(from_attributes=True)
