import asyncio
import unittest

from utils import database as db
from utils import war_alerts, war_rooms

GUILD = 111
OUR_ALLIANCE = 5


def war(wid, side, attacker_id=900, defender_id=1, att_alliance=77, def_alliance=OUR_ALLIANCE, pos="MEMBER"):
    return {
        "id": wid, "_side": side, "_our_position": pos, "turns_left": 50,
        "attacker": {"id": attacker_id, "nation_name": f"Enemy{attacker_id}", "alliance_id": att_alliance},
        "defender": {"id": defender_id, "nation_name": f"Ours{defender_id}", "alliance_id": def_alliance},
    }


class Harness:
    """Fake Discord side: records alerts/rooms, can be told to fail."""

    def __init__(self):
        self.alerts = []
        self.rooms_created = []
        self.fail_send = False
        self.fail_room = False

    async def send(self, side, w, room_id, room_note):
        if self.fail_send:
            return False
        self.alerts.append((w["id"], side, room_id, room_note))
        return True

    async def ensure(self, w):
        if self.fail_room:
            raise RuntimeError("Missing Permissions")
        # The room belongs to the ENEMY: the attacker on defense, the defender on offense.
        enemy = w["attacker"] if w["_side"] == "defense" else w["defender"]

        async def exists(_cid):
            return True

        async def create(e):
            cid = 5000 + int(e["id"])
            self.rooms_created.append(e["id"])
            return cid, 1, 2

        cid, _ = await war_rooms.ensure_room(db, GUILD, enemy, channel_exists=exists, create_room=create)
        return cid


async def poll(h, wars, cfg=None, rooms=True):
    cfg = cfg if cfg is not None else {"defense_channel_id": 1, "offensive_channel_id": 2}
    return await war_alerts.process_guild_wars(
        db, GUILD, cfg, wars, our_alliance_id=OUR_ALLIANCE,
        rooms_enabled=rooms, send_alert=h.send, ensure_room=h.ensure,
    )


class AlertTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        db._client = None
        for k in db._memory:
            db._memory[k].clear()
        war_rooms._LOCKS.clear()

    async def test_first_run_baselines_silently(self):
        h = Harness()
        r = await poll(h, [war(1, "defense"), war(2, "offense")])
        self.assertEqual(r.baselined, 2)
        self.assertEqual(h.alerts, [])
        self.assertEqual(h.rooms_created, [])

    async def test_new_defensive_war_alerts_once_and_creates_room(self):
        h = Harness()
        await poll(h, [])  # baseline (nothing active)
        w = war(10, "defense")
        r1 = await poll(h, [w])
        r2 = await poll(h, [w])  # next polling cycle
        r3 = await poll(h, [w])
        self.assertEqual(len(h.alerts), 1)
        self.assertEqual(h.alerts[0][:2], (10, "defense"))
        self.assertEqual(h.alerts[0][2], 5900)  # room id included in the alert
        self.assertEqual(h.rooms_created, [900])
        self.assertEqual(len(r1.sent), 1)
        self.assertEqual(r2.sent, [])
        self.assertEqual(r3.sent, [])

    async def test_restart_does_not_repeat(self):
        h = Harness()
        await poll(h, [])
        w = war(10, "defense")
        await poll(h, [w])
        h2 = Harness()  # "restart": new process objects, same database
        await poll(h2, [w])
        self.assertEqual(h2.alerts, [])
        self.assertEqual(h2.rooms_created, [])

    async def test_pre_existing_wars_not_announced_after_baseline(self):
        h = Harness()
        existing = [war(1, "defense"), war(2, "offense")]
        await poll(h, existing)           # baseline
        await poll(h, existing)           # later polls
        self.assertEqual(h.alerts, [])
        new = existing + [war(3, "defense", attacker_id=901)]
        await poll(h, new)
        self.assertEqual([a[0] for a in h.alerts], [3])

    async def test_offensive_war_creates_room_for_the_target(self):
        h = Harness()
        await poll(h, [])
        await poll(h, [war(20, "offense", attacker_id=1, defender_id=800, att_alliance=OUR_ALLIANCE, def_alliance=77)])
        self.assertEqual(len(h.alerts), 1)
        self.assertEqual(h.alerts[0][1], "offense")
        self.assertEqual(h.alerts[0][2], 5800)  # the room of the TARGET (enemy 800)
        self.assertEqual(h.rooms_created, [800])

    async def test_offense_and_defense_against_same_enemy_share_one_room(self):
        h = Harness()
        await poll(h, [])
        # Enemy 900 attacks our member 1 (defense) and our member 2 attacks enemy 900 (offense).
        wars = [
            war(11, "defense", attacker_id=900, defender_id=1),
            war(12, "offense", attacker_id=2, defender_id=900, att_alliance=OUR_ALLIANCE, def_alliance=77),
        ]
        r = await poll(h, wars)
        self.assertEqual(h.rooms_created, [900])  # one room, created once
        self.assertEqual([x[2] for x in h.alerts], [5900, 5900])
        self.assertEqual(len(r.rooms), 2)

    async def test_each_side_announced_independently(self):
        h = Harness()
        await poll(h, [])
        internal = [war(30, "defense", attacker_id=2, defender_id=1, att_alliance=OUR_ALLIANCE),
                    war(30, "offense", attacker_id=2, defender_id=1, att_alliance=OUR_ALLIANCE)]
        await poll(h, internal)
        await poll(h, internal)
        self.assertEqual(sorted(a[1] for a in h.alerts), ["defense", "offense"])
        self.assertEqual(h.rooms_created, [])  # no room for a war between our own members

    async def test_failed_send_is_retried_and_not_marked(self):
        h = Harness()
        await poll(h, [])
        w = war(40, "defense")
        h.fail_send = True
        r1 = await poll(h, [w])
        self.assertEqual(r1.sent, [])
        self.assertEqual(len(r1.failed), 1)
        self.assertFalse(await db.is_war_alerted(GUILD, 40, "alerted_defense"))
        h.fail_send = False
        r2 = await poll(h, [w])
        self.assertEqual(len(r2.sent), 1)
        self.assertEqual(h.rooms_created, [900])   # room reused on retry, not duplicated
        r3 = await poll(h, [w])
        self.assertEqual(r3.sent, [])

    async def test_send_exception_is_retried(self):
        h = Harness()
        await poll(h, [])

        async def boom(*a):
            raise RuntimeError("discord down")

        r = await war_alerts.process_guild_wars(
            db, GUILD, {"defense_channel_id": 1}, [war(41, "defense")], our_alliance_id=OUR_ALLIANCE,
            rooms_enabled=False, send_alert=boom)
        self.assertEqual(len(r.failed), 1)
        self.assertFalse(await db.is_war_alerted(GUILD, 41, "alerted_defense"))

    async def test_room_failure_still_alerts_with_note(self):
        h = Harness()
        await poll(h, [])
        h.fail_room = True
        r = await poll(h, [war(50, "defense")])
        self.assertEqual(len(r.sent), 1)
        self.assertIsNone(h.alerts[0][2])
        self.assertIn("Missing Permissions", h.alerts[0][3])

    async def test_rooms_disabled(self):
        h = Harness()
        await poll(h, [])
        await poll(h, [war(60, "defense")], rooms=False)
        self.assertEqual(h.rooms_created, [])
        self.assertEqual(len(h.alerts), 1)

    async def test_no_channel_configured_does_not_mark(self):
        h = Harness()
        await poll(h, [])
        r = await poll(h, [war(70, "defense")], cfg={})
        self.assertEqual(r.sent, [])
        self.assertEqual(r.skipped_no_channel, 1)
        self.assertFalse(await db.is_war_alerted(GUILD, 70, "alerted_defense"))
        # once the channel is configured it is announced
        r2 = await poll(h, [war(70, "defense")])
        self.assertEqual(len(r2.sent), 1)

    async def test_applicants_ignored(self):
        h = Harness()
        await poll(h, [])
        await poll(h, [war(80, "defense", pos="APPLICANT")])
        self.assertEqual(h.alerts, [])

    async def test_state_table_missing_fails_closed(self):
        h = Harness()
        original = db.get_war_alert_state

        async def broken(_gid):
            raise RuntimeError('relation "war_alert_state" does not exist')

        db.get_war_alert_state = broken
        try:
            r = await poll(h, [war(90, "defense")])
        finally:
            db.get_war_alert_state = original
        self.assertIsNotNone(r.state_error)
        self.assertEqual(h.alerts, [])

    async def test_existing_flags_survive_baseline(self):
        # 8 rows already exist in the live DB from the old bot: they must stay.
        await db.mark_war_alerted(GUILD, 5, "alerted_defense")
        h = Harness()
        await poll(h, [war(5, "offense")])  # baseline marks the offensive flag only
        self.assertTrue(await db.is_war_alerted(GUILD, 5, "alerted_defense"))
        self.assertTrue(await db.is_war_alerted(GUILD, 5, "alerted_offensive"))

    async def test_two_guilds_are_independent(self):
        await db.mark_war_alerted(1, 10, "alerted_defense")
        self.assertTrue(await db.is_war_alerted(1, 10, "alerted_defense"))
        self.assertFalse(await db.is_war_alerted(2, 10, "alerted_defense"))
        self.assertFalse(await db.is_war_alerted(1, 10, "alerted_offensive"))


class RoomTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        db._client = None
        for k in db._memory:
            db._memory[k].clear()
        war_rooms._LOCKS.clear()

    def test_naming(self):
        self.assertEqual(war_rooms.room_channel_name({"id": 1, "nation_name": "The Evil Empire!"}), "war-the-evil-empire")
        self.assertEqual(war_rooms.room_channel_name({"id": 42, "nation_name": "!!!"}), "war-42")
        self.assertTrue(war_rooms.room_channel_name({"id": 1, "nation_name": "x" * 300}).startswith("war-"))
        self.assertLessEqual(len(war_rooms.room_channel_name({"id": 1, "nation_name": "x" * 300})), 100)

    def test_access_roles_unique_ma_first(self):
        ids = war_rooms.access_role_ids({"MA": 10, "GOV": 10, "EA": 11, "FA": None, "IA": 12})
        self.assertEqual(ids, [10, 11, 12])
        self.assertEqual(war_rooms.access_role_ids({}), [])

    async def test_same_enemy_concurrent_wars_make_one_room(self):
        created = []

        async def exists(_c):
            return True

        async def create(e):
            await asyncio.sleep(0.01)
            created.append(e["id"])
            return 777, 1, 2

        enemy = {"id": 900, "nation_name": "E"}
        results = await asyncio.gather(*[
            war_rooms.ensure_room(db, GUILD, enemy, channel_exists=exists, create_room=create) for _ in range(5)
        ])
        self.assertEqual(created, [900])
        self.assertEqual(sum(1 for _, was_new in results if was_new), 1)
        self.assertEqual(len(await db.get_all_war_rooms(GUILD)), 1)
        self.assertEqual((await db.get_war_room(GUILD, 900))["pin_message_id"], 2)

    async def test_different_enemies_get_different_rooms(self):
        async def exists(_c):
            return True

        async def create(e):
            return 1000 + int(e["id"]), 1, None

        for eid in (1, 2):
            await war_rooms.ensure_room(db, GUILD, {"id": eid}, channel_exists=exists, create_room=create)
        self.assertEqual(len(await db.get_all_war_rooms(GUILD)), 2)

    async def test_deleted_channel_is_recreated(self):
        state = {"alive": True}

        async def exists(_c):
            return state["alive"]

        n = []

        async def create(e):
            n.append(1)
            return 500 + len(n), 1, None

        enemy = {"id": 3}
        a, _ = await war_rooms.ensure_room(db, GUILD, enemy, channel_exists=exists, create_room=create)
        state["alive"] = False
        b, created = await war_rooms.ensure_room(db, GUILD, enemy, channel_exists=exists, create_room=create)
        self.assertTrue(created)
        self.assertNotEqual(a, b)
        self.assertEqual((await db.get_war_room(GUILD, 3))["channel_id"], b)

    async def test_transient_error_does_not_duplicate(self):
        async def exists(_c):
            raise RuntimeError("discord 500")

        async def create(e):
            raise AssertionError("must not create a second room on a transient error")

        await db.create_war_room(GUILD, 4, 321, 1)
        with self.assertRaises(RuntimeError):
            await war_rooms.ensure_room(db, GUILD, {"id": 4}, channel_exists=exists, create_room=create)

    async def test_db_failure_cleans_up_channel(self):
        cleaned = []

        async def exists(_c):
            return True

        async def create(e):
            return 888, 1, None

        async def cleanup(cid):
            cleaned.append(cid)

        original = db.create_war_room

        async def broken(*a, **k):
            raise RuntimeError("db down")

        db.create_war_room = broken
        try:
            with self.assertRaises(RuntimeError):
                await war_rooms.ensure_room(db, GUILD, {"id": 5}, channel_exists=exists,
                                            create_room=create, cleanup=cleanup)
        finally:
            db.create_war_room = original
        self.assertEqual(cleaned, [888])


class DatabaseMemoryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        db._client = None
        for k in db._memory:
            db._memory[k].clear()

    async def test_auto_rooms_default_on_and_toggle(self):
        self.assertTrue(await db.is_warroom_enabled(GUILD))
        await db.set_warroom_enabled(GUILD, False)
        self.assertFalse(await db.is_warroom_enabled(GUILD))
        await db.set_warroom_enabled(GUILD, True)
        self.assertTrue(await db.is_warroom_enabled(GUILD))

    async def test_invalid_alert_field_rejected(self):
        with self.assertRaises(ValueError):
            await db.mark_war_alerted(GUILD, 1, "bogus")

    async def test_participants_and_delete(self):
        await db.create_war_room(GUILD, 9, 123, 1)
        await db.add_room_participant(123, 55)
        self.assertTrue(await db.is_room_participant(123, 55))
        self.assertFalse(await db.is_room_participant(123, 56))
        await db.delete_war_room_by_channel(123)
        self.assertIsNone(await db.get_war_room(GUILD, 9))

    async def test_link_roundtrip_preserved(self):
        await db.link_nation(GUILD, 7, 42)
        self.assertEqual(await db.get_nation_id_for_user(7), 42)
        self.assertEqual(await db.get_discord_id_for_nation(42), 7)
        await db.unlink_nation(7)
        self.assertIsNone(await db.get_nation_id_for_user(7))


if __name__ == "__main__":
    unittest.main()
