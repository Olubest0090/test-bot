"""
Troubleshooting helpers: ask the API which fields a WarAttack has, and load one attack
with EVERY scalar field. Used by `/backfill debug:True` to find where the TEST server keeps
data (for example unit losses) that the normal query does not ask for.
"""

from __future__ import annotations

from utils import pw_warattacks
from utils.pw_api import PWApiError

INTROSPECTION_QUERY = (
    '{ __type(name: "WarAttack") { fields { name type { kind name '
    "ofType { kind name ofType { kind name } } } } } }"
)


def _kind(type_info: dict | None) -> str | None:
    """Kind of a field type after removing NON_NULL wrappers (LIST stays LIST)."""
    while type_info and type_info.get("kind") == "NON_NULL":
        type_info = type_info.get("ofType")
    return type_info.get("kind") if type_info else None


def scalar_fields(type_info: dict | None) -> list[str]:
    """Names of the plain value fields (numbers, text, enums) in an introspected type."""
    names = []
    for field in (type_info or {}).get("fields") or []:
        if _kind(field.get("type")) in ("SCALAR", "ENUM") and field.get("name"):
            names.append(field["name"])
    return names


async def fetch_warattack_fields(client, api_key: str) -> list[str]:
    data = await client._query(api_key, INTROSPECTION_QUERY)
    names = scalar_fields(data.get("__type"))
    if not names:
        raise PWApiError("The API did not return a field list for WarAttack (introspection may be off).")
    return names


async def fetch_attack_sample(client, api_key: str, war_id: int, fields: list[str], count: int = 1) -> list[dict]:
    """The newest `count` attacks of one war, with every field in `fields`."""
    ordered = pw_warattacks._STATE["ordered"]
    for _ in range(2):
        try:
            data = await client._query(api_key, pw_warattacks.build_query([war_id], fields, count, ordered))
            return ((data.get("warattacks") or {}).get("data")) or []
        except PWApiError as exc:
            if ordered and "orderby" in str(exc).lower():
                ordered = False
                continue
            raise
    return []
