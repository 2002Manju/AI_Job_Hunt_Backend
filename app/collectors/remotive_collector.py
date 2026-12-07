"""Remotive Public Remote Jobs Collector."""

from __future__ import annotations

import hashlib
import logging
from typing import List, Optional

import httpx

from app.collectors.base import (
    AbstractJobSource,
    clean_html_fragment,
    compute_job_content_hash,
    probe_endpoint_health,
)
from app.collectors.date_utils import parse_posted_at
from app.schemas.job import NormalizedJob
from app.services.location_engine import location_engine

logger = logging.getLogger("ai_job_hunt_backend.collectors.remotive")


class RemotiveJobSource(AbstractJobSource):
    BASE_URL = "https://remotive.com/api/remote-jobs"

    @property
    def source_id(self) -> str:
        return "remotive"

    @property
    def source_name(self) -> str:
        return "Remotive Live Job Feed"

    async def search_jobs(
        self,
        query: Optional[str] = None,
        location: Optional[str] = None,
        limit: int = 50,
        api_key: Optional[str] = None,
    ) -> List[NormalizedJob]:
        results: List[NormalizedJob] = []
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                params = {"limit": str(limit)}
                if query and query.strip():
                    params["search"] = query.strip()

                response = await client.get(self.BASE_URL, params=params)
                if response.status_code != 200:
                    logger.error(f"Remotive API returned HTTP {response.status_code}")
                    return []

                data = response.json()
                raw_jobs = data.get("jobs", []) if isinstance(data, dict) else []

                for item in raw_jobs:
                    if len(results) >= limit:
                        break
                    req_location = (item.get("candidate_required_location") or "").strip()
                    job_title = (item.get("title") or "").strip()
                    if not job_title:
                        continue

                    raw_desc = item.get("description") or ""
                    clean_desc = clean_html_fragment(raw_desc) or job_title

                    loc_eval = location_engine.evaluate(
                        location=req_location,
                        title=job_title,
                        description=clean_desc,
                        is_remote=True,
                    )
                    if loc_eval.location_eligibility == "EXCLUDED":
                        continue

                    comp_name = (item.get("company_name") or "").strip()
                    if not comp_name:
                        continue

                    raw_tags = item.get("tags")
                    skills = [str(t).strip() for t in raw_tags if t] if isinstance(raw_tags, list) else []

                    source_job_id = str(
                        item.get("id")
                        or f"remotive_{hashlib.md5(job_title.encode()).hexdigest()[:8]}"
                    )
                    apply_url = item.get("url") or f"https://remotive.com/remote-jobs/{source_job_id}"

                    raw_jt = item.get("job_type")
                    if isinstance(raw_jt, list):
                        raw_jt = raw_jt[0] if raw_jt else "FULL_TIME"
                    jt_str = str(raw_jt or "FULL_TIME").upper().replace("-", "_")

                    content_hash = compute_job_content_hash(comp_name, job_title, req_location)

                    results.append(
                        NormalizedJob(
                            source_id=self.source_id,
                            source_job_id=source_job_id,
                            title=job_title,
                            company=comp_name,
                            company_url=None,
                            location=req_location,
                            is_remote=(loc_eval.work_mode == "REMOTE"),
                            work_mode=loc_eval.work_mode,
                            city=loc_eval.city,
                            state=loc_eval.state,
                            country=loc_eval.country,
                            remote_scope=loc_eval.remote_scope,
                            location_eligibility=loc_eval.location_eligibility,
                            location_priority=loc_eval.location_priority,
                            location_reason=loc_eval.location_reason,
                            job_type=jt_str,
                            experience_level=None,
                            salary_min=None,
                            salary_max=None,
                            currency=None,
                            description=clean_desc,
                            skills_required=skills[:10],
                            posted_at=parse_posted_at(item.get("publication_date")),
                            application_url=apply_url,
                            content_hash=content_hash,
                        )
                    )
        except Exception as exc:
            logger.error(f"Error fetching live jobs from Remotive: {exc}")

        return results

    async def get_job_details(self, job_id: str) -> Optional[NormalizedJob]:
        return None

    async def health_check(self) -> bool:
        return await probe_endpoint_health(f"{self.BASE_URL}?limit=1")


remotive_job_source = RemotiveJobSource()
