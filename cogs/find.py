"""
/find enemy <alliance> [criteria] [me] [score] — targets in an enemy alliance that YOU can hit.

`alliance` can be a link, an ID or a name. `criteria` is optional: Weak ground,
High infra or Strong military (without it: biggest score first).

Your war range (75%-250% of your score) comes from, in this order:
  1. `score`  — a number you type (for people without a nation),
  2. `me`     — any nation ID, link or name,
  3. your linked nation (/link).
Beige nations, nations in vacation mode and nations with all defensive slots in
use are left out because they cannot be declared on right now. Everything comes
from API data, so the result can be slightly out of date.
"""

from __future__ import annotations

import logging

import discord
from discord import app_commands
from discord.ext import commands

from utils import database, embeds
from utils.nations import _num, resolve_nation
from utils.pw_targets import fetch_alliance_targets
from utils.targets import (
    CRITERIA,
    CRITERIA_HELP,
    describe_target,
    format_range,
    parse_alliance_input,
    rank_targets,
    summarize_excluded,
)

log = logging.getLogger("test-bot.find")


class Find(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    find_group = app_commands.Group(name="find", description="Find targets for our alliance")

    async def _my_war_score(self, api_key: str, user_id: int, me: str | None, score: float | None):
        """(score, who) on success, or (None, error text)."""
        if score is not None:
            if score <= 0:
                return None, "Your score must be above 0."
            return float(score), "score you entered"
        if me:
            nation = await resolve_nation(self.bot.pw_client, api_key, me)
            if not nation:
                return None, f"Nation `{me}` was not found."
        else:
            my_id = await database.get_nation_id_for_user(user_id)
            nation = await self.bot.pw_client.get_nation(api_key, my_id) if my_id else None
            if not nation:
                return None, (
                    "I don't know your war range. Link your nation with `/link`, "
                    "or add `me:` (any nation) or `score:` (a number)."
                )
        value = _num(nation.get("score"))
        if value <= 0:
            return None, "That nation has no score."
        return value, nation.get("nation_name") or "your nation"

    @find_group.command(name="enemy", description="Find nations in an enemy alliance that you can hit")
    @app_commands.describe(
        alliance="Enemy alliance link, ID or name",
        criteria="What to look for (default: biggest score first)",
        me="Your nation ID, link or name (default: your linked nation)",
        score="Your nation score, if you have no nation",
    )
    @app_commands.choices(
        criteria=[app_commands.Choice(name=label, value=key) for key, label in CRITERIA.items()]
    )
    async def enemy(
        self,
        interaction: discord.Interaction,
        alliance: str,
        criteria: app_commands.Choice[str] | None = None,
        me: str | None = None,
        score: float | None = None,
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
            my_score, who = await self._my_war_score(api_key, interaction.user.id, me, score)
            if my_score is None:
                await interaction.followup.send(embed=embeds.error("Your war range is unknown", who))
                return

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
        result = rank_targets(data.get("nations") or [], key, my_score)

        crit_label = CRITERIA.get(key, "Biggest score")
        note = CRITERIA_HELP.get(key, "highest score first")
        lines = [
            f"**{data.get('name') or alliance_id}** · {result['eligible']} nation(s) you can hit",
            f"Your war range: **{format_range(my_score)}** (score {my_score:,.0f}, {who})",
            f"Sorted by **{crit_label}**: {note}.",
        ]
        if result["excluded"]:
            lines.append(f"Skipped: {summarize_excluded(result['excluded'])}.")
        body = "\n\n".join(describe_target(n, i) for i, n in enumerate(result["top"], 1))
        if not body:
            body = "Nobody in that alliance can be declared on right now."

        embed = embeds.info(f"Find enemy — {crit_label}", ("\n".join(lines) + "\n\n" + body)[:4000])
        embed.set_footer(text="API data can be slightly out of date — verify in-game before declaring.")
        await interaction.followup.send(embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(Find(bot))
