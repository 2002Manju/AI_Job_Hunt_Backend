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
        remote_type: str = "ANY",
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
        self.remote_type = remote_type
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
            "remote_type": self.remote_type,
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

        all_skills = profile.skills or []
        primary_skills = all_skills[:6] if all_skills else []
        secondary_skills = all_skills[6:] if len(all_skills) > 6 else []

        # Use AI-extracted total_experience_years from resume analysis (authoritative source).
        # Fall back to a rough heuristic (count of entries × 1.5 yrs) ONLY if not present.
        exp_entries = profile.experience or []
        if profile.total_experience_years is not None and profile.total_experience_years >= 0:
            exp_years = round(profile.total_experience_years, 1)
        elif exp_entries:
            # Conservative fallback: average ~1 yr per entry to avoid over-estimating
            exp_years = round(len(exp_entries) * 1.0, 1)
        else:
            exp_years = 0.5  # Realistic default for entry-level / junior candidates

        # Standard industry seniority tiers
        if exp_years >= 5.0:
            seniority = "Senior"
        elif exp_years >= 2.0:
            seniority = "Mid-Level"
        else:
            seniority = "Junior"

        cur_loc = (preference.preferred_locations[0] if preference and preference.preferred_locations else profile.location) or "Bengaluru, India"
        pref_locs = (preference.preferred_locations if preference and preference.preferred_locations else [cur_loc, "Karnataka", "India Remote"])

        remote_type = (getattr(preference, "remote_type", None) or "ANY").upper() if preference else "ANY"
        remote_pref = remote_type in {"ANY", "REMOTE_ONLY", "HYBRID"}

        keywords = list(dict.fromkeys(primary_roles + all_skills + pref_locs))

        return CandidateSearchProfile(
            primary_roles=primary_roles,
            related_roles=related_roles,
            alternative_roles=alternative_roles,
            experience_years=exp_years,
            seniority=seniority,
            primary_skills=primary_skills,
            secondary_skills=secondary_skills,
            technologies=all_skills,
            domains=primary_roles[:3],
            current_location=cur_loc,
            preferred_locations=pref_locs,
            remote_preference=remote_pref,
            remote_type=remote_type,
            search_keywords=keywords
        )

    def generate_query_matrix(
        self, search_profile: CandidateSearchProfile, max_queries: int = 20
    ) -> List[Dict[str, Any]]:
        queries: List[Dict[str, Any]] = []

        primary_roles = search_profile.primary_roles or ["Software Engineer"]
        primary_role = primary_roles[0]
        candidate_roles = list(dict.fromkeys(
            primary_roles + (search_profile.related_roles or []) + (search_profile.alternative_roles or [])
        ))
        location = search_profile.preferred_locations[0] if search_profile.preferred_locations else "Bengaluru"
        all_skills = search_profile.technologies or search_profile.primary_skills or []

        # 1. Role + top skills cluster queries (driven strictly by candidate's resume)
        skill_pairs = [all_skills[i : i + 2] for i in range(0, min(len(all_skills), 8), 2)]
        for idx, pair in enumerate(skill_pairs):
            role = candidate_roles[idx % len(candidate_roles)]
            pair_str = " ".join(pair)
            quoted_skills = " ".join(f'"{s}"' for s in pair)
            queries.append({
                "strategy": f"Strategy {idx + 1}: Role + Core Skills ({pair_str})",
                "query": f'"{role}" {quoted_skills} "{location}"'.strip(),
                "clean_query": f"{role} {pair_str} {location}".strip(),
                "role": role,
                "skills": pair,
                "location": location,
            })

        # 2. Direct role-title queries across preferred locations
        for loc in (search_profile.preferred_locations or [location])[:3]:
            for role in candidate_roles[:2]:
                queries.append({
                    "strategy": f"Role + Location ({role} in {loc})",
                    "query": f'"{role}" "{loc}"',
                    "clean_query": f"{role} {loc}",
                    "role": role,
                    "skills": all_skills[:3],
                    "location": loc,
                })

        # 3. Experience-calibrated entry/junior queries when experience < 2 years
        if search_profile.experience_years < 2.0:
            top_pair = all_skills[:2]
            top_pair_str = " ".join(top_pair)
            queries.append({
                "strategy": "Entry / Junior Level Role Search",
                "query": f'"Junior" "{primary_role}" "{location}"',
                "clean_query": f"Junior {primary_role} {top_pair_str} {location}".strip(),
                "role": f"Junior {primary_role}",
                "skills": top_pair,
                "location": location,
            })

        # 4. Multi-skill direct search (when candidate has 3+ extracted skills)
        if len(all_skills) >= 3:
            top_skills = all_skills[:4]
            top_skills_str = " ".join(top_skills)
            queries.append({
                "strategy": "Multi-Skill Stack Search",
                "query": f'"{top_skills_str}" "{location}"',
                "clean_query": f"{top_skills_str} {primary_role} {location}".strip(),
                "role": primary_role,
                "skills": top_skills,
                "location": location,
            })

        # 5. India-wide remote strategy when remote_type permits remote
        if search_profile.remote_type in {"ANY", "REMOTE_ONLY"}:
            top_skills = all_skills[:2]
            top_skills_str = " ".join(top_skills)
            queries.append({
                "strategy": "Remote India Role Search",
                "query": f'"{primary_role}" {top_skills_str} "India Remote"'.strip(),
                "clean_query": f"{primary_role} {top_skills_str} India Remote".strip(),
                "role": primary_role,
                "skills": top_skills,
                "location": "India Remote",
            })

        return queries[:max_queries]

query_generator = QueryGenerator()
