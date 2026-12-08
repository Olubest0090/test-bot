import unittest

from tests.test_warattacks import FakeClient, direct_ok, nested_ok, reset, row
from utils import pw_attack_batch as batch
from utils.pw_api import PWApiError


class AdaptiveFeedTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        reset()
        batch._MODE.update({"cross": False, "last_probe": None})
        self.clock = [1000.0]
        batch._now = lambda: self.clock[0]

    def tearDown(self):
        import time
        batch._now = time.monotonic
        reset()
        batch._MODE.update({"cross": False, "last_probe": None})

    async def test_empty_input(self):
        c = FakeClient()
        self.assertEqual(await batch.fetch_attacks_for_wars(c, "k", []), ({}, []))
        self.assertEqual(c.queries, [])

    async def test_one_request_for_many_wars(self):
        c = FakeClient(direct=[direct_ok(row(1, 100), row(2, 200))])
        attacks, failed = await batch.fetch_attacks_for_wars(c, "k", [200, 100])
        self.assertEqual(len(c.queries), 1)
        self.assertEqual({k: [a["id"] for a in v] for k, v in attacks.items()}, {100: [1], 200: [2]})
        self.assertEqual(failed, [])

    async def test_direct_failure_uses_old_route(self):
        c = FakeClient(direct=[PWApiError("nope")], nested=[nested_ok(100, 5)])
        attacks, failed = await batch.fetch_attacks_for_wars(c, "k", [100])
        self.assertEqual([a["id"] for a in attacks[100]], [5])

    async def test_quiet_servers_are_probed_at_most_every_ten_minutes(self):
        # direct returns nothing, the old route agrees: nothing to switch to
        c = FakeClient(direct=[direct_ok() for _ in range(5)],
                       nested=[nested_ok(100), nested_ok(100)])
        await batch.fetch_attacks_for_wars(c, "k", [100])          # probes (first time)
        self.assertEqual(len(c.queries), 3)                         # direct + probe(direct + nested)
        await batch.fetch_attacks_for_wars(c, "k", [100])          # inside cooldown: direct only
        self.assertEqual(len(c.queries), 4)
        self.clock[0] += batch.PROBE_INTERVAL_SECONDS + 1
        await batch.fetch_attacks_for_wars(c, "k", [100])          # probes again
        self.assertEqual(len(c.queries), 7)
        self.assertFalse(batch._MODE["cross"])

    async def test_mismatch_switches_to_both_routes(self):
        c = FakeClient(direct=[direct_ok(), direct_ok(), direct_ok(row(9, 100))],
                       nested=[nested_ok(100, 7), nested_ok(100, 7)])
        attacks, _ = await batch.fetch_attacks_for_wars(c, "k", [100])
        self.assertTrue(batch._MODE["cross"])
        self.assertEqual([a["id"] for a in attacks[100]], [7])      # the probe's merged result is used
        attacks, _ = await batch.fetch_attacks_for_wars(c, "k", [100])
        self.assertEqual(sorted(a["id"] for a in attacks[100]), [7, 9])   # both routes now


if __name__ == "__main__":
    unittest.main()
