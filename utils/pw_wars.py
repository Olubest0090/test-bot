"""
Loading war history for /stats_war: the wars in a time window, then every attack of those wars.

Both use paging. Fields or arguments the API rejects are dropped and the query retried (learned once
per process). Every function returns notes about anything that was cut short, so the command can
tell the user when a result may be incomplete instead of silently showing a partial total.
"""

from __future__ import annotations

import logging
import math
import re
from datetime import datetime, timezone
from typing import Iterable

from utils.attacks import parse_attack_time
from utils.pw_api import PWApiError

log = logging.getLogger("test-bot.pw_wars")

WARS_PER_PAGE = 100
MAX_WAR_PAGES = 20            # 2,000 wars per pass
ATTACKS_PER_PAGE = 100
MAX_ATTACK_PAGES = 15         # per chunk of wars
WARS_PER_ATTACK_CHUNK = 5
MAX_TOTAL_ATTACKS = 30_000
MAX_DAYS = 30

WAR_FULL = """
  id date turns_left war_type att_id def_id att_alliance_id def_alliance_id
  attacker { id nation_name alliance_id alliance { name } }
  defender { id nation_name alliance_id alliance { name } }
"""
WAR_CORE = """
  id date turns_left att_id def_id
  attacker { id nation_name alliance_id alliance { name } }
  defender { id nation_name alliance_id alliance { name } }
"""

ATTACK_REQUIRED = ("id", "date", "type", "att_id", "def_id", "war_id")
ATTACK_OPTIONAL = (
    "success",
    "attcas1", "attcas2", "defcas1", "defcas2",
    "att_soldiers_lost", "def_soldiers_lost", "att_tanks_lost", "def_tanks_lost",
    "att_aircraft_lost", "def_aircraft_lost", "att_ships_lost", "def_ships_lost",
    "att_missiles_lost", "def_missiles_lost", "att_nukes_lost", "def_nukes_lost",
    "infra_destroyed_value", "money_destroyed",
    "att_gas_used", "att_mun_used", "def_gas_used", "def_mun_used",
    "money_looted", "money_stolen", "coal_looted", "oil_looted", "uranium_looted", "iron_looted",
    "bauxite_looted", "lead_looted", "gasoline_looted", "munitions_looted", "steel_looted",
    "aluminum_looted", "food_looted",
)

_BAD_ATTACK_FIELD = re.compile(r'Cannot query field \\?"(\w+)\\?" on type \\?"WarAttack\\?"')

# Learned once per process.
_ATTACK_STATE = {"dropped": set(), "ordered": True, "paged": True, "info": True}


def _to_int(value: object) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def days_for_window(start: datetime, now: datetime | None = None) -> int:
    """Whole days back from now that cover `start` (at least 1)."""
    now = now or datetime.now(timezone.utc)
    return max(1, math.ceil((now - start).total_seconds() / 86400) + 1)


def normalise_war(raw: dict) -> dict:
    """A flat war record: ids, alliance ids and names, whatever the query returned."""
    attacker = raw.get("attacker") or {}
    defender = raw.get("defender") or {}
    return {
        "id": _to_int(raw.get("id")),
        "date": raw.get("date"),
        "turns_left": raw.get("turns_left"),
        "war_type": raw.get("war_type"),
        "att_id": _to_int(raw.get("att_id") or attacker.get("id")),
        "def_id": _to_int(raw.get("def_id") or defender.get("id")),
        "att_aa": _to_int(raw.get("att_alliance_id") or attacker.get("alliance_id")),
        "def_aa": _to_int(raw.get("def_alliance_id") or defender.get("alliance_id")),
        "att_name": attacker.get("nation_name") or "",
        "def_name": defender.get("nation_name") or "",
        "att_aa_name": (attacker.get("alliance") or {}).get("name") or "",
        "def_aa_name": (defender.get("alliance") or {}).get("name") or "",
    }


# ---------------------------------------------------------------- wars

def build_wars_query(fields: str, *, alliance_ids: Iterable[int], nation_ids: Iterable[int],
                     days_ago: int, first: int, page: int, active: bool | None, with_info: bool) -> str:
    args = []
    alliances = sorted({int(i) for i in alliance_ids})
    nations = sorted({int(i) for i in nation_ids})
    if alliances:
        args.append(f"alliance_id: [{', '.join(map(str, alliances))}]")
    if nations:
        args.append(f"nation_id: [{', '.join(map(str, nations))}]")
    args.append(f"days_ago: {int(days_ago)}")
    if active is not None:
        args.append(f"active: {'true' if active else 'false'}")
    args += [f"first: {first}", f"page: {page}"]
    info = " paginatorInfo { hasMorePages }" if with_info else ""
    return "query { wars(" + ", ".join(args) + ") { data { " + fields + " }" + info + " } }"


async def _fetch_war_pass(client, api_key: str, *, alliance_ids, nation_ids, days_ago: int,
                          active: bool | None, notes: list[str]) -> list[dict]:
    rows: list[dict] = []
    for page in range(1, MAX_WAR_PAGES + 1):
        queries = [
            build_wars_query(WAR_FULL, alliance_ids=alliance_ids, nation_ids=nation_ids, days_ago=days_ago,
                             first=WARS_PER_PAGE, page=page, active=active, with_info=True),
            build_wars_query(WAR_CORE, alliance_ids=alliance_ids, nation_ids=nation_ids, days_ago=days_ago,
                             first=WARS_PER_PAGE, page=page, active=active, with_info=True),
            build_wars_query(WAR_CORE, alliance_ids=alliance_ids, nation_ids=nation_ids, days_ago=days_ago,
                             first=WARS_PER_PAGE, page=page, active=active, with_info=False),
        ]
        data = await client._query_ladder(api_key, queries)
        block = data.get("wars") or {}
        batch = block.get("data") or []
        rows.extend(batch)
        info = block.get("paginatorInfo")
        has_more = bool(info.get("hasMorePages")) if isinstance(info, dict) else len(batch) >= WARS_PER_PAGE
        if not has_more or not batch:
            return rows
    notes.append(f"war list stopped after {MAX_WAR_PAGES} pages, so some wars may be missing")
    return rows


