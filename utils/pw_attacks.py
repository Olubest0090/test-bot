"""
Fetch the attacks of one war from the P&W API.

The TEST server's schema can differ from the live one. Optional fields that the
API rejects ("Cannot query field X on type WarAttack") are dropped one at a time
and the query is retried, so one missing field never stops the live feed.
The same goes for the optional query arguments (`active`, `days_ago`).

Why those arguments: by default `wars(id: ...)` only returns ACTIVE wars started
within `days_ago` (default 1 day). `days_ago: 0` lifts the time limit so older
wars still work, and `active: false` also returns finished wars, which is the
only way to read a war's final VICTORY / ALLIANCELOOT attacks.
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
_BAD_ARG_RE = re.compile(r'Unknown argument \\?"(\w+)\\?" on field')

# Learned once per process and reused.
_DROPPED: set[str] = set()      # attack fields the API rejected
_BAD_ARGS: set[str] = set()     # wars() arguments the API rejected


def build_query(fields: list[str], *, include_ended: bool = False) -> str:
    args = ["id: $id", "first: 1"]
    if include_ended and "active" not in _BAD_ARGS:
        args.append("active: false")
    if "days_ago" not in _BAD_ARGS:
        args.append("days_ago: 0")
    body = " ".join(fields)
    return (
        "query($id: [Int]) { wars(" + ", ".join(args) + ") { data { id attacks { "
        + body
        + " } } } }"
    )


async def fetch_war_attacks(
    client, api_key: str, war_id: int, *, include_ended: bool = False
) -> list[dict]:
    """Attacks of one war, each with a timezone-aware ISO `date`.

    `include_ended=True` also finds wars that already finished.
    """
    fields = list(REQUIRED_FIELDS) + [f for f in OPTIONAL_FIELDS if f not in _DROPPED]
    data = None
    for _ in range(len(OPTIONAL_FIELDS) + 4):
        try:
            data = await client._query(
                api_key, build_query(fields, include_ended=include_ended), {"id": [int(war_id)]}
            )
            break
        except PWApiError as exc:
            text = str(exc)
            field = _BAD_FIELD_RE.search(text)
            arg = _BAD_ARG_RE.search(text)
            if field:
                bad = field.group(1)
                if bad in REQUIRED_FIELDS or bad not in fields:
                    raise
                log.warning("WarAttack field %r is not accepted by the API; dropping it", bad)
                _DROPPED.add(bad)
                fields = [f for f in fields if f != bad]
            elif arg and arg.group(1) in ("active", "days_ago") and arg.group(1) not in _BAD_ARGS:
                log.warning("wars() argument %r is not accepted by the API; dropping it", arg.group(1))
                _BAD_ARGS.add(arg.group(1))
            else:
                raise
    if data is None:
        raise PWApiError("Could not build a valid attacks query")

    wars = (data.get("wars") or {}).get("data") or []
    attacks = (wars[0].get("attacks") or []) if wars else []
    for attack in attacks:
        when = parse_attack_time(attack.get("date"))
        if when is not None:
            attack["date"] = when.isoformat()
    return attacks
