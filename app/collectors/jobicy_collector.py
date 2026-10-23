import httpx
import hashlib
import logging
from typing import List, Optional

from app.collectors.base import AbstractJobSource
from app.schemas.job import NormalizedJob
from app.collectors.date_utils import parse_posted_at

logger = logging.getLogger("ai_job_hunt_backend.collectors.jobicy")

class JobicyJobSource(AbstractJobSource):
    BASE_URL = "https://jobicy.com/api/v2/remote-jobs"

    @property
    def source_id(self) -> str:
        return "jobicy"

    @property
    def source_name(self) -> str:
        return "Jobicy Live Global Remote Jobs"

    def _compute_hash(self, company: str, title: str, location: str) -> str:
        raw = f"{company.strip().lower()}:{title.strip().lower()}:{location.strip().lower()}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    async def search_jobs(
        self, query: Optional[str] = None, location: Optional[str] = None, limit: int = 50
    ) -> List[NormalizedJob]:
        results: List[NormalizedJob] = []
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                params = {"count": str(limit), "industry": "engineering"}
                if query:
                    params["tag"] = query

                response = await client.get(self.BASE_URL, params=params)
                if response.status_code != 200:
                    logger.error(f"Jobicy API returned HTTP {response.status_code}")
                    return []

                data = response.json()
                raw_jobs = data.get("jobs", [])

                india_keywords = ["india", "bengaluru", "bangalore", "hyderabad", "pune", "gurgaon", "noida", "mumbai", "delhi", "chennai"]
                allowed_tech_keywords = ["developer", "engineer", "fullstack", "full-stack", "full stack", "backend", "back-end", "back end", "frontend", "front-end", "front end", "software", "python", "react", "node", "java", "javascript", "typescript", "devops", "cloud"]
                unrelated_keywords = ["assistant", "copywriter", "writer", "marketing", "sales", "desk", "support", "customer service", "recruiter", "hr", "designer", "labeling", "receptionist"]

                for item in raw_jobs[:limit]:
                    req_location = item.get("jobGeo") or ""
                    req_loc_lower = req_location.lower()
                    job_title = item.get("jobTitle") or ""
                    job_title_lower = job_title.lower()

                    # 1. STRICT LOCATION FILTER: Must explicitly match India or Bengaluru
                    if not any(ik in req_loc_lower for ik in india_keywords):
                        continue

                    # 2. STRICT TECH ROLE FILTER: Must be an engineering role
                    if not any(tk in job_title_lower for tk in allowed_tech_keywords):
                        continue
                    if any(uk in job_title_lower for uk in unrelated_keywords):
                        continue

                    comp_name = item.get("companyName", "Tech Employer")
                    desc = item.get("jobDescription", "")
                    source_job_id = str(item.get("id") or f"jobicy_{hashlib.md5(job_title.encode()).hexdigest()[:8]}")
                    apply_url = item.get("url") or f"https://jobicy.com/jobs/{source_job_id}"

                    raw_jt = item.get("jobType")
                    if isinstance(raw_jt, list):
                        raw_jt = raw_jt[0] if raw_jt else "FULL_TIME"
                    jt_str = str(raw_jt or "FULL_TIME").upper().replace("-", "_")

                    content_hash = self._compute_hash(comp_name, job_title, req_location)

                    normalized = NormalizedJob(
                        source_id=self.source_id,
                        source_job_id=source_job_id,
                        title=job_title,
                        company=comp_name,
                        company_url=item.get("companyUrl"),
                        location=req_location,
                        is_remote=True,
                        job_type=jt_str,
                        experience_level="MID_LEVEL",
                        salary_min=None,
                        salary_max=None,
                        currency="USD",
                        description=desc,
                        skills_required=["Software Engineering", "Fullstack", "Backend", "Frontend"],
                        posted_at=parse_posted_at(
                            item.get("pubDate") or item.get("publicationDate")
                        ),
                        application_url=apply_url,
                        content_hash=content_hash
                    )
                    results.append(normalized)

        except Exception as e:
            logger.error(f"Error fetching live jobs from Jobicy: {e}")

        return results

    async def get_job_details(self, job_id: str) -> Optional[NormalizedJob]:
        all_jobs = await self.search_jobs(limit=100)
        for job in all_jobs:
            if job.source_job_id == job_id:
                return job
        return None

    async def health_check(self) -> bool:
        return True

jobicy_job_source = JobicyJobSource()
