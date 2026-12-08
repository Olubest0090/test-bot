import unittest

from utils import targets
from utils.pw_targets import TARGET_CORE, TARGET_FULL, build_query, fetch_alliance_targets
from utils.pw_api import PWApiClient, PWApiError


def nation(i, soldiers=0, tanks=0, aircraft=0, ships=0, infra=(1000,), vm=0, score=1000, **kw):
    base = {"id": i, "nation_name": f"N{i}", "score": score, "soldiers": soldiers, "tanks": tanks,
            "aircraft": aircraft, "ships": ships, "vacation_mode_turns": vm,
            "cities": [{"id": k, "infrastructure": v} for k, v in enumerate(infra)],
            "last_active": "2026-12-07 10:00:00"}
    base.update(kw)
    return base


class ParseTests(unittest.TestCase):
    def test_parse_alliance_input(self):
        p = targets.parse_alliance_input
        self.assertEqual(p("1234"), ("id", 1234))
        self.assertEqual(p("https://test.politicsandwar.com/alliance/id=777"), ("id", 777))
        self.assertEqual(p("<https://test.politicsandwar.com/alliance/id=42>"), ("id", 42))
        self.assertEqual(p("https://x/alliance/9"), ("id", 9))
        self.assertEqual(p("https://x/alliance.php?id=55"), ("id", 55))
        self.assertEqual(p("Rose"), ("name", "Rose"))
        self.assertEqual(p("  "), ("empty", ""))
        self.assertEqual(p(None), ("empty", ""))


class RankTests(unittest.TestCase):
    def setUp(self):
        self.members = [
            nation(1, soldiers=100, tanks=10, infra=(500, 500), aircraft=5),     # ground 500
            nation(2, soldiers=10, tanks=1, infra=(2000, 2000, 2000)),            # ground 50
            nation(3, soldiers=9000, tanks=900, infra=(100,), ships=50),          # ground 45000
            nation(4, soldiers=0, tanks=0, infra=(9999,), vm=12),                 # vacation mode
        ]

    def ids(self, result):
        return [n["id"] for n in result["top"]]

    def test_weak_ground_lowest_first(self):
        r = targets.rank_targets(self.members, "weak_ground")
        self.assertEqual(self.ids(r), [2, 1, 3])
        self.assertEqual(r["eligible"], 3)
        self.assertEqual(r["excluded"], {targets.REASON_VMODE: 1})

    def test_high_infra_highest_first_and_vacation_skipped(self):
        r = targets.rank_targets(self.members, "high_infra")
        self.assertEqual(self.ids(r), [2, 1, 3])  # nation 4 has 9999 infra but is in VM

    def test_strong_military_highest_first(self):
        self.assertEqual(self.ids(targets.rank_targets(self.members, "strong_military"))[0], 3)

    def test_no_criterion_sorts_by_score(self):
        rows = [nation(1, score=10), nation(2, score=500), nation(3, score=70)]
        self.assertEqual(self.ids(targets.rank_targets(rows)), [2, 3, 1])

    def test_limit_and_unknown_criterion(self):
        rows = [nation(i) for i in range(1, 30)]
        r = targets.rank_targets(rows, "high_infra")
        self.assertEqual((len(r["top"]), r["eligible"]), (10, 29))
        with self.assertRaises(ValueError):
            targets.rank_targets(rows, "bogus")

    def test_ties_are_stable_by_id(self):
        rows = [nation(5), nation(2), nation(9)]
        self.assertEqual(self.ids(targets.rank_targets(rows, "weak_ground")), [2, 5, 9])


