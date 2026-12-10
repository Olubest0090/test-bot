import unittest
from datetime import datetime, timedelta, timezone

from utils import pw_wars
from utils.pw_api import PWApiClient, PWApiError


class FakeClient(PWApiClient):
    """Routes by query text: `warattacks(` and `wars(` each have their own scripted replies."""

    def __init__(self, wars=None, attacks=None):
        super().__init__(session=None)
        self.wars = list(wars or [])
        self.attacks = list(attacks or [])
        self.queries = []

    async def _query(self, api_key, query, variables=None):
        self.queries.append(query)
        script = self.attacks if "warattacks(" in query else self.wars
        item = script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def raw_war(war_id, att, defn, att_aa=0, def_aa=0):
    return {"id": str(war_id), "date": "2026-12-05T10:00:00+00:00", "turns_left": 10, "att_id": str(att),
            "def_id": str(defn), "att_alliance_id": str(att_aa), "def_alliance_id": str(def_aa),
            "attacker": {"id": str(att), "nation_name": f"N{att}", "alliance_id": str(att_aa),
                         "alliance": {"name": f"AA{att_aa}"}},
            "defender": {"id": str(defn), "nation_name": f"N{defn}", "alliance_id": str(def_aa),
                         "alliance": {"name": f"AA{def_aa}"}}}


def wars_reply(*rows, more=None):
    block = {"data": list(rows)}
    if more is not None:
        block["paginatorInfo"] = {"hasMorePages": more}
    return {"wars": block}


def attack_row(attack_id, war_id, date="2026-12-08 06:27:00"):
    return {"id": str(attack_id), "war_id": str(war_id), "date": date, "type": "GROUND", "att_id": "1", "def_id": "2"}


def attacks_reply(*rows, more=None):
    block = {"data": list(rows)}
    if more is not None:
        block["paginatorInfo"] = {"hasMorePages": more}
    return {"warattacks": block}


def reset_state():
    pw_wars._ATTACK_STATE.update({"dropped": set(), "ordered": True, "paged": True, "info": True})


class HelperTests(unittest.TestCase):
    def test_days_for_window(self):
        now = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)
        self.assertEqual(pw_wars.days_for_window(now - timedelta(days=7), now), 8)
        self.assertEqual(pw_wars.days_for_window(now - timedelta(hours=2), now), 2)
        self.assertEqual(pw_wars.days_for_window(now + timedelta(hours=2), now), 1)

    def test_normalise_war_makes_ints_and_flattens(self):
        w = pw_wars.normalise_war(raw_war(5, 1, 2, 10, 20))
        self.assertEqual((w["id"], w["att_id"], w["def_id"], w["att_aa"], w["def_aa"]), (5, 1, 2, 10, 20))
        self.assertEqual((w["att_name"], w["def_aa_name"]), ("N1", "AA20"))

    def test_normalise_war_falls_back_to_nested_ids(self):
        raw = {"id": 1, "attacker": {"id": 7, "nation_name": "A", "alliance_id": 3}, "defender": {"id": 8}}
        w = pw_wars.normalise_war(raw)
        self.assertEqual((w["att_id"], w["def_id"], w["att_aa"], w["def_aa"]), (7, 8, 3, 0))

    def test_wars_query_shape(self):
        q = pw_wars.build_wars_query("id", alliance_ids=[20, 10], nation_ids=[], days_ago=8, first=100, page=2,
                                     active=False, with_info=True)
        self.assertIn("alliance_id: [10, 20]", q)
        self.assertIn("days_ago: 8", q)
        self.assertIn("active: false", q)
        self.assertIn("first: 100, page: 2", q)
        self.assertIn("paginatorInfo { hasMorePages }", q)
        bare = pw_wars.build_wars_query("id", alliance_ids=[], nation_ids=[], days_ago=3, first=100, page=1,
                                        active=None, with_info=False)
        self.assertNotIn("alliance_id: [", bare)
        self.assertNotIn("active", bare)
        self.assertNotIn("paginatorInfo", bare)


