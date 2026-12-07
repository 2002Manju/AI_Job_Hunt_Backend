import re
from typing import List, Dict, Any, Tuple, Optional
from app.models.candidate_profile import CandidateProfile
from app.models.job_preference import JobPreference
from app.models.job import Job
from app.schemas.job_match import ScoreBreakdown
from app.services.matching.skill_normalizer import match_skills_fuzzy, calculate_bm25_relevance, normalize_skill_set
from app.services.matching.vector_similarity import cosine_similarity
from app.services.role_synonym_registry import get_role_synonyms, roles_are_synonymous
from app.services.location_engine import location_engine

class DeterministicScorer:
    """
    Improved Deterministic Match Scorer (0-100%) per AGENTS.md rules:
    - Technical Skill Match: 30%
    - Role Match: 20%
    - Experience Match: 20%
    - Seniority Match: 10%
    - Location Match: 10%
    - Domain Match: 5%
    - Education Match: 5%

    Enhancements:
    - Role Synonym Registry for semantic role expansion
    - Location Precision Tiers (Bengaluru > India Remote > Pan India)
    - Specific AI reasoning mentioning actual matched skill names
    - Company Blacklist disqualification / Priority Company bonus
    """

    def calculate_score(
        self,
        profile: CandidateProfile,
        preference: Optional[JobPreference],
        job: Job
    ) -> Tuple[ScoreBreakdown, List[str], List[str], str, str, str]:

        job_title_lower = (job.title or "").lower()
        job_company_lower = (job.company or "").lower()
        job_loc_lower = (job.location or "").lower()

        # --- COMPANY BLACKLIST CHECK ---
        excluded_companies = (preference.excluded_companies if preference and preference.excluded_companies else [])
        is_blacklisted = any(exc.lower().strip() in job_company_lower for exc in excluded_companies if exc)
        if is_blacklisted:
            breakdown = ScoreBreakdown(
                technical_skill_score=0.0, role_score=0.0, experience_score=0.0,
                seniority_score=0.0, location_score=0.0, domain_score=0.0,
                education_score=0.0, total_score=0
            )
            return breakdown, [], [], "POOR", "SKIP", "Company is blacklisted."

        # --- Role Match (20%) using Role Synonym Registry ---
        target_roles = (preference.target_roles if preference and preference.target_roles else profile.target_roles) or ["Software Engineer"]
        alt_titles = (preference.alternative_titles if preference else []) or []
        all_roles = list(set(target_roles + alt_titles))

        seniority_prefixes = (
            "senior ", "sr. ", "sr ", "junior ", "jr. ", "jr ",
            "lead ", "staff ", "principal ", "associate ", "entry level ", "entry-level "
        )
        expanded_role_set = set()
        for r in all_roles:
            r_clean = (r or "").lower().strip()
            if not r_clean:
                continue
            expanded_role_set.update(get_role_synonyms(r_clean))
            for prefix in seniority_prefixes:
                if r_clean.startswith(prefix):
                    base_role = r_clean[len(prefix):].strip()
                    if base_role:
                        expanded_role_set.update(get_role_synonyms(base_role))

        role_match_found = any(
            (r in job_title_lower or job_title_lower in r or roles_are_synonymous(r, job_title_lower))
            for r in expanded_role_set if r
        )

        # --- Non-matching unrelated title penalty (respects candidate's own target roles) ---
        unrelated_titles = [
            "telecaller", "tele-caller", "tele calling", "telecalling", "sales", "sales executive",
            "field sales", "bpo", "call center", "voice process", "non voice", "telemarketing",
            "insurance agent", "insurance advisor", "bde", "business development executive",
            "receptionist", "data entry", "delivery boy", "promoter", "collection executive",
            "assistant", "desk", "support", "copywriter", "accountant"
        ]
        candidate_role_context = " ".join(all_roles + (profile.skills or []) + [profile.summary or ""]).lower()
        is_unrelated_role = (
            not role_match_found
            and any(
                kw in job_title_lower and kw not in candidate_role_context
                for kw in unrelated_titles
            )
        )

        # --- LOCATION ELIGIBILITY & PRIORITY (10% weight preserved) ---
        loc_eval = location_engine.evaluate(
            location=job.location,
            title=job.title,
            description=job.description,
            is_remote=job.is_remote,
        )
        loc_score = loc_eval.location_score
        is_location_excluded = loc_eval.location_eligibility == "EXCLUDED"
        is_location_verification_required = loc_eval.location_eligibility == "LOCATION_VERIFICATION_REQUIRED"

        # --- Layer 1: Vector Semantic Similarity ---
        cand_embedding = getattr(profile, "vector_embedding", None)
        job_embedding = getattr(job, "vector_embedding", None)
        vector_sim = cosine_similarity(cand_embedding, job_embedding) if (cand_embedding and job_embedding) else None

        # --- Layer 2: Technical Skill Match (30%) ---
        candidate_skills = profile.skills or []
        job_skills = job.requirements or []

        if job_skills:
            matched_skills, missing_skills, skill_ratio = match_skills_fuzzy(candidate_skills, job_skills)
        else:
            desc_text_for_skills = (job.title or "") + " " + (job.description or "")
            bm25_score = calculate_bm25_relevance(candidate_skills, desc_text_for_skills)
            cand_norm = normalize_skill_set(candidate_skills)
            found_in_desc = [s.title() for s in candidate_skills if s.lower() in desc_text_for_skills.lower()]
            matched_skills = found_in_desc[:5]
            missing_skills = []
            desc_match_ratio = max(bm25_score, len(found_in_desc) / max(1, len(cand_norm))) if cand_norm else 0.0
            skill_ratio = min(1.0, desc_match_ratio)

        if vector_sim is not None and vector_sim > 0.0:
            effective_skill_ratio = (0.8 * skill_ratio) + (0.2 * vector_sim)
        else:
            effective_skill_ratio = skill_ratio

        tech_skill_score = round(effective_skill_ratio * 30.0, 1)

        if role_match_found:
            role_score = 20.0
        elif is_unrelated_role:
            role_score = 0.0
        else:
            role_score = 5.0

        # --- Experience Match (20%) & Seniority Gatekeeper ---
        cand_exp = profile.total_experience_years if (profile.total_experience_years is not None and profile.total_experience_years >= 0) else 1.0

        senior_title_keywords = ["senior", "sr.", "sr ", "lead", "staff", "principal", "architect", "manager", "head", "director", "vp"]
        is_senior_job_title = any(kw in job_title_lower for kw in senior_title_keywords)

        desc_text = (job.title or "") + " " + (job.description or "") + " " + (job.url or "")
        exp_matches = re.findall(r'(\d+)\s*(?:-|to)\s*(\d+)\s*(?:years?|yrs?)', desc_text.lower())
        if not exp_matches:
            exp_matches = re.findall(r'(\d+)\s*\+?\s*(?:years?|yrs?)', desc_text.lower())

        job_min_exp = 0.0
        if exp_matches:
            try:
                mins = [float(m[0]) for m in exp_matches if m[0]]
                if mins:
                    job_min_exp = min(mins)
            except Exception:
                job_min_exp = 0.0

        is_experience_mismatch = (
            (cand_exp < 3.0 and is_senior_job_title) or
            (job_min_exp >= 2.5 and cand_exp < 1.5) or
            (job_min_exp >= cand_exp + 1.5)
        )

        if is_experience_mismatch:
            exp_score = 0.0
            seniority_score = 0.0
        else:
            exp_score = 20.0
            seniority_score = 10.0

        # --- Domain Match (5%) ---
        domain_score = 0.0 if is_unrelated_role else 5.0

        # --- Education Evaluation (5%) ---
        education_score = 5.0
        cand_edu = profile.education or []
        desc_lower = desc_text.lower()
        degree_keywords = ["b.tech", "b.e", "btech", "be", "m.tech", "mtech", "mca", "b.s", "bs", "m.s", "ms", "bachelor", "master", "phd"]
        jd_requires_degree = any(dk in desc_lower for dk in degree_keywords)
        if jd_requires_degree and cand_edu:
            cand_edu_text = " ".join([str(e).lower() for e in cand_edu])
            has_degree_match = any(dk in cand_edu_text for dk in degree_keywords)
            education_score = 5.0 if has_degree_match else 3.0
        elif cand_edu:
            education_score = 5.0
        else:
            education_score = 4.0

        # --- DISQUALIFICATION CHECK ---
        if is_location_excluded or is_unrelated_role or is_experience_mismatch or (len(matched_skills) == 0 and not role_match_found):
            total = 0
            classification = "POOR"
            recommendation = "SKIP"
            exp_score = 0.0
            seniority_score = 0.0
        else:
            total = int(round(
                tech_skill_score + role_score + exp_score + seniority_score + loc_score + domain_score + education_score
            ))

            # Priority Company bonus (+5) — bump up dream companies
            priority_companies = getattr(preference, "priority_companies", []) or []
            is_priority = any(pc.lower().strip() in job_company_lower for pc in priority_companies if pc)
            if is_priority:
                total = min(100, total + 5)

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

            if is_location_verification_required and recommendation in ("APPLY_NOW", "APPLY"):
                recommendation = "CONSIDER"

        # --- SPECIFIC AI REASONING (not generic) ---
        if is_location_excluded:
            reasoning = loc_eval.location_reason
        elif is_experience_mismatch:
            reasoning = f"Experience mismatch: requires {job_min_exp:.0f}+ yrs, candidate has {cand_exp:.1f} yrs."
        elif matched_skills:
            skills_mentioned = ", ".join(matched_skills[:4])
            loc_label = loc_eval.city or job.location or "specified location"
            reasoning = f"Strong match for {skills_mentioned} in {loc_label}."
        elif role_match_found:
            reasoning = f"Role title matches target profile for {job.title} in {loc_eval.city or job.location or 'specified location'}."
        else:
            reasoning = f"Partial match for {job.title} at {job.company}."

        if is_location_verification_required and not is_location_excluded:
            reasoning = f"[Location Verification Required] {loc_eval.location_reason} {reasoning}"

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

        return breakdown, matched_skills, missing_skills, classification, recommendation, reasoning

deterministic_scorer = DeterministicScorer()
