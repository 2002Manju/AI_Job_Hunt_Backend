"""Multi-industry Company Discovery, SSRF-Safe HTTP Verification, and Registry Service."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import re
import socket
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup
from sqlalchemy.orm import Session

from app.models.company import Company
from app.services.company_portal_registry import (
    COMPANY_PORTAL_REGISTRY,
    normalize_company_name,
)

logger = logging.getLogger("ai_job_hunt_backend.company_discovery")

MAX_REDIRECTS = 5
MAX_RESPONSE_BYTES = 1_048_576  # 1 MB safety cap
DEFAULT_TIMEOUT = httpx.Timeout(10.0, connect=5.0)
ALLOWED_SCHEMES = {"http", "https"}
BLOCKED_HOSTNAMES = {"localhost", "localhost.localdomain"}
BLOCKED_HOST_SUFFIXES = (".localhost", ".local", ".internal", ".arpa")

USER_AGENT = (
    "AIJobHuntAgent/1.0 (+https://github.com/ai-job-hunt; official-career-verifier)"
)

CAPTCHA_SIGNATURES = (
    "g-recaptcha",
    "h-captcha",
    "hcaptcha.com",
    "recaptcha/api.js",
    "challenges.cloudflare.com",
    "cf-challenge",
    "verify you are human",
    "just a moment...",
    "attention required! | cloudflare",
)

LOGIN_WALL_SIGNATURES = (
    'type="password"',
    "type='password'",
    "sign in to continue",
    "log in to continue",
    "login to view",
    "authentication required",
)


class UnsafeURLError(ValueError):
    """Raised when a URL fails SSRF validation or attempts to redirect unsafely."""


def _is_public_ip(ip_obj: ipaddress._BaseAddress) -> bool:
    """Return True only if IP is a globally routable public address."""
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        return _is_public_ip(ip_obj.ipv4_mapped)
    if (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    ):
        return False
    return bool(ip_obj.is_global)


def validate_public_url(url: str) -> str:
    """Validate URL syntax, scheme, credentials, hostname, and literal IPs."""
    raw = (url or "").strip()
    if not raw:
        raise UnsafeURLError("URL must not be empty.")

    parsed = urlparse(raw)
    scheme = (parsed.scheme or "").lower()
    if scheme not in ALLOWED_SCHEMES:
        raise UnsafeURLError(f"Unsupported URL scheme '{scheme}'. Only HTTP and HTTPS are allowed.")

    if parsed.username is not None or parsed.password is not None:
        raise UnsafeURLError("URLs with embedded credentials are not allowed.")

    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not hostname:
        raise UnsafeURLError("URL hostname is missing.")

    if hostname in BLOCKED_HOSTNAMES or any(hostname.endswith(sfx) for sfx in BLOCKED_HOST_SUFFIXES):
        raise UnsafeURLError(f"Access to internal or localhost hostname '{hostname}' is forbidden.")

    try:
        ip_obj = ipaddress.ip_address(hostname)
    except ValueError:
        ip_obj = None

    if ip_obj is not None and not _is_public_ip(ip_obj):
        raise UnsafeURLError(f"Access to non-public IP address '{hostname}' is forbidden.")

    return raw


def resolve_and_validate_host(
    hostname: str,
    port: int,
    resolver: Optional[Callable[..., List[Any]]] = None,
) -> List[str]:
    """Resolve DNS for hostname and reject if any resolved address is non-public."""
    clean_host = hostname.strip().lower().rstrip(".")
    try:
        ip_literal = ipaddress.ip_address(clean_host)
        if not _is_public_ip(ip_literal):
            raise UnsafeURLError(f"Non-public IP address '{clean_host}' rejected.")
        return [str(ip_literal)]
    except ValueError:
        pass

    dns_fn = resolver or socket.getaddrinfo
    try:
        infos = dns_fn(clean_host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise UnsafeURLError(f"DNS resolution failed for '{clean_host}': {exc}") from exc

    resolved_ips: List[str] = []
    for info in infos:
        sockaddr = info[4]
        if not sockaddr:
            continue
        ip_str = str(sockaddr[0]).split("%")[0]
        try:
            ip_obj = ipaddress.ip_address(ip_str)
        except ValueError as exc:
            raise UnsafeURLError(f"Invalid resolved IP '{ip_str}' for '{clean_host}'.") from exc
        if not _is_public_ip(ip_obj):
            raise UnsafeURLError(
                f"DNS for '{clean_host}' resolved to prohibited IP '{ip_str}'."
            )
        if ip_str not in resolved_ips:
            resolved_ips.append(ip_str)

    if not resolved_ips:
        raise UnsafeURLError(f"DNS returned no usable addresses for '{clean_host}'.")
    return resolved_ips


@dataclass
class SafeFetchResult:
    final_url: str
    status_code: int
    body_text: str
    content_type: str
    redirect_chain: List[str]


class SafeHttpFetcher:
    """Rate-limited, SSRF-safe HTTP fetcher with redirect revalidation and DNS-rebinding guard."""

    def __init__(
        self,
        min_interval_seconds: float = 0.25,
        max_bytes: int = MAX_RESPONSE_BYTES,
        max_redirects: int = MAX_REDIRECTS,
        timeout: httpx.Timeout = DEFAULT_TIMEOUT,
        dns_resolver: Optional[Callable[..., List[Any]]] = None,
    ) -> None:
        self.min_interval_seconds = min_interval_seconds
        self.max_bytes = max_bytes
        self.max_redirects = max_redirects
        self.timeout = timeout
        self.dns_resolver = dns_resolver
        self._last_request_ts = 0.0

    async def _throttle(self) -> None:
        if self.min_interval_seconds <= 0:
            return
        now = time.monotonic()
        elapsed = now - self._last_request_ts
        if elapsed < self.min_interval_seconds:
            await asyncio.sleep(self.min_interval_seconds - elapsed)
        self._last_request_ts = time.monotonic()

    def _validate_target(self, url: str) -> str:
        clean_url = validate_public_url(url)
        parsed = urlparse(clean_url)
        port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)
        resolve_and_validate_host(parsed.hostname or "", port, resolver=self.dns_resolver)
        return clean_url

    def _validate_peer_ip(self, response: httpx.Response, url: str) -> None:
        """Guard against TOCTOU DNS rebinding by checking the connected peer socket IP."""
        extensions = getattr(response, "extensions", None) or {}
        stream = extensions.get("network_stream")
        if stream is None or not hasattr(stream, "get_extra_info"):
            return
        peername = stream.get_extra_info("peername")
        if not peername:
            return
        peer_ip_str = str(peername[0]).split("%")[0]
        try:
            peer_ip = ipaddress.ip_address(peer_ip_str)
        except ValueError as exc:
            raise UnsafeURLError(f"Unrecognized connected peer IP '{peer_ip_str}' for {url}.") from exc
        if not _is_public_ip(peer_ip):
            raise UnsafeURLError(
                f"DNS rebinding / unsafe peer connection blocked: connected to non-public IP '{peer_ip_str}'."
            )

    async def fetch(self, url: str) -> SafeFetchResult:
        current_url = self._validate_target(url)
        redirect_chain: List[str] = []
        headers = {"User-Agent": USER_AGENT, "Accept": "text/html,application/json;q=0.9,*/*;q=0.5"}

        async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=False) as client:
            for _hop in range(self.max_redirects + 1):
                await self._throttle()
                # Re-validate DNS immediately prior to opening socket (prevents stale cache rebinding)
                current_url = self._validate_target(current_url)

                if hasattr(client, "stream") and callable(client.stream):
                    async with client.stream("GET", current_url, headers=headers) as response:
                        self._validate_peer_ip(response, current_url)
                        if response.status_code in (301, 302, 303, 307, 308):
                            location_hdr = response.headers.get("location") or response.headers.get("Location")
                            if not location_hdr:
                                raise UnsafeURLError(f"Redirect response from {current_url} missing Location header.")
                            next_url = urljoin(current_url, location_hdr.strip())
                            self._validate_target(next_url)
                            redirect_chain.append(current_url)
                            current_url = next_url
                            continue

                        chunks: List[bytes] = []
                        total_read = 0
                        async for chunk in response.aiter_bytes():
                            remaining = self.max_bytes - total_read
                            if remaining <= 0:
                                break
                            piece = chunk[:remaining]
                            chunks.append(piece)
                            total_read += len(piece)
                        body_text = b"".join(chunks).decode(
                            getattr(response, "encoding", None) or "utf-8",
                            errors="replace",
                        )
                        content_type = (response.headers.get("content-type") or "").lower()
                        return SafeFetchResult(
                            final_url=current_url,
                            status_code=response.status_code,
                            body_text=body_text,
                            content_type=content_type,
                            redirect_chain=redirect_chain,
                        )
                else:
                    response = await client.get(current_url, headers=headers)
                    self._validate_peer_ip(response, current_url)

                    if response.status_code in (301, 302, 303, 307, 308):
                        location_hdr = response.headers.get("location") or response.headers.get("Location")
                        if not location_hdr:
                            raise UnsafeURLError(f"Redirect response from {current_url} missing Location header.")
                        next_url = urljoin(current_url, location_hdr.strip())
                        self._validate_target(next_url)
                        redirect_chain.append(current_url)
                        current_url = next_url
                        continue

                    raw_content = getattr(response, "content", None)
                    if isinstance(raw_content, (bytes, bytearray)):
                        limited_bytes = bytes(raw_content[: self.max_bytes])
                        body_text = limited_bytes.decode(
                            getattr(response, "encoding", None) or "utf-8",
                            errors="replace",
                        )
                    else:
                        body_text = (getattr(response, "text", "") or "")[: self.max_bytes]

                    content_type = (response.headers.get("content-type") or "").lower()
                    return SafeFetchResult(
                        final_url=current_url,
                        status_code=response.status_code,
                        body_text=body_text,
                        content_type=content_type,
                        redirect_chain=redirect_chain,
                    )

        raise UnsafeURLError(f"Exceeded maximum redirect limit ({self.max_redirects}).")


def _registrable_domain(url: Optional[str]) -> str:
    if not url:
        return ""
    host = (urlparse(url).hostname or "").lower().strip(".")
    if host.startswith("www."):
        host = host[4:]
    return host


def detect_ats_from_url(url: Optional[str]) -> Tuple[str, Optional[str]]:
    """Detect ATS provider and board slug from an official career/ATS URL."""
    if not url:
        return "unknown", None
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    path_parts = [p for p in (parsed.path or "").split("/") if p]

    if "greenhouse.io" in host:
        # boards.greenhouse.io/{slug}, job-boards.greenhouse.io/{slug}, boards-api.greenhouse.io/v1/boards/{slug}
        if "boards-api.greenhouse.io" in host and len(path_parts) >= 3 and path_parts[1] == "boards":
            return "greenhouse", path_parts[2].lower()
        if path_parts and path_parts[0].lower() not in {"embed", "v1"}:
            return "greenhouse", path_parts[0].lower()
        return "greenhouse", None

    if "lever.co" in host:
        if "api.lever.co" in host and len(path_parts) >= 3 and path_parts[1] == "postings":
            return "lever", path_parts[2].lower()
        if path_parts:
            return "lever", path_parts[0].lower()
        return "lever", None

    if "ashbyhq.com" in host:
        if "api.ashbyhq.com" in host and len(path_parts) >= 3 and path_parts[1] == "job-board":
            return "ashby", path_parts[2].lower()
        if path_parts:
            return "ashby", path_parts[0].lower()
        return "ashby", None

    if "myworkdayjobs.com" in host:
        tenant = host.split(".")[0] if "." in host else None
        return "workday", tenant

    if "smartrecruiters.com" in host:
        if path_parts:
            return "smartrecruiters", path_parts[0].lower()
        return "smartrecruiters", None

    return "unknown", None


def detect_ats_from_html(html: str, base_url: str) -> Tuple[Optional[str], str, Optional[str]]:
    """Inspect official company HTML for career links or embedded ATS boards."""
    soup = BeautifulSoup(html or "", "html.parser")
    found_urls: List[str] = []

    for tag in soup.find_all(["a", "iframe", "script"]):
        attr = tag.get("href") or tag.get("src")
        if not attr:
            continue
        full = urljoin(base_url, str(attr).strip())
        provider, slug = detect_ats_from_url(full)
        if provider != "unknown":
            return full, provider, slug
        href_lower = full.lower()
        text_lower = (tag.get_text(" ", strip=True) or "").lower()
        if any(kw in href_lower for kw in ("/careers", "/jobs", "careers.", "jobs.")) or any(
            kw in text_lower for kw in ("careers", "join us", "open positions", "work with us")
        ):
            found_urls.append(full)

    if found_urls:
        return found_urls[0], "custom", None
    return None, "unknown", None


def _is_access_blocked(status_code: int, body_text: str) -> Optional[str]:
    lower = (body_text or "").lower()
    if status_code in (401, 403, 429):
        return f"Access restricted by site (HTTP {status_code})."
    if any(sig in lower for sig in CAPTCHA_SIGNATURES):
        return "Anti-bot / CAPTCHA challenge detected; manual verification required."
    if any(sig in lower for sig in LOGIN_WALL_SIGNATURES):
        return "Authentication / login wall detected; manual verification required."
    return None


def _extract_jsonld_job_signals(html: str, company_tokens: List[str]) -> Tuple[bool, bool]:
    """Return (has_job_posting_schema, company_matched_in_jsonld)."""
    soup = BeautifulSoup(html or "", "html.parser")
    has_schema = False
    company_match = False
    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        raw = (script.string or script.get_text() or "").strip()
        if not raw:
            continue
        try:
            payload = json.loads(raw)
        except Exception:
            continue
        text_blob = json.dumps(payload).lower()
        if "jobposting" in text_blob:
            has_schema = True
        if any(tok in text_blob for tok in company_tokens):
            company_match = True
    return has_schema, company_match


# Industry mapping for existing COMPANY_PORTAL_REGISTRY + starter multi-industry companies
_REGISTRY_INDUSTRIES: Dict[str, str] = {
    "razorpay": "Finance",
    "cred": "Finance",
    "phonepe": "Finance",
    "paytm": "Finance",
    "groww": "Finance",
    "instamojo": "Finance",
    "stripe": "Finance",
    "chargebee": "Finance",
    "setu": "Finance",
    "recko": "Finance",
    "juspay": "Finance",
    "m2p fintech": "Finance",
    "smallcase": "Finance",
    "zomato": "Retail",
    "swiggy": "Retail",
    "flipkart": "Retail",
    "meesho": "Retail",
    "zepto": "Retail",
    "blinkit": "Retail",
    "nykaa": "Retail",
    "lenskart": "Retail",
    "licious": "FMCG",
    "delhivery": "Logistics",
    "porter": "Logistics",
    "blackbuck": "Logistics",
    "shiprocket": "Logistics",
    "dunzo": "Logistics",
    "ola": "Automotive",
    "uber": "Logistics",
    "rapido": "Logistics",
    "byju's": "Education",
    "51talk": "Education",
    "unacademy": "Education",
    "vedantu": "Education",
    "toppr": "Education",
    "upgrad": "Education",
    "simplilearn": "Education",
    "great learning": "Education",
    "accenture": "Consulting",
    "infosys": "Consulting",
    "wipro": "Consulting",
    "tcs": "Consulting",
    "hcl": "Consulting",
    "cognizant": "Consulting",
    "capgemini": "Consulting",
    "tech mahindra": "Consulting",
    "mphasis": "Consulting",
}

CURATED_MULTI_INDUSTRY_STARTER: List[Dict[str, Any]] = [
    {"name": "HDFC Bank", "industry": "Finance", "office_locations": ["Bengaluru", "Mumbai"]},
    {"name": "ICICI Bank", "industry": "Finance", "office_locations": ["Bengaluru", "Mumbai"]},
    {"name": "Zerodha", "industry": "Finance", "office_locations": ["Bengaluru"]},
    {"name": "Apollo Hospitals", "industry": "Healthcare", "office_locations": ["Bengaluru", "Chennai"]},
    {"name": "Manipal Hospitals", "industry": "Healthcare", "office_locations": ["Bengaluru", "Mangaluru"]},
    {"name": "Biocon", "industry": "Healthcare", "office_locations": ["Bengaluru"]},
    {"name": "Dr. Reddy's Laboratories", "industry": "Healthcare", "office_locations": ["Hyderabad", "Bengaluru"]},
    {"name": "Tata Motors", "industry": "Automotive", "office_locations": ["Pune", "Dharwad", "Bengaluru"]},
    {"name": "Bosch India", "industry": "Manufacturing", "office_locations": ["Bengaluru", "Bidadi"]},
    {"name": "TVS Motor Company", "industry": "Automotive", "office_locations": ["Hosur", "Mysuru", "Bengaluru"]},
    {"name": "Ather Energy", "industry": "Automotive", "office_locations": ["Bengaluru"]},
    {"name": "Titan Company", "industry": "Retail", "office_locations": ["Bengaluru", "Hosur"]},
    {"name": "Hindustan Unilever", "industry": "FMCG", "office_locations": ["Mumbai", "Bengaluru"]},
    {"name": "ITC Limited", "industry": "FMCG", "office_locations": ["Kolkata", "Bengaluru"]},
    {"name": "Blue Dart", "industry": "Logistics", "office_locations": ["Mumbai", "Bengaluru"]},
    {"name": "Deloitte", "industry": "Consulting", "office_locations": ["Bengaluru", "Hyderabad"]},
    {"name": "Bharti Airtel", "industry": "Telecommunications", "office_locations": ["Gurugram", "Bengaluru"]},
    {"name": "Tejas Networks", "industry": "Telecommunications", "office_locations": ["Bengaluru"]},
    {"name": "Jio", "industry": "Telecommunications", "office_locations": ["Navi Mumbai", "Bengaluru"]},
]


class CompanyDiscoveryService:
    """Service for multi-industry company storage, SSRF-safe verification, and ATS discovery."""

    def __init__(self, fetcher: Optional[SafeHttpFetcher] = None) -> None:
        self.fetcher = fetcher or SafeHttpFetcher()

    def create_or_get_company(
        self,
        db: Session,
        name: str,
        industry: str = "Technology",
        company_size: Optional[str] = None,
        website_url: Optional[str] = None,
        careers_url: Optional[str] = None,
        ats_provider: str = "unknown",
        ats_slug: Optional[str] = None,
        office_locations: Optional[List[str]] = None,
        discovery_source: str = "manual",
    ) -> Tuple[Company, bool]:
        """Create a company record if normalized_name does not exist; return (company, created)."""
        clean_name = name.strip()
        norm_name = normalize_company_name(clean_name)
        if not norm_name:
            raise ValueError("Company name must contain alphanumeric characters.")

        if website_url:
            validate_public_url(str(website_url))
        if careers_url:
            validate_public_url(str(careers_url))

        existing = db.query(Company).filter(Company.normalized_name == norm_name).first()
        if existing:
            return existing, False

        detected_provider, detected_slug = detect_ats_from_url(str(careers_url) if careers_url else None)
        final_provider = ats_provider if ats_provider != "unknown" else detected_provider
        final_slug = ats_slug or detected_slug

        company = Company(
            name=clean_name,
            normalized_name=norm_name,
            industry=industry.strip() or "Technology",
            company_size=company_size,
            website_url=str(website_url) if website_url else None,
            careers_url=str(careers_url) if careers_url else None,
            ats_provider=final_provider,
            ats_slug=final_slug,
            office_locations=list(office_locations or []),
            discovery_source=discovery_source,
            verification_status="UNVERIFIED",
        )
        db.add(company)
        db.commit()
        db.refresh(company)
        return company, True

    def seed_companies(self, db: Session) -> Dict[str, Any]:
        """Idempotently import existing portal registry, ATS slugs, and multi-industry starter list."""
        from app.collectors.greenhouse_india_collector import GreenhouseIndiaJobSource
        from app.collectors.lever_india_collector import LeverIndiaJobSource

        inserted = 0
        updated = 0
        skipped = 0

        existing_by_norm: Dict[str, Company] = {
            c.normalized_name: c for c in db.query(Company).all()
        }

        # 1. Import all entries from existing COMPANY_PORTAL_REGISTRY
        for raw_key, career_url in COMPANY_PORTAL_REGISTRY.items():
            display_name = raw_key.title() if raw_key.islower() else raw_key
            norm = normalize_company_name(display_name)
            industry = _REGISTRY_INDUSTRIES.get(raw_key.lower(), "Technology")
            provider, slug = detect_ats_from_url(career_url)

            if norm in existing_by_norm:
                skipped += 1
                continue

            comp = Company(
                name=display_name,
                normalized_name=norm,
                industry=industry,
                careers_url=career_url,
                ats_provider=provider if provider != "unknown" else "custom",
                ats_slug=slug,
                discovery_source="seed_registry",
                verification_status="UNVERIFIED",
                verification_notes="Seeded from existing company_portal_registry; awaiting HTTP verification.",
            )
            db.add(comp)
            existing_by_norm[norm] = comp
            inserted += 1

        # 2. Import Greenhouse slugs (preserve original slug & official boards URL)
        for gh_slug in GreenhouseIndiaJobSource.GREENHOUSE_COMPANIES:
            norm = normalize_company_name(gh_slug)
            gh_url = f"https://boards.greenhouse.io/{gh_slug}"
            if norm in existing_by_norm:
                comp = existing_by_norm[norm]
                changed = False
                if comp.ats_provider in ("unknown", "custom") and not comp.ats_slug:
                    comp.ats_provider = "greenhouse"
                    comp.ats_slug = gh_slug
                    changed = True
                if not comp.careers_url:
                    comp.careers_url = gh_url
                    changed = True
                if changed:
                    updated += 1
                else:
                    skipped += 1
                continue

            comp = Company(
                name=gh_slug.title(),
                normalized_name=norm,
                industry=_REGISTRY_INDUSTRIES.get(gh_slug.lower(), "Technology"),
                careers_url=gh_url,
                ats_provider="greenhouse",
                ats_slug=gh_slug,
                discovery_source="seed_greenhouse",
                verification_status="UNVERIFIED",
                verification_notes="Seeded from Greenhouse company list; awaiting verification.",
            )
            db.add(comp)
            existing_by_norm[norm] = comp
            inserted += 1

        # 3. Import Lever slugs
        for lever_slug in LeverIndiaJobSource.LEVER_COMPANIES:
            norm = normalize_company_name(lever_slug)
            lever_url = f"https://jobs.lever.co/{lever_slug}"
            if norm in existing_by_norm:
                comp = existing_by_norm[norm]
                changed = False
                if comp.ats_provider in ("unknown", "custom") and not comp.ats_slug:
                    comp.ats_provider = "lever"
                    comp.ats_slug = lever_slug
                    changed = True
                if not comp.careers_url:
                    comp.careers_url = lever_url
                    changed = True
                if changed:
                    updated += 1
                else:
                    skipped += 1
                continue

            comp = Company(
                name=lever_slug.title(),
                normalized_name=norm,
                industry=_REGISTRY_INDUSTRIES.get(lever_slug.lower(), "Technology"),
                careers_url=lever_url,
                ats_provider="lever",
                ats_slug=lever_slug,
                discovery_source="seed_lever",
                verification_status="UNVERIFIED",
                verification_notes="Seeded from Lever company list; awaiting verification.",
            )
            db.add(comp)
            existing_by_norm[norm] = comp
            inserted += 1

        # 4. Curated multi-industry starter list (no fabricated URLs)
        for entry in CURATED_MULTI_INDUSTRY_STARTER:
            norm = normalize_company_name(entry["name"])
            if norm in existing_by_norm:
                skipped += 1
                continue
            comp = Company(
                name=entry["name"],
                normalized_name=norm,
                industry=entry["industry"],
                office_locations=entry.get("office_locations", []),
                ats_provider="unknown",
                discovery_source="curated_multi_industry_seed",
                verification_status="UNVERIFIED",
                verification_notes="Curated starter company; career URL not yet provided or verified.",
            )
            db.add(comp)
            existing_by_norm[norm] = comp
            inserted += 1

        db.commit()

        all_companies = db.query(Company).all()
        by_industry: Dict[str, int] = {}
        by_status: Dict[str, int] = {}
        for c in all_companies:
            by_industry[c.industry] = by_industry.get(c.industry, 0) + 1
            by_status[c.verification_status] = by_status.get(c.verification_status, 0) + 1

        return {
            "status": "success",
            "inserted": inserted,
            "updated": updated,
            "skipped": skipped,
            "total_companies": len(all_companies),
            "by_industry": by_industry,
            "by_verification_status": by_status,
        }

    async def verify_company(self, company: Company, db: Session) -> Company:
        """Verify a company's career page / ATS board using SSRF-safe HTTP and ownership evidence."""
        now = datetime.now(timezone.utc)
        company_tokens = [
            tok for tok in normalize_company_name(company.name).split() if len(tok) >= 3
        ]
        evidence: Dict[str, Any] = {
            "checked_urls": [],
            "ownership_signals": [],
            "ats_detected": None,
        }

        website_linked_career: Optional[str] = None
        website_domain = _registrable_domain(company.website_url)

        # Step 1: If website_url is provided, inspect it for official links to careers/ATS
        if company.website_url:
            try:
                site_res = await self.fetcher.fetch(company.website_url)
                evidence["checked_urls"].append(
                    {"url": site_res.final_url, "status_code": site_res.status_code}
                )
                blocked_reason = _is_access_blocked(site_res.status_code, site_res.body_text)
                if blocked_reason:
                    company.verification_status = "UNVERIFIED"
                    company.verification_http_status = site_res.status_code
                    company.verification_notes = blocked_reason
                    company.verification_evidence = evidence
                    company.last_verified_at = now
                    db.commit()
                    db.refresh(company)
                    return company
                if site_res.status_code == 200:
                    website_domain = _registrable_domain(site_res.final_url) or website_domain
                    link_url, link_provider, link_slug = detect_ats_from_html(
                        site_res.body_text, site_res.final_url
                    )
                    if link_url:
                        website_linked_career = link_url
                        evidence["ownership_signals"].append("linked_from_official_website")
                        if not company.careers_url:
                            company.careers_url = link_url
                        if link_provider != "unknown" and company.ats_provider in ("unknown", "custom"):
                            company.ats_provider = link_provider
                            company.ats_slug = company.ats_slug or link_slug
            except UnsafeURLError as exc:
                company.verification_status = "UNVERIFIED"
                company.verification_notes = f"Unsafe website URL rejected: {exc}"
                company.verification_evidence = evidence
                company.last_verified_at = now
                db.commit()
                db.refresh(company)
                return company
            except Exception as exc:
                logger.warning(f"Website check failed for '{company.name}': {exc}")

        target_url = company.careers_url
        if not target_url:
            company.verification_status = "UNVERIFIED"
            company.verification_notes = "No career URL available to verify."
            company.verification_evidence = evidence
            company.last_verified_at = now
            db.commit()
            db.refresh(company)
            return company

        # Detect ATS from target career URL
        url_provider, url_slug = detect_ats_from_url(target_url)
        if url_provider != "unknown":
            company.ats_provider = url_provider
            company.ats_slug = company.ats_slug or url_slug
            evidence["ats_detected"] = url_provider

        # Step 2: Fetch official public ATS JSON API when applicable, or the career page HTML
        probe_url = target_url
        if company.ats_provider == "greenhouse" and company.ats_slug:
            probe_url = f"https://boards-api.greenhouse.io/v1/boards/{company.ats_slug}/jobs"
        elif company.ats_provider == "lever" and company.ats_slug:
            probe_url = f"https://api.lever.co/v0/postings/{company.ats_slug}?mode=json"
        elif company.ats_provider == "ashby" and company.ats_slug:
            probe_url = f"https://api.ashbyhq.com/posting-api/job-board/{company.ats_slug}"

        try:
            res = await self.fetcher.fetch(probe_url)
        except UnsafeURLError as exc:
            company.verification_status = "UNVERIFIED"
            company.verification_notes = f"Unsafe career URL rejected: {exc}"
            company.verification_evidence = evidence
            company.last_verified_at = now
            db.commit()
            db.refresh(company)
            return company
        except Exception as exc:
            company.verification_status = "UNREACHABLE"
            company.verification_http_status = None
            company.verification_notes = f"Career URL unreachable: {exc}"
            company.verification_evidence = evidence
            company.last_verified_at = now
            db.commit()
            db.refresh(company)
            return company

        evidence["checked_urls"].append({"url": res.final_url, "status_code": res.status_code})
        company.verification_http_status = res.status_code

        blocked_reason = _is_access_blocked(res.status_code, res.body_text)
        if blocked_reason:
            company.verification_status = "UNVERIFIED"
            company.verification_notes = blocked_reason
            company.verification_evidence = evidence
            company.last_verified_at = now
            db.commit()
            db.refresh(company)
            return company

        if res.status_code >= 400:
            company.verification_status = "UNREACHABLE"
            company.verification_notes = f"Career URL returned HTTP {res.status_code}."
            company.verification_evidence = evidence
            company.last_verified_at = now
            db.commit()
            db.refresh(company)
            return company

        # Step 3: Evaluate BOTH board/page validity AND company ownership relationship.
        # HTTP 200 alone NEVER proves ownership.
        body_lower = (res.body_text or "").lower()
        careers_domain = _registrable_domain(res.final_url)

        if website_linked_career and (
            website_linked_career.rstrip("/") == target_url.rstrip("/")
            or (company.ats_slug and company.ats_slug in website_linked_career.lower())
        ):
            evidence["ownership_signals"].append("website_links_to_career_board")

        if website_domain and careers_domain and (
            careers_domain == website_domain or careers_domain.endswith("." + website_domain)
        ):
            evidence["ownership_signals"].append("same_official_domain")

        if company_tokens and any(tok in careers_domain for tok in company_tokens):
            evidence["ownership_signals"].append("company_token_in_domain")

        if company.ats_provider in ("greenhouse", "lever", "ashby"):
            valid_ats_json = False
            try:
                data = json.loads(res.body_text)
                if company.ats_provider == "greenhouse" and isinstance(data, dict) and "jobs" in data:
                    valid_ats_json = True
                elif company.ats_provider == "lever" and isinstance(data, list):
                    valid_ats_json = True
                elif company.ats_provider == "ashby" and isinstance(data, dict) and (
                    "jobs" in data or "jobPostings" in data
                ):
                    valid_ats_json = True
            except Exception:
                valid_ats_json = False

            if not valid_ats_json:
                company.verification_status = "UNVERIFIED"
                company.verification_notes = (
                    f"HTTP 200 received from {company.ats_provider}, but valid ATS job feed JSON was not found."
                )
                company.verification_evidence = evidence
                company.last_verified_at = now
                db.commit()
                db.refresh(company)
                return company

            # Confirm slug or board content relates to company name/website
            if company.ats_slug and any(tok in company.ats_slug for tok in company_tokens):
                evidence["ownership_signals"].append("company_token_in_ats_slug")
            if company_tokens and any(tok in body_lower for tok in company_tokens):
                evidence["ownership_signals"].append("company_name_in_ats_payload")

            if evidence["ownership_signals"]:
                company.verification_status = "VERIFIED"
                company.verification_notes = (
                    f"Verified {company.ats_provider} ATS board ({len(evidence['ownership_signals'])} ownership signal(s))."
                )
            else:
                company.verification_status = "UNVERIFIED"
                company.verification_notes = (
                    "ATS endpoint returned HTTP 200, but ownership relationship to this company could not be confirmed."
                )
        else:
            # Custom / Workday / SmartRecruiters HTML page
            soup = BeautifulSoup(res.body_text or "", "html.parser")
            title_text = (soup.title.string if soup.title and soup.title.string else "").lower()
            h1_text = " ".join(h.get_text(" ", strip=True).lower() for h in soup.find_all("h1")[:3])
            has_job_schema, jsonld_company_match = _extract_jsonld_job_signals(
                res.body_text, company_tokens
            )
            has_career_keywords = has_job_schema or any(
                kw in body_lower
                for kw in ("open positions", "current openings", "careers", "job openings", "join our team", "apply")
            )

            if company.ats_slug and any(tok in company.ats_slug for tok in company_tokens):
                evidence["ownership_signals"].append("company_token_in_ats_slug")

            if jsonld_company_match or any(tok in title_text or tok in h1_text for tok in company_tokens):
                evidence["ownership_signals"].append("company_name_in_page_metadata")

            # Also check if custom page embeds an ATS board link
            embedded_url, emb_provider, emb_slug = detect_ats_from_html(res.body_text, res.final_url)
            if emb_provider != "unknown" and emb_provider != "custom":
                company.ats_provider = emb_provider
                company.ats_slug = company.ats_slug or emb_slug
                evidence["ats_detected"] = emb_provider
                evidence["embedded_ats_url"] = embedded_url
            elif company.ats_provider == "unknown" and has_career_keywords:
                company.ats_provider = "custom"

            if has_career_keywords and evidence["ownership_signals"]:
                company.verification_status = "VERIFIED"
                company.verification_notes = (
                    f"Verified {company.ats_provider} career page with ownership and job content signals."
                )
            else:
                company.verification_status = "UNVERIFIED"
                company.verification_notes = (
                    "Page returned HTTP 200, but lacked sufficient career content or company ownership evidence."
                )

        company.verification_evidence = evidence
        company.last_verified_at = now
        db.commit()
        db.refresh(company)
        return company

    async def discover_and_verify(
        self,
        db: Session,
        name: str,
        industry: str = "Technology",
        website_url: Optional[str] = None,
        careers_url: Optional[str] = None,
        office_locations: Optional[List[str]] = None,
    ) -> Company:
        """Create or fetch company, discover career/ATS page if website_url provided, and verify."""
        company, _created = self.create_or_get_company(
            db=db,
            name=name,
            industry=industry,
            website_url=website_url,
            careers_url=careers_url,
            office_locations=office_locations,
            discovery_source="career_page_discovery",
        )
        if website_url and not company.website_url:
            validate_public_url(website_url)
            company.website_url = website_url
            db.commit()
        if careers_url and not company.careers_url:
            validate_public_url(careers_url)
            company.careers_url = careers_url
            db.commit()

        return await self.verify_company(company=company, db=db)


company_discovery_service = CompanyDiscoveryService()
