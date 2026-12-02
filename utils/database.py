"""
Database layer using Supabase.
Falls back to in-memory storage if Supabase is not configured (useful for quick testing).

All Supabase calls run in a worker thread (the supabase client is synchronous),
so they no longer block the Discord event loop.
"""

from __future__ import annotations

import asyncio
import os
import logging
from typing import Any

log = logging.getLogger("test-bot.database")

_client = None
_memory: dict[str, dict] = {
    "guild_config": {},
    "guild_roles": {},
    "alerts_config": {},
    "nation_links": {},
    "warroom_settings": {},
    "war_rooms": {},
    "war_room_participants": {},
    "war_alert_state": {},
    "seen_wars": {},
}


async def init_client() -> None:
    global _client
    url = os.environ.get("SUPABASE_URL")
    key = os.environ.get("SUPABASE_KEY")
    if url and key:
        try:
            from supabase import create_client
            _client = create_client(url, key)
            log.info("Supabase client initialized")
        except Exception as e:
            log.warning("Failed to init Supabase, using in-memory store: %s", e)
            _client = None
    else:
        log.warning("SUPABASE_URL / SUPABASE_KEY not set — using in-memory store (data will be lost on restart)")
        _client = None


async def close_client() -> None:
    global _client
    _client = None


def _use_memory() -> bool:
    return _client is None


async def _run(query):
    """Execute a supabase query builder without blocking the event loop."""
    return await asyncio.to_thread(query.execute)


# ------------------------------------------------------------------
# Guild Config (alliance + API key)
# ------------------------------------------------------------------

async def get_guild_config(guild_id: int) -> dict | None:
    if _use_memory():
        return _memory["guild_config"].get(str(guild_id))
    res = await _run(_client.table("guild_config").select("*").eq("guild_id", guild_id))
    return res.data[0] if res.data else None


async def set_guild_alliance(guild_id: int, alliance_id: int, alliance_name: str | None = None) -> None:
    if _use_memory():
        cfg = _memory["guild_config"].setdefault(str(guild_id), {})
        cfg["guild_id"] = guild_id
        cfg["alliance_id"] = alliance_id
        cfg["alliance_name"] = alliance_name
        return
    await _run(_client.table("guild_config").upsert({
        "guild_id": guild_id,
        "alliance_id": alliance_id,
        "alliance_name": alliance_name,
    }))


async def set_guild_api_key(guild_id: int, api_key: str) -> None:
    if _use_memory():
        cfg = _memory["guild_config"].setdefault(str(guild_id), {})
        cfg["guild_id"] = guild_id
        cfg["api_key"] = api_key
        return
    await _run(_client.table("guild_config").upsert({
        "guild_id": guild_id,
        "api_key": api_key,
    }))


async def get_api_key(guild_id: int) -> str | None:
    cfg = await get_guild_config(guild_id)
    return cfg.get("api_key") if cfg else None


async def get_alliance_id(guild_id: int) -> int | None:
    cfg = await get_guild_config(guild_id)
    return cfg.get("alliance_id") if cfg else None


# ------------------------------------------------------------------
# Roles
# ------------------------------------------------------------------

async def set_guild_role(guild_id: int, role_type: str, role_id: int) -> None:
    if _use_memory():
        key = f"{guild_id}:{role_type}"
        _memory["guild_roles"][key] = {"guild_id": guild_id, "role_type": role_type, "role_id": role_id}
        return
    await _run(_client.table("guild_roles").upsert({
        "guild_id": guild_id,
        "role_type": role_type,
        "role_id": role_id,
    }))


async def get_guild_role(guild_id: int, role_type: str) -> int | None:
    if _use_memory():
        row = _memory["guild_roles"].get(f"{guild_id}:{role_type}")
        return row["role_id"] if row else None
    res = await _run(
        _client.table("guild_roles").select("role_id").eq("guild_id", guild_id).eq("role_type", role_type)
    )
    return res.data[0]["role_id"] if res.data else None


# ------------------------------------------------------------------
# Alerts config
# ------------------------------------------------------------------

async def get_alerts_config(guild_id: int) -> dict | None:
    if _use_memory():
        return _memory["alerts_config"].get(str(guild_id))
    res = await _run(_client.table("alerts_config").select("*").eq("guild_id", guild_id))
    return res.data[0] if res.data else None


async def set_alert_channel(guild_id: int, field: str, channel_id: int) -> None:
    if _use_memory():
        cfg = _memory["alerts_config"].setdefault(str(guild_id), {"guild_id": guild_id})
        cfg[field] = channel_id
        return
    await _run(_client.table("alerts_config").upsert({
        "guild_id": guild_id,
        field: channel_id,
    }))


