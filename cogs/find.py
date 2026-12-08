"""
/find enemy <alliance> [criteria] — list the best-matching nations of an enemy alliance.

`alliance` can be a link, an ID or a name. `criteria` is optional:
Weak ground, High infra or Strong military (without it: biggest score first).
Nations in vacation mode are skipped. Everything comes from API data, so the
result can be slightly out of date.
"""

from __future__ import annotations

import logging

import discord
from discord import app_commands
from discord.ext import commands

from utils import database, embeds
from utils.pw_targets import fetch_alliance_targets
from utils.targets import (
    CRITERIA,
    CRITERIA_HELP,
    describe_target,
    parse_alliance_input,
    rank_targets,
)

log = logging.getLogger("test-bot.find")


class Find(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    find_group = app_commands.Group(name="find", description="Find targets for our alliance")

    @find_group.command(name="enemy", description="Find nations in an enemy alliance (weak ground, high infra, strong military)")
    @app_commands.describe(
        alliance="Enemy alliance link, ID or name",
        criteria="What to look for (default: biggest score first)",
    )
    @app_commands.choices(
        criteria=[app_commands.Choice(name=label, value=key) for key, label in CRITERIA.items()]
    )
    async def enemy(
        self,
        interaction: discord.Interaction,
        alliance: str,
        criteria: app_commands.Choice[str] | None = None,
    ):
        if interaction.guild is None:
            await interaction.response.send_message(
                embed=embeds.error("Server only", "Use this in a server."), ephemeral=True
            )
            return
        if not await database.user_has_gov_role(interaction.guild_id, interaction.user):
            await interaction.response.send_message(
                embed=embeds.error("Permission Denied", "Only Admins and government roles can use `/find enemy`."),
                ephemeral=True,
            )
            return

        api_key = await database.get_api_key(interaction.guild_id)
        if not api_key:
            await interaction.response.send_message(
                embed=embeds.error("Not Configured", "Run `/setup apikey` first."), ephemeral=True
            )
            return

        kind, value = parse_alliance_input(alliance)
        if kind == "empty":
            await interaction.response.send_message(
                embed=embeds.error("Missing alliance", "Give an alliance link, ID or name."), ephemeral=True
            )
            return

        await interaction.response.defer()
        our_alliance = await database.get_alliance_id(interaction.guild_id)
        try:
            if kind == "id":
                alliance_id = int(value)
            else:
                found = await self.bot.pw_client.get_alliance_by_name(api_key, value)
                if not found:
                    await interaction.followup.send(
                        embed=embeds.error("Not Found", f"No alliance named `{value}`. Try its link or ID.")
                    )
                    return
                alliance_id = int(found["id"])

            if our_alliance and str(alliance_id) == str(our_alliance):
                await interaction.followup.send(
                    embed=embeds.error("Friendly alliance", "That is our own alliance.")
                )
                return

            data = await fetch_alliance_targets(self.bot.pw_client, api_key, alliance_id)
        except Exception as exc:
            log.exception("find enemy lookup failed")
            await interaction.followup.send(embed=embeds.error("API Error", f"```{str(exc)[:1500]}```"))
            return

        if not data:
            await interaction.followup.send(
                embed=embeds.error("Not Found", f"No alliance with ID `{alliance_id}`.")
            )
            return

        key = criteria.value if criteria else None
        top, eligible, skipped = rank_targets(data.get("nations") or [], key)

        label = CRITERIA.get(key, "Biggest score")
        note = CRITERIA_HELP.get(key, "highest score first")
        header = f"**{data.get('name') or alliance_id}** · {eligible} attackable nation(s)"
        if skipped:
            header += f" ({skipped} in vacation mode skipped)"
        header += f"\nSorted by **{label}**: {note}."
        body = "\n\n".join(describe_target(n, i) for i, n in enumerate(top, 1)) or "No attackable nations found."

        embed = embeds.info(f"Find enemy — {label}", f"{header}\n\n{body}"[:4000])
        embed.set_footer(text="API data can be slightly out of date — verify in-game before declaring.")
        await interaction.followup.send(embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(Find(bot))
