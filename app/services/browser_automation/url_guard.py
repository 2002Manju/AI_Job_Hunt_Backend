"""
SSRF and public-URL guard for Playwright browser navigation.

Reuses the DNS, literal-IP, and hostname validation rules from company_discovery
and enforces redirect/sub-request interception inside Playwright contexts.
"""
from typing import Any
from urllib.parse import urlparse

from app.services.company_discovery import (
    UnsafeURLError,
    resolve_and_validate_host,
    validate_public_url,
)

_BLOCKED_PLACEHOLDER_HOSTS = {"example.com", "www.example.com"}


def validate_navigation_url(url: str) -> str:
    """Validate URL syntax, public hostname, and DNS resolution before Playwright navigation."""
    cleaned = validate_public_url(url)
    parsed = urlparse(cleaned)
    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if hostname in _BLOCKED_PLACEHOLDER_HOSTS:
        raise UnsafeURLError(f"Placeholder domain '{hostname}' is not a valid application URL.")

    port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)
    resolve_and_validate_host(hostname, port)
    return cleaned


async def install_playwright_ssrf_guard(
    context: Any,
    allow_local_html: bool = False,
) -> None:
    """Abort any Playwright navigation or redirect targeting private/local/non-HTTP(S) endpoints."""

    async def _route_handler(route: Any) -> None:
        req_url = route.request.url or ""
        parsed = urlparse(req_url)
        scheme = (parsed.scheme or "").lower()

        if allow_local_html and scheme in {"about", "data"}:
            await route.continue_()
            return

        if scheme not in {"http", "https"}:
            await route.abort()
            return

        try:
            validate_navigation_url(req_url)
        except UnsafeURLError:
            await route.abort()
            return

        await route.continue_()

    await context.route("**/*", _route_handler)
