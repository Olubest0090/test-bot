"""
Live war-room attack feed: pure helpers (no Discord imports, so they are unit-testable).

The cog loads attacks from the API, asks `fresh_attacks` which ones are new,
formats them with `describe_attack`, and records them with utils/attack_state.py.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Callable, Iterable

MAX_ATTACK_AGE = timedelta(minutes=30)
MAX_EMBEDS_PER_MESSAGE = 10

ATTACK_LABELS = {
    "GROUND": "⚔️ Ground Attack",
    "AIRVAIR": "✈️ Airstrike (Aircraft)",
    "AIRVINFRA": "✈️ Airstrike (Infrastructure)",
    "AIRVMONEY": "✈️ Airstrike (Money)",
    "AIRVSHIPS": "✈️ Airstrike (Ships)",
    "AIRVSOLDIERS": "✈️ Airstrike (Soldiers)",
    "AIRVTANKS": "✈️ Airstrike (Tanks)",
    "NAVAL": "🚢 Naval Attack",
    "NAVALVINFRA": "🚢 Naval Attack (Infrastructure)",
    "NAVALVAIR": "🚢 Naval Attack (Aircraft)",
    "NAVALVGROUND": "🚢 Naval Attack (Ground)",
    "NAVALVSHIPS": "🚢 Naval Attack (Ships)",
    "MISSILE": "🚀 Missile Strike",
    "MISSILEFAIL": "🚀 Missile Strike (Failed)",
    "NUKE": "☢️ Nuclear Strike",
    "NUKEFAIL": "☢️ Nuclear Strike (Failed)",
    "FORTIFY": "🛡️ Fortify",
    "PEACE": "🕊️ Peace Offer",
    "VICTORY": "🏁 Victory",
    "ALLIANCELOOT": "💰 Alliance Loot",
}
SUCCESS_LABELS = {0: "Utter Failure", 1: "Pyrrhic Victory", 2: "Moderate Success", 3: "Immense Triumph"}
NON_COMBAT = {"FORTIFY", "PEACE"}
LOOT_TYPES = {"VICTORY", "ALLIANCELOOT"}


def parse_attack_time(value: object) -> datetime | None:
    """Timezone-aware UTC time, or None if the value is missing/unreadable.

    A timestamp without a timezone is read as UTC so comparisons never raise.
    """
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip().replace("Z", "+00:00").replace(" ", "T", 1)
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _attack_id(attack: dict) -> int | None:
    try:
        return int(attack.get("id"))
    except (TypeError, ValueError):
        return None


def fresh_attacks(
    attacks: Iterable[dict],
    *,
    now: datetime,
    seen_ids: set[int],
    max_age: timedelta = MAX_ATTACK_AGE,
) -> list[dict]:
    """Attacks not posted yet, oldest first. Old, unreadable or seen ones are dropped."""
    out = []
    for attack in attacks:
        attack_id = _attack_id(attack)
        when = parse_attack_time(attack.get("date"))
        if attack_id is None or when is None or attack_id in seen_ids:
            continue
        if now - when > max_age:
            continue
        out.append(attack)
    out.sort(key=lambda a: (parse_attack_time(a.get("date")), _attack_id(a)))
    return out


def enemy_and_ours(war: dict) -> tuple[dict, dict]:
    """(enemy nation, our nation) for a war entry tagged with `_side`."""
    attacker = war.get("attacker") or {}
    defender = war.get("defender") or {}
    return (attacker, defender) if war.get("_side") == "defense" else (defender, attacker)


def is_internal_war(war: dict, our_alliance_id: int | None) -> bool:
    """True when both sides are in our alliance (no enemy, so no war room)."""
    a = (war.get("attacker") or {}).get("alliance_id")
    d = (war.get("defender") or {}).get("alliance_id")
    return bool(our_alliance_id) and str(a) == str(our_alliance_id) and str(d) == str(our_alliance_id)


def _num(value: object) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


_UNIT_LOSS_KINDS = ("GROUND", "AIR", "NAVAL")
_CASUALTY_KEYS = ("attcas1", "attcas2", "defcas1", "defcas2")


def _fmt_units(pairs: list[tuple[int, str]]) -> str:
    parts = [f"{amount:,} {unit}" for amount, unit in pairs if amount]
    return ", ".join(parts) if parts else "no losses"


_LOSS_UNITS = ("soldiers", "tanks", "aircraft", "ships", "missiles", "nukes")


def _explicit_losses(attack: dict) -> tuple[list[tuple[int, str]], list[tuple[int, str]]] | None:
    """Per-unit losses from att_<unit>_lost / def_<unit>_lost, or None when the API gave none
    of those fields (a null value counts as "not given")."""
    keys = [f"{side}_{unit}_lost" for side in ("att", "def") for unit in _LOSS_UNITS]
    if all(attack.get(key) is None for key in keys):
        return None
    attacker = [(int(_num(attack.get(f"att_{unit}_lost"))), unit) for unit in _LOSS_UNITS]
    defender = [(int(_num(attack.get(f"def_{unit}_lost"))), unit) for unit in _LOSS_UNITS]
    return attacker, defender


def _losses(attack: dict, kind: str) -> tuple[str, str] | None:
    """(attacker losses, defender losses) as text, or None when the attack type has
    no unit losses or the API did not give casualty fields."""
    if not kind.startswith(_UNIT_LOSS_KINDS):
        return None
    explicit = _explicit_losses(attack)
    if explicit is not None:
        return _fmt_units(explicit[0]), _fmt_units(explicit[1])
    # A casualty field that is present but null means "not recorded", which is not the same as "no losses".
    if all(attack.get(key) is None for key in _CASUALTY_KEYS):
        return None
    a1, a2 = int(_num(attack.get("attcas1"))), int(_num(attack.get("attcas2")))
    d1, d2 = int(_num(attack.get("defcas1"))), int(_num(attack.get("defcas2")))
    if kind == "GROUND":
        tank_air_kills = int(_num(attack.get("aircraft_killed_by_tanks")))
        return (
            _fmt_units([(a1, "soldiers"), (a2, "tanks")]),
            _fmt_units([(d1, "soldiers"), (d2, "tanks"), (tank_air_kills, "aircraft")]),
        )
    if kind.startswith("AIR"):
        targeted = {"AIRVTANKS": "tanks", "AIRVSOLDIERS": "soldiers", "AIRVSHIPS": "ships"}.get(kind)
        defender = [(d1, "aircraft")]
        if targeted:
            defender.append((d2, targeted))
        return _fmt_units([(a1, "aircraft")]), _fmt_units(defender)
    return _fmt_units([(a1, "ships")]), _fmt_units([(d1, "ships")])  # NAVAL*


def military_text(nation: dict) -> str:
    """Current military of a nation, e.g. `12,300 💂 | 450 ⚙️ | 210 ✈️ | 30 🚢`."""
    parts = [
        f"{int(_num(nation.get('soldiers'))):,} 💂",
        f"{int(_num(nation.get('tanks'))):,} ⚙️",
        f"{int(_num(nation.get('aircraft'))):,} ✈️",
        f"{int(_num(nation.get('ships'))):,} 🚢",
    ]
    missiles, nukes = int(_num(nation.get("missiles"))), int(_num(nation.get("nukes")))
    if missiles:
        parts.append(f"{missiles:,} 🚀")
    if nukes:
        parts.append(f"{nukes:,} ☢️")
    return "`" + " | ".join(parts) + "`"


def describe_attack(
    war: dict,
    attack: dict,
    nation_url: Callable[[object], str],
    enemy_now: dict | None = None,
) -> tuple[str, list[str], bool]:
    """(title, description lines, is_our_attack) for one attack.

    `enemy_now` (optional) is the enemy nation's CURRENT data; when given, its
    total military is appended. The cog passes it for the newest attack only.
    """
    attacker = war.get("attacker") or {}
    defender = war.get("defender") or {}
    if str(attack.get("att_id")) == str(attacker.get("id")):
        actor, target = attacker, defender
    else:
        actor, target = defender, attacker
    enemy, our_nation = enemy_and_ours(war)
    ours = str(actor.get("id")) == str(our_nation.get("id"))

    def link(n: dict) -> str:
        return f"[{n.get('nation_name', '?')}]({nation_url(n.get('id'))})"

    def ally(n: dict) -> str:
        return (n.get("alliance") or {}).get("name") or "No alliance"

    kind = str(attack.get("type") or "Attack").upper()
    title = ATTACK_LABELS.get(kind, f"⚔️ {attack.get('type') or 'Attack'}")
    lines = [f"{link(actor)} (**{ally(actor)}**) → {link(target)} (**{ally(target)}**)"]

    money = _num(attack.get("moneystolen") or attack.get("money_stolen") or attack.get("money_looted"))
    loot_info = str(attack.get("loot_info") or "").strip()

    if kind in LOOT_TYPES:
        if money > 0:
            lines.append(f"**Loot:** ${money:,.0f}")
        if loot_info:
            lines.append(f"**Details:** {loot_info[:900]}")
    elif kind not in NON_COMBAT:
        success = attack.get("success")
        if isinstance(success, bool):
            lines.append(f"**Result:** {'Success' if success else 'Failure'}")
        elif success is not None:
            lines.append(f"**Result:** {SUCCESS_LABELS.get(success, success)}")
        if money > 0:
            lines.append(f"**Cash looted:** ${money:,.0f}")
        if loot_info:
            lines.append(f"**Details:** {loot_info[:500]}")

        losses = _losses(attack, kind)
        if losses:
            lines.append(f"**{actor.get('nation_name', 'Attacker')} lost:** {losses[0]}")
            lines.append(f"**{target.get('nation_name', 'Defender')} lost:** {losses[1]}")

        infra = _num(attack.get("infradestroyed"))
        if infra:
            lines.append(f"**Infra destroyed:** {infra:,.2f}")
        improvements = int(_num(attack.get("improvementslost")))
        if improvements:
            lines.append(f"**Improvements destroyed:** {improvements}")
        resistance = int(_num(attack.get("resistance_eliminated")))
        if resistance:
            lines.append(f"**Resistance removed:** {resistance}")

    if enemy_now:
        name = enemy_now.get("nation_name") or enemy.get("nation_name") or "Enemy"
        lines.append(f"**{name} military now:** {military_text(enemy_now)}")

    when = parse_attack_time(attack.get("date"))
    if when:
        lines.append(f"_Time: {when.strftime('%H:%M UTC')}_")
    return title, lines, ours
