from sqlalchemy import Column, String, ForeignKey, DateTime, func
from sqlalchemy.orm import relationship
import uuid
from app.core.database import Base

class Notification(Base):
    __tablename__ = "notifications"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    job_id = Column(String, ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False, index=True)
    match_id = Column(String, ForeignKey("job_matches.id", ondelete="SET NULL"), nullable=True)
    channel = Column(String, default="telegram")
    status = Column(String, default="sent")
    sent_at = Column(DateTime(timezone=True), server_default=func.now())

    user = relationship("User", back_populates="notifications")
    job = relationship("Job", back_populates="notifications")
    job_match = relationship("JobMatch", back_populates="notifications")
