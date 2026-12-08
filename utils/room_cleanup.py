"""
War room cleanup: pure decision helpers (no Discord imports, so they are unit-testable).

A room belongs to one ENEMY nation. When no active war of our alliance has that
enemy any more, the room is stale. It is only deleted after the enemy has been
absent for EMPTY_GRACE_SECONDS (so one API hiccup never deletes a room) and when
the war-end loot report for that enemy is no longer waiting to be posted.
"""

from __future__ import annotations

from typing import Iterable

from utils.attacks import enemy_and_ours, is_internal_war

EMPTY_GRACE_SECONDS = 300.0


def enemies_fighting(wars: Iterable[dict], our_alliance_id: int | None) -> set[int]:
    """Enemy nation ids in an active war with our alliance (same filter as the attack feed)."""
    out: set[int] = set()
    for war in wars:
        if str(war.get("_our_position") or "").upper() == "APPLICANT":
            continue
        if is_internal_war(war, our_alliance_id):
            continue
        enemy, _ours = enemy_and_ours(war)
        try:
            out.add(int(enemy.get("id")))
        except (TypeError, ValueError):
            continue
    return out


def rooms_to_delete(
    rooms: Iterable[dict],
    fighting: set[int],
    pending: set[int],
    empty_since: dict[int, float],
    now: float,
    grace: float = EMPTY_GRACE_SECONDS,
) -> tuple[list[dict], dict[int, float]]:
    """(rooms to delete now, new empty_since timers).

    `fighting`: enemies in an active war. `pending`: enemies whose finished war still
    waits for its loot report. `empty_since`: enemy id -> time it was first seen idle.
    """
    delete: list[dict] = []
    timers: dict[int, float] = {}
    for room in rooms:
        try:
            enemy_id = int(room["enemy_nation_id"])
        except (KeyError, TypeError, ValueError):
            continue
        if enemy_id in fighting or enemy_id in pending:
            continue  # busy again: its timer is dropped
        started = empty_since.get(enemy_id, now)
        timers[enemy_id] = started
        if now - started >= grace:
            delete.append(room)
    return delete, timers
