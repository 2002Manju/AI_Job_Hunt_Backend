from sqlalchemy import Column, String, Text, ForeignKey, DateTime, func, Boolean
from sqlalchemy.orm import relationship
import uuid
from app.core.database import Base

class Resume(Base):
    __tablename__ = "resumes"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    filename = Column(String, nullable=False)
    file_type = Column(String, nullable=False)
    raw_text = Column(Text, nullable=False)
    file_path = Column(String, nullable=True)
    file_hash = Column(String, nullable=True, index=True)
    label = Column(String, nullable=True, default="Default")  # e.g. "React Focused", "Python Backend"
    is_active = Column(Boolean, nullable=False, default=True)  # Only active resume is used for job hunt
    uploaded_at = Column(DateTime(timezone=True), server_default=func.now())

    user = relationship("User", back_populates="resumes")
    candidate_profiles = relationship("CandidateProfile", back_populates="resume", cascade="all, delete-orphan")
