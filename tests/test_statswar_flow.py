"""API-shaped data through loaders -> selection -> ranking / coalition totals (no Discord)."""
import unittest
from datetime import datetime, timedelta, timezone

from tests.test_pw_wars import FakeClient, attacks_reply, raw_war, reset_state, wars_reply
from utils import pw_wars, war_costs
from utils.coalitions import parse_coalition, war_filters

NOW = datetime.now(timezone.utc).replace(microsecond=0)


def stamp(hours_ago):
    return (NOW - timedelta(hours=hours_ago)).strftime("%Y-%m-%d %H:%M:%S")      # API style, no timezone


def row(attack_id, war_id, att, defn, kind, hours_ago, **fields):
    return {"id": str(attack_id), "war_id": str(war_id), "date": stamp(hours_ago), "type": kind,
            "att_id": str(att), "def_id": str(defn), **fields}


class FlowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        reset_state()

    tearDown = setUp

    async def load(self):
        c1 = parse_coalition("10")
        c2 = parse_coalition("20, n:99")
        client = FakeClient(
            wars=[wars_reply(raw_war(1, 1, 2, 10, 20)),                      # active pass
                  wars_reply(raw_war(2, 3, 1, 20, 10), raw_war(3, 5, 6, 30, 40))],   # finished pass (3 is unrelated)
            attacks=[attacks_reply(
                row(1, 1, 1, 2, "GROUND", 5, att_soldiers_lost=1000, def_soldiers_lost=2000,
                    money_looted=100000, infra_destroyed_value=50000),
                row(2, 1, 2, 1, "AIRVAIR", 4, att_aircraft_lost=5, def_aircraft_lost=10),
                row(3, 2, 3, 1, "GROUND", 3, att_soldiers_lost=500, def_soldiers_lost=800),
                row(4, 1, 1, 2, "GROUND", 24 * 20),                           # far outside the window
            )])
        alliances, nations = war_filters(c1, c2)
        days = pw_wars.days_for_window(NOW - timedelta(days=7), NOW)
        wars, _ = await pw_wars.fetch_wars(client, "k", alliance_ids=alliances, nation_ids=nations, days_ago=days)
        selected = war_costs.select_wars(wars, c1, c2)
        attacks, notes = await pw_wars.fetch_attacks(client, "k", [w["id"] for w, _ in selected])
        return client, c1, c2, wars, selected, attacks, notes

    async def test_loading_and_selection(self):
        client, c1, c2, wars, selected, attacks, notes = await self.load()
        self.assertEqual(sorted(w["id"] for w in wars), [1, 2, 3])
        self.assertEqual(sorted((w["id"], p) for w, p in selected), [(1, True), (2, False)])   # war 3 unrelated
        self.assertIn("alliance_id: [10]", client.queries[0])
        self.assertEqual(notes, [])
        self.assertEqual(sorted(len(v) for v in attacks.values()), [1, 3])

    async def test_coalition_totals(self):
        _, c1, c2, _, selected, attacks, _ = await self.load()
        start, end = NOW - timedelta(days=7), NOW + timedelta(minutes=1)
        cost = war_costs.coalition_cost([w for w, _ in selected], attacks, c1, c2, start, end)
        self.assertEqual(cost.war_ids, {1, 2})
        self.assertEqual(cost.attacks, 3)                      # the 20-day-old attack is outside the window
        self.assertEqual(cost.side1.units["soldiers"], 1000 + 800)        # c1 lost 1000 attacking, 800 defending
        self.assertEqual(cost.side2.units["soldiers"], 2000 + 500)
        self.assertEqual(cost.side2.infra, 50_000)
        self.assertEqual(cost.side1.loot, {"money": -100_000.0})

    async def test_ranking(self):
        _, c1, c2, _, selected, attacks, _ = await self.load()
        start, end = NOW - timedelta(days=7), NOW + timedelta(minutes=1)
        rows = war_costs.rank_costs([w for w, _ in selected], attacks, c1, c2, start, end, stat="SOLDIER",
                                    mode_name="LOSSES")
        losses = {r.entity_id: r.value for r in rows}
        self.assertEqual(losses[1], 1000 + 800)
        self.assertEqual(losses[2], 2000)
        self.assertEqual(losses[3], 500)
        only_c1 = war_costs.rank_costs([w for w, _ in selected], attacks, c1, c2, start, end, stat="SOLDIER",
                                       mode_name="LOSSES", only_rank_c1=True)
        self.assertEqual([r.entity_id for r in only_c1], [1])
        self.assertEqual(only_c1[0].value, 1800)


if __name__ == "__main__":
    unittest.main()
