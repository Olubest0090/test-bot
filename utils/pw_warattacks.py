"""
Load war attacks from the top-level `warattacks` query.

Why: the old route (`wars(id: ...) { attacks }` with `days_ago: 0`) returned NO attacks for
four live wars on the TEST server, so the live feed and /backfill had nothing to post. The API
also has a direct query, `warattacks(war_id: [...], first: N, orderBy: ...)`, which does not
depend on any `days_ago` rule. It is used first; the old route stays as a fallback.

How the two routes are used (see load_attacks):
  * normal run : `warattacks` only; the old route only if `warattacks` fails.
  * cross_check: both routes, results merged (used by /backfill so the summary shows which
                 route works).

Fields or arguments the API rejects are dropped and the query is retried (learned once per
process). `war_id` is required here: without it an attack cannot be matched to its war.
"""

from __future__ import annotations

import logging
import re
from typing import Iterable

from utils.attacks import parse_attack_time
from utils.pw_api import PWApiError
from utils.pw_attacks import fetch_war_attacks

log = logging.getLogger("test-bot.pw_warattacks")

REQUIRED_FIELDS = ("id", "date", "type", "att_id", "def_id", "war_id")
OPTIONAL_FIELDS = (
    "success", "victor",
    "attcas1", "attcas2", "defcas1", "defcas2",
    "resistance_eliminated", "loot_info",
    "moneystolen", "money_stolen",
    "infradestroyed", "infra_destroyed",
    "improvementslost", "improvements_lost",
    "aircraft_killed_by_tanks",
    # where the TEST server really keeps unit losses (attcas1/2 and defcas1/2 are always 0 there)
    "att_soldiers_lost", "def_soldiers_lost", "att_tanks_lost", "def_tanks_lost",
    "att_aircraft_lost", "def_aircraft_lost", "att_ships_lost", "def_ships_lost",
    "att_missiles_lost", "def_missiles_lost", "att_nukes_lost", "def_nukes_lost",
    "money_looted",
)
# API name -> the name utils/attacks.py reads
ALIASES = {
    "money_stolen": "moneystolen",
    "infra_destroyed": "infradestroyed",
    "improvements_lost": "improvementslost",
}
PAGE_SIZES = (200, 100, 50)   # attacks per request; steps down if the API says the number is too big
WAR_CHUNK = 10                # wars per request

_BAD_FIELD_RE = re.compile(r'Cannot query field \\?"(\w+)\\?" on type \\?"WarAttack')

# Learned once per process.
_DROPPED: set[str] = set()
_STATE = {"ordered": True, "size": 0}


def build_query(war_ids: Iterable[int], fields: Iterable[str], first: int, ordered: bool) -> str:
    ids = ", ".join(str(int(i)) for i in war_ids)
    args = [f"war_id: [{ids}]", f"first: {first}"]
    if ordered:
        args.append("orderBy: {column: DATE, order: DESC}")
    return "query { warattacks(" + ", ".join(args) + ") { data { " + " ".join(fields) + " } } }"


async def _fetch_rows(client, api_key: str, ids: list[int]) -> list[dict]:
    fields = list(REQUIRED_FIELDS) + [f for f in OPTIONAL_FIELDS if f not in _DROPPED]
    for _ in range(len(OPTIONAL_FIELDS) + 6):
        first = PAGE_SIZES[min(_STATE["size"], len(PAGE_SIZES) - 1)]
        try:
            data = await client._query(api_key, build_query(ids, fields, first, _STATE["ordered"]))
            break
        except PWApiError as exc:
            text = str(exc)
            low = text.lower()
            m = _BAD_FIELD_RE.search(text)
            if m:
                bad = m.group(1)
                if bad in REQUIRED_FIELDS or bad not in fields:
                    raise
                log.warning("WarAttack field %r is not accepted by the API; dropping it", bad)
                _DROPPED.add(bad)
                fields = [f for f in fields if f != bad]
            elif _STATE["ordered"] and "orderby" in low:
                log.warning("warattacks orderBy is not accepted by the API; going without it")
                _STATE["ordered"] = False
            elif ("first" in low and any(w in low for w in ("max", "exceed", "limit"))
                  and _STATE["size"] < len(PAGE_SIZES) - 1):
                _STATE["size"] += 1
                log.warning("warattacks page size too big; trying %d", PAGE_SIZES[_STATE["size"]])
            else:
                raise
    else:
        raise PWApiError("Could not build a valid warattacks query")
    return ((data.get("warattacks") or {}).get("data")) or []


