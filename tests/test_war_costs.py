import unittest
from datetime import datetime, timedelta, timezone

from utils import war_costs as wc
from utils.coalitions import Coalition

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)
START = NOW - timedelta(days=7)


def iso(hours_ago):
    return (NOW - timedelta(hours=hours_ago)).isoformat()


def war(war_id, att, defn, att_aa=0, def_aa=0, att_name=None, def_name=None, att_aa_name="", def_aa_name=""):
    return {"id": war_id, "att_id": att, "def_id": defn, "att_aa": att_aa, "def_aa": def_aa,
            "att_name": att_name or f"N{att}", "def_name": def_name or f"N{defn}",
            "att_aa_name": att_aa_name, "def_aa_name": def_aa_name}


def attack(attack_id, war_id, att, defn, kind, hours_ago=5, **fields):
    return {"id": attack_id, "war_id": war_id, "att_id": att, "def_id": defn, "type": kind,
            "date": iso(hours_ago), **fields}


# War 1: nation 1 (alliance 10) declared on nation 2 (alliance 20)
WAR1 = war(1, 1, 2, 10, 20, "Alpha", "Bravo", "Evergreen", "Syntadel")
GROUND = attack(101, 1, 1, 2, "GROUND", att_soldiers_lost=1000, att_tanks_lost=10,
                def_soldiers_lost=2000, def_tanks_lost=20, money_looted=100_000,
                att_gas_used=10, att_mun_used=20, def_gas_used=5, def_mun_used=8,
                infra_destroyed_value=50_000)
AIR = attack(102, 1, 2, 1, "AIRVAIR", att_aircraft_lost=5, def_aircraft_lost=10)
ATTACKS = {1: [GROUND, AIR]}
C1 = Coalition(alliances={10})
C2 = Coalition(alliances={20})


class LossTests(unittest.TestCase):
    def test_explicit_unit_fields_win_and_legacy_is_the_fallback(self):
        self.assertEqual(wc.unit_losses({"att_soldiers_lost": 5, "attcas1": 99}, True)["soldiers"], 5)
        self.assertEqual(wc.unit_losses({"type": "GROUND", "attcas1": 7, "attcas2": 2}, True),
                         {"soldiers": 7, "tanks": 2})
        self.assertEqual(wc.unit_losses({"type": "AIRVINFRA", "defcas1": 4}, False), {"aircraft": 4})
        self.assertEqual(wc.unit_losses({"type": "NAVAL", "attcas1": 3}, True), {"ships": 3})
        self.assertEqual(wc.unit_losses({"type": "FORTIFY"}, True), {})

    def test_defender_loss(self):
        loss = wc.side_loss(GROUND, False)
        self.assertEqual(loss.units, {"soldiers": 2000, "tanks": 20})
        self.assertEqual(loss.unit_cost, {"money": 2000 * 5 + 20 * 60, "steel": 10.0})
        self.assertEqual(loss.infra, 50_000)
        self.assertEqual(loss.consumption, {"gasoline": 5.0, "munitions": 8.0})
        self.assertEqual(loss.loot, {"money": 100_000.0})            # robbed: a loss

    def test_attacker_loss_has_no_infra_and_loot_is_a_gain(self):
        loss = wc.side_loss(GROUND, True)
        self.assertEqual(loss.units, {"soldiers": 1000, "tanks": 10})
        self.assertEqual(loss.infra, 0)
        self.assertEqual(loss.loot, {"money": -100_000.0})           # looted: negative loss
        self.assertEqual(loss.consumption, {"gasoline": 10.0, "munitions": 20.0})

    def test_converted_total(self):
        loss = wc.side_loss(GROUND, False)
        expected = (2000 * 5 + 20 * 60 + 50_000 + 100_000) + 10 * wc.PRICES["steel"] \
            + 5 * wc.PRICES["gasoline"] + 8 * wc.PRICES["munitions"]
        self.assertAlmostEqual(loss.converted(), expected)

    def test_exclusions(self):
        self.assertEqual(wc.side_loss(GROUND, False, wc.Exclusions(units=True)).units, {})
        self.assertEqual(wc.side_loss(GROUND, False, wc.Exclusions(infra=True)).infra, 0)
        self.assertEqual(wc.side_loss(GROUND, False, wc.Exclusions(consumption=True)).consumption, {})
        self.assertEqual(wc.side_loss(GROUND, False, wc.Exclusions(loot=True)).loot, {})
        self.assertEqual(wc.side_loss(GROUND, False, include_loot=False).loot, {})

    def test_money_destroyed_counts_as_infra_money_for_the_defender(self):
        a = attack(1, 1, 1, 2, "AIRVMONEY", money_destroyed=7000)
        self.assertEqual(wc.side_loss(a, False).infra, 7000)
        self.assertEqual(wc.side_loss(a, True).infra, 0)

    def test_money_stolen_is_used_when_money_looted_is_zero(self):
        a = attack(1, 1, 1, 2, "GROUND", money_looted=0, money_stolen=300)
        self.assertEqual(wc.side_loss(a, False).loot, {"money": 300.0})

    def test_missing_and_bad_numbers_are_zero(self):
        a = attack(1, 1, 1, 2, "GROUND", att_soldiers_lost="x", infra_destroyed_value=None)
        self.assertEqual(wc.side_loss(a, False).converted(), 0.0)


