from fastapi import APIRouter, Depends, HTTPException, Query, status
from typing import Optional, List

from app.collectors.registry import job_source_registry
from app.schemas.job import NormalizedJob, JobListResponse
from app.core.security import require_admin
from app.models.user import User

router = APIRouter(prefix="/collectors", tags=["collectors"])

@router.get("")
async def list_job_sources(admin_user: User = Depends(require_admin)):
    sources = job_source_registry.list_sources()
    result = []
    for s in sources:
        src_inst = job_source_registry.get_source(s["source_id"])
        is_healthy = await src_inst.health_check() if src_inst else False
        result.append({
            "source_id": s["source_id"],
            "source_name": s["source_name"],
            "healthy": is_healthy
        })
    return {"sources": result}

@router.post("/test", response_model=JobListResponse)
async def test_job_collector(
    source_id: str = Query(default="mock", description="Source ID e.g. mock"),
    query: Optional[str] = Query(default=None, description="Search term filter"),
    location: Optional[str] = Query(default=None, description="Location filter"),
    limit: int = Query(default=10, ge=1, le=50),
    admin_user: User = Depends(require_admin),
):
    source = job_source_registry.get_source(source_id)
    if not source:
        raise HTTPException(
            status_code=404,
            detail=f"Job collector '{source_id}' not found. Available: {[s['source_id'] for s in job_source_registry.list_sources()]}"
        )

    try:
        jobs: List[NormalizedJob] = await source.search_jobs(query=query, location=location, limit=limit)
        return {
            "total": len(jobs),
            "items": jobs
        }
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Job collection test failed: {str(e)}"
        )
