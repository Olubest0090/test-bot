"""
/backfill [hours] [repost] [channel] — post a war room's attacks from the last few hours.

Use it to check the live feed: run it inside a war room and the attacks of that room's
active wars from the last `hours` (default 2) are posted, oldest first, after a short
"Backfill" line. Attacks already marked as posted are skipped unless `repost` is on.
The private summary shows how many attacks the API returned per war, so it is clear
whether a missing post is an API problem or a posting problem.

Only ACTIVE wars are covered (a finished war's attacks cannot be found from here).
Everything posted is recorded as posted, so the live feed will not repeat it.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone

import discord
from discord import app_commands
from discord.ext import commands

from utils import attack_state, attacks, database, embeds
from utils.backfill import MAX_BACKFILL_ATTACKS, plan_backfill
from utils.pw_schema import fetch_attack_sample, fetch_warattack_fields
from utils.pw_warattacks import load_attacks

log = logging.getLogger("test-bot.backfill")


class Backfill(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def _schema_probe(self, api_key: str, war_id: int) -> str:
        """Which fields the API offers on an attack, and the newest attack with all of them."""
        try:
            names = await fetch_warattack_fields(self.bot.pw_client, api_key)
        except Exception as exc:
            return f"Schema probe failed: {str(exc)[:300]}"
        lines = [f"WarAttack fields the API offers ({len(names)}):", ", ".join(names)[:1500]]
        try:
            sample = await fetch_attack_sample(self.bot.pw_client, api_key, war_id, names)
        except Exception as exc:
            lines.append(f"Could not load a sample with every field: {str(exc)[:300]}")
        else:
            if sample:
                lines += ["", "Newest attack, every field:", "```json",
                          json.dumps(sample[0], sort_keys=True, default=str)[:1600], "```"]
        return "\n".join(lines)

    @app_commands.command(name="backfill", description="Post a war room's attacks from the last few hours")
    @app_commands.describe(
        hours="How many hours back (1-24, default 2)",
        repost="Also post attacks that are already marked as posted",
        channel="War room to fill (default: this channel)",
        debug="Show the raw API data of the newest attacks (for troubleshooting)",
    )
    async def backfill(
        self,
        interaction: discord.Interaction,
        hours: app_commands.Range[int, 1, 24] = 2,
        repost: bool = False,
        channel: discord.TextChannel | None = None,
        debug: bool = False,
    ):
        if interaction.guild is None:
            await interaction.response.send_message(
                embed=embeds.error("Server only", "Use this in a server."), ephemeral=True
            )
            return
        if not await database.user_has_gov_role(interaction.guild_id, interaction.user):
            await interaction.response.send_message(
                embed=embeds.error("Permission Denied", "Only Admins and government roles can use `/backfill`."),
                ephemeral=True,
            )
            return

        target = channel or interaction.channel
        room = await database.get_war_room_by_channel(target.id)
        if not room:
            await interaction.response.send_message(
                embed=embeds.error("Not a war room", "Run this inside a war room, or pick one with `channel:`."),
                ephemeral=True,
            )
            return

        api_key = await database.get_api_key(interaction.guild_id)
        alliance_id = await database.get_alliance_id(interaction.guild_id)
        warroom = self.bot.get_cog("Warroom")
        if not api_key or not alliance_id or warroom is None:
            await interaction.response.send_message(
                embed=embeds.error("Not Configured", "Set `/setup apikey` and `/setup alliance` first."),
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        guild = interaction.guild
        enemy_id = int(room["enemy_nation_id"])

        try:
            wars = await self.bot.pw_client.get_active_wars(api_key, alliance_id, fresh=True)
        except Exception as exc:
            log.exception("backfill: could not load wars")
            await interaction.followup.send(embed=embeds.error("API Error", f"```{str(exc)[:1500]}```"), ephemeral=True)
            return

        wars_by_id: dict[int, dict] = {}
        for war in wars:
            if str(war.get("_our_position") or "").upper() == "APPLICANT":
                continue
            if attacks.is_internal_war(war, alliance_id):
                continue
            enemy, _ours = attacks.enemy_and_ours(war)
            if enemy.get("id") and int(enemy["id"]) == enemy_id:
                wars_by_id[int(war["id"])] = war

        if not wars_by_id:
            await interaction.followup.send(embed=embeds.error(
                "No active war",
                "Our alliance has no active war with this room's enemy right now. "
                "`/backfill` only covers active wars.",
            ), ephemeral=True)
            return

        # Both routes are asked on purpose, so the summary shows which one works.
        loaded = await load_attacks(self.bot.pw_client, api_key, list(wars_by_id), cross_check=True)
        loaded_by_war = loaded["attacks"]
        failed = [f"war {war_id}: could not be loaded" for war_id in loaded["failed"]]

        all_ids = [int(a["id"]) for items in loaded_by_war.values() for a in items if a.get("id") is not None]
        seen = await attack_state.seen_among(guild.id, all_ids)
        plan = plan_backfill(
            loaded_by_war, wars_by_id,
            now=datetime.now(timezone.utc), hours=hours, seen_ids=seen, repost=repost,
        )
        batch = plan["attacks"]

        posted: list[int] = []
        post_error = None
        if batch:
            enemy_now = None
            try:
                enemy_now = await self.bot.pw_client.get_nation(api_key, enemy_id)
            except Exception as exc:
                log.warning("backfill: could not load enemy %s for the military line: %s", enemy_id, str(exc)[:150])
            newest_id = int(batch[-1][1]["id"])
            try:
                await target.send(
                    f"📜 **Backfill** — attacks from the last {hours}h (requested by {interaction.user.mention}).",
                    allowed_mentions=discord.AllowedMentions.none(),
                )
                step = attacks.MAX_EMBEDS_PER_MESSAGE
                for start in range(0, len(batch), step):
                    chunk = batch[start:start + step]
                    await target.send(embeds=[
                        warroom._attack_embed(w, a, enemy_now if int(a["id"]) == newest_id else None)
                        for w, a in chunk
                    ])
                    posted.extend(int(a["id"]) for _w, a in chunk)
            except discord.HTTPException as exc:
                log.exception("backfill: could not post in %s", target.id)
                post_error = f"Discord refused a message: {str(exc)[:200]}"
            await attack_state.mark_seen(guild.id, posted)
        log.info("backfill in %s: %s, posted %d", target.id, plan["stats"], len(posted))

        stats = plan["stats"]
        lines = [f"Room: {target.mention} · window: last **{hours}h** · {len(wars_by_id)} active war(s)", ""]
        for war_id, info in plan["per_war"].items():
            newest = info["newest"].strftime("%d %b %H:%M UTC") if info["newest"] else "none"
            lines.append(f"War {war_id}: **{info['loaded']}** attack(s) from the API, newest {newest}")
        lines += failed
        counts = loaded["counts"]
        route = " · ".join(f"{name}: **{n}**" for name, n in counts.items()) or "none worked"
        lines += ["", f"Routes checked (attacks found): {route}"]
        lines += [f"{name} error: {text[:150]}" for name, text in loaded["errors"].items()]
        lines += [
            "",
            f"In the window: **{stats['in_window']}** · already posted: **{stats['already_posted']}** · "
            f"posted now: **{len(posted)}**",
        ]
        if stats["already_posted"] and not repost:
            lines.append("Already-posted attacks were skipped. Run again with `repost: True` to post them too.")
        if stats["loot_skipped"]:
            lines.append(f"{stats['loot_skipped']} final-loot attack(s) are left to the war-end report.")
        if plan["truncated"]:
            lines.append(f"Only the newest {MAX_BACKFILL_ATTACKS} were posted ({plan['truncated']} older ones left out).")
        if stats["loaded"] == 0 and not failed:
            lines.append("⚠️ The API returned no attacks at all for these wars.")
        elif stats["in_window"] == 0 and stats["loaded"]:
            lines.append("⚠️ The API returned attacks, but none are from this time window.")
        if post_error:
            lines.append(f"⚠️ {post_error}")

        if debug:
            def _when(attack: dict):
                return (attacks.parse_attack_time(attack.get("date")) or datetime.min.replace(tzinfo=timezone.utc),
                        int(attack.get("id") or 0))
            newest = sorted((a for items in loaded_by_war.values() for a in items), key=_when, reverse=True)[:2]
            for attack in newest:
                lines += ["", "```json", json.dumps(attack, sort_keys=True, default=str)[:900], "```"]
            if not newest:
                lines += ["", "No attacks to show."]

        embed = embeds.info("Backfill", "\n".join(lines)[:4000])
        await interaction.followup.send(embed=embed, ephemeral=True)

        if debug:
            war_for_probe = int(newest[0]["war_id"]) if newest and newest[0].get("war_id") else next(iter(wars_by_id))
            probe = await self._schema_probe(api_key, war_for_probe)
            await interaction.followup.send(embed=embeds.info("API fields", probe[:4000]), ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(Backfill(bot))
