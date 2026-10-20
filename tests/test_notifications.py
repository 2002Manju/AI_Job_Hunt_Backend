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
    # Calling test notification endpoint handles candidate Telegram account linking state
    response = client.post("/api/v1/notifications/test", json={})
    assert response.status_code in [200, 400]
    if response.status_code == 400:
        assert "Telegram" in response.json()["detail"]
    else:
        assert "status" in response.json()
