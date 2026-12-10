"""
Time input for /stats_war: "7d", "2d12h", "36h", "1w", "now", or a date like 2026-12-01 /
2026-12-01 14:30 (UTC). Relative times mean "that long before now".
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

_RELATIVE = re.compile(r"^\s*(?:(\d+)\s*w)?\s*(?:(\d+)\s*d)?\s*(?:(\d+)\s*h)?\s*(?:(\d+)\s*m)?\s*$", re.I)


def parse_time_input(text: str, now: datetime | None = None) -> datetime:
    """A timezone-aware UTC datetime. Raises ValueError with a helpful message."""
    now = now or datetime.now(timezone.utc)
    raw = (text or "").strip()
    if not raw:
        raise ValueError("Give a time such as `7d`, `36h` or `2026-12-01`.")
    if raw.lower() == "now":
        return now

    match = _RELATIVE.match(raw)
    if match and any(match.groups()):
        weeks, days, hours, minutes = (int(g) if g else 0 for g in match.groups())
        delta = timedelta(weeks=weeks, days=days, hours=hours, minutes=minutes)
        if delta <= timedelta(0):
            raise ValueError("A relative time must be longer than zero, for example `7d`.")
        return now - delta

    cleaned = raw.replace("Z", "+00:00").replace(" ", "T", 1)
    try:
        parsed = datetime.fromisoformat(cleaned)
    except ValueError:
        raise ValueError(f"Could not read the time `{raw}`. Use `7d`, `36h`, `1w` or a date like `2026-12-01`.")
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)
