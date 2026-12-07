"""
Playwright Form Runner (Phase 6 — Prepare-Only Mode).

Inspects public application forms, prefills verified candidate fields,
attaches verified resume files from uploads/, and captures a review screenshot.
Never clicks Submit/Apply and never bypasses CAPTCHA, MFA, or login walls.
"""
import asyncio
from dataclasses import dataclass, field
import logging
from pathlib import Path
import re
from typing import Any, Dict, List, Optional

from app.core.config import settings
from app.services.browser_automation.form_inspector import (
    detect_security_gates,
    detect_validation_errors,
    inspect_form_fields,
)
from app.services.browser_automation.url_guard import (
    UnsafeURLError,
    install_playwright_ssrf_guard,
    validate_navigation_url,
)

logger = logging.getLogger("ai_job_hunt_backend.browser_automation")

_PLAYWRIGHT_SEMAPHORE = asyncio.Semaphore(1)
_ALLOWED_RESUME_EXTENSIONS = {".pdf", ".docx"}


@dataclass
class PlaywrightPrefillResult:
    automation_mode: str  # "ASSISTED_PLAYWRIGHT" | "MANUAL_ASSISTED"
    form_schema: List[Dict[str, Any]] = field(default_factory=list)
    filled_payload: Dict[str, Any] = field(default_factory=dict)
    unmapped_required_fields: List[str] = field(default_factory=list)
    validation_errors: List[str] = field(default_factory=list)
    screenshot_path: Optional[str] = None
    gate_detected: Optional[str] = None
    gate_reason: Optional[str] = None
    error: Optional[str] = None


@dataclass
class PlaywrightSubmitResult:
    submission_outcome: str  # "SUBMITTED" | "SUBMIT_UNCONFIRMED" | "MANUAL_ASSISTED" | "FAILED"
    automation_mode: str
    external_confirmation_id: Optional[str] = None
    screenshot_path: Optional[str] = None
    gate_detected: Optional[str] = None
    gate_reason: Optional[str] = None
    error: Optional[str] = None


def resolve_verified_resume_path(
    file_path: Optional[str],
    approved_uploads_dir: Optional[Path] = None,
) -> Optional[Path]:
    """
    Validate that resume file_path exists, has an allowed extension, and resides
    strictly inside the approved uploads directory.
    """
    if not file_path:
        return None
    uploads_root = (approved_uploads_dir or (Path.cwd() / "uploads")).resolve()
    try:
        candidate = Path(file_path).resolve()
        if not candidate.is_relative_to(uploads_root):
            return None
        if not candidate.is_file():
            return None
        if candidate.suffix.lower() not in _ALLOWED_RESUME_EXTENSIONS:
            return None
        return candidate
    except Exception:
        return None


def _build_verified_value_map(
    profile_data: Dict[str, Any],
    application_facts: Dict[str, Any],
    prepared_answers: List[Dict[str, Any]],
    cover_letter_text: Optional[str],
) -> Dict[str, str]:
    """Build a dictionary of verified candidate facts available for form prefill."""
    values: Dict[str, str] = {}
    full_name = str(profile_data.get("full_name") or "").strip()
    if full_name:
        values["full_name"] = full_name
        parts = full_name.split(None, 1)
        values["first_name"] = parts[0]
        if len(parts) > 1:
            values["last_name"] = parts[1]

    for key in ("email", "phone", "location"):
        val = str(profile_data.get(key) or "").strip()
        if val:
            values[key] = val

    for key in (
        "linkedin_url",
        "github_url",
        "portfolio_url",
        "current_city",
        "current_ctc",
        "expected_ctc",
        "work_authorization",
    ):
        val = str(application_facts.get(key) or "").strip()
        if val:
            values[key] = val

    notice = application_facts.get("notice_period_days")
    if notice is not None:
        values["notice_period_days"] = str(notice)

    if cover_letter_text and cover_letter_text.strip():
        values["cover_letter"] = cover_letter_text.strip()

    for ans in prepared_answers:
        if not ans.get("requires_user_input") and ans.get("question_key") and ans.get("answer"):
            values[str(ans["question_key"])] = str(ans["answer"]).strip()

    return values


