from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)

def test_get_notifications_list():
    response = client.get("/api/v1/notifications/")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "success"
    assert "items" in data

def test_send_test_notification_without_token():
    # Calling test notification endpoint without token should gracefully return error status without crashing
    response = client.post("/api/v1/notifications/test", json={})
    assert response.status_code == 200
    data = response.json()
    assert data["status"] in ["success", "error"]
