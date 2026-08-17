from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)

def test_get_dashboard_stats():
    response = client.get("/api/v1/dashboard/stats")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "success"
    assert "kpi" in data
    assert "total_resumes" in data["kpi"]
    assert "total_jobs" in data["kpi"]
    assert "top_matches" in data
    assert "recent_activity" in data