# ------------------------------------------------------------------
# Nation links
# ------------------------------------------------------------------

async def link_nation(guild_id: int, discord_user_id: int, nation_id: int) -> None:
    if _use_memory():
        _memory["nation_links"][str(discord_user_id)] = {
            "discord_user_id": discord_user_id,
            "nation_id": nation_id,
            "guild_id": guild_id,
        }
        return
    await _run(_client.table("nation_links").upsert({
        "discord_user_id": discord_user_id,
        "nation_id": nation_id,
        "guild_id": guild_id,
    }))


async def unlink_nation(discord_user_id: int) -> None:
    if _use_memory():
        _memory["nation_links"].pop(str(discord_user_id), None)
        return
    await _run(_client.table("nation_links").delete().eq("discord_user_id", discord_user_id))


async def get_nation_id_for_user(discord_user_id: int) -> int | None:
    if _use_memory():
        row = _memory["nation_links"].get(str(discord_user_id))
        return row["nation_id"] if row else None
    res = await _run(
        _client.table("nation_links").select("nation_id").eq("discord_user_id", discord_user_id)
    )
    return res.data[0]["nation_id"] if res.data else None


async def get_discord_id_for_nation(nation_id: int) -> int | None:
    if _use_memory():
        for row in _memory["nation_links"].values():
            if row["nation_id"] == nation_id:
                return row["discord_user_id"]
        return None
    res = await _run(
        _client.table("nation_links").select("discord_user_id").eq("nation_id", nation_id)
    )
    return res.data[0]["discord_user_id"] if res.data else None


# ------------------------------------------------------------------
# Helpers for permission checks
# ------------------------------------------------------------------

async def user_has_gov_role(guild_id: int, member: Any, role_types: list[str] | None = None) -> bool:
    """Check if member has any of the configured gov roles (or is admin)."""
    if member.guild_permissions.administrator:
        return True
    role_types = role_types or ["MA", "GOV", "EA", "FA", "IA"]
    for rtype in role_types:
        rid = await get_guild_role(guild_id, rtype)
        if rid and any(r.id == rid for r in member.roles):
            return True
    return False


# ------------------------------------------------------------------
# Persistent per-guild/per-war alert deduplication (seen_wars)
# ------------------------------------------------------------------

_ALERT_FIELDS = {"alerted_defense", "alerted_offensive"}


async def is_war_alerted(guild_id: int, war_id: int, alert_field: str) -> bool:
    if alert_field not in _ALERT_FIELDS:
        raise ValueError(f"Unsupported war alert field: {alert_field}")
    key = f"{guild_id}:{war_id}"
    if _use_memory():
        row = _memory["seen_wars"].get(key, {})
        return bool(row.get(alert_field, False))
    res = await _run(
        _client.table("seen_wars")
        .select(alert_field)
        .eq("guild_id", guild_id)
        .eq("war_id", war_id)
        .limit(1)
    )
    return bool(res.data and res.data[0].get(alert_field))


async def mark_war_alerted(guild_id: int, war_id: int, alert_field: str) -> None:
    """Only ever sets the flag to true; the other side's flag is left untouched."""
    if alert_field not in _ALERT_FIELDS:
        raise ValueError(f"Unsupported war alert field: {alert_field}")
    key = f"{guild_id}:{war_id}"
    if _use_memory():
        row = _memory["seen_wars"].setdefault(key, {"guild_id": guild_id, "war_id": war_id})
        row[alert_field] = True
        return
    await _run(_client.table("seen_wars").upsert(
        {"guild_id": guild_id, "war_id": war_id, alert_field: True},
        on_conflict="guild_id,war_id",
    ))


# ------------------------------------------------------------------
# First-run baseline marker (table war_alert_state, created by the migration)
# ------------------------------------------------------------------

async def get_war_alert_state(guild_id: int) -> dict | None:
    """Raises if the table does not exist (callers fail closed)."""
    if _use_memory():
        return _memory["war_alert_state"].get(str(guild_id))
    res = await _run(_client.table("war_alert_state").select("*").eq("guild_id", guild_id))
    return res.data[0] if res.data else None


async def set_war_alert_baselined(guild_id: int) -> None:
    if _use_memory():
        _memory["war_alert_state"][str(guild_id)] = {"guild_id": guild_id}
        return
    await _run(_client.table("war_alert_state").upsert({"guild_id": guild_id}, on_conflict="guild_id"))


# ------------------------------------------------------------------
# War room settings + rooms
# ------------------------------------------------------------------

