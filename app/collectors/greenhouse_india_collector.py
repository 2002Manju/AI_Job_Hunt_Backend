"""Greenhouse Official Public Job Board Collector.

Collects live job openings from Greenhouse's public boards API (`?content=true`)
ONLY for explicitly verified companies (`verification_status == "VERIFIED"`).
Never fabricates salaries, skills, experience levels, or locations, and does
not enforce technology-only role filters.
"""

from __future__ import annotations

import logging
from typing import List, Optional

import httpx

from app.collectors.base import (
    AbstractJobSource,
    VerifiedCompanyTarget,
    clean_html_fragment,
    compute_job_content_hash,
    matches_search_query,
    probe_endpoint_health,
)
from app.collectors.date_utils import parse_posted_at
from app.schemas.job import NormalizedJob
from app.services.company_discovery import validate_public_url
from app.services.location_engine import location_engine

logger = logging.getLogger("ai_job_hunt_backend.collectors.greenhouse_india")


class GreenhouseIndiaJobSource(AbstractJobSource):
    """Official Greenhouse public boards collector operating on verified company targets."""

    # Historical seed reference preserved for Phase 2 seed_companies() only;
    # NEVER automatically crawled without verification_status == "VERIFIED".
    GREENHOUSE_COMPANIES = [
        "slice", "cred", "meesho", "groww", "hasura", "spinny", "kreditbee", "clevertap",
        "chargebee", "thoughtspot", "juspay", "swiggy", "zomato", "browserstack", "instamojo",
        "dream11", "urbancompany", "curefit", "smallcase", "dunzo", "lendingkart", "unacademy",
        "postman", "elastic", "gitlab", "thoughtworks", "canonical", "sourcegraph", "grafana",
        "hashicorp", "datadog", "mongodb", "snowflake", "confluent", "cockroachlabs", "stripe",
        "linear", "vercel", "supabase", "prisma", "cloudflare", "workato", "hevo",
    ]

    @property
    def source_id(self) -> str:
        return "greenhouse_india"

    @property
    def source_name(self) -> str:
        return "Greenhouse Official Company Career Boards"

    async def search_jobs_for_companies(
        self,
        company_targets: List[VerifiedCompanyTarget],
        query: Optional[str] = None,
        location: Optional[str] = None,
        limit: int = 50,
    ) -> List[NormalizedJob]:
        if not company_targets:
            return []

        results: List[NormalizedJob] = []
        async with httpx.AsyncClient(timeout=12.0, follow_redirects=False) as client:
            for target in company_targets:
                if len(results) >= limit:
                    break
                if not target.ats_slug:
                    continue

                url = f"https://boards-api.greenhouse.io/v1/boards/{target.ats_slug}/jobs?content=true"
                try:
                    validate_public_url(url)
                    res = await client.get(url)
                    if res.status_code != 200:
                        logger.warning(
                            f"Greenhouse API returned HTTP {res.status_code} for '{target.ats_slug}'"
                        )
                        continue

                    data = res.json()
                    raw_jobs = data.get("jobs", []) if isinstance(data, dict) else []

                    for item in raw_jobs:
                        if len(results) >= limit:
                            break
                        job_title = (item.get("title") or "").strip()
                        if not job_title:
                            continue

                        loc_data = item.get("location") or {}
                        raw_loc = loc_data.get("name") if isinstance(loc_data, dict) else (loc_data or "")
                        loc_name = str(raw_loc).strip()

                        description = clean_html_fragment(item.get("content")) or job_title
                        if not matches_search_query(job_title, description, query):
                            continue

                        loc_eval = location_engine.evaluate(
                            location=loc_name,
                            title=job_title,
                            description=description,
                        )
                        if loc_eval.location_eligibility == "EXCLUDED":
                            continue

                        source_job_id = str(
                            item.get("id")
                            or f"gh_{target.ats_slug}_{compute_job_content_hash(target.name, job_title, loc_name)[:10]}"
                        )
                        apply_url = (
                            item.get("absolute_url")
                            or f"https://job-boards.greenhouse.io/{target.ats_slug}/jobs/{source_job_id}"
                        )
                        content_hash = compute_job_content_hash(target.name, job_title, loc_name)

                        results.append(
                            NormalizedJob(
                                company_id=target.id,
                                ats_slug=target.ats_slug,
                                source_id=self.source_id,
                                source_job_id=source_job_id,
                                title=job_title,
                                company=target.name,
                                company_url=target.website_url or target.careers_url or f"https://job-boards.greenhouse.io/{target.ats_slug}",
                                location=loc_name,
                                is_remote=(loc_eval.work_mode == "REMOTE"),
                                work_mode=loc_eval.work_mode,
                                city=loc_eval.city,
                                state=loc_eval.state,
                                country=loc_eval.country,
                                remote_scope=loc_eval.remote_scope,
                                location_eligibility=loc_eval.location_eligibility,
                                location_priority=loc_eval.location_priority,
                                location_reason=loc_eval.location_reason,
                                job_type="FULL_TIME",
                                experience_level=None,
                                salary_min=None,
                                salary_max=None,
                                currency=None,
                                description=description,
                                skills_required=[],
                                posted_at=parse_posted_at(item.get("updated_at")),
                                application_url=apply_url,
                                content_hash=content_hash,
                            )
                        )
                except Exception as exc:
                    logger.warning(f"Error fetching from Greenhouse for '{target.ats_slug}': {exc}")

        return results[:limit]

    async def search_jobs(
        self,
        query: Optional[str] = None,
        location: Optional[str] = None,
        limit: int = 50,
        api_key: Optional[str] = None,
    ) -> List[NormalizedJob]:
        # Without explicitly verified company targets, never collect from unverified lists.
        return []

    async def get_job_details(self, job_id: str) -> Optional[NormalizedJob]:
        return None

    async def health_check(self) -> bool:
        return await probe_endpoint_health("https://boards.greenhouse.io/")


greenhouse_india_job_source = GreenhouseIndiaJobSource()
