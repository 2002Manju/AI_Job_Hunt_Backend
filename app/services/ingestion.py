import hashlib
import re
import logging
from typing import Dict, List, Any, Optional
from sqlalchemy.orm import Session

from app.collectors.registry import job_source_registry
from app.models.job import Job
from app.models.candidate_profile import CandidateProfile
from app.models.job_preference import JobPreference
from app.schemas.job import NormalizedJob

logger = logging.getLogger("ai_job_hunt_backend.ingestion")

def clean_text_or_html(text: Optional[str]) -> str:
    """Strip raw HTML tags, excess whitespace, and normalize string content."""
    if not text:
        return ""
    clean = re.sub(r'<[^>]+>', ' ', text)
    clean = re.sub(r'\s+', ' ', clean).strip()
    return clean

def compute_content_hash(job: NormalizedJob) -> str:
    """Generate deterministic SHA-256 fingerprint for deduplication."""
    cleaned_desc = clean_text_or_html(job.description)
    raw_str = f"{job.company.lower().strip()}:{job.title.lower().strip()}:{cleaned_desc[:200].lower().strip()}:{job.location.lower().strip()}"
    return hashlib.sha256(raw_str.encode('utf-8')).hexdigest()

class JobIngestionService:
    def __init__(self):
        self.registry = job_source_registry

    async def ingest_from_source(
        self,
        source_id: str,
        db: Session,
        query: Optional[str] = None,
        location: Optional[str] = None
    ) -> Dict[str, Any]:
        source = self.registry.get(source_id)
        if not source:
            raise ValueError(f"Job source '{source_id}' is not registered.")

        # Dynamically fetch Candidate Profile & Preference for Title, Location & Skills
        search_query = query
        search_location = location

        if not search_query or not search_location:
            cand_profile = db.query(CandidateProfile).first()
            cand_pref = db.query(JobPreference).first()

            if cand_pref and cand_pref.target_roles:
                search_query = cand_pref.target_roles[0]
            elif cand_profile and cand_profile.target_roles:
                search_query = cand_profile.target_roles[0]
            elif cand_profile and cand_profile.skills:
                search_query = f"{cand_profile.skills[0]} Developer"
            else:
                search_query = "Software Engineer"

            if cand_pref and cand_pref.preferred_locations:
                search_location = cand_pref.preferred_locations[0]
            elif cand_profile and cand_profile.location:
                search_location = cand_profile.location
            else:
                search_location = "Bengaluru"

        logger.info(f"Ingesting from '{source_id}' with strict Title/Skill='{search_query}', Location='{search_location}'...")

        raw_jobs: List[NormalizedJob] = await source.search_jobs(
            query=search_query,
            location=search_location,
            limit=50
        )
        
        fetched_count = len(raw_jobs)
        inserted_count = 0
        skipped_count = 0

        existing_hashes = set(
            row[0] for row in db.query(Job.content_hash).all() if row[0]
        )
        existing_external_ids = set(
            row[0] for row in db.query(Job.external_id).all() if row[0]
        )
        existing_fingerprints = set(
            f"{(row.company or '').lower().strip()}:{(row.title or '').lower().strip()}:{(row.location or '').lower().strip()}"
            for row in db.query(Job.company, Job.title, Job.location).all()
            if row.company and row.title
        )

        new_job_models = []
        for raw_job in raw_jobs:
            content_hash = raw_job.content_hash or compute_content_hash(raw_job)
            fingerprint = f"{(raw_job.company or '').lower().strip()}:{(raw_job.title or '').lower().strip()}:{(raw_job.location or '').lower().strip()}"
            
            if (
                content_hash in existing_hashes or 
                (raw_job.source_job_id and raw_job.source_job_id in existing_external_ids) or
                fingerprint in existing_fingerprints
            ):
                skipped_count += 1
                continue

            cleaned_desc = clean_text_or_html(raw_job.description)

            salary_str = None
            if raw_job.salary_min or raw_job.salary_max:
                salary_str = f"{raw_job.currency} {raw_job.salary_min or 0} - {raw_job.salary_max or 0}"

            job_model = Job(
                source_id=raw_job.source_id,
                external_id=raw_job.source_job_id,
                title=raw_job.title,
                company=raw_job.company,
                location=raw_job.location,
                is_remote=raw_job.is_remote,
                job_type=raw_job.job_type or "FULL_TIME",
                salary_range=salary_str,
                description=cleaned_desc,
                requirements=raw_job.skills_required or [],
                url=raw_job.application_url,
                content_hash=content_hash,
                posted_at=raw_job.posted_at
            )
            new_job_models.append(job_model)
            existing_hashes.add(content_hash)
            if raw_job.source_job_id:
                existing_external_ids.add(raw_job.source_job_id)
            existing_fingerprints.add(fingerprint)
            inserted_count += 1

        if new_job_models:
            db.bulk_save_objects(new_job_models)
            db.commit()

        return {
            "source_id": source_id,
            "source_name": source.source_name,
            "fetched": fetched_count,
            "inserted": inserted_count,
            "skipped_duplicates": skipped_count
        }

    async def ingest_all(
        self,
        db: Session,
        query: Optional[str] = None,
        location: Optional[str] = None
    ) -> Dict[str, Any]:
        results = []
        total_fetched = 0
        total_inserted = 0
        total_skipped = 0

        active_sources = self.registry.get_all()
        for source_id, source in active_sources.items():
            try:
                res = await self.ingest_from_source(source_id, db, query=query, location=location)
                results.append(res)
                total_fetched += res["fetched"]
                total_inserted += res["inserted"]
                total_skipped += res["skipped_duplicates"]
            except Exception as e:
                results.append({
                    "source_id": source_id,
                    "source_name": source.source_name,
                    "error": str(e),
                    "fetched": 0,
                    "inserted": 0,
                    "skipped_duplicates": 0
                })

        return {
            "status": "success",
            "total_sources": len(active_sources),
            "total_fetched": total_fetched,
            "total_inserted": total_inserted,
            "total_skipped_duplicates": total_skipped,
            "sources_detail": results
        }

job_ingestion_service = JobIngestionService()
