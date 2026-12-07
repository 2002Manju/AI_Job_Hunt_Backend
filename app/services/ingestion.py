import hashlib
import re
import logging
from typing import Dict, List, Any, Optional, Tuple
from sqlalchemy import func, inspect, tuple_
from sqlalchemy.orm import Session

from app.collectors.base import VerifiedCompanyTarget
from app.collectors.registry import job_source_registry
from app.models.company import Company
from app.models.job import Job
from app.models.candidate_profile import CandidateProfile
from app.models.job_preference import JobPreference
from app.schemas.job import NormalizedJob
from app.collectors.date_utils import is_fresh_posting
from app.core.config import settings
from app.services.company_discovery import _registrable_domain, detect_ats_from_url
from app.services.company_portal_registry import normalize_company_name
from app.services.location_engine import location_engine

_SHARED_BOARD_DOMAINS = {
    "greenhouse.io",
    "boards.greenhouse.io",
    "job-boards.greenhouse.io",
    "lever.co",
    "jobs.lever.co",
    "ashbyhq.com",
    "jobs.ashbyhq.com",
    "myworkdayjobs.com",
    "smartrecruiters.com",
    "linkedin.com",
    "indeed.com",
    "in.indeed.com",
    "naukri.com",
    "foundit.in",
    "remotive.com",
    "jobicy.com",
    "wellfound.com",
    "google.com",
}

_SOURCE_TO_ATS_PROVIDER = {
    "greenhouse_india": "greenhouse",
    "lever_india": "lever",
    "ashby": "ashby",
}

_REQUIRED_COMPANY_COLUMNS = {
    "id",
    "name",
    "normalized_name",
    "ats_provider",
    "ats_slug",
    "verification_status",
    "website_url",
    "careers_url",
}

logger = logging.getLogger("ai_job_hunt_backend.ingestion")

