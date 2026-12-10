"""/sponsor: shows the GLADIX Technologies sponsor information."""

from __future__ import annotations

import discord
from discord import app_commands
from discord.ext import commands

from utils.gladix_branding import gladix_embed


class Sponsor(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="sponsor", description="About the technology sponsor of this bot")
    async def sponsor(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_message(
            embed=gladix_embed(project_name="Test Server Bot")
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(Sponsor(bot))