async def fetch_wars(client, api_key: str, *, alliance_ids: Iterable[int] = (), nation_ids: Iterable[int] = (),
                     days_ago: int) -> tuple[list[dict], list[str]]:
    """(flat war records, notes). Active and finished wars are asked for separately, then merged."""
    alliance_ids, nation_ids = sorted(set(alliance_ids)), sorted(set(nation_ids))
    notes: list[str] = []
    merged: dict[int, dict] = {}
    # One query set per filter kind: the API ANDs the filters, we want "either".
    filters = []
    if alliance_ids:
        filters.append((alliance_ids, []))
    if nation_ids:
        filters.append(([], nation_ids))
    if not filters:
        filters.append(([], []))

    for alliances, nations in filters:
        try:
            passes = []
            for active in (True, False):
                passes.append(await _fetch_war_pass(client, api_key, alliance_ids=alliances, nation_ids=nations,
                                                    days_ago=days_ago, active=active, notes=notes))
        except PWApiError as exc:
            if "active" not in str(exc).lower():
                raise
            notes.append("the API does not accept the `active` filter; loaded without it")
            passes = [await _fetch_war_pass(client, api_key, alliance_ids=alliances, nation_ids=nations,
                                            days_ago=days_ago, active=None, notes=notes)]
        for rows in passes:
            for raw in rows:
                war = normalise_war(raw)
                if war["id"] and war["att_id"] and war["def_id"]:
                    merged[war["id"]] = war
    return list(merged.values()), notes


# ---------------------------------------------------------------- attacks

def build_attacks_query(war_ids: Iterable[int], fields: Iterable[str], *, page: int, ordered: bool,
                        paged: bool, with_info: bool) -> str:
    ids = ", ".join(str(int(i)) for i in sorted(set(war_ids)))
    args = [f"war_id: [{ids}]", f"first: {ATTACKS_PER_PAGE}"]
    if paged:
        args.append(f"page: {page}")
    if ordered:
        args.append("orderBy: {column: ID, order: ASC}")
    info = " paginatorInfo { hasMorePages }" if with_info else ""
    return "query { warattacks(" + ", ".join(args) + ") { data { " + " ".join(fields) + " }" + info + " } }"


async def _fetch_attack_page(client, api_key: str, ids: list[int], page: int) -> tuple[list[dict], bool]:
    state = _ATTACK_STATE
    fields = list(ATTACK_REQUIRED) + [f for f in ATTACK_OPTIONAL if f not in state["dropped"]]
    for _ in range(len(ATTACK_OPTIONAL) + 8):
        try:
            data = await client._query(api_key, build_attacks_query(
                ids, fields, page=page, ordered=state["ordered"], paged=state["paged"], with_info=state["info"]))
            break
        except PWApiError as exc:
            text = str(exc)
            low = text.lower()
            bad = _BAD_ATTACK_FIELD.search(text)
            if bad:
                name = bad.group(1)
                if name in ATTACK_REQUIRED or name not in fields:
                    raise
                log.warning("WarAttack field %r is not accepted by the API; dropping it", name)
                state["dropped"].add(name)
                fields = [f for f in fields if f != name]
            elif state["info"] and "paginatorinfo" in low:
                state["info"] = False
            elif state["ordered"] and "orderby" in low:
                state["ordered"] = False
            elif state["paged"] and ('"page"' in low or "'page'" in low or "argument page" in low):
                state["paged"] = False
            else:
                raise
    else:
        raise PWApiError("Could not build a valid warattacks query")
    block = data.get("warattacks") or {}
    rows = block.get("data") or []
    info = block.get("paginatorInfo")
    has_more = bool(info.get("hasMorePages")) if isinstance(info, dict) else len(rows) >= ATTACKS_PER_PAGE
    return rows, has_more and state["paged"]


async def fetch_attacks(client, api_key: str, war_ids: Iterable[int]) -> tuple[dict[int, list[dict]], list[str]]:
    """({war_id: [attack]}, notes) with every attack of the given wars (all pages)."""
    ids = sorted({int(i) for i in war_ids})
    result: dict[int, list[dict]] = {i: [] for i in ids}
    notes: list[str] = []
    total = 0
    for start in range(0, len(ids), WARS_PER_ATTACK_CHUNK):
        chunk = ids[start:start + WARS_PER_ATTACK_CHUNK]
        for page in range(1, MAX_ATTACK_PAGES + 1):
            rows, has_more = await _fetch_attack_page(client, api_key, chunk, page)
            for row in rows:
                war_id = _to_int(row.get("war_id"))
                if war_id not in result:
                    continue
                when = parse_attack_time(row.get("date"))
                if when is not None:
                    row["date"] = when.isoformat()
                result[war_id].append(row)
            total += len(rows)
            if total >= MAX_TOTAL_ATTACKS:
                notes.append(f"stopped at {MAX_TOTAL_ATTACKS:,} attacks, so totals may be too low")
                return result, notes
            if not has_more:
                break
            if page == MAX_ATTACK_PAGES:
                notes.append("some wars have more attacks than could be loaded, so totals may be too low")
        if not _ATTACK_STATE["paged"] and total >= ATTACKS_PER_PAGE:
            notes.append("the API does not support paging attacks; only the first page of each group was loaded")
    return result, notes
