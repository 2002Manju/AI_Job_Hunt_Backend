import pytest
from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)

def test_get_preferences():
    response = client.get("/api/v1/preferences")
    assert response.status_code == 200
    data = response.json()
    assert "target_roles" in data
    assert "min_match_score" in data
    assert data["min_match_score"] >= 0 and data["min_match_score"] <= 100

def test_update_preferences():
    payload = {
        "target_roles": ["Senior Backend Engineer", "Lead Python Developer"],
        "alternative_titles": ["Fullstack Engineer"],
        "preferred_locations": ["Bengaluru", "Remote"],
        "excluded_locations": ["Onsite US"],
        "remote_type": "REMOTE_ONLY",
        "min_salary": 2000000,
        "max_salary": 3500000,
        "currency": "INR",
        "experience_level": "SENIOR",
        "min_match_score": 80,
        "preferred_company_size": "STARTUP",
        "excluded_companies": ["BadCompany Inc"]
    }
    response = client.put("/api/v1/preferences", json=payload)
    assert response.status_code == 200
    data = response.json()
    assert data["min_match_score"] == 80
    assert data["remote_type"] == "REMOTE_ONLY"
    assert "Bengaluru" in data["preferred_locations"]
    assert "BadCompany Inc" in data["excluded_companies"]
