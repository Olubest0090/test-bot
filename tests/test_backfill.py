import unittest
from datetime import datetime, timedelta, timezone

from utils.backfill import plan_backfill

NOW = datetime(2026, 12, 8, 6, 30, tzinfo=timezone.utc)


def iso(minutes_ago):
    return (NOW - timedelta(minutes=minutes_ago)).isoformat()


def attack(attack_id, minutes_ago, kind="GROUND"):
    return {"id": attack_id, "date": iso(minutes_ago), "type": kind, "att_id": 1, "def_id": 2}


WARS = {100: {"id": 100, "_side": "offense"}, 200: {"id": 200, "_side": "defense"}}


def plan(loaded, **kw):
    kw.setdefault("now", NOW)
    kw.setdefault("hours", 2)
    kw.setdefault("seen_ids", set())
    return plan_backfill(loaded, WARS, **kw)


def ids(result):
    return [a["id"] for _w, a in result["attacks"]]


class BackfillTests(unittest.TestCase):
    def test_only_the_window_is_selected_oldest_first(self):
        r = plan({100: [attack(3, 5), attack(1, 119), attack(2, 121), attack(4, 60)]})
        self.assertEqual(ids(r), [1, 4, 3])                 # 121 min ago is outside 2h
        self.assertEqual(r["stats"]["loaded"], 4)
        self.assertEqual(r["stats"]["in_window"], 3)

    def test_window_follows_the_hours_argument(self):
        r = plan({100: [attack(1, 50), attack(2, 10)]}, hours=0.5)
        self.assertEqual(ids(r), [2])

    def test_already_posted_are_skipped_unless_repost(self):
        loaded = {100: [attack(1, 10), attack(2, 20)]}
        r = plan(loaded, seen_ids={1})
        self.assertEqual(ids(r), [2])
        self.assertEqual(r["stats"]["already_posted"], 1)
        r = plan(loaded, seen_ids={1}, repost=True)
        self.assertEqual(ids(r), [2, 1])
        self.assertEqual(r["stats"]["already_posted"], 0)

    def test_final_loot_is_left_to_the_war_end_report(self):
        r = plan({100: [attack(1, 10, "VICTORY"), attack(2, 10, "ALLIANCELOOT"), attack(3, 10, "AIRVAIR")]})
        self.assertEqual(ids(r), [3])
        self.assertEqual(r["stats"]["loot_skipped"], 2)

    def test_several_wars_are_merged_and_sorted_by_time(self):
        r = plan({100: [attack(1, 30), attack(3, 10)], 200: [attack(2, 20)]})
        self.assertEqual(ids(r), [1, 2, 3])
        self.assertEqual([w["id"] for w, _a in r["attacks"]], [100, 200, 100])

    def test_unreadable_attacks_are_counted_not_crashing(self):
        r = plan({100: [{"id": 1, "date": "garbage", "type": "GROUND"}, {"id": None, "date": iso(5)}, attack(2, 5)]})
        self.assertEqual(ids(r), [2])
        self.assertEqual(r["stats"]["unreadable"], 2)

    def test_per_war_summary_has_count_and_newest(self):
        r = plan({100: [attack(1, 30), attack(2, 10)], 200: []})
        self.assertEqual(r["per_war"][100]["loaded"], 2)
        self.assertEqual(r["per_war"][100]["newest"], NOW - timedelta(minutes=10))
        self.assertEqual(r["per_war"][200], {"loaded": 0, "newest": None})

    def test_newest_is_reported_even_when_outside_the_window(self):
        r = plan({100: [attack(1, 300)]})
        self.assertEqual(ids(r), [])
        self.assertEqual(r["per_war"][100]["newest"], NOW - timedelta(minutes=300))

    def test_limit_keeps_the_newest(self):
        r = plan({100: [attack(i, 100 - i) for i in range(1, 11)]}, limit=4)
        self.assertEqual(ids(r), [7, 8, 9, 10])
        self.assertEqual(r["truncated"], 6)

    def test_unknown_war_is_ignored(self):
        r = plan({999: [attack(1, 5)]})
        self.assertEqual(ids(r), [])

    def test_empty(self):
        r = plan({})
        self.assertEqual((r["attacks"], r["truncated"]), ([], 0))


if __name__ == "__main__":
    unittest.main()