async def get_warroom_settings(guild_id: int) -> dict | None:
    if _use_memory():
        return _memory["warroom_settings"].get(str(guild_id))
    res = await _run(_client.table("warroom_settings").select("*").eq("guild_id", guild_id))
    return res.data[0] if res.data else None


async def is_warroom_enabled(guild_id: int) -> bool:
    """Auto war rooms are ON unless an admin explicitly turned them off."""
    row = await get_warroom_settings(guild_id)
    if not row:
        return True
    return bool(row.get("enabled"))


async def set_warroom_enabled(guild_id: int, enabled: bool) -> None:
    if _use_memory():
        row = _memory["warroom_settings"].setdefault(
            str(guild_id), {"guild_id": guild_id, "war_category_prefix": "WAR"}
        )
        row["enabled"] = enabled
        return
    await _run(_client.table("warroom_settings").upsert(
        {"guild_id": guild_id, "enabled": enabled}, on_conflict="guild_id"
    ))


async def get_war_room(guild_id: int, enemy_nation_id: int) -> dict | None:
    if _use_memory():
        return _memory["war_rooms"].get(f"{guild_id}:{enemy_nation_id}")
    res = await _run(
        _client.table("war_rooms").select("*").eq("guild_id", guild_id).eq("enemy_nation_id", enemy_nation_id)
    )
    return res.data[0] if res.data else None


async def get_war_room_by_channel(channel_id: int) -> dict | None:
    if _use_memory():
        for row in _memory["war_rooms"].values():
            if row["channel_id"] == channel_id:
                return row
        return None
    res = await _run(_client.table("war_rooms").select("*").eq("channel_id", channel_id))
    return res.data[0] if res.data else None


async def get_all_war_rooms(guild_id: int) -> list[dict]:
    if _use_memory():
        return [r for r in _memory["war_rooms"].values() if r["guild_id"] == guild_id]
    res = await _run(_client.table("war_rooms").select("*").eq("guild_id", guild_id))
    return res.data or []


async def create_war_room(guild_id: int, enemy_nation_id: int, channel_id: int, category_id: int | None = None) -> None:
    if _use_memory():
        _memory["war_rooms"][f"{guild_id}:{enemy_nation_id}"] = {
            "guild_id": guild_id,
            "enemy_nation_id": enemy_nation_id,
            "channel_id": channel_id,
            "category_id": category_id,
        }
        return
    await _run(_client.table("war_rooms").upsert({
        "guild_id": guild_id,
        "enemy_nation_id": enemy_nation_id,
        "channel_id": channel_id,
        "category_id": category_id,
    }, on_conflict="guild_id,enemy_nation_id"))


async def set_pin_message(guild_id: int, enemy_nation_id: int, message_id: int) -> None:
    if _use_memory():
        row = _memory["war_rooms"].get(f"{guild_id}:{enemy_nation_id}")
        if row:
            row["pin_message_id"] = message_id
        return
    await _run(
        _client.table("war_rooms").update({"pin_message_id": message_id})
        .eq("guild_id", guild_id).eq("enemy_nation_id", enemy_nation_id)
    )


async def delete_war_room(guild_id: int, enemy_nation_id: int) -> None:
    if _use_memory():
        row = _memory["war_rooms"].pop(f"{guild_id}:{enemy_nation_id}", None)
        if row:
            _memory["war_room_participants"].pop(row["channel_id"], None)
        return
    row = await get_war_room(guild_id, enemy_nation_id)
    await _run(
        _client.table("war_rooms").delete().eq("guild_id", guild_id).eq("enemy_nation_id", enemy_nation_id)
    )
    if row:
        await _run(_client.table("war_room_participants").delete().eq("channel_id", row["channel_id"]))


async def delete_war_room_by_channel(channel_id: int) -> None:
    row = await get_war_room_by_channel(channel_id)
    if row:
        await delete_war_room(int(row["guild_id"]), int(row["enemy_nation_id"]))


async def is_room_participant(channel_id: int, discord_user_id: int) -> bool:
    if _use_memory():
        return discord_user_id in _memory["war_room_participants"].get(channel_id, set())
    res = await _run(
        _client.table("war_room_participants").select("channel_id")
        .eq("channel_id", channel_id).eq("discord_user_id", discord_user_id)
    )
    return bool(res.data)


async def add_room_participant(channel_id: int, discord_user_id: int) -> None:
    if _use_memory():
        _memory["war_room_participants"].setdefault(channel_id, set()).add(discord_user_id)
        return
    await _run(_client.table("war_room_participants").upsert(
        {"channel_id": channel_id, "discord_user_id": discord_user_id},
        on_conflict="channel_id,discord_user_id",
    ))
