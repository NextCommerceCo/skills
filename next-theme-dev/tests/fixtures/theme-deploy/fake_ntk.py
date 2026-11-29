#!/usr/bin/env python3
"""Stand-in for ntk in theme-deploy tests. No network.

FAKE_NTK_LOG     file that receives one JSON line per call: argv and whether the key was set
FAKE_NTK_THEMES  "7:Live:active,42:Preview" for `list`
FAKE_NTK_REMOTE  directory that plays the theme on the store
FAKE_NTK_LIST_OK number of `list` calls that succeed; later ones fail (unset: all succeed)
FAKE_NTK_PUSH_DROP number of named files `push` silently drops (unset: none)
`push` copies the named files into the remote and drops each text file's final
newline, as the store has been observed to do; it also echoes the key so the
caller's redaction is tested. `pull` copies the remote into the working directory.
"""
import json
import os
import shutil
import sys
from pathlib import Path

argv = sys.argv[1:]
key = os.environ.get("NTK_APIKEY", "")
with open(os.environ["FAKE_NTK_LOG"], "a") as fh:
    fh.write(json.dumps({"argv": argv, "key_set": bool(key)}) + "\n")
remote = Path(os.environ.get("FAKE_NTK_REMOTE", "."))
cmd = argv[0]
names = [a for a in argv[1:] if not a.startswith("--") and not a.isdigit() and not a.startswith("http")]

if cmd == "list" and os.environ.get("FAKE_NTK_LIST_OK"):
    calls = [json.loads(line)["argv"][0] for line in open(os.environ["FAKE_NTK_LOG"])]
    if calls.count("list") > int(os.environ["FAKE_NTK_LIST_OK"]):
        print("Request failed after 3 retries", file=sys.stderr)
        sys.exit(1)
if cmd == "list":
    for spec in os.environ.get("FAKE_NTK_THEMES", "").split(","):
        tid, name, *flag = spec.split(":")
        active = " (Active)" if flag else ""
        print(f"2026-01-01 00:00:00 INFO [development] \t[{tid}] \t{name}{active}", file=sys.stderr)
elif cmd == "push":
    found = [n for n in names if Path(n).is_file()]
    found = found[:len(found) - int(os.environ.get("FAKE_NTK_PUSH_DROP", "0"))]
    print(f"2026-01-01 00:00:00 INFO [development] Uploading {len(found)} files to theme id x", file=sys.stderr)
    print(f"debug apikey={key}", file=sys.stderr)
    for n in found:
        data = Path(n).read_bytes()
        if n.endswith((".html", ".json", ".css", ".js")):
            data = data.rstrip(b"\n")
        (remote / n).parent.mkdir(parents=True, exist_ok=True)
        (remote / n).write_bytes(data)
elif cmd == "pull":
    for p in remote.rglob("*"):
        if p.is_file():
            dest = Path(p.relative_to(remote))
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(p, dest)
    print("2026-01-01 00:00:00 INFO [development] Pulling files", file=sys.stderr)
