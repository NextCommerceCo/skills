"""Tests for migrate-inventory.py against two synthetic fixture themes."""

import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1]
SCRIPT = SKILL / "scripts" / "migrate-inventory.py"
FIXTURES = Path(__file__).resolve().parent / "fixtures"
INTRO = FIXTURES / "intro-like"
SPARK = FIXTURES / "spark-like"

spec = importlib.util.spec_from_file_location("migrate_inventory", SCRIPT)
inventory = importlib.util.module_from_spec(spec)
spec.loader.exec_module(inventory)


class IntroSourceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.inv = inventory.build(INTRO, SPARK)

    def test_classifies_core_js_theme_as_intro_derived_with_reasons(self):
        c = self.inv["classification"]
        self.assertEqual(c["family"], "intro-derived")
        self.assertTrue(any("core_js" in r for r in c["reasons"]))
        self.assertTrue(any("sass/main.scss" in r for r in c["reasons"]))
        self.assertGreaterEqual(c["intro_stock_partials_present"], 2)

    def test_flags_platform_routes_the_source_has_no_template_for(self):
        gaps = {g["template"]: g for g in self.inv["templates"]["platform_routes_without_source_template"]}
        self.assertEqual(set(gaps), {"404.html", "cart.html", "catalogue/category.html", "pages/page.html", "search.html"})
        self.assertTrue(all(g["flag"] == "check live: may serve blank" for g in gaps.values()))
        self.assertEqual(gaps["cart.html"]["route_hint"], "/cart/")

    def test_source_only_templates_mark_alternates(self):
        only = {r["template"]: r for r in self.inv["templates"]["source_only"]}
        self.assertEqual(set(only), {"blog/index.html", "catalogue/product.gift-box.html"})
        self.assertEqual(only["catalogue/product.gift-box.html"]["alternate_of"], "catalogue/product.html")
        self.assertIsNone(only["blog/index.html"]["alternate_of"])

    def test_checkout_folder_gets_dashboard_only_note(self):
        self.assertEqual(self.inv["checkout"]["files"], ["checkout/checkout.html"])
        self.assertIn("dashboard", self.inv["checkout"]["note"])

    def test_settings_crosswalk_by_id(self):
        s = self.inv["settings"]
        matched = {r["id"]: r for r in s["matched"]}
        self.assertEqual(set(matched), {"body_bg_color", "font_body"})
        self.assertTrue(matched["body_bg_color"]["same_type"])
        self.assertFalse(matched["font_body"]["same_type"])
        self.assertEqual({r["id"] for r in s["source_only"]}, {"gift_product", "hero_image"})
        self.assertEqual(s["spark_only"], ["pay_icons", "sidecart_open_on_add"])
        self.assertEqual(s["saved_without_schema"], ["legacy_flag"])
        self.assertEqual(s["upload_values"], ["hero_image"])
        self.assertEqual(s["source_only_types_spark_lacks"], ["image_picker", "product"])

    def test_locale_gaps(self):
        loc = self.inv["locales"]
        self.assertEqual(set(loc["missing_in_spark"]),
                         {"product.add", "general.social.share", "blog.title", "cart.free_gift_unlocked"})
        self.assertEqual(loc["missing_in_spark"]["product.add"], ["en.default.json", "fr.json"])
        self.assertNotIn("cart.empty", loc["missing_in_spark"])
        self.assertEqual(loc["missing_in_source_default"], ["blog.title"])
        self.assertEqual(loc["dynamic_lookups"], 1)

    def test_behaviour_seeds_are_heuristic(self):
        b = self.inv["behaviours"]
        self.assertIn("heuristic", b["status"])
        seeds = b["seeds"]
        for name in ("side_cart", "upsell", "order_bump", "gift_or_progress_bar", "reviews"):
            self.assertTrue(seeds[name]["detected"], name)
        self.assertFalse(seeds["subscriptions"]["detected"])
        self.assertIn("partials/block_bump.html", seeds["order_bump"]["files"])

    def test_compiled_assets_are_reference_only(self):
        code = {a["file"]: a for a in self.inv["assets"]["code"]}
        self.assertTrue(code["assets/js/theme-bundle.min.js"]["compiled"])
        self.assertTrue(code["assets/js/app-chunk.js"]["compiled"])
        self.assertFalse(code["assets/js/custom.js"]["compiled"])
        self.assertIn("never port", code["assets/js/theme-bundle.min.js"]["treatment"])

    def test_third_party_domains_and_pixels(self):
        tp = self.inv["third_party"]
        self.assertIn("cdnjs.cloudflare.com", tp["script_domains"])
        self.assertIn("widget.reviews-vendor.example", tp["script_domains"])
        self.assertIn("social.example", tp["other_domains"])
        self.assertEqual(tp["pixel_signatures"]["meta_pixel"], ["layouts/base.html"])

    def test_tags_and_app_hooks(self):
        tags = self.inv["tags"]
        self.assertEqual((tags["core_js"], tags["pixels"], tags["csrf_token"]), (1, 0, 2))
        self.assertEqual(tags["app_hooks_source"], ["global_footer", "global_header", "view_product"])
        self.assertEqual(tags["app_hooks_spark"], ["global_footer", "global_header"])

    def test_config_yml_is_never_read(self):
        self.assertNotIn("fixture-config-marker", json.dumps(self.inv))
        files = inventory.theme_files(INTRO)
        self.assertFalse(any(f.endswith("config.yml") for f in files))
        self.assertEqual(self.inv["source"]["files"], len(files))
        self.assertNotIn("sass", self.inv["source"]["other_top_level"])
        self.assertIn("sass/main.scss", files)

    def test_baseline_hash_leaves_out_settings_data(self):
        src = self.inv["source"]
        self.assertIn("configs/settings_data.json", src["file_sha256"])
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / "theme"
            shutil.copytree(INTRO, copy)
            (copy / "configs" / "settings_data.json").write_text('{"current": {"edited": true}}\n')
            self.assertEqual(inventory.build(copy, SPARK)["source"]["tree_sha256"], src["tree_sha256"])
            (copy / "sass" / "main.scss").write_text("body { color: red; }\n")
            self.assertNotEqual(inventory.build(copy, SPARK)["source"]["tree_sha256"], src["tree_sha256"])

    def test_fork_point_is_unknown_outside_a_spark_checkout_root(self):
        fp = self.inv["fork_point"]
        self.assertEqual(fp["version"], "0.0.0-fixture")
        self.assertEqual(fp["commit"], "unknown")
        self.assertIn("reason", fp)


