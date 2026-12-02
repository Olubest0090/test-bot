"""
/counter <enemy> — pick up to three of OUR alliance members who appear able to
attack the enemy, rank them, DM them, and report who received the DM.

Eligibility comes only from API data (score range, vacation mode, free
offensive slots, activity, existing war with the target). Anything the API
cannot tell us is worded as "appears", never as a guarantee.
Only members linked with /link can be DMed.
"""

from __future__ import annotations

import asyncio
import logging

import discord
from discord import app_commands
from discord.ext import commands

from utils import database, embeds
from utils.counter_logic import score_range, select_counters
from utils.nations import (
    _int,
    _num,
    alliance_name,
    declare_url,
    format_last_active,
    free_offensive_slots,
    max_offensive_slots,
    mil_line,
    nation_url,
    num_cities,
    resolve_nation,
)

log = logging.getLogger("test-bot.counter")

DM_DELAY_SECONDS = 1.0


def build_dm_embed(enemy: dict, member: dict, requested_by: str, guild_name: str) -> discord.Embed:
    lo, hi = score_range(_num(member.get("score")))
    e = embeds.warning(
        "⚔️ Counter requested",
        f"**{requested_by}** asked you to counter this nation in **{guild_name}**.",
    )
    e.add_field(
        name="Target",
        value=(
            f"[{enemy.get('nation_name', '?')}]({nation_url(enemy.get('id'))}) · {alliance_name(enemy)}\n"
            f"Leader: {enemy.get('leader_name') or '?'}\n"
            f"Score {_num(enemy.get('score')):,.2f} · {num_cities(enemy)} cities\n"
            f"{mil_line(enemy)}\n"
            f"Last active: {format_last_active(enemy.get('last_active'))}"
        ),
        inline=False,
    )
    e.add_field(
        name="You",
        value=(
            f"Your score {_num(member.get('score')):,.2f} (you can declare on {lo:,.0f}–{hi:,.0f})\n"
            f"Free offensive slots: {free_offensive_slots(member)}/{max_offensive_slots(member)}"
        ),
        inline=False,
    )
    e.add_field(
        name="Links",
        value=f"[Nation]({nation_url(enemy.get('id'))}) · [Declare war]({declare_url(enemy.get('id'))})",
        inline=False,
    )
    e.set_footer(text="Based on API data that may be slightly out of date — verify in-game before declaring.")
    return e


