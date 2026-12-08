"""
Fetch the members of one alliance with the fields /find enemy ranks on.

Kept outside utils/pw_api.py (same pattern as utils/pw_attacks.py). If the TEST
schema rejects an optional field the query falls back to a smaller one.
"""

from __future__ import annotations

TARGET_FULL = """
  id nation_name leader_name alliance_id alliance_position score
  soldiers tanks aircraft ships
  last_active vacation_mode_turns beige_turns
  cities { id infrastructure }
  defensive_wars { id turns_left }
"""

TARGET_CORE = """
  id nation_name leader_name alliance_id alliance_position score
  soldiers tanks aircraft ships
  last_active vacation_mode_turns
  cities { id infrastructure }
"""


def build_query(fields: str) -> str:
    return (
        "query($id: [Int]) { alliances(id: $id, first: 1) { data { id name score nations { "
        + fields
        + " } } } }"
    )


async def fetch_alliance_targets(client, api_key: str, alliance_id: int) -> dict | None:
    """The alliance (id, name, score, nations[...]) or None when it does not exist.

    Cached for 60 seconds so repeated /find enemy calls do not hit the API.
    """
    alliance_id = int(alliance_id)

    async def _fetch() -> dict | None:
        data = await client._query_ladder(
            api_key, [build_query(TARGET_FULL), build_query(TARGET_CORE)], {"id": [alliance_id]}
        )
        rows = (data.get("alliances") or {}).get("data") or []
        return rows[0] if rows else None

    return await client._cached(f"targets:{alliance_id}", 60, _fetch)
