import pytest
from app.services.matching.scorer import DeterministicScorer
from app.services.matching.skill_normalizer import normalize_skill, match_skills_fuzzy, calculate_bm25_relevance
from app.services.matching.vector_similarity import cosine_similarity
from app.models.candidate_profile import CandidateProfile
from app.models.job_preference import JobPreference
from app.models.job import Job

def test_deterministic_scorer_weights():
    scorer = DeterministicScorer()

    profile = CandidateProfile(
        target_roles=["Backend Engineer", "Python Developer"],
        skills=["Python", "FastAPI", "PostgreSQL", "Docker", "AWS"],
        experience=[{"title": "Software Engineer", "company": "Tech Corp"}],
        total_experience_years=4.0,
        education=["B.Tech in Computer Science"],
        location="Bengaluru, India"
    )

    preference = JobPreference(
        target_roles=["Backend Engineer"],
        preferred_locations=["Bengaluru", "Remote"],
        remote_type="ANY",
        experience_level="MID",
        min_match_score=75
    )

    job = Job(
        source_id="bengaluru_india",
        title="Senior Backend Engineer (Python & FastAPI)",
        company="CloudScale Innovations",
        location="Bengaluru, India",
        is_remote=True,
        job_type="FULL_TIME",
        description="We are hiring a Python Backend Engineer with FastAPI, PostgreSQL, and AWS experience. Requires B.Tech or B.E. degree.",
        requirements=["Python", "FastAPI", "PostgreSQL", "Docker", "AWS"],
        url="https://example.com/job/1",
        content_hash="test_hash_101"
    )

    breakdown, matched, missing, classification, recommendation, reasoning = scorer.calculate_score(profile, preference, job)

    assert breakdown.total_score >= 70
    assert breakdown.technical_skill_score == 30.0  # 100% skill match (5/5)
    assert len(matched) == 5
    assert classification in ["EXCELLENT", "STRONG", "GOOD"]
    assert recommendation in ["APPLY_NOW", "APPLY", "CONSIDER"]

def test_skill_alias_normalizer():
    assert normalize_skill("ReactJS") == "react"
    assert normalize_skill("React.js") == "react"
    assert normalize_skill("Postgres") == "postgresql"
    assert normalize_skill("Node.js") == "node.js"
    assert normalize_skill("AWS") == "aws"

    cand_skills = ["ReactJS", "Node.js", "Postgres", "AWS"]
    job_skills = ["React.js", "NodeJS", "PostgreSQL", "Amazon Web Services"]

    matched, missing, ratio = match_skills_fuzzy(cand_skills, job_skills)
    assert ratio == 1.0
    assert len(matched) == 4
    assert len(missing) == 0

def test_vector_cosine_similarity():
    vec1 = [1.0, 0.0, 1.0, 0.0]
    vec2 = [1.0, 0.0, 1.0, 0.0]
    vec3 = [0.0, 1.0, 0.0, 1.0]

    assert cosine_similarity(vec1, vec2) == 1.0
    assert cosine_similarity(vec1, vec3) == 0.0

def test_bm25_text_relevance():
    query_skills = ["Python", "FastAPI", "React"]
    doc_text = "We are seeking a Python developer experienced in building web APIs using FastAPI framework."

    score = calculate_bm25_relevance(query_skills, doc_text)
    assert score > 0.0

def test_education_degree_evaluation():
    scorer = DeterministicScorer()

    profile = CandidateProfile(
        target_roles=["Software Engineer"],
        skills=["Python"],
        education=["B.Tech in Computer Engineering"],
        location="Bengaluru, India"
    )

    job_req_degree = Job(
        source_id="naukri",
        title="Software Engineer",
        company="Tech Company",
        location="Bengaluru, India",
        description="Looking for candidate with B.Tech or B.E. in Computer Science.",
        requirements=["Python"],
        url="https://example.com/job/2",
        content_hash="test_hash_102"
    )

    breakdown, _, _, _, _, _ = scorer.calculate_score(profile, None, job_req_degree)
    assert breakdown.education_score == 5.0
