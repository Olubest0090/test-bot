import unittest

from utils import pw_attacks, war_end
from utils.pw_api import PWApiError


def url(n):
    return f"https://example/nation/{n}"


def war():
    return {
        "id": 7, "_side": "offense",
        "attacker": {"id": 1, "nation_name": "Ours", "alliance": {"name": "Evergreen"}},
        "defender": {"id": 900, "nation_name": "Enemy", "alliance": {"name": "Them"}},
    }


def victory(aid=10, **kw):
    return {"id": aid, "type": "VICTORY", "att_id": 1, "def_id": 900, "victor": 1,
            "moneystolen": 2500000, "loot_info": "Ours looted $2,500,000, 5,000 steel", **kw}


def alliance_loot(aid=11, **kw):
    return {"id": aid, "type": "ALLIANCELOOT", "att_id": 1, "def_id": 900, "victor": 1,
            "moneystolen": 750000, "loot_info": "from Them's bank", **kw}


class LootTests(unittest.TestCase):
    def test_only_new_loot_types_victory_first(self):
        raw = [alliance_loot(11), {"id": 12, "type": "GROUND"}, victory(10), victory(13)]
        got = war_end.loot_attacks(raw, seen_ids={13})
        self.assertEqual([a["id"] for a in got], [10, 11])

    def test_we_won_report(self):
        title, lines, we_won = war_end.describe_war_end(war(), [victory(), alliance_loot()], url)
        text = "\n".join(lines)
        self.assertTrue(we_won)
        self.assertIn("War over", title)
        self.assertIn("**Evergreen**", text)
        self.assertIn("**Looted from Enemy:** $2,500,000", text)
        self.assertIn("5,000 steel", text)
        self.assertIn("**Looted from Them (alliance bank):** $750,000", text)
        self.assertIn("**Total cash looted:** $3,250,000", text)

    def test_we_lost_report(self):
        v = victory(att_id=900, def_id=1, victor=900)
        _t, lines, we_won = war_end.describe_war_end(war(), [v], url)
        self.assertFalse(we_won)
        self.assertIn("**Looted from Ours:**", "\n".join(lines))  # the loser is OUR member

    def test_no_cash_recorded_and_unknown_winner(self):
        v = victory(moneystolen=0, victor=555, att_id=555)
        _t, lines, we_won = war_end.describe_war_end(war(), [v], url)
        self.assertIsNone(we_won)
        self.assertIn("no cash recorded", "\n".join(lines))


class ArgFake:
    def __init__(self, reject=()):
        self.reject = set(reject)
        self.queries = []

    async def _query(self, api_key, query, variables=None):
        self.queries.append(query)
        for arg in self.reject:
            if f"{arg}:" in query:
                raise PWApiError('[{\'message\': \'Unknown argument "%s" on field "Query.wars".\'}]' % arg)
        return {"wars": {"data": [{"id": 7, "attacks": [{"id": 1, "date": "2026-12-04 11:00:00", "type": "VICTORY"}]}]}}


class QueryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        pw_attacks._DROPPED.clear()
        pw_attacks._BAD_ARGS.clear()

    def test_query_arguments(self):
        live = pw_attacks.build_query(["id"])
        ended = pw_attacks.build_query(["id"], include_ended=True)
        self.assertIn("days_ago: 0", live)
        self.assertNotIn("active:", live)
        self.assertIn("active: false", ended)

    async def test_ended_war_query(self):
        c = ArgFake()
        got = await pw_attacks.fetch_war_attacks(c, "k", 7, include_ended=True)
        self.assertEqual(got[0]["type"], "VICTORY")
        self.assertIn("active: false", c.queries[0])

    async def test_unsupported_arguments_are_dropped_and_remembered(self):
        c = ArgFake(reject={"active", "days_ago"})
        got = await pw_attacks.fetch_war_attacks(c, "k", 7, include_ended=True)
        self.assertEqual(len(got), 1)
        self.assertEqual(pw_attacks._BAD_ARGS, {"active", "days_ago"})
        n = len(c.queries)
        await pw_attacks.fetch_war_attacks(c, "k", 7, include_ended=True)
        self.assertEqual(len(c.queries), n + 1)  # learned: first try works


if __name__ == "__main__":
    unittest.main()
