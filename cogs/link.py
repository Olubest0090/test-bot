"""
/link  — connect a Discord user to a P&W nation
/whois — show nation card
/unlink
"""

from __future__ import annotations

import re
from datetime import datetime, timezone

import discord
from discord import app_commands
from discord.ext import commands

from utils import database, embeds

NATION_URL_PATTERN = re.compile(r"nation[/=]id=(\d+)|nation/(\d+)", re.I)


def normalize_tag(s: str) -> str:
    return s.strip().lower().lstrip("@").split("#")[0]


async def resolve_nation(pw_client, api_key: str, nation_input: str) -> dict | None:
    text = nation_input.strip()
    if text.isdigit():
        return await pw_client.get_nation(api_key, int(text))

    m = NATION_URL_PATTERN.search(text)
    if m:
        nid = int(m.group(1) or m.group(2))
        return await pw_client.get_nation(api_key, nid)

    return await pw_client.get_nation_by_name(api_key, text)


def format_last_active(iso: str | None) -> str:
    if not iso:
        return "unknown"
    try:
        last = datetime.fromisoformat(iso.replace("Z", "+00:00"))
        delta = datetime.now(timezone.utc) - last
        days, rem = divmod(int(delta.total_seconds()), 86400)
        hours, rem = divmod(rem, 3600)
        minutes = rem // 60
        if days:
            return f"{days}d {hours}h ago"
        if hours:
            return f"{hours}h {minutes}m ago"
        return f"{minutes}m ago"
    except Exception:
        return "unknown"


def build_nation_embed(nation: dict, discord_user: discord.User | None = None) -> discord.Embed:
    nid = nation["id"]
    name = nation.get("nation_name", "Unknown")
    leader = nation.get("leader_name", "Unknown")
    score = nation.get("score") or 0
    color = (nation.get("color") or "None").title()
    alliance = nation.get("alliance") or {}
    alliance_name = alliance.get("name", "None")
    position = (nation.get("alliance_position") or "None").title()
    cities = nation.get("cities") or []
    num_cities = len(cities)
    total_infra = sum(c.get("infrastructure", 0) or 0 for c in cities)

    status_parts = []
    if (nation.get("vacation_mode_turns") or 0) > 0:
        status_parts.append(f"🌴 Vacation ({nation['vacation_mode_turns']} turns)")
    if (nation.get("beige_turns") or 0) > 0:
        status_parts.append(f"🔶 Beige ({nation['beige_turns']} turns)")
    status = " · ".join(status_parts) if status_parts else "✅ Active"

    off = len([w for w in (nation.get("offensive_wars") or []) if (w.get("turns_left") or 0) > 0])
    deff = len([w for w in (nation.get("defensive_wars") or []) if (w.get("turns_left") or 0) > 0])
    max_off = 7 if nation.get("advanced_pirate_economy") else (6 if nation.get("pirate_economy") else 5)

    embed = discord.Embed(
        title=name,
        url=f"https://test.politicsandwar.com/nation/id={nid}",
        color=0x2E7D32,
        timestamp=datetime.now(timezone.utc),
    )
    embed.set_footer(text="Test Server Bot")

    if discord_user:
        embed.set_author(name=str(discord_user.display_name), icon_url=discord_user.display_avatar.url)
        embed.description = f"**Discord:** {discord_user.mention}"

    embed.add_field(
        name="Overview",
        value=(
            f"**Leader:** {leader}\n"
            f"**Alliance:** {alliance_name} ({position})\n"
            f"**Color:** {color}\n"
            f"**Cities:** {num_cities}  |  **Infra:** {total_infra:,.2f}\n"
            f"**Score:** {score:,.2f}  |  **Projects:** {nation.get('projects') or 0}\n"
            f"**Policies:** {(nation.get('domestic_policy') or 'None').replace('_',' ').title()} / "
            f"{(nation.get('war_policy') or 'None').replace('_',' ').title()}"
        ),
        inline=False,
    )

    embed.add_field(
        name="Military",
        value=(
            f"`{nation.get('soldiers', 0):,} 💂 | {nation.get('tanks', 0):,} ⚙️ | "
            f"{nation.get('aircraft', 0):,} ✈️ | {nation.get('ships', 0):,} 🚢`\n"
            f"`{nation.get('missiles', 0)} 🚀 | {nation.get('nukes', 0)} ☢️ | "
            f"{nation.get('spies', 0):,} 🔍`"
        ),
        inline=False,
    )

    embed.add_field(
        name="Wars & Status",
        value=(
            f"**Offense:** {off}/{max_off}   **Defense:** {deff}/3\n"
            f"**Last Active:** {format_last_active(nation.get('last_active'))}\n"
            f"**Status:** {status}"
        ),
        inline=False,
    )

    return embed


