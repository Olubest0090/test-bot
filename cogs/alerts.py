"""
/alerts — configure war & espionage alert channels + background poller.

Poller behaviour (see utils/war_alerts.py for the tested decision logic):
  * Defensive wars  -> defensive channel, pings the attacked member + MA role,
                       and creates/reuses a private war room.
  * Offensive wars  -> offensive channel (no pings).
  * Each war is announced once per server and side (Supabase `seen_wars`).
  * First run per server silently marks already-active wars as seen.
"""

from __future__ import annotations

import asyncio
import logging

import discord
from discord import app_commands
from discord.ext import commands, tasks

from utils import database, embeds, war_alerts
from utils.nations import alliance_name, mil_line, nation_block, position_label, war_url

log = logging.getLogger("test-bot.alerts")

POLL_INTERVAL_SECONDS = 90

CHANNEL_CHOICES = [
    app_commands.Choice(name="Defensive Wars", value="defense_channel_id"),
    app_commands.Choice(name="Offensive Wars", value="offensive_channel_id"),
    app_commands.Choice(name="Espionage", value="espionage_channel_id"),
    app_commands.Choice(name="MA Notifications", value="ma_notify_channel_id"),
]


class Alerts(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._locks: dict[int, asyncio.Lock] = {}
        self.poll_wars.start()

    def cog_unload(self):
        self.poll_wars.cancel()

    alerts_group = app_commands.Group(
        name="alerts",
        description="Configure war and espionage alerts",
        default_permissions=discord.Permissions(administrator=True),
    )

    @alerts_group.command(name="channel", description="Set the channel for a type of alert")
    @app_commands.choices(alert_type=CHANNEL_CHOICES)
    async def set_channel(
        self,
        interaction: discord.Interaction,
        alert_type: app_commands.Choice[str],
        channel: discord.TextChannel,
    ):
        await database.set_alert_channel(interaction.guild_id, alert_type.value, channel.id)
        await interaction.response.send_message(
            embed=embeds.success(
                "Alert Channel Set",
                f"**{alert_type.name}** alerts will post in {channel.mention}.",
            ),
            ephemeral=True,
        )

    @alerts_group.command(name="list", description="Show current alert configuration")
    async def list_config(self, interaction: discord.Interaction):
        cfg = await database.get_guild_config(interaction.guild_id) or {}
        alerts = await database.get_alerts_config(interaction.guild_id) or {}

        def ch(cid):
            return f"<#{cid}>" if cid else "*not set*"

        text = (
            f"**Alliance:** {cfg.get('alliance_name') or '*not set*'} (`{cfg.get('alliance_id') or '—'}`)\n\n"
            f"**Defense:** {ch(alerts.get('defense_channel_id'))}\n"
            f"**Offense:** {ch(alerts.get('offensive_channel_id'))}\n"
            f"**Espionage:** {ch(alerts.get('espionage_channel_id'))}\n"
            f"**MA Notify:** {ch(alerts.get('ma_notify_channel_id'))}"
        )
        await interaction.response.send_message(embed=embeds.info("Alert Configuration", text), ephemeral=True)

    @alerts_group.command(name="refresh", description="Check for new wars right now")
    async def refresh(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        try:
            res = await self._poll_guild(interaction.guild, fresh=True)
        except Exception as e:
            log.exception("manual refresh failed")
            await interaction.followup.send(embed=embeds.error("Refresh Failed", f"```{str(e)[:1500]}```"))
            return
        if res is None:
            await interaction.followup.send(
                embed=embeds.error("Not Configured", "Set `/setup apikey` and `/setup alliance` first.")
            )
            return
        lines = []
        if res.state_error:
            lines.append(f"⚠️ **Run the SQL migration first** (`war_alert_state` unreadable): `{res.state_error[:200]}`")
        if res.baselined is not None:
            lines.append(f"First run: marked **{res.baselined}** already-active war(s) as seen (no alerts sent).")
        lines.append(f"Alerts sent: **{len(res.sent)}** · War rooms: **{len(res.rooms)}** · "
                     f"Failed (will retry): **{len(res.failed)}** · No channel set: **{res.skipped_no_channel}**")
        for wid, side, err in res.failed[:5]:
            lines.append(f"- war {wid} ({side}): `{err[:150]}`")
        make = embeds.warning if (res.failed or res.state_error) else embeds.success
        await interaction.followup.send(embed=make("Refresh Complete", "\n".join(lines)))

    # ------------------------------------------------------------------
    # Poller
    # ------------------------------------------------------------------

    @tasks.loop(seconds=POLL_INTERVAL_SECONDS)
    async def poll_wars(self):
        for guild in list(self.bot.guilds):
            try:
                await self._poll_guild(guild)
            except Exception:
                # Logged (it used to be swallowed silently). One guild never kills the loop.
                log.exception("war poll failed for guild %s", guild.id)

    @poll_wars.before_loop
    async def _before_poll(self):
        await self.bot.wait_until_ready()

    async def _poll_guild(self, guild: discord.Guild, fresh: bool = False):
        lock = self._locks.setdefault(guild.id, asyncio.Lock())
        async with lock:
            cfg = await database.get_guild_config(guild.id)
            if not cfg or not cfg.get("api_key") or not cfg.get("alliance_id"):
                return None

            alerts = await database.get_alerts_config(guild.id) or {}
            wars = await self.bot.pw_client.get_active_wars(cfg["api_key"], cfg["alliance_id"], fresh=fresh)
            rooms_enabled = await database.is_warroom_enabled(guild.id)
            warroom_cog = self.bot.get_cog("Warroom")

            async def ensure(war):
                if warroom_cog is None:
                    return None
                return await warroom_cog.ensure_room_for_war(guild, war)

            async def send(side, war, room_id, room_note):
                return await self._send_alert(guild, alerts, side, war, room_id, room_note)

            res = await war_alerts.process_guild_wars(
                database,
                guild.id,
                alerts,
                wars,
                our_alliance_id=cfg["alliance_id"],
                rooms_enabled=rooms_enabled,
                send_alert=send,
                ensure_room=ensure,
            )
            if res.sent or res.rooms or res.failed:
                log.info("guild %s: sent=%d rooms=%d failed=%d", guild.id, len(res.sent), len(res.rooms), len(res.failed))
            return res

    # ------------------------------------------------------------------
    # Sending
    # ------------------------------------------------------------------

    async def _get_channel(self, channel_id: int):
        ch = self.bot.get_channel(channel_id)
        if ch:
            return ch
        try:
            return await self.bot.fetch_channel(channel_id)
        except Exception:
            return None

    def _build_embed(self, side: str, war: dict, room_id: int | None, room_note: str | None,
                     attacker_discord: int | None, defender_discord: int | None) -> discord.Embed:
        attacker = war.get("attacker") or {}
        defender = war.get("defender") or {}
        war_id = war.get("id")
        link = f"[War timeline]({war_url(war_id)})"
        info = (
            f"**War ID:** `{war_id}`\n"
            f"**Type:** {str(war.get('war_type') or 'Unknown').title()}\n"
            f"**Turns left:** {war.get('turns_left', '?')}/60\n"
            f"{link}"
        )

        if side == "defense":
            embed = embeds.warning(
                "🛡️ Defensive War Declared",
                f"**{attacker.get('nation_name', '?')}** ({alliance_name(attacker)}) attacked "
                f"**{defender.get('nation_name', '?')}**",
            )
            victim = nation_block(defender)
            if defender_discord:
                victim += f"\nDiscord: <@{defender_discord}>"
            embed.add_field(name="Attacked member", value=victim, inline=False)
            embed.add_field(
                name="Attacker",
                value=f"{nation_block(attacker)}\nPosition: {position_label(attacker)}",
                inline=False,
            )
            embed.add_field(name="Enemy alliance", value=alliance_name(attacker), inline=True)
            embed.add_field(name="War", value=info, inline=True)
            if room_id:
                embed.add_field(name="War room", value=f"<#{room_id}>", inline=False)
            elif room_note:
                embed.add_field(name="War room", value=f"⚠️ {room_note}", inline=False)
            return embed

        embed = embeds.info(
            "⚔️ Offensive War Declared",
            f"**{attacker.get('nation_name', '?')}** declared war on **{defender.get('nation_name', '?')}**",
        )
        mine = nation_block(attacker)
        if attacker_discord:
            mine += f"\nDiscord: <@{attacker_discord}>"
        embed.add_field(name="Attacker (ours)", value=mine, inline=False)
        embed.add_field(name="Target", value=nation_block(defender), inline=False)
        embed.add_field(name="Target alliance", value=alliance_name(defender), inline=True)
        embed.add_field(name="War", value=info, inline=True)
        return embed

    async def _send_alert(self, guild: discord.Guild, alerts: dict, side: str, war: dict,
                          room_id: int | None, room_note: str | None) -> bool:
        channel_id = alerts.get(war_alerts.SIDE_CHANNEL[side])
        channel = await self._get_channel(channel_id) if channel_id else None
        if channel is None:
            log.error("guild %s: %s alert channel %s not reachable", guild.id, side, channel_id)
            return False

        attacker = war.get("attacker") or {}
        defender = war.get("defender") or {}
        a_id = await database.get_discord_id_for_nation(int(attacker["id"])) if attacker.get("id") else None
        d_id = await database.get_discord_id_for_nation(int(defender["id"])) if defender.get("id") else None

        embed = self._build_embed(side, war, room_id, room_note, a_id, d_id)

        content = None
        allowed = discord.AllowedMentions(users=True, roles=False, everyone=False)
        if side == "defense":
            pings = []
            if d_id:
                pings.append(f"<@{d_id}>")
            ma_role_id = await database.get_guild_role(guild.id, "MA")
            if ma_role_id:
                pings.append(f"<@&{ma_role_id}>")
                allowed = discord.AllowedMentions(users=True, roles=[discord.Object(id=ma_role_id)], everyone=False)
            else:
                log.warning("guild %s: no MA role registered (/setup role) — defensive alert has no MA ping", guild.id)
            content = " ".join(pings) or None

        try:
            await channel.send(content=content, embed=embed, allowed_mentions=allowed)
            return True
        except discord.Forbidden:
            log.error("guild %s: missing permission to send in #%s (needs View Channel, Send Messages, Embed Links)",
                      guild.id, getattr(channel, "name", channel_id))
            return False
        except discord.HTTPException:
            log.exception("guild %s: Discord rejected the alert for war %s", guild.id, war.get("id"))
            return False


async def setup(bot: commands.Bot):
    await bot.add_cog(Alerts(bot))
