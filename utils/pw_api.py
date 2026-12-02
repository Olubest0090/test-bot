"""
Politics & War API client — TEST SERVER version.

Base URL: https://api-test.politicsandwar.com/graphql
Supports dynamic API keys (one per guild/alliance).

Changes in this version:
  * get_nation_by_name now returns the SAME full data as get_nation
    (it used to omit cities, wars, last_active, policies... which made
    /whois show 0 cities, 0 infra and "unknown" activity).
  * Queries that reference a field the TEST schema does not have fall back
    to a smaller query instead of failing (the schema error is logged).
  * Errors keep their real message (API key is never logged).
  * New: get_alliance_members_full (used by /counter), get_active_wars(fresh=).
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover
    import aiohttp

log = logging.getLogger("test-bot.pw_api")

# Test server GraphQL endpoint
PW_API_URL = "https://api-test.politicsandwar.com/graphql"


class PWApiError(Exception):
    pass


_WAR_SUB_FIELDS = "id war_type turns_left naval_blockade att_id def_id"

NATION_FULL = f"""
  id
  nation_name
  leader_name
  score
  color
  discord
  alliance_id
  alliance_position
  alliance {{ id name }}
  cities {{ id name infrastructure land powered }}
  soldiers tanks aircraft ships missiles nukes spies
  vacation_mode_turns
  beige_turns
  last_active
  pirate_economy
  advanced_pirate_economy
  domestic_policy
  war_policy
  projects
  turns_since_last_city
  turns_since_last_project
  offensive_wars {{
    {_WAR_SUB_FIELDS}
    defender {{ id nation_name alliance_id alliance {{ name }} }}
  }}
  defensive_wars {{
    {_WAR_SUB_FIELDS}
    attacker {{ id nation_name alliance_id alliance {{ name }} }}
  }}
"""

NATION_CORE = """
  id
  nation_name
  leader_name
  score
  color
  alliance_id
  alliance_position
  alliance { id name }
  cities { id name infrastructure land powered }
  soldiers tanks aircraft ships missiles nukes spies
  vacation_mode_turns
  beige_turns
  last_active
  offensive_wars { id turns_left att_id def_id }
  defensive_wars { id turns_left att_id def_id }
"""

MEMBER_FULL = """
  id nation_name leader_name alliance_id alliance_position score
  soldiers tanks aircraft ships spies
  last_active vacation_mode_turns
  pirate_economy advanced_pirate_economy
  cities { id }
  offensive_wars { id turns_left att_id def_id }
  defensive_wars { id turns_left att_id def_id }
"""

MEMBER_CORE = """
  id nation_name leader_name alliance_id alliance_position score
  soldiers tanks aircraft ships spies
  last_active vacation_mode_turns
  cities { id }
  offensive_wars { id turns_left att_id def_id }
  defensive_wars { id turns_left att_id def_id }
