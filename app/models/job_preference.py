from sqlalchemy import Column, String, Float, JSON, ForeignKey, DateTime, func
from sqlalchemy.orm import relationship
import uuid
from app.core.database import Base

class JobPreference(Base):
    __tablename__ = "job_preferences"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    target_titles = Column(JSON, nullable=True)
    locations = Column(JSON, nullable=True)
    remote_preference = Column(String, default="any")
    min_salary = Column(Float, nullable=True)
    experience_level = Column(String, nullable=True)
    min_match_score = Column(Float, default=75.0)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    user = relationship("User", back_populates="job_preferences")
