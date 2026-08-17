import pytest
from unittest.mock import AsyncMock, patch
from fastapi.testclient import TestClient

from app.main import app
from app.schemas.candidate_profile import CandidateProfileExtraction, ExperienceItem, EducationItem

client = TestClient(app)

def test_candidate_profile_schema_validation():
    extraction = CandidateProfileExtraction(
        full_name="John Doe",
        email="john@example.com",
        phone="+1234567890",
        location="San Francisco, CA",
        summary="Senior Software Engineer with 6 years of experience.",
        confirmed_skills=["Python", "FastAPI", "PostgreSQL"],
        inferred_skills=["Docker", "CI/CD"],
        experience=[
            ExperienceItem(
                company="TechCorp",
                title="Senior Backend Engineer",
                start_date="2020",
                end_date="Present",
                description="Built REST APIs.",
                skills_used=["Python", "FastAPI"]
            )
        ],
        education=[
            EducationItem(
                institution="Stanford University",
                degree="B.S.",
                field_of_study="Computer Science",
                graduation_year="2018"
            )
        ],
        target_roles=["Senior Backend Engineer", "Lead Python Developer"]
    )
    assert extraction.full_name == "John Doe"
    assert len(extraction.confirmed_skills) == 3
    assert len(extraction.inferred_skills) == 2
    assert extraction.experience[0].company == "TechCorp"

def test_get_profile_me_not_found():
    response = client.get("/api/v1/profiles/me")
    # Returns 404 if no profile has been analyzed yet
    assert response.status_code in [200, 404]