def _attack_id(attack: dict) -> int | None:
    try:
        return int(attack.get("id"))
    except (TypeError, ValueError):
        return None


def _normalise(rows: list[dict]) -> dict[int, list[dict]]:
    """Group rows by war id, with aliases filled in and a timezone-aware ISO date."""
    grouped: dict[int, list[dict]] = {}
    for row in rows:
        for new, legacy in ALIASES.items():
            if new in row and legacy not in row:
                row[legacy] = row[new]
        when = parse_attack_time(row.get("date"))
        if when is not None:
            row["date"] = when.isoformat()
        try:
            war_id = int(row.get("war_id"))
        except (TypeError, ValueError):
            continue
        grouped.setdefault(war_id, []).append(row)
    return grouped


async def fetch_direct(client, api_key: str, war_ids: Iterable[int]) -> dict[int, list[dict]]:
    """{war_id: attacks} from the `warattacks` query (every requested war is a key)."""
    ids = sorted({int(i) for i in war_ids})
    out: dict[int, list[dict]] = {i: [] for i in ids}
    for start in range(0, len(ids), WAR_CHUNK):
        chunk = ids[start:start + WAR_CHUNK]
        for war_id, attacks in _normalise(await _fetch_rows(client, api_key, chunk)).items():
            if war_id in out:
                out[war_id].extend(attacks)
    return out


async def fetch_nested(client, api_key: str, war_ids: Iterable[int]) -> tuple[dict[int, list[dict]], list[int], str]:
    """The old route, one war at a time: ({war_id: attacks}, [failed war ids], first error text)."""
    out: dict[int, list[dict]] = {}
    failed: list[int] = []
    first_error = ""
    for war_id in sorted({int(i) for i in war_ids}):
        try:
            out[war_id] = await fetch_war_attacks(client, api_key, war_id)
        except PWApiError as exc:
            failed.append(war_id)
            first_error = first_error or str(exc)[:200]
            log.warning("could not load attacks for war %s: %s", war_id, str(exc)[:200])
    return out, failed, first_error


def _sort_key(attack: dict):
    when = parse_attack_time(attack.get("date"))
    return (when is None, when, _attack_id(attack) or 0)


async def load_attacks(client, api_key: str, war_ids: Iterable[int], *, cross_check: bool = False) -> dict:
    """{"attacks": {war_id: [attack]}, "failed": [war_id], "source": str, "counts": {route: n}, "errors": {route: text}}."""
    ids = sorted({int(i) for i in war_ids})
    result: dict = {"attacks": {i: [] for i in ids}, "failed": [], "source": "", "counts": {}, "errors": {}}
    if not ids:
        return result

    direct = None
    try:
        direct = await fetch_direct(client, api_key, ids)
        result["counts"]["warattacks"] = sum(len(v) for v in direct.values())
    except PWApiError as exc:
        result["errors"]["warattacks"] = str(exc)[:200]
        log.warning("warattacks query failed (%s); using the old route", str(exc)[:200])

    nested: dict[int, list[dict]] = {}
    if direct is None or cross_check:
        nested, failed, error = await fetch_nested(client, api_key, ids)
        result["counts"]["wars"] = sum(len(v) for v in nested.values())
        if error:
            result["errors"]["wars"] = error
        if direct is None:
            result["failed"] = failed

    used = []
    if direct is not None:
        used.append("warattacks")
    if nested:
        used.append("wars")
    result["source"] = "+".join(used) or "none"

    for war_id in ids:
        merged: dict[int, dict] = {}
        for source in (direct, nested):                 # direct wins when both have the same attack
            for attack in (source or {}).get(war_id, []):
                attack_id = _attack_id(attack)
                if attack_id is not None:
                    merged.setdefault(attack_id, attack)
        result["attacks"][war_id] = sorted(merged.values(), key=_sort_key)
    return result