class Link(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def _require_api(self, interaction: discord.Interaction) -> str | None:
        api_key = await database.get_api_key(interaction.guild_id)
        if not api_key:
            await interaction.response.send_message(
                embed=embeds.error(
                    "Not Configured",
                    "This server has no API key. An admin must run `/setup apikey` first.",
                ),
                ephemeral=True,
            )
            return None
        return api_key

    @app_commands.command(name="link", description="Link a Discord member to their P&W nation (test server)")
    @app_commands.describe(
        nation="Nation ID, URL, or exact nation name",
        member="Who to link (defaults to you). Linking others requires Admin or MA.",
    )
    async def link(
        self,
        interaction: discord.Interaction,
        nation: str,
        member: discord.Member | None = None,
    ):
        api_key = await self._require_api(interaction)
        if not api_key:
            return

        await interaction.response.defer()
        target = member or interaction.user

        if target.id != interaction.user.id:
            if not await database.user_has_gov_role(interaction.guild_id, interaction.user, ["MA", "GOV"]):
                await interaction.followup.send(
                    embed=embeds.error("Permission Denied", "Only Admins or MA can link other people.")
                )
                return

        try:
            nation_data = await resolve_nation(self.bot.pw_client, api_key, nation)
        except Exception as e:
            await interaction.followup.send(embed=embeds.error("Lookup Failed", str(e)))
            return

        if not nation_data:
            await interaction.followup.send(
                embed=embeds.error("Nation Not Found", f"No nation matching `{nation}` on the test server.")
            )
            return

        existing = await database.get_discord_id_for_nation(nation_data["id"])
        if existing and existing != target.id:
            await interaction.followup.send(
                embed=embeds.error(
                    "Already Linked",
                    f"**{nation_data['nation_name']}** is already linked to <@{existing}>.",
                )
            )
            return

        await database.link_nation(interaction.guild_id, target.id, nation_data["id"])
        await interaction.followup.send(
            embed=embeds.success(
                "Linked",
                f"{target.mention} ↔ **{nation_data['nation_name']}** (ID `{nation_data['id']}`)",
            )
        )

    @app_commands.command(name="unlink", description="Remove your nation link (or another member's if you are MA)")
    @app_commands.describe(member="Member to unlink (defaults to yourself)")
    async def unlink(self, interaction: discord.Interaction, member: discord.Member | None = None):
        target = member or interaction.user
        if target.id != interaction.user.id:
            if not await database.user_has_gov_role(interaction.guild_id, interaction.user, ["MA", "GOV"]):
                await interaction.response.send_message(
                    embed=embeds.error("Permission Denied", "Only Admins or MA can unlink others."),
                    ephemeral=True,
                )
                return

        await database.unlink_nation(target.id)
        await interaction.response.send_message(
            embed=embeds.success("Unlinked", f"{target.mention} is no longer linked to any nation."),
            ephemeral=True,
        )

    @app_commands.command(name="whois", description="Show a nation profile card")
    @app_commands.describe(
        target="Discord member, nation ID, URL, or nation name (leave empty for yourself)",
    )
    async def whois(self, interaction: discord.Interaction, target: str | None = None):
        api_key = await self._require_api(interaction)
        if not api_key:
            return

        await interaction.response.defer()

        nation_data = None
        discord_user = None

        if target is None:
            # Self
            nation_id = await database.get_nation_id_for_user(interaction.user.id)
            if not nation_id:
                await interaction.followup.send(
                    embed=embeds.error("Not Linked", "You are not linked. Use `/link` first.")
                )
                return
            nation_data = await self.bot.pw_client.get_nation(api_key, nation_id)
            discord_user = interaction.user
        else:
            # Try Discord mention / ID first
            mention_match = re.match(r"<@!?(\d+)>", target.strip())
            if mention_match or target.strip().isdigit():
                uid = int(mention_match.group(1) if mention_match else target)
                nation_id = await database.get_nation_id_for_user(uid)
                if nation_id:
                    nation_data = await self.bot.pw_client.get_nation(api_key, nation_id)
                    try:
                        discord_user = interaction.guild.get_member(uid) or await self.bot.fetch_user(uid)
                    except Exception:
                        pass

            if not nation_data:
                nation_data = await resolve_nation(self.bot.pw_client, api_key, target)

        if not nation_data:
            await interaction.followup.send(
                embed=embeds.error("Not Found", f"Could not find a nation for `{target}`.")
            )
            return

        embed = build_nation_embed(nation_data, discord_user)
        await interaction.followup.send(embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(Link(bot))
