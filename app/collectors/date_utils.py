import re
from datetime import datetime, timedelta, timezone
from typing import Any, Optional


def parse_posted_at(value: Any, now: Optional[datetime] = None) -> Optional[datetime]:
    """Parse common API and relative posting dates into an aware UTC datetime."""
    if value is None or value == "":
        return None

    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)

    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, (int, float)) or (isinstance(value, str) and value.strip().isdigit()):
        timestamp = float(value)
        if timestamp > 10_000_000_000:
            timestamp /= 1000
        try:
            parsed = datetime.fromtimestamp(timestamp, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    else:
        text = str(value).strip()
        lowered = text.lower()
        if lowered == "today":
            return current
        if lowered == "yesterday":
            return current - timedelta(days=1)

        relative = re.search(
            r"(\d+)\s*(minute|hour|day|week)s?\s*(?:ago)?",
            lowered,
        )
        if relative:
            amount = int(relative.group(1))
            unit = relative.group(2)
            delta = {
                "minute": timedelta(minutes=amount),
                "hour": timedelta(hours=amount),
                "day": timedelta(days=amount),
                "week": timedelta(weeks=amount),
            }[unit]
            return current - delta

        normalized = text.replace("Z", "+00:00")
        try:
            parsed = datetime.fromisoformat(normalized)
        except ValueError:
            parsed = None
            for date_format in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%b %d, %Y", "%B %d, %Y"):
                try:
                    parsed = datetime.strptime(text, date_format)
                    break
                except ValueError:
                    continue
            if parsed is None:
                return None

    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def is_fresh_posting(
    posted_at: Optional[datetime],
    max_age_days: int,
    now: Optional[datetime] = None,
) -> bool:
    """Accept only trustworthy dates within the configured age window."""
    if posted_at is None:
        return False

    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    posted = posted_at if posted_at.tzinfo else posted_at.replace(tzinfo=timezone.utc)
    posted = posted.astimezone(timezone.utc)

    if posted > current + timedelta(minutes=5):
        return False
    return posted >= current - timedelta(days=max_age_days)


def freshness_cutoff(max_age_days: int, now: Optional[datetime] = None) -> datetime:
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    return current.astimezone(timezone.utc) - timedelta(days=max_age_days)
