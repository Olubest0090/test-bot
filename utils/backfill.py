"""
/backfill — pure selection logic (no Discord / network, so it is unit-testable).

Given the attacks already loaded for the wars of one war room, pick the ones from the
last N hours that should be posted, and count what was skipped and why. Final loot
(VICTORY / ALLIANCELOOT) is left to the war-end report, exactly like the live feed.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Iterable

from utils.attacks import LOOT_TYPES, parse_attack_time

MAX_BACKFILL_ATTACKS = 100


def _attack_id(attack: dict) -> int | None:
    try:
        return int(attack.get("id"))
    except (TypeError, ValueError):
        return None


def plan_backfill(
    loaded_by_war: dict[int, list[dict]],
    wars_by_id: dict[int, dict],
    *,
    now: datetime,
    hours: float,
    seen_ids: Iterable[int],
    repost: bool = False,
    limit: int = MAX_BACKFILL_ATTACKS,
) -> dict:
    """{"attacks": [(war, attack)] oldest first, "stats": {...}, "per_war": {...}, "truncated": int}."""
    cutoff = now - timedelta(hours=hours)
    seen = set(seen_ids)
    stats = {"loaded": 0, "in_window": 0, "loot_skipped": 0, "already_posted": 0, "unreadable": 0}
    per_war: dict[int, dict] = {}
    chosen: list[tuple[dict, dict]] = []

    for war_id, attacks in loaded_by_war.items():
        war = wars_by_id.get(war_id)
        newest = None
        for attack in attacks:
            stats["loaded"] += 1
            attack_id = _attack_id(attack)
            when = parse_attack_time(attack.get("date"))
            if when is None or attack_id is None:
                stats["unreadable"] += 1
                continue
            if newest is None or when > newest:
                newest = when
            if when < cutoff:
                continue
            stats["in_window"] += 1
            if str(attack.get("type") or "").upper() in LOOT_TYPES:
                stats["loot_skipped"] += 1
                continue
            if attack_id in seen and not repost:
                stats["already_posted"] += 1
                continue
            if war is not None:
                chosen.append((war, attack))
        per_war[war_id] = {"loaded": len(attacks), "newest": newest}

    chosen.sort(key=lambda wa: (parse_attack_time(wa[1].get("date")), _attack_id(wa[1])))
    truncated = max(0, len(chosen) - limit)
    if truncated:
        chosen = chosen[-limit:]   # keep the newest
    return {"attacks": chosen, "stats": stats, "per_war": per_war, "truncated": truncated}
