"""Static checks for the next-theme-migrate package."""

import re
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1]
ENTRY = (SKILL / "SKILL.md").read_text(encoding="utf-8")


class EntrypointTest(unittest.TestCase):
    def test_frontmatter(self):
        front = ENTRY.split("---")[1]
        self.assertRegex(front, r"(?m)^name: next-theme-migrate$")
        self.assertRegex(front, r"(?m)^version: \d+\.\d+\.\d+$")
        self.assertIn("Use when:", front)
        self.assertIn("allowed-tools:", front)

    def test_local_references_exist(self):
        for path in set(re.findall(r"\]\((references/[^)#]+)", ENTRY)):
            self.assertTrue((SKILL / path).is_file(), path)

    def test_states_the_rules_that_must_not_drift(self):
        for phrase in ("Spark built-ins first", "Never port compiled bundles",
                       "Inconclusive never counts as pass", "Never try to push it",
                       "references/git-theme-workflow.md", "scripts/theme-deploy.py",
                       "references/platform-behaviors.md", "final newline",
                       "references/storefront-media-library.md",
                       "wider than 2,000 px", "`assets:write`"):
            self.assertIn(phrase, ENTRY)
        for phase in range(9):
            self.assertRegex(ENTRY, rf"(?m)^### {phase}\. ")
        self.assertEqual(ENTRY.count("**Exit:**"), 9)


if __name__ == "__main__":
    unittest.main()
