"""Deterministic Location Normalization and Eligibility Engine.

Evaluates job postings against strict Karnataka / India-remote / Hybrid-India
location rules without inventing missing locations or treating bare "Remote"
as automatically India-eligible.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, List, Literal, Optional, Tuple

WorkMode = Literal["REMOTE", "HYBRID", "ONSITE", "UNKNOWN"]
RemoteScope = Literal["INDIA_REMOTE", "GLOBAL_REMOTE", "FOREIGN_ONLY", "UNKNOWN"]
LocationEligibility = Literal["ELIGIBLE", "LOCATION_VERIFICATION_REQUIRED", "EXCLUDED"]
LocationPriority = Optional[Literal["P1", "P2", "P3", "P4"]]

PRIORITY_SCORE_MAP: Dict[str, float] = {
    "P1": 10.0,
    "P2": 9.0,
    "P3": 8.0,
    "P4": 6.0,
}
VERIFICATION_REQUIRED_SCORE = 3.0
EXCLUDED_SCORE = 0.0

BENGALURU_ALIASES = ("bengaluru", "bangalore", "blr")

KARNATAKA_CITY_ALIASES: Dict[str, str] = {
    "mysuru": "Mysuru",
    "mysore": "Mysuru",
    "hubballi": "Hubballi",
    "hubli": "Hubballi",
    "dharwad": "Dharwad",
    "belagavi": "Belagavi",
    "belgaum": "Belagavi",
    "mangaluru": "Mangaluru",
    "mangalore": "Mangaluru",
    "tumakuru": "Tumakuru",
    "tumkur": "Tumakuru",
    "shivamogga": "Shivamogga",
    "shimoga": "Shivamogga",
    "davangere": "Davangere",
    "davanagere": "Davangere",
    "ballari": "Ballari",
    "bellary": "Ballari",
    "udupi": "Udupi",
    "kalaburagi": "Kalaburagi",
    "gulbarga": "Kalaburagi",
    "bidar": "Bidar",
    "raichur": "Raichur",
    "hassan": "Hassan",
    "mandya": "Mandya",
    "kolar": "Kolar",
    "chitradurga": "Chitradurga",
    "chikkamagaluru": "Chikkamagaluru",
    "chikmagalur": "Chikkamagaluru",
    "karwar": "Karwar",
    "vijayanagara": "Vijayanagara",
    "vijayapura": "Vijayapura",
    "bijapur": "Vijayapura",
    "bagalkot": "Bagalkot",
    "gadag": "Gadag",
    "haveri": "Haveri",
    "kodagu": "Kodagu",
    "madikeri": "Madikeri",
    "ramanagara": "Ramanagara",
    "chikkaballapur": "Chikkaballapur",
    "yadgir": "Yadgir",
    "koppal": "Koppal",
    "chamarajanagar": "Chamarajanagar",
}

OTHER_INDIA_CITY_STATES: Dict[str, Tuple[str, str]] = {
    "hyderabad": ("Hyderabad", "Telangana"),
    "secunderabad": ("Secunderabad", "Telangana"),
    "warangal": ("Warangal", "Telangana"),
    "pune": ("Pune", "Maharashtra"),
    "mumbai": ("Mumbai", "Maharashtra"),
    "navi mumbai": ("Navi Mumbai", "Maharashtra"),
    "thane": ("Thane", "Maharashtra"),
    "nagpur": ("Nagpur", "Maharashtra"),
    "nashik": ("Nashik", "Maharashtra"),
    "chennai": ("Chennai", "Tamil Nadu"),
    "coimbatore": ("Coimbatore", "Tamil Nadu"),
    "madurai": ("Madurai", "Tamil Nadu"),
    "gurugram": ("Gurugram", "Haryana"),
    "gurgaon": ("Gurugram", "Haryana"),
    "faridabad": ("Faridabad", "Haryana"),
    "noida": ("Noida", "Uttar Pradesh"),
    "greater noida": ("Greater Noida", "Uttar Pradesh"),
    "lucknow": ("Lucknow", "Uttar Pradesh"),
    "kanpur": ("Kanpur", "Uttar Pradesh"),
    "new delhi": ("New Delhi", "Delhi"),
    "delhi": ("Delhi", "Delhi"),
    "delhi ncr": ("Delhi NCR", "Delhi NCR"),
    "ncr": ("Delhi NCR", "Delhi NCR"),
    "kolkata": ("Kolkata", "West Bengal"),
    "ahmedabad": ("Ahmedabad", "Gujarat"),
    "gandhinagar": ("Gandhinagar", "Gujarat"),
    "surat": ("Surat", "Gujarat"),
    "vadodara": ("Vadodara", "Gujarat"),
    "jaipur": ("Jaipur", "Rajasthan"),
    "udaipur": ("Udaipur", "Rajasthan"),
    "kochi": ("Kochi", "Kerala"),
    "cochin": ("Kochi", "Kerala"),
    "thiruvananthapuram": ("Thiruvananthapuram", "Kerala"),
    "trivandrum": ("Thiruvananthapuram", "Kerala"),
    "chandigarh": ("Chandigarh", "Chandigarh"),
    "mohali": ("Mohali", "Punjab"),
    "indore": ("Indore", "Madhya Pradesh"),
    "bhopal": ("Bhopal", "Madhya Pradesh"),
    "bhubaneswar": ("Bhubaneswar", "Odisha"),
    "visakhapatnam": ("Visakhapatnam", "Andhra Pradesh"),
    "vizag": ("Visakhapatnam", "Andhra Pradesh"),
    "vijayawada": ("Vijayawada", "Andhra Pradesh"),
    "guwahati": ("Guwahati", "Assam"),
    "patna": ("Patna", "Bihar"),
    "ranchi": ("Ranchi", "Jharkhand"),
    "dehradun": ("Dehradun", "Uttarakhand"),
    "panaji": ("Panaji", "Goa"),
}

OTHER_INDIA_STATES: Dict[str, str] = {
    "telangana": "Telangana",
    "maharashtra": "Maharashtra",
    "tamil nadu": "Tamil Nadu",
    "haryana": "Haryana",
    "uttar pradesh": "Uttar Pradesh",
    "west bengal": "West Bengal",
    "gujarat": "Gujarat",
    "rajasthan": "Rajasthan",
    "kerala": "Kerala",
    "punjab": "Punjab",
    "madhya pradesh": "Madhya Pradesh",
    "odisha": "Odisha",
    "andhra pradesh": "Andhra Pradesh",
    "assam": "Assam",
    "bihar": "Bihar",
    "jharkhand": "Jharkhand",
    "uttarakhand": "Uttarakhand",
    "goa": "Goa",
}

FOREIGN_TERMS: Dict[str, str] = {
    "united states": "United States",
    "u.s.a": "United States",
    "u.s.": "United States",
    "usa": "United States",
    "san francisco": "United States",
    "new york": "United States",
    "seattle": "United States",
    "austin": "United States",
    "boston": "United States",
    "chicago": "United States",
    "california": "United States",
    "texas": "United States",
    "united kingdom": "United Kingdom",
    "london": "United Kingdom",
    "england": "United Kingdom",
    "scotland": "United Kingdom",
    "canada": "Canada",
    "toronto": "Canada",
    "vancouver": "Canada",
    "ontario": "Canada",
    "australia": "Australia",
    "sydney": "Australia",
    "melbourne": "Australia",
    "germany": "Germany",
    "berlin": "Germany",
    "munich": "Germany",
    "france": "France",
    "paris": "France",
    "netherlands": "Netherlands",
    "amsterdam": "Netherlands",
    "ireland": "Ireland",
    "dublin": "Ireland",
    "switzerland": "Switzerland",
    "sweden": "Sweden",
    "poland": "Poland",
    "spain": "Spain",
    "italy": "Italy",
    "european union": "Europe",
    "europe": "Europe",
    "emea": "EMEA",
    "latam": "LATAM",
    "americas": "Americas",
    "north america": "North America",
    "south america": "South America",
    "singapore": "Singapore",
    "japan": "Japan",
    "tokyo": "Japan",
    "hong kong": "Hong Kong",
    "dubai": "United Arab Emirates",
    "united arab emirates": "United Arab Emirates",
    "uae": "United Arab Emirates",
    "saudi arabia": "Saudi Arabia",
    "qatar": "Qatar",
    "new zealand": "New Zealand",
    "philippines": "Philippines",
    "vietnam": "Vietnam",
    "indonesia": "Indonesia",
    "malaysia": "Malaysia",
    "brazil": "Brazil",
    "mexico": "Mexico",
}

FOREIGN_CODE_PATTERNS: Tuple[Tuple[re.Pattern, str], ...] = (
    (re.compile(r"(?:^|[\s,\-/(])us(?:$|[\s,\-/):])", re.IGNORECASE), "United States"),
    (re.compile(r"(?:^|[\s,\-/(])uk(?:$|[\s,\-/):])", re.IGNORECASE), "United Kingdom"),
    (re.compile(r"(?:^|[\s,\-/(])eu(?:$|[\s,\-/):])", re.IGNORECASE), "Europe"),
    (re.compile(r"\bus[- ]only\b", re.IGNORECASE), "United States"),
    (re.compile(r"\buk[- ]only\b", re.IGNORECASE), "United Kingdom"),
    (re.compile(r"\beu[- ]only\b", re.IGNORECASE), "Europe"),
    (re.compile(r"\bcanada[- ]only\b", re.IGNORECASE), "Canada"),
)

INDIA_REMOTE_PATTERNS = (
    re.compile(r"\bindia[- ]remote\b", re.IGNORECASE),
    re.compile(r"\bremote\b.*\bindia\b", re.IGNORECASE),
    re.compile(r"\bindia\b.*\bremote\b", re.IGNORECASE),
    re.compile(r"\banywhere in india\b", re.IGNORECASE),
    re.compile(r"\bacross india\b", re.IGNORECASE),
    re.compile(r"\bpan[- ]?india\b", re.IGNORECASE),
    re.compile(r"\ball india\b", re.IGNORECASE),
)

FOREIGN_REMOTE_RESTRICTION_PATTERNS: Tuple[Tuple[re.Pattern, str], ...] = (
    (
        re.compile(
            r"\b(?:only|must|restricted|authorized|eligible|reside|located|based)\b.{0,40}\b(?:united states|usa|u\.s\.|us|uk|united kingdom|canada|europe|eu|emea|latam|australia|germany|singapore)\b",
            re.IGNORECASE,
        ),
        "Restricted to applicants outside India",
    ),
    (
        re.compile(
            r"\b(?:remote)\s*[-–:|(/]\s*(?:us|usa|u\.s\.|united states|uk|united kingdom|canada|europe|eu|emea|latam|australia)\b",
            re.IGNORECASE,
        ),
        "Remote restricted to foreign country/region",
    ),
    (
        re.compile(
            r"\b(?:united states|usa|u\.s\.|uk|united kingdom|canada|europe|emea|latam|australia)\s+remote\b",
            re.IGNORECASE,
        ),
        "Remote restricted to foreign country/region",
    ),
)

HYBRID_RE = re.compile(
    r"\bhybrid\b(?!\s*(?:cloud|app|mobile|architecture|database|infrastructure))"
    r"|\b\d+\s*(?:days?|x)\s*(?:a|per)?\s*week\s*(?:in|at)\s*(?:the\s*)?office\b"
    r"|\bflexible\s+office\b",
    re.IGNORECASE,
)
REMOTE_RE = re.compile(
    r"\bfully\s+remote\b|\b100%\s+remote\b|\bremote[- ]first\b|\bwork\s+from\s+home\b"
    r"|\bwfh\b|\btelecommute\b|\banywhere\s+in\s+india\b"
    r"|\bremote\b(?!\s*(?:desktop|server|control|sensing|access|monitoring|execution|procedure))",
    re.IGNORECASE,
)
ONSITE_RE = re.compile(
    r"\bon[- ]?site\b|\bin[- ]?office\b|\bwork\s+from\s+office\b|\bwfo\b"
    r"|\b100%\s+in[- ]?office\b|\bwalk[- ]?in\b",
    re.IGNORECASE,
)
GLOBAL_REMOTE_RE = re.compile(
    r"\b(?:worldwide|global\s+remote|work\s+from\s+anywhere|anywhere\s+in\s+the\s+world)\b",
    re.IGNORECASE,
)

SELECTABLE_MULTI_OFFICE_RE = re.compile(
    r"\b(?:any\s+of\s+(?:our|these)\s+offices|multiple\s+(?:office\s+)?locations|"
    r"choice\s+of\s+(?:office|location)|preferred\s+office|open\s+to\s+any\s+location|"
    r"either\s+[a-z\s]+\s+or\s+[a-z\s]+)\b",
    re.IGNORECASE,
)
SINGLE_OFFICE_MANDATE_RE = re.compile(
    r"\b(?:must\s+be\s+based\s+in|relocate\s+to|primary\s+location\s*[:\-]|"
    r"role\s+is\s+based\s+in|reporting\s+to|on[- ]?site\s+in|onsite\s+in)\s+([a-z\s]+)",
    re.IGNORECASE,
)


def _contains_term(text: str, term: str) -> bool:
    return bool(re.search(r"\b" + re.escape(term) + r"\b", text, re.IGNORECASE))


@dataclass(frozen=True)
class LocationEvaluation:
    original_location: str
    work_mode: WorkMode
    city: Optional[str]
    state: Optional[str]
    country: Optional[str]
    remote_scope: RemoteScope
    location_eligibility: LocationEligibility
    location_priority: LocationPriority
    location_reason: str
    location_score: float


class LocationEngine:
    """Centralized, deterministic location normalization and eligibility engine."""

    def evaluate(
        self,
        location: Optional[str],
        title: Optional[str] = None,
        description: Optional[str] = None,
        is_remote: Optional[bool] = None,
    ) -> LocationEvaluation:
        raw_loc = (location or "").strip()
        raw_title = (title or "").strip()
        raw_desc = (description or "").strip()

        loc_lower = raw_loc.lower()
        loc_and_title = f"{raw_loc} {raw_title}".strip()
        combined_text = f"{raw_loc} {raw_title} {raw_desc[:1500]}".strip()

        work_mode = self._detect_work_mode(raw_loc, raw_title, raw_desc, is_remote)
        cities_found = self._extract_indian_cities(raw_loc)
        # If location string had no city, check title for explicit city cues
        if not cities_found and raw_title:
            cities_found = self._extract_indian_cities(raw_title)

        foreign_country = self._detect_foreign_country(raw_loc)
        if not foreign_country and not raw_loc:
            foreign_country = self._detect_foreign_country(raw_title, allow_short_codes=False)
        has_india_mention = self._has_india_mention(loc_and_title) or bool(cities_found)
        has_india_in_desc = any(p.search(raw_desc[:1500]) for p in INDIA_REMOTE_PATTERNS)

        # Check explicit foreign-only remote restrictions in description as well
        foreign_remote_restriction = self._detect_foreign_remote_restriction(combined_text)

        # 1. Missing / empty location without explicit city or India remote signal
        if not raw_loc and not cities_found and not has_india_in_desc and not foreign_country:
            if foreign_remote_restriction:
                return self._excluded(
                    raw_loc, work_mode, None, None, foreign_remote_restriction,
                    "FOREIGN_ONLY",
                    f"Excluded: Remote eligibility appears restricted outside India ({foreign_remote_restriction}).",
                )
            return self._verification_required(
                raw_loc, work_mode, None, None, None,
                "GLOBAL_REMOTE" if GLOBAL_REMOTE_RE.search(loc_and_title) else "UNKNOWN",
                "Verification required: Job location is missing, so India eligibility cannot be confirmed.",
            )

        # 2. Foreign country location or explicit foreign-only remote without India eligibility
        if foreign_remote_restriction and not has_india_mention and not has_india_in_desc:
            return self._excluded(
                raw_loc,
                work_mode if work_mode != "UNKNOWN" else "REMOTE",
                None,
                None,
                foreign_country or "Foreign",
                "FOREIGN_ONLY",
                f"Excluded: {foreign_remote_restriction}.",
            )

        if foreign_country and not has_india_mention and not has_india_in_desc:
            remote_scope: RemoteScope = "FOREIGN_ONLY" if work_mode == "REMOTE" else "UNKNOWN"
            reason = (
                f"Excluded: Remote job restricted to {foreign_country} (outside India)."
                if work_mode == "REMOTE"
                else f"Excluded: Job is located in {foreign_country} (outside India)."
            )
            return self._excluded(
                raw_loc,
                work_mode if work_mode != "UNKNOWN" else "ONSITE",
                None,
                None,
                foreign_country,
                remote_scope,
                reason,
            )

        # 3. Multiple distinct Indian cities in location/title (e.g. "Bengaluru / Hyderabad / Pune")
        if len(cities_found) > 1:
            return self._evaluate_multi_city(
                raw_loc=raw_loc,
                cities_found=cities_found,
                work_mode=work_mode,
                combined_text=combined_text,
            )

        # 4. Single Indian city identified
        if len(cities_found) == 1:
            city_name, state_name = cities_found[0]
            effective_mode = work_mode if work_mode != "UNKNOWN" else "ONSITE"

            if city_name == "Bengaluru":
                r_scope: RemoteScope = "INDIA_REMOTE" if effective_mode == "REMOTE" else "UNKNOWN"
                return LocationEvaluation(
                    original_location=raw_loc,
                    work_mode=effective_mode,
                    city="Bengaluru",
                    state="Karnataka",
                    country="India",
                    remote_scope=r_scope,
                    location_eligibility="ELIGIBLE",
                    location_priority="P1",
                    location_reason=f"Priority 1 (Bengaluru): Confirmed Bengaluru, Karnataka opportunity ({effective_mode}).",
                    location_score=PRIORITY_SCORE_MAP["P1"],
                )

            if state_name == "Karnataka":
                r_scope = "INDIA_REMOTE" if effective_mode == "REMOTE" else "UNKNOWN"
                return LocationEvaluation(
                    original_location=raw_loc,
                    work_mode=effective_mode,
                    city=city_name,
                    state="Karnataka",
                    country="India",
                    remote_scope=r_scope,
                    location_eligibility="ELIGIBLE",
                    location_priority="P2",
                    location_reason=f"Priority 2 (Karnataka): Confirmed {city_name}, Karnataka opportunity ({effective_mode}).",
                    location_score=PRIORITY_SCORE_MAP["P2"],
                )

            # Outside Karnataka (identified Indian city/state)
            if effective_mode == "HYBRID":
                return LocationEvaluation(
                    original_location=raw_loc,
                    work_mode="HYBRID",
                    city=city_name,
                    state=state_name,
                    country="India",
                    remote_scope="UNKNOWN",
                    location_eligibility="ELIGIBLE",
                    location_priority="P4",
                    location_reason=f"Priority 4 (Hybrid India): Hybrid position with identifiable office in {city_name}, {state_name}.",
                    location_score=PRIORITY_SCORE_MAP["P4"],
                )

            if effective_mode == "REMOTE":
                if any(p.search(combined_text) for p in INDIA_REMOTE_PATTERNS) and "anywhere in india" in combined_text.lower():
                    return LocationEvaluation(
                        original_location=raw_loc,
                        work_mode="REMOTE",
                        city=city_name,
                        state=state_name,
                        country="India",
                        remote_scope="INDIA_REMOTE",
                        location_eligibility="ELIGIBLE",
                        location_priority="P3",
                        location_reason="Priority 3 (India Remote): Fully remote role explicitly open anywhere in India.",
                        location_score=PRIORITY_SCORE_MAP["P3"],
                    )
                return self._verification_required(
                    raw_loc,
                    "REMOTE",
                    city_name,
                    state_name,
                    "India",
                    "UNKNOWN",
                    f"Verification required: Marked remote but tied to {city_name}, {state_name}; confirm if India-wide remote or local presence is required.",
                )

            return self._excluded(
                raw_loc,
                "ONSITE",
                city_name,
                state_name,
                "India",
                "UNKNOWN",
                f"Excluded: On-site position in {city_name}, {state_name} (outside Karnataka).",
            )

        # 5. State-level Karnataka without city
        if _contains_term(loc_and_title, "karnataka"):
            effective_mode = work_mode if work_mode != "UNKNOWN" else "ONSITE"
            return LocationEvaluation(
                original_location=raw_loc,
                work_mode=effective_mode,
                city=None,
                state="Karnataka",
                country="India",
                remote_scope="INDIA_REMOTE" if effective_mode == "REMOTE" else "UNKNOWN",
                location_eligibility="ELIGIBLE",
                location_priority="P2",
                location_reason=f"Priority 2 (Karnataka): Confirmed Karnataka opportunity ({effective_mode}).",
                location_score=PRIORITY_SCORE_MAP["P2"],
            )

        # 6. India-wide Remote (explicitly open to India without restricting outside India)
        is_india_remote = (
            work_mode == "REMOTE" and (has_india_mention or has_india_in_desc)
        ) or any(p.search(loc_and_title) for p in INDIA_REMOTE_PATTERNS)

        if is_india_remote:
            return LocationEvaluation(
                original_location=raw_loc,
                work_mode="REMOTE",
                city=None,
                state=None,
                country="India",
                remote_scope="INDIA_REMOTE",
                location_eligibility="ELIGIBLE",
                location_priority="P3",
                location_reason="Priority 3 (India Remote): Fully remote opportunity explicitly open to applicants in India.",
                location_score=PRIORITY_SCORE_MAP["P3"],
            )

        # 7. Hybrid outside Karnataka where city/office is unclear (e.g. "Hybrid - India")
        if work_mode == "HYBRID":
            detected_state = self._detect_other_india_state(loc_and_title)
            return self._verification_required(
                raw_loc,
                "HYBRID",
                None,
                detected_state,
                "India" if (has_india_mention or detected_state) else None,
                "UNKNOWN",
                "Verification required: Hybrid role does not clearly specify the office city/location.",
            )

        # 8. Bare Remote / Work From Home / Global Remote without India confirmation
        if work_mode == "REMOTE":
            scope: RemoteScope = "GLOBAL_REMOTE" if GLOBAL_REMOTE_RE.search(combined_text) else "UNKNOWN"
            return self._verification_required(
                raw_loc,
                "REMOTE",
                None,
                None,
                None,
                scope,
                "Verification required: Listed as remote without confirmed eligibility for applicants in India.",
            )

        # 9. Broad "India" or other Indian state without city & not remote
        if has_india_mention:
            detected_state = self._detect_other_india_state(loc_and_title)
            if detected_state and work_mode == "ONSITE":
                return self._excluded(
                    raw_loc,
                    "ONSITE",
                    None,
                    detected_state,
                    "India",
                    "UNKNOWN",
                    f"Excluded: On-site position in {detected_state} (outside Karnataka).",
                )
            return self._verification_required(
                raw_loc,
                work_mode,
                None,
                detected_state,
                "India",
                "UNKNOWN",
                "Verification required: Broad India location without an identifiable city or confirmed India-wide remote scope.",
            )

        # 10. Fallback for ambiguous/unrecognized text
        return self._verification_required(
            raw_loc,
            work_mode,
            None,
            None,
            None,
            "UNKNOWN",
            f"Verification required: Location '{raw_loc}' is ambiguous and India eligibility could not be established.",
        )

    def _detect_work_mode(
        self,
        raw_loc: str,
        raw_title: str,
        raw_desc: str,
        is_remote: Optional[bool],
    ) -> WorkMode:
        # Check location and title first, then bounded description text
        primary_text = f"{raw_loc} {raw_title}".strip()
        desc_snippet = raw_desc[:1500]

        if HYBRID_RE.search(primary_text):
            return "HYBRID"
        if ONSITE_RE.search(primary_text) and not REMOTE_RE.search(primary_text):
            return "ONSITE"
        if REMOTE_RE.search(primary_text):
            return "REMOTE"

        if HYBRID_RE.search(desc_snippet):
            return "HYBRID"
        if REMOTE_RE.search(desc_snippet) and not ONSITE_RE.search(desc_snippet):
            return "REMOTE"
        if ONSITE_RE.search(desc_snippet):
            return "ONSITE"

        if is_remote is True:
            return "REMOTE"

        return "UNKNOWN"

    def _extract_indian_cities(self, text: str) -> List[Tuple[str, str]]:
        if not text:
            return []
        found: List[Tuple[str, str]] = []
        seen_cities = set()

        for alias in BENGALURU_ALIASES:
            if _contains_term(text, alias) and "Bengaluru" not in seen_cities:
                seen_cities.add("Bengaluru")
                found.append(("Bengaluru", "Karnataka"))

        for alias, canonical in KARNATAKA_CITY_ALIASES.items():
            if _contains_term(text, alias) and canonical not in seen_cities:
                seen_cities.add(canonical)
                found.append((canonical, "Karnataka"))

        for alias, (canonical, state) in OTHER_INDIA_CITY_STATES.items():
            if _contains_term(text, alias) and canonical not in seen_cities:
                seen_cities.add(canonical)
                found.append((canonical, state))

        return found

    def _detect_other_india_state(self, text: str) -> Optional[str]:
        for term, state in OTHER_INDIA_STATES.items():
            if _contains_term(text, term):
                return state
        return None

    def _has_india_mention(self, text: str) -> bool:
        if not text:
            return False
        if _contains_term(text, "india") or _contains_term(text, "karnataka"):
            return True
        if any(_contains_term(text, term) for term in ("pan india", "pan-india", "anywhere in india", "across india")):
            return True
        return self._detect_other_india_state(text) is not None

    def _detect_foreign_country(self, text: str, allow_short_codes: bool = True) -> Optional[str]:
        if not text:
            return None
        for term, country in FOREIGN_TERMS.items():
            if _contains_term(text, term):
                return country
        if allow_short_codes:
            for pattern, country in FOREIGN_CODE_PATTERNS:
                if pattern.search(text):
                    return country
        return None

    def _detect_foreign_remote_restriction(self, text: str) -> Optional[str]:
        for pattern, msg in FOREIGN_REMOTE_RESTRICTION_PATTERNS:
            if pattern.search(text):
                return msg
        return None

    def _evaluate_multi_city(
        self,
        raw_loc: str,
        cities_found: List[Tuple[str, str]],
        work_mode: WorkMode,
        combined_text: str,
    ) -> LocationEvaluation:
        city_names = [c[0] for c in cities_found]
        city_list_str = ", ".join(city_names)
        effective_mode: WorkMode = work_mode if work_mode != "UNKNOWN" else "ONSITE"

        # 1. Check if a single specific office is mandated in description/title
        mandate_match = SINGLE_OFFICE_MANDATE_RE.search(combined_text)
        if mandate_match:
            mandated_slice = mandate_match.group(1)
            mandated_cities = self._extract_indian_cities(mandated_slice)
            if len(mandated_cities) == 1:
                m_city, m_state = mandated_cities[0]
                if m_city == "Bengaluru":
                    return LocationEvaluation(
                        original_location=raw_loc,
                        work_mode=effective_mode,
                        city="Bengaluru",
                        state="Karnataka",
                        country="India",
                        remote_scope="INDIA_REMOTE" if effective_mode == "REMOTE" else "UNKNOWN",
                        location_eligibility="ELIGIBLE",
                        location_priority="P1",
                        location_reason=f"Priority 1 (Bengaluru): Multiple cities listed ({city_list_str}), with required office confirmed in Bengaluru.",
                        location_score=PRIORITY_SCORE_MAP["P1"],
                    )
                if m_state == "Karnataka":
                    return LocationEvaluation(
                        original_location=raw_loc,
                        work_mode=effective_mode,
                        city=m_city,
                        state="Karnataka",
                        country="India",
                        remote_scope="INDIA_REMOTE" if effective_mode == "REMOTE" else "UNKNOWN",
                        location_eligibility="ELIGIBLE",
                        location_priority="P2",
                        location_reason=f"Priority 2 (Karnataka): Multiple cities listed ({city_list_str}), with required office confirmed in {m_city}, Karnataka.",
                        location_score=PRIORITY_SCORE_MAP["P2"],
                    )
                if effective_mode == "HYBRID":
                    return LocationEvaluation(
                        original_location=raw_loc,
                        work_mode="HYBRID",
                        city=m_city,
                        state=m_state,
                        country="India",
                        remote_scope="UNKNOWN",
                        location_eligibility="ELIGIBLE",
                        location_priority="P4",
                        location_reason=f"Priority 4 (Hybrid India): Hybrid role requiring office in {m_city}, {m_state}.",
                        location_score=PRIORITY_SCORE_MAP["P4"],
                    )
                return self._excluded(
                    raw_loc,
                    "ONSITE",
                    m_city,
                    m_state,
                    "India",
                    "UNKNOWN",
                    f"Excluded: Multiple cities listed ({city_list_str}), but role requires attendance in {m_city}, {m_state} (outside Karnataka).",
                )

        # 2. Check if multiple offices are explicitly selectable by the candidate
        is_selectable = bool(SELECTABLE_MULTI_OFFICE_RE.search(combined_text)) or bool(
            re.search(r"\b(?:or)\b", raw_loc, re.IGNORECASE)
        )
        if is_selectable:
            if any(c == "Bengaluru" for c, _ in cities_found):
                return LocationEvaluation(
                    original_location=raw_loc,
                    work_mode=effective_mode,
                    city="Bengaluru",
                    state="Karnataka",
                    country="India",
                    remote_scope="INDIA_REMOTE" if effective_mode == "REMOTE" else "UNKNOWN",
                    location_eligibility="ELIGIBLE",
                    location_priority="P1",
                    location_reason=f"Priority 1 (Bengaluru): Selectable multi-office listing including Bengaluru ({city_list_str}).",
                    location_score=PRIORITY_SCORE_MAP["P1"],
                )
            ka_city = next(((c, s) for c, s in cities_found if s == "Karnataka"), None)
            if ka_city:
                return LocationEvaluation(
                    original_location=raw_loc,
                    work_mode=effective_mode,
                    city=ka_city[0],
                    state="Karnataka",
                    country="India",
                    remote_scope="INDIA_REMOTE" if effective_mode == "REMOTE" else "UNKNOWN",
                    location_eligibility="ELIGIBLE",
                    location_priority="P2",
                    location_reason=f"Priority 2 (Karnataka): Selectable multi-office listing including {ka_city[0]}, Karnataka ({city_list_str}).",
                    location_score=PRIORITY_SCORE_MAP["P2"],
                )
            if effective_mode == "HYBRID":
                first_city, first_state = cities_found[0]
                return LocationEvaluation(
                    original_location=raw_loc,
                    work_mode="HYBRID",
                    city=first_city,
                    state=first_state,
                    country="India",
                    remote_scope="UNKNOWN",
                    location_eligibility="ELIGIBLE",
                    location_priority="P4",
                    location_reason=f"Priority 4 (Hybrid India): Selectable hybrid office options ({city_list_str}).",
                    location_score=PRIORITY_SCORE_MAP["P4"],
                )

        # 3. Arrangement unclear (e.g., "Bengaluru / Hyderabad / Pune" without confirming selectability)
        return self._verification_required(
            raw_loc,
            work_mode,
            None,
            None,
            "India",
            "UNKNOWN",
            f"Verification required: Multiple cities listed ({city_list_str}) without confirming whether Bengaluru/Karnataka is selectable or attendance at another office is required.",
        )

    def _verification_required(
        self,
        raw_loc: str,
        work_mode: WorkMode,
        city: Optional[str],
        state: Optional[str],
        country: Optional[str],
        remote_scope: RemoteScope,
        reason: str,
    ) -> LocationEvaluation:
        return LocationEvaluation(
            original_location=raw_loc,
            work_mode=work_mode,
            city=city,
            state=state,
            country=country,
            remote_scope=remote_scope,
            location_eligibility="LOCATION_VERIFICATION_REQUIRED",
            location_priority=None,
            location_reason=reason,
            location_score=VERIFICATION_REQUIRED_SCORE,
        )

    def _excluded(
        self,
        raw_loc: str,
        work_mode: WorkMode,
        city: Optional[str],
        state: Optional[str],
        country: Optional[str],
        remote_scope: RemoteScope,
        reason: str,
    ) -> LocationEvaluation:
        return LocationEvaluation(
            original_location=raw_loc,
            work_mode=work_mode,
            city=city,
            state=state,
            country=country,
            remote_scope=remote_scope,
            location_eligibility="EXCLUDED",
            location_priority=None,
            location_reason=reason,
            location_score=EXCLUDED_SCORE,
        )


location_engine = LocationEngine()
