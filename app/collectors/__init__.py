from app.collectors.base import AbstractJobSource
from app.collectors.remotive_collector import RemotiveJobSource, remotive_job_source
from app.collectors.jobicy_collector import JobicyJobSource, jobicy_job_source
from app.collectors.registry import JobSourceRegistry, job_source_registry

__all__ = [
    "AbstractJobSource",
    "RemotiveJobSource",
    "remotive_job_source",
    "JobicyJobSource",
    "jobicy_job_source",
    "JobSourceRegistry",
    "job_source_registry"
]
