from typing import Dict, Any, List
from sqlalchemy.orm import Session
from app.models.saved_job import SavedJob
from app.models.application import Application
from app.models.job import Job

class PreferenceLearningService:
    """Analyzes candidate interactions (saved/applied jobs) to refine match weightings."""

    def analyze_candidate_interactions(self, user_id: str, db: Session) -> Dict[str, Any]:
        saved_records = db.query(SavedJob).filter(SavedJob.user_id == user_id).all()
        applied_records = db.query(Application).filter(Application.user_id == user_id).all()

        frequent_companies = {}
        frequent_skills = {}

        for rec in saved_records + applied_records:
            job = db.query(Job).filter(Job.id == rec.job_id).first()
            if job:
                comp = job.company
                frequent_companies[comp] = frequent_companies.get(comp, 0) + 1
                for req in (job.requirements or []):
                    frequent_skills[req] = frequent_skills.get(req, 0) + 1

        top_skills = sorted(frequent_skills.items(), key=lambda x: x[1], reverse=True)[:5]
        top_comps = sorted(frequent_companies.items(), key=lambda x: x[1], reverse=True)[:3]

        return {
            "user_id": user_id,
            "total_saved": len(saved_records),
            "total_applied": len(applied_records),
            "top_preferred_skills": [s[0] for s in top_skills],
            "top_preferred_companies": [c[0] for c in top_comps],
            "confidence_score": 0.85 if (len(saved_records) + len(applied_records)) > 3 else 0.40
        }

preference_learning_service = PreferenceLearningService()
