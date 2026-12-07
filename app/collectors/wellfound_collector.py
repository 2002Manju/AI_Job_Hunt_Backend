"""
Wellfound (AngelList Talent) Job Collector
Fetches startup jobs from Wellfound's public job search.
"""
import logging
import httpx
from typing import List, Optional
from bs4 import BeautifulSoup
import hashlib

from app.collectors.base import AbstractJobSource, probe_endpoint_health
from app.schemas.job import NormalizedJob
from app.collectors.date_utils import parse_posted_at
from app.services.location_engine import location_engine

logger = logging.getLogger("ai_job_hunt_backend.collectors.wellfound")


class WellfoundCollector(AbstractJobSource):
    """
    Collector for Wellfound (formerly AngelList Talent) startup jobs.
    Uses public job search URL scraping (no auth required for public listings).
    """
    BASE_URL = "https://wellfound.com/jobs"

    @property
    def source_id(self) -> str:
        return "wellfound"

    @property
    def source_name(self) -> str:
        return "Wellfound (AngelList Talent)"

    async def get_job_details(self, job_id: str) -> Optional[NormalizedJob]:
        return None

    async def health_check(self) -> bool:
        return await probe_endpoint_health(self.BASE_URL)

    async def search_jobs(
        self,
        query: Optional[str] = None,
        location: Optional[str] = None,
        limit: int = 25,
        api_key: Optional[str] = None,
    ) -> List[NormalizedJob]:
        jobs = []
        search_query = query or "Software Engineer"
        search_location = location or "Bengaluru"

        # Wellfound role slug mapping
        role_slugs = [
            "full-stack-engineer",
            "software-engineer",
            "frontend-engineer",
            "backend-engineer",
        ]

        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Accept": "application/json, text/html",
        }

        async with httpx.AsyncClient(timeout=20, follow_redirects=True) as client:
            for role_slug in role_slugs[:2]:
                try:
                    url = f"https://wellfound.com/role/r/{role_slug}"
                    response = await client.get(url, headers=headers)
                    if response.status_code != 200:
                        logger.warning(f"Wellfound fetch failed for {role_slug}: HTTP {response.status_code}")
                        continue

                    soup = BeautifulSoup(response.text, "html.parser")

                    # Parse job listings from page
                    job_cards = soup.select('[data-test="StartupResult"], .styles_component__Ue629, [class*="JobListing"]')
                    if not job_cards:
                        # Try generic card selectors
                        job_cards = soup.select('div[class*="card"], article, [class*="job-listing"]')

                    for card in job_cards[:limit // 2]:
                        try:
                            title_el = card.select_one('a[class*="role"], h2, h3, [class*="title"]')
                            company_el = card.select_one('[class*="company"], [class*="startup"]')
                            location_el = card.select_one('[class*="location"], [class*="remote"]')
                            link_el = card.select_one('a[href*="/jobs/"], a[href*="/role/"]')
                            date_el = card.select_one("time[datetime], time, [class*='posted']")

                            title = title_el.get_text(strip=True) if title_el else ""
                            company = company_el.get_text(strip=True) if company_el else ""
                            loc_str = location_el.get_text(strip=True) if location_el else ""
                            href = link_el.get("href", "") if link_el else ""
                            apply_url = f"https://wellfound.com{href}" if href.startswith("/") else href
                            if not title or not company or not apply_url:
                                continue

                            loc_eval = location_engine.evaluate(location=loc_str, title=title)
                            if loc_eval.location_eligibility == "EXCLUDED":
                                continue

                            content_hash = hashlib.md5(f"{company}:{title}:{loc_str}".encode()).hexdigest()[:12]

                            jobs.append(NormalizedJob(
                                source_id=self.source_id,
                                source_job_id=content_hash,
                                title=title,
                                company=company,
                                company_url="https://wellfound.com",
                                location=loc_str,
                                is_remote=(loc_eval.work_mode == "REMOTE"),
                                work_mode=loc_eval.work_mode,
                                city=loc_eval.city,
                                state=loc_eval.state,
                                country=loc_eval.country,
                                remote_scope=loc_eval.remote_scope,
                                location_eligibility=loc_eval.location_eligibility,
                                location_priority=loc_eval.location_priority,
                                location_reason=loc_eval.location_reason,
                                job_type="FULL_TIME",
                                experience_level=None,
                                salary_min=None,
                                salary_max=None,
                                currency=None,
                                description=f"[Source: Wellfound (AngelList Talent)]\n\n{title} at {company}.",
                                skills_required=[],
                                posted_at=parse_posted_at(
                                    date_el.get("datetime") if date_el and date_el.has_attr("datetime")
                                    else date_el.get_text(strip=True) if date_el else None
                                ),
                                application_url=apply_url,
                                content_hash=content_hash,
                            ))
                        except Exception as card_ex:
                            logger.debug(f"Wellfound card parse error: {card_ex}")
                            continue

                except Exception as ex:
                    logger.warning(f"Wellfound collector exception for {role_slug}: {ex}")
                    continue

        logger.info(f"Wellfound collector: fetched {len(jobs)} startup jobs.")
        return jobs
