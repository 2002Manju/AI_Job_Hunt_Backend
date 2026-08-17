from sqlalchemy import Column, String, Float, Text, JSON, ForeignKey, DateTime, func
from sqlalchemy.orm import relationship
import uuid
from app.core.database import Base

class JobMatch(Base):
    __tablename__ = "job_matches"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    candidate_profile_id = Column(String, ForeignKey("candidate_profiles.id", ondelete="CASCADE"), nullable=False, index=True)
    resume_id = Column(String, ForeignKey("resumes.id", ondelete="CASCADE"), nullable=True, index=True)
    job_id = Column(String, ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False, index=True)
    overall_score = Column(Float, nullable=False, index=True)
    skill_score = Column(Float, nullable=False, default=0.0)
    role_score = Column(Float, nullable=False, default=0.0)
    experience_score = Column(Float, nullable=False, default=0.0)
    seniority_score = Column(Float, nullable=False, default=0.0)
    location_score = Column(Float, nullable=False, default=0.0)
    domain_score = Column(Float, nullable=False, default=0.0)
    education_score = Column(Float, nullable=False, default=0.0)
    match_grade = Column(String, nullable=False, default="GOOD")
    recommendation = Column(String, nullable=False, default="APPLY")
    matched_skills = Column(JSON, nullable=True)
    missing_skills = Column(JSON, nullable=True)
    ai_reasoning = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    candidate_profile = relationship("CandidateProfile", back_populates="job_matches")
    job = relationship("Job", back_populates="job_matches")
    notifications = relationship("Notification", back_populates="job_match", cascade="all, delete-orphan")
