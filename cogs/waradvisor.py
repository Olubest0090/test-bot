"""
/advise — military comparison, score-range check, battle-odds ESTIMATES and
practical recommendations. Estimates are not guarantees.
"""

from __future__ import annotations

import logging

import discord
from discord import app_commands
from discord.ext import commands

from utils import database, embeds
from utils.advice import build_advice
from utils.nations import _int, _num, mil_line, nation_url, resolve_nation

log = logging.getLogger("test-bot.advise")


def _ratio(a, b) -> str:
    if b == 0:
        return "∞" if a > 0 else "—"
    return f"{a / b:.2f}x"


class WarAdvisor(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="advise", description="Military comparison, battle odds estimate and advice vs an enemy")
    @app_commands.describe(
        enemy="Enemy nation ID, URL or name",
        me="Your nation ID, URL or name (defaults to your linked nation)",
    )
    async def advise(self, interaction: discord.Interaction, enemy: str, me: str | None = None):
        api_key = await database.get_api_key(interaction.guild_id)
        if not api_key:
            await interaction.response.send_message(
                embed=embeds.error("Not Configured", "Run `/setup apikey` first."), ephemeral=True
            )
            return

        await interaction.response.defer()
        try:
            enemy_n = await resolve_nation(self.bot.pw_client, api_key, enemy)
            if not enemy_n:
                await interaction.followup.send(embed=embeds.error("Enemy Not Found", f"`{enemy}`"))
                return

            my_n = None
            if me:
                my_n = await resolve_nation(self.bot.pw_client, api_key, me)
            else:
                my_id = await database.get_nation_id_for_user(interaction.user.id)
                if my_id:
                    my_n = await self.bot.pw_client.get_nation(api_key, my_id)
            if not my_n:
                await interaction.followup.send(embed=embeds.error(
                    "Your Nation Unknown", "Link your nation with `/link` or pass the `me` parameter."))
                return
        except Exception as e:
            log.exception("advise lookup failed")
            await interaction.followup.send(embed=embeds.error("API Error", f"```{str(e)[:1500]}```"))
            return

        a = build_advice(my_n, enemy_n)

        def row(label, key):
            return f"`{label:<9}{_int(my_n.get(key)):>9,}  vs  {_int(enemy_n.get(key)):<9,} ({_ratio(_int(my_n.get(key)), _int(enemy_n.get(key)))})`"

        lines = [
            f"**You:** [{my_n['nation_name']}]({nation_url(my_n['id'])}) — {a['my_score']:,.2f}",
            f"**Enemy:** [{enemy_n['nation_name']}]({nation_url(enemy_n['id'])}) — {a['enemy_score']:,.2f}",
            "",
            "**Score range**",
            f"You can declare on {a['my_range'][0]:,.0f}–{a['my_range'][1]:,.0f}: "
            f"{'✅ in range' if a['can_hit'] else '❌ out of range'}",
            f"They can declare on {a['enemy_range'][0]:,.0f}–{a['enemy_range'][1]:,.0f}: "
            f"{'⚠️ you are in their range' if a['can_be_hit'] else 'you are outside their range'}",
            "",
            "**Military**",
            row("Soldiers", "soldiers"),
            row("Tanks", "tanks"),
            row("Aircraft", "aircraft"),
            row("Ships", "ships"),
            f"`Missiles  {_int(my_n.get('missiles')):>9,}  vs  {_int(enemy_n.get('missiles')):<9,}`",
            f"`Nukes     {_int(my_n.get('nukes')):>9,}  vs  {_int(enemy_n.get('nukes')):<9,}`",
            f"`Spies     {_int(my_n.get('spies')):>9,}  vs  {_int(enemy_n.get('spies')):<9,}`",
        ]
        if a["existing_war"]:
            w = a["existing_war"]
            lines += ["", f"⚔️ You are already at war with them (war `{w['id']}`, {w['turns_left']} turns left)."]

        lines += ["", "**Estimated odds if you attack** (per attack, you as attacker)"]
        for k in ("air", "ground", "naval"):
            o = a["odds"][k]
            lines.append(
                f"`{k:<6}` win ~{o['win_pct']:.0f}% · immense ~{o['immense_pct']:.0f}% · "
                f"fail ~{o['fail_pct']:.0f}% · {o['map_cost']} MAP ({o['label']})"
            )

        if a["considerations"]:
            lines += ["", "**Blockers / cautions**"] + [f"• {c}" for c in a["considerations"]]
        lines += ["", "**Recommendations**"] + [f"• {r}" for r in a["recommendations"]]
        if a["notes"]:
            lines += ["", "**Notes**"] + [f"• {n}" for n in a["notes"]]

        embed = embeds.info("War Advice", "\n".join(lines)[:4000])
        embed.set_footer(
            text="Estimates from standard formulas with fully-armed soldiers and no modifiers — not guarantees."
        )
        await interaction.followup.send(embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(WarAdvisor(bot))
