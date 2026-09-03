from sqlalchemy import Column, String, Float, JSON, ForeignKey, DateTime, func, Integer
from sqlalchemy.orm import relationship
import uuid
from app.core.database import Base

class JobPreference(Base):
    __tablename__ = "job_preferences"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    resume_id = Column(String, ForeignKey("resumes.id", ondelete="CASCADE"), nullable=True, index=True)
    active_resume_id = Column(String, ForeignKey("resumes.id", ondelete="SET NULL"), nullable=True)
    preset_name = Column(String, default="Default Strategy")
    target_roles = Column(JSON, nullable=True)
    alternative_titles = Column(JSON, nullable=True)
    preferred_locations = Column(JSON, nullable=True)
    excluded_locations = Column(JSON, nullable=True)
    remote_type = Column(String, default="ANY")
    min_salary = Column(Float, nullable=True)
    max_salary = Column(Float, nullable=True)
    currency = Column(String, default="INR")
    experience_level = Column(String, default="ANY")
    min_match_score = Column(Integer, default=75)
    preferred_company_size = Column(String, default="ANY")
    excluded_companies = Column(JSON, nullable=True)
    priority_companies = Column(JSON, nullable=True)  # Dream companies that get +5 score bonus
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    user = relationship("User", back_populates="job_preferences")
    resume = relationship("Resume", foreign_keys=[resume_id])
    active_resume = relationship("Resume", foreign_keys=[active_resume_id])
