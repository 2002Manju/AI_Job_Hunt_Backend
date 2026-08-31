import logging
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

logger = logging.getLogger("ai_job_hunt_backend.matching.engine")

class MatchingEngine:
    async def match_resume(self, resume_id: str, db: Session) -> Dict[str, Any]:
        """Runs the 4-stage hybrid matcher for a specific candidate resume."""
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
                    location="Bengaluru, India"
                )
                db.add(profile)
                db.commit()
                db.refresh(profile)

        # Get job preference tagged to this resume or default
        preference = db.query(JobPreference).filter(
            JobPreference.user_id == resume.user_id,
            JobPreference.resume_id == resume_id
        ).first()

        if not preference:
            preference = db.query(JobPreference).filter(JobPreference.user_id == resume.user_id).first()

        excluded_comps = set(c.lower().strip() for s in [preference.excluded_companies if preference else []] for c in (s or []))
        excluded_locs = set(l.lower().strip() for s in [preference.excluded_locations if preference else []] for l in (s or []))

        all_jobs = db.query(Job).all()
        matched_count = 0
        skipped_excluded = 0

        for job in all_jobs:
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
            breakdown, matched_skills, missing_skills, classification, recommendation = (
                deterministic_scorer.calculate_score(profile, preference, job)
            )

            fit_reason = f"Fits {profile.target_roles[0] if profile.target_roles else 'target role'} profile with {len(matched_skills)} matched core technical skills in {job.location}."
            if matched_skills:
                fit_reason = f"Strong match for {', '.join(matched_skills[:3])} in {job.location}."

            # Stage 3: Upsert into job_matches table
            existing_match = db.query(JobMatch).filter(
                JobMatch.candidate_profile_id == profile.id,
                JobMatch.job_id == job.id
            ).first()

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

            # Stage 4: Auto-save matched job for candidate if fit is positive (score >= 60)
            if recommendation != "SKIP" and breakdown.total_score >= 60.0:
                existing_saved = db.query(SavedJob).filter(
                    SavedJob.user_id == resume.user_id,
                    SavedJob.job_id == job.id
                ).first()
                if not existing_saved:
                    db.add(SavedJob(
                        user_id=resume.user_id,
                        job_id=job.id,
                        status="saved"
                    ))

            matched_count += 1

        db.commit()

        return {
            "status": "success",
            "resume_id": resume_id,
            "resume_filename": resume.filename,
            "total_jobs_evaluated": len(all_jobs),
            "total_matches_persisted": matched_count,
            "skipped_excluded": skipped_excluded
        }

matching_engine = MatchingEngine()
