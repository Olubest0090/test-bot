"""
Attack loading for the live feed: ONE call for all wars that have a room.

`fetch_attacks_for_wars` keeps the signature the feed uses. Underneath it uses
utils/pw_warattacks.py (the direct `warattacks` query, with the old route as a fallback)
and watches for a mismatch between the two routes:

  * normal: `warattacks` only, one request per 10 wars;
  * if that returns NOTHING for every war, the old route is tried as a second opinion (at
    most once every PROBE_INTERVAL_SECONDS); if it finds attacks `warattacks` missed, both
    routes are used from then on and a warning is logged.
"""

from __future__ import annotations

import logging
import time
from typing import Iterable

from utils.pw_warattacks import load_attacks

log = logging.getLogger("test-bot.pw_attack_batch")

PROBE_INTERVAL_SECONDS = 600.0

_MODE = {"cross": False, "last_probe": None}
_now = time.monotonic


async def fetch_attacks_for_wars(client, api_key: str, war_ids: Iterable[int]) -> tuple[dict[int, list[dict]], list[int]]:
    """({war_id: attacks}, [war ids that could not be loaded])."""
    ids = sorted({int(i) for i in war_ids})
    if not ids:
        return {}, []

    result = await load_attacks(client, api_key, ids, cross_check=_MODE["cross"])
    total = sum(len(v) for v in result["attacks"].values())

    if total == 0 and not _MODE["cross"] and "warattacks" in result["counts"]:
        last = _MODE["last_probe"]
        if last is None or _now() - last >= PROBE_INTERVAL_SECONDS:
            _MODE["last_probe"] = _now()
            probe = await load_attacks(client, api_key, ids, cross_check=True)
            probe_total = sum(len(v) for v in probe["attacks"].values())
            if probe_total:
                log.warning(
                    "warattacks returned nothing but the old route found %d attack(s): using both routes from now on",
                    probe_total,
                )
                _MODE["cross"] = True
                result = probe

    log.info("attacks loaded via %s: %s", result["source"], result["counts"])
    return result["attacks"], result["failed"]
