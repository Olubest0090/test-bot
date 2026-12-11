import types
import unittest

from utils import gladix_branding as gb


class BrandEmbedDictTests(unittest.TestCase):
    def test_footer_text_is_kept_and_sponsor_line_appended(self):
        out = gb.brand_embed_dict({"title": "t", "footer": {"text": "War 123 · enemy attack"}})
        self.assertEqual(out["footer"]["text"], "War 123 · enemy attack · Proudly sponsored by GLADIX Technologies")

    def test_embed_without_footer_gets_sponsor_line(self):
        out = gb.brand_embed_dict({"title": "t", "description": "d"})
        self.assertEqual(out["footer"]["text"], "Proudly sponsored by GLADIX Technologies")

    def test_logo_is_added_as_footer_icon_unless_one_exists(self):
        out = gb.brand_embed_dict({"footer": {"text": "x"}})
        self.assertEqual(out["footer"].get("icon_url"), gb.LOGO_URL)
        keep = gb.brand_embed_dict({"footer": {"text": "x", "icon_url": "https://example.com/a.png"}})
        self.assertEqual(keep["footer"]["icon_url"], "https://example.com/a.png")

    def test_input_is_not_mutated(self):
        data = {"footer": {"text": "x"}}
        gb.brand_embed_dict(data)
        self.assertEqual(data, {"footer": {"text": "x"}})

    def test_idempotent_and_sponsor_embed_untouched(self):
        once = gb.brand_embed_dict({"footer": {"text": "x"}})
        self.assertEqual(gb.brand_embed_dict(once), once)
        own = {"footer": {"text": gb.SPONSOR_LINE}}
        self.assertEqual(gb.brand_embed_dict(own), own)

    def test_long_footer_is_truncated_to_discord_limit(self):
        out = gb.brand_embed_dict({"footer": {"text": "a" * 2000}})
        self.assertLessEqual(len(out["footer"]["text"]), gb.MAX_FOOTER_CHARS)
        self.assertTrue(out["footer"]["text"].endswith(gb.SPONSOR_LINE))

    def test_branding_skipped_rather_than_breaking_the_6000_limit(self):
        data = {"description": "d" * 5990, "footer": {"text": "x"}}
        self.assertEqual(gb.brand_embed_dict(data), data)

    def test_bad_input_never_raises(self):
        self.assertEqual(gb.brand_embed_dict({"footer": "oops"}), {"footer": "oops"})


class InstallTests(unittest.TestCase):
    def setUp(self):
        class Embed:
            def to_dict(self):
                return {"title": "t", "footer": {"text": "Test Server Bot"}}

        self.fake = types.SimpleNamespace(Embed=Embed)
        self._saved = (gb.discord, gb._installed, gb.FOOTER_BRANDING_ENABLED)
        gb.discord, gb._installed, gb.FOOTER_BRANDING_ENABLED = self.fake, False, True

    def tearDown(self):
        gb.discord, gb._installed, gb.FOOTER_BRANDING_ENABLED = self._saved

    def test_install_wraps_to_dict_once(self):
        self.assertTrue(gb.install_footer_branding())
        self.assertFalse(gb.install_footer_branding())
        text = self.fake.Embed().to_dict()["footer"]["text"]
        self.assertEqual(text, "Test Server Bot · Proudly sponsored by GLADIX Technologies")

    def test_kill_switch_disables_install(self):
        gb.FOOTER_BRANDING_ENABLED = False
        self.assertFalse(gb.install_footer_branding())
        self.assertEqual(self.fake.Embed().to_dict()["footer"]["text"], "Test Server Bot")


class BrandConstantsTests(unittest.TestCase):
    def test_official_identity(self):
        self.assertEqual(gb.CONTACT_EMAIL, "gladixtechnologies@gmail.com")
        self.assertEqual(gb.CONTACT_PHONE, "+2347050881984")
        self.assertEqual(gb.ELECTRIC_BLUE, 0x006BFF)
        self.assertTrue(gb.DEFAULT_LOGO_URL.startswith("https://"))
        self.assertTrue(gb.DEFAULT_LOGO_URL.endswith("assets/gladix-icon.png"))


if __name__ == "__main__":
    unittest.main()
