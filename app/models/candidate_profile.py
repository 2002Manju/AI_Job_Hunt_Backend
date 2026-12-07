from sqlalchemy import Column, String, Text, JSON, ForeignKey, DateTime, func, Float
from sqlalchemy.orm import relationship
import uuid
from app.core.database import Base

class CandidateProfile(Base):
    __tablename__ = "candidate_profiles"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    resume_id = Column(String, ForeignKey("resumes.id", ondelete="SET NULL"), nullable=True)
    full_name = Column(String, nullable=True)
    email = Column(String, nullable=True)
    phone = Column(String, nullable=True)
    location = Column(String, nullable=True)
    summary = Column(Text, nullable=True)
    skills = Column(JSON, nullable=True)
    experience = Column(JSON, nullable=True)
    education = Column(JSON, nullable=True)
    target_roles = Column(JSON, nullable=True)
    total_experience_years = Column(Float, nullable=True)  # Auto-computed from resume
    application_facts = Column(JSON, nullable=True)
    vector_embedding = Column(JSON, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    user = relationship("User", back_populates="candidate_profiles")
    resume = relationship("Resume", back_populates="candidate_profiles")
    job_matches = relationship("JobMatch", back_populates="candidate_profile", cascade="all, delete-orphan")
