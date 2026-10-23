"""
Lever India Job Source Collector

Fetches live job postings directly from official Lever company career board endpoints
specifically for Indian startups, scale-ups, mid-market tech companies, and tech firms.
"""

import httpx
from typing import List, Optional
import logging

from app.collectors.base import AbstractJobSource
from app.schemas.job import NormalizedJob
from app.collectors.date_utils import parse_posted_at

logger = logging.getLogger(__name__)

class LeverIndiaJobSource(AbstractJobSource):
    """
    Real-time JobSource that queries public Lever endpoints (`api.lever.co/v0/postings/{company}`)
    for tech companies of all sizes operating in Bengaluru, India and Remote India.
    """
    LEVER_COMPANIES = [
        "porter", "palantir", "atlassian", "zepto", "rapido", "navi", "mpl",
        "tekion", "cohesity", "flyhomes", "hotstar", "games24x7", "cleartrip"
    ]

    @property
    def source_id(self) -> str:
        return "lever_india"

    @property
    def source_name(self) -> str:
        return "Lever India & Bengaluru Career Boards (All Company Sizes)"

    async def search_jobs(self, query: Optional[str] = None, location: Optional[str] = None, limit: int = 50) -> List[NormalizedJob]:
        all_jobs: List[NormalizedJob] = []

        async with httpx.AsyncClient(timeout=10.0) as client:
            for company in self.LEVER_COMPANIES:
                if len(all_jobs) >= limit:
                    break
                url = f"https://api.lever.co/v0/postings/{company}?mode=json"
                try:
                    res = await client.get(url)
                    if res.status_code != 200:
                        continue
                    postings = res.json()
                    if not isinstance(postings, list):
                        continue

                    for item in postings:
                        categories = item.get("categories", {})
                        location_name = categories.get("location", "") or item.get("workplaceType", "") or ""
                        
                        # Normalize text for India / Bengaluru filtering
                        loc_lower = location_name.lower()
                        title = item.get("text", "")

                        # Include if location indicates India/Bengaluru/Remote
                        is_india = any(loc in loc_lower for loc in ["india", "bengaluru", "bangalore", "remote", "anywhere", "hyderabad", "pune", "mumbai"])
                        
                        if not is_india and loc_lower:
                            # Skip strictly non-India specific locations
                            if any(other in loc_lower for other in ["us", "uk", "london", "san francisco", "berlin", "tokyo"]):
                                continue

                        job_id = f"lever_{company}_{item.get('id')}"
                        apply_url = item.get("hostedUrl", "") or f"https://jobs.lever.co/{company}/{item.get('id')}"
                        
                        # Build plain text description
                        lists_text = ""
                        for lst in item.get("content", {}).get("lists", []):
                            lists_text += f"\n{lst.get('text', '')}: " + ", ".join(lst.get("content", []))

                        description = item.get("descriptionPlain", "") or lists_text or title

                        job = NormalizedJob(
                            source_id=self.source_id,
                            source_job_id=job_id,
                            title=title,
                            company=company.capitalize(),
                            location=location_name or "Bengaluru, India",
                            is_remote=any(r in loc_lower for r in ["remote", "anywhere", "work from home"]),
                            job_type="FULL_TIME",
                            description=description,
                            application_url=apply_url,
                            experience_level="MID",
                            posted_at=parse_posted_at(item.get("createdAt"))
                        )
                        all_jobs.append(job)

                except Exception as e:
                    logger.warning(f"Failed to fetch Lever jobs for company '{company}': {e}")
                    continue

        return all_jobs[:limit]

    async def get_job_details(self, job_id: str) -> Optional[NormalizedJob]:
        return None

    async def health_check(self) -> bool:
        return True

lever_india_job_source = LeverIndiaJobSource()
