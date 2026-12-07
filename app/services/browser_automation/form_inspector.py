"""
DOM form field & security-gate inspector for Playwright pages.

Detects CAPTCHAs, Cloudflare challenges, MFA/OTP prompts, and login walls so
automation halts immediately instead of attempting to bypass security gates.
"""
from typing import Any, Dict, List, Optional


_SECURITY_GATE_JS = """
() => {
    const bodyText = (document.body ? document.body.innerText : '').toLowerCase();
    const titleText = (document.title || '').toLowerCase();
    const combined = titleText + ' ' + bodyText;

    // 1. CAPTCHA / anti-bot widgets
    const captchaSelectors = [
        'iframe[src*="recaptcha"]',
        'iframe[src*="hcaptcha"]',
        'iframe[src*="challenges.cloudflare.com"]',
        'iframe[src*="turnstile"]',
        '.g-recaptcha',
        '.h-captcha',
        '.cf-turnstile',
        '[data-sitekey]'
    ];
    for (const sel of captchaSelectors) {
        if (document.querySelector(sel)) {
            return { gate_type: 'CAPTCHA', reason: 'Detected CAPTCHA or anti-bot challenge widget.' };
        }
    }
    if (
        combined.includes('verify you are human') ||
        combined.includes('checking your browser') ||
        combined.includes('attention required! | cloudflare')
    ) {
        return { gate_type: 'CAPTCHA', reason: 'Detected anti-bot verification challenge text.' };
    }

    // 2. MFA / OTP prompts
    if (document.querySelector('input[autocomplete="one-time-code"]')) {
        return { gate_type: 'MFA_OTP', reason: 'Detected one-time-code / MFA input field.' };
    }
    const otpInputs = Array.from(document.querySelectorAll('input'));
    for (const inp of otpInputs) {
        const meta = [inp.name, inp.id, inp.placeholder, inp.getAttribute('aria-label')]
            .filter(Boolean)
            .join(' ')
            .toLowerCase();
        if (meta.includes('otp') || meta.includes('verification code') || meta.includes('2fa')) {
            return { gate_type: 'MFA_OTP', reason: 'Detected MFA / OTP verification field.' };
        }
    }

    // 3. Login / password wall
    if (document.querySelector('input[type="password"]')) {
        return { gate_type: 'LOGIN_WALL', reason: 'Detected password input indicating a login wall.' };
    }
    if (
        combined.includes('sign in to apply') ||
        combined.includes('log in to continue') ||
        combined.includes('login required')
    ) {
        return { gate_type: 'LOGIN_WALL', reason: 'Detected authentication/login requirement.' };
    }

    return null;
}
"""

_INSPECT_FIELDS_JS = """
() => {
    const fields = [];
    const elements = document.querySelectorAll('input, textarea, select');
    let idx = 0;
    for (const el of elements) {
        const tag = el.tagName.toLowerCase();
        const type = (el.getAttribute('type') || (tag === 'textarea' ? 'textarea' : tag)).toLowerCase();
        if (type === 'hidden' || type === 'password' || type === 'submit' || type === 'button' || type === 'reset') {
            continue;
        }
        const id = el.id || '';
        const name = el.getAttribute('name') || '';
        const placeholder = el.getAttribute('placeholder') || '';
        const ariaLabel = el.getAttribute('aria-label') || '';
        let labelText = '';
        if (id) {
            const lbl = document.querySelector(`label[for="${CSS.escape(id)}"]`);
            if (lbl) labelText = (lbl.innerText || '').trim();
        }
        if (!labelText) {
            const parentLabel = el.closest('label');
            if (parentLabel) labelText = (parentLabel.innerText || '').trim();
        }
        let selector = '';
        if (id) {
            selector = `#${CSS.escape(id)}`;
        } else if (name) {
            selector = `${tag}[name="${name.replace(/"/g, '\\"')}"]`;
        } else {
            el.setAttribute('data-pw-field-idx', String(idx));
            selector = `${tag}[data-pw-field-idx="${idx}"]`;
        }
        const options = tag === 'select'
            ? Array.from(el.options).map(o => ({ value: o.value, text: (o.text || '').trim() }))
            : [];
        fields.push({
            tag,
            type,
            id,
            name,
            label: labelText,
            placeholder,
            aria_label: ariaLabel,
            required: el.hasAttribute('required') || el.getAttribute('aria-required') === 'true',
            selector,
            options,
        });
        idx += 1;
    }
    return fields;
}
"""

_VALIDATION_ERRORS_JS = """
() => {
    const errors = [];
    const invalidEls = document.querySelectorAll('[aria-invalid="true"], .error, .invalid-feedback, [role="alert"]');
    for (const el of invalidEls) {
        const text = (el.innerText || el.getAttribute('aria-errormessage') || '').trim();
        if (text && !errors.includes(text)) {
            errors.push(text.slice(0, 200));
        }
    }
    return errors;
}
"""


async def detect_security_gates(page: Any) -> Optional[Dict[str, str]]:
    """Return gate metadata if CAPTCHA, MFA/OTP, or login wall is detected, else None."""
    result = await page.evaluate(_SECURITY_GATE_JS)
    return result if isinstance(result, dict) else None


async def inspect_form_fields(page: Any) -> List[Dict[str, Any]]:
    """Extract visible fillable form fields and metadata from the current DOM."""
    result = await page.evaluate(_INSPECT_FIELDS_JS)
    return result if isinstance(result, list) else []


async def detect_validation_errors(page: Any) -> List[str]:
    """Collect visible validation error messages after form prefill."""
    result = await page.evaluate(_VALIDATION_ERRORS_JS)
    return result if isinstance(result, list) else []
