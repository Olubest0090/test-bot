"""
/warroom — basic war room management (create / close / list).
Full auto-creation from alerts can be expanded later.
"""

from __future__ import annotations

import discord
from discord import app_commands
from discord.ext import commands

from utils import database, embeds


class Warroom(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    warroom_group = app_commands.Group(
        name="warroom",
        description="Manage war rooms",
        default_permissions=discord.Permissions(manage_channels=True),
    )

    @warroom_group.command(name="create", description="Manually create a war room for an enemy nation")
    @app_commands.describe(
        enemy="Enemy nation ID or name",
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

        try:
            if enemy.strip().isdigit():
                nation = await self.bot.pw_client.get_nation(api_key, int(enemy))
            else:
                nation = await self.bot.pw_client.get_nation_by_name(api_key, enemy.strip())
        except Exception as e:
            await interaction.followup.send(embed=embeds.error("API Error", str(e)))
            return

        if not nation:
            await interaction.followup.send(embed=embeds.error("Not Found", f"No nation matching `{enemy}`."))
            return

        name = f"war-{nation['nation_name'][:20].lower().replace(' ', '-')}"
        overwrites = {
            interaction.guild.default_role: discord.PermissionOverwrite(view_channel=False),
            interaction.guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, manage_channels=True),
        }

        # Give MA role access if configured
        ma_role_id = await database.get_guild_role(interaction.guild_id, "MA")
        if ma_role_id:
            role = interaction.guild.get_role(ma_role_id)
            if role:
                overwrites[role] = discord.PermissionOverwrite(view_channel=True, send_messages=True)

        try:
            channel = await interaction.guild.create_text_channel(
                name=name,
                category=category,
                overwrites=overwrites,
                topic=f"War room vs {nation['nation_name']} (ID {nation['id']}) | Test Server",
            )
        except Exception as e:
            await interaction.followup.send(embed=embeds.error("Create Failed", str(e)))
            return

        # Pin a header
        header = embeds.info(
            f"War Room — {nation['nation_name']}",
            f"**Enemy:** [{nation['nation_name']}](https://test.politicsandwar.com/nation/id={nation['id']})\n"
            f"**Leader:** {nation.get('leader_name')}\n"
            f"**Score:** {nation.get('score', 0):,.2f}\n"
            f"**Alliance:** {(nation.get('alliance') or {}).get('name', 'None')}",
        )
        msg = await channel.send(embed=header)
        try:
            await msg.pin()
        except Exception:
            pass

        await interaction.followup.send(
            embed=embeds.success("War Room Created", f"{channel.mention} for **{nation['nation_name']}**")
        )

    @warroom_group.command(name="close", description="Delete a war room channel")
    async def close(self, interaction: discord.Interaction, channel: discord.TextChannel | None = None):
        target = channel or interaction.channel
        if not target.name.startswith("war-"):
            await interaction.response.send_message(
                embed=embeds.error("Not a War Room", "This does not look like a war room channel."),
                ephemeral=True,
            )
            return

        await interaction.response.send_message(
            embed=embeds.warning("Closing", f"Deleting {target.mention} in 3 seconds…")
        )
        await target.delete(reason=f"War room closed by {interaction.user}")


async def setup(bot: commands.Bot):
    await bot.add_cog(Warroom(bot))
