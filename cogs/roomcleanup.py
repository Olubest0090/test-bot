"""
Deletes war rooms whose enemy is no longer fighting anyone in our alliance.

Runs once a minute and only while automatic war rooms are ON (with auto OFF the
rooms are managed by hand). A room is removed when:
  * no active war of our alliance has its enemy (same filter as the attack feed),
  * that has been true for EMPTY_GRACE_SECONDS in a row (see utils/room_cleanup.py),
  * the war-end loot report for that enemy is not still waiting to be posted
    (Warroom._tracked_wars), and
  * the channel is at least MIN_ROOM_AGE old, so a room made by hand with
    /warroom create is not deleted straight away.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone

import discord
from discord.ext import commands, tasks

from utils import database
from utils.room_cleanup import enemies_fighting, rooms_to_delete

log = logging.getLogger("test-bot.roomcleanup")

CLEANUP_INTERVAL_SECONDS = 60
MIN_ROOM_AGE = timedelta(minutes=30)


class RoomCleanup(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        # guild_id -> enemy_nation_id -> monotonic time the enemy was first seen idle
        self._empty_since: dict[int, dict[int, float]] = {}
        self.cleanup_loop.start()

    def cog_unload(self):
        self.cleanup_loop.cancel()

    @tasks.loop(seconds=CLEANUP_INTERVAL_SECONDS)
    async def cleanup_loop(self):
        for guild in list(self.bot.guilds):
            try:
                await self._cleanup_guild(guild)
            except Exception:
                # One server never stops the loop; the reason is always logged.
                log.exception("war room cleanup failed for guild %s", guild.id)

    @cleanup_loop.before_loop
    async def _before_cleanup_loop(self):
        await self.bot.wait_until_ready()

    async def _cleanup_guild(self, guild: discord.Guild) -> None:
        cfg = await database.get_guild_config(guild.id)
        if not cfg or not cfg.get("api_key") or not cfg.get("alliance_id"):
            return
        if not await database.is_warroom_enabled(guild.id):
            self._empty_since.pop(guild.id, None)
            return
        rooms = await database.get_all_war_rooms(guild.id)
        if not rooms:
            self._empty_since.pop(guild.id, None)
            return

        # Raises when the API fails, so a failed call can never look like "no wars".
        wars = await self.bot.pw_client.get_active_wars(cfg["api_key"], cfg["alliance_id"])
        fighting = enemies_fighting(wars, cfg["alliance_id"])

        warroom = self.bot.get_cog("Warroom")
        tracked = getattr(warroom, "_tracked_wars", {}).get(guild.id, {}) if warroom else {}
        pending = {int(info["enemy_id"]) for info in tracked.values()}

        now_utc = datetime.now(timezone.utc)
        old_rooms = []
        for room in rooms:
            channel = guild.get_channel(int(room["channel_id"]))
            if channel is None or now_utc - channel.created_at < MIN_ROOM_AGE:
                continue
            old_rooms.append(room)

        delete, timers = rooms_to_delete(
            old_rooms, fighting, pending, self._empty_since.get(guild.id, {}), time.monotonic()
        )
        self._empty_since[guild.id] = timers
        for room in delete:
            await self._delete_room(guild, room, warroom)

    async def _delete_room(self, guild: discord.Guild, room: dict, warroom) -> None:
        channel_id = int(room["channel_id"])
        enemy_id = int(room["enemy_nation_id"])
        channel = guild.get_channel(channel_id)
        if channel is not None:
            try:
                await channel.delete(reason="Enemy is no longer fighting our alliance")
            except discord.NotFound:
                pass  # already gone
            except discord.HTTPException:
                log.exception("could not delete war room %s; will retry", channel_id)
                return  # keep the record so the next cycle tries again
        await database.delete_war_room(guild.id, enemy_id)
        if warroom is not None:
            warroom._granted = {key for key in warroom._granted if key[0] != channel_id}
        self._empty_since.get(guild.id, {}).pop(enemy_id, None)
        log.info("deleted war room %s (enemy %s is not fighting our alliance)", channel_id, enemy_id)


async def setup(bot: commands.Bot):
    await bot.add_cog(RoomCleanup(bot))
