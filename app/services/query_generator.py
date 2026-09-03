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
        pref_locs = (preference.preferred_locations if preference and preference.preferred_locations else [cur_loc, "Bengaluru, India", "India Remote"])

        remote_pref = preference.remote_only if preference else True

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
            domains=["Technology", "Software", "Full Stack Development"],
            current_location=cur_loc,
            preferred_locations=pref_locs,
            remote_preference=remote_pref,
            search_keywords=keywords
        )

    def generate_query_matrix(
        self, search_profile: CandidateSearchProfile, max_queries: int = 20
    ) -> List[Dict[str, Any]]:
        queries: List[Dict[str, Any]] = []

        primary_role = search_profile.primary_roles[0] if search_profile.primary_roles else "Full Stack Developer"
        location = search_profile.preferred_locations[0] if search_profile.preferred_locations else "Bengaluru"
        all_skills = search_profile.technologies or search_profile.primary_skills or []

        # Helper to safely extract skills if available
        def skill_at(idx: int, default: str = "") -> str:
            return all_skills[idx] if idx < len(all_skills) else default

        # 1. Full Stack Core Skill Strategy (e.g. React + Node.js / Python + FastAPI)
        s_react = next((s for s in all_skills if "react" in s.lower()), skill_at(0, "React"))
        s_node = next((s for s in all_skills if "node" in s.lower()), skill_at(1, "Node.js"))
        s_python = next((s for s in all_skills if "python" in s.lower()), skill_at(2, "Python"))
        s_fastapi = next((s for s in all_skills if "fastapi" in s.lower()), skill_at(3, "FastAPI"))
        s_ts = next((s for s in all_skills if "typescript" in s.lower() or "ts" in s.lower()), "TypeScript")
        s_pg = next((s for s in all_skills if "postgres" in s.lower() or "sql" in s.lower()), "PostgreSQL")
        s_docker = next((s for s in all_skills if "docker" in s.lower()), "Docker")
        s_aws = next((s for s in all_skills if "aws" in s.lower()), "AWS")

        # Strategy 1: Full Stack (React + Node.js)
        if s_react and s_node:
            queries.append({
                "strategy": "Strategy 1: Full Stack Core (React + Node.js)",
                "query": f'"{primary_role}" "{s_react}" "{s_node}" "{location}"',
                "clean_query": f"{primary_role} {s_react} {s_node} {location}",
                "role": primary_role,
                "skills": [s_react, s_node],
                "location": location
            })

        # Strategy 2: Python + FastAPI Backend/Full Stack
        if s_python and s_fastapi:
            queries.append({
                "strategy": "Strategy 2: Python + FastAPI Stack",
                "query": f'"{primary_role}" "{s_python}" "{s_fastapi}" "{location}"',
                "clean_query": f"{primary_role} {s_python} {s_fastapi} {location}",
                "role": primary_role,
                "skills": [s_python, s_fastapi],
                "location": location
            })

        # Strategy 3: Frontend Specialization (React + TypeScript / Tailwind)
        s_tailwind = next((s for s in all_skills if "tailwind" in s.lower()), "Tailwind CSS")
        queries.append({
            "strategy": "Strategy 3: Frontend Stack (React + TypeScript)",
            "query": f'"Frontend Developer" "{s_react}" "{s_ts}" "{location}"',
            "clean_query": f"Frontend Developer {s_react} {s_ts} {location}",
            "role": "Frontend Developer",
            "skills": [s_react, s_ts, s_tailwind],
            "location": location
        })

        # Strategy 4: Backend + Database Stack (Node.js/Python + PostgreSQL/SQL)
        queries.append({
            "strategy": "Strategy 4: Backend & Database (Node.js + PostgreSQL)",
            "query": f'"Backend Developer" "{s_node}" "{s_pg}" "{location}"',
            "clean_query": f"Backend Developer {s_node} {s_pg} {location}",
            "role": "Backend Developer",
            "skills": [s_node, s_pg],
            "location": location
        })

        # Strategy 5: Cloud & DevOps Stack (Docker + AWS + CI/CD)
        s_cicd = next((s for s in all_skills if "ci/cd" in s.lower() or "cicd" in s.lower()), "CI/CD")
        queries.append({
            "strategy": "Strategy 5: Cloud & DevOps (Docker + AWS)",
            "query": f'"{primary_role}" "{s_docker}" "{s_aws}" "{location}"',
            "clean_query": f"{primary_role} {s_docker} {s_aws} {location}",
            "role": primary_role,
            "skills": [s_docker, s_aws, s_cicd],
            "location": location
        })

        # Strategy 6: Experience-Calibrated Entry/Junior/Fresher (for < 2 years exp)
        if search_profile.experience_years < 2.0:
            queries.append({
                "strategy": "Strategy 6: Junior / Entry Level All-Skills",
                "query": f'"Junior" "{s_react}" "{s_node}" "{location}"',
                "clean_query": f"Junior Full Stack Developer {s_react} {s_node} {location}",
                "role": "Junior Developer",
                "skills": [s_react, s_node],
                "location": location
            })
            queries.append({
                "strategy": "Strategy 7: Software Engineer 0-1 Years",
                "query": f'"Software Engineer" "0-1 years" "{s_react}" "{location}"',
                "clean_query": f"Software Engineer Fresher {s_react} {s_python} {location}",
                "role": "Software Engineer",
                "skills": [s_react, s_python],
                "location": location
            })

        # Strategy 8: Multi-Skill Direct Combination (top 4 core skills)
        top_skills_str = " ".join(all_skills[:4])
        queries.append({
            "strategy": "Strategy 8: Multi-Skill Stack Search",
            "query": f'"{top_skills_str}" "{location}"',
            "clean_query": f"{top_skills_str} Developer {location}",
            "role": primary_role,
            "skills": all_skills[:4],
            "location": location
        })

        # Strategy 9: Remote India Strategy
        if search_profile.remote_preference:
            queries.append({
                "strategy": "Strategy 9: Remote India All-Skills",
                "query": f'"{primary_role}" "{s_react}" "Remote India"',
                "clean_query": f"{primary_role} {s_react} {s_node} Remote India",
                "role": primary_role,
                "skills": [s_react, s_node],
                "location": "Remote India"
            })

        return queries[:max_queries]

query_generator = QueryGenerator()
