"""
Fetch the attacks of one war from the P&W API.

The TEST server's schema can differ from the live one. Optional fields that the
API rejects ("Cannot query field X on type WarAttack") are dropped one at a time
and the query is retried, so one missing field never stops the live feed.
"""

from __future__ import annotations

import logging
import re

from utils.attacks import parse_attack_time
from utils.pw_api import PWApiError

log = logging.getLogger("test-bot.pw_attacks")

REQUIRED_FIELDS = ("id", "date", "type", "att_id", "def_id")
OPTIONAL_FIELDS = (
    "success",
    "victor",
    "moneystolen",
    "loot_info",
    "infradestroyed",
    "improvementslost",
    "resistance_eliminated",
    "attcas1",
    "attcas2",
    "defcas1",
    "defcas2",
)

_BAD_FIELD_RE = re.compile(r'Cannot query field \\?"(\w+)\\?" on type \\?"WarAttack')

# Fields the API rejected earlier in this process (learned once, reused).
_DROPPED: set[str] = set()


def build_query(fields: list[str]) -> str:
    body = " ".join(fields)
    return (
        "query($id: [Int]) { wars(id: $id, first: 1) { data { id attacks { "
        + body
        + " } } } }"
    )


async def fetch_war_attacks(client, api_key: str, war_id: int) -> list[dict]:
    """Attacks of one war, each with a timezone-aware ISO `date`."""
    fields = list(REQUIRED_FIELDS) + [f for f in OPTIONAL_FIELDS if f not in _DROPPED]
    data = None
    for _ in range(len(OPTIONAL_FIELDS) + 1):
        try:
            data = await client._query(api_key, build_query(fields), {"id": [int(war_id)]})
            break
        except PWApiError as exc:
            match = _BAD_FIELD_RE.search(str(exc))
            bad = match.group(1) if match else None
            if not bad or bad in REQUIRED_FIELDS or bad not in fields:
                raise
            log.warning("WarAttack field %r is not accepted by the API; dropping it", bad)
            _DROPPED.add(bad)
            fields = [f for f in fields if f != bad]
    if data is None:
        raise PWApiError("Could not build a valid attacks query")

    wars = (data.get("wars") or {}).get("data") or []
    attacks = (wars[0].get("attacks") or []) if wars else []
    for attack in attacks:
        when = parse_attack_time(attack.get("date"))
        if when is not None:
            attack["date"] = when.isoformat()
    return attacks
