"""The asset rules point at next-theme-dev's Storefront > Assets procedure."""

import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
FIGMA = ROOT / "next-theme-figma"
RULES = FIGMA / "references" / "asset-export-rules.md"
SOP = "next-theme-dev/references/storefront-media-library.md"


class StorefrontHostingPointerTest(unittest.TestCase):
    def test_asset_rules_point_at_the_existing_sop(self):
        rules = RULES.read_text(encoding="utf-8")
        self.assertIn("## Storefront Hosting", rules)
        self.assertIn("`{}`".format(SOP), rules)
        self.assertTrue((ROOT / SOP).is_file(), "{} is missing".format(SOP))
        self.assertIn("2,000 px", rules)

    def test_skill_routes_to_the_hosting_rules(self):
        skill = (FIGMA / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn('"Storefront Hosting"', skill)


if __name__ == "__main__":
    unittest.main()
