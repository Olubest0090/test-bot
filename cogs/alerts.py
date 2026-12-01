"""
/alerts — configure war & espionage alert channels + background poller.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone

import discord
from discord import app_commands
from discord.ext import commands, tasks

from utils import database, embeds


CHANNEL_CHOICES = [
    app_commands.Choice(name="Defensive Wars", value="defense_channel_id"),
    app_commands.Choice(name="Offensive Wars", value="offensive_channel_id"),
    app_commands.Choice(name="Espionage", value="espionage_channel_id"),
    app_commands.Choice(name="MA Notifications", value="ma_notify_channel_id"),
]


class Alerts(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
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

    # ------------------------------------------------------------------
    # Background poller (simple version)
    # ------------------------------------------------------------------

    @tasks.loop(seconds=90)
    async def poll_wars(self):
        await self.bot.wait_until_ready()
        for guild in self.bot.guilds:
            try:
                await self._check_guild(guild)
            except Exception:
                pass  # don't let one guild kill the loop

    async def _check_guild(self, guild: discord.Guild):
        cfg = await database.get_guild_config(guild.id)
        if not cfg or not cfg.get("api_key") or not cfg.get("alliance_id"):
            return

        alerts = await database.get_alerts_config(guild.id) or {}
        api_key = cfg["api_key"]
        alliance_id = cfg["alliance_id"]

        try:
            wars = await self.bot.pw_client.get_active_wars(api_key, alliance_id)
        except Exception:
            return

        for war in wars:
            war_id = war["id"]
            # For now we only post new defensive wars as a basic example
            if war.get("_side") != "defense":
                continue

            # Do not announce the same active war every polling cycle.
            if await database.is_war_alerted(guild.id, int(war_id), "alerted_defense"):
                continue

            defense_ch_id = alerts.get("defense_channel_id")
            if not defense_ch_id:
                continue

            channel = guild.get_channel(defense_ch_id) or await self.bot.fetch_channel(defense_ch_id)
            if not channel:
                continue

            attacker = war.get("attacker") or {}
            defender = war.get("defender") or {}

            embed = embeds.warning(
                "🛡️ Defensive War Declared",
                f"**{defender.get('nation_name', '?')}** is under attack by "
                f"**{attacker.get('nation_name', '?')}** "
                f"({(attacker.get('alliance') or {}).get('name', 'None')})\n\n"
                f"[War Timeline](https://test.politicsandwar.com/nation/war/timeline/war={war_id})",
            )
            try:
                await channel.send(embed=embed)
                await database.mark_war_alerted(
                    guild.id, int(war_id), "alerted_defense"
                )
            except Exception:
                # Failed sends are not marked, so the next poll can retry.
                import logging
                logging.getLogger("test-bot.alerts").exception(
                    "Failed to send/record war alert %s", war_id
                )


async def setup(bot: commands.Bot):
    await bot.add_cog(Alerts(bot))
