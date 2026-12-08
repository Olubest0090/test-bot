"""
/warroom — war rooms (create / close / list / sync / auto) and the live attack feed.

Automatic rooms: when the alert poller sees a NEW war (defensive OR offensive)
it calls Warroom.ensure_room_for_war(). One private room per ENEMY NATION per
server; every member fighting that enemy shares the room.

Live attack feed: every minute, each room gets the new attacks of its active
wars posted into it (see utils/attacks.py). Each attack shows what BOTH sides
lost, and the newest attack of a batch also shows the enemy's current total
military. The same pass also makes sure every member who is fighting that enemy
has access, so nobody is missed if their war was announced before the room existed.

War-end loot report: when a tracked war leaves the active list, its final
VICTORY (loot from the loser) and ALLIANCELOOT (loot from the loser's alliance)
attacks are posted once in the room (see utils/war_end.py). Wars are tracked in
memory, so a war that ends while the bot is restarting is not reported.

Private by design: @everyone cannot see the room. Access is granted to the
registered government roles (MA, GOV, EA, FA, IA), to the bot, and to the
members fighting the enemy (if linked).
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

import discord
from discord import app_commands
from discord.ext import commands, tasks

from utils import attack_state, attacks, database, embeds, war_end, war_rooms
from utils.nations import nation_block, nation_url, war_url
from utils.pw_api import PWApiError
from utils.pw_attack_batch import fetch_attacks_for_wars
from utils.pw_attacks import fetch_war_attacks

log = logging.getLogger("test-bot.warroom")

ATTACK_FEED_INTERVAL_SECONDS = 60
MAX_ATTACK_QUERIES_PER_CYCLE = 30   # API calls (one per war) per server per cycle
MAX_ATTACKS_PER_ROOM_PER_CYCLE = 20
MAX_END_CHECKS = 10                 # cycles to look for loot after a war leaves the active list


def build_pin_embed(enemy: dict, our_nations: list[dict], wars: list[dict] | None = None) -> discord.Embed:
    embed = embeds.info(f"War Room — {enemy.get('nation_name', 'Unknown')}")
    embed.url = nation_url(enemy.get("id"))
    parts = [f"**Enemy**\n{nation_block(enemy)}"]
    leader = enemy.get("leader_name")
    if leader:
        parts[0] += f"\nLeader: {leader}"
    if our_nations:
        parts.append("**Our members in this fight**\n" + "\n\n".join(nation_block(n) for n in our_nations))
    if wars:
        parts.append("**War timelines**\n" + "\n".join(f"[War {w['id']}]({war_url(w['id'])})" for w in wars))
    embed.description = "\n\n".join(parts)[:4000]
    return embed


class Warroom(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        # (channel_id, discord_user_id) already given access; avoids a database
        # lookup for every member on every feed cycle.
        self._granted: set[tuple[int, int]] = set()
        # guild_id -> war_id -> {"war": last seen war data, "enemy_id": int, "checks": int}
        # Wars seen active in a room; used to spot when one ends and report its loot.
        self._tracked_wars: dict[int, dict[int, dict]] = {}
        self.attack_feed.start()

    def cog_unload(self):
        self.attack_feed.cancel()

    warroom_group = app_commands.Group(
        name="warroom",
        description="Manage war rooms",
        default_permissions=discord.Permissions(manage_channels=True),
    )

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    async def _gov_role_ids(self, guild: discord.Guild) -> list[int]:
        role_map = {rt: await database.get_guild_role(guild.id, rt) for rt in war_rooms.GOV_ROLE_TYPES}
        return war_rooms.access_role_ids(role_map)

    async def _overwrites(self, guild: discord.Guild) -> dict:
        ow = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            guild.me: discord.PermissionOverwrite(
                view_channel=True, send_messages=True, manage_channels=True,
                embed_links=True, read_message_history=True, manage_messages=True,
            ),
        }
        for rid in await self._gov_role_ids(guild):
            role = guild.get_role(rid)
            if role:
                ow[role] = discord.PermissionOverwrite(
                    view_channel=True, send_messages=True, read_message_history=True,
                )
        return ow

    async def _get_or_create_category(self, guild: discord.Guild) -> discord.CategoryChannel:
        settings = await database.get_warroom_settings(guild.id) or {}
        name = settings.get("war_category_prefix") or war_rooms.DEFAULT_CATEGORY
        for cat in guild.categories:
            if cat.name == name:
                return cat
        return await guild.create_category(
            name,
            overwrites={
                guild.default_role: discord.PermissionOverwrite(view_channel=False),
                guild.me: discord.PermissionOverwrite(view_channel=True, manage_channels=True, send_messages=True),
            },
            reason="Test Bot war rooms",
        )

    async def _channel_exists(self, channel_id: int) -> bool:
        if self.bot.get_channel(channel_id):
            return True
        try:
            await self.bot.fetch_channel(channel_id)
            return True
        except discord.NotFound:
            return False  # really gone; any other error propagates (never duplicate on a hiccup)

    async def _create_room(self, guild: discord.Guild, enemy: dict, our_nations: list[dict],
                           wars: list[dict] | None = None,
                           category: discord.CategoryChannel | None = None):
        category = category or await self._get_or_create_category(guild)
        channel = await guild.create_text_channel(
            name=war_rooms.room_channel_name(enemy),
            category=category,
            overwrites=await self._overwrites(guild),
            topic=war_rooms.room_topic(enemy, nation_url(enemy.get("id"))),
            reason=f"War room vs {enemy.get('nation_name')}",
        )
        pin_id = None
        try:
            msg = await channel.send(embed=build_pin_embed(enemy, our_nations, wars))
            pin_id = msg.id
            try:
                await msg.pin()
            except discord.HTTPException:
                pass
        except discord.HTTPException:
            log.exception("could not post the info embed in %s", channel.id)
        return channel.id, category.id, pin_id

    async def _delete_channel(self, guild: discord.Guild, channel_id: int) -> None:
        ch = guild.get_channel(channel_id)
        if ch:
            await ch.delete(reason="War room record could not be saved")

    async def _grant_member(self, guild: discord.Guild, channel_id: int, our_nation: dict, war: dict | None) -> bool:
        """Give a member access (once) and tell them they are in the room.

        Returns True only when access was newly granted. A member is recorded as a
        participant ONLY after access really worked, so a failed attempt (member
        not found, Discord error) is retried on the next cycle instead of lost.
        """
        nation_id = our_nation.get("id")
        if not nation_id:
            return False
        uid = await database.get_discord_id_for_nation(int(nation_id))
        if not uid:
            return False  # nation is not linked to a Discord account
        key = (int(channel_id), int(uid))
        if key in self._granted:
            return False
        if await database.is_room_participant(channel_id, uid):
            self._granted.add(key)
            return False

        channel = guild.get_channel(channel_id)
        member = guild.get_member(uid)
        if member is None:
            try:
                member = await guild.fetch_member(uid)
            except discord.HTTPException:
                member = None
        if channel is None or member is None:
            log.warning("cannot add %s to room %s yet (channel or member not found); will retry", uid, channel_id)
            return False

        try:
            await channel.set_permissions(
                member, view_channel=True, send_messages=True, read_message_history=True
            )
        except discord.HTTPException:
            log.exception("could not grant %s access to %s; will retry", uid, channel_id)
            return False

        await database.add_room_participant(channel_id, uid)
        self._granted.add(key)
        try:
            extra = f" ([war timeline]({war_url(war['id'])}))" if war else ""
            await channel.send(f"{member.mention} you're in this war room — coordinate with MA here.{extra}")
        except discord.HTTPException:
            log.warning("could not announce %s in room %s", uid, channel_id)
        return True

    # ------------------------------------------------------------------
    # Called by the alert poller
    # ------------------------------------------------------------------

    async def ensure_room_for_war(self, guild: discord.Guild, war: dict) -> int | None:
        """Create/reuse the room for the ENEMY of this war (works for both sides)
        and give our member access."""
        enemy, ours = attacks.enemy_and_ours(war)
        if not enemy.get("id"):
            return None

        # Fuller enemy data for the pinned embed (falls back to the war's partial data).
        enemy_full = enemy
        api_key = await database.get_api_key(guild.id)
        if api_key:
            try:
                enemy_full = await self.bot.pw_client.get_nation(api_key, int(enemy["id"])) or enemy
            except Exception:
                log.warning("could not load full enemy data for %s", enemy.get("id"))
        enemy_full = {**enemy, **enemy_full}

        channel_id, _created = await war_rooms.ensure_room(
            database,
            guild.id,
            enemy_full,
            channel_exists=self._channel_exists,
            create_room=lambda e: self._create_room(guild, e, [ours], [war]),
            cleanup=lambda cid: self._delete_channel(guild, cid),
        )
        await self._grant_member(guild, channel_id, ours, war)
        return channel_id

    # ------------------------------------------------------------------
    # Live attack feed
    # ------------------------------------------------------------------

    @tasks.loop(seconds=ATTACK_FEED_INTERVAL_SECONDS)
    async def attack_feed(self):
        for guild in list(self.bot.guilds):
            try:
                await self._feed_guild(guild)
            except Exception:
                # One server never stops the loop; the reason is always logged.
                log.exception("attack feed failed for guild %s", guild.id)

    @attack_feed.before_loop
    async def _before_attack_feed(self):
        await self.bot.wait_until_ready()

    @staticmethod
    def _attack_embed(war: dict, attack: dict, enemy_now: dict | None = None) -> discord.Embed:
        title, lines, ours = attacks.describe_attack(war, attack, nation_url, enemy_now)
        embed = discord.Embed(
            title=title,
            description="\n".join(lines)[:4000],
            color=discord.Color.green() if ours else discord.Color.red(),
        )
        embed.set_footer(text=f"War {war.get('id')} · {'our attack' if ours else 'enemy attack'}")
        return embed

    async def _report_war_end(self, guild: discord.Guild, api_key: str, rooms_by_enemy: dict[int, dict],
                              tracked: dict[int, dict], war_id: int) -> None:
        """A tracked war left the active list: post its final loot (once) in its room."""
        info = tracked[war_id]
        room = rooms_by_enemy.get(info["enemy_id"])
        channel = guild.get_channel(int(room["channel_id"])) if room else None
        if channel is None:
            tracked.pop(war_id, None)  # the room is gone, nothing to post into
            return

        info["checks"] += 1
        give_up = info["checks"] >= MAX_END_CHECKS
        try:
            loaded = await fetch_war_attacks(self.bot.pw_client, api_key, war_id, include_ended=True)
        except PWApiError as exc:
            log.warning("could not load the final attacks of war %s: %s", war_id, str(exc)[:200])
            if give_up:
                tracked.pop(war_id, None)
            return

        ids = [int(a["id"]) for a in loaded if a.get("id") is not None]
        seen = await attack_state.seen_among(guild.id, ids)
        loot = war_end.loot_attacks(loaded, seen_ids=seen)
        if not loot:
            # Ended by peace or expiry (no victory), or the API is slow: keep looking a while.
            if give_up:
                tracked.pop(war_id, None)
            return

        title, lines, we_won = war_end.describe_war_end(info["war"], loot, nation_url)
        color = (discord.Color.blurple() if we_won is None
                 else discord.Color.green() if we_won else discord.Color.red())
        embed = discord.Embed(title=title, description="\n".join(lines)[:4000], color=color)
        embed.set_footer(text=f"War {war_id}")
        try:
            await channel.send(embed=embed)
        except discord.HTTPException:
            log.exception("could not post the war-end loot in room %s; will retry", channel.id)
            return
        await attack_state.mark_seen(guild.id, [int(a["id"]) for a in loot])
        tracked.pop(war_id, None)

    async def _feed_guild(self, guild: discord.Guild) -> None:
        cfg = await database.get_guild_config(guild.id)
        if not cfg or not cfg.get("api_key") or not cfg.get("alliance_id"):
            return
        if not await database.is_warroom_enabled(guild.id):
            return
        rooms = await database.get_all_war_rooms(guild.id)
        if not rooms:
            return
        api_key, alliance_id = cfg["api_key"], cfg["alliance_id"]
        rooms_by_enemy = {int(r["enemy_nation_id"]): r for r in rooms}

        wars = await self.bot.pw_client.get_active_wars(api_key, alliance_id)
        wars_by_enemy: dict[int, list[dict]] = {}
        for war in wars:
            if str(war.get("_our_position") or "").upper() == "APPLICANT":
                continue
            if attacks.is_internal_war(war, alliance_id):
                continue
            enemy, _ours = attacks.enemy_and_ours(war)
            if enemy.get("id"):
                wars_by_enemy.setdefault(int(enemy["id"]), []).append(war)

        now = datetime.now(timezone.utc)
        budget = MAX_ATTACK_QUERIES_PER_CYCLE

        # Track wars that have a room; any tracked war that is no longer active has ended.
        tracked = self._tracked_wars.setdefault(guild.id, {})
        active_ids = {int(w["id"]) for w in wars}
        for enemy_id, enemy_wars in wars_by_enemy.items():
            if enemy_id in rooms_by_enemy:
                for war in enemy_wars:
                    tracked[int(war["id"])] = {"war": war, "enemy_id": enemy_id, "checks": 0}
        for war_id in [w for w in tracked if w not in active_ids]:
            if budget <= 0:
                break
            budget -= 1
            await self._report_war_end(guild, api_key, rooms_by_enemy, tracked, war_id)

        # The attacks of every war that has a room, loaded in a few batched requests.
        # (One request per war used to run out of the per-cycle budget on busy servers,
        # so rooms at the end of the list never got their attacks.)
        war_ids = {
            int(w["id"])
            for enemy_id, enemy_wars in wars_by_enemy.items()
            if enemy_id in rooms_by_enemy
            for w in enemy_wars
        }
        attacks_by_war, failed_wars = await fetch_attacks_for_wars(self.bot.pw_client, api_key, war_ids)
        log.info("attack feed guild %s: %d room(s), %d war(s) with a room, %d loaded, %d failed",
                 guild.id, len(rooms), len(war_ids), len(attacks_by_war), len(failed_wars))

        for room in rooms:
            room_wars = wars_by_enemy.get(int(room["enemy_nation_id"]))
            if not room_wars:
                continue
            channel = guild.get_channel(int(room["channel_id"]))
            if channel is None:
                continue

            # 1) Everyone fighting this enemy gets access: members who attacked it
            #    (offensive wars) as well as members it attacked (defensive wars).
            for war in room_wars:
                _enemy, ours = attacks.enemy_and_ours(war)
                await self._grant_member(guild, channel.id, ours, war)

            # 2) New attacks of those wars. Final loot (VICTORY / ALLIANCELOOT) is left to
            #    the war-end report so it is never posted twice.
            fresh: list[tuple[dict, dict]] = []
            for war in room_wars:
                loaded = attacks_by_war.get(int(war["id"]))
                if loaded is None:
                    continue  # could not be loaded this cycle (already logged); retried next cycle
                ids = [int(a["id"]) for a in loaded if a.get("id") is not None]
                seen = await attack_state.seen_among(guild.id, ids)
                new = [
                    a for a in attacks.fresh_attacks(loaded, now=now, seen_ids=seen)
                    if str(a.get("type") or "").upper() not in attacks.LOOT_TYPES
                ]
                log.info("war %s: %d attack(s) loaded, %d already posted, %d new",
                         war.get("id"), len(loaded), len(seen), len(new))
                fresh.extend((war, a) for a in new)

            if not fresh:
                continue
            fresh.sort(key=lambda wa: (attacks.parse_attack_time(wa[1]["date"]), int(wa[1]["id"])))
            batch = fresh[:MAX_ATTACKS_PER_ROOM_PER_CYCLE]

            # The enemy's CURRENT military reflects every attack so far, so it is shown
            # on the newest attack of this batch only (one extra API call per post).
            enemy_now = None
            try:
                enemy_now = await self.bot.pw_client.get_nation(api_key, int(room["enemy_nation_id"]))
            except Exception as exc:
                log.warning("could not load enemy %s for the military line: %s",
                            room["enemy_nation_id"], str(exc)[:150])
            newest_id = int(batch[-1][1]["id"])

            posted: list[int] = []
            step = attacks.MAX_EMBEDS_PER_MESSAGE
            for start in range(0, len(batch), step):
                chunk = batch[start:start + step]
                try:
                    await channel.send(embeds=[
                        self._attack_embed(w, a, enemy_now if int(a["id"]) == newest_id else None)
                        for w, a in chunk
                    ])
                except discord.HTTPException:
                    log.exception("could not post attacks in room %s; will retry", channel.id)
                    break
                posted.extend(int(a["id"]) for _w, a in chunk)
            if posted:
                log.info("posted %d attack(s) in room %s", len(posted), channel.id)
            await attack_state.mark_seen(guild.id, posted)

    # ------------------------------------------------------------------
    # Commands
    # ------------------------------------------------------------------

    @warroom_group.command(name="create", description="Manually create a war room for an enemy nation")
    @app_commands.describe(
        enemy="Enemy nation ID, URL or name",
        category="Category to put the channel in (optional)",
    )
    async def create(
        self,
        interaction: discord.Interaction,
        enemy: str,
        category: discord.CategoryChannel | None = None,
    ):
        api_key = await database.get_api_key(interaction.guild_id)
        if not api_key:
            await interaction.response.send_message(
                embed=embeds.error("Not Configured", "Run `/setup apikey` first."),
                ephemeral=True,
            )
            return

        await interaction.response.defer()
        from utils.nations import resolve_nation
        try:
            nation = await resolve_nation(self.bot.pw_client, api_key, enemy)
        except Exception as e:
            await interaction.followup.send(embed=embeds.error("API Error", str(e)[:1500]))
            return
        if not nation:
            await interaction.followup.send(embed=embeds.error("Not Found", f"No nation matching `{enemy}`."))
            return

        guild = interaction.guild
        try:
            channel_id, created = await war_rooms.ensure_room(
                database,
                guild.id,
                nation,
                channel_exists=self._channel_exists,
                create_room=lambda e: self._create_room(guild, e, [], None, category),
                cleanup=lambda cid: self._delete_channel(guild, cid),
            )
        except discord.Forbidden:
            await interaction.followup.send(embed=embeds.error(
                "Missing Permissions",
                "I need **Manage Channels** (and **Manage Roles** for private rooms) in this server.",
            ))
            return
        except Exception as e:
            log.exception("manual warroom create failed")
            await interaction.followup.send(embed=embeds.error("Create Failed", str(e)[:1500]))
            return

        if created:
            await interaction.followup.send(
                embed=embeds.success("War Room Created", f"<#{channel_id}> for **{nation['nation_name']}**")
            )
        else:
            await interaction.followup.send(
                embed=embeds.info("War Room Exists", f"A room for **{nation['nation_name']}** already exists: <#{channel_id}>")
            )

    @warroom_group.command(name="close", description="Delete a war room channel")
    async def close(self, interaction: discord.Interaction, channel: discord.TextChannel | None = None):
        target = channel or interaction.channel
        row = await database.get_war_room_by_channel(target.id)
        if not row and not target.name.startswith("war-"):
            await interaction.response.send_message(
                embed=embeds.error("Not a War Room", "This does not look like a war room channel."),
                ephemeral=True,
            )
            return

        await interaction.response.send_message(
            embed=embeds.warning("Closing", f"Deleting {target.mention} in 3 seconds…")
        )
        await target.delete(reason=f"War room closed by {interaction.user}")
        try:
            await database.delete_war_room_by_channel(target.id)
        except Exception:
            log.exception("could not remove war room record for %s", target.id)

    @warroom_group.command(name="auto", description="Turn automatic war rooms for new wars on or off")
    @app_commands.describe(enabled="True = create a private room for each new enemy (defensive or offensive)")
    async def auto(self, interaction: discord.Interaction, enabled: bool):
        await database.set_warroom_enabled(interaction.guild_id, enabled)
        await interaction.response.send_message(
            embed=embeds.success("Auto War Rooms", f"Automatic war rooms are now **{'ON' if enabled else 'OFF'}**."),
            ephemeral=True,
        )

    @warroom_group.command(name="list", description="List tracked war rooms")
    async def list_rooms(self, interaction: discord.Interaction):
        rows = await database.get_all_war_rooms(interaction.guild_id)
        enabled = await database.is_warroom_enabled(interaction.guild_id)
        lines = [f"<#{r['channel_id']}> — enemy ID `{r['enemy_nation_id']}`" for r in rows[:40]]
        text = "\n".join(lines) or "No tracked war rooms."
        await interaction.response.send_message(
            embed=embeds.info(f"War Rooms (auto: {'ON' if enabled else 'OFF'})", text), ephemeral=True
        )

    @warroom_group.command(name="sync", description="Create rooms now for all CURRENT wars (defensive and offensive)")
    async def sync(self, interaction: discord.Interaction):
        api_key = await database.get_api_key(interaction.guild_id)
        alliance_id = await database.get_alliance_id(interaction.guild_id)
        if not api_key or not alliance_id:
            await interaction.response.send_message(
                embed=embeds.error("Not Configured", "Set `/setup apikey` and `/setup alliance` first."),
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True)
        try:
            wars = await self.bot.pw_client.get_active_wars(api_key, alliance_id, fresh=True)
        except Exception as e:
            await interaction.followup.send(embed=embeds.error("API Error", str(e)[:1500]))
            return

        made, failed = 0, []
        for war in wars:
            if str(war.get("_our_position") or "").upper() == "APPLICANT":
                continue
            if attacks.is_internal_war(war, alliance_id):
                continue
            enemy, _ours = attacks.enemy_and_ours(war)
            if not enemy.get("id"):
                continue
            try:
                before = await database.get_war_room(interaction.guild_id, int(enemy["id"]))
                await self.ensure_room_for_war(interaction.guild, war)
                if not before:
                    made += 1
            except Exception as e:
                log.exception("sync failed for war %s", war.get("id"))
                failed.append(f"war {war.get('id')}: {type(e).__name__}")
        text = f"Created **{made}** new room(s)."
        if failed:
            text += "\nFailed:\n" + "\n".join(f"- {f}" for f in failed[:10])
        await interaction.followup.send(embed=embeds.success("War Rooms Synced", text))


async def setup(bot: commands.Bot):
    await bot.add_cog(Warroom(bot))
