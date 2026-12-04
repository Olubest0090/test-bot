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


def _losses(attack: dict, kind: str) -> tuple[list[str], list[str]]:
    """(attacker losses, defender losses) as readable strings."""
    a1, a2 = int(_num(attack.get("attcas1"))), int(_num(attack.get("attcas2")))
    d1, d2 = int(_num(attack.get("defcas1"))), int(_num(attack.get("defcas2")))
    attacker_lost: list[str] = []
    defender_lost: list[str] = []
    if kind == "GROUND":
        pairs = (
            (a1, "soldiers", attacker_lost),
            (a2, "tanks", attacker_lost),
            (d1, "soldiers", defender_lost),
            (d2, "tanks", defender_lost),
        )
    elif kind.startswith("AIR"):
        extra = {"AIRVTANKS": "tanks", "AIRVSOLDIERS": "soldiers", "AIRVSHIPS": "ships"}.get(kind)
        pairs = [(a1, "aircraft", attacker_lost), (d1, "aircraft", defender_lost)]
        if extra:
            pairs.append((d2, extra, defender_lost))
    elif kind.startswith("NAVAL"):
        pairs = ((a1, "ships", attacker_lost), (d1, "ships", defender_lost))
    else:
        pairs = ()
    for amount, unit, bucket in pairs:
        if amount:
            bucket.append(f"{amount:,} {unit}")
    return attacker_lost, defender_lost


def describe_attack(
    war: dict, attack: dict, nation_url: Callable[[object], str]
) -> tuple[str, list[str], bool]:
    """(title, description lines, is_our_attack) for one attack."""
    attacker = war.get("attacker") or {}
    defender = war.get("defender") or {}
    if str(attack.get("att_id")) == str(attacker.get("id")):
        actor, target = attacker, defender
    else:
        actor, target = defender, attacker
    _, our_nation = enemy_and_ours(war)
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
        attacker_lost, defender_lost = _losses(attack, kind)
        if attacker_lost:
            lines.append("**Attacker lost:** " + ", ".join(attacker_lost))
        if defender_lost:
            lines.append("**Defender lost:** " + ", ".join(defender_lost))
        infra = _num(attack.get("infradestroyed"))
        if infra:
            lines.append(f"**Infra destroyed:** {infra:,.2f}")

    when = parse_attack_time(attack.get("date"))
    if when:
        lines.append(f"_Time: {when.strftime('%H:%M UTC')}_")
    return title, lines, ours
