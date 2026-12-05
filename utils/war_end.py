"""
War-end loot report (pure logic, no Discord imports).

When a war finishes the game records a VICTORY attack (what the winner looted
from the loser's nation) and an ALLIANCELOOT attack (what it looted from the
loser's alliance bank). Both carry `moneystolen` and a `loot_info` text that
lists the other resources.
"""

from __future__ import annotations

from typing import Callable, Iterable

from utils.attacks import LOOT_TYPES, enemy_and_ours


def _kind(attack: dict) -> str:
    return str(attack.get("type") or "").upper()


def _attack_id(attack: dict) -> int | None:
    try:
        return int(attack.get("id"))
    except (TypeError, ValueError):
        return None


def _money(attack: dict) -> float:
    for key in ("moneystolen", "money_stolen", "money_looted"):
        try:
            value = float(attack.get(key) or 0)
        except (TypeError, ValueError):
            continue
        if value:
            return value
    return 0.0


def loot_attacks(attacks: Iterable[dict], *, seen_ids: set[int]) -> list[dict]:
    """Not-yet-posted VICTORY / ALLIANCELOOT attacks, VICTORY first."""
    out = []
    for attack in attacks:
        attack_id = _attack_id(attack)
        if attack_id is None or attack_id in seen_ids or _kind(attack) not in LOOT_TYPES:
            continue
        out.append(attack)
    out.sort(key=lambda a: (0 if _kind(a) == "VICTORY" else 1, _attack_id(a)))
    return out


def describe_war_end(
    war: dict, loot: list[dict], nation_url: Callable[[object], str]
) -> tuple[str, list[str], bool | None]:
    """(title, lines, we_won) for a finished war. we_won is None if the winner is unknown."""
    attacker = war.get("attacker") or {}
    defender = war.get("defender") or {}
    nations = {str(attacker.get("id")): attacker, str(defender.get("id")): defender}
    _enemy, ours = enemy_and_ours(war)

    source = next((a for a in loot if _kind(a) == "VICTORY"), loot[0] if loot else {})
    winner_id = str(source.get("victor") or source.get("att_id"))
    winner = nations.get(winner_id)
    loser = next((n for key, n in nations.items() if key != winner_id), None) if winner else None

    def link(n: dict) -> str:
        return f"[{n.get('nation_name', '?')}]({nation_url(n.get('id'))})"

    def ally(n: dict) -> str:
        return (n.get("alliance") or {}).get("name") or "No alliance"

    lines: list[str] = []
    if winner and loser:
        lines.append(f"{link(winner)} (**{ally(winner)}**) beat {link(loser)} (**{ally(loser)}**)")

    total = 0.0
    for attack in loot:
        money = _money(attack)
        total += money
        if _kind(attack) == "VICTORY":
            head = f"**Looted from {loser.get('nation_name', 'the loser') if loser else 'the loser'}:**"
        else:
            head = f"**Looted from {ally(loser) if loser else 'their alliance'} (alliance bank):**"
        lines.append(f"{head} {f'${money:,.0f}' if money > 0 else 'no cash recorded'}")
        info = str(attack.get("loot_info") or "").strip()
        if info:
            lines.append(f"Details: {info[:700]}")
    if len(loot) > 1 and total > 0:
        lines.append(f"**Total cash looted:** ${total:,.0f}")

    we_won = None if not winner else str(winner.get("id")) == str(ours.get("id"))
    return "🏁 War over — loot report", lines, we_won
