"""
/stats_war warscost       coalition1 coalition2 timestart [timeend] [flags]
/stats_war warcostranking [timestart] [coalition1] [coalition2] [onlyrankcoalition1] [type] [stat] [flags]

Modelled on Locutus' `stats_war warsCost` and `stats_war warCostRanking`:
  * warscost sums what each of two coalitions lost in the wars between them (units, infrastructure,
    fuel and munitions used, loot) and prints one report per side, converted to money.
  * warcostranking ranks nations (or alliances) by damage dealt / losses / profit..., for total war
    value, one unit, one attack type or one resource.

Coalitions: `*` for everyone, alliance or nation links and IDs, or names, separated by commas (a bare number
is an alliance id; write n:123 for a nation). Times: `7d`, `36h`, `1w` or a date like 2026-12-01 (UTC).
The maths lives in utils/war_costs.py; loading from the API in utils/pw_wars.py.
"""

from __future__ import annotations

import io
import logging
from datetime import datetime, timezone

import discord
from discord import app_commands
from discord.ext import commands

from utils import database, embeds, pw_wars, war_costs
from utils.coalitions import Coalition, parse_coalition, resolve_names, war_filters
from utils.nations import resolve_nation
from utils.pw_api import PWApiError
from utils.timeparse import parse_time_input

log = logging.getLogger("test-bot.statswar")

MAX_WARS = 800
PRICE_NOTE = "Resources are converted at fixed prices and buildings are not priced, so treat values as estimates."


class TooManyWars(Exception):
    def __init__(self, count: int):
        super().__init__(count)
        self.count = count


def _short(text: str | None, fallback: str) -> str:
    text = (text or "").strip()
    return (text[:40] + "…") if len(text) > 40 else (text or fallback)


