import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import get_current_user, require_admin
from app.models.company import Company
from app.models.user import User
from app.schemas.company import (
    CompanyCreate,
    CompanyDiscoverRequest,
    CompanyListResponse,
    CompanyResponse,
    CompanySeedResponse,
)
from app.services.company_discovery import UnsafeURLError, company_discovery_service

logger = logging.getLogger("ai_job_hunt_backend.api.companies")

router = APIRouter(prefix="/companies", tags=["companies"])


@router.get("", response_model=CompanyListResponse)
def list_companies(
    query: Optional[str] = Query(default=None, max_length=120, description="Search by company name"),
    industry: Optional[str] = Query(default=None, max_length=80, description="Filter by industry"),
    location: Optional[str] = Query(default=None, max_length=80, description="Filter by office city/location"),
    ats_provider: Optional[str] = Query(default=None, max_length=40, description="Filter by ATS provider"),
    verification_status: Optional[str] = Query(default=None, max_length=40, description="VERIFIED, UNVERIFIED, UNREACHABLE"),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Search and filter companies in the multi-industry company registry."""
    q = db.query(Company)
    if query and query.strip():
        pat = f"%{query.strip()}%"
        q = q.filter(Company.name.ilike(pat) | Company.normalized_name.ilike(pat))
    if industry and industry.strip() and industry.strip().lower() != "all":
        q = q.filter(Company.industry.ilike(f"%{industry.strip()}%"))
    if ats_provider and ats_provider.strip() and ats_provider.strip().lower() != "all":
        q = q.filter(Company.ats_provider == ats_provider.strip().lower())
    if verification_status and verification_status.strip():
        q = q.filter(Company.verification_status == verification_status.strip().upper())

    if location and location.strip():
        loc_lower = location.strip().lower()
        all_rows = q.order_by(Company.name.asc()).all()
        filtered = [
            c
            for c in all_rows
            if any(loc_lower in str(loc).lower() for loc in (c.office_locations or []))
        ]
        total = len(filtered)
        items = filtered[offset : offset + limit]
        return CompanyListResponse(total=total, items=items)

    total = q.count()
    items = q.order_by(Company.name.asc()).offset(offset).limit(limit).all()
    return CompanyListResponse(total=total, items=items)


@router.post("/seed", response_model=CompanySeedResponse)
def seed_company_registry(
    db: Session = Depends(get_db),
    admin_user: User = Depends(require_admin),
):
    """Admin endpoint to idempotently seed the company registry across industries."""
    summary = company_discovery_service.seed_companies(db)
    logger.info(
        f"Admin '{admin_user.email}' seeded company registry: inserted={summary['inserted']}, total={summary['total_companies']}"
    )
    return summary


@router.post("/discover", response_model=CompanyResponse)
async def discover_company(
    payload: CompanyDiscoverRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Discover and safely verify a company's official career page or ATS board."""
    try:
        company = await company_discovery_service.discover_and_verify(
            db=db,
            name=payload.name,
            industry=payload.industry,
            website_url=str(payload.website_url) if payload.website_url else None,
            careers_url=str(payload.careers_url) if payload.careers_url else None,
            office_locations=payload.office_locations,
        )
        return company
    except (UnsafeURLError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    except Exception:
        logger.exception("Unexpected error during company discovery.")
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Company discovery failed due to an upstream error.",
        )


@router.post("", response_model=CompanyResponse, status_code=status.HTTP_201_CREATED)
def create_company(
    payload: CompanyCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Add a company to the registry (prevents duplicate normalized entities)."""
    try:
        company, created = company_discovery_service.create_or_get_company(
            db=db,
            name=payload.name,
            industry=payload.industry,
            company_size=payload.company_size,
            website_url=str(payload.website_url) if payload.website_url else None,
            careers_url=str(payload.careers_url) if payload.careers_url else None,
            ats_provider=payload.ats_provider,
            ats_slug=payload.ats_slug,
            office_locations=payload.office_locations,
            discovery_source=payload.discovery_source,
        )
    except (UnsafeURLError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    if not created:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Company '{company.name}' already exists in the registry.",
        )
    return company


@router.get("/{company_id}", response_model=CompanyResponse)
def get_company(
    company_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Retrieve a single company record by ID."""
    company = db.query(Company).filter(Company.id == company_id).first()
    if not company:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Company not found.")
    return company


@router.post("/{company_id}/verify", response_model=CompanyResponse)
async def verify_company(
    company_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Re-verify an existing company's official career page / ATS board."""
    company = db.query(Company).filter(Company.id == company_id).first()
    if not company:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Company not found.")

    try:
        return await company_discovery_service.verify_company(company=company, db=db)
    except UnsafeURLError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    except Exception:
        logger.exception("Unexpected error during company verification.")
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Company verification failed due to an upstream error.",
        )
