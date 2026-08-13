from sqlalchemy import Column, String, Text, Boolean, JSON, DateTime, func
from sqlalchemy.orm import relationship
import uuid
from app.core.database import Base

class Job(Base):
    __tablename__ = "jobs"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    source_id = Column(String, nullable=False, index=True)
    external_id = Column(String, nullable=True, index=True)
    title = Column(String, nullable=False, index=True)
    company = Column(String, nullable=False, index=True)
    location = Column(String, nullable=True)
    is_remote = Column(Boolean, default=False)
    job_type = Column(String, nullable=True)
    salary_range = Column(String, nullable=True)
    description = Column(Text, nullable=False)
    requirements = Column(JSON, nullable=True)
    url = Column(String, nullable=False)
    content_hash = Column(String, unique=True, nullable=False, index=True)
    vector_embedding = Column(JSON, nullable=True)
    posted_at = Column(DateTime(timezone=True), nullable=True)
    ingested_at = Column(DateTime(timezone=True), server_default=func.now())

    job_matches = relationship("JobMatch", back_populates="job", cascade="all, delete-orphan")
    saved_jobs = relationship("SavedJob", back_populates="job", cascade="all, delete-orphan")
    applications = relationship("Application", back_populates="job", cascade="all, delete-orphan")
    notifications = relationship("Notification", back_populates="job", cascade="all, delete-orphan")
