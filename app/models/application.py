from sqlalchemy import Column, String, Text, JSON, ForeignKey, DateTime, func, UniqueConstraint
from sqlalchemy.orm import relationship
import uuid
from app.core.database import Base


class Application(Base):
    __tablename__ = "applications"
    __table_args__ = (
        UniqueConstraint("user_id", "job_id", name="uq_applications_user_job"),
    )

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    job_id = Column(String, ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False, index=True)
    resume_id = Column(String, ForeignKey("resumes.id", ondelete="SET NULL"), nullable=True, index=True)
    job_match_id = Column(String, ForeignKey("job_matches.id", ondelete="SET NULL"), nullable=True, index=True)
    status = Column(String, default="DRAFT", index=True)
    application_url = Column(String, nullable=True)
    work_mode_snapshot = Column(String, nullable=True)
    cover_letter_text = Column(Text, nullable=True)
    prepared_answers = Column(JSON, nullable=True)
    missing_fields = Column(JSON, nullable=True)
    form_schema = Column(JSON, nullable=True)
    filled_payload = Column(JSON, nullable=True)
    screenshot_path = Column(String, nullable=True)
    automation_mode = Column(String, nullable=True)
    # Server-side default keeps Phase 5/6 inserts compatible until the Phase 7
    # migration is applied; the workflow treats NULL as pending on legacy rows.
    approval_status = Column(String, nullable=True, server_default="PENDING", index=True)
    approved_at = Column(DateTime(timezone=True), nullable=True)
    approval_hash = Column(String, nullable=True)
    submitted_at = Column(DateTime(timezone=True), nullable=True)
    external_confirmation_id = Column(String, nullable=True)
    submission_error = Column(Text, nullable=True)
    status_history = Column(JSON, nullable=True)
    notes = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    applied_at = Column(DateTime(timezone=True), nullable=True)
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    user = relationship("User", back_populates="applications")
    job = relationship("Job", back_populates="applications")
