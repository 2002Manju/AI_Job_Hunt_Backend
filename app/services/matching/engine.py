import asyncio
import logging
import weakref
from typing import List, Dict, Any, Optional
from sqlalchemy.orm import Session
from datetime import datetime, timezone

from app.models.resume import Resume
from app.models.candidate_profile import CandidateProfile
from app.models.job_preference import JobPreference
from app.models.job import Job
from app.models.job_match import JobMatch
from app.models.saved_job import SavedJob
from app.services.matching.scorer import deterministic_scorer
from app.agents.resume_agent import resume_agent
from app.collectors.date_utils import freshness_cutoff
from app.core.config import settings

logger = logging.getLogger("ai_job_hunt_backend.matching.engine")

class MatchingEngine:
    def __init__(self):
        self._loop_locks: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, Dict[str, asyncio.Lock]] = weakref.WeakKeyDictionary()

    def _get_resume_lock(self, resume_id: str) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        loop_locks = self._loop_locks.setdefault(loop, {})
        lock = loop_locks.get(resume_id)
        if lock is None:
            lock = asyncio.Lock()
            loop_locks[resume_id] = lock
        return lock

    def _resolve_preference(
        self,
        user_id: str,
        resume_id: str,
        db: Session,
        preset_name: Optional[str] = None,
    ) -> Optional[JobPreference]:
        if preset_name is not None:
            target_preset = preset_name.strip()
            if not target_preset:
                raise ValueError("Preference preset '' not found.")
            pref = db.query(JobPreference).filter(
                JobPreference.user_id == user_id,
                JobPreference.resume_id == resume_id,
                JobPreference.preset_name == target_preset,
            ).first()
            if not pref:
                pref = db.query(JobPreference).filter(
                    JobPreference.user_id == user_id,
                    JobPreference.resume_id.is_(None),
                    JobPreference.preset_name == target_preset,
                ).first()
            if not pref:
                raise ValueError(f"Preference preset '{target_preset}' not found.")
            return pref

        preference = db.query(JobPreference).filter(
            JobPreference.user_id == user_id,
            JobPreference.resume_id == resume_id,
            JobPreference.preset_name == "Default Strategy",
        ).first()
        if not preference:
            preference = db.query(JobPreference).filter(
                JobPreference.user_id == user_id,
                JobPreference.resume_id == resume_id,
            ).first()
        if not preference:
            preference = db.query(JobPreference).filter(
                JobPreference.user_id == user_id,
            ).first()
        return preference

    async def match_resume(
        self,
        resume_id: str,
        db: Session,
        preset_name: Optional[str] = None,
        only_unmatched: bool = False,
    ) -> Dict[str, Any]:
        """Runs the 4-stage hybrid matcher for a specific candidate resume."""
        async with self._get_resume_lock(resume_id):
            return await self._match_resume_locked(
                resume_id=resume_id,
                db=db,
                preset_name=preset_name,
                only_unmatched=only_unmatched,
            )

    async def _match_resume_locked(
        self,
        resume_id: str,
        db: Session,
        preset_name: Optional[str] = None,
        only_unmatched: bool = False,
    ) -> Dict[str, Any]:
        resume = db.query(Resume).filter(Resume.id == resume_id).first()
        if not resume:
            raise ValueError(f"Resume with ID '{resume_id}' not found.")

        profile = db.query(CandidateProfile).filter(CandidateProfile.resume_id == resume_id).first()
        if not profile:
            logger.info(f"Candidate profile missing for resume '{resume_id}'. Auto-analyzing with AI...")
            try:
                profile = await resume_agent.analyze_resume(resume=resume, db=db)
            except Exception as e:
                logger.warning(f"AI profile extraction failed for resume '{resume_id}': {e}. Using smart fallback profile...")
                text_lower = (resume.raw_text or "").lower()
                common_tech = ["Python", "FastAPI", "React", "Node.js", "Java", "JavaScript", "TypeScript", "SQL", "PostgreSQL", "AWS", "Docker", "Git", "REST API", "Fullstack", "Backend", "Frontend"]
                found_skills = [s for s in common_tech if s.lower() in text_lower] or ["Software Development", "Fullstack"]

                fallback_role = "Full Stack Engineer" if "full" in text_lower else ("Backend Engineer" if "backend" in text_lower else "Software Engineer")

                profile = CandidateProfile(
                    user_id=resume.user_id,
                    resume_id=resume.id,
                    full_name=resume.filename.replace("_", " ").split(".")[0],
                    summary=f"Candidate profile extracted from {resume.filename}",
                    skills=found_skills,
                    target_roles=[fallback_role, "Software Engineer"],
                    experience=[{"title": fallback_role, "company": "Experience"}],
                    location=None,
                )
                db.add(profile)
                db.commit()
                db.refresh(profile)

        preference = self._resolve_preference(
            user_id=resume.user_id,
            resume_id=resume_id,
            db=db,
            preset_name=preset_name,
        )

        excluded_comps = set(c.lower().strip() for s in [preference.excluded_companies if preference else []] for c in (s or []))
        excluded_locs = set(l.lower().strip() for s in [preference.excluded_locations if preference else []] for l in (s or []))

        # Stage 0: Bulk Preload Existing Matches & Saved Jobs to eliminate N+1 loop queries
        existing_matches = db.query(JobMatch).filter(
            (JobMatch.resume_id == resume_id) | (JobMatch.candidate_profile_id == profile.id)
        ).all()
        existing_matches_by_job_id: Dict[str, JobMatch] = {}
        for m in existing_matches:
            if m.job_id not in existing_matches_by_job_id:
                existing_matches_by_job_id[m.job_id] = m

        existing_saved_rows = db.query(SavedJob.job_id).filter(
            SavedJob.user_id == resume.user_id
        ).all()
        existing_saved_job_ids = set(r[0] for r in existing_saved_rows)

        jobs_query = db.query(Job).filter(
            Job.posted_at.isnot(None),
            Job.posted_at >= freshness_cutoff(settings.MAX_JOB_AGE_DAYS),
        )
        if only_unmatched and existing_matches_by_job_id:
            already_matched_subq = db.query(JobMatch.job_id).filter(
                (JobMatch.resume_id == resume_id) | (JobMatch.candidate_profile_id == profile.id),
                JobMatch.job_id.isnot(None),
            )
            jobs_query = jobs_query.filter(~Job.id.in_(already_matched_subq))

        all_jobs = jobs_query.all()
        matched_count = 0
        skipped_excluded = 0
        batch_size = 500
        seen_batch_job_ids = set()

        try:
            for i, job in enumerate(all_jobs, start=1):
                if job.id in seen_batch_job_ids:
                    continue
                seen_batch_job_ids.add(job.id)
                if only_unmatched and job.id in existing_matches_by_job_id:
                    continue

                # Stage 1: Pre-filter Excluded Companies & Locations
                job_comp_lower = (job.company or "").lower().strip()
                job_loc_lower = (job.location or "").lower().strip()

                if any(exc in job_comp_lower for exc in excluded_comps if exc):
                    skipped_excluded += 1
                    continue
                if any(exc in job_loc_lower for exc in excluded_locs if exc):
                    skipped_excluded += 1
                    continue

                # Stage 2: Deterministic Scoring Formula
                breakdown, matched_skills, missing_skills, classification, recommendation, fit_reason = (
                    deterministic_scorer.calculate_score(profile, preference, job)
                )

                # Stage 3: Upsert into job_matches table via in-memory dictionary lookup (O(1))
                existing_match = existing_matches_by_job_id.get(job.id)

                if existing_match:
                    existing_match.resume_id = resume_id
                    existing_match.overall_score = float(breakdown.total_score)
                    existing_match.skill_score = breakdown.technical_skill_score
                    existing_match.role_score = breakdown.role_score
                    existing_match.experience_score = breakdown.experience_score
                    existing_match.seniority_score = breakdown.seniority_score
                    existing_match.location_score = breakdown.location_score
                    existing_match.domain_score = breakdown.domain_score
                    existing_match.education_score = breakdown.education_score
                    existing_match.match_grade = classification
                    existing_match.recommendation = recommendation
                    existing_match.matched_skills = matched_skills
                    existing_match.missing_skills = missing_skills
                    existing_match.ai_reasoning = fit_reason
                else:
                    new_match = JobMatch(
                        candidate_profile_id=profile.id,
                        resume_id=resume_id,
                        job_id=job.id,
                        overall_score=float(breakdown.total_score),
                        skill_score=breakdown.technical_skill_score,
                        role_score=breakdown.role_score,
                        experience_score=breakdown.experience_score,
                        seniority_score=breakdown.seniority_score,
                        location_score=breakdown.location_score,
                        domain_score=breakdown.domain_score,
                        education_score=breakdown.education_score,
                        match_grade=classification,
                        recommendation=recommendation,
                        matched_skills=matched_skills,
                        missing_skills=missing_skills,
                        ai_reasoning=fit_reason
                    )
                    db.add(new_match)
                    existing_matches_by_job_id[job.id] = new_match

                # Stage 4: Auto-save matched job for candidate if fit is positive (score >= 60) via in-memory set (O(1))
                if recommendation != "SKIP" and breakdown.total_score >= 60.0:
                    if job.id not in existing_saved_job_ids:
                        new_saved = SavedJob(
                            user_id=resume.user_id,
                            job_id=job.id,
                            status="saved"
                        )
                        db.add(new_saved)
                        existing_saved_job_ids.add(job.id)

                matched_count += 1

                # Flush bounded batches periodically to prevent unbounded session memory on large job catalogs
                if i % batch_size == 0:
                    db.flush()

            db.commit()
        except Exception:
            db.rollback()
            raise

        return {
            "status": "success",
            "resume_id": resume_id,
            "resume_filename": resume.filename,
            "total_jobs_evaluated": len(all_jobs),
            "total_matches_persisted": matched_count,
            "skipped_excluded": skipped_excluded
        }

matching_engine = MatchingEngine()
