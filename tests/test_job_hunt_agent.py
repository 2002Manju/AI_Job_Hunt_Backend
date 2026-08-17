from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)

def test_get_agent_history():
    response = client.get("/api/v1/agent/history")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "success"
    assert "items" in data

def test_trigger_agent_run_dry_run():
    response = client.post("/api/v1/agent/run?dry_run=true")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "success"
    assert "run_id" in data
    assert data["dry_run"] is True