class FetchWarsTests(unittest.IsolatedAsyncioTestCase):
    async def test_active_and_finished_are_merged_without_duplicates(self):
        c = FakeClient(wars=[wars_reply(raw_war(1, 1, 2), raw_war(2, 3, 4)),
                             wars_reply(raw_war(2, 3, 4), raw_war(3, 5, 6))])
        wars, notes = await pw_wars.fetch_wars(c, "k", alliance_ids=[10, 20], days_ago=8)
        self.assertEqual(sorted(w["id"] for w in wars), [1, 2, 3])
        self.assertEqual(notes, [])
        self.assertIn("alliance_id: [10, 20]", c.queries[0])
        self.assertIn("days_ago: 8", c.queries[0])
        self.assertIn("active: true", c.queries[0])
        self.assertIn("active: false", c.queries[1])

    async def test_paging(self):
        c = FakeClient(wars=[wars_reply(raw_war(1, 1, 2), more=True), wars_reply(raw_war(2, 3, 4), more=False),
                             wars_reply()])
        wars, _ = await pw_wars.fetch_wars(c, "k", days_ago=3)
        self.assertEqual(sorted(w["id"] for w in wars), [1, 2])
        self.assertIn("page: 1", c.queries[0])
        self.assertIn("page: 2", c.queries[1])
        self.assertIn("active: false", c.queries[2])

    async def test_schema_fallback_uses_the_smaller_query(self):
        err = PWApiError("[{'message': 'Cannot query field \"att_alliance_id\" on type \"War\".'}]")
        c = FakeClient(wars=[err, wars_reply(raw_war(1, 1, 2)), wars_reply()])
        wars, _ = await pw_wars.fetch_wars(c, "k", days_ago=3)
        self.assertEqual([w["id"] for w in wars], [1])
        self.assertIn("att_alliance_id", c.queries[0])
        self.assertNotIn("att_alliance_id", c.queries[1])

    async def test_active_filter_rejected_falls_back_to_one_unfiltered_pass(self):
        err = PWApiError("[{'message': 'Unknown argument \"active\" on field \"Query.wars\".'}]")
        c = FakeClient(wars=[err, err, err, wars_reply(raw_war(1, 1, 2))])
        wars, notes = await pw_wars.fetch_wars(c, "k", days_ago=3)
        self.assertEqual([w["id"] for w in wars], [1])
        self.assertTrue(any("active" in n for n in notes))
        self.assertNotIn("active:", c.queries[-1])

    async def test_other_errors_propagate(self):
        c = FakeClient(wars=[PWApiError("boom")])
        with self.assertRaises(PWApiError):
            await pw_wars.fetch_wars(c, "k", days_ago=3)

    async def test_alliance_and_nation_filters_are_separate_queries(self):
        c = FakeClient(wars=[wars_reply(raw_war(1, 1, 2)), wars_reply(), wars_reply(raw_war(9, 7, 8)), wars_reply()])
        wars, _ = await pw_wars.fetch_wars(c, "k", alliance_ids=[10], nation_ids=[7], days_ago=3)
        self.assertEqual(sorted(w["id"] for w in wars), [1, 9])
        self.assertIn("alliance_id: [10]", c.queries[0])
        self.assertNotIn("nation_id: [", c.queries[0])
        self.assertIn("nation_id: [7]", c.queries[2])
        self.assertNotIn("alliance_id: [", c.queries[2])

    async def test_wars_without_ids_are_dropped(self):
        c = FakeClient(wars=[wars_reply(raw_war(1, 1, 2), {"id": "5"}), wars_reply()])
        wars, _ = await pw_wars.fetch_wars(c, "k", days_ago=3)
        self.assertEqual([w["id"] for w in wars], [1])

    async def test_page_limit_is_reported(self):
        original = pw_wars.MAX_WAR_PAGES
        pw_wars.MAX_WAR_PAGES = 2
        try:
            c = FakeClient(wars=[wars_reply(raw_war(1, 1, 2), more=True), wars_reply(raw_war(2, 3, 4), more=True),
                                 wars_reply()])
            _, notes = await pw_wars.fetch_wars(c, "k", days_ago=3)
        finally:
            pw_wars.MAX_WAR_PAGES = original
        self.assertTrue(any("stopped after 2 pages" in n for n in notes))


class FetchAttacksTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        reset_state()

    tearDown = setUp

    async def test_groups_by_war_and_normalises_dates(self):
        c = FakeClient(attacks=[attacks_reply(attack_row(1, 10), attack_row(2, 10), attack_row(3, 11))])
        out, notes = await pw_wars.fetch_attacks(c, "k", [11, 10, 12])
        self.assertEqual({k: [a["id"] for a in v] for k, v in out.items()}, {10: ["1", "2"], 11: ["3"], 12: []})
        self.assertTrue(out[10][0]["date"].endswith("+00:00"))
        self.assertEqual(notes, [])
        self.assertEqual(len(c.queries), 1)
        self.assertIn("war_id: [10, 11, 12]", c.queries[0])

    async def test_many_wars_are_split_into_chunks(self):
        ids = list(range(1, 8))                                  # 7 wars, 5 per chunk -> 2 queries
        c = FakeClient(attacks=[attacks_reply(), attacks_reply()])
        await pw_wars.fetch_attacks(c, "k", ids)
        self.assertEqual(len(c.queries), 2)
        self.assertIn("war_id: [1, 2, 3, 4, 5]", c.queries[0])
        self.assertIn("war_id: [6, 7]", c.queries[1])

    async def test_paging(self):
        c = FakeClient(attacks=[attacks_reply(attack_row(1, 10), more=True), attacks_reply(attack_row(2, 10), more=False)])
        out, _ = await pw_wars.fetch_attacks(c, "k", [10])
        self.assertEqual([a["id"] for a in out[10]], ["1", "2"])
        self.assertIn("page: 1", c.queries[0])
        self.assertIn("page: 2", c.queries[1])

    async def test_rows_for_other_wars_are_ignored(self):
        c = FakeClient(attacks=[attacks_reply(attack_row(1, 10), attack_row(2, 99))])
        out, _ = await pw_wars.fetch_attacks(c, "k", [10])
        self.assertEqual(list(out), [10])
        self.assertEqual(len(out[10]), 1)

    async def test_rejected_optional_field_is_dropped_and_remembered(self):
        err = PWApiError("[{'message': 'Cannot query field \"food_looted\" on type \"WarAttack\".'}]")
        c = FakeClient(attacks=[err, attacks_reply(attack_row(1, 10)), attacks_reply()])
        await pw_wars.fetch_attacks(c, "k", [10])
        self.assertIn("food_looted", c.queries[0])
        self.assertNotIn("food_looted", c.queries[1])
        await pw_wars.fetch_attacks(c, "k", [10])
        self.assertNotIn("food_looted", c.queries[2])

    async def test_rejected_required_field_raises(self):
        err = PWApiError("[{'message': 'Cannot query field \"war_id\" on type \"WarAttack\".'}]")
        with self.assertRaises(PWApiError):
            await pw_wars.fetch_attacks(FakeClient(attacks=[err]), "k", [10])

    async def test_order_by_and_paginator_info_rejections_are_handled(self):
        e1 = PWApiError("[{'message': 'Unknown argument \"orderBy\" on field \"Query.warattacks\".'}]")
        e2 = PWApiError("[{'message': 'Cannot query field \"paginatorInfo\" on type \"WarAttackPaginator\".'}]")
        c = FakeClient(attacks=[e1, e2, attacks_reply(attack_row(1, 10))])
        out, _ = await pw_wars.fetch_attacks(c, "k", [10])
        self.assertEqual(len(out[10]), 1)
        self.assertNotIn("orderBy", c.queries[-1])
        self.assertNotIn("paginatorInfo", c.queries[-1])

    async def test_page_argument_rejected_notes_incomplete_data(self):
        err = PWApiError("[{'message': 'Unknown argument \"page\" on field \"Query.warattacks\".'}]")
        rows = [attack_row(i, 10) for i in range(pw_wars.ATTACKS_PER_PAGE)]
        c = FakeClient(attacks=[err, attacks_reply(*rows)])
        out, notes = await pw_wars.fetch_attacks(c, "k", [10])
        self.assertEqual(len(out[10]), pw_wars.ATTACKS_PER_PAGE)
        self.assertNotIn("page:", c.queries[-1])
        self.assertTrue(any("paging" in n for n in notes))

    async def test_total_limit_is_reported(self):
        original = pw_wars.MAX_TOTAL_ATTACKS
        pw_wars.MAX_TOTAL_ATTACKS = 2
        try:
            c = FakeClient(attacks=[attacks_reply(attack_row(1, 10), attack_row(2, 10), more=True)])
            out, notes = await pw_wars.fetch_attacks(c, "k", [10])
        finally:
            pw_wars.MAX_TOTAL_ATTACKS = original
        self.assertEqual(len(out[10]), 2)
        self.assertTrue(any("stopped at" in n for n in notes))

    async def test_other_errors_propagate(self):
        with self.assertRaises(PWApiError):
            await pw_wars.fetch_attacks(FakeClient(attacks=[PWApiError("boom")]), "k", [10])

    async def test_empty_input(self):
        c = FakeClient()
        self.assertEqual(await pw_wars.fetch_attacks(c, "k", []), ({}, []))
        self.assertEqual(c.queries, [])


if __name__ == "__main__":
    unittest.main()
