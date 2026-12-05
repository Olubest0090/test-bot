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
        self.assertIn("**Ours lost:** 100 soldiers, 5 tanks", text)
        self.assertIn("**Enemy lost:** 400 soldiers", text)

    def test_enemy_attack_on_us_is_not_ours(self):
        a = atk(2, 1, att_id=900, def_id=1)
        _, _, ours = attacks.describe_attack(war("offense"), a, url)
        self.assertFalse(ours)

    def test_missing_fields_are_fine(self):
        a = {"id": 3, "date": NOW.isoformat(), "type": "FORTIFY", "att_id": 1}
        title, lines, _ = attacks.describe_attack(war(), a, url)
        self.assertIn("Fortify", title)
        self.assertEqual(len(lines), 2)  # actor line + time


class LossTests(unittest.TestCase):
    def text(self, kind, **kw):
        a = atk(1, 1, type=kind, success=2, **kw)
        return "\n".join(attacks.describe_attack(war("offense"), a, url)[1])

    def test_airstrike_shows_both_sides_even_when_zero(self):
        t = self.text("AIRVINFRA", attcas1=0, defcas1=0, infradestroyed=15.12)
        self.assertIn("**Ours lost:** no losses", t)
        self.assertIn("**Enemy lost:** no losses", t)
        self.assertIn("**Infra destroyed:** 15.12", t)

    def test_airstrike_targeting_units(self):
        t = self.text("AIRVTANKS", attcas1=12, defcas1=8, defcas2=140)
        self.assertIn("**Ours lost:** 12 aircraft", t)
        self.assertIn("**Enemy lost:** 8 aircraft, 140 tanks", t)

    def test_naval(self):
        t = self.text("NAVAL", attcas1=2, defcas1=3)
        self.assertIn("**Ours lost:** 2 ships", t)
        self.assertIn("**Enemy lost:** 3 ships", t)

    def test_missing_casualty_fields_show_no_loss_lines(self):
        self.assertNotIn("lost:", self.text("AIRVINFRA"))

    def test_missile_has_no_unit_losses(self):
        self.assertNotIn("lost:", self.text("MISSILE", attcas1=0, defcas1=0))

    def test_enemy_military_now(self):
        a = atk(1, 1, success=3)
        now = {"nation_name": "Enemy", "soldiers": 12300, "tanks": 450, "aircraft": 210,
               "ships": 30, "missiles": 4, "nukes": 0}
        t = "\n".join(attacks.describe_attack(war("offense"), a, url, enemy_now=now)[1])
        self.assertIn("**Enemy military now:** `12,300", t)
        self.assertIn(attacks.military_text(now), t)
        self.assertIn(" 4 ", attacks.military_text(now) + " ")  # missiles shown only when > 0
        plain = "\n".join(attacks.describe_attack(war("offense"), a, url)[1])
        self.assertNotIn("military now", plain)

    def test_enemy_military_label_when_enemy_attacks_us(self):
        a = atk(2, 1, att_id=900, def_id=1, success=1)
        now = {"nation_name": "Enemy", "soldiers": 1, "tanks": 2, "aircraft": 3, "ships": 4}
        t = "\n".join(attacks.describe_attack(war("offense"), a, url, enemy_now=now)[1])
        self.assertIn("**Enemy military now:**", t)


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
