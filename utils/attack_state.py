"""
Which attacks have already been posted to a war room (table `seen_attacks`).

Follows the conventions of utils/database.py: Supabase when configured, memory
otherwise. If the table is missing (migration not run) the feed keeps working
from memory only and logs one warning; after a restart only attacks younger
than MAX_ATTACK_AGE can repeat.
"""

from __future__ import annotations

import logging
from typing import Iterable

from utils import database

log = logging.getLogger("test-bot.attack_state")

_MEMORY_LIMIT = 50_000
_memory: set[tuple[int, int]] = set()
_warned = False


def _warn_once(exc: Exception) -> None:
    global _warned
    if not _warned:
        _warned = True
        log.warning(
            "seen_attacks is not usable (%s). Run database/migrations/seen_attacks.sql. "
            "Using memory only until then.", str(exc)[:200]
        )


async def seen_among(guild_id: int, attack_ids: Iterable[int]) -> set[int]:
    """Which of `attack_ids` were already posted for this server."""
    ids = {int(i) for i in attack_ids}
    seen = {i for i in ids if (guild_id, i) in _memory}
    remaining = list(ids - seen)
    if not remaining or database._use_memory():
        return seen
    try:
        res = await database._run(
            database._client.table("seen_attacks").select("attack_id")
            .eq("guild_id", guild_id).in_("attack_id", remaining)
        )
        for row in res.data or []:
            seen.add(int(row["attack_id"]))
            _memory.add((guild_id, int(row["attack_id"])))
    except Exception as exc:
        _warn_once(exc)
    return seen


async def mark_seen(guild_id: int, attack_ids: Iterable[int]) -> None:
    ids = sorted({int(i) for i in attack_ids})
    if not ids:
        return
    if len(_memory) > _MEMORY_LIMIT:
        _memory.clear()
    _memory.update((guild_id, i) for i in ids)
    if database._use_memory():
        return
    try:
        await database._run(database._client.table("seen_attacks").upsert(
            [{"guild_id": guild_id, "attack_id": i} for i in ids],
            on_conflict="guild_id,attack_id",
        ))
    except Exception as exc:
        _warn_once(exc)
