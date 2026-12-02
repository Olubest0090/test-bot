"""
/warroom — war rooms (create / close / list / sync / auto).

Automatic rooms: when the alert poller sees a NEW defensive war it calls
Warroom.ensure_room_for_war(). One private room per ENEMY NATION per server;
if the same enemy hits several of our members they share the room.

Private by design: @everyone cannot see the room. Access is granted to the
registered government roles (MA, GOV, EA, FA, IA), to the bot, and to the
attacked member (if linked).
"""

from __future__ import annotations

import logging

import discord
from discord import app_commands
from discord.ext import commands

from utils import database, embeds, war_rooms
from utils.nations import nation_block, nation_url, war_url

log = logging.getLogger("test-bot.warroom")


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

    async def _grant_member(self, guild: discord.Guild, channel_id: int, our_nation: dict, war: dict | None) -> None:
        """Give the attacked member access (once) and tell them they are in the room."""
        nation_id = our_nation.get("id")
        if not nation_id:
            return
        uid = await database.get_discord_id_for_nation(int(nation_id))
        if not uid or await database.is_room_participant(channel_id, uid):
            return
        channel = guild.get_channel(channel_id)
        member = guild.get_member(uid)
        if member is None:
            try:
                member = await guild.fetch_member(uid)
            except discord.HTTPException:
                member = None
        if channel and member:
            try:
                await channel.set_permissions(
                    member, view_channel=True, send_messages=True, read_message_history=True
                )
                extra = f" ([war timeline]({war_url(war['id'])}))" if war else ""
                await channel.send(f"{member.mention} you're in this war room — coordinate with MA here.{extra}")
            except discord.HTTPException:
                log.exception("could not grant %s access to %s", uid, channel_id)
                return
        await database.add_room_participant(channel_id, uid)

    # ------------------------------------------------------------------
    # Called by the alert poller
    # ------------------------------------------------------------------

    async def ensure_room_for_war(self, guild: discord.Guild, war: dict) -> int | None:
        enemy = war.get("attacker") or {}
        ours = war.get("defender") or {}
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

    @warroom_group.command(name="auto", description="Turn automatic war rooms for new defensive wars on or off")
    @app_commands.describe(enabled="True = create a private room for each new defensive enemy")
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

    @warroom_group.command(name="sync", description="Create rooms now for all CURRENT defensive wars")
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
            if war.get("_side") != "defense" or str(war.get("_our_position") or "").upper() == "APPLICANT":
                continue
            a = (war.get("attacker") or {}).get("alliance_id")
            if a and str(a) == str(alliance_id):
                continue
            try:
                before = await database.get_war_room(interaction.guild_id, int((war.get("attacker") or {})["id"]))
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
