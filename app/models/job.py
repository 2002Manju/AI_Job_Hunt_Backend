from sqlalchemy import Column, String, Text, Boolean, JSON, DateTime, ForeignKey, func
from sqlalchemy.orm import relationship
import uuid
from app.core.database import Base

class Job(Base):
    __tablename__ = "jobs"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    company_id = Column(String, ForeignKey("companies.id", ondelete="SET NULL"), nullable=True, index=True)
    source_id = Column(String, nullable=False, index=True)
    external_id = Column(String, nullable=True, index=True)
    title = Column(String, nullable=False, index=True)
    company = Column(String, nullable=False, index=True)
    location = Column(String, nullable=True)
    is_remote = Column(Boolean, default=False)
    work_mode = Column(String, nullable=True)
    city = Column(String, nullable=True)
    state = Column(String, nullable=True)
    country = Column(String, nullable=True)
    remote_scope = Column(String, nullable=True)
    location_eligibility = Column(String, nullable=True, index=True)
    location_priority = Column(String, nullable=True, index=True)
    location_reason = Column(Text, nullable=True)
    job_type = Column(String, nullable=True)
    salary_range = Column(String, nullable=True)
    description = Column(Text, nullable=False)
    requirements = Column(JSON, nullable=True)
    url = Column(String, nullable=False)
    content_hash = Column(String, unique=True, nullable=False, index=True)
    vector_embedding = Column(JSON, nullable=True)
    posted_at = Column(DateTime(timezone=True), nullable=True)
    ingested_at = Column(DateTime(timezone=True), server_default=func.now())

    company_rel = relationship("Company", back_populates="jobs")
    job_matches = relationship("JobMatch", back_populates="job", cascade="all, delete-orphan")
    saved_jobs = relationship("SavedJob", back_populates="job")
    applications = relationship("Application", back_populates="job")
    notifications = relationship("Notification", back_populates="job")
