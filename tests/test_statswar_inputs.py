import unittest
from datetime import datetime, timedelta, timezone

from utils.coalitions import Coalition, parse_coalition, resolve_names, war_filters
from utils.timeparse import parse_time_input

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)


class TimeTests(unittest.TestCase):
    def test_relative(self):
        self.assertEqual(parse_time_input("7d", NOW), NOW - timedelta(days=7))
        self.assertEqual(parse_time_input("36h", NOW), NOW - timedelta(hours=36))
        self.assertEqual(parse_time_input("1w", NOW), NOW - timedelta(weeks=1))
        self.assertEqual(parse_time_input("2d12h", NOW), NOW - timedelta(days=2, hours=12))
        self.assertEqual(parse_time_input("1d 6h 30m", NOW), NOW - timedelta(days=1, hours=6, minutes=30))
        self.assertEqual(parse_time_input("90m", NOW), NOW - timedelta(minutes=90))

    def test_now_and_dates(self):
        self.assertEqual(parse_time_input("now", NOW), NOW)
        self.assertEqual(parse_time_input("2026-12-01", NOW), datetime(2026, 12, 1, tzinfo=timezone.utc))
        self.assertEqual(parse_time_input("2026-12-01 14:30", NOW), datetime(2026, 12, 1, 14, 30, tzinfo=timezone.utc))
        self.assertEqual(parse_time_input("2026-12-01T14:30:00Z", NOW), datetime(2026, 12, 1, 14, 30, tzinfo=timezone.utc))
        self.assertEqual(parse_time_input("2026-12-01T14:30:00+02:00", NOW), datetime(2026, 12, 1, 12, 30, tzinfo=timezone.utc))

    def test_bad_input(self):
        for bad in ("", "   ", "soon", "0d", "7x", "yesterday", "2026-13-45"):
            with self.assertRaises(ValueError, msg=bad):
                parse_time_input(bad, NOW)


class CoalitionParseTests(unittest.TestCase):
    def test_everyone(self):
        for text in ("*", "all", " ALL ", "everyone"):
            self.assertTrue(parse_coalition(text).everyone, text)

    def test_ids_and_links(self):
        c = parse_coalition("123, https://test.politicsandwar.com/alliance/id=456, "
                            "https://test.politicsandwar.com/nation/id=789, aa:5, n:6, nation:7, <https://x/alliance/8>")
        self.assertEqual(c.alliances, {123, 456, 5, 8})
        self.assertEqual(c.nations, {789, 6, 7})
        self.assertEqual(c.names, [])

    def test_names_keep_their_spaces(self):
        c = parse_coalition("Evergreen cat wreckers, Syntadel")
        self.assertEqual(c.names, ["Evergreen cat wreckers", "Syntadel"])

    def test_empty(self):
        self.assertTrue(parse_coalition("").is_empty)
        self.assertTrue(parse_coalition(None).is_empty)
        self.assertTrue(parse_coalition(" , ,").is_empty)
        self.assertFalse(parse_coalition("*").is_empty)

    def test_matches(self):
        c = Coalition(alliances={10}, nations={99})
        self.assertTrue(c.matches(1, 10))
        self.assertTrue(c.matches(99, 0))
        self.assertFalse(c.matches(2, 20))
        self.assertFalse(c.matches(2, 0))
        self.assertTrue(Coalition(everyone=True).matches(2, 0))

    def test_label(self):
        self.assertEqual(Coalition(everyone=True).label(), "Everyone")
        self.assertEqual(Coalition(alliances={5}, nations={7}).label(), "AA 5, nation 7")
        self.assertIn("+2 more", Coalition(alliances={1, 2, 3, 4, 5}).label())


class WarFilterTests(unittest.TestCase):
    def test_first_specific_side_is_used(self):
        c1, c2 = Coalition(alliances={1}, nations={5}), Coalition(alliances={2})
        self.assertEqual(war_filters(c1, c2), ({1}, {5}))

    def test_open_first_side_uses_the_second(self):
        self.assertEqual(war_filters(Coalition(everyone=True), Coalition(alliances={2})), ({2}, set()))
        self.assertEqual(war_filters(Coalition(), Coalition(nations={9})), (set(), {9}))

    def test_two_open_sides_mean_no_filter(self):
        self.assertEqual(war_filters(Coalition(everyone=True), Coalition()), (set(), set()))
        self.assertEqual(war_filters(Coalition(everyone=True), Coalition(everyone=True)), (set(), set()))


class ResolveNamesTests(unittest.IsolatedAsyncioTestCase):
    async def test_alliance_first_then_nation(self):
        async def alliance(name): return {"Syntadel": 20}.get(name)
        async def nation(name): return {"Grunder Corp": 712328}.get(name)
        c = await resolve_names(parse_coalition("Syntadel, Grunder Corp, 5"), alliance, nation)
        self.assertEqual((c.alliances, c.nations, c.names), ({20, 5}, {712328}, []))

    async def test_unknown_names_are_reported_together(self):
        async def none(name): return None
        with self.assertRaises(ValueError) as cm:
            await resolve_names(parse_coalition("Nope, Missing"), none, none)
        self.assertIn("`Nope`", str(cm.exception))
        self.assertIn("`Missing`", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
