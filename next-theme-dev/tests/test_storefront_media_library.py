"""Theme media is hosted in Storefront > Assets and linked by CDN address.

Lexical checks: they pin the verified library facts and keep the old
"bundle media under assets/" guidance out of the skill.
"""

import unittest
from pathlib import Path

from _skill_docs import read_skill_corpus


ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "SKILL.md"
REFERENCE = ROOT / "references" / "storefront-media-library.md"
DESIGN = ROOT / "references" / "design-to-theme.md"


class StorefrontMediaLibraryTest(unittest.TestCase):
    def setUp(self):
        self.skill = SKILL.read_text(encoding="utf-8")
        self.corpus = read_skill_corpus()
        self.ref = REFERENCE.read_text(encoding="utf-8")

    def test_skill_routes_and_summarizes_the_standard(self):
        self.assertIn("| `references/storefront-media-library.md` |", self.skill)
        self.assertIn("](references/storefront-media-library.md)", self.skill)
        self.assertNotIn("# CSS, JS, images, fonts", self.skill)
        self.assertIn("hard-coded theme-asset CDN URL", self.skill)

    def test_api_and_cdn_facts(self):
        for fact in (
            "/api/admin/assets/",
            "X-29next-API-Version: 2024-04-01",
            "`assets:read`",
            "`assets:write`",
            "https://cdn.29next.store/media/<store-subdomain>/uploads/<file name>",
            "Access-Control-Allow-Origin: *",
            "Cache-Control: public, max-age=2592000",
        ):
            with self.subTest(fact=fact):
                self.assertIn(fact, self.ref)

    def test_naming_limits_and_exceptions(self):
        self.assertIn("img--example-store--hero.jpg", self.ref)
        self.assertIn("2,000 px", self.ref)
        self.assertIn("10 MiB", self.ref)
        self.assertIn("100 MiB", self.ref)
        self.assertIn("themes/<id>/assets/<file name>", self.ref)
        self.assertIn("|add:", self.ref)

    def test_cleanup_is_gated(self):
        self.assertIn("/api/admin/themes/<theme_id>/templates/?name=", self.ref)
        self.assertIn("**inactive**", self.ref)
        self.assertIn("`ntk watch` does delete", self.ref)
        self.assertIn("**Canary first.**", self.ref)
        self.assertIn("behaves differently on GET and DELETE", self.ref)

    def test_listing_keeps_the_token_on_the_store(self):
        self.assertIn("class NoRedirect", self.ref)
        self.assertIn("refusing pagination link outside the store API", self.ref)
        self.assertNotIn("urllib.request.urlopen(", self.ref)

    def test_catalog_lists_the_library_scopes(self):
        catalog = (ROOT.parent / "skills.json").read_text(encoding="utf-8")
        self.assertIn("assets:read, assets:write", catalog)

    def test_design_workflow_no_longer_pushes_media_into_the_theme(self):
        design = DESIGN.read_text(encoding="utf-8")
        self.assertNotIn("ntk push assets/img/merchant-slug/logos/press-logo.png", design)
        self.assertIn("storefront-media-library.md", design)

    def test_public_copy_rules(self):
        # Built from parts so the repo's brand scanners do not flag the guard.
        banned = ("29" + " Next", "29" + "Next")
        for text in (self.ref, self.corpus):
            for term in banned:
                self.assertNotIn(term, text)


if __name__ == "__main__":
    unittest.main()
