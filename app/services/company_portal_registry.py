# company_portal_registry.py
"""
Company Career Portal Registry — Maps company names to their official career page URLs.
Used to provide direct apply links instead of Google Search fallbacks.
"""

COMPANY_PORTAL_REGISTRY = {
    # Indian Unicorns & Large Tech
    "razorpay": "https://razorpay.com/jobs/",
    "cred": "https://careers.cred.club/",
    "phonepe": "https://www.phonepe.com/en-in/careers/",
    "zomato": "https://www.zomato.com/careers",
    "swiggy": "https://careers.swiggy.com/",
    "flipkart": "https://www.flipkartcareers.com/",
    "paytm": "https://paytm.com/careers/",
    "meesho": "https://meesho.io/careers",
    "groww": "https://careers.groww.in/",
    "zepto": "https://www.zepto.team/careers",
    "blinkit": "https://blinkit.com/jobs",
    "ola": "https://ola.jobs/",
    "uber": "https://www.uber.com/in/en/careers/",
    "amazon": "https://www.amazon.jobs/",
    "google": "https://careers.google.com/",
    "microsoft": "https://careers.microsoft.com/",
    "meta": "https://www.metacareers.com/",
    "apple": "https://jobs.apple.com/",
    "netflix": "https://jobs.netflix.com/",
    "adobe": "https://careers.adobe.com/",
    "oracle": "https://careers.oracle.com/",
    "salesforce": "https://www.salesforce.com/company/careers/",
    "infosys": "https://www.infosys.com/careers/",
    "wipro": "https://careers.wipro.com/",
    "tcs": "https://ibegin.tcs.com/",
    "hcl": "https://www.hcltech.com/careers",
    "accenture": "https://www.accenture.com/in-en/careers",
    "cognizant": "https://careers.cognizant.com/",
    "capgemini": "https://www.capgemini.com/in-en/careers/",
    "tech mahindra": "https://careers.techmahindra.com/",
    "mphasis": "https://careers.mphasis.com/",
    "freshworks": "https://careers.freshworks.com/",
    "zoho": "https://careers.zohocorp.com/",
    "byju's": "https://byjus.com/careers/",
    "udaan": "https://udaan.com/careers.html",
    "nykaa": "https://careers.nykaa.com/",
    "dunzo": "https://dunzo.hire.trakstar.com/",
    "lenskart": "https://careers.lenskart.com/",
    "instamojo": "https://www.instamojo.com/careers/",
    "sharechat": "https://sharechat.com/careers",
    "moj": "https://sharechat.com/careers",
    "github": "https://github.com/about/careers",
    "gitlab": "https://about.gitlab.com/jobs/",
    "stripe": "https://stripe.com/jobs",
    "elastic": "https://www.elastic.co/about/careers",
    "mongodb": "https://www.mongodb.com/careers",
    "hashicorp": "https://www.hashicorp.com/jobs",
    "atlassian": "https://www.atlassian.com/company/careers",
    "slack": "https://slack.com/careers",
    "notion": "https://www.notion.so/careers",
    "figma": "https://www.figma.com/careers/",
    "vercel": "https://vercel.com/careers",
    "supabase": "https://supabase.com/careers",
    "hasura": "https://hasura.io/careers/",
    "postman": "https://www.postman.com/company/careers/",
    "browserstack": "https://www.browserstack.com/careers",
    "clevertap": "https://clevertap.com/careers/",
    "chargebee": "https://www.chargebee.com/careers/",
    "darwinbox": "https://darwinbox.com/about-us/careers",
    "leadsquared": "https://www.leadsquared.com/careers/",
    "exotel": "https://exotel.com/careers/",
    "setu": "https://setu.co/careers",
    "recko": "https://www.recko.io/careers",
    "juspay": "https://juspay.in/careers",
    "m2p fintech": "https://m2pfintech.com/careers/",
    "smallcase": "https://smallcase.com/careers",
    "koo": "https://www.kooapp.com/careers",
    "rapido": "https://www.rapido.bike/careers",
    "porter": "https://porter.in/careers",
    "licious": "https://licious.in/careers",
    "blackbuck": "https://blackbuck.com/careers.html",
    "delhivery": "https://careers.delhivery.com/",
    "shiprocket": "https://www.shiprocket.in/career/",
    "unicommerce": "https://unicommerce.com/about/careers/",
    "51talk": "https://www.51talk.com/careers/",
    "unacademy": "https://unacademy.com/careers",
    "vedantu": "https://www.vedantu.com/careers",
    "toppr": "https://toppr.com/careers",
    "mettl": "https://mettl.com/careers/",
    "hackerearth": "https://www.hackerearth.com/about/jobs/",
    "hackerrank": "https://www.hackerrank.com/careers",
    "testbook": "https://testbook.com/careers",
    "upgrad": "https://www.upgrad.com/careers/",
    "simplilearn": "https://www.simplilearn.com/careers",
    "great learning": "https://www.mygreatlearning.com/careers",
}


