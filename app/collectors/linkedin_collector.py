import httpx
import hashlib
import logging
import re
from typing import List, Optional
from datetime import datetime, timezone

from app.collectors.base import AbstractJobSource
from app.schemas.job import NormalizedJob
from app.core.config import settings

logger = logging.getLogger("ai_job_hunt_backend.collectors.linkedin")

LINKEDIN_JOB_SEARCH_URL = "https://linkedin-job-search-api.p.rapidapi.com/active-jb"


class LinkedInJobCollector(AbstractJobSource):
    """
    LinkedIn Live Job Collector using Fantastic Jobs RapidAPI endpoint.
    Pulls real-time LinkedIn job listings across India with exact company, title, & direct URL parsing.
    """

    @property
    def source_id(self) -> str:
        return "linkedin"

    @property
    def source_name(self) -> str:
        return "LinkedIn Live (India)"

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

    def _extract_company_from_url(self, url: str) -> str:
        """Fallback to extract company name from LinkedIn job view URL slug."""
        match = re.search(r'/jobs/view/[^/]+-at-([a-z0-9-]+)-\d+', url)
        if match:
            slug = match.group(1)
            parts = [p.capitalize() for p in slug.split('-') if p]
            return " ".join(parts)
        return "LinkedIn Employer"

    async def search_jobs(
        self,
        query: Optional[str] = None,
        location: Optional[str] = None,
        limit: int = 20,
        api_key: Optional[str] = None
    ) -> List[NormalizedJob]:
        effective_key = api_key or settings.RAPIDAPI_KEY
        if not effective_key:
            logger.error("RapidAPI key not set. LinkedIn collector disabled.")
            return []

        headers = {
            "X-RapidAPI-Host": "linkedin-job-search-api.p.rapidapi.com",
            "X-RapidAPI-Key": effective_key
        }

        results: List[NormalizedJob] = []
        search_title = query or "Developer"
        search_loc = location or "India"

        params = {
            "time_frame": "24h",
            "limit": str(min(limit, 50)),
            "offset": "0",
            "description_format": "text",
            "title": search_title,
            "location": search_loc
        }

        try:
            async with httpx.AsyncClient(timeout=25.0) as client:
                logger.info(f"Fetching live LinkedIn jobs for title='{search_title}', location='{search_loc}'...")
                response = await client.get(LINKEDIN_JOB_SEARCH_URL, headers=headers, params=params)

                if response.status_code != 200:
                    logger.error(f"LinkedIn API error HTTP {response.status_code}: {response.text[:200]}")
                    return []

                raw_jobs = response.json()
                if not isinstance(raw_jobs, list):
                    logger.warning("LinkedIn API response format unexpected.")
                    return []

                logger.info(f"LinkedIn API returned {len(raw_jobs)} live jobs.")

                for item in raw_jobs:
                    title = (item.get("title") or "Software Engineer").strip()
                    apply_url = item.get("url") or item.get("apply_url") or "https://www.linkedin.com/jobs"
                    
                    company = (item.get("company") or "").strip()
                    if not company:
                        company = self._extract_company_from_url(apply_url)

                    loc_str = (item.get("location") or "").strip()
                    if not loc_str:
                        loc_str = search_loc

                    description = (item.get("description") or "").strip()
                    is_remote = "remote" in loc_str.lower() or "remote" in title.lower()

                    source_job_id = str(item.get("id") or hashlib.md5(f"{company}:{title}:{apply_url}".encode()).hexdigest()[:12])
                    content_hash = self._compute_hash(company, title, loc_str)

                    posted_date_str = item.get("date_posted") or item.get("date_created")
                    posted_at = datetime.now(timezone.utc)
                    if posted_date_str:
                        try:
                            posted_at = datetime.fromisoformat(posted_date_str.replace("Z", "+00:00"))
                        except Exception:
                            pass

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
                        description=f"[Source: LinkedIn]\n\n{description if description else title}",
                        skills_required=[search_title, "Software Engineering"],
                        posted_at=posted_at,
                        application_url=apply_url,
                        content_hash=content_hash
                    )
                    results.append(normalized)

        except Exception as e:
            logger.error(f"LinkedIn live collector exception: {e}")

        logger.info(f"LinkedIn collector returning {len(results)} normalized jobs.")
        return results

    async def get_job_details(self, job_id: str) -> Optional[NormalizedJob]:
        return None

    async def health_check(self) -> bool:
        api_key = settings.RAPIDAPI_KEY
        if not api_key:
            return False
        try:
            headers = {
                "X-RapidAPI-Host": "linkedin-job-search-api.p.rapidapi.com",
                "X-RapidAPI-Key": api_key
            }
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.get(
                    LINKEDIN_JOB_SEARCH_URL,
                    headers=headers,
                    params={"time_frame": "24h", "limit": "1", "title": "Engineer", "location": "India"}
                )
                return resp.status_code == 200
        except Exception:
            return False


linkedin_job_collector = LinkedInJobCollector()
