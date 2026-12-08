import unittest
from datetime import datetime, timedelta, timezone

from utils import advice, battle_sim as sim, counter_logic as cl, nations as N

NOW = datetime.now(timezone.utc).replace(microsecond=0)


def iso(hours_ago):
    return (NOW - timedelta(hours=hours_ago)).strftime("%Y-%m-%d %H:%M:%S")


def member(nid, score, **kw):
    base = {
        "id": nid, "nation_name": f"N{nid}", "alliance_position": "MEMBER", "score": score,
        "soldiers": 1000, "tanks": 100, "aircraft": 50, "ships": 10,
        "last_active": iso(1), "vacation_mode_turns": 0,
        "offensive_wars": [], "defensive_wars": [],
    }
    base.update(kw)
    return base


class NationHelpers(unittest.TestCase):
    def test_parse_inputs(self):
        self.assertEqual(N.parse_nation_input("12345"), ("id", 12345))
        self.assertEqual(N.parse_nation_input("https://test.politicsandwar.com/nation/id=12345"), ("id", 12345))
        self.assertEqual(N.parse_nation_input("https://test.politicsandwar.com/nation/id=12345&x=1"), ("id", 12345))
        self.assertEqual(N.parse_nation_input("test.politicsandwar.com/nation/777"), ("id", 777))
        self.assertEqual(N.parse_nation_input("<https://test.politicsandwar.com/nation/id=9>"), ("id", 9))
        self.assertEqual(N.parse_nation_input("Nigeria"), ("name", "Nigeria"))
        self.assertEqual(N.parse_nation_input("  "), ("empty", ""))

    def test_war_timeline_url_is_not_a_nation(self):
        kind, _ = N.parse_nation_input("https://test.politicsandwar.com/nation/war/timeline/war=99")
        self.assertEqual(kind, "name")

    def test_parse_dt_naive_and_aware(self):
        self.assertIsNotNone(N.parse_dt("2026-12-01 09:25:00"))
        self.assertIsNotNone(N.parse_dt("2026-12-01T09:25:00+00:00"))
        self.assertIsNotNone(N.parse_dt("2026-12-01T09:25:00+0000"))
        self.assertIsNone(N.parse_dt("garbage"))
        self.assertIsNone(N.parse_dt(None))

    def test_last_active_not_unknown_for_naive_timestamp(self):
        # Regression: a naive timestamp used to make the profile show "unknown".
        self.assertEqual(N.format_last_active(iso(5), NOW), "5h 0m ago")
        self.assertEqual(N.format_last_active(iso(50), NOW), "2d 2h ago")
        self.assertEqual(N.format_last_active(None), "unknown")

    def test_slots(self):
        self.assertEqual(N.max_offensive_slots({}), 5)
        self.assertEqual(N.max_offensive_slots({"pirate_economy": True}), 6)
        self.assertEqual(N.max_offensive_slots({"pirate_economy": True, "advanced_pirate_economy": True}), 7)
        n = {"offensive_wars": [{"turns_left": 10}, {"turns_left": 0}]}
        self.assertEqual(N.free_offensive_slots(n), 4)  # expired war does not count

    def test_position_label(self):
        self.assertEqual(N.position_label({"alliance_position": "NOALLIANCE"}), "None")
        self.assertEqual(N.position_label({"alliance_position": "HEIR"}), "Heir")
        self.assertEqual(N.position_label({}), "None")

    def test_null_fields_do_not_crash_formatters(self):
        n = {"id": 1, "nation_name": "X", "soldiers": None, "tanks": None, "score": None, "cities": None}
        self.assertIn("X", N.nation_block(n))


class BattleSim(unittest.TestCase):
    def test_equal_forces_are_even(self):
        self.assertAlmostEqual(sim.round_win_prob(100, 100), 0.5, places=6)

    def test_distribution_sums_to_one(self):
        for a, d in ((100, 100), (300, 100), (50, 400), (1, 1000)):
            self.assertAlmostEqual(sum(sim.outcome_distribution(a, d)), 1.0, places=9)

    def test_monotonic(self):
        self.assertGreater(sim.round_win_prob(200, 100), sim.round_win_prob(120, 100))
        self.assertLess(sim.round_win_prob(50, 100), 0.5)

    def test_extremes(self):
        self.assertEqual(sim.round_win_prob(1000, 100), 1.0)  # >2.5x always wins the roll
        self.assertEqual(sim.round_win_prob(0, 100), 0.0)

    def test_air_superiority_weakens_tanks(self):
        f = sim.Force(tanks=100)
        self.assertLess(sim.ground_value(f, enemy_has_air_superiority=True), sim.ground_value(f))


