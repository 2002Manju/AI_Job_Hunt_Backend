"""
Cover Letter Generator Service
Generates tailored AI cover letters when a job scores >= 85% (EXCELLENT).
"""
import logging
from typing import Optional
from sqlalchemy.orm import Session

from app.services.ai_service import ai_service
from app.models.job import Job
from app.models.job_match import JobMatch
from app.models.candidate_profile import CandidateProfile
from app.models.resume import Resume

logger = logging.getLogger("ai_job_hunt_backend.cover_letter")

COVER_LETTER_SYSTEM_PROMPT = """
You are an expert career coach and professional cover letter writer.
Your task is to write a concise, tailored 3-paragraph cover letter for a job application.

GUIDELINES:
1. Paragraph 1 (Opening): Express enthusiasm for the specific role and company. Mention 1-2 key matched skills.
2. Paragraph 2 (Body): Highlight 2-3 relevant projects or experiences from the candidate's resume that directly match the job requirements. Be specific.
3. Paragraph 3 (Closing): Express eagerness to contribute, invite for an interview, and sign off professionally.

RULES:
- Keep the total length under 250 words.
- Use the candidate's actual name.
- Mention the company name and job title naturally.
- Do NOT fabricate experience or companies not mentioned in the resume.
- Do NOT use generic filler phrases like 'I am writing to express my interest'.
- Use confident, direct, professional tone.
- Output ONLY the cover letter text. No subject line, no date, no address headers.
"""


class CoverLetterService:
    async def generate(
        self,
        resume: Resume,
        profile: CandidateProfile,
        job: Job,
        match: JobMatch,
        db: Session
    ) -> Optional[str]:
        """
        Generates a tailored cover letter for the given job match.
        Only called for jobs with overall_score >= 85 (EXCELLENT).
        Returns the cover letter text or None on failure.
        """
        matched_skills_str = ", ".join(match.matched_skills[:5]) if match.matched_skills else "relevant technical skills"

        prompt = f"""
Candidate Profile:
- Name: {profile.full_name or 'The Candidate'}
- Skills: {', '.join((profile.skills or [])[:12])}
- Experience: {profile.total_experience_years or 0} years
- Summary: {profile.summary or ''}
- Target Roles: {', '.join(profile.target_roles or [])}

Job Details:
- Title: {job.title}
- Company: {job.company}
- Location: {job.location}
- Description: {(job.description or '')[:800]}

Match Details:
- Match Score: {int(match.overall_score)}%
- Matched Skills: {matched_skills_str}
- Missing Skills: {', '.join(match.missing_skills[:3]) if match.missing_skills else 'None'}

Please write a tailored 3-paragraph cover letter for this candidate applying to this job.
"""

        try:
            result = await ai_service.generate_text(
                prompt=prompt,
                system_instruction=COVER_LETTER_SYSTEM_PROMPT
            )
            return result.strip() if result else None
        except Exception as e:
            logger.error(f"Cover letter generation failed for '{job.title}' at '{job.company}': {e}")
            return None


cover_letter_service = CoverLetterService()
