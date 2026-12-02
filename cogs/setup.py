"""
/setup — link alliance + API key to a Discord server, configure roles.
This makes the bot multi-tenant: every server manages its own alliance.
"""

from __future__ import annotations

import discord
from discord import app_commands
from discord.ext import commands

from utils import database, embeds


class Setup(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    setup_group = app_commands.Group(
        name="setup",
        description="Configure this server for the Test Bot",
        default_permissions=discord.Permissions(administrator=True),
    )

    # ------------------------------------------------------------------
    # Alliance
    # ------------------------------------------------------------------

    @setup_group.command(name="alliance", description="Link a P&W alliance to this Discord server")
    @app_commands.describe(
        alliance="Alliance ID or exact name on the TEST server",
    )
    async def set_alliance(self, interaction: discord.Interaction, alliance: str):
        await interaction.response.defer(ephemeral=True)

        api_key = await database.get_api_key(interaction.guild_id)
        if not api_key:
            await interaction.followup.send(
                embed=embeds.error(
                    "API Key Required",
                    "You must set an API key first with `/setup apikey` before linking an alliance.",
                )
            )
            return

        try:
            if alliance.strip().isdigit():
                data = await self.bot.pw_client.get_alliance(api_key, int(alliance))
            else:
                data = await self.bot.pw_client.get_alliance_by_name(api_key, alliance.strip())
        except Exception as e:
            await interaction.followup.send(
                embed=embeds.error("API Error", f"Could not contact the test API:\n```{e}```")
            )
            return

        if not data:
            await interaction.followup.send(
                embed=embeds.error("Alliance Not Found", f"No alliance matching `{alliance}` on the test server.")
            )
            return

        await database.set_guild_alliance(
            interaction.guild_id,
            int(data["id"]),
            data.get("name"),
        )

        await interaction.followup.send(
            embed=embeds.success(
                "Alliance Linked",
                f"**{data['name']}** (ID `{data['id']}`) is now linked to this server.\n"
                f"Score: {data.get('score', 0):,.2f}",
            )
        )

    # ------------------------------------------------------------------
    # API Key
    # ------------------------------------------------------------------

    @setup_group.command(name="apikey", description="Set the Politics & War API key for this server")
    @app_commands.describe(
        key="Your API key from https://test.politicsandwar.com/account/",
    )
    async def set_apikey(self, interaction: discord.Interaction, key: str):
        await interaction.response.defer(ephemeral=True)

        key = key.strip()
        if not key:
            await interaction.followup.send(
                embed=embeds.error("Invalid Key", "Please provide your TEST server API key.")
            )
            return

        # Validate by making a minimal authenticated request. Do not impose
        # an arbitrary key-length rule: the TEST server may issue short keys.
        try:
            await self.bot.pw_client._query(
                key,
                "query { nations(first: 1) { data { id } } }",
            )
        except Exception as e:
            message = str(e)
            lowered = message.lower()
            auth_markers = (
                "api key",
                "invalid key",
                "unauthorized",
                "unauthorised",
                "authentication",
                "not authorized",
                "not authorised",
                "forbidden",
            )

            if any(marker in lowered for marker in auth_markers):
                await interaction.followup.send(
                    embed=embeds.error(
                        "Invalid API Key",
                        "The TEST server rejected this API key. Check that it was copied completely "
                        "from your TEST server account.",
                    )
                )
            else:
                await interaction.followup.send(
                    embed=embeds.error(
                        "API Validation Failed",
                        "I could not verify the key because the TEST API returned an error. "
                        "No key was saved. Please try again shortly.\n"
                        f"```{message[:700]}```",
                    )
                )
            return

        await database.set_guild_api_key(interaction.guild_id, key)
        await interaction.followup.send(
            embed=embeds.success(
                "API Key Saved",
                "The TEST API accepted the key and it has been stored for this server. "
                "You can now run `/setup alliance`.",
            )
        )

    # ------------------------------------------------------------------
    # Roles
    # ------------------------------------------------------------------

    ROLE_TYPES = [
        app_commands.Choice(name="Military Affairs (MA)", value="MA"),
        app_commands.Choice(name="Economic Affairs (EA)", value="EA"),
        app_commands.Choice(name="Foreign Affairs (FA)", value="FA"),
        app_commands.Choice(name="Internal Affairs (IA)", value="IA"),
        app_commands.Choice(name="General Government", value="GOV"),
    ]

    @setup_group.command(name="role", description="Register a government role for permission checks")
    @app_commands.choices(role_type=ROLE_TYPES)
    @app_commands.describe(
        role_type="Which government position this Discord role represents",
        role="The Discord role to register",
    )
    async def set_role(
        self,
        interaction: discord.Interaction,
        role_type: app_commands.Choice[str],
        role: discord.Role,
    ):
        await database.set_guild_role(interaction.guild_id, role_type.value, role.id)
        await interaction.response.send_message(
            embed=embeds.success(
                "Role Registered",
                f"**{role_type.name}** → {role.mention}",
            ),
            ephemeral=True,
        )

    # ------------------------------------------------------------------
    # Status
    # ------------------------------------------------------------------

    @setup_group.command(name="status", description="Show current configuration for this server")
    async def status(self, interaction: discord.Interaction):
        cfg = await database.get_guild_config(interaction.guild_id) or {}
        alerts = await database.get_alerts_config(interaction.guild_id) or {}

        def ch(cid):
            return f"<#{cid}>" if cid else "*not set*"

        api_set = "Yes" if cfg.get("api_key") else "**No** — run `/setup apikey`"
        alliance = (
            f"**{cfg.get('alliance_name') or 'Unknown'}** (`{cfg.get('alliance_id')}`)"
            if cfg.get("alliance_id")
            else "*not set* — run `/setup alliance`"
        )

        roles = []
        for rtype in ("MA", "EA", "FA", "IA", "GOV"):
            rid = await database.get_guild_role(interaction.guild_id, rtype)
            roles.append(f"**{rtype}:** {f'<@&{rid}>' if rid else '*not set*'}")

        rooms_on = await database.is_warroom_enabled(interaction.guild_id)

        text = (
            f"**API Key:** {api_set}\n"
            f"**Alliance:** {alliance}\n\n"
            f"**Roles**\n" + "\n".join(roles) + "\n\n"
            f"**Alert Channels**\n"
            f"Defense: {ch(alerts.get('defense_channel_id'))}\n"
            f"Offense: {ch(alerts.get('offensive_channel_id'))}\n"
            f"Espionage: {ch(alerts.get('espionage_channel_id'))}\n"
            f"MA Notify: {ch(alerts.get('ma_notify_channel_id'))}\n\n"
            f"**Auto war rooms:** {'ON' if rooms_on else 'OFF'}"
        )

        await interaction.response.send_message(
            embed=embeds.info("Server Configuration", text),
            ephemeral=True,
        )

    # ------------------------------------------------------------------
    # Permission check
    # ------------------------------------------------------------------

    @setup_group.command(name="check", description="Check that the bot has the Discord permissions it needs")
    async def check(self, interaction: discord.Interaction):
        guild = interaction.guild
        me = guild.me
        gp = me.guild_permissions
        ok, bad = [], []

        def rec(flag, label, hint=""):
            (ok if flag else bad).append(label if flag else f"{label}{' — ' + hint if hint else ''}")

        rec(gp.manage_channels, "Manage Channels", "needed to create private war rooms")
        rec(gp.manage_roles, "Manage Roles", "recommended so war-room overwrites can be applied reliably")
        rec(gp.manage_messages, "Manage Messages", "needed to pin the war info message")

        alerts = await database.get_alerts_config(guild.id) or {}
        for key, label in (("defense_channel_id", "Defense alerts"), ("offensive_channel_id", "Offense alerts")):
            cid = alerts.get(key)
            if not cid:
                bad.append(f"{label}: channel not set (`/alerts channel`)")
                continue
            ch = guild.get_channel(cid)
            if ch is None:
                bad.append(f"{label}: channel <#{cid}> not found")
                continue
            p = ch.permissions_for(me)
            missing = [n for n, v in (("View Channel", p.view_channel), ("Send Messages", p.send_messages),
                                      ("Embed Links", p.embed_links)) if not v]
            if missing:
                bad.append(f"{label} <#{cid}>: missing {', '.join(missing)}")
            else:
                ok.append(f"{label} <#{cid}>: can post")

        ma_id = await database.get_guild_role(guild.id, "MA")
        if not ma_id:
            bad.append("MA role not registered (`/setup role`) — defensive alerts will not ping MA")
        else:
            role = guild.get_role(ma_id)
            if role is None:
                bad.append("MA role was deleted — register it again")
            elif role.mentionable or gp.mention_everyone:
                ok.append(f"MA role {role.mention} can be pinged")
            else:
                bad.append(f"MA role {role.mention} is not mentionable and I lack **Mention Everyone** — pings will not notify")

        for rtype in ("GOV", "EA", "FA", "IA"):
            if not await database.get_guild_role(guild.id, rtype):
                bad.append(f"{rtype} role not registered — it will not get war-room access")

        text = ""
        if ok:
            text += "✅ " + "\n✅ ".join(ok) + "\n"
        if bad:
            text += "\n⚠️ " + "\n⚠️ ".join(bad)
        text += "\n\nDM delivery (for `/counter`) depends on each member's privacy settings and cannot be pre-checked."
        make = embeds.warning if bad else embeds.success
        await interaction.response.send_message(embed=make("Permission Check", text[:4000]), ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(Setup(bot))
