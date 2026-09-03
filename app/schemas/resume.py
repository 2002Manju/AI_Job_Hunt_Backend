from pydantic import BaseModel, ConfigDict
from datetime import datetime
from typing import Optional, List

class ResumeBase(BaseModel):
    filename: str
    file_type: str

class ResumeResponse(ResumeBase):
    id: str
    user_id: str
    raw_text: str
    file_hash: Optional[str] = None
    label: Optional[str] = None
    is_active: bool = True
    uploaded_at: datetime

    model_config = ConfigDict(from_attributes=True)

class ResumeListResponse(BaseModel):
    total: int
    items: List[ResumeResponse]
