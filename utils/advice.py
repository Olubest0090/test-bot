"""
/advise analysis (pure functions, no Discord / network).

Everything here is an ESTIMATE from public combat formulas plus the numbers
the API returns. It deliberately avoids promising outcomes.
"""

from __future__ import annotations

from utils import battle_sim as sim
from utils.counter_logic import MAX_DEFENSIVE_SLOTS, score_range
from utils.counter_logic import in_score_range
from utils.nations import (
    _int,
    _num,
    active_wars,
    free_offensive_slots,
    hours_since,
    in_vacation,
)


def war_between(a: dict, b: dict) -> dict | None:
    """An active war between two nations, if the data shows one."""
    bid, aid = _int(b.get("id")), _int(a.get("id"))
    for w in active_wars(a, "offensive"):
        if _int(w.get("def_id")) == bid:
            return {"id": w.get("id"), "turns_left": w.get("turns_left"), "we_are": "attacker"}
    for w in active_wars(a, "defensive"):
        if _int(w.get("att_id")) == bid:
            return {"id": w.get("id"), "turns_left": w.get("turns_left"), "we_are": "defender"}
    return None


def build_advice(me: dict, enemy: dict) -> dict:
    my_score, en_score = _num(me.get("score")), _num(enemy.get("score"))
    lo, hi = score_range(my_score) if my_score else (0.0, 0.0)
    elo, ehi = score_range(en_score) if en_score else (0.0, 0.0)

    mine, theirs = sim.force_from_nation(me), sim.force_from_nation(enemy)
    odds = {
        "air": sim.simulate_air(mine, theirs),
        "ground": sim.simulate_ground(mine, theirs),
        "naval": sim.simulate_naval(mine, theirs),
    }
    values = {
        "air": (sim.air_value(mine), sim.air_value(theirs)),
        "ground": (sim.ground_value(mine), sim.ground_value(theirs)),
        "naval": (sim.naval_value(mine), sim.naval_value(theirs)),
    }
    for k, (a, d) in values.items():
        odds[k]["label"] = sim.ratio_label(a, d)

    notes: list[str] = []
    cons: list[str] = []

    can_hit = in_score_range(my_score, en_score)
    can_be_hit = in_score_range(en_score, my_score)

    if in_vacation(enemy):
        cons.append("Enemy is in vacation mode and cannot be attacked.")
    if len(active_wars(enemy, "defensive")) >= MAX_DEFENSIVE_SLOTS:
        cons.append(f"Enemy appears to have all {MAX_DEFENSIVE_SLOTS} defensive slots in use.")
    if not can_hit:
        cons.append("Enemy is outside your declaration score range.")
    if free_offensive_slots(me) <= 0 and not war_between(me, enemy):
        cons.append("You have no free offensive war slot.")
    if (_int(enemy.get("beige_turns"))) > 0:
        cons.append(f"Enemy is beige ({enemy.get('beige_turns')} turns): attacks are limited while beige.")

    hrs = hours_since(enemy.get("last_active"))
    if hrs is not None and hrs >= 72:
        notes.append(f"Enemy looks inactive ({int(hrs)}h): likely a low-risk target.")
    if _int(enemy.get("nukes")) > 0:
        notes.append(f"Enemy has {_int(enemy['nukes'])} nuke(s): expect infrastructure damage if the war drags on.")
    if _int(enemy.get("missiles")) > 0:
        notes.append(f"Enemy has {_int(enemy['missiles'])} missile(s).")
    if _int(enemy.get("spies")) > _int(me.get("spies")) + 10:
        notes.append("Enemy has more spies than you: watch for espionage against your military.")

    # Recommendation: only among attack types where the enemy actually has something to fight.
    ranked = sorted(odds.items(), key=lambda kv: kv[1]["win_pct"], reverse=True)
    best, worst = ranked[0], ranked[-1]
    recs: list[str] = []
    if odds["air"]["win_pct"] >= 55 and _int(enemy.get("aircraft")) > 0:
        recs.append("Air looks like your best opener: winning air also weakens the enemy's tanks in ground fights.")
    elif _int(enemy.get("aircraft")) == 0 and _int(me.get("aircraft")) > 0:
        recs.append("Enemy has no aircraft: air attacks should face no air defense.")
    if best[1]["win_pct"] >= 55:
        recs.append(f"Highest estimated win chance: **{best[0]}** (~{best[1]['win_pct']:.0f}%).")
    else:
        recs.append("No attack type shows a clear edge; avoid committing MAP until you improve odds (buy/repair units).")
    if worst[1]["win_pct"] < 35:
        recs.append(f"Avoid **{worst[0]}** attacks for now (~{worst[1]['win_pct']:.0f}% estimated win chance).")

    return {
        "my_score": my_score,
        "enemy_score": en_score,
        "my_range": (lo, hi),
        "enemy_range": (elo, ehi),
        "can_hit": can_hit,
        "can_be_hit": can_be_hit,
        "odds": odds,
        "considerations": cons,
        "notes": notes,
        "recommendations": recs,
        "existing_war": war_between(me, enemy),
    }
