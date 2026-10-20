from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import settings
from app.core.database import Base, get_db
from app.core.security import create_access_token, hash_password
from app.main import app
from app.models.job import Job
from app.models.notification import Notification
from app.models.resume import Resume
from app.models.saved_job import SavedJob
from app.models.user import User
from app.services.telegram_service import TelegramService, resolve_application_url


@pytest.fixture()
def authorized_client(monkeypatch):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    TestingSession = sessionmaker(bind=engine, autocommit=False, autoflush=False)

    db = TestingSession()
    candidate_a = User(
        id="candidate-a",
        email="candidate-a@example.com",
        name="Candidate A",
        hashed_password=hash_password("candidate-a-password"),
        is_admin=False,
    )
    candidate_b = User(
        id="candidate-b",
        email="candidate-b@example.com",
        name="Candidate B",
        hashed_password=hash_password("candidate-b-password"),
        is_admin=False,
    )
    admin = User(
        id="admin-user",
        email="admin@example.com",
        name="Administrator",
        hashed_password=hash_password("admin-password"),
        is_admin=True,
    )
    db.add_all([candidate_a, candidate_b, admin])

    resume_a = Resume(
        id="resume-a",
        user_id=candidate_a.id,
        filename="candidate-a.pdf",
        file_type="pdf",
        raw_text="Candidate A resume",
        is_active=True,
    )
    resume_b = Resume(
        id="resume-b",
        user_id=candidate_b.id,
        filename="candidate-b.pdf",
        file_type="pdf",
        raw_text="Candidate B resume",
        is_active=True,
    )
    job = Job(
        id="job-1",
        source_id="test",
        external_id="external-1",
        title="Backend Engineer",
        company="Example & Co",
        location="Remote",
        description="Build APIs",
        url="https://jobs.example.com/apply/1",
        content_hash="job-1-hash",
    )
    db.add_all([resume_a, resume_b, job])
    db.flush()
    db.add_all([
        SavedJob(id="saved-a", user_id=candidate_a.id, job_id=job.id, status="saved"),
        SavedJob(id="saved-b", user_id=candidate_b.id, job_id=job.id, status="saved"),
        Notification(id="notification-a", user_id=candidate_a.id, job_id=job.id, channel="telegram", status="sent"),
        Notification(id="notification-b", user_id=candidate_b.id, job_id=job.id, channel="telegram", status="sent"),
    ])
    db.commit()
    db.close()

    def override_get_db():
        test_db = TestingSession()
        try:
            yield test_db
        finally:
            test_db.close()

    app.dependency_overrides[get_db] = override_get_db
    monkeypatch.setattr(settings, "APP_ENV", "production")
    monkeypatch.setattr(settings, "AUTH_ALLOW_DEFAULT_USER", False)

    client = TestClient(app)
    tokens = {
        "a": create_access_token("candidate-a", "candidate-a@example.com"),
        "b": create_access_token("candidate-b", "candidate-b@example.com"),
        "admin": create_access_token("admin-user", "admin@example.com"),
    }
    yield client, tokens

    app.dependency_overrides.clear()
    Base.metadata.drop_all(bind=engine)
    engine.dispose()


def auth_header(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_candidate_routes_require_authentication(authorized_client):
    client, _ = authorized_client
    for path in ("/api/v1/resumes", "/api/v1/preferences", "/api/v1/saved-jobs", "/api/v1/notifications/"):
        assert client.get(path).status_code == 401


def test_resume_list_and_detail_are_owner_scoped(authorized_client):
    client, tokens = authorized_client
    response = client.get("/api/v1/resumes", headers=auth_header(tokens["a"]))
    assert response.status_code == 200
    assert [item["id"] for item in response.json()["items"]] == ["resume-a"]

    assert client.get(
        "/api/v1/resumes/resume-b",
        headers=auth_header(tokens["a"]),
    ).status_code == 404


def test_cross_account_resume_cannot_be_matched_or_used_for_preferences(authorized_client):
    client, tokens = authorized_client
    headers = auth_header(tokens["a"])
    assert client.post("/api/v1/matching/calculate/resume-b", headers=headers).status_code == 404
    assert client.get("/api/v1/preferences?resume_id=resume-b", headers=headers).status_code == 404


def test_saved_jobs_and_notifications_are_owner_scoped(authorized_client):
    client, tokens = authorized_client
    headers = auth_header(tokens["a"])

    saved = client.get("/api/v1/saved-jobs", headers=headers)
    assert saved.status_code == 200
    assert [item["id"] for item in saved.json()["items"]] == ["saved-a"]

    notifications = client.get("/api/v1/notifications/", headers=headers)
    assert notifications.status_code == 200
    assert [item["id"] for item in notifications.json()["items"]] == ["notification-a"]


def test_candidate_cannot_use_admin_or_agent_routes(authorized_client):
    client, tokens = authorized_client
    headers = auth_header(tokens["a"])
    assert client.get("/api/v1/admin/analytics", headers=headers).status_code == 403
    assert client.get("/api/v1/agent/history", headers=headers).status_code == 403
    assert client.post("/api/v1/ai/test", headers=headers, json={"prompt": "test"}).status_code == 403


def test_password_change_requires_authentication_and_current_password(authorized_client):
    client, tokens = authorized_client
    payload = {"current_password": "wrong-password", "new_password": "new-password-123"}
    assert client.post("/api/v1/auth/reset-password", json=payload).status_code == 401
    assert client.post(
        "/api/v1/auth/reset-password",
        headers=auth_header(tokens["a"]),
        json=payload,
    ).status_code == 400


def test_telegram_application_url_is_public():
    direct_job = Job(
        title="Engineer",
        company="Example",
        location="Remote",
        description="Role",
        source_id="test",
        url="https://jobs.example.com/apply",
        content_hash="direct-url",
    )
    assert resolve_application_url(direct_job) == "https://jobs.example.com/apply"

    direct_job.url = "http://localhost:8000/jobs/1"
    fallback = resolve_application_url(direct_job)
    assert fallback.startswith("https://www.google.com/search?q=")
    assert "localhost" not in fallback


@pytest.mark.asyncio
async def test_telegram_send_message_includes_apply_button(monkeypatch):
    captured = {}

    class FakeResponse:
        status_code = 200
        text = "ok"

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            return False

        async def post(self, url, json):
            captured["url"] = url
            captured["payload"] = json
            return FakeResponse()

    monkeypatch.setattr("app.services.telegram_service.httpx.AsyncClient", FakeAsyncClient)
    service = TelegramService(bot_token="test-token", chat_id="12345")
    button = {
        "inline_keyboard": [[
            {"text": "Apply on Example", "url": "https://jobs.example.com/apply"}
        ]]
    }

    assert await service.send_message("Job alert", reply_markup=button) is True
    assert captured["payload"]["reply_markup"] == button