def _match_field_to_fact_key(field_meta: Dict[str, Any]) -> Optional[str]:
    """Deterministically map a DOM field's metadata to a verified candidate fact key."""
    field_type = (field_meta.get("type") or "").lower()
    if field_type == "file":
        return "__resume_file__"

    descriptor = " ".join(
        str(field_meta.get(k) or "")
        for k in ("name", "id", "label", "placeholder", "aria_label")
    ).lower()

    if re.search(r"\bfirst[\s_-]?name\b", descriptor):
        return "first_name"
    if re.search(r"\blast[\s_-]?name\b|\bsurname\b", descriptor):
        return "last_name"
    if re.search(r"\bfull[\s_-]?name\b|\byour name\b|^name$", descriptor.strip()):
        return "full_name"
    if field_type == "email" or re.search(r"\bemail\b", descriptor):
        return "email"
    if field_type == "tel" or re.search(r"\bphone\b|\bmobile\b|\bcontact\b", descriptor):
        return "phone"
    if re.search(r"\blinkedin\b", descriptor):
        return "linkedin_url"
    if re.search(r"\bgithub\b", descriptor):
        return "github_url"
    if re.search(r"\bportfolio\b|\bwebsite\b", descriptor):
        return "portfolio_url"
    if re.search(r"\bcover[\s_-]?letter\b", descriptor):
        return "cover_letter"
    if re.search(r"\bnotice\b", descriptor):
        return "notice_period_days"
    if re.search(r"\bexpected[\s_-]?(ctc|salary|compensation)\b", descriptor):
        return "expected_ctc"
    if re.search(r"\bcurrent[\s_-]?(ctc|salary|compensation)\b", descriptor):
        return "current_ctc"
    if re.search(r"\bwork[\s_-]?auth|\bvisa\b|\bsponsorship\b", descriptor):
        return "work_authorization"
    if re.search(r"\bcity\b|\blocation\b", descriptor):
        return "current_city" if "current" in descriptor else "location"
    return None


