"""Theme media is hosted in Storefront > Assets and linked by CDN address.

Lexical checks pin the verified library facts and keep the old "bundle
media under assets/" guidance out of the skill. The listing-script tests run
the documented script against a stubbed API.
"""

import io
import json
import re
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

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
        self.assertIn("behaves differently on GET and DELETE", self.ref)
        canary = self.ref[self.ref.index("**Canary first**"):self.ref.index("Only delete a real file")]
        self.assertLess(canary.index("**Back up.**"), canary.index("**Push only the canary**"))
        self.assertIn("uuid4", canary)
        self.assertIn("confirm the backup has no file at that path", canary)

    def test_watch_is_stopped_before_staging(self):
        self.assertIn("No `ntk watch` from staging through cleanup", self.ref)
        self.assertIn("Stop `ntk watch` first", self.skill)

    def test_existing_names_are_matched_exactly(self):
        self.assertIn("case-insensitive substrings", self.ref)
        self.assertIn("| More than 1 | Stop.", self.ref)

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


def _listing_script():
    ref = REFERENCE.read_text(encoding="utf-8")
    match = re.search(r"python3 - \"\$STORE\" > library.json <<'PY'\n(.*?)\nPY\n", ref, re.S)
    assert match, "listing script not found in the reference"
    return match.group(1)


class _Response(io.BytesIO):
    pass


class _Opener:
    def __init__(self, pages):
        self.pages = pages
        self.urls = []

    def open(self, request):
        self.urls.append(request.full_url)
        return _Response(json.dumps(self.pages[len(self.urls) - 1]).encode())


class ListingScriptTest(unittest.TestCase):
    STORE = "https://example-store.29next.store"

    def run_script(self, pages):
        opener = _Opener(pages)
        out, err = io.StringIO(), io.StringIO()
        with mock.patch("urllib.request.build_opener", return_value=opener), \
                mock.patch("sys.argv", ["-", self.STORE]), \
                mock.patch.dict("os.environ", {"NEXT_ADMIN_API_TOKEN": "test-token"}), \
                redirect_stdout(out), redirect_stderr(err):
            try:
                exec(compile(_listing_script(), "listing", "exec"), {"__name__": "__main__"})
                code = 0
            except SystemExit as exc:
                code = exc.code
        return code, out.getvalue(), err.getvalue(), opener.urls

    def test_follows_relative_cursor_and_keeps_duplicate_names(self):
        pages = [
            {"next": "?cursor=abc", "results": [
                {"id": 1, "name": "img--a.jpg", "file": "https://cdn.example/1"},
                {"id": 2, "name": "img--b.jpg", "file": "https://cdn.example/2"},
            ]},
            {"next": None, "results": [
                {"id": 3, "name": "img--a.jpg", "file": "https://cdn.example/3"},
                {"id": 4, "name": "IMG--B.jpg", "file": "https://cdn.example/4"},
            ]},
        ]
        code, out, err, urls = self.run_script(pages)
        self.assertEqual(code, 3)
        self.assertEqual(urls[1], self.STORE + "/api/admin/assets/?cursor=abc")
        found = json.loads(out)
        self.assertEqual([a["id"] for a in found["img--a.jpg"]], [1, 3])
        self.assertEqual(len(found["img--b.jpg"]), 1)
        self.assertEqual(len(found["IMG--B.jpg"]), 1)
        self.assertIn("duplicate name: img--a.jpg", err)
        self.assertNotIn("img--b.jpg", err)

    def test_unique_names_exit_zero(self):
        pages = [{"next": None, "results": [
            {"id": 1, "name": "img--a.jpg", "file": "https://cdn.example/1"},
        ]}]
        code, out, _, _ = self.run_script(pages)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["img--a.jpg"][0]["id"], 1)

    def test_refuses_pagination_off_the_store(self):
        for bad in (
            "https://other.example/api/admin/assets/?cursor=x",
            "http://example-store.29next.store/api/admin/assets/?cursor=x",
            "/api/admin/orders/",
        ):
            with self.subTest(next_link=bad):
                code, _, _, urls = self.run_script([{"next": bad, "results": []}])
                self.assertIn("refusing pagination link", str(code))
                self.assertEqual(len(urls), 1)


if __name__ == "__main__":
    unittest.main()
