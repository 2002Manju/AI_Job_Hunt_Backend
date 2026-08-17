import pytest
from app.services.matching.scorer import DeterministicScorer
from app.models.candidate_profile import CandidateProfile
from app.models.job_preference import JobPreference
from app.models.job import Job

def test_deterministic_scorer_weights():
    scorer = DeterministicScorer()

    profile = CandidateProfile(
        target_roles=["Backend Engineer", "Python Developer"],
        skills=["Python", "FastAPI", "PostgreSQL", "Docker", "AWS"],
        experience=[{"title": "Software Engineer", "company": "Tech Corp"}],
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
        description="We are hiring a Python Backend Engineer with FastAPI, PostgreSQL, and AWS experience.",
        requirements=["Python", "FastAPI", "PostgreSQL", "Docker", "AWS"],
        url="https://example.com/job/1",
        content_hash="test_hash_101"
    )

    breakdown, matched, missing, classification, recommendation = scorer.calculate_score(profile, preference, job)

    assert breakdown.total_score >= 70
    assert breakdown.technical_skill_score == 30.0  # 100% skill match (5/5)
    assert len(matched) == 5
    assert classification in ["EXCELLENT", "STRONG", "GOOD"]
    assert recommendation in ["APPLY_NOW", "APPLY", "CONSIDER"]
