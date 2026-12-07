from datetime import datetime, timezone
import uuid

import pytest

from app.core.database import get_db
from app.models.job_preference import JobPreference
from app.models.notification import Notification
from app.models.user import User
from app.services.notification_events import emit_notification, _quiet_until


@pytest.fixture
def notification_user():
    generator = get_db()
    db = next(generator)
    suffix = uuid.uuid4().hex
    user = User(id=f"notify-{suffix}", email=f"notify-{suffix}@example.com", telegram_chat_id="test-chat")
    pref = JobPreference(
        user_id=user.id, preset_name="Default Strategy", resume_id=None,
        notify_applications=True, notify_approvals=True, notify_submissions=True,
        notify_browser_assistance=True, notify_daily_summary=True,
        quiet_hours_start="22:00", quiet_hours_end="08:00",
        notification_timezone="Asia/Kolkata", max_notifications_per_day=30,
    )
    db.add_all([user, pref])
    db.commit()
    try:
        yield db, user
    finally:
        db.query(Notification).filter(Notification.user_id == user.id).delete()
        db.query(JobPreference).filter(JobPreference.user_id == user.id).delete()
        db.query(User).filter(User.id == user.id).delete()
        db.commit()
        generator.close()


def test_quiet_hours_defer_until_morning():
    now = datetime(2026, 1, 1, 17, 30, tzinfo=timezone.utc)  # 23:00 in Kolkata
    due = _quiet_until(now, "22:00", "08:00", "Asia/Kolkata")
    assert due == datetime(2026, 1, 2, 2, 30, tzinfo=timezone.utc)


@pytest.mark.asyncio
async def test_event_delivery_is_persisted_and_idempotent(notification_user, monkeypatch):
    db, user = notification_user
    calls = []

    async def fake_send(self, message, **kwargs):
        calls.append((message, kwargs["chat_id"]))
        return True

    monkeypatch.setattr("app.services.notification_events.TelegramService.send_message", fake_send)
    now = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
    kwargs = dict(
        db=db, user_id=user.id, event_type="application_approved",
        event_key=f"test:{user.id}:approval", message="Approved", category="approvals", now=now,
    )
    assert await emit_notification(**kwargs) is True
    assert await emit_notification(**kwargs) is True
    row = db.query(Notification).filter_by(user_id=user.id, event_key=kwargs["event_key"]).one()
    assert row.status == "sent"
    assert row.attempts == 1
    assert calls == [("Approved", "test-chat")]


@pytest.mark.asyncio
async def test_quiet_hour_event_is_stored_without_sending(notification_user, monkeypatch):
    db, user = notification_user

    async def fail_if_called(*args, **kwargs):
        raise AssertionError("quiet-hour notification should be deferred")

    monkeypatch.setattr("app.services.notification_events.TelegramService.send_message", fail_if_called)
    now = datetime(2026, 1, 1, 17, 30, tzinfo=timezone.utc)
    result = await emit_notification(
        db, user.id, "application_draft_prepared", f"quiet:{user.id}", "Draft ready",
        category="applications", now=now,
    )
    row = db.query(Notification).filter_by(user_id=user.id, event_key=f"quiet:{user.id}").one()
    assert result is False
    assert row.status == "deferred"
    assert row.next_attempt_at.replace(tzinfo=timezone.utc) == datetime(2026, 1, 2, 2, 30, tzinfo=timezone.utc)
