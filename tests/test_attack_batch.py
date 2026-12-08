import unittest

from utils import pw_attacks
from utils.pw_api import PWApiClient, PWApiError
from utils.pw_attack_batch import BATCH_SIZE, build_batch_query, fetch_attacks_for_wars


class FakeClient(PWApiClient):
    def __init__(self, script):
        super().__init__(session=None)
        self.script = list(script)
        self.calls = []

    async def _query(self, api_key, query, variables=None):
        self.calls.append((query, variables))
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def war(war_id, *attack_ids):
    return {"id": war_id, "attacks": [{"id": i, "date": "2026-12-08 06:27:00", "type": "GROUND",
                                       "att_id": 1, "def_id": 2} for i in attack_ids]}


class BatchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        pw_attacks._DROPPED.clear()
        pw_attacks._BAD_ARGS.clear()

    def tearDown(self):
        pw_attacks._DROPPED.clear()
        pw_attacks._BAD_ARGS.clear()

    async def test_many_wars_need_one_request(self):
        c = FakeClient([{"wars": {"data": [war(1, 10), war(2, 20, 21), war(3)]}}])
        loaded, failed = await fetch_attacks_for_wars(c, "k", [3, 1, 2])
        self.assertEqual(len(c.calls), 1)
        self.assertEqual(c.calls[0][1], {"id": [1, 2, 3]})
        self.assertIn("first: 3", c.calls[0][0])
        self.assertEqual({k: [a["id"] for a in v] for k, v in loaded.items()}, {1: [10], 2: [20, 21], 3: []})
        self.assertEqual(failed, [])

    async def test_dates_become_timezone_aware(self):
        c = FakeClient([{"wars": {"data": [war(1, 10)]}}])
        loaded, _ = await fetch_attacks_for_wars(c, "k", [1])
        self.assertTrue(loaded[1][0]["date"].endswith("+00:00"))

    async def test_large_lists_are_split_into_batches(self):
        ids = list(range(1, BATCH_SIZE * 2 + 2))     # 21 wars -> 3 requests
        script = [{"wars": {"data": [war(i) for i in ids[s:s + BATCH_SIZE]]}}
                  for s in range(0, len(ids), BATCH_SIZE)]
        c = FakeClient(script)
        loaded, failed = await fetch_attacks_for_wars(c, "k", ids)
        self.assertEqual(len(c.calls), 3)
        self.assertEqual(sorted(loaded), ids)

    async def test_war_missing_from_response_means_no_attacks(self):
        c = FakeClient([{"wars": {"data": [war(1, 10)]}}])
        loaded, failed = await fetch_attacks_for_wars(c, "k", [1, 2])
        self.assertEqual(loaded[2], [])
        self.assertEqual(failed, [])

    async def test_empty_input_makes_no_request(self):
        c = FakeClient([])
        self.assertEqual(await fetch_attacks_for_wars(c, "k", []), ({}, []))
        self.assertEqual(c.calls, [])

    async def test_unknown_field_is_dropped_and_retried(self):
        err = PWApiError("[{'message': 'Cannot query field \"loot_info\" on type \"WarAttack\".'}]")
        c = FakeClient([err, {"wars": {"data": [war(1, 10)]}}])
        loaded, failed = await fetch_attacks_for_wars(c, "k", [1])
        self.assertEqual(len(c.calls), 2)
        self.assertIn("loot_info", c.calls[0][0])
        self.assertNotIn("loot_info", c.calls[1][0])
        self.assertIn("loot_info", pw_attacks._DROPPED)   # learned for later cycles too
        self.assertEqual(failed, [])

    async def test_unknown_days_ago_argument_is_dropped(self):
        err = PWApiError("[{'message': 'Unknown argument \"days_ago\" on field \"wars\"'}]")
        c = FakeClient([err, {"wars": {"data": [war(1)]}}])
        await fetch_attacks_for_wars(c, "k", [1])
        self.assertIn("days_ago", c.calls[0][0])
        self.assertNotIn("days_ago", c.calls[1][0])

    async def test_failed_batch_falls_back_to_one_request_per_war(self):
        c = FakeClient([PWApiError("some other API error"),
                        {"wars": {"data": [war(1, 10)]}},      # war 1 alone
                        PWApiError("boom")])                    # war 2 alone fails
        loaded, failed = await fetch_attacks_for_wars(c, "k", [1, 2])
        self.assertEqual(len(c.calls), 3)
        self.assertEqual([a["id"] for a in loaded[1]], [10])
        self.assertNotIn(2, loaded)
        self.assertEqual(failed, [2])

    def test_query_shape(self):
        q = build_batch_query(["id", "date"], 4)
        self.assertIn("wars(id: $id, first: 4, days_ago: 0)", q)
        self.assertIn("attacks { id date }", q)


if __name__ == "__main__":
    unittest.main()
