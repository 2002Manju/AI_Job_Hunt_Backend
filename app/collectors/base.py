from abc import ABC, abstractmethod
from dataclasses import dataclass
import hashlib
import html
import re
from typing import List, Optional

import httpx

from app.schemas.job import NormalizedJob


@dataclass(frozen=True)
class VerifiedCompanyTarget:
    """Explicitly verified company metadata passed into ATS collectors (no hidden DB session)."""

    id: Optional[str]
    name: str
    normalized_name: str
    ats_provider: str
    ats_slug: str
    website_url: Optional[str] = None
    careers_url: Optional[str] = None


def clean_html_fragment(raw_text: Optional[str]) -> str:
    """Decode HTML entities, strip tags, and collapse whitespace without altering meaning."""
    if not raw_text:
        return ""
    unescaped = html.unescape(str(raw_text))
    no_tags = re.sub(r"<[^>]+>", " ", unescaped)
    return re.sub(r"\s+", " ", no_tags).strip()


def matches_search_query(title: str, description: str, query: Optional[str]) -> bool:
    """Optional multi-industry query filter; returns True when query is empty."""
    if not query or not query.strip():
        return True
    tokens = [tok for tok in re.split(r"\s+", query.strip().lower()) if len(tok) >= 2]
    if not tokens:
        return True
    haystack = f"{title or ''} {description or ''}".lower()
    return any(tok in haystack for tok in tokens)


def compute_job_content_hash(company: str, title: str, location: str) -> str:
    """Generate deterministic SHA-256 hash for collector deduplication."""
    raw = f"{(company or '').strip().lower()}:{(title or '').strip().lower()}:{(location or '').strip().lower()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


async def probe_endpoint_health(url: str, timeout: float = 5.0) -> bool:
    """Perform a lightweight, safe HTTP reachability check for collector health_check."""
    try:
        from app.services.company_discovery import validate_public_url

        validate_public_url(url)
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
            resp = await client.get(url)
            return resp.status_code < 500 and resp.status_code not in (401, 403, 429)
    except Exception:
        return False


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
