"""Behavioural tests for theme-deploy.py against a temp git repo and a fake ntk."""

import importlib.util
import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "next-theme-dev" / "scripts" / "theme-deploy.py"
FAKE_NTK = Path(__file__).resolve().parent / "fixtures" / "theme-deploy" / "fake_ntk.py"
STORE = "https://example.29next.store"
KEY = "fake-key-for-tests"

spec = importlib.util.spec_from_file_location("theme_deploy", SCRIPT)
theme_deploy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(theme_deploy)


class ThemePathTest(unittest.TestCase):
    def test_matches_ntk_upload_glob(self):
        for path in ["templates/index.html", "assets/main.css", "assets/img/logo.svg",
                     "configs/settings_schema.json", "locales/en.default.json", "sass/main.scss"]:
            self.assertTrue(theme_deploy.is_theme_path(path), path)
        for path in ["checkout/checkout.html", "css/input.css", "tools/build.py", "manifest.json",
                     "config.yml", "templates/notes.md", "assets/.hidden.css", "README.md"]:
            self.assertFalse(theme_deploy.is_theme_path(path), path)


class ThemeDeployTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.repo, self.remote, self.log = base / "repo", base / "remote", base / "ntk.log"
        self.repo.mkdir()
        self.remote.mkdir()
        self.env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                        NTK_APIKEY=KEY, FAKE_NTK_LOG=str(self.log), FAKE_NTK_REMOTE=str(self.remote),
                        FAKE_NTK_THEMES="7:Live:active,42:Preview",
                        THEME_DEPLOY_NTK=f"{shlex.quote(sys.executable)} {shlex.quote(str(FAKE_NTK))}")
        self.git("init", "-q")
        (self.repo / ".theme-deploy.json").write_text(json.dumps(
            {"store": STORE, "protected_theme_ids": [1, 7]}))
        self.write({
            "manifest.json": "{}\n",
            "templates/index.html": "<h1>home</h1>\n",
            "partials/footer.html": "<footer></footer>\n",
            "assets/main.css": "body{}\n",
            "configs/settings_data.json": "{\"current\": {}}\n",
            "checkout/checkout.html": "<form></form>\n",
            "css/input.css": "@import 'tailwindcss';\n",
            "tools/check.py": "print('x')\n",
        })
        self.first = self.commit("seed")

    def tearDown(self):
        self.tmp.cleanup()

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.repo), "-c", "user.name=t", "-c",
                               "user.email=t@example.com", *args], env=self.env, check=True,
                              capture_output=True, text=True).stdout.strip()

    def write(self, files):
        for name, body in files.items():
            (self.repo / name).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / name).write_text(body)

    def commit(self, msg):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", msg)
        return self.git("rev-parse", "HEAD")

    def run_tool(self, *args):
        out = subprocess.run([sys.executable, str(SCRIPT), *args, "--repo", str(self.repo)],
                             env=self.env, capture_output=True, text=True)
        return out.returncode, out.stdout + out.stderr

    def calls(self, verb):
        if not self.log.exists():
            return []
        return [c for c in map(json.loads, self.log.read_text().splitlines()) if c["argv"][0] == verb]

    def ledger(self):
        path = self.repo / ".theme-deploy" / "ledger.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()]

    def test_first_plan_pushes_all_theme_files_only(self):
        rc, out = self.run_tool("plan", "--theme-id", "42")
        self.assertEqual(rc, 0, out)
        self.assertIn("first deploy", out)
        self.assertIn("push     3 files", out)
        for name in ["templates/index.html", "partials/footer.html", "assets/main.css"]:
            self.assertIn(f"  {name}\n", out)
        self.assertIn("held     configs/settings_data.json", out)
        for name in ["checkout/checkout.html", "css/input.css", "tools/check.py"]:
            self.assertNotIn(name, out)
        self.assertEqual(self.calls("push"), [])

    def test_push_records_ledger_and_redacts_key(self):
        rc, out = self.run_tool("push", "--theme-id", "42", "--yes")
        self.assertEqual(rc, 0, out)
        self.assertNotIn(KEY, out)
        self.assertIn("<redacted>", out)
        push = self.calls("push")
        self.assertEqual(len(push), 1)
        self.assertTrue(push[0]["key_set"])
        self.assertNotIn(KEY, push[0]["argv"])
        self.assertEqual(sorted(push[0]["argv"][5:]),
                         ["assets/main.css", "partials/footer.html", "templates/index.html"])
        self.assertEqual(len(self.calls("list")), 2, "list runs before and after the push")
        entry = self.ledger()[-1]
        self.assertEqual((entry["commit"], entry["theme_id"], entry["status"]), (self.first, "42", "ok"))
        self.assertIn("readback PASS", out, "final newline dropped by the store is ignored")

    def test_second_plan_diffs_against_ledger_commit(self):
        self.assertEqual(self.run_tool("push", "--theme-id", "42", "--yes")[0], 0)
        self.write({"templates/index.html": "<h1>new</h1>\n", "assets/extra.js": "1\n",
                    "tools/check.py": "print('y')\n", "checkout/checkout.html": "<form>2</form>\n"})
        (self.repo / "partials/footer.html").unlink()
        self.commit("change")
        rc, out = self.run_tool("plan", "--theme-id", "42")
        self.assertEqual(rc, 0, out)
        self.assertIn(f"base     {self.first}", out)
        self.assertIn("push     2 files\n  assets/extra.js\n  templates/index.html\n", out)
        self.assertIn("delete   1 files", out)
        self.assertIn("  partials/footer.html", out)
        # tools/, checkout/ and the committed ledger itself
        self.assertIn("ignored  3 changed paths", out)

    def test_nothing_to_push_never_calls_ntk_push(self):
        self.assertEqual(self.run_tool("push", "--theme-id", "42", "--yes")[0], 0)
        self.write({"tools/check.py": "print('z')\n"})
        second = self.commit("tooling only")
        rc, out = self.run_tool("push", "--theme-id", "42", "--yes")
        self.assertEqual(rc, 0, out)
        self.assertEqual(len(self.calls("push")), 1, "a pathless ntk push would upload every file")
        self.assertEqual(self.ledger()[-1]["commit"], second)

    def test_protected_theme_refused(self):
        rc, out = self.run_tool("push", "--theme-id", "1", "--yes")
        self.assertEqual(rc, 3, out)
        self.assertIn("theme 1 is protected", out)
        self.assertEqual(self.calls("push"), [])

    def test_active_theme_refused_without_flag(self):
        self.env["FAKE_NTK_THEMES"] = "7:Live,42:Preview:active"
        rc, out = self.run_tool("push", "--theme-id", "42", "--yes")
        self.assertEqual(rc, 3, out)
        self.assertIn("active theme", out)
        self.assertEqual(self.calls("push"), [])

    def test_push_needs_yes(self):
        rc, out = self.run_tool("push", "--theme-id", "42")
        self.assertEqual(rc, 2, out)
        self.assertEqual(self.calls("push"), [])

    def test_unknown_commit_refused(self):
        rc, out = self.run_tool("plan", "--theme-id", "42", "--commit", "deadbeef")
        self.assertEqual(rc, 3, out)
        self.assertIn("unknown commit", out)

    def test_readback_reports_real_difference(self):
        self.assertEqual(self.run_tool("push", "--theme-id", "42", "--yes")[0], 0)
        rc, out = self.run_tool("readback", "--theme-id", "42")
        self.assertEqual(rc, 0, out)
        (self.remote / "templates/index.html").write_text("<h1>edited in dashboard</h1>")
        (self.remote / "checkout").mkdir()
        (self.remote / "checkout/checkout.html").write_text("x")
        rc, out = self.run_tool("readback", "--theme-id", "42")
        self.assertEqual(rc, 1, out)
        self.assertIn("DIFFER   templates/index.html", out)
        self.assertIn("checkout/checkout.html", out)
        self.assertIn("readback FAIL: 2 of 3", out)
        self.assertIn("re-run push with --full", out)

    def test_held_settings_data_can_be_pushed_later_at_same_commit(self):
        self.assertEqual(self.run_tool("push", "--theme-id", "42", "--yes")[0], 0)
        rc, out = self.run_tool("push", "--theme-id", "42", "--include-settings-data", "--yes")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.calls("push")[-1]["argv"][5:], ["configs/settings_data.json"])
        self.assertEqual(self.ledger()[-1]["status"], "ok")

    def test_after_push_list_failure_records_unverified(self):
        self.env["FAKE_NTK_LIST_OK"] = "1"
        rc, out = self.run_tool("push", "--theme-id", "42", "--yes")
        self.assertEqual(rc, 1, out)
        self.assertEqual(len(self.calls("push")), 1)
        self.assertIn("files were pushed", out)
        self.assertNotIn("REFUSED", out)
        self.assertEqual(self.ledger()[-1]["status"], "unverified")

    def test_readback_does_not_hide_extra_trailing_lines(self):
        self.assertEqual(self.run_tool("push", "--theme-id", "42", "--yes")[0], 0)
        (self.remote / "templates/index.html").write_text("<h1>home</h1>")
        self.assertEqual(self.run_tool("readback", "--theme-id", "42")[0], 0)
        (self.remote / "templates/index.html").write_text("<h1>home</h1>\n\n")
        rc, out = self.run_tool("readback", "--theme-id", "42")
        self.assertEqual(rc, 1, out)
        self.assertIn("DIFFER   templates/index.html", out)

    def test_commit_without_theme_files_never_records_ok(self):
        repo2 = Path(self.tmp.name) / "docs-only"
        repo2.mkdir()
        run = lambda *a: subprocess.run(["git", "-C", str(repo2), "-c", "user.name=t", "-c",
                                         "user.email=t@example.com", *a], env=self.env, check=True,
                                        capture_output=True)
        (repo2 / ".theme-deploy.json").write_text(json.dumps({"store": STORE, "protected_theme_ids": [7]}))
        (repo2 / "README.md").write_text("docs\n")
        run("init", "-q"); run("add", "-A"); run("commit", "-q", "-m", "docs")
        out = subprocess.run([sys.executable, str(SCRIPT), "push", "--theme-id", "42", "--yes",
                              "--repo", str(repo2)], env=self.env, capture_output=True, text=True)
        self.assertEqual(out.returncode, 1, out.stdout + out.stderr)
        self.assertIn("has no theme files", out.stdout)
        ledger = [json.loads(l) for l in (repo2 / ".theme-deploy" / "ledger.jsonl").read_text().splitlines()]
        self.assertNotEqual(ledger[-1]["status"], "ok")

    def test_failed_push_keeps_push_failed_when_after_check_fails(self):
        self.env["FAKE_NTK_LIST_OK"] = "1"
        self.env["FAKE_NTK_PUSH_DROP"] = "1"
        rc, out = self.run_tool("push", "--theme-id", "42", "--yes")
        self.assertEqual(rc, 1, out)
        self.assertNotIn("files were pushed", out)
        self.assertEqual(self.ledger()[-1]["status"], "push-failed")

    def test_dropped_upload_is_push_failed(self):
        self.env["FAKE_NTK_PUSH_DROP"] = "1"
        rc, out = self.run_tool("push", "--theme-id", "42", "--yes")
        self.assertEqual(rc, 1, out)
        self.assertIn("push FAILED: ntk exit 0, accepted 2 of 3 files", out)
        self.assertEqual(self.ledger()[-1]["status"], "push-failed")

    def test_bad_ledger_line_is_refused_not_a_traceback(self):
        self.assertEqual(self.run_tool("push", "--theme-id", "42", "--yes")[0], 0)
        path = self.repo / ".theme-deploy" / "ledger.jsonl"
        path.write_text(path.read_text() + "<<<<<<< HEAD\n")
        rc, out = self.run_tool("status")
        self.assertEqual(rc, 3, out)
        self.assertIn("ledger.jsonl:2 is not a ledger entry", out)
        self.assertNotIn("Traceback", out)

    def test_status_prints_minimal_hand_written_entry(self):
        path = self.repo / ".theme-deploy" / "ledger.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"store": STORE, "theme_id": "42", "status": "ok",
                                    "commit": self.first}) + "\n")
        rc, out = self.run_tool("status")
        self.assertEqual(rc, 0, out)
        self.assertIn("pushed 0", out)

    def test_status_lists_ledger(self):
        self.run_tool("push", "--theme-id", "42", "--yes")
        rc, out = self.run_tool("status")
        self.assertEqual(rc, 0, out)
        self.assertIn(f"theme 42  {self.first[:12]}  ok", out)


if __name__ == "__main__":
    unittest.main()
