"""
Battle odds estimates, ported from the Evergreen bot (wiki formulas).

IMPORTANT: these are ESTIMATES. They assume the standard published combat
formulas, fully-armed soldiers and no other modifiers (fortify, policies,
projects, blockade, casualties from earlier attacks). The TEST server may
differ. Never present these numbers as guaranteed outcomes.

A battle is 3 rounds. Each side's round roll is value * U(ROLL_MIN, 1.0).
The number of rounds the attacker wins decides the result.
"""

from __future__ import annotations

from dataclasses import dataclass

ROLL_MIN = 0.40  # lower bound of the random roll (40%)

MAP_COST = {"ground": 3, "air": 4, "naval": 4, "missile": 8, "nuke": 12}


@dataclass
class Force:
    soldiers: int = 0
    tanks: int = 0
    aircraft: int = 0
    ships: int = 0
    munitions: bool = True


def force_from_nation(n: dict) -> Force:
    def i(k):
        try:
            return int(n.get(k) or 0)
        except (TypeError, ValueError):
            return 0
    return Force(soldiers=i("soldiers"), tanks=i("tanks"), aircraft=i("aircraft"), ships=i("ships"))


def air_value(f: Force) -> float:
    return f.aircraft * 3.0


def naval_value(f: Force) -> float:
    return f.ships * 4.0


def ground_value(f: Force, enemy_has_air_superiority: bool = False) -> float:
    tank_mult = 20.0 if enemy_has_air_superiority else 40.0
    soldier_mult = 1.75 if f.munitions else 1.0
    return f.soldiers * soldier_mult + f.tanks * tank_mult


def _round_win_prob_ge1(r: float) -> float:
    """Exact P(r*u1 > u2) for u1,u2 ~ U(ROLL_MIN,1), r >= 1."""
    a = ROLL_MIN
    w = 1.0 - a
    if r >= 1.0 / a:
        return 1.0
    u0 = 1.0 / r
    part = (r * (u0 ** 2 - a ** 2) / 2.0 - a * (u0 - a)) / w
    return (part + (1.0 - u0)) / w


def round_win_prob(att_v: float, def_v: float) -> float:
    if att_v <= 0:
        return 0.0
    if def_v <= 0:
        return 1.0
    r = att_v / def_v
    if r < 1.0:
        return 1.0 - _round_win_prob_ge1(1.0 / r)
    return _round_win_prob_ge1(r)


def outcome_distribution(att_v: float, def_v: float) -> list[float]:
    """[P(utter failure), P(pyrrhic), P(moderate), P(immense)]; sums to 1."""
    p = round_win_prob(att_v, def_v)
    q = 1.0 - p
    return [q ** 3, 3 * p * q * q, 3 * p * p * q, p ** 3]


def odds(att_v: float, def_v: float) -> dict:
    if att_v <= 0 and def_v <= 0:
        return {"immense_pct": 0.0, "win_pct": 0.0, "fail_pct": 100.0}
    d = outcome_distribution(max(att_v, 0.01), max(def_v, 0.01))
    return {
        "immense_pct": d[3] * 100,
        "win_pct": (d[1] + d[2] + d[3]) * 100,
        "fail_pct": d[0] * 100,
    }


def simulate_air(att: Force, deff: Force) -> dict:
    return {"type": "air", "map_cost": MAP_COST["air"], **odds(air_value(att), air_value(deff))}


def simulate_naval(att: Force, deff: Force) -> dict:
    return {"type": "naval", "map_cost": MAP_COST["naval"], **odds(naval_value(att), naval_value(deff))}


def simulate_ground(att: Force, deff: Force, *, att_has_air_sup: bool = False,
                    def_has_air_sup: bool = False) -> dict:
    av = ground_value(att, enemy_has_air_superiority=def_has_air_sup)
    dv = ground_value(deff, enemy_has_air_superiority=att_has_air_sup)
    return {"type": "ground", "map_cost": MAP_COST["ground"], **odds(av, dv)}


def ratio_label(att_v: float, def_v: float) -> str:
    if def_v <= 0:
        return "no opposition"
    r = att_v / def_v
    if r >= 1.5:
        return "strong edge"
    if r >= 1.15:
        return "favored"
    if r >= 0.9:
        return "close"
    if r >= 0.7:
        return "uphill"
    return "unfavorable"
