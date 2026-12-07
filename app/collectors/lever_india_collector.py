"""Lever Official Public Job Board Collector.

Fetches live job postings from Lever's public postings API ONLY for explicitly
verified companies (`verification_status == "VERIFIED"`). Uses top-level
Lever `lists` sections, extracts genuine salary only if provided, and applies
Phase 1 LocationEngine rules.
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

logger = logging.getLogger("ai_job_hunt_backend.collectors.lever_india")


class LeverIndiaJobSource(AbstractJobSource):
    """Official Lever public postings collector operating on verified company targets."""

    # Historical seed reference preserved for Phase 2 seed_companies() only;
    # NEVER automatically crawled without verification_status == "VERIFIED".
    LEVER_COMPANIES = [
        "porter", "palantir", "atlassian", "zepto", "rapido", "navi", "mpl",
        "tekion", "cohesity", "flyhomes", "hotstar", "games24x7", "cleartrip",
    ]

    @property
    def source_id(self) -> str:
        return "lever_india"

    @property
    def source_name(self) -> str:
        return "Lever Official Company Career Boards"

    def _extract_lists_text(self, item: Dict[str, Any]) -> str:
        lists = item.get("lists")
        if not isinstance(lists, list):
            lists = (item.get("content") or {}).get("lists", [])
        parts: List[str] = []
        for lst in lists or []:
            if not isinstance(lst, dict):
                continue
            heading = (lst.get("text") or "").strip()
            raw_content = lst.get("content") or ""
            if isinstance(raw_content, list):
                body = ", ".join(clean_html_fragment(str(c)) for c in raw_content if c)
            else:
                body = clean_html_fragment(str(raw_content))
            if heading or body:
                parts.append(f"{heading}: {body}".strip(": "))
        return "\n".join(parts)

    def _extract_salary(self, item: Dict[str, Any]) -> tuple[Optional[float], Optional[float], Optional[str]]:
        sal = item.get("salaryRange")
        if not isinstance(sal, dict):
            return None, None, None
        try:
            s_min = float(sal["min"]) if sal.get("min") is not None else None
            s_max = float(sal["max"]) if sal.get("max") is not None else None
            curr = sal.get("currency") or None
            if s_min is None and s_max is None:
                return None, None, None
            return s_min, s_max, curr
        except (TypeError, ValueError):
            return None, None, None

    def _normalize_job_type(self, commitment: Optional[str]) -> str:
        if not commitment:
            return "FULL_TIME"
        norm = commitment.strip().upper().replace("-", "_").replace(" ", "_")
        if "PART" in norm:
            return "PART_TIME"
        if "CONTRACT" in norm or "TEMP" in norm:
            return "CONTRACT"
        if "INTERN" in norm:
            return "INTERNSHIP"
        return "FULL_TIME"

    async def search_jobs_for_companies(
        self,
        company_targets: List[VerifiedCompanyTarget],
        query: Optional[str] = None,
        location: Optional[str] = None,
        limit: int = 50,
    ) -> List[NormalizedJob]:
        if not company_targets:
            return []

        all_jobs: List[NormalizedJob] = []
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=False) as client:
            for target in company_targets:
                if len(all_jobs) >= limit:
                    break
                if not target.ats_slug:
                    continue

                url = f"https://api.lever.co/v0/postings/{target.ats_slug}?mode=json"
                try:
                    validate_public_url(url)
                    res = await client.get(url)
                    if res.status_code != 200:
                        logger.warning(
                            f"Lever API returned HTTP {res.status_code} for '{target.ats_slug}'"
                        )
                        continue
                    postings = res.json()
                    if not isinstance(postings, list):
                        continue

                    for item in postings:
                        if len(all_jobs) >= limit:
                            break
                        title = (item.get("text") or "").strip()
                        if not title:
                            continue

                        categories = item.get("categories", {}) or {}
                        location_name = (categories.get("location") or "").strip()
                        workplace_type = (item.get("workplaceType") or "").strip()

                        desc_plain = (item.get("descriptionPlain") or "").strip()
                        desc_html = clean_html_fragment(item.get("description"))
                        lists_text = self._extract_lists_text(item)
                        description = "\n".join(p for p in (desc_plain or desc_html, lists_text) if p).strip() or title

                        if not matches_search_query(title, description, query):
                            continue

                        loc_context = f"{location_name} {workplace_type}".strip()
                        loc_eval = location_engine.evaluate(
                            location=loc_context,
                            title=title,
                            description=description,
                        )
                        if loc_eval.location_eligibility == "EXCLUDED":
                            continue

                        job_id = f"lever_{target.ats_slug}_{item.get('id')}"
                        apply_url = (
                            item.get("hostedUrl")
                            or item.get("applyUrl")
                            or f"https://jobs.lever.co/{target.ats_slug}/{item.get('id')}"
                        )
                        salary_min, salary_max, currency = self._extract_salary(item)
                        content_hash = compute_job_content_hash(target.name, title, location_name)

                        all_jobs.append(
                            NormalizedJob(
                                company_id=target.id,
                                ats_slug=target.ats_slug,
                                source_id=self.source_id,
                                source_job_id=job_id,
                                title=title,
                                company=target.name,
                                company_url=target.website_url or target.careers_url or f"https://jobs.lever.co/{target.ats_slug}",
                                location=location_name,
                                is_remote=(loc_eval.work_mode == "REMOTE"),
                                work_mode=loc_eval.work_mode,
                                city=loc_eval.city,
                                state=loc_eval.state,
                                country=loc_eval.country,
                                remote_scope=loc_eval.remote_scope,
                                location_eligibility=loc_eval.location_eligibility,
                                location_priority=loc_eval.location_priority,
                                location_reason=loc_eval.location_reason,
                                job_type=self._normalize_job_type(categories.get("commitment")),
                                experience_level=None,
                                salary_min=salary_min,
                                salary_max=salary_max,
                                currency=currency,
                                description=description,
                                skills_required=[],
                                posted_at=parse_posted_at(item.get("createdAt")),
                                application_url=apply_url,
                                content_hash=content_hash,
                            )
                        )
                except Exception as exc:
                    logger.warning(f"Failed to fetch Lever jobs for '{target.ats_slug}': {exc}")

        return all_jobs[:limit]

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
        return await probe_endpoint_health("https://jobs.lever.co/")


lever_india_job_source = LeverIndiaJobSource()
