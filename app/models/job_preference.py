from sqlalchemy import Column, String, Float, JSON, ForeignKey, DateTime, func, Integer, Boolean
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
    high_match_threshold = Column(Integer, nullable=True, default=80)
    preferred_company_size = Column(String, default="ANY")
    excluded_companies = Column(JSON, nullable=True)
    priority_companies = Column(JSON, nullable=True)  # Dream companies that get +5 score bonus
    notify_jobs = Column(Boolean, nullable=True, default=True)
    notify_high_matches = Column(Boolean, nullable=True, default=True)
    notify_applications = Column(Boolean, nullable=True, default=True)
    notify_browser_assistance = Column(Boolean, nullable=True, default=True)
    notify_approvals = Column(Boolean, nullable=True, default=True)
    notify_submissions = Column(Boolean, nullable=True, default=True)
    notify_daily_summary = Column(Boolean, nullable=True, default=True)
    notify_scheduler_failures = Column(Boolean, nullable=True, default=True)
    quiet_hours_start = Column(String, nullable=True, default="22:00")
    quiet_hours_end = Column(String, nullable=True, default="08:00")
    notification_timezone = Column(String, nullable=True, default="Asia/Kolkata")
    max_notifications_per_day = Column(Integer, nullable=True, default=30)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    user = relationship("User", back_populates="job_preferences")
    resume = relationship("Resume", foreign_keys=[resume_id])
    active_resume = relationship("Resume", foreign_keys=[active_resume_id])