"""


def _is_schema_error(err: Exception) -> bool:
    m = str(err).lower()
    return "cannot query field" in m or "unknown field" in m or "unknown argument" in m


class PWApiClient:
    """Thin async wrapper around the PnW v3 GraphQL API (test server)."""

    def __init__(self, session: "aiohttp.ClientSession"):
        self._session = session
        self._cache: dict[str, tuple[float, Any]] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    async def _query(self, api_key: str, query: str, variables: dict | None = None) -> dict:
        if not api_key:
            raise PWApiError("No API key provided for this request")

        url = f"{PW_API_URL}?api_key={api_key}"
        payload = {"query": query, "variables": variables or {}}

        last_err = None
        for attempt in range(5):
            try:
                async with self._session.post(url, json=payload) as resp:
                    status = resp.status
                    try:
                        data = await resp.json(content_type=None)
                    except Exception:
                        text = (await resp.text())[:200]
                        raise PWApiError(f"TEST API returned HTTP {status} with a non-JSON body: {text}")
            except PWApiError:
                raise
            except Exception as e:  # network / timeout
                last_err = f"{type(e).__name__}: {e}"
                if attempt < 4:
                    await asyncio.sleep(2 ** attempt)
                    continue
                raise PWApiError(f"Could not reach the TEST API ({last_err})")

            errs = (data or {}).get("errors") or []
            if not errs:
                return (data or {}).get("data") or {}

            msg = str(errs)
            last_err = msg
            rate = any(x in msg.lower() for x in ("rate limit", "rate limited", "too many"))
            if rate and attempt < 4:
                await asyncio.sleep(2 ** attempt)
                continue
            raise PWApiError(msg)

        raise PWApiError(last_err or "PW API failed")

    async def _query_ladder(self, api_key: str, queries: list[str], variables: dict | None = None) -> dict:
        """Try queries in order; fall back only on GraphQL *schema* errors."""
        last: Exception | None = None
        for i, q in enumerate(queries):
            try:
                return await self._query(api_key, q, variables)
            except PWApiError as e:
                last = e
                if _is_schema_error(e) and i < len(queries) - 1:
                    log.warning("TEST API schema mismatch, retrying with a smaller query: %s", str(e)[:300])
                    continue
                raise
        raise last or PWApiError("query failed")

    async def _cached(self, key: str, ttl: float, factory):
        hit = self._cache.get(key)
        if hit and time.monotonic() - hit[0] < ttl:
            return hit[1]
        lock = self._locks.setdefault(key, asyncio.Lock())
        async with lock:
            hit = self._cache.get(key)
            if hit and time.monotonic() - hit[0] < ttl:
                return hit[1]
            value = await factory()
            self._cache[key] = (time.monotonic(), value)
            return value

    # ------------------------------------------------------------------
    # Nations
    # ------------------------------------------------------------------

    @staticmethod
    def _nation_query(fields: str, by: str) -> str:
        arg, var = ("id: $v", "[Int]") if by == "id" else ("nation_name: $v", "[String]")
        return f"query($v: {var}) {{ nations({arg}, first: 1) {{ data {{ {fields} }} }} }}"

    async def get_nation(self, api_key: str, nation_id: int) -> dict | None:
        data = await self._query_ladder(
            api_key,
            [self._nation_query(NATION_FULL, "id"), self._nation_query(NATION_CORE, "id")],
            {"v": [int(nation_id)]},
        )
        nations = (data.get("nations") or {}).get("data") or []
        return nations[0] if nations else None

    async def get_nation_by_name(self, api_key: str, nation_name: str) -> dict | None:
        """Full nation data by exact nation name (falls back to leader name)."""
        data = await self._query_ladder(
            api_key,
            [self._nation_query(NATION_FULL, "name"), self._nation_query(NATION_CORE, "name")],
            {"v": [nation_name]},
        )
        nations = (data.get("nations") or {}).get("data") or []
        if nations:
            return nations[0]
        # Fallback: the person may have typed the leader's name.
        try:
            q = ("query($v: [String]) { nations(leader_name: $v, first: 1) "
                 "{ data { id } } }")
            data = await self._query(api_key, q, {"v": [nation_name]})
            rows = (data.get("nations") or {}).get("data") or []
            if rows:
                return await self.get_nation(api_key, int(rows[0]["id"]))
        except PWApiError as e:
            log.info("leader_name fallback not available: %s", str(e)[:200])
        return None

    # ------------------------------------------------------------------
    # Alliances
    # ------------------------------------------------------------------

    async def get_alliance(self, api_key: str, alliance_id: int) -> dict | None:
        query = """
        query($id: [Int]) {
          alliances(id: $id, first: 1) {
            data {
              id
              name
              score
              rank
              color
              nations {
                id
                nation_name
                leader_name
                alliance_position
                score
                soldiers tanks aircraft ships spies
                discord
                last_active
                cities { id }
              }
            }
          }
        }
        """
        data = await self._query(api_key, query, {"id": [alliance_id]})
        alliances = (data.get("alliances") or {}).get("data") or []
        return alliances[0] if alliances else None

    async def get_alliance_by_name(self, api_key: str, name: str) -> dict | None:
        query = """
        query($name: [String]) {
          alliances(name: $name, first: 1) {
            data { id name score rank }
          }
        }
        """
        data = await self._query(api_key, query, {"name": [name]})
        alliances = (data.get("alliances") or {}).get("data") or []
        return alliances[0] if alliances else None

    async def get_alliance_members(self, api_key: str, alliance_id: int) -> list[dict]:
        alliance = await self.get_alliance(api_key, alliance_id)
        return alliance.get("nations") or [] if alliance else []

    async def get_alliance_members_full(self, api_key: str, alliance_id: int, fresh: bool = False) -> list[dict]:
        """Members with war slots, vacation mode and activity (used by /counter)."""
        key = f"members_full:{alliance_id}"
        if fresh:
            self._cache.pop(key, None)

        async def _fetch():
            queries = [
                f"query($id: [Int]) {{ alliances(id: $id, first: 1) {{ data {{ id nations {{ {f} }} }} }} }}"
                for f in (MEMBER_FULL, MEMBER_CORE)
            ]
            data = await self._query_ladder(api_key, queries, {"id": [int(alliance_id)]})
            alliances = (data.get("alliances") or {}).get("data") or []
            if not alliances:
                raise PWApiError(f"No data returned for alliance {alliance_id}")
            return alliances[0].get("nations") or []

        return await self._cached(key, 45, _fetch)

    # ------------------------------------------------------------------
    # Wars
    # ------------------------------------------------------------------

    async def get_active_wars(self, api_key: str, alliance_id: int, fresh: bool = False) -> list[dict]:
        key = f"wars:{alliance_id}"
        if fresh:
            self._cache.pop(key, None)
        wars = await self._cached(key, 90, lambda: self._get_active_wars_uncached(api_key, alliance_id))
        return list(wars)

    async def _get_active_wars_uncached(self, api_key: str, alliance_id: int) -> list[dict]:
        side_nation = """
            id nation_name alliance_id alliance_position alliance { name }
            score last_active soldiers tanks aircraft ships spies
            cities { id }
        """
        war_fields = f"""
          id war_type turns_left att_id def_id
          att_resistance def_resistance att_points def_points naval_blockade
          attacker {{ {side_nation} }}
          defender {{ {side_nation} }}
        """
        query = f"""
        query($id: [Int]) {{
          alliances(id: $id, first: 1) {{
            data {{
              id
              nations {{
                id
                alliance_position
                offensive_wars {{ {war_fields} }}
                defensive_wars {{ {war_fields} }}
              }}
            }}
          }}
        }}
        """
        data = await self._query(api_key, query, {"id": [alliance_id]})
        alliances = (data.get("alliances") or {}).get("data") or []
        if not alliances:
            # An empty answer is NOT "no wars".
            raise PWApiError(f"No data returned for alliance {alliance_id}")

        wars = []
        seen = set()
        for nation in alliances[0].get("nations") or []:
            pos = nation.get("alliance_position")
            for side, key in (("offense", "offensive_wars"), ("defense", "defensive_wars")):
                for war in (nation.get(key) or []):
                    # Dedupe per (war, side) so a war between two of our own
                    # members still yields both its offensive and defensive entry.
                    if (war.get("turns_left") or 0) <= 0 or (war["id"], side) in seen:
                        continue
                    seen.add((war["id"], side))
                    entry = dict(war)
                    entry["_side"] = side
                    entry["_our_position"] = pos
                    wars.append(entry)
        return wars

    async def get_war(self, api_key: str, war_id: int) -> dict | None:
        query = """
        query($id: [Int]) {
          wars(id: $id, first: 1) {
            data {
              id war_type turns_left att_id def_id
              att_resistance def_resistance att_points def_points
              attacker {
                id nation_name alliance_id alliance { name }
                score last_active soldiers tanks aircraft ships spies
              }
              defender {
                id nation_name alliance_id alliance { name }
                score last_active soldiers tanks aircraft ships spies
              }
            }
          }
        }
        """
        data = await self._query(api_key, query, {"id": [war_id]})
        wars = (data.get("wars") or {}).get("data") or []
        return wars[0] if wars else None
