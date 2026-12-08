"""
/find enemy — pure helpers (no Discord / aiohttp imports, so they are unit-testable).

Takes the members of an enemy alliance and ranks them by what the caller wants:
weak ground, high infrastructure or strong military. Nations in vacation mode are
left out because they cannot be attacked.
"""

from __future__ import annotations

import re
from typing import Any, Iterable

from utils.nations import (
    _int,
    _num,
    active_wars,
    format_last_active,
    in_vacation,
    mil_line,
    military_total,
    nation_url,
    num_cities,
    total_infra,
)

# Matches .../alliance/id=123, .../alliance/123 and ...?id=123
ALLIANCE_URL_RE = re.compile(r"(?:alliance/id=|alliance/|[?&]id=)(\d+)", re.I)

CRITERIA = {
    "weak_ground": "Weak ground",
    "high_infra": "High infra",
    "strong_military": "Strong military",
}
CRITERIA_HELP = {
    "weak_ground": "lowest soldiers + 40 x tanks first",
    "high_infra": "most total infrastructure first",
    "strong_military": "highest total military first",
}
DEFAULT_LIMIT = 10
MAX_DEFENSIVE_WARS = 3


def parse_alliance_input(text: str | None) -> tuple[str, Any]:
    """Return ("id", int) | ("name", str) | ("empty", "")."""
    t = (text or "").strip().strip("<>").strip()
    if not t:
        return ("empty", "")
    if t.isdigit():
        return ("id", int(t))
    m = ALLIANCE_URL_RE.search(t)
    if m:
        return ("id", int(m.group(1)))
    return ("name", t)


def ground_strength(nation: dict) -> int:
    """Soldiers count 1, tanks count 40 (their attack strength)."""
    return _int(nation.get("soldiers")) + 40 * _int(nation.get("tanks"))


def _sort_value(nation: dict, criterion: str | None) -> float:
    if criterion == "weak_ground":
        return float(ground_strength(nation))          # lowest first
    if criterion == "high_infra":
        return -total_infra(nation)                    # highest first
    if criterion == "strong_military":
        return -float(military_total(nation))          # highest first
    return -_num(nation.get("score"))                  # no filter: biggest score first


def rank_targets(
    members: Iterable[dict], criterion: str | None = None, limit: int = DEFAULT_LIMIT
) -> tuple[list[dict], int, int]:
    """(top nations, attackable total, skipped for vacation mode)."""
    if criterion is not None and criterion not in CRITERIA:
        raise ValueError(f"Unknown criterion: {criterion}")
    members = list(members)
    eligible = [n for n in members if not in_vacation(n)]
    ordered = sorted(eligible, key=lambda n: (_sort_value(n, criterion), _int(n.get("id"))))
    return ordered[:limit], len(eligible), len(members) - len(eligible)


def describe_target(nation: dict, rank: int) -> str:
    cities = num_cities(nation)
    infra = total_infra(nation)
    avg = f" (avg {infra / cities:,.0f})" if cities else ""

    flags = []
    beige = _int(nation.get("beige_turns"))
    if beige > 0:
        flags.append(f"🟡 beige {beige} turn(s)")
    if "defensive_wars" in nation:
        defending = len(active_wars(nation, "defensive"))
        if defending >= MAX_DEFENSIVE_WARS:
            flags.append("⛔ defensive slots full")
        elif defending:
            flags.append(f"defending {defending}/{MAX_DEFENSIVE_WARS}")
    flag_text = (" · " + " · ".join(flags)) if flags else ""

    name = nation.get("nation_name", "?")
    return "\n".join([
        f"**{rank}. [{name}]({nation_url(nation.get('id'))})** — "
        f"score {_num(nation.get('score')):,.0f} · {cities} cities",
        f"Infra {infra:,.0f}{avg} · ground {ground_strength(nation):,}",
        mil_line(nation),
        f"Last active: {format_last_active(nation.get('last_active'))}{flag_text}",
    ])
