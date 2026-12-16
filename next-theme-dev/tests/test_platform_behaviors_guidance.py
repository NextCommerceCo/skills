"""Platform truths checked against Theme Kit 1.3.0 and Spark stay stated.

Lexical checks: they pin the corrected claims and keep removed errors out.
"""

import re
import unittest
from pathlib import Path

from _skill_docs import read_skill_corpus


ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "SKILL.md"
BEHAVIORS = ROOT / "references" / "platform-behaviors.md"


class PlatformBehaviorsGuidanceTest(unittest.TestCase):
    def setUp(self):
        self.skill = read_skill_corpus()
        self.behaviors = BEHAVIORS.read_text(encoding="utf-8")

    def test_skill_links_the_reference_and_sibling_workflows(self):
        self.assertIn("references/platform-behaviors.md", self.skill)
        self.assertIn("references/git-theme-workflow.md", self.skill)
        self.assertIn("scripts/theme-deploy.py", self.skill)
        self.assertIn("`next-theme-migrate`", self.skill)

    def test_checkout_is_dashboard_global_not_a_push_path(self):
        self.assertNotIn("├── checkout/", self.skill)
        self.assertNotIn("File not in valid path", self.skill)
        self.assertNotRegex(self.skill, r"Only these are recognized: assets, checkout")
        self.assertRegex(self.skill, r"Checkout designs are store-global and set in\s+the dashboard")
        self.assertRegex(self.skill, r"Admin API rejects it")

    def test_locale_default_file_and_cart_field_names(self):
        self.assertIn("en.default.json", self.skill)
        self.assertNotIn("(en.json,", self.skill)
        self.assertNotIn("totalQuantity", self.skill)
        self.assertIn("cart(id: $id) { id currency numItems totalExclTax }", self.skill)

    def test_sync_gate_normalizes_only_the_final_newline(self):
        self.assertNotIn("/tmp/theme-remote", self.skill)
        self.assertIn('remote="$(mktemp -d)"', self.skill)
        self.assertIn('data[:-1] if data.endswith(b"\\n") else data', self.skill)
        self.assertIn("final newline", self.behaviors)
        self.assertNotRegex(self.behaviors, r"(?i)trailing whitespace")

    def test_reference_rows_carry_a_check(self):
        for required in (
            "absent key",
            "`currency: null`",
            "`max_length`",
            "File objects",
            "opaque hashes",
            "Relay global ids",
            "never delete",
            "`/fr/checkout/`",
            "`{% pixels %}`",
            "Theme Editor",
            "monitoring agent",
            "Django 4.2",
            "en.default.json",
            "`pay_icons`",
            "`core:set-storefront`",
            "`<spark-bundle-builder>`",
            "`SparkCartClient.addLines`",
        ):
            with self.subTest(required=required):
                self.assertIn(required, self.behaviors)
        for header in re.findall(r"(?m)^\|\s*Behavior\s*\|.*$", self.behaviors):
            self.assertIn("Check", header)

    def test_unsettled_claims_stay_out(self):
        # Two-part translation keys were settled in Spark 1.10.0 (2026-12-15).
        self.assertNotIn("skip_cache", self.behaviors)


if __name__ == "__main__":
    unittest.main()
