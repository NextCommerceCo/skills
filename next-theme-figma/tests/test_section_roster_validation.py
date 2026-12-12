"""Validator contract for Spark section roster fields in sections.json."""

import copy
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
FIGMA = ROOT / "next-theme-figma"
FIXTURES = FIGMA / "tests" / "fixtures"
SPARK_FIXTURE = FIXTURES / "spark-vone-package.json"
COMPLETE_FIXTURE = FIXTURES / "complete-package.json"
VALIDATOR = FIGMA / "scripts" / "theme-figma.js"
# Every roster family has shipped, so tests of the unshipped path run against
# a copied skill whose roster marks this one section unshipped again.
UNSHIPPED_TARGET = "section_comparison_table"


def unship(roster):
    for entry in roster["entries"]:
        if entry["spark_section"] == UNSHIPPED_TARGET:
            entry["status"] = "unshipped"
            entry["tier"] = 1
            entry.pop("notes", None)


class SectionRosterValidationTest(unittest.TestCase):
    def load_fixture(self, path=SPARK_FIXTURE):
        return json.loads(path.read_text(encoding="utf-8"))

    def materialize(self, root, fixture):
        package = Path(root) / "handoff"
        package.mkdir(parents=True)
        files = {
            "figma-handoff.json": fixture["handoff"],
            "routes.json": fixture["routes"],
            "sections.json": fixture["sections"],
            "assets.json": fixture["assets"],
            "platform-divergence-ledger.json": fixture["divergence"],
            "viewport-coverage.json": fixture["coverage"],
            "geometry.json": fixture["geometry"],
            "copy.json": fixture["copy"],
        }
        if "tokens" in fixture:
            files["tokens.json"] = fixture["tokens"]
        for filename, body in files.items():
            (package / filename).write_text(json.dumps(body), encoding="utf-8")
        (package / "validation-checklist.md").write_text(
            "# Validation checklist\n", encoding="utf-8"
        )

        references = []
        for route in fixture["routes"]["routes"]:
            references.extend(route.get("reference_screenshots", {}).values())
        for entry in fixture["coverage"]["coverage"]:
            for name in ("desktop", "tablet", "mobile"):
                viewport = entry.get(name)
                if isinstance(viewport, dict):
                    references.extend(
                        viewport.get(field) for field in ("figma_ref", "preview_ref")
                    )
        for reference in filter(None, references):
            target = package / reference
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"reference")
        return package

    def validate(self, package, *args, validator=VALIDATOR):
        return subprocess.run(
            ["node", str(validator), "validate-package", str(package), *args],
            text=True,
            capture_output=True,
        )

    def run_case(self, mutate, *args, fixture_path=SPARK_FIXTURE, roster=None):
        with tempfile.TemporaryDirectory() as temp:
            validator = VALIDATOR
            if roster is not None:
                copied = Path(temp) / "next-theme-figma"
                shutil.copytree(FIGMA, copied)
                roster_file = copied / "references" / "spark-section-roster.json"
                body = json.loads(roster_file.read_text(encoding="utf-8"))
                roster(body)
                roster_file.write_text(json.dumps(body), encoding="utf-8")
                validator = copied / "scripts" / "theme-figma.js"
            fixture = self.load_fixture(fixture_path)
            mutate(fixture)
            package = self.materialize(temp, fixture)
            return self.validate(package, *args, validator=validator)

    def add_library_sections(self, fixture):
        base = fixture["sections"]["sections"][0]
        definitions = (
            ("hero-1", "hero1-desktop", "section_hero", "shipped",
             "partials/section_hero.html"),
            ("howto-1", "howto1-desktop", "section_process_steps", "shipped",
             "partials/section_process_steps.html"),
            ("compare-1", "compare1-desktop", "section_comparison_table", "unshipped",
             "partials/section_comparison_table.html"),
            ("footer-1", "footer1-desktop", "footer", "chrome",
             "partials/footer.html"),
        )
        for index, (section_id, figma_name, spark_section, status, template) in enumerate(
            definitions, start=2
        ):
            section = copy.deepcopy(base)
            section.update({
                "section_id": section_id,
                "route_id": "product",
                "order": index,
                "figma_names": {
                    "desktop": figma_name,
                    "tablet": "",
                    "mobile": "",
                },
                "figma_nodes": {
                    "desktop": f"40:{index}",
                    "tablet": "",
                    "mobile": "",
                },
                "classification": "semantic-rebuild",
                "classification_rationale": "Resolved through the Spark section roster.",
                "spark_section": spark_section,
                "roster_status": status,
                "implementation_target": {
                    "template": template,
                    "partials": [],
                    "assets": [],
                    "settings": [],
                },
                "commerce_surface": "",
                "asset_ids": [],
                "divergence_ids": [],
            })
            fixture["sections"]["sections"].append(section)
            fixture["routes"]["routes"][0]["section_order"].append(section_id)

    def test_standalone_unmapped_passes_with_summary_in_both_modes(self):
        for args in ((), ("--non-strict",)):
            with self.subTest(args=args):
                result = self.run_case(lambda fixture: None, *args)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                # The roster segment precedes the tokens segment on the PASS line.
                self.assertIn(
                    "roster: 0 shipped, 0 unshipped, 0 chrome, 1 unmapped;",
                    result.stdout,
                )

    def test_library_named_spark_package_reports_all_roster_counts_in_both_modes(self):
        for args in ((), ("--non-strict",)):
            with self.subTest(args=args):
                result = self.run_case(self.add_library_sections, *args, roster=unship)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(
                    result.stdout.count("targets unshipped Spark section"), 1
                )
                self.assertIn(
                    "roster: 2 shipped, 1 unshipped, 1 chrome, 1 unmapped",
                    result.stdout,
                )

    def test_invalid_roster_status_is_hard_in_both_modes(self):
        statuses = ("shipped-soon", "SHIPPED", " shipped", "chrome ", 7, None, {})
        for status in statuses:
            for args in ((), ("--non-strict",)):
                with self.subTest(status=status, args=args):
                    def mutate(fixture):
                        fixture["sections"]["sections"][0]["roster_status"] = status

                    result = self.run_case(mutate, *args)
                    self.assertEqual(result.returncode, 1)
                    self.assertIn("buy-box-1: invalid roster_status", result.stdout)

    def test_unknown_spark_section_is_hard_in_both_modes(self):
        targets = (
            "section_wizard", "partials/section_hero.html", "section_hero ",
            "SECTION_HERO", "header.html",
        )
        for target in targets:
            for args in ((), ("--non-strict",)):
                with self.subTest(target=target, args=args):
                    def mutate(fixture):
                        fixture["sections"]["sections"][0]["spark_section"] = target

                    result = self.run_case(mutate, *args)
                    self.assertEqual(result.returncode, 1)
                    self.assertIn(
                        f'buy-box-1: spark_section "{target}" is not in '
                        "references/spark-section-roster.json",
                        result.stdout,
                    )

    def test_contradiction_from_a_section_shipping_since_points_to_the_upgrade(self):
        def mutate(fixture):
            section = fixture["sections"]["sections"][0]
            section["spark_section"] = "section_hero"
            section["roster_status"] = "unshipped"

        result = self.run_case(mutate)
        self.assertEqual(result.returncode, 1)
        self.assertIn('Upgrading a package across a roster change" in references/handoff-manifest.md',
                      result.stdout)

    def test_retired_alternate_points_to_the_upgrade(self):
        def mutate(fixture):
            fixture["sections"]["sections"][0]["spark_section"] = "section_benefit_grid"

        result = self.run_case(mutate)
        self.assertEqual(result.returncode, 1)
        self.assertIn("if the package predates this roster", result.stdout)

    def test_retired_alternate_template_must_follow_the_replacement(self):
        def mutate(fixture):
            section = fixture["sections"]["sections"][0]
            section["spark_section"] = "section_value_props"
            section["roster_status"] = "shipped"
            section["implementation_target"] = {"template": "partials/section_benefit_grid.html"}

        result = self.run_case(mutate)
        self.assertEqual(result.returncode, 1)
        self.assertIn("names the retired section_benefit_grid; point it at partials/section_value_props.html",
                      result.stdout)

    def test_retired_template_is_only_checked_for_spark(self):
        def mutate(fixture):
            fixture["handoff"]["target"]["theme_family"] = "custom"
            fixture["sections"]["sections"][0]["implementation_target"] = {
                "template": "partials/section_benefit_grid.html"}

        result = self.run_case(mutate)
        self.assertNotIn("names the retired", result.stdout)

    def test_other_contradictions_get_no_upgrade_hint(self):
        def mutate(fixture):
            section = fixture["sections"]["sections"][0]
            section["spark_section"] = "section_hero"
            section["roster_status"] = "chrome"

        result = self.run_case(mutate)
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("predates this roster", result.stdout)

    def test_roster_status_that_contradicts_resolved_section_is_rejected(self):
        cases = (
            ("section_comparison_table", "unshipped", "shipped"),
            ("section_process_steps", "unshipped", "shipped"),
            ("section_hero", "unshipped", "shipped"),
            ("section_hero", "chrome", "shipped"),
            ("section_hero", "unmapped", "shipped"),
            ("header", "shipped", "chrome"),
        )
        for target, status, roster_status in cases:
            for args in ((), ("--non-strict",)):
                with self.subTest(target=target, status=status, args=args):
                    def mutate(fixture):
                        section = fixture["sections"]["sections"][0]
                        section["spark_section"] = target
                        section["roster_status"] = status

                    result = self.run_case(mutate, *args)
                    self.assertEqual(result.returncode, 1)
                    self.assertIn(
                        f'roster_status "{status}" contradicts the roster '
                        f"({target} is {roster_status})",
                        result.stdout,
                    )

    def test_non_unmapped_status_without_spark_section_is_rejected(self):
        for status in ("shipped", "unshipped", "chrome"):
            for args in ((), ("--non-strict",)):
                with self.subTest(status=status, args=args):
                    def mutate(fixture):
                        fixture["sections"]["sections"][0]["roster_status"] = status

                    result = self.run_case(mutate, *args)
                    self.assertEqual(result.returncode, 1)
                    self.assertIn(
                        f'buy-box-1: roster_status "{status}" requires spark_section',
                        result.stdout,
                    )

    def test_missing_roster_status_warns_without_failing_existing_spark_package(self):
        def mutate(fixture):
            section = fixture["sections"]["sections"][0]
            section.pop("spark_section")
            section.pop("roster_status")

        for args, mode in (((), "strict"), (("--non-strict",), "non-strict")):
            with self.subTest(args=args):
                result = self.run_case(mutate, *args)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(result.stdout.count("missing roster_status"), 1)
                pass_line = next(
                    line for line in result.stdout.splitlines()
                    if line.startswith("[next-theme-figma] PASS")
                )
                self.assertTrue(
                    pass_line.startswith(
                        f"[next-theme-figma] PASS ({mode}) with 1 warning(s)"
                    ),
                    pass_line,
                )
                self.assertNotIn("roster:", pass_line)

    def test_shipped_status_on_an_unshipped_section_is_rejected(self):
        def mutate(fixture):
            section = fixture["sections"]["sections"][0]
            section["spark_section"] = UNSHIPPED_TARGET
            section["roster_status"] = "shipped"

        for args in ((), ("--non-strict",)):
            with self.subTest(args=args):
                result = self.run_case(mutate, *args, roster=unship)
                self.assertEqual(result.returncode, 1)
                self.assertIn(
                    'roster_status "shipped" contradicts the roster '
                    f"({UNSHIPPED_TARGET} is unshipped)",
                    result.stdout,
                )

    def test_unshipped_section_warns_without_error_in_both_modes(self):
        def mutate(fixture):
            section = fixture["sections"]["sections"][0]
            section["spark_section"] = "section_comparison_table"
            section["roster_status"] = "unshipped"

        for args in ((), ("--non-strict",)):
            with self.subTest(args=args):
                result = self.run_case(mutate, *args, roster=unship)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(
                    result.stdout.count("targets unshipped Spark section section_comparison_table"),
                    1,
                )

    def test_validate_package_rejects_missing_or_empty_roster_in_both_modes(self):
        for roster_mode in ("missing", "empty"):
            for args in ((), ("--non-strict",)):
                with self.subTest(roster_mode=roster_mode, args=args), tempfile.TemporaryDirectory() as temp:
                    copied = Path(temp) / "next-theme-figma"
                    shutil.copytree(FIGMA, copied)
                    roster = copied / "references" / "spark-section-roster.json"
                    if roster_mode == "missing":
                        roster.unlink()
                    else:
                        roster.write_text("{}", encoding="utf-8")
                    package = self.materialize(temp, self.load_fixture())
                    result = subprocess.run(
                        ["node", str(copied / "scripts" / "theme-figma.js"),
                         "validate-package", str(package), *args],
                        text=True,
                        capture_output=True,
                    )
                    self.assertEqual(result.returncode, 1)
                    self.assertEqual(
                        result.stdout,
                        "Error: references/spark-section-roster.json: missing or invalid\n",
                    )
                    self.assertEqual(result.stderr, "")
                    self.assertNotIn("    at ", result.stdout)

    def test_custom_package_has_no_roster_output(self):
        result = self.run_case(lambda fixture: None, fixture_path=COMPLETE_FIXTURE)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("roster", result.stdout)


if __name__ == "__main__":
    unittest.main()
