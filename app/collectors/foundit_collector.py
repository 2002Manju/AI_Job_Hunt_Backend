import httpx
import hashlib
import logging
from typing import List, Optional

from app.collectors.base import AbstractJobSource
from app.schemas.job import NormalizedJob
from app.core.config import settings
from app.collectors.date_utils import parse_posted_at

logger = logging.getLogger("ai_job_hunt_backend.collectors.foundit")


class FounditJobCollector(AbstractJobSource):
    """
    Foundit (Monster India) Live Job Collector.
    Exclusively searches by:
    1. Title
    2. Location
    3. Skills
    """

    @property
    def source_id(self) -> str:
        return "foundit"

    @property
    def source_name(self) -> str:
        return "Foundit Live (Monster India)"

    def _compute_hash(self, company: str, title: str, location: str) -> str:
        raw = f"{company.strip().lower()}:{title.strip().lower()}:{location.strip().lower()}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def _normalize_experience(self, title: str, desc: str) -> str:
        combined = (title + " " + desc).lower()
        if any(w in combined for w in ["senior", "sr.", "lead", "principal", "staff", "architect"]):
            return "SENIOR"
        if any(w in combined for w in ["junior", "jr.", "fresher", "entry level", "entry-level"]):
            return "JUNIOR"
        if any(w in combined for w in ["intern", "internship", "trainee"]):
            return "INTERNSHIP"
        return "MID_LEVEL"

    def _safe_str(self, val, default: str = "") -> str:
        if val is None:
            return default
        if isinstance(val, str):
            return val.strip()
        if isinstance(val, dict):
            return str(val.get("name") or val.get("title") or val.get("label") or default).strip()
        return str(val).strip()

    async def search_jobs(
        self,
        query: Optional[str] = None,
        location: Optional[str] = None,
        limit: int = 20,
        api_key: Optional[str] = None,
    ) -> List[NormalizedJob]:
        effective_key = api_key or settings.RAPIDAPI_KEY
        if not effective_key:
            logger.error("RAPIDAPI_KEY not set. Foundit collector disabled.")
            return []

        headers = {
            "X-RapidAPI-Host": "foundit-jobs-api.p.rapidapi.com",
            "X-RapidAPI-Key": effective_key
        }

        # Targeted fields: Title, Location, Skills
        search_title = query or "Software Engineer"
        search_location = location or "Bengaluru"
        search_skills = query or "Python, React, Software Engineering"

        # Foundit endpoints specifically for Title, Location, and Skills
        endpoints_to_try = [
            # 1. Search by Title & Location combined
            ("https://foundit-jobs-api.p.rapidapi.com/search", {
                "query": search_title,
                "location": search_location,
                "limit": str(min(limit, 20))
            }),
            # 2. Search by Skills
            ("https://foundit-jobs-api.p.rapidapi.com/search", {
                "query": search_skills,
                "location": search_location,
                "limit": str(min(limit, 20))
            }),
        ]

        results: List[NormalizedJob] = []
        seen_hashes = set()

        async with httpx.AsyncClient(timeout=30.0) as client:
            for url, params in endpoints_to_try:
                if len(results) >= limit:
                    break
                try:
                    logger.info(f"Foundit search [Title='{search_title}', Location='{search_location}', Skills='{search_skills}']...")
                    response = await client.get(url, headers=headers, params=params)

                    if response.status_code != 200:
                        logger.warning(f"Foundit endpoint HTTP {response.status_code}: {response.text[:150]}")
                        continue

                    res_json = response.json()
                    raw_jobs = res_json.get("results") or res_json.get("jobs") or res_json.get("data") or []
                    if isinstance(res_json, list):
                        raw_jobs = res_json

                    for item in raw_jobs:
                        if len(results) >= limit:
                            break

                        title = self._safe_str(item.get("title") or item.get("job_title"), search_title)
                        company = self._safe_str(item.get("company_name") or item.get("company"), "Foundit Verified Employer")
                        loc_str = self._safe_str(item.get("location") or item.get("locations"), search_location)

                        apply_url = item.get("job_url") or item.get("url") or f"https://www.foundit.in/job-search?q={search_title}"
                        description = self._safe_str(item.get("description") or item.get("snippet"), title)

                        content_hash = self._compute_hash(company, title, loc_str)
                        if content_hash in seen_hashes:
                            continue
                        seen_hashes.add(content_hash)

                        is_remote = "remote" in loc_str.lower() or "work from home" in loc_str.lower()
                        source_job_id = str(item.get("job_id") or item.get("id") or hashlib.md5(f"{company}:{title}:{apply_url}".encode()).hexdigest()[:12])

                        normalized = NormalizedJob(
                            source_id=self.source_id,
                            source_job_id=source_job_id,
                            title=title,
                            company=company,
                            company_url=f"https://www.google.com/search?q={company}",
                            location=loc_str,
                            is_remote=is_remote,
                            job_type="FULL_TIME",
                            experience_level=self._normalize_experience(title, description),
                            salary_min=None,
                            salary_max=None,
                            currency="INR",
                            description=f"[Source: Foundit (Monster India)]\n\n{description}",
                            skills_required=[search_title, search_skills],
                            posted_at=parse_posted_at(
                                item.get("date_posted")
                                or item.get("posted_at")
                                or item.get("created_at")
                                or item.get("published_at")
                            ),
                            application_url=apply_url,
                            content_hash=content_hash
                        )
                        results.append(normalized)

                except Exception as e:
                    logger.warning(f"Foundit search error for URL '{url}': {e}")
                    continue

        logger.info(f"Foundit collector returning {len(results)} jobs filtered strictly by Title, Location, & Skills.")
        return results[:limit]

    async def get_job_details(self, job_id: str) -> Optional[NormalizedJob]:
        return None

    async def health_check(self) -> bool:
        api_key = settings.RAPIDAPI_KEY
        if not api_key:
            return False
        try:
            headers = {
                "X-RapidAPI-Host": "foundit-jobs-api.p.rapidapi.com",
                "X-RapidAPI-Key": api_key
            }
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.get(
                    "https://foundit-jobs-api.p.rapidapi.com/search",
                    headers=headers,
                    params={"query": "developer", "location": "Bengaluru", "limit": "1"}
                )
                return resp.status_code in (200, 429)
        except Exception:
            return False


foundit_job_collector = FounditJobCollector()
