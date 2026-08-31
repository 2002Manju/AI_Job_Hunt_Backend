import logging
from sqlalchemy.orm import Session
from typing import Optional

from app.services.ai_service import ai_service
from app.models.resume import Resume
from app.models.candidate_profile import CandidateProfile
from app.models.user import User
from app.schemas.candidate_profile import CandidateProfileExtraction

logger = logging.getLogger("ai_job_hunt_backend.resume_agent")

SYSTEM_INSTRUCTION = """
You are an expert AI Resume Analyst and Executive Recruiter.
Your task is to analyze raw resume text and extract a highly structured Candidate Profile.

CRITICAL GUIDELINES:
1. CONFIRMED SKILLS: List only technologies, tools, languages, and frameworks explicitly mentioned in the text.
2. INFERRED SKILLS: List skills logically demonstrated by projects or roles but not explicitly named in the skills section.
3. PREVENT HALLUCINATION: Never invent companies, degrees, or years of experience not supported by the document.
4. TARGET ROLES: Infer 3-5 realistic target job titles that match the candidate's career level and skill set.
5. TOTAL EXPERIENCE YEARS: Calculate the candidate's total professional experience in years by summing up non-overlapping work experience durations from start_date to end_date (or present). Return this as a decimal number (e.g., 2.5 for 2 years 6 months). If dates are ambiguous, make a conservative estimate based on number of roles.
"""

class ResumeAnalysisAgent:
    def __init__(self):
        self.ai_service = ai_service

    async def analyze_resume(self, resume: Resume, db: Session) -> CandidateProfile:
        logger.info(f"Analyzing resume ID '{resume.id}' ({resume.filename}) using AI Agent...")

        prompt = f"""
Please analyze the following raw resume text and extract the candidate profile:

--- RESUME TEXT START ---
{resume.raw_text}
--- RESUME TEXT END ---
"""

        # Call AI Provider for structured JSON extraction
        extraction: CandidateProfileExtraction = await self.ai_service.generate_structured(
            prompt=prompt,
            response_schema=CandidateProfileExtraction,
            system_instruction=SYSTEM_INSTRUCTION
        )

        # Merge confirmed & inferred skills for database storage
        combined_skills = list(dict.fromkeys(extraction.confirmed_skills + extraction.inferred_skills))

        # Create vector embedding of summary + skills for semantic job matching
        embedding_text = f"{extraction.summary or ''} {' '.join(combined_skills)} {' '.join(extraction.target_roles)}"
        vector_embedding = await self.ai_service.create_embedding(embedding_text)

        # Convert experience and education to dicts for JSON storage
        experience_dict = [exp.model_dump() for exp in extraction.experience]
        education_dict = [edu.model_dump() for edu in extraction.education]

        # Check if candidate profile already exists for this user
        existing_profile = db.query(CandidateProfile).filter(CandidateProfile.user_id == resume.user_id).first()

        if existing_profile:
            existing_profile.resume_id = resume.id
            existing_profile.full_name = extraction.full_name or existing_profile.full_name
            existing_profile.email = extraction.email or existing_profile.email
            existing_profile.phone = extraction.phone or existing_profile.phone
            existing_profile.location = extraction.location or existing_profile.location
            existing_profile.summary = extraction.summary or existing_profile.summary
            existing_profile.skills = combined_skills
            existing_profile.experience = experience_dict
            existing_profile.education = education_dict
            existing_profile.target_roles = extraction.target_roles
            existing_profile.total_experience_years = extraction.total_experience_years
            existing_profile.vector_embedding = vector_embedding
            db.commit()
            db.refresh(existing_profile)
            profile = existing_profile
        else:
            profile = CandidateProfile(
                user_id=resume.user_id,
                resume_id=resume.id,
                full_name=extraction.full_name,
                email=extraction.email,
                phone=extraction.phone,
                location=extraction.location,
                summary=extraction.summary,
                skills=combined_skills,
                experience=experience_dict,
                education=education_dict,
                target_roles=extraction.target_roles,
                total_experience_years=extraction.total_experience_years,
                vector_embedding=vector_embedding
            )
            db.add(profile)
            db.commit()
            db.refresh(profile)

        logger.info(f"Successfully created/updated CandidateProfile ID '{profile.id}' for User '{resume.user_id}'")
        return profile

resume_agent = ResumeAnalysisAgent()
