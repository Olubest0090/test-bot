import unittest

from utils.room_cleanup import EMPTY_GRACE_SECONDS, enemies_fighting, rooms_to_delete

OURS = 5


def war(side, enemy_id, enemy_alliance=9, position="MEMBER"):
    enemy = {"id": enemy_id, "alliance_id": enemy_alliance}
    ours = {"id": 1, "alliance_id": OURS}
    attacker, defender = (enemy, ours) if side == "defense" else (ours, enemy)
    return {"_side": side, "_our_position": position, "attacker": attacker, "defender": defender}


def room(enemy_id, channel_id=None):
    return {"enemy_nation_id": enemy_id, "channel_id": channel_id or enemy_id * 10}


class FightingTests(unittest.TestCase):
    def test_both_sides_count(self):
        wars = [war("defense", 50), war("offense", 60)]
        self.assertEqual(enemies_fighting(wars, OURS), {50, 60})

    def test_internal_and_applicant_wars_do_not_count(self):
        internal = {"_side": "defense", "_our_position": "MEMBER",
                    "attacker": {"id": 2, "alliance_id": OURS}, "defender": {"id": 1, "alliance_id": OURS}}
        wars = [internal, war("defense", 70, position="APPLICANT")]
        self.assertEqual(enemies_fighting(wars, OURS), set())

    def test_bad_ids_are_ignored(self):
        w = war("defense", None)
        self.assertEqual(enemies_fighting([w], OURS), set())
        self.assertEqual(enemies_fighting([], OURS), set())


class DeleteDecisionTests(unittest.TestCase):
    def test_active_enemy_is_kept(self):
        delete, timers = rooms_to_delete([room(50)], {50}, set(), {50: 0.0}, 10_000.0)
        self.assertEqual((delete, timers), ([], {}))

    def test_idle_enemy_starts_timer_but_is_not_deleted_yet(self):
        delete, timers = rooms_to_delete([room(50)], set(), set(), {}, 1000.0)
        self.assertEqual(delete, [])
        self.assertEqual(timers, {50: 1000.0})

    def test_deleted_after_grace(self):
        delete, timers = rooms_to_delete([room(50)], set(), set(), {50: 1000.0}, 1000.0 + EMPTY_GRACE_SECONDS)
        self.assertEqual([r["enemy_nation_id"] for r in delete], [50])

    def test_not_deleted_just_before_grace_ends(self):
        delete, _ = rooms_to_delete([room(50)], set(), set(), {50: 1000.0}, 1000.0 + EMPTY_GRACE_SECONDS - 1)
        self.assertEqual(delete, [])

    def test_pending_loot_report_blocks_deletion_and_resets_timer(self):
        delete, timers = rooms_to_delete([room(50)], set(), {50}, {50: 0.0}, 99_999.0)
        self.assertEqual((delete, timers), ([], {}))

    def test_enemy_that_returns_loses_its_timer(self):
        _, timers = rooms_to_delete([room(50)], set(), set(), {}, 1000.0)
        _, timers = rooms_to_delete([room(50)], {50}, set(), timers, 1100.0)
        self.assertEqual(timers, {})
        _, timers = rooms_to_delete([room(50)], set(), set(), timers, 1200.0)
        self.assertEqual(timers, {50: 1200.0})  # the clock restarted

    def test_mixed_rooms(self):
        rooms = [room(1), room(2), room(3)]
        delete, timers = rooms_to_delete(rooms, {1}, {2}, {3: 0.0}, 10_000.0)
        self.assertEqual([r["enemy_nation_id"] for r in delete], [3])
        self.assertEqual(timers, {3: 0.0})

    def test_malformed_room_rows_are_skipped(self):
        delete, timers = rooms_to_delete([{"channel_id": 1}, {"enemy_nation_id": "x"}], set(), set(), {}, 0.0)
        self.assertEqual((delete, timers), ([], {}))


if __name__ == "__main__":
    unittest.main()
