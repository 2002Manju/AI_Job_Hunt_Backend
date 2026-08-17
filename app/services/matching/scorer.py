from typing import List, Dict, Any, Tuple, Optional
from app.models.candidate_profile import CandidateProfile
from app.models.job_preference import JobPreference
from app.models.job import Job
from app.schemas.job_match import ScoreBreakdown

class DeterministicScorer:
    """Computes deterministic match scores (0-100%) according to AGENTS.md rules:
    - Technical Skill Match: 30%
    - Role Match: 20%
    - Experience Match: 20%
    - Seniority Match: 10%
    - Location Match: 10%
    - Domain Match: 5%
    - Education Match: 5%
    """

    def calculate_score(
        self,
        profile: CandidateProfile,
        preference: Optional[JobPreference],
        job: Job
    ) -> Tuple[ScoreBreakdown, List[str], List[str], str, str]:
        
        # 1. Strict India Location Verification
        india_keywords = ["bengaluru", "bangalore", "india", "hyderabad", "pune", "gurgaon", "noida", "mumbai", "delhi", "chennai"]
        job_loc_lower = (job.location or "").lower()

        is_india_location = any(ik in job_loc_lower for ik in india_keywords)

        # Non-engineering / unrelated title penalty keywords
        unrelated_titles = [
            "assistant", "sales", "desk", "support", "copywriter", "writer", "designer",
            "recruiter", "hr", "marketing", "accountant", "deduplication", "data labeling",
            "receptionist", "medical", "field engineering manager", "customer service"
        ]
        job_title_lower = (job.title or "").lower()
        is_unrelated_role = any(kw in job_title_lower for kw in unrelated_titles)

        # Technical Skill Match (30%)
        candidate_skills = set(s.lower().strip() for s in (profile.skills or []))
        job_skills = set(s.lower().strip() for s in (job.requirements or []))
        
        matched_skills_set = candidate_skills.intersection(job_skills)
        missing_skills_set = job_skills.difference(candidate_skills)
        
        matched_skills = [s.title() for s in matched_skills_set]
        missing_skills = [s.title() for s in missing_skills_set]

        if job_skills:
            skill_ratio = len(matched_skills_set) / len(job_skills)
        else:
            desc_lower = (job.description or "").lower()
            found = [s for s in candidate_skills if s in desc_lower]
            skill_ratio = len(found) / max(1, len(candidate_skills)) if candidate_skills else 0.0
            matched_skills = [s.title() for s in found[:5]]

        tech_skill_score = round(skill_ratio * 30.0, 1)

        # Role Match (20%)
        target_roles = (preference.target_roles if preference and preference.target_roles else profile.target_roles) or ["Software Engineer"]
        alt_titles = (preference.alternative_titles if preference else []) or []
        all_roles = set(r.lower() for r in target_roles + alt_titles)

        role_match_found = any(r in job_title_lower or job_title_lower in r for r in all_roles if r)

        if role_match_found:
            role_score = 20.0
        elif is_unrelated_role:
            role_score = 0.0
        else:
            role_score = 5.0

        # Experience Match (20%)
        cand_exp = len(profile.experience or []) * 2.0 if profile.experience else 3.0
        exp_score = 20.0
        if "senior" in job_title_lower and cand_exp < 3:
            exp_score = 10.0
        elif "lead" in job_title_lower and cand_exp < 5:
            exp_score = 8.0
        elif "junior" in job_title_lower and cand_exp > 5:
            exp_score = 15.0

        # Seniority Match (10%)
        seniority_score = 10.0

        # Location Match (10%)
        loc_score = 10.0 if is_india_location else 0.0

        # Domain Match (5%)
        domain_score = 0.0 if is_unrelated_role else 5.0

        # Education Match (5%)
        education_score = 5.0

        # DISQUALIFICATION CHECKS: Force 0 score for non-India jobs OR 0 skill match OR unrelated non-tech titles
        if not is_india_location or is_unrelated_role or (len(matched_skills_set) == 0 and not role_match_found):
            total = 0
            classification = "POOR"
            recommendation = "SKIP"
        else:
            total = int(round(
                tech_skill_score + role_score + exp_score + seniority_score + loc_score + domain_score + education_score
            ))
            total = max(0, min(100, total))

            if total >= 85:
                classification = "EXCELLENT"
                recommendation = "APPLY_NOW"
            elif total >= 75:
                classification = "STRONG"
                recommendation = "APPLY"
            elif total >= 65:
                classification = "GOOD"
                recommendation = "CONSIDER"
            elif total >= 50:
                classification = "POSSIBLE"
                recommendation = "CONSIDER"
            else:
                classification = "POOR"
                recommendation = "SKIP"

        breakdown = ScoreBreakdown(
            technical_skill_score=tech_skill_score,
            role_score=role_score,
            experience_score=exp_score,
            seniority_score=seniority_score,
            location_score=loc_score,
            domain_score=domain_score,
            education_score=education_score,
            total_score=total
        )

        return breakdown, matched_skills, missing_skills, classification, recommendation

deterministic_scorer = DeterministicScorer()
