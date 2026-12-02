"""
War-room orchestration (no Discord imports, so it is unit-testable).

One room per ENEMY NATION per server (matches the existing `war_rooms`
primary key). If an enemy hits several of our members, they all share the
same room; a second war never creates a second room.
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Awaitable, Callable

log = logging.getLogger("test-bot.war_rooms")

GOV_ROLE_TYPES = ("MA", "GOV", "EA", "FA", "IA")
DEFAULT_CATEGORY = "WAR"

_LOCKS: dict[tuple[int, int], asyncio.Lock] = {}


def slugify(name: str | None) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")
    return s[:60]


def room_channel_name(enemy: dict) -> str:
    slug = slugify(enemy.get("nation_name"))
    return f"war-{slug}" if slug else f"war-{enemy.get('id')}"


def room_topic(enemy: dict, nation_url: str) -> str:
    return f"War room vs {enemy.get('nation_name', 'Unknown')} (ID {enemy.get('id')}) | {nation_url}"[:1000]


def access_role_ids(role_map: dict[str, int | None]) -> list[int]:
    """Unique registered government role ids (MA first), skipping unset ones."""
    seen, out = set(), []
    for rtype in GOV_ROLE_TYPES:
        rid = role_map.get(rtype)
        if rid and rid not in seen:
            seen.add(rid)
            out.append(int(rid))
    return out


async def ensure_room(
    db,
    guild_id: int,
    enemy: dict,
    *,
    channel_exists: Callable[[int], Awaitable[bool]],
    create_room: Callable[[dict], Awaitable[tuple[int, int | None, int | None]]],
    cleanup: Callable[[int], Awaitable[None]] | None = None,
) -> tuple[int, bool]:
    """
    Returns (channel_id, created). Safe against concurrent calls and restarts.

    channel_exists(channel_id) must return False ONLY when the channel is
    really gone and raise on transient errors (so we never duplicate a room
    because of a cache miss).
    create_room(enemy) -> (channel_id, category_id, pin_message_id)
    """
    eid = int(enemy["id"])
    lock = _LOCKS.setdefault((int(guild_id), eid), asyncio.Lock())
    async with lock:
        row = await db.get_war_room(guild_id, eid)
        if row and await channel_exists(int(row["channel_id"])):
            return int(row["channel_id"]), False

        channel_id, category_id, pin_id = await create_room(enemy)
        try:
            await db.create_war_room(guild_id, eid, channel_id, category_id)
            if pin_id:
                await db.set_pin_message(guild_id, eid, pin_id)
        except Exception:
            log.exception("could not record war room %s; cleaning up channel", channel_id)
            if cleanup:
                try:
                    await cleanup(channel_id)
                except Exception:
                    log.exception("cleanup of channel %s failed", channel_id)
            raise
        return channel_id, True
