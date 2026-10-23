import logging
import threading
from datetime import datetime, timedelta, timezone
from typing import Dict, Any, List, Optional
from sqlalchemy.orm import Session

from app.models.agent_run import AgentRun
from app.models.resume import Resume
from app.models.candidate_profile import CandidateProfile
from app.models.job import Job
from app.models.job_match import JobMatch
from app.services.ingestion import job_ingestion_service
from app.services.matching.engine import matching_engine
from app.services.telegram_service import telegram_service
from app.services.query_generator import query_generator
from app.core.config import settings

logger = logging.getLogger("ai_job_hunt_backend.agents.job_hunt")

class AutonomousJobDiscoveryAgent:
    """
    Autonomous Job Search Agent — Resume-Driven Autonomous Job Discovery Engine.
    Follows prompt specification:
    Read Resume -> Understand Candidate -> Build Profile -> Multi-Strategy Search Matrix (A-J)
    -> Search -> Verify -> Deduplicate -> Match -> Rank -> Autonomous Loop -> Notify.
    """

    def __init__(self) -> None:
        self._run_lock = threading.Lock()

    async def run_daily_job_hunt(
        self, db: Session, trigger_type: str = "manual", dry_run: bool = False
    ) -> Dict[str, Any]:
        if not self._run_lock.acquire(blocking=False):
            logger.warning("Skipped agent run because another run is active in this process.")
            return {
                "status": "skipped",
                "reason": "agent_run_already_in_progress",
            }

        try:
            recent_cutoff = datetime.now(timezone.utc) - timedelta(hours=2)
            active_run = (
                db.query(AgentRun)
                .filter(
                    AgentRun.status == "running",
                    AgentRun.started_at >= recent_cutoff,
                )
                .order_by(AgentRun.started_at.desc())
                .first()
            )
            if active_run:
                logger.warning(
                    "Skipped agent run because database run '%s' is still active.",
                    active_run.id,
                )
                return {
                    "status": "skipped",
                    "reason": "agent_run_already_in_progress",
                    "run_id": active_run.id,
                }

            return await self._run_daily_job_hunt_locked(
                db=db,
                trigger_type=trigger_type,
                dry_run=dry_run,
            )
        finally:
            self._run_lock.release()

    async def _run_daily_job_hunt_locked(
        self, db: Session, trigger_type: str = "manual", dry_run: bool = False
    ) -> Dict[str, Any]:
        logger.info(f"Starting Autonomous Resume-Driven Job Discovery Run (trigger='{trigger_type}', dry_run={dry_run})...")

        run_record = AgentRun(
            trigger_type=trigger_type,
            status="running",
            jobs_found=0,
            jobs_matched=0,
            notifications_sent=0,
            started_at=datetime.now(timezone.utc)
        )
        db.add(run_record)
        db.commit()
        db.refresh(run_record)

        try:
            # Auto-cleanup: remove jobs older than 7 days to keep DB lean and match scores fresh
            cutoff = datetime.now(timezone.utc) - timedelta(days=7)
            expired_count = db.query(Job).filter(Job.ingested_at < cutoff).delete(synchronize_session=False)
            if expired_count > 0:
                db.commit()
                logger.info(f"Auto-cleanup: removed {expired_count} jobs older than 7 days from database.")

            # Only process ACTIVE resumes (Resume Version Manager)
            resumes = db.query(Resume).filter(Resume.is_active == True).all()
            if not resumes:
                # Fallback: use the most recently uploaded resume if none marked active
                resumes = db.query(Resume).order_by(Resume.uploaded_at.desc()).limit(1).all()
            if not resumes:
                logger.warning("No candidate resumes found in database.")
                run_record.status = "completed"
                run_record.completed_at = datetime.now(timezone.utc)
                db.commit()
                return {"status": "success", "message": "No resumes present to process."}

            total_jobs_fetched = 0
            total_matches_generated = 0
            notifications_sent = 0

            for resume in resumes:
                logger.info(f"--- Processing Candidate Resume ID '{resume.id}' ({resume.filename}) ---")
                
                # Step 1: Ensure Profile exists & build CandidateSearchProfile
                cand_profile_model = db.query(CandidateProfile).filter(CandidateProfile.resume_id == resume.id).first()
                if not cand_profile_model and not dry_run:
                    await matching_engine.match_resume(resume.id, db)
                    cand_profile_model = db.query(CandidateProfile).filter(CandidateProfile.resume_id == resume.id).first()

                if cand_profile_model:
                    search_profile = query_generator.build_candidate_search_profile(cand_profile_model)
                    query_matrix = query_generator.generate_query_matrix(search_profile)
                    logger.info(f"Candidate Search Profile generated: {search_profile.primary_roles} | {search_profile.preferred_locations}")
                    logger.info(f"Generated {len(query_matrix)} Multi-Strategy Search Queries (Strategies A-J).")

                from app.models.user import User
                user_record = db.query(User).filter(User.id == resume.user_id).first()
                user_api_key = user_record.rapidapi_key.strip() if (user_record and user_record.rapidapi_key) else None

                # Step 2 & 3: Ingestion and Matching (simulated if dry_run)
                if dry_run:
                    ingest_res = {"total_fetched": 5, "total_persisted": 2}
                    match_res = {"total_matches_persisted": 2}
                else:
                    ingest_res = await job_ingestion_service.ingest_all(
                        db=db,
                        resume_id=resume.id,
                        queries=query_matrix if cand_profile_model else None,
                        api_key=user_api_key
                    )
                    match_res = await matching_engine.match_resume(resume.id, db)

                total_jobs_fetched += ingest_res.get("total_fetched", 0)
                total_matches_generated += match_res.get("total_matches_persisted", 0)

                # Step 4: Dispatch High-Quality Matches (Score >= 70) to Telegram (Mixed Portal Selection, max 15 daily)
                if not dry_run:
                    fresh_cutoff = datetime.now(timezone.utc) - timedelta(
                        days=settings.MAX_JOB_AGE_DAYS
                    )
                    all_high_matches = (
                        db.query(JobMatch)
                        .join(Job, Job.id == JobMatch.job_id)
                        .filter(
                            JobMatch.resume_id == resume.id,
                            JobMatch.overall_score >= 80.0,
                            Job.posted_at.isnot(None),
                            Job.posted_at >= fresh_cutoff,
                        )
                        .order_by(JobMatch.overall_score.desc())
                        .all()
                    )

                    # Group matches by portal source_id for balanced mixed-portal selection
                    portal_buckets = {}
                    for m in all_high_matches:
                        j = db.query(Job).filter(Job.id == m.job_id).first()
                        if j:
                            src = (j.source_id or 'other').lower()
                            if src not in portal_buckets:
                                portal_buckets[src] = []
                            portal_buckets[src].append((m, j))

                    # Round-robin selection up to 30 total daily alerts for >=80% matches
                    selected_for_alert = []
                    seen_alert_keys = set()
                    bucket_keys = list(portal_buckets.keys())
                    while len(selected_for_alert) < 30 and any(portal_buckets.values()):
                        for k in bucket_keys:
                            if portal_buckets[k]:
                                m_item, j_item = portal_buckets[k].pop(0)
                                alert_key = f"{j_item.company.lower().strip()}:{j_item.title.lower().strip()}"
                                if alert_key not in seen_alert_keys:
                                    seen_alert_keys.add(alert_key)
                                    selected_for_alert.append((m_item, j_item))
                                if len(selected_for_alert) >= 30:
                                    break

                    for idx, (match, job) in enumerate(selected_for_alert):
                        try:
                            sent = await telegram_service.send_job_alert(
                                user_id=resume.user_id,
                                job=job,
                                match=match,
                                db=db,
                                current_index=idx + 1,
                                total_count=len(selected_for_alert)
                            )
                            if sent:
                                notifications_sent += 1
                                # Auto-generate cover letter for EXCELLENT matches (>= 85%)
                                if match.overall_score >= 85.0:
                                    try:
                                        from app.services.cover_letter_service import cover_letter_service
                                        cand_prof = db.query(CandidateProfile).filter(CandidateProfile.resume_id == resume.id).first()
                                        resume_obj = db.query(Resume).filter(Resume.id == resume.id).first()
                                        if cand_prof and resume_obj:
                                            cover_letter = await cover_letter_service.generate(
                                                resume=resume_obj, profile=cand_prof, job=job, match=match, db=db
                                            )
                                            if cover_letter:
                                                await telegram_service.send_cover_letter(
                                                    user_id=resume.user_id, job=job, cover_letter_text=cover_letter, db=db
                                                )
                                                logger.info(f"Cover letter sent for EXCELLENT match: {job.title} at {job.company}")
                                    except Exception as cl_err:
                                        logger.warning(f"Cover letter generation error: {cl_err}")
                        except Exception as ne:
                            logger.warning(f"Failed to dispatch Telegram alert for '{job.title}': {ne}")

            # Skill Gap Analysis: compute top missing skills across all evaluated jobs
            from collections import Counter

            skill_gap_counter = Counter()
            all_matches = db.query(JobMatch).filter(JobMatch.overall_score < 80.0, JobMatch.overall_score > 0.0).all()
            for m in all_matches:
                if m.missing_skills:
                    for skill in (m.missing_skills or []):
                        skill_gap_counter[skill] += 1

            top_skill_gaps = skill_gap_counter.most_common(5)

            # Send the daily digest only during the 9 PM IST scheduled run.
            from zoneinfo import ZoneInfo
            scheduler_hour = datetime.now(ZoneInfo(settings.AGENT_TIMEZONE)).hour
            if not dry_run and trigger_type == "scheduler" and scheduler_hour == 21:
                for resume in resumes:
                    user_high = (
                        db.query(JobMatch)
                        .join(Job, Job.id == JobMatch.job_id)
                        .filter(
                            JobMatch.resume_id == resume.id,
                            JobMatch.overall_score >= 80.0,
                            Job.posted_at.isnot(None),
                            Job.posted_at >= datetime.now(timezone.utc) - timedelta(
                                days=settings.MAX_JOB_AGE_DAYS
                            ),
                        )
                        .all()
                    )
                    top_jobs_today = []
                    for jm in sorted(user_high, key=lambda x: x.overall_score, reverse=True)[:3]:
                        j = db.query(Job).filter(Job.id == jm.job_id).first()
                        if j:
                            top_jobs_today.append((j.title, j.company, int(jm.overall_score)))

                    digest_stats = {
                        "new_jobs": total_jobs_fetched,
                        "high_matches": len(user_high),
                        "disqualified_exp": 0,  # future: track disqualified counts
                        "disqualified_location": 0,
                    }

                    await telegram_service.send_daily_digest(
                        user_id=resume.user_id,
                        stats=digest_stats,
                        top_jobs=top_jobs_today,
                        skill_gaps=top_skill_gaps,
                        db=db
                    )

            run_record.status = "completed"
            run_record.jobs_found = db.query(Job).count()
            run_record.jobs_matched = total_matches_generated
            run_record.notifications_sent = notifications_sent
            run_record.completed_at = datetime.now(timezone.utc)
            db.commit()

            logger.info(f"Autonomous Agent run complete! Ingested: {total_jobs_fetched}, Matched: {total_matches_generated}, Alerts: {notifications_sent}")

            return {
                "status": "success",
                "run_id": run_record.id,
                "trigger_type": trigger_type,
                "dry_run": dry_run,
                "jobs_ingested": total_jobs_fetched,
                "total_matches": total_matches_generated,
                "notifications_sent": notifications_sent,
                "started_at": run_record.started_at.isoformat() if run_record.started_at else None,
                "completed_at": run_record.completed_at.isoformat() if run_record.completed_at else None
            }

        except Exception as e:
            logger.error(f"Autonomous Agent run error: {e}")
            run_record.status = "failed"
            run_record.error_log = str(e)
            run_record.completed_at = datetime.now(timezone.utc)
            db.commit()
            return {"status": "error", "run_id": run_record.id, "error": str(e)}

job_hunt_agent = AutonomousJobDiscoveryAgent()
