"""
Politics & War API client — TEST SERVER version.

Base URL: https://api-test.politicsandwar.com/graphql
Supports dynamic API keys (one per guild/alliance).
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

import aiohttp


# Test server GraphQL endpoint
PW_API_URL = "https://api-test.politicsandwar.com/graphql"


class PWApiError(Exception):
    pass


class PWApiClient:
    """Thin async wrapper around the PnW v3 GraphQL API (test server)."""

    def __init__(self, session: aiohttp.ClientSession):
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
            async with self._session.post(url, json=payload) as resp:
                data = await resp.json()

            errs = data.get("errors") or []
            if not errs:
                return data.get("data") or {}

            msg = str(errs)
            last_err = msg
            rate = any(x in msg.lower() for x in ("rate limit", "rate limited", "too many"))
            if rate and attempt < 4:
                await asyncio.sleep(2 ** attempt)
                continue
            raise PWApiError(msg)

        raise PWApiError(last_err or "PW API failed")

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

    async def get_nation(self, api_key: str, nation_id: int) -> dict | None:
        query = """
        query($id: [Int]) {
          nations(id: $id, first: 1) {
            data {
              id
              nation_name
              leader_name
              score
              color
              alliance_id
              alliance_position
              alliance { id name }
              cities {
                id
                name
                infrastructure
                land
                powered
              }
              soldiers
              tanks
              aircraft
              ships
              missiles
              nukes
              spies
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
              offensive_wars {
                id turns_left naval_blockade att_id def_id
                defender { id nation_name alliance_id }
              }
              defensive_wars {
                id turns_left naval_blockade att_id def_id
                attacker { id nation_name alliance_id }
              }
            }
          }
        }
        """
        data = await self._query(api_key, query, {"id": [nation_id]})
        nations = (data.get("nations") or {}).get("data") or []
        return nations[0] if nations else None

    async def get_nation_by_name(self, api_key: str, nation_name: str) -> dict | None:
        query = """
        query($name: [String]) {
          nations(nation_name: $name, first: 1) {
            data {
              id
              nation_name
              leader_name
              score
              alliance_id
              alliance { name }
              soldiers tanks aircraft ships missiles nukes spies
            }
          }
        }
        """
        data = await self._query(api_key, query, {"name": [nation_name]})
        nations = (data.get("nations") or {}).get("data") or []
        return nations[0] if nations else None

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

    # ------------------------------------------------------------------
    # Wars
    # ------------------------------------------------------------------

    async def get_active_wars(self, api_key: str, alliance_id: int) -> list[dict]:
        key = f"wars:{alliance_id}"
        return await self._cached(key, 90, lambda: self._get_active_wars_uncached(api_key, alliance_id))

    async def _get_active_wars_uncached(self, api_key: str, alliance_id: int) -> list[dict]:
        war_fields = """
          id war_type turns_left att_id def_id
          att_resistance def_resistance att_points def_points naval_blockade
          attacker {
            id nation_name alliance_id alliance_position alliance { name }
            last_active soldiers tanks aircraft ships spies
            cities { id }
          }
          defender {
            id nation_name alliance_id alliance_position alliance { name }
            last_active soldiers tanks aircraft ships spies
            cities { id }
          }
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
            raise PWApiError(f"No data returned for alliance {alliance_id}")

        wars = []
        seen = set()
        for nation in alliances[0].get("nations") or []:
            pos = nation.get("alliance_position")
            for war in (nation.get("offensive_wars") or []):
                if (war.get("turns_left") or 0) <= 0 or war["id"] in seen:
                    continue
                seen.add(war["id"])
                war["_side"] = "offense"
                war["_our_position"] = pos
                wars.append(war)
            for war in (nation.get("defensive_wars") or []):
                if (war.get("turns_left") or 0) <= 0 or war["id"] in seen:
                    continue
                seen.add(war["id"])
                war["_side"] = "defense"
                war["_our_position"] = pos
                wars.append(war)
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
                last_active soldiers tanks aircraft ships spies
              }
              defender {
                id nation_name alliance_id alliance { name }
                last_active soldiers tanks aircraft ships spies
              }
            }
          }
        }
        """
        data = await self._query(api_key, query, {"id": [war_id]})
        wars = (data.get("wars") or {}).get("data") or []
        return wars[0] if wars else None
