"""
/advise — simple war advice based on military comparison.
"""

from __future__ import annotations

import discord
from discord import app_commands
from discord.ext import commands

from utils import database, embeds


class WarAdvisor(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="advise", description="Get a quick military comparison / advice vs an enemy")
    @app_commands.describe(
        enemy="Enemy nation ID or name",
        me="Your nation ID or name (defaults to your linked nation)",
    )
    async def advise(
        self,
        interaction: discord.Interaction,
        enemy: str,
        me: str | None = None,
    ):
        api_key = await database.get_api_key(interaction.guild_id)
        if not api_key:
            await interaction.response.send_message(
                embed=embeds.error("Not Configured", "Run `/setup apikey` first."),
                ephemeral=True,
            )
            return

        await interaction.response.defer()

        # Resolve enemy
        try:
            if enemy.strip().isdigit():
                enemy_n = await self.bot.pw_client.get_nation(api_key, int(enemy))
            else:
                enemy_n = await self.bot.pw_client.get_nation_by_name(api_key, enemy.strip())
        except Exception as e:
            await interaction.followup.send(embed=embeds.error("API Error", str(e)))
            return

        if not enemy_n:
            await interaction.followup.send(embed=embeds.error("Enemy Not Found", f"`{enemy}`"))
            return

        # Resolve self
        my_n = None
        if me:
            try:
                if me.strip().isdigit():
                    my_n = await self.bot.pw_client.get_nation(api_key, int(me))
                else:
                    my_n = await self.bot.pw_client.get_nation_by_name(api_key, me.strip())
            except Exception:
                pass
        else:
            my_id = await database.get_nation_id_for_user(interaction.user.id)
            if my_id:
                my_n = await self.bot.pw_client.get_nation(api_key, my_id)

        if not my_n:
            await interaction.followup.send(
                embed=embeds.error(
                    "Your Nation Unknown",
                    "Link your nation with `/link` or pass the `me` parameter.",
                )
            )
            return

        def mil(n):
            return {
                "soldiers": n.get("soldiers") or 0,
                "tanks": n.get("tanks") or 0,
                "aircraft": n.get("aircraft") or 0,
                "ships": n.get("ships") or 0,
                "missiles": n.get("missiles") or 0,
                "nukes": n.get("nukes") or 0,
                "spies": n.get("spies") or 0,
                "score": n.get("score") or 0,
            }

        mine = mil(my_n)
        theirs = mil(enemy_n)

        def ratio(a, b):
            if b == 0:
                return "∞" if a > 0 else "—"
            return f"{a / b:.2f}x"

        lines = [
            f"**You:** {my_n['nation_name']} ({mine['score']:,.2f})",
            f"**Enemy:** {enemy_n['nation_name']} ({theirs['score']:,.2f})",
            "",
            f"`Soldiers  {mine['soldiers']:>8,}  vs  {theirs['soldiers']:<8,}  ({ratio(mine['soldiers'], theirs['soldiers'])})`",
            f"`Tanks     {mine['tanks']:>8,}  vs  {theirs['tanks']:<8,}  ({ratio(mine['tanks'], theirs['tanks'])})`",
            f"`Aircraft  {mine['aircraft']:>8,}  vs  {theirs['aircraft']:<8,}  ({ratio(mine['aircraft'], theirs['aircraft'])})`",
            f"`Ships     {mine['ships']:>8,}  vs  {theirs['ships']:<8,}  ({ratio(mine['ships'], theirs['ships'])})`",
            f"`Missiles  {mine['missiles']:>8,}  vs  {theirs['missiles']:<8,}`",
            f"`Nukes     {mine['nukes']:>8,}  vs  {theirs['nukes']:<8,}`",
            f"`Spies     {mine['spies']:>8,}  vs  {theirs['spies']:<8,}`",
        ]

        # Simple advice
        advice = []
        if mine["aircraft"] > theirs["aircraft"] * 1.3:
            advice.append("• Strong air advantage — consider air attacks / superiority.")
        if mine["tanks"] > theirs["tanks"] * 1.3 and mine["soldiers"] > theirs["soldiers"]:
            advice.append("• Ground advantage — ground battles look favorable.")
        if mine["ships"] > theirs["ships"] * 1.2:
            advice.append("• Naval advantage — blockade is realistic.")
        if theirs["spies"] > mine["spies"] + 10:
            advice.append("• Enemy has more spies — be careful with military builds.")
        if not advice:
            advice.append("• Numbers are close — play carefully and watch MAP/resistance.")

        lines.append("")
        lines.append("**Quick Advice**")
        lines.extend(advice)

        embed = embeds.info("War Advice", "\n".join(lines))
        embed.set_footer(text="Test Server Bot • Simple comparison only")
        await interaction.followup.send(embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(WarAdvisor(bot))