class WarRangeTests(unittest.TestCase):
    """The caller's war range is 75%-250% of their own score."""

    def ids(self, result):
        return [n["id"] for n in result["top"]]

    def test_range_bounds_for_score_1000(self):
        rows = [nation(1, score=749), nation(2, score=750), nation(3, score=2500), nation(4, score=2501)]
        r = targets.rank_targets(rows, None, my_score=1000)
        self.assertEqual(sorted(self.ids(r)), [2, 3])
        self.assertEqual(r["excluded"], {targets.REASON_RANGE: 2})

    def test_without_a_score_nothing_is_range_filtered(self):
        rows = [nation(1, score=1), nation(2, score=99999)]
        self.assertEqual(len(targets.rank_targets(rows)["top"]), 2)

    def test_beige_nations_are_skipped(self):
        rows = [nation(1, beige_turns=24), nation(2, beige_turns=0), nation(3)]
        r = targets.rank_targets(rows, None, my_score=1000)
        self.assertEqual(sorted(self.ids(r)), [2, 3])
        self.assertEqual(r["excluded"], {targets.REASON_BEIGE: 1})

    def test_full_defensive_slots_are_skipped(self):
        busy = [{"id": i, "turns_left": 5} for i in range(3)]
        expired = [{"id": i, "turns_left": 0} for i in range(3)]
        rows = [nation(1, defensive_wars=busy), nation(2, defensive_wars=busy[:2]),
                nation(3, defensive_wars=expired)]
        r = targets.rank_targets(rows, None, my_score=1000)
        self.assertEqual(sorted(self.ids(r)), [2, 3])
        self.assertEqual(r["excluded"], {targets.REASON_SLOTS: 1})

    def test_first_reason_wins_and_counts_add_up(self):
        rows = [nation(1, vm=5, beige_turns=3, score=5), nation(2, beige_turns=3), nation(3, score=5), nation(4)]
        r = targets.rank_targets(rows, None, my_score=1000)
        self.assertEqual(r["excluded"], {targets.REASON_VMODE: 1, targets.REASON_BEIGE: 1, targets.REASON_RANGE: 1})
        self.assertEqual(self.ids(r), [4])

    def test_nobody_in_range(self):
        r = targets.rank_targets([nation(1, score=10)], "weak_ground", my_score=5000)
        self.assertEqual((r["top"], r["eligible"]), ([], 0))

    def test_summary_and_range_text(self):
        self.assertEqual(targets.summarize_excluded({}), "")
        text = targets.summarize_excluded({targets.REASON_BEIGE: 3, targets.REASON_RANGE: 5})
        self.assertEqual(text, "5 outside your war range, 3 beige")
        self.assertEqual(targets.format_range(1000), "750–2,500")


class DescribeTests(unittest.TestCase):
    def test_basic_text(self):
        text = targets.describe_target(nation(7, soldiers=100, tanks=2, infra=(1000, 3000)), 1)
        self.assertIn("**1. [N7](", text)
        self.assertIn("2 cities", text)
        self.assertIn("Infra 4,000 (avg 2,000)", text)
        self.assertIn("ground 180", text)

    def test_defending_flag(self):
        some = nation(8, defensive_wars=[{"id": 1, "turns_left": 5}])
        self.assertIn("defending 1/3", targets.describe_target(some, 3))
        ended = nation(9, defensive_wars=[{"id": 1, "turns_left": 0}])
        self.assertNotIn("defending", targets.describe_target(ended, 4))

    def test_no_cities_does_not_divide_by_zero(self):
        n = nation(1)
        n["cities"] = []
        self.assertIn("0 cities", targets.describe_target(n, 1))


class FakeClient(PWApiClient):
    def __init__(self, script):
        super().__init__(session=None)
        self.script = list(script)
        self.queries = []

    async def _query(self, api_key, query, variables=None):
        self.queries.append(query)
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class FetchTests(unittest.IsolatedAsyncioTestCase):
    async def test_fetch_returns_alliance_and_caches(self):
        data = {"alliances": {"data": [{"id": 5, "name": "Rose", "nations": [nation(1)]}]}}
        c = FakeClient([data])
        a = await fetch_alliance_targets(c, "k", 5)
        b = await fetch_alliance_targets(c, "k", 5)
        self.assertEqual(a["name"], "Rose")
        self.assertIs(a, b)
        self.assertEqual(len(c.queries), 1)
        self.assertIn("infrastructure", c.queries[0])

    async def test_schema_error_falls_back_to_core_query(self):
        err = PWApiError("[{'message': 'Cannot query field \"beige_turns\" on type \"Nation\".'}]")
        data = {"alliances": {"data": [{"id": 5, "name": "Rose", "nations": []}]}}
        c = FakeClient([err, data])
        a = await fetch_alliance_targets(c, "k", 5)
        self.assertEqual(a["id"], 5)
        self.assertEqual(len(c.queries), 2)
        self.assertIn("beige_turns", c.queries[0])
        self.assertNotIn("beige_turns", c.queries[1])
        self.assertIn("infrastructure", c.queries[1])

    async def test_missing_alliance_is_none(self):
        c = FakeClient([{"alliances": {"data": []}}])
        self.assertIsNone(await fetch_alliance_targets(c, "k", 999))

    def test_query_text(self):
        self.assertIn("alliances(id: $id, first: 1)", build_query(TARGET_FULL))
        self.assertIn("defensive_wars", TARGET_FULL)
        self.assertNotIn("defensive_wars", TARGET_CORE)


if __name__ == "__main__":
    unittest.main()