class ModeTests(unittest.TestCase):
    def test_combine(self):
        dealt, received = 100.0, 30.0
        m = wc.MODES
        self.assertEqual(wc.combine(m["DEALT"], dealt, received), 100)
        self.assertEqual(wc.combine(m["NET_DEALT"], dealt, received), 70)
        self.assertEqual(wc.combine(m["LOSSES"], dealt, received), 30)
        self.assertEqual(wc.combine(m["NET_LOSSES"], dealt, received), -70)
        self.assertEqual(wc.combine(m["PROFIT"], dealt, received), -30)
        self.assertEqual(wc.combine(m["ATTACKER_DEALT"], dealt, received), 100)

    def test_every_mode_is_valid_and_parseable(self):
        self.assertEqual(len(wc.MODES), 16)
        for name in wc.MODES:
            self.assertEqual(wc.parse_mode(name.lower()), name)
        self.assertEqual(wc.parse_mode(None), "DEALT")
        with self.assertRaises(ValueError):
            wc.parse_mode("nonsense")

    def test_attacker_and_defender_modes_filter_attack_origin(self):
        w = {"att_id": 1, "def_id": 2}
        by_att, by_def = {"att_id": 1}, {"att_id": 2}
        self.assertTrue(wc.mode_includes_attack(wc.MODES["ATTACKER_DEALT"], w, by_att))
        self.assertFalse(wc.mode_includes_attack(wc.MODES["ATTACKER_DEALT"], w, by_def))
        self.assertFalse(wc.mode_includes_attack(wc.MODES["DEFENDER_DEALT"], w, by_att))
        self.assertTrue(wc.mode_includes_attack(wc.MODES["DEFENDER_DEALT"], w, by_def))
        self.assertTrue(wc.mode_includes_attack(wc.MODES["DEALT"], w, by_def))

    def test_stat_parsing(self):
        self.assertEqual(wc.parse_stat(None), "WAR_VALUE")
        self.assertEqual(wc.parse_stat("soldier"), "SOLDIER")
        self.assertEqual(wc.parse_stat("airstrike infra"), "AIRSTRIKE_INFRA")
        self.assertEqual(wc.parse_stat("Aluminum"), "ALUMINUM")
        with self.assertRaises(ValueError):
            wc.parse_stat("banana")


class SelectWarTests(unittest.TestCase):
    def test_primary_and_secondary(self):
        w_def = war(2, 3, 1, 20, 10)      # coalition 2 declared on coalition 1
        picked = wc.select_wars([WAR1, w_def, war(3, 7, 8, 30, 40)], C1, C2)
        self.assertEqual([(w["id"], p) for w, p in picked], [(1, True), (2, False)])

    def test_only_offensive_or_defensive(self):
        w_def = war(2, 3, 1, 20, 10)
        self.assertEqual([w["id"] for w, _ in wc.select_wars([WAR1, w_def], C1, C2, only_off_wars=True)], [1])
        self.assertEqual([w["id"] for w, _ in wc.select_wars([WAR1, w_def], C1, C2, only_def_wars=True)], [2])

    def test_empty_second_coalition_means_everyone(self):
        self.assertEqual(len(wc.select_wars([WAR1], C1, Coalition())), 1)
        self.assertEqual(len(wc.select_wars([WAR1], Coalition(everyone=True), Coalition())), 1)

    def test_nation_membership(self):
        self.assertEqual(len(wc.select_wars([WAR1], Coalition(nations={1}), Coalition(nations={2}))), 1)
        self.assertEqual(len(wc.select_wars([WAR1], Coalition(nations={5}), Coalition(everyone=True))), 0)


