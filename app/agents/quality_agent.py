from typing import Dict, Any
from app.models.job import Job

class JobQualityAgent:
    """Evaluates job posting authenticity and detects potential spam/scam indicators."""

    def evaluate_job_quality(self, job: Job) -> Dict[str, Any]:
        risk_flags = []

        desc_lower = (job.description or "").lower()
        title_lower = (job.title or "").lower()

        # Check suspicious keywords
        scam_keywords = ["wire transfer", "crypto payment", "telegram only", "no interview", "whatsapp only", "pay fee", "deposit required"]
        for kw in scam_keywords:
            if kw in desc_lower:
                risk_flags.append(f"Contains high-risk scam keyword: '{kw}'")

        # Check url domain
        url_lower = (job.url or "").lower()
        if not url_lower.startswith("http"):
            risk_flags.append("Invalid application link scheme")

        if not job.company or len(job.company.strip()) < 2:
            risk_flags.append("Missing employer company name")

        risk_level = "HIGH" if len(risk_flags) >= 2 else ("MEDIUM" if len(risk_flags) == 1 else "LOW")

        return {
            "job_id": job.id,
            "title": job.title,
            "company": job.company,
            "risk_level": risk_level,
            "quality_score": 100 - (len(risk_flags) * 35),
            "risk_flags": risk_flags
        }

job_quality_agent = JobQualityAgent()
