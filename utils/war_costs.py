"""
War cost maths for /stats_war (pure: no Discord, no network, so it is unit-testable).

Modelled on Locutus (AttackCost, WarCostMode, WarCostStat). For every attack each SIDE has a loss:
  * units lost x unit price,
  * infrastructure destroyed (+ money destroyed by airstrikes) - defender only,
  * fuel and munitions used,
  * loot: counted as a LOSS for the one robbed and as a negative loss (a gain) for the looter.
Everything is converted to money with PRICES. Building losses are not priced (the API only gives a
count, not which buildings).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Iterable, NamedTuple

from utils.attacks import parse_attack_time
from utils.coalitions import Coalition

RESOURCES = ("money", "food", "coal", "oil", "uranium", "iron", "bauxite", "lead",
             "gasoline", "munitions", "steel", "aluminum")
UNITS = ("soldiers", "tanks", "aircraft", "ships", "missiles", "nukes")

# Unit prices (same as the game; Locutus MilitaryUnit).
UNIT_COSTS = {
    "soldiers": {"money": 5},
    "tanks": {"money": 60, "steel": 0.5},
    "aircraft": {"money": 4000, "aluminum": 10},
    "ships": {"money": 50_000, "steel": 30},
    "missiles": {"money": 150_000, "aluminum": 150, "gasoline": 100, "munitions": 100},
    "nukes": {"money": 1_750_000, "aluminum": 1000, "gasoline": 500, "uranium": 500},
}

# Money value of one unit of each resource. These are rough defaults, NOT live market prices:
# edit them here if the test server's market is very different.
PRICES = {
    "money": 1.0, "food": 100.0, "coal": 3300.0, "oil": 3200.0, "uranium": 2900.0, "iron": 3300.0,
    "bauxite": 3200.0, "lead": 3300.0, "gasoline": 3500.0, "munitions": 3500.0,
    "steel": 5200.0, "aluminum": 4700.0,
}


@dataclass(frozen=True)
class Exclusions:
    units: bool = False
    infra: bool = False
    consumption: bool = False
    loot: bool = False


def _num(value: object) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _int_id(value: object) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


# ---------------------------------------------------------------- losses of one side in one attack

def unit_losses(attack: dict, is_attacker: bool) -> dict[str, int]:
    """Units lost by the attacker or the defender of this attack."""
    prefix = "att" if is_attacker else "def"
    keys = [f"{prefix}_{unit}_lost" for unit in UNITS]
    if any(attack.get(key) is not None for key in keys):
        return {unit: int(_num(attack.get(f"{prefix}_{unit}_lost"))) for unit in UNITS}
    # Older field names: attcas1/2 and defcas1/2, meaning depends on the attack type.
    kind = str(attack.get("type") or "").upper()
    first = int(_num(attack.get("attcas1" if is_attacker else "defcas1")))
    second = int(_num(attack.get("attcas2" if is_attacker else "defcas2")))
    if kind == "GROUND":
        return {"soldiers": first, "tanks": second}
    if kind.startswith("AIR"):
        return {"aircraft": first}
    if kind.startswith("NAVAL"):
        return {"ships": first}
    return {}


@dataclass
class Loss:
    units: dict[str, int] = field(default_factory=dict)
    unit_cost: dict[str, float] = field(default_factory=dict)
    infra: float = 0.0
    consumption: dict[str, float] = field(default_factory=dict)
    loot: dict[str, float] = field(default_factory=dict)

    def resources(self) -> dict[str, float]:
        out: dict[str, float] = {}
        for part in (self.unit_cost, self.consumption, self.loot):
            for res, amount in part.items():
                out[res] = out.get(res, 0.0) + amount
        if self.infra:
            out["money"] = out.get("money", 0.0) + self.infra
        return out

    def converted(self) -> float:
        return converted_total(self.resources())


def converted_total(resources: dict[str, float]) -> float:
    return sum(amount * PRICES.get(res, 0.0) for res, amount in resources.items())


def side_loss(attack: dict, is_attacker: bool, excl: Exclusions = Exclusions(), include_loot: bool = True) -> Loss:
    loss = Loss()
    if not excl.units:
        loss.units = {u: n for u, n in unit_losses(attack, is_attacker).items() if n}
        for unit, count in loss.units.items():
            for res, per_unit in UNIT_COSTS[unit].items():
                loss.unit_cost[res] = loss.unit_cost.get(res, 0.0) + per_unit * count
    if not is_attacker and not excl.infra:
        loss.infra = _num(attack.get("infra_destroyed_value")) + _num(attack.get("money_destroyed"))
    if not excl.consumption:
        prefix = "att" if is_attacker else "def"
        gas, mun = _num(attack.get(f"{prefix}_gas_used")), _num(attack.get(f"{prefix}_mun_used"))
        if gas:
            loss.consumption["gasoline"] = gas
        if mun:
            loss.consumption["munitions"] = mun
    if include_loot and not excl.loot:
        sign = -1.0 if is_attacker else 1.0
        for res in RESOURCES:
            amount = _num(attack.get(f"{res}_looted"))
            if res == "money":
                amount = max(amount, _num(attack.get("money_stolen")))
            if amount:
                loss.loot[res] = sign * amount
    return loss


# ---------------------------------------------------------------- stats (what is ranked)

STAT_UNITS = {"SOLDIER": "soldiers", "TANK": "tanks", "AIRCRAFT": "aircraft",
              "SHIP": "ships", "MISSILE": "missiles", "NUKE": "nukes"}
STAT_ATTACKS = {
    "GROUND": {"GROUND"}, "VICTORY": {"VICTORY"}, "FORTIFY": {"FORTIFY"}, "A_LOOT": {"ALLIANCELOOT"},
    "AIRSTRIKE_INFRA": {"AIRVINFRA"}, "AIRSTRIKE_SOLDIER": {"AIRVSOLDIERS"}, "AIRSTRIKE_TANK": {"AIRVTANKS"},
    "AIRSTRIKE_MONEY": {"AIRVMONEY"}, "AIRSTRIKE_SHIP": {"AIRVSHIPS"}, "AIRSTRIKE_AIRCRAFT": {"AIRVAIR"},
    "NAVAL_SHIP": {"NAVAL"}, "NAVAL_AIR": {"NAVALVAIR"}, "NAVAL_GROUND": {"NAVALVGROUND"},
    "NAVAL_INFRA": {"NAVALVINFRA"}, "PEACE": {"PEACE"},
    "MISSILE_ATTACK": {"MISSILE", "MISSILEFAIL"}, "NUKE_ATTACK": {"NUKE", "NUKEFAIL"},
    "PROJECTILE_ATTACK": {"MISSILE", "MISSILEFAIL", "NUKE", "NUKEFAIL"},
}
STAT_RESOURCES = {res.upper(): res for res in RESOURCES}
STATS = ("WAR_VALUE", *STAT_UNITS, *STAT_ATTACKS, *STAT_RESOURCES)


def parse_stat(text: str | None) -> str:
    """WAR_VALUE for blank; otherwise a valid stat name (case-insensitive) or ValueError."""
    value = (text or "").strip().upper().replace(" ", "_").replace("-", "_")
    if not value:
        return "WAR_VALUE"
    if value in STATS:
        return value
    raise ValueError(f"Unknown stat `{text}`. Options: " + ", ".join(s.lower() for s in STATS))


def stat_value(stat: str, is_attacker: bool, attack: dict, excl: Exclusions = Exclusions(),
               include_loot: bool = True) -> float:
    """The stat for ONE side of ONE attack (the side that is the attack's attacker or defender)."""
    if stat in STAT_UNITS:
        return float(unit_losses(attack, is_attacker).get(STAT_UNITS[stat], 0))
    if stat in STAT_ATTACKS:
        if str(attack.get("type") or "").upper() not in STAT_ATTACKS[stat]:
            return 0.0
        return 0.0 if is_attacker else 1.0      # counted for the side that is on the receiving end
    loss = side_loss(attack, is_attacker, excl, include_loot)
    if stat == "WAR_VALUE":
        return loss.converted()
    return loss.resources().get(STAT_RESOURCES[stat], 0.0)


# ---------------------------------------------------------------- modes (how dealt / received combine)

class Mode(NamedTuple):
    include_dealt: bool
    include_received: bool
    add_dealt: bool
    add_received: bool
    include_def_attacks: bool
    include_off_attacks: bool


MODES: dict[str, Mode] = {
    "DEALT": Mode(True, False, True, False, True, True),
    "DEALT_NO_SUBTRACT_LOOT": Mode(True, False, True, False, True, True),
    "NET_DEALT": Mode(True, True, True, False, True, True),
    "PROFIT": Mode(False, True, False, False, True, True),
    "LOSSES": Mode(False, True, False, True, True, True),
    "NET_LOSSES": Mode(True, True, False, True, True, True),
    "ATTACKER_DEALT": Mode(True, False, True, False, False, True),
    "DEFENDER_DEALT": Mode(True, False, True, False, True, False),
    "ATTACKER_LOSSES": Mode(False, True, False, True, False, True),
    "DEFENDER_LOSSES": Mode(False, True, False, True, True, False),
    "ATTACKER_NET_DEALT": Mode(True, True, True, False, False, True),
    "DEFENDER_NET_DEALT": Mode(True, True, True, False, True, False),
    "ATTACKER_NET_LOSSES": Mode(True, True, False, True, False, True),
    "DEFENDER_NET_LOSSES": Mode(True, True, False, True, True, False),
    "ATTACKER_PROFIT": Mode(False, True, False, False, False, True),
    "DEFENDER_PROFIT": Mode(False, True, False, False, True, False),
}
MODE_HELP = {
    "DEALT": "damage dealt to the enemy",
    "DEALT_NO_SUBTRACT_LOOT": "damage dealt, without taking loot gained off your own side",
    "NET_DEALT": "damage dealt minus damage received",
    "PROFIT": "gains (negative of own losses, so loot counts as profit)",
    "LOSSES": "losses taken",
    "NET_LOSSES": "losses taken minus damage dealt",
}


def parse_mode(text: str | None) -> str:
    value = (text or "DEALT").strip().upper().replace(" ", "_").replace("-", "_")
    if value not in MODES:
        raise ValueError(f"Unknown type `{text}`. Options: " + ", ".join(m.lower() for m in MODES))
    return value


def combine(mode: Mode, dealt: float, received: float) -> float:
    """Locutus WarCostMode.getUncheckedAttackFunc: `dealt` is the enemy's loss, `received` is our own."""
    if mode.include_dealt:
        if mode.include_received:
            if mode.add_dealt:
                return dealt + received if mode.add_received else dealt - received
            return received - dealt if mode.add_received else -dealt - received
        return dealt if mode.add_dealt else -dealt
    if mode.include_received:
        return received if mode.add_received else -received
    return 0.0


def mode_includes_attack(mode: Mode, war: dict, attack: dict) -> bool:
    """ATTACKER_* / DEFENDER_* modes only count attacks made by that side of the war."""
    if _int_id(attack.get("att_id")) == war["att_id"]:
        return mode.include_off_attacks
    if _int_id(attack.get("att_id")) == war["def_id"]:
        return mode.include_def_attacks
    return True


# ---------------------------------------------------------------- wars and attacks in scope

def select_wars(wars: Iterable[dict], c1: Coalition, c2: Coalition, *,
                only_off_wars: bool = False, only_def_wars: bool = False) -> list[tuple[dict, bool]]:
    """[(war, primary)] where `primary` means the war's attacker is in coalition 1 (so coalition 1 declared)."""
    c2_everyone = c2.everyone or c2.is_empty
    picked = []
    for war in wars:
        att_in_1 = c1.matches(war["att_id"], war["att_aa"])
        def_in_1 = c1.matches(war["def_id"], war["def_aa"])
        att_in_2 = c2_everyone or c2.matches(war["att_id"], war["att_aa"])
        def_in_2 = c2_everyone or c2.matches(war["def_id"], war["def_aa"])
        primary = att_in_1 and def_in_2
        secondary = def_in_1 and att_in_2
        if not (primary or secondary):
            continue
        if only_off_wars and not primary:
            continue
        if only_def_wars and primary:
            continue
        picked.append((war, primary))
    return picked


def in_window(attack: dict, start: datetime, end: datetime) -> bool:
    when = parse_attack_time(attack.get("date"))
    return when is not None and start <= when <= end


def _side_is_attack_attacker(war: dict, war_attacker_side: bool, attack: dict) -> bool:
    nation = war["att_id"] if war_attacker_side else war["def_id"]
    attacker = _int_id(attack.get("att_id"))
    if nation and nation == attacker:
        return True
    if nation and nation == _int_id(attack.get("def_id")):
        return False
    return war_attacker_side


# ---------------------------------------------------------------- ranking (/stats_war warcostranking)

class RankRow(NamedTuple):
    entity_id: int
    name: str
    value: float


def rank_costs(wars: Iterable[dict], attacks_by_war: dict[int, list[dict]], c1: Coalition, c2: Coalition,
               start: datetime, end: datetime, *, mode_name: str = "DEALT", stat: str = "WAR_VALUE",
               excl: Exclusions = Exclusions(), only_rank_c1: bool = False, group_by_alliance: bool = False,
               only_off_wars: bool = False, only_def_wars: bool = False) -> list[RankRow]:
    mode = MODES[mode_name]
    values: dict[int, float] = {}
    names: dict[int, str] = {}

    for war, primary in select_wars(wars, c1, c2, only_off_wars=only_off_wars, only_def_wars=only_def_wars):
        sides = [primary] if only_rank_c1 else [True, False]
        for attack in attacks_by_war.get(war["id"], []):
            if not in_window(attack, start, end):
                continue
            if not mode_includes_attack(mode, war, attack):
                continue
            for war_attacker_side in sides:
                if group_by_alliance:
                    entity = war["att_aa"] if war_attacker_side else war["def_aa"]
                    label = war["att_aa_name"] if war_attacker_side else war["def_aa_name"]
                    label = label or f"Alliance {entity}"
                else:
                    entity = war["att_id"] if war_attacker_side else war["def_id"]
                    label = war["att_name"] if war_attacker_side else war["def_name"]
                if not entity:
                    continue

                def value_of(side_is_war_attacker: bool) -> float:
                    is_att = _side_is_attack_attacker(war, side_is_war_attacker, attack)
                    include_loot = not (mode_name == "DEALT_NO_SUBTRACT_LOOT" and is_att)
                    return stat_value(stat, is_att, attack, excl, include_loot)

                received = value_of(war_attacker_side)
                dealt = value_of(not war_attacker_side)
                values[entity] = values.get(entity, 0.0) + combine(mode, dealt, received)
                names.setdefault(entity, label or f"#{entity}")

    rows = [RankRow(entity, names[entity], value) for entity, value in values.items()]
    rows.sort(key=lambda r: (-r.value, r.name.lower()))
    return rows


# ---------------------------------------------------------------- coalition totals (/stats_war warscost)

@dataclass
class SideCost:
    nations: set[int] = field(default_factory=set)
    units: dict[str, int] = field(default_factory=dict)
    unit_cost: dict[str, float] = field(default_factory=dict)
    infra: float = 0.0
    consumption: dict[str, float] = field(default_factory=dict)
    loot: dict[str, float] = field(default_factory=dict)
    victories: set[int] = field(default_factory=set)

    def add(self, loss: Loss) -> None:
        for unit, n in loss.units.items():
            self.units[unit] = self.units.get(unit, 0) + n
        for target, source in ((self.unit_cost, loss.unit_cost), (self.consumption, loss.consumption),
                               (self.loot, loss.loot)):
            for res, amount in source.items():
                target[res] = target.get(res, 0.0) + amount
        self.infra += loss.infra

    def total_resources(self) -> dict[str, float]:
        out: dict[str, float] = {}
        for part in (self.unit_cost, self.consumption, self.loot):
            for res, amount in part.items():
                out[res] = out.get(res, 0.0) + amount
        if self.infra:
            out["money"] = out.get("money", 0.0) + self.infra
        return out

    def converted(self) -> float:
        return converted_total(self.total_resources())


@dataclass
class CoalitionCost:
    side1: SideCost = field(default_factory=SideCost)
    side2: SideCost = field(default_factory=SideCost)
    war_ids: set[int] = field(default_factory=set)
    attacks: int = 0


def coalition_cost(wars: Iterable[dict], attacks_by_war: dict[int, list[dict]], c1: Coalition, c2: Coalition,
                   start: datetime, end: datetime, excl: Exclusions = Exclusions(), *,
                   only_off_wars: bool = False, only_def_wars: bool = False,
                   only_off_attacks: bool = False, only_def_attacks: bool = False) -> CoalitionCost:
    result = CoalitionCost()
    for war, primary in select_wars(wars, c1, c2, only_off_wars=only_off_wars, only_def_wars=only_def_wars):
        n1 = war["att_id"] if primary else war["def_id"]
        n2 = war["def_id"] if primary else war["att_id"]
        for attack in attacks_by_war.get(war["id"], []):
            if not in_window(attack, start, end):
                continue
            c1_is_attacker = _side_is_attack_attacker(war, primary, attack)
            if only_off_attacks and not c1_is_attacker:
                continue
            if only_def_attacks and c1_is_attacker:
                continue
            result.side1.add(side_loss(attack, c1_is_attacker, excl))
            result.side2.add(side_loss(attack, not c1_is_attacker, excl))
            result.side1.nations.add(n1)
            result.side2.nations.add(n2)
            result.war_ids.add(war["id"])
            result.attacks += 1
            if str(attack.get("type") or "").upper() == "VICTORY":
                (result.side1 if c1_is_attacker else result.side2).victories.add(war["id"])
    return result


# ---------------------------------------------------------------- text

def fmt_num(value: float) -> str:
    sign = "-" if value < 0 else ""
    v = abs(value)
    for limit, suffix in ((1e12, "t"), (1e9, "b"), (1e6, "m"), (1e3, "k")):
        if v >= limit:
            return f"{sign}{v / limit:,.2f}{suffix}"
    return f"{sign}{v:,.0f}"


def fmt_resources(resources: dict[str, float]) -> str:
    parts = [f"{res}: {fmt_num(amount)}" for res, amount in sorted(resources.items(), key=lambda kv: -abs(kv[1]))
             if amount]
    return "\n".join(parts) if parts else "none"


def format_side(label: str, side: SideCost) -> str:
    """One coalition's losses, like Locutus AttackCost.toString."""
    units = ", ".join(f"{u}: {n:,}" for u, n in side.units.items() if n) or "none"
    return "\n".join([
        f"**{label} losses** ({len(side.nations)} nations)",
        f"Units: `{units}`",
        f"Infra: `${fmt_num(side.infra)}`",
        f"Consumption: ```{fmt_resources(side.consumption)}```Loot (net, negative = gained): ```{fmt_resources(side.loot)}```"
        f"Total: ```{fmt_resources(side.total_resources())}```",
        f"Converted total: `${fmt_num(side.converted())}`",
    ])


def format_ranking(rows: list[RankRow], stat: str, limit: int = 15) -> str:
    money = stat == "WAR_VALUE" or stat == "MONEY"
    lines = []
    for i, row in enumerate(rows[:limit], 1):
        value = f"${fmt_num(row.value)}" if money else fmt_num(row.value)
        lines.append(f"{i:>2}. {row.name[:28]:<28} {value}")
    return "\n".join(lines)
