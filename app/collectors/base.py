from abc import ABC, abstractmethod
from typing import List, Optional
from app.schemas.job import NormalizedJob

class AbstractJobSource(ABC):
    @property
    @abstractmethod
    def source_id(self) -> str:
        """Unique identifier string e.g. 'mock', 'greenhouse', 'lever'"""
        pass

    @property
    @abstractmethod
    def source_name(self) -> str:
        """Human-readable job source name"""
        pass

    @abstractmethod
    async def search_jobs(
        self, query: Optional[str] = None, location: Optional[str] = None, limit: int = 20, api_key: Optional[str] = None
    ) -> List[NormalizedJob]:
        """Search and return normalized job listings from the source"""
        pass

    @abstractmethod
    async def get_job_details(self, job_id: str) -> Optional[NormalizedJob]:
        """Fetch details for a specific job by source ID"""
        pass

    @abstractmethod
    async def health_check(self) -> bool:
        """Verify connection & API status for this collector"""
        pass