class Counter(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def _dm(self, member_nation: dict, enemy: dict, interaction: discord.Interaction) -> str:
        """Returns a human status line for the report."""
        discord_id = await database.get_discord_id_for_nation(int(member_nation["id"]))
        if not discord_id:
            return "⚠️ not linked to a Discord account (`/link`) — **not DMed**"
        user = interaction.guild.get_member(discord_id)
        if user is None:
            try:
                user = await self.bot.fetch_user(discord_id)
            except discord.NotFound:
                return f"❌ linked account <@{discord_id}> no longer exists — **not DMed**"
            except discord.HTTPException:
                return f"❌ could not look up <@{discord_id}> — **not DMed**"
        try:
            await user.send(
                embed=build_dm_embed(enemy, member_nation, interaction.user.display_name, interaction.guild.name)
            )
            return f"✅ DM delivered to {user.mention}"
        except discord.Forbidden:
            return f"❌ {user.mention} has DMs closed — **not DMed**"
        except discord.HTTPException as e:
            return f"❌ Discord error ({e.status}) for {user.mention} — **not DMed**"

    @app_commands.command(name="counter", description="Find and DM the best 3 members of our alliance to counter an enemy")
    @app_commands.describe(
        enemy="Enemy nation ID, URL or name",
        preview="Only show who would be picked; send no DMs",
        force="Send DMs even if the target looks un-attackable right now",
    )
    async def counter(self, interaction: discord.Interaction, enemy: str, preview: bool = False, force: bool = False):
        if interaction.guild is None:
            await interaction.response.send_message(embed=embeds.error("Server only", "Use this in a server."), ephemeral=True)
            return
        if not await database.user_has_gov_role(interaction.guild_id, interaction.user, ["MA", "GOV"]):
            await interaction.response.send_message(
                embed=embeds.error("Permission Denied", "Only Admins, MA or GOV can use `/counter`."), ephemeral=True
            )
            return

        api_key = await database.get_api_key(interaction.guild_id)
        alliance_id = await database.get_alliance_id(interaction.guild_id)
        if not api_key or not alliance_id:
            await interaction.response.send_message(
                embed=embeds.error("Not Configured", "Set `/setup apikey` and `/setup alliance` first."), ephemeral=True
            )
            return

        await interaction.response.defer()
        try:
            enemy_n = await resolve_nation(self.bot.pw_client, api_key, enemy)
            if not enemy_n:
                await interaction.followup.send(embed=embeds.error("Not Found", f"No nation matching `{enemy}`."))
                return
            members = await self.bot.pw_client.get_alliance_members_full(api_key, int(alliance_id), fresh=True)
        except Exception as e:
            log.exception("counter lookup failed")
            await interaction.followup.send(embed=embeds.error("API Error", f"```{str(e)[:1500]}```"))
            return

        if str(enemy_n.get("alliance_id")) == str(alliance_id):
            await interaction.followup.send(
                embed=embeds.error("Friendly nation", f"**{enemy_n['nation_name']}** is in our own alliance.")
            )
            return

        plan = select_counters(enemy_n, members, limit=3)
        selected, backups = plan["selected"], plan["backups"]

        header = (
            f"**Target:** [{enemy_n['nation_name']}]({nation_url(enemy_n['id'])}) · {alliance_name(enemy_n)}\n"
            f"Score {_num(enemy_n.get('score')):,.2f} · {num_cities(enemy_n)} cities\n{mil_line(enemy_n)}"
        )
        lines = [header, ""]

        blocked = bool(plan["blockers"]) and not force
        for b in plan["blockers"]:
            lines.append(f"⛔ {b}")
        if plan["blockers"]:
            lines.append("")

        if not selected:
            lines.append("**No eligible counters found.** I did not invent any candidates.")
        elif blocked:
            lines.append("No DMs sent. Use `force:true` to DM anyway.")
            lines.append("Would have picked: " + ", ".join(m["nation_name"] for m in selected))
        else:
            lines.append(f"**Top {len(selected)} counter(s)**" + (" — preview, no DMs sent" if preview else ""))
            for i, m in enumerate(selected, 1):
                desc = (
                    f"**{i}. [{m['nation_name']}]({nation_url(m['id'])})** — score {_num(m.get('score')):,.0f}, "
                    f"{free_offensive_slots(m)} free slot(s)"
                )
                if preview:
                    uid = await database.get_discord_id_for_nation(int(m["id"]))
                    status = f"linked to <@{uid}>" if uid else "⚠️ not linked — could not be DMed"
                else:
                    status = await self._dm(m, enemy_n, interaction)
                    await asyncio.sleep(DM_DELAY_SECONDS)
                lines.append(f"{desc}\n   {status}")

        if backups and not blocked:
            lines += ["", "**Next in line:** " + ", ".join(m["nation_name"] for m in backups)]

        if plan["excluded"]:
            lines += ["", "**Excluded:** " + "; ".join(f"{n} {r}" for r, n in sorted(plan["excluded"].items()))]
        lines.append(f"\n_{plan['eligible_total']} of {len(members)} members appear eligible (API data, not a guarantee)._")

        make = embeds.warning if (blocked or not selected) else embeds.success
        await interaction.followup.send(embed=make("Counter Report", "\n".join(lines)[:4000]))


async def setup(bot: commands.Bot):
    await bot.add_cog(Counter(bot))
