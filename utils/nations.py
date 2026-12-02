"""
Shared nation helpers (no Discord / aiohttp imports so they are unit-testable).

Parsing of nation inputs, time handling, war-slot maths and small text
formatters used by /who, /whois, /counter, /advise and the war alerts.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

TEST_BASE = "https://test.politicsandwar.com"

# Matches .../nation/id=123, .../nation/123 and ...?id=123 (NOT .../war=123).
NATION_URL_RE = re.compile(r"(?:nation/id=|nation/|[?&]id=)(\d+)", re.I)
MENTION_RE = re.compile(r"^<@!?(\d+)>$")


def nation_url(nation_id: Any) -> str:
    return f"{TEST_BASE}/nation/id={nation_id}"


def war_url(war_id: Any) -> str:
    return f"{TEST_BASE}/nation/war/timeline/war={war_id}"


def declare_url(nation_id: Any) -> str:
    return f"{TEST_BASE}/nation/war/declare/id={nation_id}"


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _num(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


# ------------------------------------------------------------------
# Input parsing
# ------------------------------------------------------------------

def parse_nation_input(text: str | None) -> tuple[str, Any]:
    """Return ("id", int) | ("name", str) | ("empty", "")."""
    t = (text or "").strip().strip("<>").strip()
    if not t:
        return ("empty", "")
    if t.isdigit():
        return ("id", int(t))
    m = NATION_URL_RE.search(t)
    if m:
        return ("id", int(m.group(1)))
    return ("name", t)


async def resolve_nation(pw_client, api_key: str, text: str | None) -> dict | None:
    kind, value = parse_nation_input(text)
    if kind == "id":
        return await pw_client.get_nation(api_key, value)
    if kind == "name":
        return await pw_client.get_nation_by_name(api_key, value)
    return None


# ------------------------------------------------------------------
# Time
# ------------------------------------------------------------------

def parse_dt(value: Any) -> datetime | None:
    """Parse the API's date strings. Naive values are treated as UTC."""
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(value, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    s = str(value).strip().replace("Z", "+00:00")
    s = re.sub(r"([+-]\d{2})(\d{2})$", r"\1:\2", s)
    dt = None
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M"):
            try:
                dt = datetime.strptime(s, fmt)
                break
            except ValueError:
                continue
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def hours_since(value: Any, now: datetime | None = None) -> float | None:
    dt = parse_dt(value)
    if dt is None:
        return None
    now = now or datetime.now(timezone.utc)
    return max(0.0, (now - dt).total_seconds() / 3600.0)


def format_last_active(value: Any, now: datetime | None = None) -> str:
    hrs = hours_since(value, now)
    if hrs is None:
        return "unknown"
    total_minutes = int(hrs * 60)
    days, rem = divmod(total_minutes, 1440)
    hours, minutes = divmod(rem, 60)
    if days:
        return f"{days}d {hours}h ago"
    if hours:
        return f"{hours}h {minutes}m ago"
    return f"{minutes}m ago"


# ------------------------------------------------------------------
# Wars / slots
# ------------------------------------------------------------------

def active_wars(nation: dict, kind: str) -> list[dict]:
    """kind = 'offensive' | 'defensive'. Only wars with turns_left > 0."""
    key = "offensive_wars" if kind == "offensive" else "defensive_wars"
    return [w for w in (nation.get(key) or []) if _int(w.get("turns_left")) > 0]


def max_offensive_slots(nation: dict) -> int:
    if nation.get("advanced_pirate_economy"):
        return 7
    if nation.get("pirate_economy"):
        return 6
    return 5


def free_offensive_slots(nation: dict) -> int:
    return max_offensive_slots(nation) - len(active_wars(nation, "offensive"))


def in_vacation(nation: dict) -> bool:
    return _int(nation.get("vacation_mode_turns")) > 0


def num_cities(nation: dict) -> int:
    cities = nation.get("cities")
    if isinstance(cities, list) and cities:
        return len(cities)
    return _int(nation.get("num_cities"))


def total_infra(nation: dict) -> float:
    return sum(_num(c.get("infrastructure")) for c in (nation.get("cities") or []))


def military_total(nation: dict) -> float:
    """Rough strength heuristic used only as a tie-breaker."""
    return (
        _int(nation.get("soldiers"))
        + _int(nation.get("tanks")) * 10
        + _int(nation.get("aircraft")) * 40
        + _int(nation.get("ships")) * 60
    )


def position_label(nation: dict) -> str:
    pos = str(nation.get("alliance_position") or "").upper()
    if not pos or pos == "NOALLIANCE":
        return "None"
    return pos.replace("_", " ").title()


def alliance_name(nation: dict) -> str:
    return (nation.get("alliance") or {}).get("name") or "None"


# ------------------------------------------------------------------
# Small formatters
# ------------------------------------------------------------------

def mil_line(n: dict) -> str:
    return (
        f"`{_int(n.get('soldiers')):,} 💂 | {_int(n.get('tanks')):,} ⚙️ | "
        f"{_int(n.get('aircraft')):,} ✈️ | {_int(n.get('ships')):,} 🚢`"
    )


def nation_block(n: dict, resistance: Any = None, points: Any = None) -> str:
    lines = [f"[{n.get('nation_name', 'Unknown')}]({nation_url(n.get('id'))}) · {alliance_name(n)}"]
    extra = []
    if n.get("score"):
        extra.append(f"Score {_num(n['score']):,.2f}")
    c = num_cities(n)
    if c:
        extra.append(f"{c} cities")
    if resistance is not None:
        extra.append(f"Res {resistance}")
    if points is not None:
        extra.append(f"MAP {points}")
    if extra:
        lines.append(" · ".join(extra))
    lines.append(mil_line(n))
    return "\n".join(lines)
