import httpx
import hashlib
import logging
from typing import List, Optional
from datetime import datetime, timezone

from app.collectors.base import AbstractJobSource
from app.schemas.job import NormalizedJob
from app.core.config import settings

logger = logging.getLogger("ai_job_hunt_backend.collectors.jsearch")

JSEARCH_BASE_URL = "https://jsearch.p.rapidapi.com/search"


class JSearchCollector(AbstractJobSource):
    """JSearch API collector - pulls real LinkedIn, Indeed, Glassdoor jobs."""

    @property
    def source_id(self) -> str:
        return "jsearch"

    @property
    def source_name(self) -> str:
        return "JSearch (LinkedIn + Indeed + Glassdoor)"

    def _compute_hash(self, company: str, title: str, location: str) -> str:
        raw = f"{company.strip().lower()}:{title.strip().lower()}:{location.strip().lower()}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def _normalize_job_type(self, raw: Optional[str]) -> str:
        if not raw:
            return "FULL_TIME"
        mapping = {
            "fulltime": "FULL_TIME", "full_time": "FULL_TIME", "full-time": "FULL_TIME",
            "parttime": "PART_TIME", "part_time": "PART_TIME", "part-time": "PART_TIME",
            "contract": "CONTRACT", "intern": "INTERNSHIP", "internship": "INTERNSHIP",
        }
        return mapping.get(raw.lower().replace(" ", ""), "FULL_TIME")

    def _normalize_experience(self, title: str, desc: str) -> str:
        combined = (title + " " + desc).lower()
        if any(w in combined for w in ["senior", "sr.", "lead", "principal", "staff", "architect"]):
            return "SENIOR"
        if any(w in combined for w in ["junior", "jr.", "fresher", "entry level", "graduate"]):
            return "JUNIOR"
        if any(w in combined for w in ["intern", "internship", "trainee"]):
            return "INTERNSHIP"
        return "MID_LEVEL"

    async def search_jobs(self, query: Optional[str] = None, location: Optional[str] = None, limit: int = 20, api_key: Optional[str] = None) -> List[NormalizedJob]:
        effective_key = api_key or settings.RAPIDAPI_KEY
        if not effective_key:
            logger.error("RapidAPI key not set. JSearch collector disabled.")
            return []

        headers = {"X-RapidAPI-Host": "jsearch.p.rapidapi.com", "X-RapidAPI-Key": effective_key}
        results: List[NormalizedJob] = []
        search_query = query or "Software Developer"
        search_location = location or "India"
        query_matrix = [
            f"{search_query} {search_location}",
            f"Software Engineer {search_location}",
            f"Full Stack Developer {search_location}",
        ]

        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                for q in query_matrix[:2]:
                    if len(results) >= limit:
                        break
                    try:
                        params = {"query": q, "page": "1", "num_pages": "2", "date_posted": "week", "country": "in", "language": "en"}
                        logger.info(f"JSearch query: '{q}'")
                        response = await client.get(JSEARCH_BASE_URL, headers=headers, params=params)
                        if response.status_code == 429:
                            logger.warning("JSearch rate limit hit.")
                            break
                        if response.status_code != 200:
                            logger.error(f"JSearch HTTP {response.status_code}")
                            continue
                        data = response.json()
                        raw_jobs = data.get("data", [])
                        logger.info(f"JSearch returned {len(raw_jobs)} jobs for '{q}'")
                        for item in raw_jobs:
                            if len(results) >= limit:
                                break
                            title = item.get("job_title", "").strip()
                            company = item.get("employer_name", "Unknown").strip()
                            city = item.get("job_city") or ""
                            state = item.get("job_state") or ""
                            country = item.get("job_country") or "India"
                            location_str = ", ".join(filter(None, [city, state, country]))
                            description = item.get("job_description", "") or ""
                            apply_url = item.get("job_apply_link", "") or item.get("job_google_link", "")
                            is_remote = bool(item.get("job_is_remote", False))
                            job_publisher = item.get("job_publisher", "JSearch")
                            source_job_id = item.get("job_id", "") or hashlib.md5(f"{company}:{title}:{location_str}".encode()).hexdigest()[:12]
                            posted_ts = item.get("job_posted_at_timestamp")
                            try:
                                posted_at = datetime.fromtimestamp(int(posted_ts), tz=timezone.utc) if posted_ts else datetime.now(timezone.utc)
                            except Exception:
                                posted_at = datetime.now(timezone.utc)
                            highlights = item.get("job_highlights", {}) or {}
                            skills_raw = (highlights.get("Qualifications", []) or [])[:6]
                            salary_min = item.get("job_min_salary")
                            salary_max = item.get("job_max_salary")
                            salary_period = item.get("job_salary_period", "")
                            if salary_period and "year" in salary_period.lower():
                                if salary_min: salary_min = round(salary_min / 12)
                                if salary_max: salary_max = round(salary_max / 12)
                            content_hash = self._compute_hash(company, title, location_str)
                            results.append(NormalizedJob(
                                source_id=self.source_id, source_job_id=source_job_id,
                                title=title, company=company,
                                company_url=item.get("employer_website") or "",
                                location=location_str, is_remote=is_remote,
                                job_type=self._normalize_job_type(item.get("job_employment_type", "FULLTIME")),
                                experience_level=self._normalize_experience(title, description),
                                salary_min=salary_min, salary_max=salary_max,
                                currency=item.get("job_salary_currency", "INR") or "INR",
                                description=f"[Source: {job_publisher}]\n\n{description}",
                                skills_required=skills_raw, posted_at=posted_at,
                                application_url=apply_url, content_hash=content_hash,
                            ))
                    except Exception as e:
                        logger.warning(f"JSearch query '{q}' failed: {e}")
        except Exception as e:
            logger.error(f"JSearch collector error: {e}")

        logger.info(f"JSearch collector returning {len(results)} jobs.")
        return results[:limit]

    async def get_job_details(self, job_id: str) -> Optional[NormalizedJob]:
        return None

    async def health_check(self) -> bool:
        api_key = settings.RAPIDAPI_KEY
        if not api_key:
            return False
        try:
            headers = {"X-RapidAPI-Host": "jsearch.p.rapidapi.com", "X-RapidAPI-Key": api_key}
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.get(JSEARCH_BASE_URL, headers=headers, params={"query": "developer India", "page": "1", "num_pages": "1"})
                return resp.status_code == 200
        except Exception:
            return False


jsearch_collector = JSearchCollector()
