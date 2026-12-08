import unittest

from utils import attacks

URL = lambda nation_id: f"https://test.politicsandwar.com/nation/id={nation_id}"
WAR = {
    "_side": "offense",
    "attacker": {"id": 1, "nation_name": "Grunder Corp", "alliance": {"name": "Cat Wreckers"}},
    "defender": {"id": 2, "nation_name": "Everglow", "alliance": {"name": "Syntadel"}},
}


def lines_for(kind, **fields):
    attack = {"id": 1, "att_id": 1, "def_id": 2, "type": kind, "success": 2,
              "date": "2026-12-08 09:24:00", **fields}
    return attacks.describe_attack(WAR, attack, URL)[1]


def text_for(kind, **fields):
    return "\n".join(lines_for(kind, **fields))


class CasualtyTests(unittest.TestCase):
    def test_null_casualties_are_not_reported_as_no_losses(self):
        text = text_for("NAVAL", attcas1=None, attcas2=None, defcas1=None, defcas2=None, infradestroyed=58.8)
        self.assertNotIn("lost:", text)
        self.assertNotIn("no losses", text)
        self.assertIn("Infra destroyed", text)

    def test_missing_casualty_fields_are_not_reported_either(self):
        self.assertNotIn("lost:", text_for("AIRVINFRA"))

    def test_real_zeros_still_read_as_no_losses(self):
        text = text_for("NAVAL", attcas1=0, attcas2=0, defcas1=0, defcas2=0)
        self.assertIn("Grunder Corp lost:** no losses", text)
        self.assertIn("Everglow lost:** no losses", text)

    def test_one_side_null_other_side_numbers(self):
        text = text_for("NAVAL", attcas1=None, attcas2=None, defcas1=4, defcas2=None)
        self.assertIn("Everglow lost:** 4 ships", text)
        self.assertIn("Grunder Corp lost:** no losses", text)

    def test_naval_shows_ships(self):
        text = text_for("NAVAL", attcas1=3, attcas2=0, defcas1=7, defcas2=0)
        self.assertIn("Grunder Corp lost:** 3 ships", text)
        self.assertIn("Everglow lost:** 7 ships", text)

    def test_airstrike_shows_aircraft(self):
        text = text_for("AIRVINFRA", attcas1=12, defcas1=30)
        self.assertIn("Grunder Corp lost:** 12 aircraft", text)
        self.assertIn("Everglow lost:** 30 aircraft", text)

    def test_ground_shows_soldiers_and_tanks(self):
        text = text_for("GROUND", attcas1=28329, attcas2=1902, defcas1=25361, defcas2=1733)
        self.assertIn("28,329 soldiers, 1,902 tanks", text)
        self.assertIn("25,361 soldiers, 1,733 tanks", text)

    def test_ground_shows_aircraft_destroyed_by_tanks(self):
        text = text_for("GROUND", attcas1=10, attcas2=1, defcas1=8, defcas2=1, aircraft_killed_by_tanks=42)
        self.assertIn("Everglow lost:** 8 soldiers, 1 tanks, 42 aircraft", text)
        plain = text_for("GROUND", attcas1=10, attcas2=1, defcas1=8, defcas2=1)
        self.assertNotIn("aircraft", plain)

    def test_fortify_and_peace_have_no_losses_line(self):
        self.assertNotIn("lost:", text_for("FORTIFY", attcas1=0))


if __name__ == "__main__":
    unittest.main()