class RankingTests(unittest.TestCase):
    def rank(self, **kw):
        kw.setdefault("c1", Coalition(everyone=True))
        kw.setdefault("c2", Coalition())
        return wc.rank_costs([WAR1], ATTACKS, start=START, end=NOW, **{k: v for k, v in kw.items()
                                                                       if k not in ("c1", "c2")},
                             c1=kw["c1"], c2=kw["c2"]) if False else wc.rank_costs(
            [WAR1], ATTACKS, kw.pop("c1"), kw.pop("c2"), START, NOW, **kw)

    def values(self, rows):
        return {r.entity_id: r.value for r in rows}

    def test_default_dealt_war_value(self):
        # nation 1 dealt: nation 2's loss in the ground attack + nation 2's own loss as attacker in the air attack
        dealt_by_1 = wc.side_loss(GROUND, False).converted() + wc.side_loss(AIR, True).converted()
        dealt_by_2 = wc.side_loss(GROUND, True).converted() + wc.side_loss(AIR, False).converted()
        rows = self.rank()
        v = self.values(rows)
        self.assertAlmostEqual(v[1], dealt_by_1)
        self.assertAlmostEqual(v[2], dealt_by_2)
        # biggest first (here nation 2 wins: 10 aircraft lost by nation 1 cost far more than 5 lost by nation 2)
        self.assertGreater(dealt_by_2, dealt_by_1)
        self.assertEqual([r.entity_id for r in rows], [2, 1])
        self.assertEqual([r.name for r in rows], ["Bravo", "Alpha"])

    def test_losses_mode_is_the_mirror_image(self):
        v = self.values(self.rank(mode_name="LOSSES"))
        dealt = self.values(self.rank())
        self.assertAlmostEqual(v[1], dealt[2])
        self.assertAlmostEqual(v[2], dealt[1])

    def test_net_dealt_is_dealt_minus_received(self):
        net = self.values(self.rank(mode_name="NET_DEALT"))
        dealt = self.values(self.rank())
        self.assertAlmostEqual(net[1], dealt[1] - dealt[2])
        self.assertAlmostEqual(net[2], dealt[2] - dealt[1])

    def test_only_rank_coalition_1_ranks_only_that_side(self):
        rows = self.rank(c1=C1, c2=C2, only_rank_c1=True)
        self.assertEqual([r.entity_id for r in rows], [1])

    def test_group_by_alliance_uses_alliance_names(self):
        rows = self.rank(group_by_alliance=True)
        self.assertEqual({r.entity_id: r.name for r in rows}, {10: "Evergreen", 20: "Syntadel"})

    def test_attack_type_stat_counts_attacks_made(self):
        v = self.values(self.rank(stat="GROUND"))
        self.assertEqual(v, {1: 1.0, 2: 0.0})
        v = self.values(self.rank(stat="AIRSTRIKE_AIRCRAFT"))
        self.assertEqual(v, {1: 0.0, 2: 1.0})

    def test_unit_stat_with_losses_mode(self):
        v = self.values(self.rank(stat="SOLDIER", mode_name="LOSSES"))
        self.assertEqual(v, {1: 1000.0, 2: 2000.0})
        v = self.values(self.rank(stat="AIRCRAFT", mode_name="LOSSES"))
        self.assertEqual(v, {1: 10.0, 2: 5.0})

    def test_resource_stat(self):
        v = self.values(self.rank(stat="STEEL", mode_name="LOSSES"))
        self.assertEqual(v, {1: 5.0, 2: 10.0})

    def test_attacker_dealt_only_counts_attacks_made_by_the_war_attacker(self):
        v = self.values(self.rank(mode_name="ATTACKER_DEALT"))
        self.assertAlmostEqual(v[1], wc.side_loss(GROUND, False).converted())
        self.assertAlmostEqual(v[2], wc.side_loss(GROUND, True).converted())

    def test_time_window(self):
        rows = wc.rank_costs([WAR1], ATTACKS, Coalition(everyone=True), Coalition(), NOW - timedelta(hours=1), NOW)
        self.assertEqual(rows, [])

    def test_only_off_or_def_wars(self):
        self.assertEqual(self.rank(c1=C1, c2=C2, only_def_wars=True), [])
        self.assertEqual(len(self.rank(c1=C1, c2=C2, only_off_wars=True)), 2)

    def test_exclusions_change_war_value(self):
        full = self.values(self.rank())[1]
        no_loot = self.values(self.rank(excl=wc.Exclusions(loot=True)))[1]
        self.assertAlmostEqual(full - no_loot, 100_000 + 0, delta=100_000.01)   # loot swing both ways
        self.assertNotEqual(full, no_loot)

    def test_no_subtract_loot_mode(self):
        plain = self.values(self.rank(mode_name="DEALT"))
        keep = self.values(self.rank(mode_name="DEALT_NO_SUBTRACT_LOOT"))
        # Nation 1 looted $100k. In plain DEALT that gain counts as a negative loss for nation 1, which lowers
        # what nation 2 is credited with. The variant ignores the looter's gain, so nation 2 gets it back.
        self.assertAlmostEqual(keep[2] - plain[2], 100_000)
        self.assertAlmostEqual(keep[1], plain[1])             # nation 1's own number is unaffected


