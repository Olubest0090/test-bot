"""
Coalition input for /stats_war: who is on one side of the wars being counted.

Accepted, separated by commas:
  *  (or "all")                      everyone
  an alliance link / alliance ID     https://test.politicsandwar.com/alliance/id=123, 123, aa:123
  a nation link / nation ID          https://test.politicsandwar.com/nation/id=456, n:456
  a name                             tried as an alliance name first, then as a nation name
A bare number is read as an ALLIANCE id; write n:456 for a nation.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Awaitable, Callable

_ALLIANCE_URL = re.compile(r"alliance/(?:id=)?(\d+)", re.I)
_NATION_URL = re.compile(r"nation/(?:id=)?(\d+)", re.I)
_PREFIXED = re.compile(r"^(aa|alliance|a|n|nation)\s*:\s*(\d+)$", re.I)
_EVERYONE = {"*", "all", "everyone"}


@dataclass
class Coalition:
    everyone: bool = False
    alliances: set[int] = field(default_factory=set)
    nations: set[int] = field(default_factory=set)
    names: list[str] = field(default_factory=list)   # not resolved to an id yet

    @property
    def is_empty(self) -> bool:
        return not (self.everyone or self.alliances or self.nations or self.names)

    def matches(self, nation_id: int, alliance_id: int) -> bool:
        if self.everyone:
            return True
        if nation_id and nation_id in self.nations:
            return True
        return bool(alliance_id) and alliance_id in self.alliances

    def label(self) -> str:
        if self.everyone:
            return "Everyone"
        parts = [f"AA {i}" for i in sorted(self.alliances)] + [f"nation {i}" for i in sorted(self.nations)]
        return ", ".join(parts[:3]) + (f" +{len(parts) - 3} more" if len(parts) > 3 else "") or "Nobody"


def parse_coalition(text: str | None) -> Coalition:
    result = Coalition()
    for raw in re.split(r"[,\n]+", text or ""):
        token = raw.strip().strip("<>").strip()
        if not token:
            continue
        if token.lower() in _EVERYONE:
            result.everyone = True
            continue
        m = _PREFIXED.match(token)
        if m:
            (result.nations if m.group(1).lower() in ("n", "nation") else result.alliances).add(int(m.group(2)))
            continue
        m = _ALLIANCE_URL.search(token)
        if m:
            result.alliances.add(int(m.group(1)))
            continue
        m = _NATION_URL.search(token)
        if m:
            result.nations.add(int(m.group(1)))
            continue
        if token.isdigit():
            result.alliances.add(int(token))
            continue
        result.names.append(token)
    return result


Lookup = Callable[[str], Awaitable[int | None]]


async def resolve_names(coalition: Coalition, find_alliance: Lookup, find_nation: Lookup) -> Coalition:
    """Turn names into ids (alliance first, then nation). Raises ValueError listing unknown names."""
    missing = []
    for name in coalition.names:
        alliance_id = await find_alliance(name)
        if alliance_id:
            coalition.alliances.add(int(alliance_id))
            continue
        nation_id = await find_nation(name)
        if nation_id:
            coalition.nations.add(int(nation_id))
            continue
        missing.append(name)
    if missing:
        raise ValueError("Could not find: " + ", ".join(f"`{m}`" for m in missing))
    coalition.names = []
    return coalition


def war_filters(c1: Coalition, c2: Coalition) -> tuple[set[int], set[int]]:
    """(alliance ids, nation ids) to ask the API about.

    Every counted war has a member of coalition 1 on one side and a member of coalition 2 on the other,
    so asking for the wars of EITHER side is enough. The first side that is not "everyone" is used;
    two open sides mean no filter (all wars).
    """
    for coalition in (c1, c2):
        if not (coalition.everyone or coalition.is_empty):
            return set(coalition.alliances), set(coalition.nations)
    return set(), set()
