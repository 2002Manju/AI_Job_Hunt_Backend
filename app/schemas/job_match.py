from pydantic import BaseModel, ConfigDict, Field
from typing import Optional, List
from datetime import datetime
from app.schemas.job import NormalizedJob

class ScoreBreakdown(BaseModel):
    technical_skill_score: float = Field(description="Skill match score 0-30")
    role_score: float = Field(description="Role title match score 0-20")
    experience_score: float = Field(description="Years of experience match score 0-20")
    seniority_score: float = Field(description="Seniority level match score 0-10")
    location_score: float = Field(description="Location match score 0-10")
    domain_score: float = Field(description="Domain/industry match score 0-5")
    education_score: float = Field(description="Education match score 0-5")
    total_score: int = Field(description="Final computed match score 0-100")

class JobMatchResponse(BaseModel):
    id: str
    job_id: str
    resume_id: str
    match_score: int = Field(description="Final match score 0-100")
    classification: str = Field(description="EXCELLENT, STRONG, GOOD, POSSIBLE, POOR")
    recommendation: str = Field(description="APPLY_NOW, APPLY, CONSIDER, SKIP")
    fit_reason: str = Field(description="Short AI explanation of job fit")
    matched_skills: List[str] = Field(default_factory=list, description="Skills candidate has that job requires")
    missing_skills: List[str] = Field(default_factory=list, description="Skills job requires that candidate lacks")
    location_priority: Optional[str] = Field(default=None, description="P1, P2, P3, P4, or None")
    location_eligibility: Optional[str] = Field(default=None, description="ELIGIBLE, LOCATION_VERIFICATION_REQUIRED, or EXCLUDED")
    score_breakdown: ScoreBreakdown
    job: NormalizedJob
    created_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)

class JobMatchListResponse(BaseModel):
    total: int
    resume_id: str
    items: List[JobMatchResponse]

    model_config = ConfigDict(from_attributes=True)
