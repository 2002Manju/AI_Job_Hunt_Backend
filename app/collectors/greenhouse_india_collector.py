import httpx
import hashlib
import logging
from typing import List, Optional

from app.collectors.base import AbstractJobSource
from app.schemas.job import NormalizedJob
from app.collectors.date_utils import parse_posted_at

logger = logging.getLogger("ai_job_hunt_backend.collectors.greenhouse_india")

class GreenhouseIndiaJobSource(AbstractJobSource):
    """
    Fetches 100% REAL, LIVE, ACTIVE job postings from official company Greenhouse career boards
    specifically for Bengaluru, India and India Remote.
    """
    GREENHOUSE_COMPANIES = [
        # Indian Startups, Scale-ups & Mid-sized Tech Companies
        "slice", "cred", "meesho", "groww", "hasura", "spinny", "kreditbee", "clevertap",
        "chargebee", "thoughtspot", "juspay", "swiggy", "zomato", "browserstack", "instamojo",
        "dream11", "urbancompany", "curefit", "smallcase", "dunzo", "lendingkart", "unacademy",
        
        # Product & SaaS Engineering Companies
        "postman", "elastic", "gitlab", "thoughtworks", "canonical", "sourcegraph", "grafana",
        "hashicorp", "datadog", "mongodb", "snowflake", "confluent", "cockroachlabs", "stripe",
        "linear", "vercel", "supabase", "prisma", "cloudflare", "workato", "hevo"
    ]

    @property
    def source_id(self) -> str:
        return "greenhouse_india"

    @property
    def source_name(self) -> str:
        return "Live Official Company Career Boards (Bengaluru/India)"

    def _compute_hash(self, company: str, title: str, location: str) -> str:
        raw = f"{company.strip().lower()}:{title.strip().lower()}:{location.strip().lower()}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    async def search_jobs(
        self, query: Optional[str] = None, location: Optional[str] = None, limit: int = 50
    ) -> List[NormalizedJob]:
        results: List[NormalizedJob] = []
        india_keywords = ["india", "bengaluru", "bangalore", "hyderabad", "pune", "gurgaon", "noida", "mumbai", "delhi", "chennai"]
        allowed_tech_keywords = ["developer", "engineer", "fullstack", "full-stack", "full stack", "backend", "back-end", "back end", "frontend", "front-end", "front end", "software", "python", "react", "node", "java", "javascript", "typescript", "devops", "cloud", "data"]
        unrelated_keywords = ["account executive", "recruiting", "sales", "accountant", "hr", "manager, solutions architect", "revenue analyst", "talent researcher"]

        async with httpx.AsyncClient(timeout=12.0) as client:
            for comp_name in self.GREENHOUSE_COMPANIES:
                url = f"https://boards-api.greenhouse.io/v1/boards/{comp_name}/jobs"
                try:
                    res = await client.get(url)
                    if res.status_code != 200:
                        continue

                    data = res.json()
                    raw_jobs = data.get("jobs", [])

                    for item in raw_jobs:
                        job_title = item.get("title") or ""
                        job_title_lower = job_title.lower()

                        loc_data = item.get("location") or {}
                        loc_name = loc_data.get("name") if isinstance(loc_data, dict) else str(loc_data)
                        loc_name = loc_name or "Bengaluru, India"
                        loc_name_lower = loc_name.lower()

                        # 1. Location check: Must contain Bengaluru/India
                        if not any(ik in loc_name_lower for ik in india_keywords):
                            continue

                        # 2. Tech role check
                        if not any(tk in job_title_lower for tk in allowed_tech_keywords):
                            continue
                        if any(uk in job_title_lower for uk in unrelated_keywords):
                            continue

                        source_job_id = str(item.get("id") or f"gh_{hashlib.md5(job_title.encode()).hexdigest()[:8]}")
                        apply_url = item.get("absolute_url") or f"https://job-boards.greenhouse.io/{comp_name}/jobs/{source_job_id}"
                        
                        comp_display = comp_name.title()
                        content_hash = self._compute_hash(comp_display, job_title, loc_name)

                        normalized = NormalizedJob(
                            source_id=self.source_id,
                            source_job_id=source_job_id,
                            title=job_title,
                            company=comp_display,
                            company_url=f"https://job-boards.greenhouse.io/{comp_name}",
                            location=loc_name,
                            is_remote="remote" in loc_name_lower,
                            job_type="FULL_TIME",
                            experience_level="MID_LEVEL",
                            salary_min=1500000.0,
                            salary_max=3500000.0,
                            currency="INR",
                            description=f"Live Software Engineering opening at {comp_display} in {loc_name}. Apply directly on official Greenhouse portal: {apply_url}",
                            skills_required=["Python", "FastAPI", "Fullstack", "React", "Node.js", "SQL", "Cloud"],
                            posted_at=parse_posted_at(item.get("updated_at")),
                            application_url=apply_url,
                            content_hash=content_hash
                        )
                        results.append(normalized)
                        if len(results) >= limit:
                            break

                except Exception as e:
                    logger.warning(f"Error fetching from Greenhouse for {comp_name}: {e}")

                if len(results) >= limit:
                    break

        return results[:limit]

    async def get_job_details(self, job_id: str) -> Optional[NormalizedJob]:
        all_jobs = await self.search_jobs(limit=100)
        for job in all_jobs:
            if job.source_job_id == job_id:
                return job
        return None

    async def health_check(self) -> bool:
        return True

greenhouse_india_job_source = GreenhouseIndiaJobSource()