import re
from typing import Dict, Optional

# Suffixes stripped safely only at the end of a company name; geographic
# identifiers like "India" are intentionally preserved so distinct entities
# (e.g. "Acme" vs "Acme India") are not blindly merged.
_LEGAL_SUFFIX_PATTERNS = (
    r"\bprivate\s+limited\b",
    r"\bpvt\.?\s*ltd\.?\b",
    r"\bpublic\s+limited\b",
    r"\blimited\b",
    r"\bltd\.?\b",
    r"\bincorporated\b",
    r"\binc\.?\b",
    r"\bcorporation\b",
    r"\bcorp\.?\b",
    r"\bllc\b",
    r"\bllp\b",
    r"\bplc\b",
    r"\bgmbh\b",
    r"\bpte\.?\s*ltd\.?\b",
)


def normalize_company_name(company_name: str) -> str:
    """Deterministically normalize a company name without stripping geographic identifiers."""
    if not company_name:
        return ""
    text = company_name.strip().lower()
    text = text.replace("'", "").replace("’", "")
    text = re.sub(r"[,.;:()\[\]{}]+", " ", text)
    changed = True
    while changed:
        changed = False
        for pat in _LEGAL_SUFFIX_PATTERNS:
            updated = re.sub(rf"(?:\s*{pat})\s*$", "", text, flags=re.IGNORECASE).strip()
            if updated != text:
                text = updated
                changed = True
    text = re.sub(r"[^\w\s&+-]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def get_direct_career_url(company_name: str) -> Optional[str]:
    """
    Returns the direct career page URL for a known company, or None if not in registry
    or if matching would be ambiguous.
    """
    if not company_name:
        return None
    clean = company_name.lower().strip()
    # 1. Exact lowercase match
    if clean in COMPANY_PORTAL_REGISTRY:
        return COMPANY_PORTAL_REGISTRY[clean]

    # 2. Exact normalized match (legal suffixes removed, geography preserved)
    norm_target = normalize_company_name(company_name)
    if not norm_target:
        return None

    normalized_map: Dict[str, str] = {}
    for key, url in COMPANY_PORTAL_REGISTRY.items():
        norm_key = normalize_company_name(key)
        if norm_key:
            normalized_map[norm_key] = url

    if norm_target in normalized_map:
        return normalized_map[norm_target]

    # 3. Controlled whole-token match only when length >= 3 and strictly unambiguous
    target_tokens = set(norm_target.split())
    candidates = []
    for norm_key, url in normalized_map.items():
        if len(norm_key) < 3:
            continue
        key_tokens = norm_key.split()
        # Match only when every token of the registry key appears as a whole token
        # in the input (e.g. "Razorpay Software" -> "razorpay"), never partial substring.
        if all(tok in target_tokens for tok in key_tokens):
            candidates.append((norm_key, url))

    if len(candidates) == 1:
        return candidates[0][1]
    return None
