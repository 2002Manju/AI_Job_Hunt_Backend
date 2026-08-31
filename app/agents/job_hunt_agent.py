import logging
import asyncio
from datetime import datetime, timezone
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

logger = logging.getLogger("ai_job_hunt_backend.agents.job_hunt")

class AutonomousJobDiscoveryAgent:
    """
    Autonomous Job Search Agent — Resume-Driven Autonomous Job Discovery Engine.
    Follows prompt specification:
    Read Resume -> Understand Candidate -> Build Profile -> Multi-Strategy Search Matrix (A-J)
    -> Search -> Verify -> Deduplicate -> Match -> Rank -> Autonomous Loop -> Notify.
    """

    async def run_daily_job_hunt(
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
            resumes = db.query(Resume).all()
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
                profile = await matching_engine.match_resume(resume.id, db)
                cand_profile_model = db.query(CandidateProfile).filter(CandidateProfile.resume_id == resume.id).first()

                if cand_profile_model:
                    search_profile = query_generator.build_candidate_search_profile(cand_profile_model)
                    query_matrix = query_generator.generate_query_matrix(search_profile)
                    logger.info(f"Candidate Search Profile generated: {search_profile.primary_roles} | {search_profile.preferred_locations}")
                    logger.info(f"Generated {len(query_matrix)} Multi-Strategy Search Queries (Strategies A-J).")

                # Step 2: Autonomous Ingestion Loop across live collectors
                ingest_res = await job_ingestion_service.ingest_all(db)
                total_jobs_fetched += ingest_res.get("total_fetched", 0)

                # Step 3: Run AI Matcher & Rank Openings
                match_res = await matching_engine.match_resume(resume.id, db)
                total_matches_generated += match_res.get("total_matches_persisted", 0)

                # Step 4: Dispatch High-Quality Matches (Score >= 70) to Telegram (Mixed Portal Selection, max 15 daily)
                if not dry_run:
                    all_high_matches = (
                        db.query(JobMatch)
                        .filter(JobMatch.resume_id == resume.id, JobMatch.overall_score >= 70.0)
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

                    # Round-robin selection up to 15 total daily alerts
                    selected_for_alert = []
                    bucket_keys = list(portal_buckets.keys())
                    while len(selected_for_alert) < 15 and any(portal_buckets.values()):
                        for k in bucket_keys:
                            if portal_buckets[k]:
                                selected_for_alert.append(portal_buckets[k].pop(0))
                                if len(selected_for_alert) >= 15:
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
                        except Exception as ne:
                            logger.warning(f"Failed to dispatch Telegram alert for '{job.title}': {ne}")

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
