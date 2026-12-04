import unittest
from datetime import datetime, timedelta, timezone

from utils import attack_state, attacks, pw_attacks
from utils.pw_api import PWApiError

NOW = datetime(2026, 12, 4, 12, 0, 0, tzinfo=timezone.utc)


def url(nid):
    return f"https://example/nation/{nid}"


def atk(aid, minutes_ago, **kw):
    when = (NOW - timedelta(minutes=minutes_ago)).isoformat()
    return {"id": aid, "date": when, "type": "GROUND", "att_id": 1, "def_id": 900, **kw}


def war(side="offense"):
    return {
        "id": 7, "_side": side,
        "attacker": {"id": 1, "nation_name": "Ours", "alliance": {"name": "Evergreen"}},
        "defender": {"id": 900, "nation_name": "Enemy", "alliance": {"name": "Them"}},
    }


class FreshAttackTests(unittest.TestCase):
    def test_filters_and_orders(self):
        raw = [atk(3, 5), atk(1, 20), atk(2, 31), atk(4, 2), {"id": 5, "date": "bad"}, {"date": "x"}]
        got = attacks.fresh_attacks(raw, now=NOW, seen_ids={4})
        self.assertEqual([a["id"] for a in got], [1, 3])  # 2 too old, 4 seen, rest unreadable

    def test_naive_timestamp_does_not_crash(self):
        naive = {"id": 9, "date": "2026-12-04 11:55:00", "type": "GROUND"}
        self.assertEqual([a["id"] for a in attacks.fresh_attacks([naive], now=NOW, seen_ids=set())], [9])

    def test_sides(self):
        enemy, ours = attacks.enemy_and_ours(war("offense"))
        self.assertEqual((enemy["id"], ours["id"]), (900, 1))
        enemy, ours = attacks.enemy_and_ours(war("defense"))
        self.assertEqual((enemy["id"], ours["id"]), (1, 900))

    def test_internal(self):
        w = {"attacker": {"alliance_id": 5}, "defender": {"alliance_id": 5}}
        self.assertTrue(attacks.is_internal_war(w, 5))
        w["defender"]["alliance_id"] = 6
        self.assertFalse(attacks.is_internal_war(w, 5))


class DescribeTests(unittest.TestCase):
    def test_our_offensive_ground_attack(self):
        a = atk(1, 1, success=3, moneystolen=1500000, attcas1=100, attcas2=5, defcas1=400)
        title, lines, ours = attacks.describe_attack(war("offense"), a, url)
        self.assertTrue(ours)
        self.assertIn("Ground", title)
        text = "\n".join(lines)
        self.assertIn("Immense Triumph", text)
        self.assertIn("$1,500,000", text)
        self.assertIn("100 soldiers, 5 tanks", text)
        self.assertIn("400 soldiers", text)

    def test_enemy_attack_on_us_is_not_ours(self):
        a = atk(2, 1, att_id=900, def_id=1)
        _, _, ours = attacks.describe_attack(war("offense"), a, url)
        self.assertFalse(ours)

    def test_missing_fields_are_fine(self):
        a = {"id": 3, "date": NOW.isoformat(), "type": "FORTIFY", "att_id": 1}
        title, lines, _ = attacks.describe_attack(war(), a, url)
        self.assertIn("Fortify", title)
        self.assertEqual(len(lines), 2)  # actor line + time


class FakeClient:
    def __init__(self, reject=()):
        self.reject = set(reject)
        self.queries = []

    async def _query(self, api_key, query, variables=None):
        self.queries.append(query)
        for f in self.reject:
            if f" {f} " in f" {query} ":
                raise PWApiError("[{'message': 'Cannot query field \"%s\" on type \"WarAttack\".'}]" % f)
        return {"wars": {"data": [{"id": 7, "attacks": [{"id": 1, "date": "2026-12-04 11:00:00", "type": "GROUND"}]}]}}


class FetchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        pw_attacks._DROPPED.clear()

    async def test_drops_rejected_fields_and_retries(self):
        c = FakeClient(reject={"moneystolen", "infradestroyed"})
        got = await pw_attacks.fetch_war_attacks(c, "k", 7)
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["date"], "2026-12-04T11:00:00+00:00")
        self.assertEqual(pw_attacks._DROPPED, {"moneystolen", "infradestroyed"})
        self.assertEqual(len(c.queries), 3)
        await pw_attacks.fetch_war_attacks(c, "k", 7)
        self.assertEqual(len(c.queries), 4)  # learned: no more failed attempts

    async def test_required_field_error_is_raised(self):
        c = FakeClient(reject={"date"})
        with self.assertRaises(PWApiError):
            await pw_attacks.fetch_war_attacks(c, "k", 7)

    async def test_other_errors_are_raised(self):
        class Down:
            async def _query(self, *a, **k):
                raise PWApiError("rate limited")

        with self.assertRaises(PWApiError):
            await pw_attacks.fetch_war_attacks(Down(), "k", 7)


class StateTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        attack_state._memory.clear()

    async def test_roundtrip_per_guild(self):
        from utils import database

        database._client = None
        await attack_state.mark_seen(1, [10, 11])
        self.assertEqual(await attack_state.seen_among(1, [10, 11, 12]), {10, 11})
        self.assertEqual(await attack_state.seen_among(2, [10]), set())


if __name__ == "__main__":
    unittest.main()
