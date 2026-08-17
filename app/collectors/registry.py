import logging
from typing import Dict, List, Optional
from app.collectors.base import AbstractJobSource
from app.collectors.greenhouse_india_collector import greenhouse_india_job_source
from app.collectors.lever_india_collector import lever_india_job_source
from app.collectors.india_jobs_collector import india_jobs_collector
from app.collectors.remotive_collector import remotive_job_source
from app.collectors.jobicy_collector import jobicy_job_source

logger = logging.getLogger("ai_job_hunt_backend.collectors.registry")

class JobSourceRegistry:
    def __init__(self):
        self._sources: Dict[str, AbstractJobSource] = {}
        # Auto-register Live Company Career Boards & India Tech Job Collectors (All Company Sizes)
        self.register(greenhouse_india_job_source)
        self.register(lever_india_job_source)
        self.register(india_jobs_collector)
        self.register(remotive_job_source)
        self.register(jobicy_job_source)

    def register(self, source: AbstractJobSource) -> None:
        self._sources[source.source_id] = source
        logger.info(f"Registered JobSource '{source.source_id}' ({source.source_name})")

    def get_source(self, source_id: str) -> Optional[AbstractJobSource]:
        return self._sources.get(source_id)

    def get(self, source_id: str) -> Optional[AbstractJobSource]:
        return self.get_source(source_id)

    def get_all(self) -> Dict[str, AbstractJobSource]:
        return self._sources

    def list_sources(self) -> List[Dict[str, str]]:
        return [
            {
                "source_id": src.source_id,
                "source_name": src.source_name
            }
            for src in self._sources.values()
        ]

job_source_registry = JobSourceRegistry()
