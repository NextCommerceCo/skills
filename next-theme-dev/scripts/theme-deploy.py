#!/usr/bin/env python3
"""Deploy one git commit of a NEXT theme repo to one theme with ntk.

    theme-deploy.py plan     --theme-id 42            # dry run (default)
    theme-deploy.py push     --theme-id 42 --yes      # export, push changed files, read back, record
    theme-deploy.py readback --theme-id 42            # pull and compare against the ledger commit
    theme-deploy.py status   [--theme-id 42]          # ledger entries

Settings come from flags or `.theme-deploy.json` at the repo root:
    {"store": "https://example.29next.store", "protected_theme_ids": [1],
     "ledger": ".theme-deploy/ledger.jsonl"}
The API key comes only from the NTK_APIKEY environment variable and is never
printed. THEME_DEPLOY_NTK overrides the ntk command (tests use a fake).

Exit codes: 0 ok, 1 push or readback failed, 2 usage, 3 refused, 4 the
active theme changed during the push.
"""

from __future__ import annotations

import argparse
import datetime
import io
import json
import os
import re
import shlex
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

# Mirrors GLOB_PATTERN in Theme Kit 1.3.0 ntk/conf.py, including its ".tff" entry.
# ntk uploads nothing else, and silently drops explicit paths outside it.
MEDIA = {".woff2", ".gif", ".ico", ".png", ".jpg", ".jpeg", ".svg", ".eot", ".tff", ".ttf",
         ".woff", ".webp", ".mp4", ".webm", ".mp3", ".pdf"}
THEME_PATHS = {
    "assets": {".html", ".json", ".css", ".scss", ".js"} | MEDIA,
    "configs": {".json"}, "layouts": {".html"}, "partials": {".html"},
    "templates": {".html"}, "locales": {".json"}, "sass": {".scss"},
}
TEXT_EXT = {".html", ".json", ".css", ".scss", ".js", ".svg"}
SETTINGS_DATA = "configs/settings_data.json"
DEFAULT_LEDGER = ".theme-deploy/ledger.jsonl"


class Refused(Exception):
    pass


def is_theme_path(path: str) -> bool:
    parts = path.split("/")
    if len(parts) < 2 or parts[0] not in THEME_PATHS or any(p.startswith(".") for p in parts):
        return False
    return os.path.splitext(parts[-1])[1] in THEME_PATHS[parts[0]]


def git(repo: Path, *args: str, binary: bool = False):
    out = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=True)
    return out.stdout if binary else out.stdout.decode()


def resolve_commit(repo: Path, ref: str) -> str:
    try:
        return git(repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}").strip()
    except subprocess.CalledProcessError:
        raise Refused(f"unknown commit '{ref}'")


def commit_theme_files(repo: Path, commit: str) -> list[str]:
    names = git(repo, "ls-tree", "-r", "-z", "--name-only", commit).split("\0")
    return sorted(n for n in names if n and is_theme_path(n))


def diff(repo: Path, base: str, commit: str) -> tuple[list[str], list[str], list[str]]:
    """Return (changed-or-added theme paths, deleted theme paths, ignored non-theme paths)."""
    raw = git(repo, "diff", "--name-status", "--no-renames", "-z", base, commit).split("\0")
    changed, deleted, ignored = [], [], []
    for status, path in zip(raw[0::2], raw[1::2]):
        if not path:
            continue
        if not is_theme_path(path):
            ignored.append(path)
        elif status.startswith("D"):
            deleted.append(path)
        else:
            changed.append(path)
    return sorted(changed), sorted(deleted), sorted(ignored)


# ---- config and ledger -------------------------------------------------------

def load_settings(args) -> dict:
    repo = Path(args.repo or git(Path.cwd(), "rev-parse", "--show-toplevel").strip()).resolve()
    cfg = {}
    cfg_file = repo / ".theme-deploy.json"
    if cfg_file.exists():
        cfg = json.loads(cfg_file.read_text())
    protected = {str(i) for i in cfg.get("protected_theme_ids", [])} | {str(i) for i in args.protect}
    ledger = Path(args.ledger or cfg.get("ledger") or DEFAULT_LEDGER)
    return {"repo": repo, "store": (args.store or cfg.get("store") or "").rstrip("/"),
            "protected": protected, "ledger": ledger if ledger.is_absolute() else repo / ledger}


