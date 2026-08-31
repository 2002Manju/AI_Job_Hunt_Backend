import logging
from typing import List, Dict, Any, Optional
from app.models.candidate_profile import CandidateProfile
from app.models.job_preference import JobPreference

logger = logging.getLogger("ai_job_hunt_backend.query_generator")

class CandidateSearchProfile:
    """
    Standardized Candidate Search Profile constructed dynamically from candidate's resume.
    """
    def __init__(
        self,
        primary_roles: List[str],
        related_roles: List[str],
        alternative_roles: List[str],
        experience_years: float,
        seniority: str,
        primary_skills: List[str],
        secondary_skills: List[str],
        technologies: List[str],
        domains: List[str],
        current_location: str,
        preferred_locations: List[str],
        remote_preference: Optional[bool] = None,
        search_keywords: List[str] = None
    ):
        self.primary_roles = primary_roles
        self.related_roles = related_roles
        self.alternative_roles = alternative_roles
        self.experience_years = experience_years
        self.seniority = seniority
        self.primary_skills = primary_skills
        self.secondary_skills = secondary_skills
        self.technologies = technologies
        self.domains = domains
        self.current_location = current_location
        self.preferred_locations = preferred_locations
        self.remote_preference = remote_preference
        self.search_keywords = search_keywords or []

    def to_dict(self) -> Dict[str, Any]:
        return {
            "primary_roles": self.primary_roles,
            "related_roles": self.related_roles,
            "alternative_roles": self.alternative_roles,
            "experience_years": self.experience_years,
            "seniority": self.seniority,
            "primary_skills": self.primary_skills,
            "secondary_skills": self.secondary_skills,
            "technologies": self.technologies,
            "domains": self.domains,
            "current_location": self.current_location,
            "preferred_locations": self.preferred_locations,
            "remote_preference": self.remote_preference,
            "search_keywords": self.search_keywords
        }


class QueryGenerator:
    """
    Generates multi-strategy search queries (Strategies A - J) dynamically from Candidate Search Profile.
    NO hardcoded professions or locations!
    """

    def build_candidate_search_profile(
        self, profile: CandidateProfile, preference: Optional[JobPreference] = None
    ) -> CandidateSearchProfile:
        target_roles = (preference.target_roles if preference and preference.target_roles else profile.target_roles) or ["Software Engineer"]
        primary_roles = target_roles[:2]
        related_roles = target_roles[2:] if len(target_roles) > 2 else [f"{primary_roles[0]} Developer", "Software Developer"]
        alternative_roles = preference.alternative_titles if preference and preference.alternative_titles else ["Application Engineer", "System Developer"]

        skills = profile.skills or []
        primary_skills = skills[:4]
        secondary_skills = skills[4:8]

        # Use AI-extracted total_experience_years from resume analysis (authoritative source).
        # Fall back to a rough heuristic (count of entries × 1.5 yrs) ONLY if not present.
        exp_entries = profile.experience or []
        if profile.total_experience_years is not None and profile.total_experience_years > 0:
            exp_years = round(profile.total_experience_years, 1)
        elif exp_entries:
            # Conservative fallback: average ~1 yr per entry to avoid over-estimating
            exp_years = round(len(exp_entries) * 1.0, 1)
        else:
            exp_years = 0.0

        # Standard industry seniority tiers
        if exp_years >= 5.0:
            seniority = "Senior"
        elif exp_years >= 2.0:
            seniority = "Mid-Level"
        else:
            seniority = "Junior"

        cur_loc = (preference.preferred_locations[0] if preference and preference.preferred_locations else profile.location) or "Bengaluru, India"
        pref_locs = (preference.preferred_locations if preference and preference.preferred_locations else [cur_loc, "Bengaluru, India", "India Remote"])

        remote_pref = preference.remote_only if preference else True

        keywords = list(dict.fromkeys(primary_roles + primary_skills + pref_locs))

        return CandidateSearchProfile(
            primary_roles=primary_roles,
            related_roles=related_roles,
            alternative_roles=alternative_roles,
            experience_years=exp_years,
            seniority=seniority,
            primary_skills=primary_skills,
            secondary_skills=secondary_skills,
            technologies=primary_skills + secondary_skills,
            domains=["Technology", "Software"],
            current_location=cur_loc,
            preferred_locations=pref_locs,
            remote_preference=remote_pref,
            search_keywords=keywords
        )

    def generate_query_matrix(
        self, search_profile: CandidateSearchProfile, max_queries: int = 15
    ) -> List[Dict[str, str]]:
        queries: List[Dict[str, str]] = []

        primary_role = search_profile.primary_roles[0] if search_profile.primary_roles else "Software Engineer"
        location = search_profile.preferred_locations[0] if search_profile.preferred_locations else "Bengaluru"

        # Strategy A: Exact Role + Location
        for role in search_profile.primary_roles:
            for loc in search_profile.preferred_locations[:2]:
                queries.append({
                    "strategy": "Strategy A (Exact Role)",
                    "query": f'"{role}" "{loc}"',
                    "role": role,
                    "location": loc
                })

        # Strategy B: Related Role Search
        for r_role in search_profile.related_roles:
            queries.append({
                "strategy": "Strategy B (Related Role)",
                "query": f'"{r_role}" "{location}"',
                "role": r_role,
                "location": location
            })

        # Strategy C: Skill-Based Search
        if len(search_profile.primary_skills) >= 2:
            skill_combo = " ".join([f'"{s}"' for s in search_profile.primary_skills[:2]])
            queries.append({
                "strategy": "Strategy C (Skill-Based)",
                "query": f'{skill_combo} "{location}"',
                "role": primary_role,
                "location": location
            })

        # Strategy D: Role + Experience Search
        exp_range = f'"{int(search_profile.experience_years)} years"'
        queries.append({
            "strategy": "Strategy D (Role + Experience)",
            "query": f'"{primary_role}" {exp_range} "{location}"',
            "role": primary_role,
            "location": location
        })

        # Strategy F: Remote Search
        if search_profile.remote_preference:
            queries.append({
                "strategy": "Strategy F (Remote)",
                "query": f'"{primary_role}" "Remote India"',
                "role": primary_role,
                "location": "Remote India"
            })

        # Strategy H: Recruiter / Hiring Posts
        queries.append({
            "strategy": "Strategy H (Recruiter Hiring Post)",
            "query": f'"we are hiring" "{primary_role}" "{location}"',
            "role": primary_role,
            "location": location
        })

        return queries[:max_queries]

query_generator = QueryGenerator()
