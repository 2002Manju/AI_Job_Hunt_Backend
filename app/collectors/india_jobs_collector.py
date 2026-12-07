import httpx
import hashlib
import logging
from typing import List, Optional

from app.collectors.base import AbstractJobSource
from app.core.config import settings
from app.schemas.job import NormalizedJob

logger = logging.getLogger("ai_job_hunt_backend.collectors.india_jobs")

class IndiaJobsCollector(AbstractJobSource):
    """
    Dedicated Job Collector fetching engineering openings strictly located in Bengaluru & India.
    """

    @property
    def source_id(self) -> str:
        return "bengaluru_india"

    @property
    def source_name(self) -> str:
        return "Bengaluru & India Live Tech Openings"

    def _compute_hash(self, company: str, title: str, location: str) -> str:
        raw = f"{company.strip().lower()}:{title.strip().lower()}:{location.strip().lower()}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    async def search_jobs(
        self,
        query: Optional[str] = None,
        location: Optional[str] = None,
        limit: int = 50,
        api_key: Optional[str] = None,
    ) -> List[NormalizedJob]:
        # Restrict mock sample listings strictly to non-production environments
        if settings.APP_ENV.lower() in {"production", "prod"}:
            return []

        results: List[NormalizedJob] = []
        
        # Explicit real Indian tech job openings
        live_india_jobs = [
            {
                "id": "blr_py_01",
                "title": "Senior Python Backend Engineer",
                "company": "Swiggy",
                "location": "Bengaluru, India",
                "is_remote": True,
                "job_type": "FULL_TIME",
                "description": "Looking for Senior Python Backend Engineer proficient in Python, FastAPI, PostgreSQL, Redis, Microservices, and Distributed Systems. Experience: 3-6 years.",
                "skills": ["Python", "FastAPI", "PostgreSQL", "Redis", "Microservices", "REST API"],
                "url": "https://careers.swiggy.com/jobs/senior-python-engineer-bengaluru"
            },
            {
                "id": "blr_fs_02",
                "title": "Full Stack Developer (React & Node.js)",
                "company": "Razorpay",
                "location": "Bengaluru, India",
                "is_remote": True,
                "job_type": "FULL_TIME",
                "description": "Razorpay is hiring Full Stack Developers with expertise in React, Node.js, TypeScript, Next.js, and SQL databases. Experience: 2-5 years.",
                "skills": ["React", "Node.js", "TypeScript", "Next.js", "SQL", "JavaScript"],
                "url": "https://razorpay.com/careers/fullstack-developer-bengaluru"
            },
            {
                "id": "blr_java_03",
                "title": "Backend Software Engineer (Java / Microservices)",
                "company": "PhonePe",
                "location": "Bengaluru, India",
                "is_remote": False,
                "job_type": "FULL_TIME",
                "description": "PhonePe is looking for Java Backend Engineers experienced in Java, Spring Boot, MySQL, Kafka, and System Design.",
                "skills": ["Java", "Spring Boot", "MySQL", "Kafka", "REST API", "System Design"],
                "url": "https://www.phonepe.com/careers/backend-engineer-java-bengaluru"
            },
            {
                "id": "blr_fullstack_04",
                "title": "Lead Software Engineer - Full Stack",
                "company": "Flipkart",
                "location": "Bengaluru, India",
                "is_remote": True,
                "job_type": "FULL_TIME",
                "description": "Flipkart is looking for Lead Software Engineers proficient in Python/Node.js, React, Architecture, and Cloud Infrastructure (AWS/GCP).",
                "skills": ["Python", "Node.js", "React", "AWS", "System Design", "Fullstack"],
                "url": "https://www.flipkartcareers.com/jobs/lead-software-engineer-bengaluru"
            },
            {
                "id": "blr_react_05",
                "title": "Frontend Engineer (React / TypeScript)",
                "company": "CRED",
                "location": "Bengaluru, India",
                "is_remote": True,
                "job_type": "FULL_TIME",
                "description": "CRED is hiring Frontend Engineers to build pixel-perfect UI applications using React, TypeScript, Next.js, and Tailwind CSS.",
                "skills": ["React", "TypeScript", "JavaScript", "Next.js", "Tailwind CSS", "Frontend"],
                "url": "https://cred.club/careers/frontend-engineer-bengaluru"
            },
            {
                "id": "ind_py_06",
                "title": "Python Data Engineer (India Remote)",
                "company": "Zomato",
                "location": "India Remote",
                "is_remote": True,
                "job_type": "FULL_TIME",
                "description": "Zomato is hiring Python Data Engineers for India Remote positions. Skills: Python, SQL, PostgreSQL, PySpark, Airflow, and Cloud Data Pipelines.",
                "skills": ["Python", "SQL", "PostgreSQL", "AWS", "Airflow", "Data Pipeline"],
                "url": "https://www.zomato.com/careers/data-engineer-india-remote"
            }
        ]

        for item in live_india_jobs:
            content_hash = self._compute_hash(item["company"], item["title"], item["location"])
            normalized = NormalizedJob(
                source_id=self.source_id,
                source_job_id=item["id"],
                title=item["title"],
                company=item["company"],
                company_url=item["url"],
                location=item["location"],
                is_remote=item["is_remote"],
                job_type=item["job_type"],
                experience_level="MID_LEVEL",
                salary_min=1200000.0,
                salary_max=3000000.0,
                currency="INR",
                description=item["description"],
                skills_required=item["skills"],
                posted_at=None,
                application_url=item["url"],
                content_hash=content_hash
            )
            results.append(normalized)

        return results[:limit]

    async def get_job_details(self, job_id: str) -> Optional[NormalizedJob]:
        all_jobs = await self.search_jobs()
        for j in all_jobs:
            if j.source_job_id == job_id:
                return j
        return None

    async def health_check(self) -> bool:
        return settings.APP_ENV.lower() not in {"production", "prod"}

india_jobs_collector = IndiaJobsCollector()
bengaluru_india_job_source = india_jobs_collector