def read_ledger(path: Path) -> list[dict]:
    if not path.exists():
        return []
    entries = []
    for n, line in enumerate(path.read_text().splitlines(), 1):
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            raise Refused(f"{path}:{n} is not a ledger entry (merge conflict or truncated write?); fix the line")
        if not isinstance(entry, dict) or not {"store", "theme_id", "status", "commit"} <= entry.keys():
            raise Refused(f"{path}:{n} is missing store, theme_id, status or commit; fix the line")
        entries.append(entry)
    return entries


def last_ok(entries: list[dict], store: str, theme_id: str) -> dict | None:
    for e in reversed(entries):
        if e["store"] == store and str(e["theme_id"]) == theme_id and e["status"] == "ok":
            return e
    return None


def append_ledger(path: Path, entry: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as fh:
        fh.write(json.dumps(entry, sort_keys=True) + "\n")


# ---- ntk ---------------------------------------------------------------------

def ntk(args: list[str], cwd: Path) -> tuple[int, str]:
    key = os.environ.get("NTK_APIKEY", "")
    cmd = shlex.split(os.environ.get("THEME_DEPLOY_NTK", "ntk")) + args
    # The key travels in the environment only, never on argv, and is scrubbed from output.
    out = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    text = out.stdout + out.stderr
    return out.returncode, text.replace(key, "<redacted>") if key else text


def active_theme(store: str, theme_id: str) -> str:
    with tempfile.TemporaryDirectory() as empty:  # no config.yml in the working directory
        rc, out = ntk(["list", "--store", store], Path(empty))
    listed = dict(re.findall(r"\[(\d+)\]\s+[^\n]*?(\(Active\))?\s*$", out, re.M))
    active = [i for i, flag in listed.items() if flag]
    if rc != 0 or len(active) != 1:
        raise Refused(f"ntk list did not show exactly one active theme (exit {rc}):\n{out.strip()}")
    if theme_id not in listed:
        raise Refused(f"theme {theme_id} is not listed on {store}")
    return active[0]


def export(repo: Path, commit: str, dest: Path) -> None:
    data = git(repo, "archive", "--format=tar", commit, binary=True)
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        if hasattr(tarfile, "data_filter"):
            tar.extractall(dest, filter="data")
        else:
            tar.extractall(dest)


def drop_final_newline(x: bytes) -> bytes:
    return x[:-1] if x.endswith(b"\n") else x


def same(a: bytes, b: bytes, path: str) -> bool:
    # The store has been observed to drop the final newline of text files on readback.
    # Drop at most one trailing \n from each side; normalize nothing else.
    if os.path.splitext(path)[1] in TEXT_EXT:
        return drop_final_newline(a) == drop_final_newline(b)
    return a == b


def compare(export_dir: Path, pulled: Path, expected: list[str]) -> dict:
    remote = sorted(p.relative_to(pulled).as_posix() for p in pulled.rglob("*") if p.is_file())
    missing = [f for f in expected if not (pulled / f).is_file()]
    differ = [f for f in expected if f not in missing
              and not same((export_dir / f).read_bytes(), (pulled / f).read_bytes(), f)]
    extra = [f for f in remote if f not in expected and f != SETTINGS_DATA]
    return {"missing": missing, "differ": differ, "remote_only": extra}


def readback(s: dict, theme_id: str, commit: str, export_dir: Path, include_settings: bool) -> bool:
    expected = [f for f in commit_theme_files(s["repo"], commit)
                if include_settings or f != SETTINGS_DATA]
    if not expected:
        print(f"readback FAIL: commit {commit[:12]} has no theme files; check --repo and --commit")
        return False
    with tempfile.TemporaryDirectory() as pulled:
        rc, out = ntk(["pull", "--store", s["store"], "--theme_id", theme_id], Path(pulled))
        if rc != 0:
            print(out.strip())
        r = compare(export_dir, Path(pulled), expected)
    ok = rc == 0 and not r["missing"] and not r["differ"]
    print(f"readback {'PASS' if ok else 'FAIL'}: {len(expected) - len(r['missing']) - len(r['differ'])}"
          f" of {len(expected)} files match commit {commit[:12]}")
    for label in ("missing", "differ"):
        for f in r[label]:
            print(f"  {label.upper():8} {f}")
    if r["remote_only"]:
        print(f"  {len(r['remote_only'])} files on the theme are not in the commit "
              "(deleted files, or paths ntk cannot push such as checkout/):")
        for f in r["remote_only"]:
            print(f"    {f}")
    if not include_settings:
        print(f"  {SETTINGS_DATA} not compared (merchant state)")
    if rc != 0:
        print("  ntk pull failed; nothing was compared. Fix the pull and run readback again")
    elif not ok:
        print("  theme differs from the ledger base; re-run push with --full")
    return ok


# ---- commands ----------------------------------------------------------------

def make_plan(s: dict, args) -> dict:
    theme_id = str(args.theme_id)
    commit = resolve_commit(s["repo"], args.commit or "HEAD")
    refusals = []
    if not s["store"]:
        refusals.append("no store URL (pass --store or set it in .theme-deploy.json)")
    if theme_id in s["protected"]:
        refusals.append(f"theme {theme_id} is protected")
    if "config.yml" in git(s["repo"], "ls-tree", "--name-only", commit).split("\n"):
        refusals.append("config.yml is committed; remove it (credentials belong in NTK_APIKEY)")
    prev = last_ok(read_ledger(s["ledger"]), s["store"], theme_id)
    base = None if args.full or not prev else prev["commit"]
    if base:
        try:
            base = resolve_commit(s["repo"], base)
        except Refused:
            refusals.append(f"ledger commit {base[:12]} is not in this repo; fetch it or use --full")
            base = None
    if base:
        changed, deleted, ignored = diff(s["repo"], base, commit)
    else:
        changed, deleted, ignored = commit_theme_files(s["repo"], commit), [], []
    if args.include_settings_data and SETTINGS_DATA not in changed \
            and SETTINGS_DATA in commit_theme_files(s["repo"], commit):
        changed = sorted(changed + [SETTINGS_DATA])  # a held file is never in a later diff
    held = [] if args.include_settings_data else [f for f in changed if f == SETTINGS_DATA]
    push = [f for f in changed if f not in held]
    return {"theme_id": theme_id, "commit": commit, "base": base, "first": prev is None and not args.full,
            "push": push, "held": held, "deleted": deleted, "ignored": ignored, "refusals": refusals}


def print_plan(s: dict, p: dict) -> None:
    print(f"commit   {p['commit']}")
    print(f"target   {s['store'] or '?'} theme {p['theme_id']}")
    if p["base"]:
        print(f"base     {p['base']} (last ok ledger entry)")
    elif p["first"]:
        print("base     none: first deploy to this theme, pushing every theme file")
    else:
        print("base     none: --full, pushing every theme file")
    print(f"push     {len(p['push'])} files")
    for f in p["push"]:
        print(f"  {f}")
    for f in p["held"]:
        print(f"held     {f} (merchant state; pass --include-settings-data to push it)")
    if p["deleted"]:
        print(f"delete   {len(p['deleted'])} files removed in git; ntk push does not delete them on the theme:")
        for f in p["deleted"]:
            print(f"  {f}")
    if p["ignored"]:
        print(f"ignored  {len(p['ignored'])} changed paths outside ntk's upload paths")
    for r in p["refusals"]:
        print(f"REFUSED: {r}")


def cmd_plan(s: dict, args) -> int:
    p = make_plan(s, args)
    if not p["refusals"] and s["store"]:
        if os.environ.get("NTK_APIKEY"):
            try:
                active = active_theme(s["store"], p["theme_id"])
                if active == p["theme_id"] and not args.allow_active:
                    p["refusals"].append(f"theme {active} is the active theme (pass --allow-active)")
            except Refused as e:
                p["refusals"].append(str(e))
        else:
            print("note: NTK_APIKEY not set, active-theme check skipped")
    print_plan(s, p)
    return 3 if p["refusals"] else 0


def cmd_push(s: dict, args) -> int:
    p = make_plan(s, args)
    print_plan(s, p)
    if p["refusals"]:
        return 3
    if not args.yes:
        print("dry run: add --yes to push")
        return 2
    if not os.environ.get("NTK_APIKEY"):
        raise Refused("NTK_APIKEY is not set")
    tid, store = p["theme_id"], s["store"]
    before = active_theme(store, tid)
    if before == tid and not args.allow_active:
        raise Refused(f"theme {tid} is the active theme (pass --allow-active)")
    entry = {"time": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
             "store": store, "theme_id": tid, "commit": p["commit"], "base": p["base"],
             "pushed": p["push"], "held": p["held"], "deleted": p["deleted"]}
    with tempfile.TemporaryDirectory() as tmp:
        export_dir = Path(tmp)
        export(s["repo"], p["commit"], export_dir)
        status = "ok"
        if p["push"]:
            rc, out = ntk(["push", "--store", store, "--theme_id", tid, *p["push"]], export_dir)
            print(out.strip())
            counted = re.search(r"Uploading (\d+) files", out)
            if rc != 0 or not counted or int(counted.group(1)) != len(p["push"]):
                print(f"push FAILED: ntk exit {rc}, accepted "
                      f"{counted.group(1) if counted else '?'} of {len(p['push'])} files")
                status = "push-failed"
        else:
            print("nothing to push; reading back to confirm the theme matches this commit")
        try:
            after = active_theme(store, tid)
        except Refused as e:
            entry["status"] = status if status != "ok" else "unverified"
            append_ledger(s["ledger"], entry)
            if status == "ok":
                print(f"files were pushed but the after-push check failed: {e}")
            else:
                print(f"after-push check also failed: {e}")
            print(f"ledger   {entry['status']}: {p['commit'][:12]} -> theme {tid}; run readback")
            return 1
        if after != before:
            entry["status"] = "active-changed"
            append_ledger(s["ledger"], entry)
            print(f"ALERT: active theme changed from {before} to {after} during the push")
            return 4
        if status == "ok" and not readback(s, tid, p["commit"], export_dir, args.include_settings_data):
            status = "readback-failed"
    entry["status"] = status
    append_ledger(s["ledger"], entry)
    print(f"ledger   {status}: {p['commit'][:12]} -> theme {tid} ({s['ledger']})")
    return 0 if status == "ok" else 1


def cmd_readback(s: dict, args) -> int:
    tid = str(args.theme_id)
    if not os.environ.get("NTK_APIKEY"):
        raise Refused("NTK_APIKEY is not set")
    prev = last_ok(read_ledger(s["ledger"]), s["store"], tid)
    ref = args.commit or (prev["commit"] if prev else "HEAD")
    commit = resolve_commit(s["repo"], ref)
    print(f"comparing theme {tid} with {commit} ({'--commit' if args.commit else 'ledger' if prev else 'HEAD'})")
    with tempfile.TemporaryDirectory() as tmp:
        export(s["repo"], commit, Path(tmp))
        return 0 if readback(s, tid, commit, Path(tmp), args.include_settings_data) else 1


def cmd_status(s: dict, args) -> int:
    entries = read_ledger(s["ledger"])
    if args.theme_id is not None:
        entries = [e for e in entries if str(e["theme_id"]) == str(args.theme_id)]
    if not entries:
        print(f"no ledger entries in {s['ledger']}")
    for e in entries:
        print(f"{e.get('time', '?')}  {e['store']}  theme {e['theme_id']}  {e['commit'][:12]}  "
              f"{e['status']}  pushed {len(e.get('pushed', []))}  deleted-pending {len(e.get('deleted', []))}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("command", nargs="?", default="plan", choices=["plan", "push", "readback", "status"])
    ap.add_argument("--theme-id", type=int)
    ap.add_argument("--commit", help="commit to deploy (default HEAD; readback defaults to the ledger commit)")
    ap.add_argument("--store")
    ap.add_argument("--protect", action="append", default=[], help="extra protected theme id")
    ap.add_argument("--ledger")
    ap.add_argument("--repo")
    ap.add_argument("--full", action="store_true", help="push every theme file, ignoring the ledger")
    ap.add_argument("--include-settings-data", action="store_true")
    ap.add_argument("--allow-active", action="store_true")
    ap.add_argument("--yes", action="store_true")
    args = ap.parse_args(argv)
    if args.command != "status" and args.theme_id is None:
        ap.error("--theme-id is required")
    try:
        s = load_settings(args)
        return {"plan": cmd_plan, "push": cmd_push, "readback": cmd_readback,
                "status": cmd_status}[args.command](s, args)
    except Refused as e:
        print(f"REFUSED: {e}")
        return 3


if __name__ == "__main__":
    sys.exit(main())
