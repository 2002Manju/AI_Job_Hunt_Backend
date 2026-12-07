"""
Browser Automation package (Phase 6).

Provides SSRF-guarded URL validation, DOM form & security-gate inspection,
and prepare-only Playwright form prefilling without auto-submission.
"""

from app.services.browser_automation.url_guard import (
    UnsafeURLError,
    install_playwright_ssrf_guard,
    validate_navigation_url,
)
from app.services.browser_automation.form_inspector import (
    detect_security_gates,
    detect_validation_errors,
    inspect_form_fields,
)
from app.services.browser_automation.playwright_runner import (
    PlaywrightPrefillResult,
    playwright_form_runner,
    resolve_verified_resume_path,
)

__all__ = [
    "UnsafeURLError",
    "install_playwright_ssrf_guard",
    "validate_navigation_url",
    "detect_security_gates",
    "detect_validation_errors",
    "inspect_form_fields",
    "PlaywrightPrefillResult",
    "playwright_form_runner",
    "resolve_verified_resume_path",
]
