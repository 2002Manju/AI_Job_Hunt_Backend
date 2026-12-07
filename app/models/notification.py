from sqlalchemy import Column, String, ForeignKey, DateTime, func, Integer, Text, JSON, Index
from sqlalchemy.orm import relationship
import uuid
from app.core.database import Base

class Notification(Base):
    __tablename__ = "notifications"
    __table_args__ = (
        Index("uq_notifications_user_event_key", "user_id", "event_key", unique=True),
    )

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    job_id = Column(String, ForeignKey("jobs.id", ondelete="CASCADE"), nullable=True, index=True)
    match_id = Column(String, ForeignKey("job_matches.id", ondelete="SET NULL"), nullable=True)
    channel = Column(String, default="telegram")
    status = Column(String, default="sent")
    sent_at = Column(DateTime(timezone=True), server_default=func.now())
    event_type = Column(String, nullable=True, index=True)
    event_key = Column(String, nullable=True)
    payload = Column(JSON, nullable=True)
    attempts = Column(Integer, nullable=False, default=0)
    next_attempt_at = Column(DateTime(timezone=True), nullable=True, index=True)
    last_error = Column(Text, nullable=True)

    user = relationship("User", back_populates="notifications")
    job = relationship("Job", back_populates="notifications")
    job_match = relationship("JobMatch", back_populates="notifications")