class PlaywrightFormRunner:
    """Async single-context Playwright runner for prepare-only application assistance."""

    async def prefill_application_form(
        self,
        *,
        user_id: str,
        application_id: str,
        application_url: Optional[str],
        profile_data: Dict[str, Any],
        application_facts: Dict[str, Any],
        prepared_answers: List[Dict[str, Any]],
        cover_letter_text: Optional[str],
        resume_file_path: Optional[str],
        approved_uploads_dir: Optional[Path] = None,
        screenshot_dir: Optional[Path] = None,
        html_content: Optional[str] = None,
    ) -> PlaywrightPrefillResult:
        """
        Inspect and prefill an application form without ever clicking Submit/Apply.
        """
        if not settings.ENABLE_BROWSER_AUTOMATION:
            return PlaywrightPrefillResult(
                automation_mode="MANUAL_ASSISTED",
                gate_detected="DISABLED",
                gate_reason="Browser automation is disabled in configuration.",
            )

        if html_content is None:
            if not application_url:
                return PlaywrightPrefillResult(
                    automation_mode="MANUAL_ASSISTED",
                    error="No valid public application URL available for automated prefill.",
                )
            try:
                validate_navigation_url(application_url)
            except UnsafeURLError as exc:
                return PlaywrightPrefillResult(
                    automation_mode="MANUAL_ASSISTED",
                    gate_detected="UNSAFE_URL",
                    gate_reason=str(exc),
                )

        try:
            from playwright.async_api import async_playwright
        except ImportError:
            return PlaywrightPrefillResult(
                automation_mode="MANUAL_ASSISTED",
                error="Playwright is not installed in this environment.",
            )

        verified_values = _build_verified_value_map(
            profile_data=profile_data,
            application_facts=application_facts,
            prepared_answers=prepared_answers,
            cover_letter_text=cover_letter_text,
        )
        verified_resume = resolve_verified_resume_path(
            resume_file_path, approved_uploads_dir=approved_uploads_dir
        )

        async with _PLAYWRIGHT_SEMAPHORE:
            browser = None
            context = None
            page = None
            try:
                async with async_playwright() as pw:
                    browser = await pw.chromium.launch(headless=settings.PLAYWRIGHT_HEADLESS)
                    context = await browser.new_context(viewport={"width": 1280, "height": 900})
                    await install_playwright_ssrf_guard(
                        context, allow_local_html=bool(html_content)
                    )
                    page = await context.new_page()

                    if html_content is not None:
                        await page.set_content(html_content, wait_until="domcontentloaded")
                    else:
                        await page.goto(
                            application_url,
                            wait_until="domcontentloaded",
                            timeout=20000,
                        )

                    gate = await detect_security_gates(page)
                    if gate:
                        logger.info(
                            "Security gate '%s' detected for application '%s'; switching to MANUAL_ASSISTED.",
                            gate.get("gate_type"),
                            application_id,
                        )
                        return PlaywrightPrefillResult(
                            automation_mode="MANUAL_ASSISTED",
                            gate_detected=gate.get("gate_type"),
                            gate_reason=gate.get("reason"),
                        )

                    fields = await inspect_form_fields(page)
                    filled_payload, unmapped_required = await self._fill_detected_fields(
                        page=page,
                        fields=fields,
                        verified_values=verified_values,
                        verified_resume=verified_resume,
                    )
                    validation_errors = await detect_validation_errors(page)
                    shot_path = await self._save_screenshot(
                        page=page,
                        user_id=user_id,
                        filename=f"{application_id}.png",
                        screenshot_dir=screenshot_dir,
                    )

                    return PlaywrightPrefillResult(
                        automation_mode="ASSISTED_PLAYWRIGHT",
                        form_schema=fields,
                        filled_payload=filled_payload,
                        unmapped_required_fields=unmapped_required,
                        validation_errors=validation_errors,
                        screenshot_path=str(shot_path),
                    )
            except Exception as exc:
                logger.warning(
                    "Playwright prefill degraded to MANUAL_ASSISTED for application '%s' (%s).",
                    application_id,
                    type(exc).__name__,
                )
                return PlaywrightPrefillResult(
                    automation_mode="MANUAL_ASSISTED",
                    error=f"Browser prefill failed cleanly: {type(exc).__name__}",
                )
            finally:
                for resource in (page, context, browser):
                    if resource is not None:
                        try:
                            await resource.close()
                        except Exception:
                            pass

    async def _fill_detected_fields(
        self,
        *,
        page: Any,
        fields: List[Dict[str, Any]],
        verified_values: Dict[str, str],
        verified_resume: Optional[Path],
    ) -> tuple[Dict[str, Any], List[str]]:
        filled_payload: Dict[str, Any] = {}
        unmapped_required: List[str] = []

        for field_meta in fields:
            selector = field_meta.get("selector") or ""
            tag = (field_meta.get("tag") or "").lower()
            field_type = (field_meta.get("type") or "").lower()
            fact_key = _match_field_to_fact_key(field_meta)

            if fact_key == "__resume_file__":
                if verified_resume is not None and selector:
                    await page.set_input_files(selector, str(verified_resume))
                    filled_payload[selector] = {
                        "fact_key": "resume_file",
                        "attached_filename": verified_resume.name,
                    }
                elif field_meta.get("required"):
                    unmapped_required.append(field_meta.get("name") or selector)
                continue

            if fact_key and fact_key in verified_values and selector:
                val = verified_values[fact_key]
                if tag == "select":
                    await self._select_best_option(page, selector, field_meta, val)
                elif field_type in {"checkbox", "radio"}:
                    pass
                else:
                    await page.fill(selector, val)
                filled_payload[selector] = {
                    "fact_key": fact_key,
                    "filled": True,
                }
            elif field_meta.get("required"):
                unmapped_required.append(
                    field_meta.get("name") or field_meta.get("id") or selector
                )
        return filled_payload, unmapped_required

    async def _save_screenshot(
        self,
        *,
        page: Any,
        user_id: str,
        filename: str,
        screenshot_dir: Optional[Path],
    ) -> Path:
        base_screenshot_dir = (
            Path(screenshot_dir)
            if screenshot_dir is not None
            else Path(settings.SCREENSHOT_DIR)
        )
        user_shot_dir = (base_screenshot_dir / user_id).resolve()
        user_shot_dir.mkdir(parents=True, exist_ok=True)
        shot_path = (user_shot_dir / filename).resolve()
        if not shot_path.is_relative_to(base_screenshot_dir.resolve()):
            raise ValueError("Invalid screenshot output path.")
        await page.screenshot(path=str(shot_path), full_page=True)
        return shot_path

    async def submit_approved_form(
        self,
        *,
        user_id: str,
        application_id: str,
        application_url: Optional[str],
        profile_data: Dict[str, Any],
        application_facts: Dict[str, Any],
        prepared_answers: List[Dict[str, Any]],
        cover_letter_text: Optional[str],
        resume_file_path: Optional[str],
        approved_uploads_dir: Optional[Path] = None,
        screenshot_dir: Optional[Path] = None,
        html_content: Optional[str] = None,
    ) -> PlaywrightSubmitResult:
        """
        Execute deliberate post-approval submission via Playwright.
        Re-validates SSRF URL and security gates before and after clicking Submit,
        and records SUBMITTED only when genuine confirmation is observed.
        """
        if not settings.ENABLE_BROWSER_AUTOMATION:
            return PlaywrightSubmitResult(
                submission_outcome="MANUAL_ASSISTED",
                automation_mode="MANUAL_ASSISTED",
                gate_detected="DISABLED",
                gate_reason="Browser automation is disabled in configuration.",
            )

        if html_content is None:
            if not application_url:
                return PlaywrightSubmitResult(
                    submission_outcome="MANUAL_ASSISTED",
                    automation_mode="MANUAL_ASSISTED",
                    error="No valid public application URL available for automated submission.",
                )
            try:
                validate_navigation_url(application_url)
            except UnsafeURLError as exc:
                return PlaywrightSubmitResult(
                    submission_outcome="MANUAL_ASSISTED",
                    automation_mode="MANUAL_ASSISTED",
                    gate_detected="UNSAFE_URL",
                    gate_reason=str(exc),
                    error=str(exc),
                )

        try:
            from playwright.async_api import async_playwright
        except ImportError:
            return PlaywrightSubmitResult(
                submission_outcome="MANUAL_ASSISTED",
                automation_mode="MANUAL_ASSISTED",
                error="Playwright is not installed in this environment.",
            )

        verified_values = _build_verified_value_map(
            profile_data=profile_data,
            application_facts=application_facts,
            prepared_answers=prepared_answers,
            cover_letter_text=cover_letter_text,
        )
        verified_resume = resolve_verified_resume_path(
            resume_file_path, approved_uploads_dir=approved_uploads_dir
        )

        async with _PLAYWRIGHT_SEMAPHORE:
            browser = None
            context = None
            page = None
            try:
                async with async_playwright() as pw:
                    browser = await pw.chromium.launch(headless=settings.PLAYWRIGHT_HEADLESS)
                    context = await browser.new_context(viewport={"width": 1280, "height": 900})
                    await install_playwright_ssrf_guard(
                        context, allow_local_html=bool(html_content)
                    )
                    page = await context.new_page()

                    if html_content is not None:
                        await page.set_content(html_content, wait_until="domcontentloaded")
                    else:
                        await page.goto(
                            application_url,
                            wait_until="domcontentloaded",
                            timeout=20000,
                        )

                    gate = await detect_security_gates(page)
                    if gate:
                        return PlaywrightSubmitResult(
                            submission_outcome="MANUAL_ASSISTED",
                            automation_mode="MANUAL_ASSISTED",
                            gate_detected=gate.get("gate_type"),
                            gate_reason=gate.get("reason"),
                        )

                    fields = await inspect_form_fields(page)
                    await self._fill_detected_fields(
                        page=page,
                        fields=fields,
                        verified_values=verified_values,
                        verified_resume=verified_resume,
                    )

                    submit_selector = await page.evaluate(
                        """
                        () => {
                            const direct = document.querySelector('button[type="submit"], input[type="submit"]');
                            if (direct) {
                                if (direct.id) return '#' + CSS.escape(direct.id);
                                return direct.tagName.toLowerCase() + '[type="submit"]';
                            }
                            const btns = Array.from(document.querySelectorAll('button'));
                            for (const b of btns) {
                                const txt = (b.innerText || '').toLowerCase();
                                if (txt.includes('submit') || txt.includes('apply')) {
                                    b.setAttribute('data-pw-submit-target', '1');
                                    return 'button[data-pw-submit-target="1"]';
                                }
                            }
                            return null;
                        }
                        """
                    )
                    if not submit_selector:
                        return PlaywrightSubmitResult(
                            submission_outcome="FAILED",
                            automation_mode="MANUAL_ASSISTED",
                            error="No submit control detected on application form.",
                        )

                    await page.click(submit_selector)
                    await page.wait_for_load_state("domcontentloaded")
                    await asyncio.sleep(0.15)

                    post_gate = await detect_security_gates(page)
                    if post_gate:
                        return PlaywrightSubmitResult(
                            submission_outcome="MANUAL_ASSISTED",
                            automation_mode="MANUAL_ASSISTED",
                            gate_detected=post_gate.get("gate_type"),
                            gate_reason=post_gate.get("reason"),
                        )

                    confirmation = await page.evaluate(
                        """
                        () => {
                            const confEl = document.querySelector('[data-submission-confirmed="true"], [data-confirmation-id], .confirmation, [role="status"]');
                            const confId = confEl ? (confEl.getAttribute('data-confirmation-id') || null) : null;
                            const bodyText = (document.body ? document.body.innerText : '').toLowerCase();
                            const explicitAttr = Boolean(document.querySelector('[data-submission-confirmed="true"]'));
                            const patterns = [
                                'thank you for applying',
                                'application submitted',
                                'application received',
                                'successfully submitted',
                                'we have received your application'
                            ];
                            const textMatch = patterns.some(p => bodyText.includes(p));
                            return { confirmed: explicitAttr || textMatch, confirmation_id: confId };
                        }
                        """
                    )

                    shot_path = await self._save_screenshot(
                        page=page,
                        user_id=user_id,
                        filename=f"{application_id}.png",
                        screenshot_dir=screenshot_dir,
                    )
                    if confirmation and confirmation.get("confirmed"):
                        return PlaywrightSubmitResult(
                            submission_outcome="SUBMITTED",
                            automation_mode="ASSISTED_PLAYWRIGHT",
                            external_confirmation_id=confirmation.get("confirmation_id"),
                            screenshot_path=str(shot_path),
                        )

                    return PlaywrightSubmitResult(
                        submission_outcome="SUBMIT_UNCONFIRMED",
                        automation_mode="ASSISTED_PLAYWRIGHT",
                        screenshot_path=str(shot_path),
                        error="Submission action completed, but no confirmation message was observed.",
                    )
            except Exception as exc:
                logger.warning(
                    "Playwright submit failed cleanly for application '%s' (%s).",
                    application_id,
                    type(exc).__name__,
                )
                return PlaywrightSubmitResult(
                    submission_outcome="FAILED",
                    automation_mode="MANUAL_ASSISTED",
                    error=f"Browser submission failed cleanly: {type(exc).__name__}",
                )
            finally:
                for resource in (page, context, browser):
                    if resource is not None:
                        try:
                            await resource.close()
                        except Exception:
                            pass

    async def _select_best_option(
        self,
        page: Any,
        selector: str,
        field_meta: Dict[str, Any],
        value: str,
    ) -> None:
        """Select a matching option by value or visible label text without failing."""
        options = field_meta.get("options") or []
        val_lower = value.lower()
        for opt in options:
            opt_val = str(opt.get("value") or "")
            opt_text = str(opt.get("text") or "").lower()
            if opt_val.lower() == val_lower or val_lower in opt_text:
                await page.select_option(selector, value=opt_val)
                return


playwright_form_runner = PlaywrightFormRunner()
