from pydantic import BaseModel, ConfigDict, Field
from typing import Optional, List
from datetime import datetime

class NormalizedJob(BaseModel):
    id: Optional[str] = Field(default=None, description="Database UUID if persisted")
    source_id: str = Field(description="Collector source ID e.g. mock, greenhouse, lever")
    source_job_id: str = Field(description="Original job ID from the source")
    title: str = Field(description="Normalized job title")
    company: str = Field(description="Company or employer name")
    company_url: Optional[str] = Field(default=None, description="Company website URL")
    location: str = Field(description="Job location e.g. Bengaluru, Remote, San Francisco")
    is_remote: bool = Field(default=False, description="Whether position is 100% remote")
    job_type: str = Field(default="FULL_TIME", description="FULL_TIME, CONTRACT, INTERNSHIP, PART_TIME")
    experience_level: Optional[str] = Field(default="ANY", description="JUNIOR, MID, SENIOR, LEAD")
    salary_min: Optional[float] = Field(default=None, description="Minimum salary threshold")
    salary_max: Optional[float] = Field(default=None, description="Maximum salary threshold")
    currency: str = Field(default="INR", description="Salary currency e.g. INR or USD")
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
