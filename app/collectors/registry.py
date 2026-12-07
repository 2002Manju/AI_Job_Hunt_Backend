import logging
from typing import Dict, List, Optional
from app.collectors.base import AbstractJobSource
from app.collectors.india_jobs_collector import india_jobs_collector
from app.collectors.naukri_collector import naukri_job_collector
from app.collectors.wellfound_collector import WellfoundCollector
from app.collectors.linkedin_collector import linkedin_job_collector
from app.collectors.indeed_collector import indeed_job_collector
from app.collectors.foundit_collector import foundit_job_collector
from app.collectors.remotive_collector import remotive_job_source
from app.collectors.jobicy_collector import jobicy_job_source
from app.collectors.greenhouse_india_collector import greenhouse_india_job_source
from app.collectors.lever_india_collector import lever_india_job_source
from app.collectors.ashby_collector import ashby_job_source

logger = logging.getLogger("ai_job_hunt_backend.collectors.registry")

wellfound_collector = WellfoundCollector()

class JobSourceRegistry:
    def __init__(self):
        self._sources: Dict[str, AbstractJobSource] = {}
        # Registered Live India & Free Global Collectors
        self.register(naukri_job_collector)          # 1. Naukri Live (India)
        self.register(wellfound_collector)           # 2. Wellfound Startup (India)
        self.register(linkedin_job_collector)        # 3. LinkedIn Live (India)
        self.register(indeed_job_collector)          # 3. Indeed Live (India)
        self.register(foundit_job_collector)         # 4. Foundit Live (Monster India)
        self.register(greenhouse_india_job_source)   # 5. Greenhouse Live Official Company Boards (FREE & UNLIMITED)
        self.register(lever_india_job_source)        # 6. Lever Live Official Company Boards (FREE & UNLIMITED)
        self.register(ashby_job_source)              # 7. Ashby Live Official Company Boards (FREE & UNLIMITED)
        self.register(remotive_job_source)           # 8. Remotive Live Remote Tech Feed (FREE & UNLIMITED)
        self.register(jobicy_job_source)             # 8. Jobicy Live Global Tech Feed (FREE & UNLIMITED)
        self.register(india_jobs_collector)          # 9. Test/Mock Collector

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
