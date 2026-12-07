"""Ashby Official Public Job Board Collector.

Fetches genuine job openings from Ashby's public posting API ONLY for explicitly
verified companies (`verification_status == "VERIFIED"`). Never fabricates
salaries, skills, experience levels, or locations.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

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

logger = logging.getLogger("ai_job_hunt_backend.collectors.ashby")


class AshbyJobSource(AbstractJobSource):
    """Public Ashby job board collector operating strictly on verified company targets."""

    API_BASE = "https://api.ashbyhq.com/posting-api/job-board"

    @property
    def source_id(self) -> str:
        return "ashby"

    @property
    def source_name(self) -> str:
        return "Ashby Official Company Career Boards"

    def _extract_compensation(self, item: Dict[str, Any]) -> tuple[Optional[float], Optional[float], Optional[str]]:
        comp = item.get("compensation")
        if not isinstance(comp, dict):
            return None, None, None

        for tier in comp.get("compensationTierSummary", []) or []:
            if isinstance(tier, dict) and (tier.get("min") is not None or tier.get("max") is not None):
                try:
                    s_min = float(tier["min"]) if tier.get("min") is not None else None
                    s_max = float(tier["max"]) if tier.get("max") is not None else None
                    curr = tier.get("currencyCode") or None
                    return s_min, s_max, curr
                except (TypeError, ValueError):
                    continue

        summary_comp = comp.get("summaryComponents") or []
        for sc in summary_comp:
            if isinstance(sc, dict) and (sc.get("minValue") is not None or sc.get("maxValue") is not None):
                try:
                    s_min = float(sc["minValue"]) if sc.get("minValue") is not None else None
                    s_max = float(sc["maxValue"]) if sc.get("maxValue") is not None else None
                    curr = sc.get("currencyCode") or None
                    return s_min, s_max, curr
                except (TypeError, ValueError):
                    continue

        return None, None, None

    def _normalize_job_type(self, raw_type: Optional[str]) -> str:
        if not raw_type:
            return "FULL_TIME"
        norm = raw_type.strip().upper().replace("-", "_").replace(" ", "_")
        mapping = {
            "FULLTIME": "FULL_TIME",
            "FULL_TIME": "FULL_TIME",
            "PARTTIME": "PART_TIME",
            "PART_TIME": "PART_TIME",
            "CONTRACT": "CONTRACT",
            "INTERN": "INTERNSHIP",
            "INTERNSHIP": "INTERNSHIP",
        }
        return mapping.get(norm, "FULL_TIME")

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

                url = f"{self.API_BASE}/{target.ats_slug}?includeCompensation=true"
                try:
                    validate_public_url(url)
                    res = await client.get(url)
                    if res.status_code != 200:
                        logger.warning(f"Ashby API returned HTTP {res.status_code} for '{target.ats_slug}'")
                        continue

                    payload = res.json()
                    raw_jobs = payload.get("jobs") or payload.get("jobPostings") or []
                    for item in raw_jobs:
                        if len(results) >= limit:
                            break
                        if item.get("isListed") is False:
                            continue

                        title = (item.get("title") or "").strip()
                        if not title:
                            continue

                        raw_loc = (item.get("location") or "").strip()
                        secondary = [
                            (sec.get("location") or "").strip()
                            for sec in (item.get("secondaryLocations") or [])
                            if isinstance(sec, dict) and sec.get("location")
                        ]
                        loc_context = raw_loc
                        if secondary and raw_loc:
                            loc_context = " / ".join([raw_loc] + secondary)
                        elif secondary and not raw_loc:
                            loc_context = " / ".join(secondary)

                        workplace_type = (item.get("workplaceType") or "").strip()
                        desc_plain = (item.get("descriptionPlain") or "").strip()
                        desc_html = item.get("descriptionHtml") or ""
                        description = desc_plain or clean_html_fragment(desc_html) or title

                        if not matches_search_query(title, description, query):
                            continue

                        eval_loc_input = f"{loc_context} {workplace_type}".strip()
                        loc_eval = location_engine.evaluate(
                            location=eval_loc_input,
                            title=title,
                            description=description,
                            is_remote=item.get("isRemote"),
                        )
                        if loc_eval.location_eligibility == "EXCLUDED":
                            continue

                        source_job_id = str(
                            item.get("id")
                            or f"ashby_{target.ats_slug}_{compute_job_content_hash(target.name, title, raw_loc)[:10]}"
                        )
                        apply_url = (
                            item.get("applyUrl")
                            or item.get("jobUrl")
                            or f"https://jobs.ashbyhq.com/{target.ats_slug}/{source_job_id}"
                        )
                        salary_min, salary_max, currency = self._extract_compensation(item)
                        content_hash = compute_job_content_hash(target.name, title, raw_loc)

                        results.append(
                            NormalizedJob(
                                company_id=target.id,
                                ats_slug=target.ats_slug,
                                source_id=self.source_id,
                                source_job_id=source_job_id,
                                title=title,
                                company=target.name,
                                company_url=target.website_url or target.careers_url or f"https://jobs.ashbyhq.com/{target.ats_slug}",
                                location=raw_loc,
                                is_remote=(loc_eval.work_mode == "REMOTE"),
                                work_mode=loc_eval.work_mode,
                                city=loc_eval.city,
                                state=loc_eval.state,
                                country=loc_eval.country,
                                remote_scope=loc_eval.remote_scope,
                                location_eligibility=loc_eval.location_eligibility,
                                location_priority=loc_eval.location_priority,
                                location_reason=loc_eval.location_reason,
                                job_type=self._normalize_job_type(item.get("employmentType")),
                                experience_level=None,
                                salary_min=salary_min,
                                salary_max=salary_max,
                                currency=currency,
                                description=description,
                                skills_required=[],
                                posted_at=parse_posted_at(item.get("publishedAt") or item.get("updatedAt")),
                                application_url=apply_url,
                                content_hash=content_hash,
                            )
                        )
                except Exception as exc:
                    logger.warning(f"Error fetching Ashby jobs for '{target.ats_slug}': {exc}")

        return results[:limit]

    async def search_jobs(
        self,
        query: Optional[str] = None,
        location: Optional[str] = None,
        limit: int = 20,
        api_key: Optional[str] = None,
    ) -> List[NormalizedJob]:
        # Without explicitly verified company targets from the caller/ingestion service,
        # never crawl unverified or hardcoded companies.
        return []

    async def get_job_details(self, job_id: str) -> Optional[NormalizedJob]:
        return None

    async def health_check(self) -> bool:
        return await probe_endpoint_health("https://jobs.ashbyhq.com/")


ashby_job_source = AshbyJobSource()
