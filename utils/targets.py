"""
/find enemy — pure helpers (no Discord / aiohttp imports, so they are unit-testable).

Takes the members of an enemy alliance and ranks them by what the caller wants:
weak ground, high infrastructure or strong military. Only nations the caller can
actually declare on right now are listed: inside the caller's war range (75%-250%
of their score), not in vacation mode, not beige and with a free defensive slot.
"""

from __future__ import annotations

import re
from typing import Any, Iterable

from utils.counter_logic import MAX_DEFENSIVE_SLOTS, in_score_range, score_range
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

REASON_VMODE = "in vacation mode"
REASON_BEIGE = "beige"
REASON_SLOTS = "defensive slots full"
REASON_RANGE = "outside your war range"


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


def exclusion_reason(nation: dict, my_score: float | None = None) -> str | None:
    """None = the caller can declare on this nation. Otherwise the FIRST reason it cannot."""
    if in_vacation(nation):
        return REASON_VMODE
    if _int(nation.get("beige_turns")) > 0:
        return REASON_BEIGE
    if "defensive_wars" in nation and len(active_wars(nation, "defensive")) >= MAX_DEFENSIVE_SLOTS:
        return REASON_SLOTS
    if my_score is not None and not in_score_range(my_score, nation.get("score")):
        return REASON_RANGE
    return None


def _sort_value(nation: dict, criterion: str | None) -> float:
    if criterion == "weak_ground":
        return float(ground_strength(nation))          # lowest first
    if criterion == "high_infra":
        return -total_infra(nation)                    # highest first
    if criterion == "strong_military":
        return -float(military_total(nation))          # highest first
    return -_num(nation.get("score"))                  # no filter: biggest score first


def rank_targets(
    members: Iterable[dict],
    criterion: str | None = None,
    my_score: float | None = None,
    limit: int = DEFAULT_LIMIT,
) -> dict:
    """{"top": [nations], "eligible": int, "excluded": {reason: count}}."""
    if criterion is not None and criterion not in CRITERIA:
        raise ValueError(f"Unknown criterion: {criterion}")
    eligible: list[dict] = []
    excluded: dict[str, int] = {}
    for n in members:
        reason = exclusion_reason(n, my_score)
        if reason is None:
            eligible.append(n)
        else:
            excluded[reason] = excluded.get(reason, 0) + 1
    eligible.sort(key=lambda n: (_sort_value(n, criterion), _int(n.get("id"))))
    return {"top": eligible[:limit], "eligible": len(eligible), "excluded": excluded}


def summarize_excluded(excluded: dict[str, int]) -> str:
    """'3 beige, 2 outside your war range' (biggest group first)."""
    return ", ".join(f"{c} {r}" for r, c in sorted(excluded.items(), key=lambda kv: (-kv[1], kv[0])))


def format_range(my_score: float) -> str:
    low, high = score_range(my_score)
    return f"{low:,.0f}–{high:,.0f}"


def describe_target(nation: dict, rank: int) -> str:
    cities = num_cities(nation)
    infra = total_infra(nation)
    avg = f" (avg {infra / cities:,.0f})" if cities else ""

    flag_text = ""
    if "defensive_wars" in nation:
        defending = len(active_wars(nation, "defensive"))
        if defending:
            flag_text = f" · defending {defending}/{MAX_DEFENSIVE_SLOTS}"

    name = nation.get("nation_name", "?")
    return "\n".join([
        f"**{rank}. [{name}]({nation_url(nation.get('id'))})** — "
        f"score {_num(nation.get('score')):,.0f} · {cities} cities",
        f"Infra {infra:,.0f}{avg} · ground {ground_strength(nation):,}",
        mil_line(nation),
        f"Last active: {format_last_active(nation.get('last_active'))}{flag_text}",
    ])