class CounterLogic(unittest.TestCase):
    def setUp(self):
        self.enemy = {"id": 999, "nation_name": "Enemy", "score": 1000.0,
                      "offensive_wars": [], "defensive_wars": [], "vacation_mode_turns": 0}

    def test_score_range_bounds(self):
        self.assertTrue(cl.in_score_range(400, 1000))    # 1000 == 2.5 * 400
        self.assertFalse(cl.in_score_range(399, 1000))
        self.assertTrue(cl.in_score_range(1333, 1000))   # 1000 ~= 0.75 * 1333.3
        self.assertFalse(cl.in_score_range(1400, 1000))
        self.assertFalse(cl.in_score_range(0, 1000))

    def test_each_exclusion(self):
        e = self.enemy
        self.assertEqual(cl.exclusion_reason(member(1, 900, alliance_position="APPLICANT"), e), cl.REASON_APPLICANT)
        self.assertEqual(cl.exclusion_reason(member(1, 900, vacation_mode_turns=5), e), cl.REASON_VMODE)
        self.assertEqual(cl.exclusion_reason(member(1, 100), e), cl.REASON_RANGE)
        full = [{"id": i, "turns_left": 5, "def_id": 5, "att_id": 1} for i in range(5)]
        self.assertEqual(cl.exclusion_reason(member(1, 900, offensive_wars=full), e), cl.REASON_SLOTS)
        self.assertEqual(cl.exclusion_reason(member(1, 900, last_active=iso(100)), e), cl.REASON_INACTIVE)
        fighting = [{"id": 1, "turns_left": 5, "def_id": 999}]
        self.assertEqual(cl.exclusion_reason(member(1, 900, offensive_wars=fighting), e), cl.REASON_ENGAGED)
        self.assertIsNone(cl.exclusion_reason(member(1, 900), e))

    def test_expired_wars_do_not_block(self):
        old = [{"id": i, "turns_left": 0, "def_id": 5} for i in range(5)]
        self.assertIsNone(cl.exclusion_reason(member(1, 900, offensive_wars=old), self.enemy))

    def test_pirate_economy_extra_slot(self):
        five = [{"id": i, "turns_left": 5, "def_id": 5} for i in range(5)]
        self.assertIsNone(cl.exclusion_reason(member(1, 900, offensive_wars=five, pirate_economy=True), self.enemy))

    def test_ranking_prefers_score_proximity_then_slots(self):
        ms = [member(1, 700), member(2, 990), member(3, 1010), member(4, 1100)]
        # N3 and N2 are equally close (1%): N3 and N2 tie -> more free slots wins
        ms[2]["offensive_wars"] = [{"id": 1, "turns_left": 5, "def_id": 5}]
        plan = cl.select_counters(self.enemy, ms, limit=3)
        self.assertEqual([m["id"] for m in plan["selected"]], [2, 3, 4])
        self.assertEqual([m["id"] for m in plan["backups"]], [1])

    def test_fewer_than_three_returns_fewer(self):
        plan = cl.select_counters(self.enemy, [member(1, 900), member(2, 100)], limit=3)
        self.assertEqual(len(plan["selected"]), 1)
        self.assertEqual(plan["excluded"], {cl.REASON_RANGE: 1})

    def test_no_candidates(self):
        plan = cl.select_counters(self.enemy, [], limit=3)
        self.assertEqual(plan["selected"], [])

    def test_enemy_blockers(self):
        self.assertTrue(cl.enemy_blockers({**self.enemy, "vacation_mode_turns": 3}))
        three = [{"id": i, "turns_left": 5} for i in range(3)]
        self.assertTrue(cl.enemy_blockers({**self.enemy, "defensive_wars": three}))
        self.assertEqual(cl.enemy_blockers(self.enemy), [])

    def test_enemy_itself_excluded(self):
        plan = cl.select_counters(self.enemy, [member(999, 1000)], limit=3)
        self.assertEqual(plan["selected"], [])


class Advice(unittest.TestCase):
    def test_advice_structure_and_hedging(self):
        me = member(1, 1000, aircraft=500, soldiers=50000, tanks=2000, ships=50)
        en = member(2, 900, aircraft=100, soldiers=20000, tanks=500, ships=10, nukes=2)
        a = advice.build_advice(me, en)
        self.assertTrue(a["can_hit"])
        for k in ("air", "ground", "naval"):
            self.assertIn("win_pct", a["odds"][k])
        self.assertTrue(any("nuke" in n for n in a["notes"]))
        self.assertTrue(a["recommendations"])

    def test_blockers_reported(self):
        me = member(1, 1000)
        en = member(2, 100000, vacation_mode_turns=4)
        a = advice.build_advice(me, en)
        self.assertFalse(a["can_hit"])
        self.assertTrue(any("vacation" in c for c in a["considerations"]))

    def test_existing_war_detected(self):
        me = member(1, 1000, offensive_wars=[{"id": 77, "turns_left": 30, "def_id": 2}])
        a = advice.build_advice(me, member(2, 1000))
        self.assertEqual(a["existing_war"]["id"], 77)


if __name__ == "__main__":
    unittest.main()
