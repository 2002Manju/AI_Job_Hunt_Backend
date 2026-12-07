from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, HttpUrl

ATSProviderType = Literal[
    "greenhouse",
    "lever",
    "ashby",
    "workday",
    "smartrecruiters",
    "custom",
    "unknown",
]
VerificationStatusType = Literal["VERIFIED", "UNVERIFIED", "UNREACHABLE"]


class CompanyCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    industry: str = Field(default="Technology", min_length=1, max_length=100)
    company_size: Optional[str] = Field(default=None, max_length=60)
    website_url: Optional[HttpUrl] = None
    careers_url: Optional[HttpUrl] = None
    ats_provider: ATSProviderType = "unknown"
    ats_slug: Optional[str] = Field(default=None, max_length=120)
    office_locations: List[str] = Field(default_factory=list)
    discovery_source: str = Field(default="manual", max_length=80)


class CompanyDiscoverRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    industry: str = Field(default="Technology", min_length=1, max_length=100)
    website_url: Optional[HttpUrl] = None
    careers_url: Optional[HttpUrl] = None
    office_locations: List[str] = Field(default_factory=list)


class CompanyResponse(BaseModel):
    id: str
    name: str
    normalized_name: str
    industry: str
    company_size: Optional[str] = None
    website_url: Optional[str] = None
    careers_url: Optional[str] = None
    ats_provider: str
    ats_slug: Optional[str] = None
    office_locations: List[str] = Field(default_factory=list)
    discovery_source: str
    verification_status: str
    verification_http_status: Optional[int] = None
    verification_evidence: Optional[Dict[str, Any]] = None
    verification_notes: Optional[str] = None
    last_verified_at: Optional[datetime] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


class CompanyListResponse(BaseModel):
    total: int
    items: List[CompanyResponse]

    model_config = ConfigDict(from_attributes=True)


class CompanySeedResponse(BaseModel):
    status: str
    inserted: int
    updated: int
    skipped: int
    total_companies: int
    by_industry: Dict[str, int]
    by_verification_status: Dict[str, int]