class ClassificationTest(unittest.TestCase):
    def test_spark_source_is_spark(self):
        inv = inventory.build(SPARK, SPARK)
        self.assertEqual(inv["classification"]["family"], "spark")
        self.assertEqual(inv["templates"]["platform_routes_without_source_template"], [])
        self.assertEqual(inv["locales"]["missing_in_spark"], {})

    def test_theme_without_markers_is_custom(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "theme"
            (src / "templates").mkdir(parents=True)
            (src / "templates" / "index.html").write_text("<h1>{{ store.name }}</h1>\n")
            inv = inventory.build(src, SPARK)
            self.assertEqual(inv["classification"]["family"], "custom")
            self.assertEqual(inv["checkout"]["files"], [])

    def test_one_spark_marker_is_named_in_the_reason(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "theme"
            (src / "templates").mkdir(parents=True)
            (src / "templates" / "index.html").write_text("<spark-hero></spark-hero>\n")
            c = inventory.build(src, SPARK)["classification"]
            self.assertEqual(c["family"], "custom")
            self.assertIn("one Spark marker", c["reasons"][0])

    def test_spark_checkout_without_locales_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            spark = Path(tmp) / "spark"
            shutil.copytree(SPARK, spark)
            shutil.rmtree(spark / "locales")
            with self.assertRaises(inventory.InputError):
                inventory.build(INTRO, spark)


class CliTest(unittest.TestCase):
    def run_cli(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True)

    def test_writes_inventory_and_brief(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            result = self.run_cli("--source", str(INTRO), "--spark", str(SPARK), "--out", str(out))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("family=intro-derived", result.stdout)
            data = json.loads((out / "inventory.json").read_text())
            self.assertEqual(data["schema"], "next-theme-migrate/inventory/v1")
            brief = (out / "migration-brief.md").read_text()
            for heading in ("## Theme family: intro-derived", "## Routes the source has no template for",
                            "## Checkout", "## Settings crosswalk", "## Locale keys",
                            "## Other external hosts", "## Behaviour seeds (heuristic"):
                self.assertIn(heading, brief)
            self.assertIn("check live: may serve blank", brief)
            self.assertIn("`social.example`", brief)

    def test_refuses_output_inside_an_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "theme"
            shutil.copytree(INTRO, src)
            result = self.run_cli("--source", str(src), "--spark", str(SPARK), "--out", str(src / "inv"))
            self.assertEqual(result.returncode, 2)
            self.assertFalse((src / "inv").exists())

    def test_missing_source_is_an_input_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = self.run_cli("--source", str(Path(tmp) / "nope"), "--spark", str(SPARK), "--out", str(Path(tmp) / "o"))
            self.assertEqual(result.returncode, 1)


if __name__ == "__main__":
    unittest.main()