class CoalitionCostTests(unittest.TestCase):
    def test_totals(self):
        cost = wc.coalition_cost([WAR1], ATTACKS, C1, C2, START, NOW)
        self.assertEqual(cost.war_ids, {1})
        self.assertEqual(cost.attacks, 2)
        self.assertEqual(cost.side1.nations, {1})
        self.assertEqual(cost.side2.nations, {2})
        # side 1 (nation 1): ground attacker losses + air defender losses
        self.assertEqual(cost.side1.units, {"soldiers": 1000, "tanks": 10, "aircraft": 10})
        self.assertEqual(cost.side2.units, {"soldiers": 2000, "tanks": 20, "aircraft": 5})
        self.assertEqual(cost.side1.infra, 0)
        self.assertEqual(cost.side2.infra, 50_000)
        self.assertEqual(cost.side1.loot, {"money": -100_000.0})
        self.assertEqual(cost.side2.loot, {"money": 100_000.0})
        expected_1 = wc.side_loss(GROUND, True).converted() + wc.side_loss(AIR, False).converted()
        self.assertAlmostEqual(cost.side1.converted(), expected_1)

    def test_only_offensive_and_defensive_attacks(self):
        off = wc.coalition_cost([WAR1], ATTACKS, C1, C2, START, NOW, only_off_attacks=True)
        self.assertEqual(off.attacks, 1)
        self.assertEqual(off.side2.units, {"soldiers": 2000, "tanks": 20})
        dfn = wc.coalition_cost([WAR1], ATTACKS, C1, C2, START, NOW, only_def_attacks=True)
        self.assertEqual(dfn.attacks, 1)
        self.assertEqual(dfn.side1.units, {"aircraft": 10})

    def test_victories_go_to_the_winning_coalition(self):
        victory = attack(103, 1, 1, 2, "VICTORY", money_looted=500)
        cost = wc.coalition_cost([WAR1], {1: [GROUND, AIR, victory]}, C1, C2, START, NOW)
        self.assertEqual((cost.side1.victories, cost.side2.victories), ({1}, set()))

    def test_exclusions_and_empty(self):
        cost = wc.coalition_cost([WAR1], ATTACKS, C1, C2, START, NOW, wc.Exclusions(units=True, loot=True))
        self.assertEqual(cost.side1.units, {})
        self.assertEqual(cost.side2.loot, {})
        empty = wc.coalition_cost([], {}, C1, C2, START, NOW)
        self.assertEqual((empty.attacks, empty.war_ids), (0, set()))


class TextTests(unittest.TestCase):
    def test_fmt_num(self):
        self.assertEqual(wc.fmt_num(0), "0")
        self.assertEqual(wc.fmt_num(950), "950")
        self.assertEqual(wc.fmt_num(12_345), "12.35k")
        self.assertEqual(wc.fmt_num(2_500_000), "2.50m")
        self.assertEqual(wc.fmt_num(3.2e9), "3.20b")
        self.assertEqual(wc.fmt_num(-4_000_000), "-4.00m")

    def test_side_report_has_the_locutus_sections(self):
        cost = wc.coalition_cost([WAR1], ATTACKS, C1, C2, START, NOW)
        text = wc.format_side("Evergreen", cost.side1)
        for part in ("**Evergreen losses** (1 nations)", "Units:", "Infra:", "Consumption:", "Loot", "Total:",
                     "Converted total:"):
            self.assertIn(part, text)

    def test_ranking_text(self):
        rows = [wc.RankRow(1, "Alpha", 2_500_000), wc.RankRow(2, "Bravo", 1_000)]
        text = wc.format_ranking(rows, "WAR_VALUE")
        self.assertIn(" 1. Alpha", text)
        self.assertIn("$2.50m", text)
        self.assertNotIn("$", wc.format_ranking(rows, "SOLDIER"))
        self.assertEqual(len(wc.format_ranking(rows, "WAR_VALUE", limit=1).splitlines()), 1)


if __name__ == "__main__":
    unittest.main()
