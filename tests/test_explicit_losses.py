import unittest

from utils import attacks, pw_warattacks

URL = lambda nation_id: f"https://test.politicsandwar.com/nation/id={nation_id}"
WAR = {
    "_side": "offense",
    "attacker": {"id": 1, "nation_name": "Ours", "alliance": {"name": "Evergreen"}},
    "defender": {"id": 2, "nation_name": "Enemy", "alliance": {"name": "Them"}},
}


def text_for(kind, **fields):
    attack = {"id": 1, "att_id": 1, "def_id": 2, "type": kind, "success": 2,
              "date": "2026-12-08 09:24:00", **fields}
    return "\n".join(attacks.describe_attack(WAR, attack, URL)[1])


class ExplicitLossTests(unittest.TestCase):
    def test_real_test_server_ground_attack(self):
        # numbers from the live API probe: the legacy attcas/defcas fields are 0 there
        t = text_for("GROUND", success=0, attcas1=0, attcas2=0, defcas1=0, defcas2=0,
                     att_soldiers_lost=33160, att_tanks_lost=2301, att_aircraft_lost=0, att_ships_lost=0,
                     def_soldiers_lost=22171, def_tanks_lost=1428, def_aircraft_lost=0, def_ships_lost=0)
        self.assertIn("**Ours lost:** 33,160 soldiers, 2,301 tanks", t)
        self.assertIn("**Enemy lost:** 22,171 soldiers, 1,428 tanks", t)
        self.assertNotIn("no losses", t)
        self.assertIn("Utter Failure", t)

    def test_new_fields_win_over_zero_legacy_fields(self):
        t = text_for("AIRVAIR", attcas1=0, defcas1=0, att_aircraft_lost=12, def_aircraft_lost=30)
        self.assertIn("**Ours lost:** 12 aircraft", t)
        self.assertIn("**Enemy lost:** 30 aircraft", t)

    def test_airstrike_targeting_units_uses_every_unit(self):
        t = text_for("AIRVTANKS", att_aircraft_lost=5, def_aircraft_lost=4, def_tanks_lost=140)
        self.assertIn("**Enemy lost:** 140 tanks, 4 aircraft", t)

    def test_naval_ships(self):
        t = text_for("NAVAL", att_ships_lost=2, def_ships_lost=3)
        self.assertIn("**Ours lost:** 2 ships", t)
        self.assertIn("**Enemy lost:** 3 ships", t)

    def test_ground_attack_can_show_defender_aircraft(self):
        t = text_for("GROUND", att_soldiers_lost=10, def_soldiers_lost=8, def_aircraft_lost=5)
        self.assertIn("**Enemy lost:** 8 soldiers, 5 aircraft", t)

    def test_real_zeros_in_new_fields_say_no_losses(self):
        t = text_for("NAVAL", att_ships_lost=0, def_ships_lost=0)
        self.assertIn("**Ours lost:** no losses", t)
        self.assertIn("**Enemy lost:** no losses", t)

    def test_string_numbers_are_accepted(self):
        t = text_for("GROUND", att_soldiers_lost="1500", def_soldiers_lost="900")
        self.assertIn("**Ours lost:** 1,500 soldiers", t)

    def test_null_new_fields_fall_back_to_legacy_fields(self):
        t = text_for("GROUND", att_soldiers_lost=None, def_soldiers_lost=None,
                     attcas1=100, attcas2=5, defcas1=400)
        self.assertIn("**Ours lost:** 100 soldiers, 5 tanks", t)
        self.assertIn("**Enemy lost:** 400 soldiers", t)

    def test_nothing_at_all_shows_no_loss_lines(self):
        self.assertNotIn("lost:", text_for("GROUND"))
        self.assertNotIn("lost:", text_for("GROUND", att_soldiers_lost=None, attcas1=None))

    def test_missiles_and_fortify_keep_no_unit_loss_lines(self):
        self.assertNotIn("lost:", text_for("MISSILE", att_missiles_lost=1, def_soldiers_lost=5))
        self.assertNotIn("lost:", text_for("FORTIFY", att_soldiers_lost=0))


class QueryFieldTests(unittest.TestCase):
    def test_direct_query_asks_for_the_real_loss_fields(self):
        wanted = {f"{side}_{unit}_lost" for side in ("att", "def")
                  for unit in ("soldiers", "tanks", "aircraft", "ships", "missiles", "nukes")}
        self.assertTrue(wanted <= set(pw_warattacks.OPTIONAL_FIELDS))
        self.assertIn("money_looted", pw_warattacks.OPTIONAL_FIELDS)


if __name__ == "__main__":
    unittest.main()
