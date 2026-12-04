"""
War-alert decision logic (no Discord imports, so it is unit-testable).

The Discord cog supplies two callbacks:
    send_alert(side, war, room_channel_id, room_note) -> bool
    ensure_room(war) -> int | None   (every war with an enemy: defensive AND offensive)

Guarantees:
  * First run per server: every war that is ALREADY active is marked as seen
    silently (no alerts, no rooms). Tracked in `war_alert_state`.
  * Each war is announced at most once per server and side (`seen_wars`).
  * A war is only marked after the alert was actually delivered, so failed
    sends are retried on the next poll.
  * If the baseline state cannot be read/written (migration not run) NOTHING
    is announced for that server: fail closed instead of spamming or losing wars.
  * Wars between two of our own members never get a room (there is no enemy).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Awaitable, Callable

log = logging.getLogger("test-bot.war_alerts")

SIDE_FIELD = {"defense": "alerted_defense", "offense": "alerted_offensive"}
SIDE_CHANNEL = {"defense": "defense_channel_id", "offense": "offensive_channel_id"}


@dataclass
class PollResult:
    baselined: int | None = None      # number of wars baselined on first run
    sent: list = field(default_factory=list)   # (war_id, side)
    rooms: list = field(default_factory=list)  # (war_id, channel_id)
    failed: list = field(default_factory=list)  # (war_id, side, error)
    skipped_no_channel: int = 0
    state_error: str | None = None


def _is_internal(war: dict, our_alliance_id: int | None) -> bool:
    a = (war.get("attacker") or {}).get("alliance_id")
    d = (war.get("defender") or {}).get("alliance_id")
    return bool(our_alliance_id) and str(a) == str(our_alliance_id) and str(d) == str(our_alliance_id)


async def process_guild_wars(
    db,
    guild_id: int,
    alerts_cfg: dict,
    wars: list[dict],
    *,
    our_alliance_id: int | None,
    rooms_enabled: bool,
    send_alert: Callable[..., Awaitable[bool]],
    ensure_room: Callable[[dict], Awaitable[int | None]] | None = None,
) -> PollResult:
    res = PollResult()

    # ---- first-run baseline ------------------------------------------------
    try:
        state = await db.get_war_alert_state(guild_id)
    except Exception as e:  # migration not applied / DB down
        res.state_error = f"{type(e).__name__}: {e}"
        log.error("guild %s: cannot read war_alert_state (%s). Run the SQL migration. "
                  "No alerts will be sent until it works.", guild_id, res.state_error)
        return res

    if not state:
        count = 0
        for war in wars:
            side = war.get("_side")
            if side not in SIDE_FIELD:
                continue
            await db.mark_war_alerted(guild_id, int(war["id"]), SIDE_FIELD[side])
            count += 1
        await db.set_war_alert_baselined(guild_id)
        res.baselined = count
        log.info("guild %s: baseline complete, %d active war(s) marked as seen", guild_id, count)
        return res

    # ---- normal poll ---------------------------------------------------------
    for war in sorted(wars, key=lambda w: int(w["id"])):
        side = war.get("_side")
        if side not in SIDE_FIELD:
            continue
        if str(war.get("_our_position") or "").upper() == "APPLICANT":
            continue
        war_id = int(war["id"])
        try:
            if await db.is_war_alerted(guild_id, war_id, SIDE_FIELD[side]):
                continue

            room_id, room_note = None, None
            # Offensive wars get a room too: the target is the enemy, and every
            # member fighting that enemy shares the same room.
            if rooms_enabled and ensure_room and not _is_internal(war, our_alliance_id):
                try:
                    room_id = await ensure_room(war)
                    if room_id:
                        res.rooms.append((war_id, room_id))
                except Exception as e:
                    room_note = f"War room could not be created: {type(e).__name__}: {e}"[:300]
                    log.exception("guild %s war %s: room creation failed", guild_id, war_id)

            if not alerts_cfg.get(SIDE_CHANNEL[side]):
                res.skipped_no_channel += 1
                continue

            ok = await send_alert(side, war, room_id, room_note)
            if ok:
                await db.mark_war_alerted(guild_id, war_id, SIDE_FIELD[side])
                res.sent.append((war_id, side))
            else:
                res.failed.append((war_id, side, "send returned False"))
        except Exception as e:
            res.failed.append((war_id, side, f"{type(e).__name__}: {e}"))
            log.exception("guild %s war %s (%s): alert failed, will retry next poll", guild_id, war_id, side)
    return res
