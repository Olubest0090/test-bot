"""
/counter selection logic (pure functions, no Discord / network).

Eligibility is derived ONLY from fields the API returns. Where the API does
not give enough information (e.g. exact war-declaration restrictions beyond
score range, slots, vacation mode and activity) the result says "appears".

Score range rule: a nation can declare on targets whose score is between
75% and 250% of its own score.
"""

from __future__ import annotations

from typing import Any

from utils.nations import (
    _int,
    _num,
    active_wars,
    free_offensive_slots,
    hours_since,
    in_vacation,
    military_total,
)

RANGE_MIN = 0.75
RANGE_MAX = 2.5
MAX_INACTIVE_HOURS = 72
MAX_DEFENSIVE_SLOTS = 3

REASON_ENEMY = "is the target itself"
REASON_APPLICANT = "applicant (not a full member)"
REASON_VMODE = "in vacation mode"
REASON_RANGE = "target outside score range"
REASON_SLOTS = "no free offensive slot"
REASON_INACTIVE = f"inactive {MAX_INACTIVE_HOURS}h+"
REASON_ENGAGED = "already at war with the target"


def score_range(score: float) -> tuple[float, float]:
    return score * RANGE_MIN, score * RANGE_MAX


def in_score_range(attacker_score: Any, target_score: Any) -> bool:
    a, t = _num(attacker_score), _num(target_score)
    if a <= 0 or t <= 0:
        return False
    low, high = score_range(a)
    return low <= t <= high


def enemy_blockers(enemy: dict) -> list[str]:
    """Reasons NOBODY can currently declare on the target."""
    out = []
    if in_vacation(enemy):
        out.append("The target is in vacation mode and cannot be attacked.")
    if len(active_wars(enemy, "defensive")) >= MAX_DEFENSIVE_SLOTS:
        out.append(
            f"The target appears to have all {MAX_DEFENSIVE_SLOTS} defensive war slots in use."
        )
    return out


def _fighting_target(member: dict, enemy_id: int) -> bool:
    for w in active_wars(member, "offensive"):
        if _int(w.get("def_id")) == enemy_id:
            return True
    for w in active_wars(member, "defensive"):
        if _int(w.get("att_id")) == enemy_id:
            return True
    return False


def exclusion_reason(member: dict, enemy: dict) -> str | None:
    """None = eligible. Otherwise the FIRST reason that excludes the member."""
    enemy_id = _int(enemy.get("id"))
    if _int(member.get("id")) == enemy_id:
        return REASON_ENEMY
    if str(member.get("alliance_position") or "").upper() == "APPLICANT":
        return REASON_APPLICANT
    if in_vacation(member):
        return REASON_VMODE
    if not in_score_range(member.get("score"), enemy.get("score")):
        return REASON_RANGE
    if _fighting_target(member, enemy_id):
        return REASON_ENGAGED
    if free_offensive_slots(member) <= 0:
        return REASON_SLOTS
    hrs = hours_since(member.get("last_active"))
    if hrs is not None and hrs >= MAX_INACTIVE_HOURS:
        return REASON_INACTIVE
    return None


def rank_key(member: dict, enemy: dict) -> tuple:
    """Lower sorts first: closest score, then most free slots, then strongest."""
    es = _num(enemy.get("score")) or 1.0
    diff = abs(_num(member.get("score")) - es) / es
    return (round(diff, 4), -free_offensive_slots(member), -military_total(member))


def select_counters(enemy: dict, members: list[dict], limit: int = 3, backups: int = 3) -> dict:
    """
    Returns {
      "blockers": [...],      # non-empty => nobody can declare right now
      "selected": [member],   # up to `limit`, best first
      "backups":  [member],   # next in line
      "excluded": {reason: count},
      "eligible_total": int,
    }
    Never invents candidates: fewer than `limit` eligible => fewer returned.
    """
    excluded: dict[str, int] = {}
    eligible = []
    for m in members:
        reason = exclusion_reason(m, enemy)
        if reason is None:
            eligible.append(m)
        else:
            excluded[reason] = excluded.get(reason, 0) + 1
    eligible.sort(key=lambda m: rank_key(m, enemy))
    return {
        "blockers": enemy_blockers(enemy),
        "selected": eligible[:limit],
        "backups": eligible[limit:limit + backups],
        "excluded": excluded,
        "eligible_total": len(eligible),
    }
