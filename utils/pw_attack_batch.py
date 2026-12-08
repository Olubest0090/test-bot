"""
Load the attacks of MANY wars in a few API calls instead of one call per war.

Why: the live feed used one request per war and stopped after
MAX_ATTACK_QUERIES_PER_CYCLE (30) requests, always walking the rooms in the same
order. On a busy server the rooms at the end of the list (the newest ones) never
got their attacks. Batching keeps a whole cycle at a handful of requests.

Shares the learned "field/argument not accepted" state with utils/pw_attacks.py,
and falls back to one request per war if a batch is refused.
"""

from __future__ import annotations

import logging
from typing import Iterable

from utils import pw_attacks
from utils.attacks import parse_attack_time
from utils.pw_api import PWApiError
from utils.pw_attacks import fetch_war_attacks

log = logging.getLogger("test-bot.pw_attack_batch")

BATCH_SIZE = 10


def build_batch_query(fields: list[str], count: int) -> str:
    args = ["id: $id", f"first: {count}"]
    if "days_ago" not in pw_attacks._BAD_ARGS:
        args.append("days_ago: 0")
    return (
        "query($id: [Int]) { wars(" + ", ".join(args) + ") { data { id attacks { "
        + " ".join(fields)
        + " } } } }"
    )


async def _fetch_batch(client, api_key: str, ids: list[int]) -> dict[int, list[dict]]:
    fields = list(pw_attacks.REQUIRED_FIELDS) + [
        f for f in pw_attacks.OPTIONAL_FIELDS if f not in pw_attacks._DROPPED
    ]
    for _ in range(len(pw_attacks.OPTIONAL_FIELDS) + 4):
        try:
            data = await client._query(api_key, build_batch_query(fields, len(ids)), {"id": ids})
            break
        except PWApiError as exc:
            text = str(exc)
            field = pw_attacks._BAD_FIELD_RE.search(text)
            arg = pw_attacks._BAD_ARG_RE.search(text)
            if field:
                bad = field.group(1)
                if bad in pw_attacks.REQUIRED_FIELDS or bad not in fields:
                    raise
                log.warning("WarAttack field %r is not accepted by the API; dropping it", bad)
                pw_attacks._DROPPED.add(bad)
                fields = [f for f in fields if f != bad]
            elif arg and arg.group(1) == "days_ago" and "days_ago" not in pw_attacks._BAD_ARGS:
                log.warning("wars() argument 'days_ago' is not accepted by the API; dropping it")
                pw_attacks._BAD_ARGS.add("days_ago")
            else:
                raise
    else:
        raise PWApiError("Could not build a valid attacks query")

    out: dict[int, list[dict]] = {}
    for war in (data.get("wars") or {}).get("data") or []:
        try:
            war_id = int(war.get("id"))
        except (TypeError, ValueError):
            continue
        attacks = war.get("attacks") or []
        for attack in attacks:
            when = parse_attack_time(attack.get("date"))
            if when is not None:
                attack["date"] = when.isoformat()
        out[war_id] = attacks
    return out


async def fetch_attacks_for_wars(
    client, api_key: str, war_ids: Iterable[int]
) -> tuple[dict[int, list[dict]], list[int]]:
    """({war_id: attacks}, [war ids that could not be loaded]).

    A war the API does not return counts as having no attacks (same as the
    one-war-at-a-time loader).
    """
    ids = sorted({int(i) for i in war_ids})
    loaded: dict[int, list[dict]] = {}
    failed: list[int] = []
    for start in range(0, len(ids), BATCH_SIZE):
        chunk = ids[start:start + BATCH_SIZE]
        try:
            got = await _fetch_batch(client, api_key, chunk)
        except PWApiError as exc:
            log.warning("batch of %d war(s) failed (%s); loading them one by one", len(chunk), str(exc)[:150])
            for war_id in chunk:
                try:
                    loaded[war_id] = await fetch_war_attacks(client, api_key, war_id)
                except PWApiError as one:
                    log.warning("could not load attacks for war %s: %s", war_id, str(one)[:200])
                    failed.append(war_id)
            continue
        for war_id in chunk:
            loaded[war_id] = got.get(war_id, [])
    return loaded, failed
