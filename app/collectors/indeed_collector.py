import httpx
import hashlib
import logging
import re
from typing import List, Optional

from app.collectors.base import AbstractJobSource
from app.schemas.job import NormalizedJob
from app.core.config import settings
from app.collectors.date_utils import parse_posted_at

logger = logging.getLogger("ai_job_hunt_backend.collectors.indeed")

INDEED_SCRAPER_URL = "https://indeed-scraper-api.p.rapidapi.com/api/job"


class IndeedJobCollector(AbstractJobSource):
    """
    Indeed Live Job Collector using Indeed Scraper RapidAPI endpoint.
    Pulls real-time Indeed job listings for India (Bengaluru, Pune, Hyderabad, Gurgaon, etc.).
    """

    @property
    def source_id(self) -> str:
        return "indeed"

    @property
    def source_name(self) -> str:
        return "Indeed Live (India)"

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
            return str(val.get("name") or val.get("label") or val.get("text") or default).strip()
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
            logger.error("RAPIDAPI_KEY not set. Indeed collector disabled.")
            return []

        headers = {
            "X-RapidAPI-Host": "indeed-scraper-api.p.rapidapi.com",
            "X-RapidAPI-Key": effective_key,
            "Content-Type": "application/json"
        }

        search_query = query or "Software Developer"
        search_location = location or "Bengaluru"

        payload = {
            "scraper": {
                "maxRows": min(limit, 20),
                "query": search_query,
                "location": search_location,
                "country": "in",
                "fromDays": "2"
            }
        }

        results: List[NormalizedJob] = []

        try:
            async with httpx.AsyncClient(timeout=35.0) as client:
                logger.info(f"Fetching live Indeed jobs for query='{search_query}', location='{search_location}'...")
                response = await client.post(INDEED_SCRAPER_URL, headers=headers, json=payload)

                if response.status_code not in (200, 201):
                    logger.error(f"Indeed API error HTTP {response.status_code}: {response.text[:200]}")
                    return []

                res_json = response.json()
                jobs_data = res_json.get("returnvalue", {}).get("data", [])
                if not jobs_data:
                    logger.warning("No Indeed jobs found for this query.")
                    return []

                logger.info(f"Indeed API returned {len(jobs_data)} live jobs.")

                for item in jobs_data:
                    title = self._safe_str(item.get("title"), "Software Developer")
                    company = self._safe_str(item.get("company") or item.get("companyName"), "Indeed Verified Employer")
                    loc_str = self._safe_str(item.get("location"), search_location)

                    job_key = self._safe_str(item.get("jobKey"))
                    apply_url = item.get("viewJobUrl") or (f"https://in.indeed.com/viewjob?jk={job_key}" if job_key else "https://in.indeed.com")

                    desc_html = item.get("descriptionHtml") or item.get("snippet") or ""
                    clean_desc = re.sub(r'<[^>]+>', ' ', str(desc_html)).strip()

                    is_remote = "remote" in loc_str.lower() or "work from home" in loc_str.lower()

                    source_job_id = str(job_key or hashlib.md5(f"{company}:{title}:{apply_url}".encode()).hexdigest()[:12])
                    content_hash = self._compute_hash(company, title, loc_str)

                    normalized = NormalizedJob(
                        source_id=self.source_id,
                        source_job_id=source_job_id,
                        title=title,
                        company=company if company else "Indeed Verified Employer",
                        company_url=f"https://www.google.com/search?q={company}",
                        location=loc_str if loc_str else search_location,
                        is_remote=is_remote,
                        job_type="FULL_TIME",
                        experience_level=self._normalize_experience(title, clean_desc),
                        salary_min=None,
                        salary_max=None,
                        currency="INR",
                        description=f"[Source: Indeed India]\n\n{clean_desc[:1000] if clean_desc else title}",
                        skills_required=[search_query, "Software Engineering"],
                        posted_at=parse_posted_at(
                            item.get("datePosted")
                            or item.get("posted_at")
                            or item.get("pubDate")
                            or item.get("formattedRelativeTime")
                            or item.get("date")
                        ),
                        application_url=apply_url,
                        content_hash=content_hash
                    )
                    results.append(normalized)

        except Exception as e:
            logger.error(f"Indeed live collector exception: {e}")

        logger.info(f"Indeed collector returning {len(results)} normalized jobs.")
        return results

    async def get_job_details(self, job_id: str) -> Optional[NormalizedJob]:
        return None

    async def health_check(self) -> bool:
        api_key = settings.RAPIDAPI_KEY
        if not api_key:
            return False
        try:
            headers = {
                "X-RapidAPI-Host": "indeed-scraper-api.p.rapidapi.com",
                "X-RapidAPI-Key": api_key,
                "Content-Type": "application/json"
            }
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(
                    INDEED_SCRAPER_URL,
                    headers=headers,
                    json={"scraper": {"maxRows": 1, "query": "developer", "location": "Bengaluru", "country": "in"}}
                )
                return resp.status_code in (200, 201)
        except Exception:
            return False


indeed_job_collector = IndeedJobCollector()
