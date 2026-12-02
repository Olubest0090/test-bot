"""
/link   — connect a Discord user to a P&W nation
/unlink
/who, /whois — show a nation profile card (same command, two names)
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

import discord
from discord import app_commands
from discord.ext import commands

from utils import database, embeds
from utils.nations import (
    MENTION_RE,
    active_wars,
    alliance_name,
    format_last_active,
    free_offensive_slots,
    max_offensive_slots,
    mil_line,
    nation_url,
    num_cities,
    position_label,
    resolve_nation,
    total_infra,
)
from utils.pw_api import PWApiError

log = logging.getLogger("test-bot.link")

# Kept for backwards compatibility with older imports.
__all__ = ["resolve_nation", "format_last_active", "build_nation_embed", "normalize_tag"]


def normalize_tag(s: str) -> str:
    return s.strip().lower().lstrip("@").split("#")[0]


def _war_lines(nation: dict, kind: str, limit: int = 4) -> str:
    wars = active_wars(nation, kind)
    if not wars:
        return "none"
    other_key = "defender" if kind == "offensive" else "attacker"
    lines = []
    for w in wars[:limit]:
        other = w.get(other_key) or {}
        name = other.get("nation_name") or f"nation {w.get('def_id' if kind == 'offensive' else 'att_id')}"
        ally = (other.get("alliance") or {}).get("name")
        lines.append(f"vs {name}" + (f" ({ally})" if ally else "") + f" · {w.get('turns_left')}t left")
    if len(wars) > limit:
        lines.append(f"…and {len(wars) - limit} more")
    return "\n".join(lines)


def build_nation_embed(nation: dict, discord_user: discord.abc.User | None = None) -> discord.Embed:
    nid = nation.get("id")
    cities = num_cities(nation)
    infra = total_infra(nation)
    avg_infra = infra / cities if cities else 0
    score = float(nation.get("score") or 0)
    color = str(nation.get("color") or "none").title()

    status = []
    if (nation.get("vacation_mode_turns") or 0) > 0:
        status.append(f"🌴 Vacation ({nation['vacation_mode_turns']} turns)")
    if (nation.get("beige_turns") or 0) > 0:
        status.append(f"🔶 Beige ({nation['beige_turns']} turns)")
    status_text = " · ".join(status) if status else "✅ Active"

    off = len(active_wars(nation, "offensive"))
    deff = len(active_wars(nation, "defensive"))
    max_off = max_offensive_slots(nation)

    embed = discord.Embed(
        title=nation.get("nation_name", "Unknown"),
        url=nation_url(nid),
        color=0x2E7D32,
        timestamp=datetime.now(timezone.utc),
    )
    embed.set_footer(text=f"Test Server Bot • Nation ID {nid} • live TEST API data")

    if discord_user:
        embed.set_author(name=str(discord_user.display_name), icon_url=discord_user.display_avatar.url)
        embed.description = f"**Discord:** {discord_user.mention}"

    def policy(v):
        return str(v).replace("_", " ").title() if v else "—"

    embed.add_field(
        name="Overview",
        value=(
            f"**Leader:** {nation.get('leader_name') or 'Unknown'}\n"
            f"**Alliance:** {alliance_name(nation)} ({position_label(nation)})\n"
            f"**Color:** {color}\n"
            f"**Cities:** {cities}  |  **Infra:** {infra:,.2f} (avg {avg_infra:,.0f})\n"
            f"**Score:** {score:,.2f}  |  **Projects:** {nation.get('projects') if nation.get('projects') is not None else '—'}\n"
            f"**Policies:** {policy(nation.get('domestic_policy'))} / {policy(nation.get('war_policy'))}"
        ),
        inline=False,
    )
    embed.add_field(
        name="Military",
        value=(
            f"{mil_line(nation)}\n"
            f"`{int(nation.get('missiles') or 0)} 🚀 | {int(nation.get('nukes') or 0)} ☢️ | "
            f"{int(nation.get('spies') or 0):,} 🔍`"
        ),
        inline=False,
    )
    embed.add_field(
        name="Wars & Status",
        value=(
            f"**Offense:** {off}/{max_off}   **Defense:** {deff}/3\n"
            f"**Last Active:** {format_last_active(nation.get('last_active'))}\n"
            f"**Status:** {status_text}"
        ),
        inline=False,
    )
    if off or deff:
        parts = []
        if off:
            parts.append(f"**Attacking**\n{_war_lines(nation, 'offensive')}")
        if deff:
            parts.append(f"**Defending against**\n{_war_lines(nation, 'defensive')}")
        embed.add_field(name="Active Wars", value="\n\n".join(parts)[:1024], inline=False)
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
            log.exception("link: lookup failed")
            await interaction.followup.send(embed=embeds.error("Lookup Failed", str(e)[:1500]))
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

    # ------------------------------------------------------------------
    # /who and /whois
    # ------------------------------------------------------------------

    async def _profile(self, interaction: discord.Interaction, target: str | None, member: discord.Member | None):
        api_key = await self._require_api(interaction)
        if not api_key:
            return

        await interaction.response.defer()
        try:
            nation_data = None
            discord_user = None

            if member is not None:
                nation_id = await database.get_nation_id_for_user(member.id)
                if not nation_id:
                    await interaction.followup.send(
                        embed=embeds.error("Not Linked", f"{member.mention} is not linked to a nation. They can use `/link`.")
                    )
                    return
                nation_data = await self.bot.pw_client.get_nation(api_key, nation_id)
                discord_user = member
            elif target is None or not target.strip():
                nation_id = await database.get_nation_id_for_user(interaction.user.id)
                if not nation_id:
                    await interaction.followup.send(
                        embed=embeds.error(
                            "Not Linked",
                            "You are not linked. Use `/link`, or look someone up with "
                            "`/who target:<nation ID, URL or name>`.",
                        )
                    )
                    return
                nation_data = await self.bot.pw_client.get_nation(api_key, nation_id)
                discord_user = interaction.user
            else:
                m = MENTION_RE.match(target.strip())
                if m:  # a typed @mention
                    uid = int(m.group(1))
                    nation_id = await database.get_nation_id_for_user(uid)
                    if nation_id:
                        nation_data = await self.bot.pw_client.get_nation(api_key, nation_id)
                        discord_user = interaction.guild.get_member(uid) if interaction.guild else None
                else:
                    nation_data = await resolve_nation(self.bot.pw_client, api_key, target)
                    if nation_data:
                        linked = await database.get_discord_id_for_nation(int(nation_data["id"]))
                        if linked and interaction.guild:
                            discord_user = interaction.guild.get_member(linked)

            if not nation_data:
                await interaction.followup.send(
                    embed=embeds.error("Not Found", f"Could not find a nation for `{target or member}`.")
                )
                return

            await interaction.followup.send(embed=build_nation_embed(nation_data, discord_user))

        except PWApiError as e:
            log.warning("whois: API error: %s", str(e)[:500])
            await interaction.followup.send(
                embed=embeds.error("TEST API Error", f"```{str(e)[:1500]}```")
            )
        except Exception as e:
            log.exception("whois failed")
            await interaction.followup.send(
                embed=embeds.error("Lookup Failed", f"Unexpected error: `{type(e).__name__}: {str(e)[:300]}`")
            )

    @app_commands.command(name="whois", description="Show a nation profile card")
    @app_commands.describe(
        target="Nation ID, URL or name (leave empty for yourself)",
        member="Or pick a linked Discord member",
    )
    async def whois(self, interaction: discord.Interaction, target: str | None = None,
                    member: discord.Member | None = None):
        await self._profile(interaction, target, member)

    @app_commands.command(name="who", description="Show a nation profile card (same as /whois)")
    @app_commands.describe(
        target="Nation ID, URL or name (leave empty for yourself)",
        member="Or pick a linked Discord member",
    )
    async def who(self, interaction: discord.Interaction, target: str | None = None,
                  member: discord.Member | None = None):
        await self._profile(interaction, target, member)


async def setup(bot: commands.Bot):
    await bot.add_cog(Link(bot))
