from sqlalchemy import Column, String, Integer, Text, DateTime, func
import uuid
from app.core.database import Base

class AgentRun(Base):
    __tablename__ = "agent_runs"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    trigger_type = Column(String, default="manual")
    status = Column(String, default="running")
    jobs_found = Column(Integer, default=0)
    jobs_matched = Column(Integer, default=0)
    notifications_sent = Column(Integer, default=0)
    started_at = Column(DateTime(timezone=True), server_default=func.now())
    completed_at = Column(DateTime(timezone=True), nullable=True)
    error_log = Column(Text, nullable=True)
