import uuid
from sqlalchemy import Column, DateTime, Integer, JSON, String, Text, func
from sqlalchemy.orm import relationship

from app.core.database import Base


class Company(Base):
    __tablename__ = "companies"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    name = Column(String, nullable=False, index=True)
    normalized_name = Column(String, unique=True, nullable=False, index=True)
    industry = Column(String, nullable=False, default="Technology", index=True)
    company_size = Column(String, nullable=True)
    website_url = Column(String, nullable=True)
    careers_url = Column(String, nullable=True)
    ats_provider = Column(String, nullable=False, default="unknown", index=True)
    ats_slug = Column(String, nullable=True, index=True)
    office_locations = Column(JSON, nullable=True)
    discovery_source = Column(String, nullable=False, default="manual")
    verification_status = Column(String, nullable=False, default="UNVERIFIED", index=True)
    verification_http_status = Column(Integer, nullable=True)
    verification_evidence = Column(JSON, nullable=True)
    verification_notes = Column(Text, nullable=True)
    last_verified_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    jobs = relationship("Job", back_populates="company_rel")
