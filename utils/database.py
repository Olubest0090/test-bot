"""
Database layer using Supabase.
Falls back to in-memory storage if Supabase is not configured (useful for quick testing).
"""

from __future__ import annotations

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


# ------------------------------------------------------------------
# Guild Config (alliance + API key)
# ------------------------------------------------------------------

async def get_guild_config(guild_id: int) -> dict | None:
    if _use_memory():
        return _memory["guild_config"].get(str(guild_id))
    res = _client.table("guild_config").select("*").eq("guild_id", guild_id).execute()
    return res.data[0] if res.data else None


async def set_guild_alliance(guild_id: int, alliance_id: int, alliance_name: str | None = None) -> None:
    if _use_memory():
        cfg = _memory["guild_config"].setdefault(str(guild_id), {})
        cfg["guild_id"] = guild_id
        cfg["alliance_id"] = alliance_id
        cfg["alliance_name"] = alliance_name
        return
    _client.table("guild_config").upsert({
        "guild_id": guild_id,
        "alliance_id": alliance_id,
        "alliance_name": alliance_name,
    }).execute()


async def set_guild_api_key(guild_id: int, api_key: str) -> None:
    if _use_memory():
        cfg = _memory["guild_config"].setdefault(str(guild_id), {})
        cfg["guild_id"] = guild_id
        cfg["api_key"] = api_key
        return
    _client.table("guild_config").upsert({
        "guild_id": guild_id,
        "api_key": api_key,
    }).execute()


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
    _client.table("guild_roles").upsert({
        "guild_id": guild_id,
        "role_type": role_type,
        "role_id": role_id,
    }).execute()


async def get_guild_role(guild_id: int, role_type: str) -> int | None:
    if _use_memory():
        row = _memory["guild_roles"].get(f"{guild_id}:{role_type}")
        return row["role_id"] if row else None
    res = _client.table("guild_roles").select("role_id").eq("guild_id", guild_id).eq("role_type", role_type).execute()
    return res.data[0]["role_id"] if res.data else None


# ------------------------------------------------------------------
# Alerts config
# ------------------------------------------------------------------

async def get_alerts_config(guild_id: int) -> dict | None:
    if _use_memory():
        return _memory["alerts_config"].get(str(guild_id))
    res = _client.table("alerts_config").select("*").eq("guild_id", guild_id).execute()
    return res.data[0] if res.data else None


async def set_alert_channel(guild_id: int, field: str, channel_id: int) -> None:
    if _use_memory():
        cfg = _memory["alerts_config"].setdefault(str(guild_id), {"guild_id": guild_id})
        cfg[field] = channel_id
        return
    _client.table("alerts_config").upsert({
        "guild_id": guild_id,
        field: channel_id,
    }).execute()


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
    _client.table("nation_links").upsert({
        "discord_user_id": discord_user_id,
        "nation_id": nation_id,
        "guild_id": guild_id,
    }).execute()


async def unlink_nation(discord_user_id: int) -> None:
    if _use_memory():
        _memory["nation_links"].pop(str(discord_user_id), None)
        return
    _client.table("nation_links").delete().eq("discord_user_id", discord_user_id).execute()


async def get_nation_id_for_user(discord_user_id: int) -> int | None:
    if _use_memory():
        row = _memory["nation_links"].get(str(discord_user_id))
        return row["nation_id"] if row else None
    res = _client.table("nation_links").select("nation_id").eq("discord_user_id", discord_user_id).execute()
    return res.data[0]["nation_id"] if res.data else None


async def get_discord_id_for_nation(nation_id: int) -> int | None:
    if _use_memory():
        for row in _memory["nation_links"].values():
            if row["nation_id"] == nation_id:
                return row["discord_user_id"]
        return None
    res = _client.table("nation_links").select("discord_user_id").eq("nation_id", nation_id).execute()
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


# Persistent per-guild/per-war alert deduplication.
async def is_war_alerted(guild_id: int, war_id: int, alert_field: str) -> bool:
    allowed = {"alerted_defense", "alerted_offensive"}
    if alert_field not in allowed:
        raise ValueError(f"Unsupported war alert field: {alert_field}")
    key = f"{guild_id}:{war_id}"
    if _use_memory():
        row = _memory["seen_wars"].get(key, {})
        return bool(row.get(alert_field, False))
    res = (
        _client.table("seen_wars")
        .select(alert_field)
        .eq("guild_id", guild_id)
        .eq("war_id", war_id)
        .limit(1)
        .execute()
    )
    return bool(res.data and res.data[0].get(alert_field))


async def mark_war_alerted(guild_id: int, war_id: int, alert_field: str) -> None:
    allowed = {"alerted_defense", "alerted_offensive"}
    if alert_field not in allowed:
        raise ValueError(f"Unsupported war alert field: {alert_field}")
    key = f"{guild_id}:{war_id}"
    if _use_memory():
        row = _memory["seen_wars"].setdefault(
            key, {"guild_id": guild_id, "war_id": war_id}
        )
        row[alert_field] = True
        return
    _client.table("seen_wars").upsert({
        "guild_id": guild_id,
        "war_id": war_id,
        alert_field: True,
    }, on_conflict="guild_id,war_id").execute()