def _extract_skills_from_description(description: str, title: str) -> list:
    """
    Extracts technical skills from job description text using regex pattern matching.
    Returns a list of normalized skill names found in the text.
    """
    import re
    from app.services.matching.skill_normalizer import SKILL_ALIASES
    
    full_text = ((title or "") + " " + (description or "")).lower()
    found_skills = set()
    
    # Check each known skill alias against the full text
    for alias, canonical in SKILL_ALIASES.items():
        # Use word boundary matching to avoid partial matches
        pattern = r'\b' + re.escape(alias) + r'\b'
        if re.search(pattern, full_text):
            found_skills.add(canonical.title())
    
    # Additional common patterns not in aliases
    extra_patterns = [
        (r'\bsql\b', 'SQL'), (r'\bnosql\b', 'NoSQL'),
        (r'\belasticsearch\b', 'Elasticsearch'), (r'\bkafka\b', 'Kafka'),
        (r'\brabbitmq\b', 'RabbitMQ'), (r'\bnginx\b', 'Nginx'),
        (r'\blinux\b', 'Linux'), (r'\bjira\b', 'Jira'),
        (r'\bci/cd\b', 'CI/CD'), (r'\bcicd\b', 'CI/CD'),
        (r'\bjenkins\b', 'Jenkins'), (r'\bgithub actions\b', 'GitHub Actions'),
        (r'\bterraform\b', 'Terraform'), (r'\bansible\b', 'Ansible'),
        (r'\bcelery\b', 'Celery'), (r'\bpandas\b', 'Pandas'),
        (r'\bnumpy\b', 'NumPy'), (r'\bscikit-learn\b', 'Scikit-learn'),
        (r'\btensorflow\b', 'TensorFlow'), (r'\bpytorch\b', 'PyTorch'),
        (r'\blangchain\b', 'LangChain'), (r'\bopenai\b', 'OpenAI API'),
        (r'\bgemini\b', 'Gemini API'), (r'\bwebsocket\b', 'WebSocket'),
        (r'\bgrpc\b', 'gRPC'), (r'\boauth\b', 'OAuth'),
        (r'\bjwt\b', 'JWT'), (r'\bprisma\b', 'Prisma'),
        (r'\bdrizzle\b', 'Drizzle ORM'), (r'\bstripe\b', 'Stripe API'),
        (r'\btailwind\b', 'Tailwind CSS'), (r'\bsass\b', 'SCSS/SASS'),
        (r'\bwebpack\b', 'Webpack'), (r'\bvite\b', 'Vite'),
    ]
    for pattern, skill_name in extra_patterns:
        if re.search(pattern, full_text):
            found_skills.add(skill_name)
    
    return sorted(list(found_skills))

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

    def _inspect_schema_capabilities(self, db: Session) -> Tuple[bool, bool]:
        """Inspect database metadata safely before touching new tables or columns."""
        bind = db.get_bind()
        if bind is None:
            return False, False
        inspector = inspect(bind)
        has_companies = False
        if inspector.has_table("companies"):
            company_cols = {col["name"] for col in inspector.get_columns("companies")}
            has_companies = _REQUIRED_COMPANY_COLUMNS.issubset(company_cols)

        has_job_company_id = False
        if inspector.has_table("jobs"):
            job_cols = {col["name"] for col in inspector.get_columns("jobs")}
            has_job_company_id = "company_id" in job_cols

        return has_companies, has_job_company_id

    def _load_verified_companies(self, db: Session, has_companies: bool) -> List[Company]:
        if not has_companies:
            return []
        return (
            db.query(Company)
            .filter(Company.verification_status == "VERIFIED")
            .all()
        )

    def _resolve_verified_company_id(
        self,
        raw_job: NormalizedJob,
        verified_companies: List[Company],
    ) -> Optional[str]:
        """Confidently link a job to a VERIFIED company or return None when uncertain."""
        if not verified_companies:
            return None

        raw_norm_name = normalize_company_name(raw_job.company or "")
        raw_tokens = {t for t in raw_norm_name.split() if len(t) >= 2}

        def _names_compatible(company: Company) -> bool:
            if not raw_norm_name:
                return True
            if raw_norm_name == company.normalized_name:
                return True
            comp_tokens = {t for t in (company.normalized_name or "").split() if len(t) >= 2}
            return bool(raw_tokens & comp_tokens)

        # 1. Verified ATS slug + provider match
        url_provider, url_slug = detect_ats_from_url(raw_job.application_url)
        ats_provider = url_provider if url_provider != "unknown" else _SOURCE_TO_ATS_PROVIDER.get(raw_job.source_id, "unknown")
        ats_slug = url_slug or getattr(raw_job, "ats_slug", None)
        if ats_provider != "unknown" and ats_slug:
            slug_matches = [
                c
                for c in verified_companies
                if c.ats_provider == ats_provider and (c.ats_slug or "").lower() == ats_slug.lower()
            ]
            if len(slug_matches) == 1 and _names_compatible(slug_matches[0]):
                return slug_matches[0].id

        # 2. Official non-shared domain match
        for candidate_url in (raw_job.company_url, raw_job.application_url):
            dom = _registrable_domain(candidate_url)
            if not dom or any(shared in dom for shared in _SHARED_BOARD_DOMAINS):
                continue
            dom_matches = [
                c
                for c in verified_companies
                if dom in {
                    _registrable_domain(c.website_url),
                    _registrable_domain(c.careers_url),
                }
            ]
            if len(dom_matches) == 1 and _names_compatible(dom_matches[0]):
                return dom_matches[0].id

        # 3. Controlled exact normalized name fallback (only when strictly unique)
        if raw_norm_name:
            name_matches = [c for c in verified_companies if c.normalized_name == raw_norm_name]
            if len(name_matches) == 1:
                return name_matches[0].id

        return None

    async def ingest_from_source(
        self,
        source_id: str,
        db: Session,
        query: Optional[str] = None,
        location: Optional[str] = None,
        resume_id: Optional[str] = None,
        api_key: Optional[str] = None
    ) -> Dict[str, Any]:
        source = self.registry.get(source_id)
        if not source:
            raise ValueError(f"Job source '{source_id}' is not registered.")

        # Dynamically fetch Candidate Profile & Preference for Title, Location & Skills
        search_query = query
        search_location = location
        cand_profile = None

        if resume_id:
            cand_profile = db.query(CandidateProfile).filter(CandidateProfile.resume_id == resume_id).first()
        if not cand_profile:
            from app.models.resume import Resume
            active_res = db.query(Resume).filter(Resume.is_active == True).order_by(Resume.uploaded_at.desc()).first()
            if active_res:
                cand_profile = db.query(CandidateProfile).filter(CandidateProfile.resume_id == active_res.id).first()
        if not cand_profile:
            cand_profile = db.query(CandidateProfile).first()

        # Resolve candidate-specific RapidAPI key if not explicitly passed
        effective_api_key = api_key
        if not effective_api_key and cand_profile and cand_profile.user_id:
            from app.models.user import User
            u_obj = db.query(User).filter(User.id == cand_profile.user_id).first()
            if u_obj and u_obj.rapidapi_key:
                effective_api_key = u_obj.rapidapi_key.strip()

        cand_pref = None
        if cand_profile:
            cand_pref = db.query(JobPreference).filter(JobPreference.user_id == cand_profile.user_id).first()
        if not cand_pref:
            cand_pref = db.query(JobPreference).first()

        if not search_query:
            if cand_profile and cand_profile.skills:
                # Combine primary role + top skills from resume
                role_str = (cand_pref.target_roles[0] if cand_pref and cand_pref.target_roles else None) or (cand_profile.target_roles[0] if cand_profile.target_roles else "Full Stack Developer")
                skills_combo = " ".join(cand_profile.skills[:3])
                search_query = f"{role_str} {skills_combo}"
            elif cand_pref and cand_pref.target_roles:
                search_query = cand_pref.target_roles[0]
            elif cand_profile and cand_profile.target_roles:
                search_query = cand_profile.target_roles[0]
            else:
                search_query = "Full Stack Developer React Node.js"

        if not search_location:
            if cand_pref and cand_pref.preferred_locations:
                search_location = cand_pref.preferred_locations[0]
            elif cand_profile and cand_profile.location:
                search_location = cand_profile.location
            else:
                search_location = "Bengaluru"

        has_companies_schema, has_job_company_id = self._inspect_schema_capabilities(db)
        verified_companies = self._load_verified_companies(db, has_companies_schema)

        key_label = f" (using candidate personal RapidAPI key)" if effective_api_key else ""
        logger.info(f"Ingesting from '{source_id}' with strict Title/Skills='{search_query}', Location='{search_location}'{key_label}...")

        ats_provider = _SOURCE_TO_ATS_PROVIDER.get(source_id)
        if ats_provider and hasattr(source, "search_jobs_for_companies"):
            targets = [
                VerifiedCompanyTarget(
                    id=c.id,
                    name=c.name,
                    normalized_name=c.normalized_name,
                    ats_provider=c.ats_provider,
                    ats_slug=c.ats_slug,
                    website_url=c.website_url,
                    careers_url=c.careers_url,
                )
                for c in verified_companies
                if c.ats_provider == ats_provider and c.ats_slug
            ]
            raw_jobs = await source.search_jobs_for_companies(
                company_targets=targets,
                query=search_query,
                location=search_location,
                limit=50,
            )
        else:
            try:
                raw_jobs: List[NormalizedJob] = await source.search_jobs(
                    query=search_query,
                    location=search_location,
                    limit=50,
                    api_key=effective_api_key
                )
            except TypeError:
                raw_jobs = await source.search_jobs(
                    query=search_query,
                    location=search_location,
                    limit=50
                )
        
        fetched_count = len(raw_jobs)
        inserted_count = 0
        skipped_count = 0
        skipped_stale_count = 0
        skipped_excluded_location = 0

        # Query only rows that can duplicate this batch instead of loading the
        # entire jobs table into Python on every ingestion run.
        incoming_hashes = {
            raw_job.content_hash or compute_content_hash(raw_job)
            for raw_job in raw_jobs
        }
        incoming_external_ids = {
            raw_job.source_job_id for raw_job in raw_jobs if raw_job.source_job_id
        }
        incoming_fingerprints = {
            (
                (raw_job.company or '').lower().strip(),
                (raw_job.title or '').lower().strip(),
                (raw_job.location or '').lower().strip(),
            )
            for raw_job in raw_jobs
            if raw_job.company and raw_job.title
        }

        existing_hashes = {
            row[0] for row in db.query(Job.content_hash)
            .filter(Job.content_hash.in_(incoming_hashes)).all() if row[0]
        } if incoming_hashes else set()
        existing_external_ids = {
            row[0] for row in db.query(Job.external_id)
            .filter(Job.external_id.in_(incoming_external_ids)).all() if row[0]
        } if incoming_external_ids else set()
        existing_fingerprints = {
            ':'.join((str(value or '').lower().strip() for value in row))
            for row in db.query(Job.company, Job.title, Job.location)
            .filter(tuple_(
                func.lower(Job.company),
                func.lower(Job.title),
                func.lower(func.coalesce(Job.location, '')),
            ).in_(incoming_fingerprints)).all()
            if row[0] and row[1]
        } if incoming_fingerprints else set()

        new_job_models = []
        for raw_job in raw_jobs:
            if not is_fresh_posting(raw_job.posted_at, settings.MAX_JOB_AGE_DAYS):
                skipped_count += 1
                skipped_stale_count += 1
                continue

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
            if raw_job.salary_min is not None or raw_job.salary_max is not None:
                curr_prefix = f"{raw_job.currency} " if raw_job.currency else ""
                salary_str = f"{curr_prefix}{raw_job.salary_min or 0} - {raw_job.salary_max or 0}".strip()

            app_url = (raw_job.application_url or "").strip()
            if not app_url or "example.com" in app_url or "mock" in app_url:
                import re, urllib.parse
                clean_t = re.sub(r'[\(\)\[\]/@#\$%]', ' ', raw_job.title or "Software Engineer").strip()
                clean_c = re.sub(r'[\(\)\[\]/@#\$%]', ' ', raw_job.company or "Employer").strip()
                clean_l = re.sub(r'[\(\)\[\]/@#\$%]', ' ', raw_job.location or "").strip()
                
                # Use exact quotes around company and title so Google Jobs never suggests unrelated senior roles
                query_parts = f'"{clean_c}" "{clean_t}" jobs {clean_l}'.strip()
                encoded_q = urllib.parse.quote(query_parts)
                app_url = f"https://www.google.com/search?q={encoded_q}&ibp=htl;jobs"

            extracted = _extract_skills_from_description(raw_job.description or "", raw_job.title or "")
            requirements = extracted if extracted else (raw_job.skills_required or [])

            loc_eval = location_engine.evaluate(
                location=raw_job.location,
                title=raw_job.title,
                description=cleaned_desc,
                is_remote=raw_job.is_remote,
            )
            if loc_eval.location_eligibility == "EXCLUDED":
                skipped_count += 1
                skipped_excluded_location += 1
                continue

            effective_is_remote = (
                True if loc_eval.work_mode == "REMOTE"
                else (False if loc_eval.work_mode in ("HYBRID", "ONSITE") else bool(raw_job.is_remote))
            )

            resolved_company_id = (
                self._resolve_verified_company_id(raw_job, verified_companies)
                if has_job_company_id
                else None
            )

            job_kwargs: Dict[str, Any] = {
                "source_id": raw_job.source_id,
                "external_id": raw_job.source_job_id,
                "title": raw_job.title,
                "company": raw_job.company,
                "location": loc_eval.original_location,
                "is_remote": effective_is_remote,
                "work_mode": loc_eval.work_mode,
                "city": loc_eval.city,
                "state": loc_eval.state,
                "country": loc_eval.country,
                "remote_scope": loc_eval.remote_scope,
                "location_eligibility": loc_eval.location_eligibility,
                "location_priority": loc_eval.location_priority,
                "location_reason": loc_eval.location_reason,
                "job_type": raw_job.job_type or "FULL_TIME",
                "salary_range": salary_str,
                "description": cleaned_desc,
                "requirements": requirements,
                "url": app_url,
                "content_hash": content_hash,
                "posted_at": raw_job.posted_at,
            }
            if has_job_company_id:
                job_kwargs["company_id"] = resolved_company_id

            job_model = Job(**job_kwargs)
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
            "skipped_duplicates": skipped_count - skipped_stale_count - skipped_excluded_location,
            "skipped_stale_or_unknown": skipped_stale_count,
            "skipped_excluded_location": skipped_excluded_location,
        }

    async def ingest_all(
        self,
        db: Session,
        query: Optional[str] = None,
        location: Optional[str] = None,
        resume_id: Optional[str] = None,
        queries: Optional[List[Dict[str, Any]]] = None,
        api_key: Optional[str] = None
    ) -> Dict[str, Any]:
        results = []
        total_fetched = 0
        total_inserted = 0
        total_skipped = 0
        total_stale = 0

        active_sources = self.registry.get_all()

        # Build candidate skill queries from query matrix or fallback
        candidate_queries = []
        if queries:
            for q_item in queries[:4]:
                q_text = q_item.get("clean_query") or q_item.get("query")
                q_loc = q_item.get("location") or location
                if q_text:
                    candidate_queries.append((q_text, q_loc))
        elif query:
            candidate_queries.append((query, location))
        else:
            candidate_queries.append((None, location))

        source_items = list(active_sources.items())
        for idx, (source_id, source) in enumerate(source_items):
            # Rotate across skill clusters so every core stack from resume is searched
            q_text, q_loc = candidate_queries[idx % len(candidate_queries)]
            try:
                res = await self.ingest_from_source(
                    source_id=source_id,
                    db=db,
                    query=q_text,
                    location=q_loc,
                    resume_id=resume_id,
                    api_key=api_key
                )
                results.append(res)
                total_fetched += res["fetched"]
                total_inserted += res["inserted"]
                total_skipped += res["skipped_duplicates"]
                total_stale += res["skipped_stale_or_unknown"]
            except Exception as e:
                results.append({
                    "source_id": source_id,
                    "source_name": source.source_name,
                    "error": str(e),
                    "fetched": 0,
                    "inserted": 0,
                    "skipped_duplicates": 0,
                    "skipped_stale_or_unknown": 0,
                })

        return {
            "status": "success",
            "total_sources": len(active_sources),
            "total_fetched": total_fetched,
            "total_inserted": total_inserted,
            "total_skipped_duplicates": total_skipped,
            "total_skipped_stale_or_unknown": total_stale,
            "sources_detail": results
        }

job_ingestion_service = JobIngestionService()
