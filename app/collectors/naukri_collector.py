import httpx
import hashlib
import logging
from typing import List, Optional

from app.collectors.base import AbstractJobSource
from app.schemas.job import NormalizedJob
from app.core.config import settings
from app.collectors.date_utils import parse_posted_at

logger = logging.getLogger("ai_job_hunt_backend.collectors.naukri")

NAUKRI_SCRAPER_URL = "https://naukri-jobs-scraper-api.p.rapidapi.com/jobs"


class NaukriJobCollector(AbstractJobSource):
    """
    Naukri Live Job Collector using Naukri Jobs Scraper RapidAPI endpoint.
    Pulls real-time Naukri India listings (Bengaluru, Pune, Hyderabad, Gurgaon, Mumbai, etc.).
    """

    @property
    def source_id(self) -> str:
        return "naukri"

    @property
    def source_name(self) -> str:
        return "Naukri Live (India)"

    def _compute_hash(self, company: str, title: str, location: str) -> str:
        comp_str = str(company or "company").strip().lower()
        title_str = str(title or "title").strip().lower()
        loc_str = str(location or "location").strip().lower()
        raw = f"{comp_str}:{title_str}:{loc_str}"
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

    async def search_jobs(
        self,
        query: Optional[str] = None,
        location: Optional[str] = None,
        limit: int = 20,
        api_key: Optional[str] = None
    ) -> List[NormalizedJob]:
        effective_key = api_key or settings.RAPIDAPI_KEY
        if not effective_key:
            logger.error("RapidAPI key not set. Naukri collector disabled.")
            return []

        headers = {
            "X-RapidAPI-Host": "naukri-jobs-scraper-api.p.rapidapi.com",
            "X-RapidAPI-Key": effective_key,
            "Content-Type": "application/json"
        }

        search_keyword = query or "software engineer"
        search_location = location or "Bengaluru"

        payload = {
            "keyword": search_keyword,
            "location": search_location,
            "maxItems": min(limit, 50)
        }

        results: List[NormalizedJob] = []

        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                logger.info(f"Fetching live Naukri jobs for keyword='{search_keyword}', location='{search_location}'...")
                response = await client.post(NAUKRI_SCRAPER_URL, headers=headers, json=payload)

                if response.status_code != 200:
                    logger.error(f"Naukri API error HTTP {response.status_code}: {response.text[:200]}")
                    return []

                res_json = response.json()
                jobs_data = res_json.get("data", {}).get("jobs", [])
                if not jobs_data:
                    logger.warning("No Naukri jobs found for this query.")
                    return []

                logger.info(f"Naukri API returned {len(jobs_data)} live jobs.")

                for item in jobs_data:
                    # Extract title
                    title_obj = item.get("title") or {}
                    raw_title = title_obj.get("text") if isinstance(title_obj, dict) else str(title_obj)
                    title = (raw_title or "Software Engineer").strip()

                    # Extract URLs
                    urls_obj = item.get("urls") or {}
                    apply_url = urls_obj.get("naukri") or urls_obj.get("apply") or "https://www.naukri.com"

                    # Extract company name from company object or URL slug
                    comp_obj = item.get("company") or {}
                    raw_comp = comp_obj.get("name") if isinstance(comp_obj, dict) else str(comp_obj)
                    company = (raw_comp or "").strip()
                    if not company:
                        # Fallback parsing company name from URL
                        import re
                        m = re.search(r'job-listings-.*?-([a-z0-9-]+)-\d+-\d+-years', apply_url)
                        if m:
                            company = " ".join([p.capitalize() for p in m.group(1).split("-")])
                        else:
                            company = "Naukri Verified Employer"

                    # Extract location (preserve empty string when missing; do not substitute search_location)
                    loc_obj = item.get("location") or {}
                    if isinstance(loc_obj, dict):
                        loc_str = (loc_obj.get("label") or loc_obj.get("text") or "").strip()
                    else:
                        loc_str = str(loc_obj).strip() if loc_obj else ""

                    # Description & Experience extraction
                    desc_obj = item.get("description") or {}
                    snippet = desc_obj.get("snippet", "") if isinstance(desc_obj, dict) else str(desc_obj)

                    import re
                    exp_text = ""
                    exp_obj = item.get("experience") or item.get("experienceText") or {}
                    if isinstance(exp_obj, dict):
                        exp_text = exp_obj.get("text") or exp_obj.get("label") or ""
                    elif exp_obj:
                        exp_text = str(exp_obj)

                    if not exp_text:
                        exp_m = re.search(r'(\d+)-to-(\d+)-years', apply_url)
                        if exp_m:
                            exp_text = f"{exp_m.group(1)}-{exp_m.group(2)} years experience"

                    source_job_id = str(item.get("id") or hashlib.md5(f"{company}:{title}:{apply_url}".encode()).hexdigest()[:12])
                    content_hash = self._compute_hash(company, title, loc_str)

                    is_remote = "remote" in loc_str.lower() or "work from home" in loc_str.lower() or "wfh" in loc_str.lower()

                    desc_full = f"[Required Experience: {exp_text if exp_text else 'Not Specified'}]\n[Source: Naukri.com]\n\n{snippet if snippet else title}"

                    normalized = NormalizedJob(
                        source_id=self.source_id,
                        source_job_id=source_job_id,
                        title=title,
                        company=company,
                        company_url=f"https://www.google.com/search?q={company}",
                        location=loc_str,
                        is_remote=is_remote,
                        job_type="FULL_TIME",
                        experience_level=self._normalize_experience(title, snippet),
                        salary_min=None,
                        salary_max=None,
                        currency="INR",
                        description=desc_full,
                        skills_required=[search_keyword, "Software Engineering"],
                        posted_at=parse_posted_at(
                            item.get("postedDate")
                            or item.get("posted_at")
                            or item.get("datePosted")
                            or item.get("createdAt")
                            or item.get("footerPlaceholderLabel")
                        ),
                        application_url=apply_url,
                        content_hash=content_hash
                    )
                    results.append(normalized)

        except Exception as e:
            logger.error(f"Naukri live collector exception: {e}")

        logger.info(f"Naukri collector returning {len(results)} normalized jobs.")
        return results

    async def get_job_details(self, job_id: str) -> Optional[NormalizedJob]:
        return None

    async def health_check(self) -> bool:
        api_key = settings.RAPIDAPI_KEY
        if not api_key:
            return False
        try:
            headers = {
                "X-RapidAPI-Host": "naukri-jobs-scraper-api.p.rapidapi.com",
                "X-RapidAPI-Key": api_key,
                "Content-Type": "application/json"
            }
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(
                    NAUKRI_SCRAPER_URL,
                    headers=headers,
                    json={"keyword": "developer", "location": "Bengaluru", "maxItems": 1}
                )
                return resp.status_code == 200
        except Exception:
            return False


naukri_job_collector = NaukriJobCollector()
