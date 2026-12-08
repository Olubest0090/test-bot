import unittest

from utils import pw_attacks, pw_warattacks as wa
from utils.pw_api import PWApiClient, PWApiError


def row(attack_id, war_id, date="2026-12-08 06:27:00", kind="GROUND", **extra):
    base = {"id": attack_id, "war_id": war_id, "date": date, "type": kind, "att_id": 1, "def_id": 2}
    base.update(extra)
    return base


class FakeClient(PWApiClient):
    """Routes by query text: `warattacks(` = direct route, `wars(` = old nested route."""

    def __init__(self, direct=None, nested=None):
        super().__init__(session=None)
        self.direct = list(direct or [])
        self.nested = list(nested or [])
        self.queries = []

    async def _query(self, api_key, query, variables=None):
        self.queries.append(query)
        script = self.direct if "warattacks(" in query else self.nested
        item = script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def direct_ok(*rows):
    return {"warattacks": {"data": list(rows)}}


def nested_ok(war_id, *attack_ids):
    return {"wars": {"data": [{"id": war_id, "attacks": [
        {"id": i, "date": "2026-12-08 06:20:00", "type": "AIRVINFRA", "att_id": 1, "def_id": 2} for i in attack_ids]}]}}


def reset():
    wa._DROPPED.clear()
    wa._STATE.update({"ordered": True, "size": 0})
    pw_attacks._DROPPED.clear()
    pw_attacks._BAD_ARGS.clear()


class QueryTests(unittest.TestCase):
    def test_query_shape(self):
        q = wa.build_query([2, 1], ["id", "war_id"], 200, True)
        self.assertIn("warattacks(war_id: [2, 1], first: 200, orderBy: {column: DATE, order: DESC})", q)
        self.assertIn("data { id war_id }", q)

    def test_unordered_query(self):
        self.assertNotIn("orderBy", wa.build_query([1], ["id"], 50, False))


class DirectTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        reset()

    tearDown = setUp

    async def test_groups_by_war_and_includes_quiet_wars(self):
        c = FakeClient(direct=[direct_ok(row(1, 100), row(2, 100), row(3, 200))])
        out = await wa.fetch_direct(c, "k", [300, 100, 200])
        self.assertEqual({k: [a["id"] for a in v] for k, v in out.items()}, {100: [1, 2], 200: [3], 300: []})
        self.assertEqual(len(c.queries), 1)

    async def test_dates_are_aware_and_aliases_filled(self):
        r = row(1, 100, money_stolen=5000, infra_destroyed=72, improvements_lost=3)
        out = await wa.fetch_direct(FakeClient(direct=[direct_ok(r)]), "k", [100])
        a = out[100][0]
        self.assertTrue(a["date"].endswith("+00:00"))
        self.assertEqual((a["moneystolen"], a["infradestroyed"], a["improvementslost"]), (5000, 72, 3))

    async def test_legacy_names_are_not_overwritten(self):
        r = row(1, 100, moneystolen=1, money_stolen=2)
        out = await wa.fetch_direct(FakeClient(direct=[direct_ok(r)]), "k", [100])
        self.assertEqual(out[100][0]["moneystolen"], 1)

    async def test_rows_for_unrequested_or_unreadable_wars_are_ignored(self):
        c = FakeClient(direct=[direct_ok(row(1, 999), row(2, None), row(3, 100))])
        out = await wa.fetch_direct(c, "k", [100])
        self.assertEqual([a["id"] for a in out[100]], [3])
        self.assertNotIn(999, out)

    async def test_many_wars_are_split_into_chunks(self):
        ids = list(range(1, 2 * wa.WAR_CHUNK + 2))   # 21 wars -> 3 requests
        c = FakeClient(direct=[direct_ok(), direct_ok(), direct_ok()])
        out = await wa.fetch_direct(c, "k", ids)
        self.assertEqual(len(c.queries), 3)
        self.assertEqual(sorted(out), ids)

    async def test_rejected_optional_field_is_dropped_and_remembered(self):
        err = PWApiError("[{'message': 'Cannot query field \"loot_info\" on type \"WarAttack\".'}]")
        c = FakeClient(direct=[err, direct_ok(row(1, 100)), direct_ok(row(2, 100))])
        await wa.fetch_direct(c, "k", [100])
        self.assertIn("loot_info", c.queries[0])
        self.assertNotIn("loot_info", c.queries[1])
        await wa.fetch_direct(c, "k", [100])
        self.assertNotIn("loot_info", c.queries[2])      # learned for later calls

    async def test_rejected_required_field_raises(self):
        err = PWApiError("[{'message': 'Cannot query field \"war_id\" on type \"WarAttack\".'}]")
        with self.assertRaises(PWApiError):
            await wa.fetch_direct(FakeClient(direct=[err]), "k", [100])

    async def test_order_by_rejected_is_dropped(self):
        err = PWApiError("[{'message': 'Unknown argument \"orderBy\" on field \"Query.warattacks\".'}]")
        c = FakeClient(direct=[err, direct_ok(row(1, 100))])
        await wa.fetch_direct(c, "k", [100])
        self.assertIn("orderBy", c.queries[0])
        self.assertNotIn("orderBy", c.queries[1])
        self.assertFalse(wa._STATE["ordered"])

    async def test_page_size_steps_down_when_too_big(self):
        err = PWApiError("[{'message': 'The first argument exceeds the maximum of 100'}]")
        c = FakeClient(direct=[err, direct_ok(row(1, 100))])
        await wa.fetch_direct(c, "k", [100])
        self.assertIn("first: 200", c.queries[0])
        self.assertIn("first: 100", c.queries[1])

    async def test_other_errors_propagate(self):
        with self.assertRaises(PWApiError):
            await wa.fetch_direct(FakeClient(direct=[PWApiError("boom")]), "k", [100])


class LoadAttacksTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        reset()

    tearDown = setUp

    async def test_direct_only_by_default(self):
        c = FakeClient(direct=[direct_ok(row(1, 100))])
        r = await wa.load_attacks(c, "k", [100])
        self.assertEqual(r["source"], "warattacks")
        self.assertEqual(r["counts"], {"warattacks": 1})
        self.assertEqual([a["id"] for a in r["attacks"][100]], [1])
        self.assertEqual((r["failed"], r["errors"]), ([], {}))
        self.assertEqual(len(c.queries), 1)

    async def test_falls_back_to_old_route_when_direct_fails(self):
        c = FakeClient(direct=[PWApiError("nope")], nested=[nested_ok(100, 7, 8)])
        r = await wa.load_attacks(c, "k", [100])
        self.assertEqual(r["source"], "wars")
        self.assertEqual([a["id"] for a in r["attacks"][100]], [7, 8])
        self.assertIn("warattacks", r["errors"])
        self.assertEqual(r["failed"], [])

    async def test_both_routes_failing_marks_wars_failed(self):
        c = FakeClient(direct=[PWApiError("nope")], nested=[PWApiError("bad")])
        r = await wa.load_attacks(c, "k", [100])
        self.assertEqual(r["failed"], [100])
        self.assertEqual(r["attacks"][100], [])
        self.assertEqual(r["source"], "none")

    async def test_cross_check_merges_without_duplicates(self):
        c = FakeClient(direct=[direct_ok(row(1, 100), row(2, 100))], nested=[nested_ok(100, 2, 3)])
        r = await wa.load_attacks(c, "k", [100], cross_check=True)
        self.assertEqual(r["source"], "warattacks+wars")
        self.assertEqual(r["counts"], {"warattacks": 2, "wars": 2})
        self.assertEqual(sorted(a["id"] for a in r["attacks"][100]), [1, 2, 3])
        # the direct copy of attack 2 is kept
        self.assertEqual([a for a in r["attacks"][100] if a["id"] == 2][0]["type"], "GROUND")

    async def test_attacks_are_sorted_oldest_first(self):
        c = FakeClient(direct=[direct_ok(row(3, 100, date="2026-12-08 06:30:00"),
                                         row(1, 100, date="2026-12-08 06:10:00"),
                                         row(2, 100, date="2026-12-08 06:20:00"))])
        r = await wa.load_attacks(c, "k", [100])
        self.assertEqual([a["id"] for a in r["attacks"][100]], [1, 2, 3])

    async def test_no_wars_means_no_requests(self):
        c = FakeClient()
        r = await wa.load_attacks(c, "k", [])
        self.assertEqual((r["attacks"], c.queries), ({}, []))


if __name__ == "__main__":
    unittest.main()