class StatsWar(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    stats_group = app_commands.Group(name="stats_war", description="War cost statistics")

    # ------------------------------------------------------------------ shared steps

    async def _gate(self, interaction: discord.Interaction) -> str | None:
        """The API key, or None after telling the user why not."""
        if interaction.guild is None:
            await interaction.response.send_message(
                embed=embeds.error("Server only", "Use this in a server."), ephemeral=True)
            return None
        if not await database.user_has_gov_role(interaction.guild_id, interaction.user):
            await interaction.response.send_message(
                embed=embeds.error("Permission Denied", "Only Admins and government roles can use `/stats_war`."),
                ephemeral=True)
            return None
        api_key = await database.get_api_key(interaction.guild_id)
        if not api_key:
            await interaction.response.send_message(
                embed=embeds.error("Not Configured", "Run `/setup apikey` first."), ephemeral=True)
            return None
        return api_key

    async def _coalition(self, api_key: str, text: str | None) -> Coalition:
        async def find_alliance(name: str):
            try:
                found = await self.bot.pw_client.get_alliance_by_name(api_key, name)
            except PWApiError:
                return None
            return int(found["id"]) if found else None

        async def find_nation(name: str):
            try:
                found = await resolve_nation(self.bot.pw_client, api_key, name)
            except PWApiError:
                return None
            return int(found["id"]) if found else None

        return await resolve_names(parse_coalition(text), find_alliance, find_nation)

    async def _window(self, timestart: str, timeend: str | None) -> tuple[datetime, datetime]:
        now = datetime.now(timezone.utc)
        start = parse_time_input(timestart, now)
        end = parse_time_input(timeend, now) if timeend else now
        if start >= end:
            raise ValueError("`timestart` must be before `timeend`.")
        if (now - start).days > pw_wars.MAX_DAYS:
            raise ValueError(f"`timestart` is too far back. The most that can be loaded is {pw_wars.MAX_DAYS} days.")
        return start, end

    async def _collect(self, api_key: str, c1: Coalition, c2: Coalition, start: datetime, *,
                       only_off_wars: bool, only_def_wars: bool):
        """(selected [(war, primary)], attacks_by_war, notes). Cached for two minutes."""
        client = self.bot.pw_client
        days = pw_wars.days_for_window(start)
        alliances, nations = war_filters(c1, c2)
        key = f"statswar:{days}:{sorted(alliances)}:{sorted(nations)}"

        async def load_wars():
            return await pw_wars.fetch_wars(client, api_key, alliance_ids=alliances, nation_ids=nations,
                                            days_ago=days)

        wars, notes = await client._cached(key, 120, load_wars)
        selected = war_costs.select_wars(wars, c1, c2, only_off_wars=only_off_wars, only_def_wars=only_def_wars)
        if len(selected) > MAX_WARS:
            raise TooManyWars(len(selected))
        ids = sorted(w["id"] for w, _ in selected)

        async def load_attacks():
            return await pw_wars.fetch_attacks(client, api_key, ids)

        attacks, attack_notes = await client._cached(f"{key}:attacks:{hash(tuple(ids))}", 120, load_attacks)
        return selected, attacks, list(notes) + list(attack_notes)

    async def _fail(self, interaction: discord.Interaction, exc: Exception) -> None:
        if isinstance(exc, ValueError):
            embed = embeds.error("Check your input", str(exc))
        elif isinstance(exc, TooManyWars):
            embed = embeds.error("Too many wars", f"That matches {exc.count:,} wars (the limit is {MAX_WARS}). "
                                                  "Use a shorter time range or narrower coalitions.")
        elif isinstance(exc, PWApiError):
            embed = embeds.error("API Error", f"```{str(exc)[:1500]}```")
        else:
            log.exception("stats_war failed")
            embed = embeds.error("Something went wrong", f"```{str(exc)[:500]}```")
        await interaction.followup.send(embed=embed)

    @staticmethod
    def _no_wars(start: datetime, end: datetime, notes: list[str]) -> discord.Embed:
        text = ("No wars with attacks in this period matched those coalitions.\n"
                "Check the coalition names and the time range.")
        if notes:
            text += "\n" + "\n".join(f"• {n}" for n in notes)
        return embeds.info("No wars found", text)

    @staticmethod
    def _window_line(start: datetime, end: datetime) -> str:
        return f"Window: <t:{int(start.timestamp())}:f> → <t:{int(end.timestamp())}:f>"

    # ------------------------------------------------------------------ /stats_war warscost

    @stats_group.command(name="warscost", description="War costs of two coalitions in the wars between them")
    @app_commands.describe(
        coalition1="First coalition: * , alliance/nation links, IDs or names (comma separated)",
        coalition2="Second coalition: * , alliance/nation links, IDs or names (comma separated)",
        timestart="Start: 7d, 36h, 1w or a date like 2026-12-01 (UTC)",
        timeend="End (default: now)",
        ignore_units="Leave out unit losses",
        ignore_infra="Leave out infrastructure damage",
        ignore_consumption="Leave out fuel and munitions used",
        ignore_loot="Leave out loot",
        only_offensive_wars="Only wars coalition 1 declared",
        only_defensive_wars="Only wars coalition 2 declared",
        only_offensive_attacks="Only attacks made by coalition 1",
        only_defensive_attacks="Only attacks made by coalition 2",
        list_war_ids="Attach the list of wars counted",
    )
    async def warscost(
        self,
        interaction: discord.Interaction,
        coalition1: str,
        coalition2: str,
        timestart: str,
        timeend: str | None = None,
        ignore_units: bool = False,
        ignore_infra: bool = False,
        ignore_consumption: bool = False,
        ignore_loot: bool = False,
        only_offensive_wars: bool = False,
        only_defensive_wars: bool = False,
        only_offensive_attacks: bool = False,
        only_defensive_attacks: bool = False,
        list_war_ids: bool = False,
    ):
        api_key = await self._gate(interaction)
        if api_key is None:
            return
        await interaction.response.defer(thinking=True)
        try:
            if only_offensive_wars and only_defensive_wars:
                raise ValueError("`only_offensive_wars` and `only_defensive_wars` cannot both be on.")
            if only_offensive_attacks and only_defensive_attacks:
                raise ValueError("`only_offensive_attacks` and `only_defensive_attacks` cannot both be on.")
            start, end = await self._window(timestart, timeend)
            c1, c2 = await self._coalition(api_key, coalition1), await self._coalition(api_key, coalition2)
            if c1.is_empty or c2.is_empty:
                raise ValueError("Give both coalitions (use `*` for everyone).")
            selected, attacks, notes = await self._collect(
                api_key, c1, c2, start, only_off_wars=only_offensive_wars, only_def_wars=only_defensive_wars)
            cost = war_costs.coalition_cost(
                [w for w, _ in selected], attacks, c1, c2, start, end,
                war_costs.Exclusions(ignore_units, ignore_infra, ignore_consumption, ignore_loot),
                only_off_wars=only_offensive_wars, only_def_wars=only_defensive_wars,
                only_off_attacks=only_offensive_attacks, only_def_attacks=only_defensive_attacks)
        except Exception as exc:
            await self._fail(interaction, exc)
            return

        if not cost.attacks:
            await interaction.followup.send(embed=self._no_wars(start, end, notes))
            return

        label1, label2 = _short(coalition1, "Coalition 1"), _short(coalition2, "Coalition 2")
        head = "\n".join([
            self._window_line(start, end),
            f"{len(cost.war_ids):,} war(s) · {cost.attacks:,} attack(s)",
            f"Wars finished by a victory attack: {label1} **{len(cost.side1.victories)}** · "
            f"{label2} **{len(cost.side2.victories)}**",
        ])
        first = embeds.info("War costs", f"{head}\n\n{war_costs.format_side(label1, cost.side1)}"[:4000])
        second = embeds.info("War costs", war_costs.format_side(label2, cost.side2)[:4000])
        footer = PRICE_NOTE + ("  Note: " + "; ".join(notes) if notes else "")
        second.set_footer(text=footer[:2000])

        files = []
        if list_war_ids:
            by_id = {w["id"]: w for w, _ in selected}
            lines = [f"{wid}: {by_id[wid]['att_name']} ({by_id[wid]['att_aa_name'] or 'no alliance'}) vs "
                     f"{by_id[wid]['def_name']} ({by_id[wid]['def_aa_name'] or 'no alliance'})"
                     for wid in sorted(cost.war_ids)]
            files.append(discord.File(io.BytesIO("\n".join(lines).encode()), filename="war_ids.txt"))
        await interaction.followup.send(embeds=[first, second], files=files)

    # ------------------------------------------------------------------ /stats_war warcostranking

    @stats_group.command(name="warcostranking", description="Rank nations or alliances by war damage, losses or profit")
    @app_commands.describe(
        timestart="Start: 7d, 36h, 1w or a date like 2026-12-01 (UTC). Default 7d",
        coalition1="Who to rank: * , alliance/nation links, IDs or names. Default everyone",
        coalition2="Who they fought (default: everyone)",
        onlyrankcoalition1="Only rank coalition 1, not the enemy side",
        type="What counts: damage dealt (default), losses, profit, net...",
        stat="What to rank: war_value (default), a unit, an attack type or a resource",
        timeend="End (default: now)",
        group_by_alliance="Rank alliances instead of nations",
        num_results="How many to show (default 15)",
        ignore_units="Leave out unit losses",
        ignore_infra="Leave out infrastructure damage",
        ignore_consumption="Leave out fuel and munitions used",
        ignore_loot="Leave out loot",
        only_offensive_wars="Only wars coalition 1 declared",
        only_defensive_wars="Only wars coalition 2 declared",
    )
    @app_commands.choices(
        type=[app_commands.Choice(name=mode.lower(), value=mode) for mode in war_costs.MODES]
    )
    async def warcostranking(
        self,
        interaction: discord.Interaction,
        timestart: str = "7d",
        coalition1: str = "*",
        coalition2: str = "",
        onlyrankcoalition1: bool = False,
        type: app_commands.Choice[str] | None = None,
        stat: str | None = None,
        timeend: str | None = None,
        group_by_alliance: bool = False,
        num_results: app_commands.Range[int, 1, 25] = 15,
        ignore_units: bool = False,
        ignore_infra: bool = False,
        ignore_consumption: bool = False,
        ignore_loot: bool = False,
        only_offensive_wars: bool = False,
        only_defensive_wars: bool = False,
    ):
        api_key = await self._gate(interaction)
        if api_key is None:
            return
        await interaction.response.defer(thinking=True)
        try:
            if only_offensive_wars and only_defensive_wars:
                raise ValueError("`only_offensive_wars` and `only_defensive_wars` cannot both be on.")
            mode_name = war_costs.parse_mode(type.value if type else None)
            stat_name = war_costs.parse_stat(stat)
            start, end = await self._window(timestart, timeend)
            c1, c2 = await self._coalition(api_key, coalition1), await self._coalition(api_key, coalition2)
            if c1.is_empty:
                c1 = Coalition(everyone=True)
            selected, attacks, notes = await self._collect(
                api_key, c1, c2, start, only_off_wars=only_offensive_wars, only_def_wars=only_defensive_wars)
            rows = war_costs.rank_costs(
                [w for w, _ in selected], attacks, c1, c2, start, end, mode_name=mode_name, stat=stat_name,
                excl=war_costs.Exclusions(ignore_units, ignore_infra, ignore_consumption, ignore_loot),
                only_rank_c1=onlyrankcoalition1, group_by_alliance=group_by_alliance,
                only_off_wars=only_offensive_wars, only_def_wars=only_defensive_wars)
        except Exception as exc:
            await self._fail(interaction, exc)
            return

        if not rows:
            await interaction.followup.send(embed=self._no_wars(start, end, notes))
            return

        explain = war_costs.MODE_HELP.get(mode_name, mode_name.lower().replace("_", " "))
        header = "\n".join([
            self._window_line(start, end),
            f"{len(selected):,} war(s) · ranking {'alliances' if group_by_alliance else 'nations'} by "
            f"**{stat_name.lower()}** · {mode_name.lower()}: {explain}",
        ])
        table = war_costs.format_ranking(rows, stat_name, num_results)
        embed = embeds.info(f"War cost ranking — {stat_name.lower()}", f"{header}\n```\n{table}\n```"[:4000])
        footer = PRICE_NOTE + ("  Note: " + "; ".join(notes) if notes else "")
        embed.set_footer(text=footer[:2000])
        await interaction.followup.send(embed=embed)

    @warcostranking.autocomplete("stat")
    async def _stat_autocomplete(self, interaction: discord.Interaction, current: str):
        needle = (current or "").lower().replace(" ", "_")
        return [app_commands.Choice(name=s.lower(), value=s.lower())
                for s in war_costs.STATS if needle in s.lower()][:25]


async def setup(bot: commands.Bot):
    await bot.add_cog(StatsWar(bot))
