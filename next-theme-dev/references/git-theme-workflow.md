# Git Theme Workflow (Optional)

Keep a theme in a git repo and use ntk only as the transport between one exact
commit and one theme on the store. Every live-mutation rule in `SKILL.md`
still applies: the approval gate, changed files only, and `settings_data.json`
as merchant state.

Use it when more than one person or agent works on the theme, when changes
need review and history, when work goes to unpublished preview themes before
activation, or when the theme is a Spark fork that must keep taking upstream
releases. A one-person edit on one theme does not need it.

## Repo Layout

- Theme files sit at the repo root, where ntk expects them: `assets/`,
  `configs/`, `layouts/`, `locales/`, `partials/`, `templates/`, and `sass/`
  for Intro-family themes.
- Tooling, tests, docs, and CSS sources (`css/`, `scripts/`, `tests/`,
  `tools/`) can live in the same repo. Theme Kit 1.3.0 uploads only paths that
  match `GLOB_PATTERN` in `ntk/conf.py` (the directories above, with fixed
  extensions, no dot-files) and silently drops explicit paths outside it. Check
  that list again after a Theme Kit upgrade.
- `checkout/` is outside that list. Checkout files can be pulled, never
  pushed. The checkout design is set in the dashboard.
- `manifest.json` is not uploaded either.

## What To Commit

| File | Rule |
|---|---|
| `assets/main.css` (compiled) | Commit it. The platform does not compile CSS. Rebuild and commit it with every CSS source change. |
| `configs/settings_data.json` | Commit it as a seed. It is merchant state once the theme is live: before activation or any settings push, re-pull it from the theme whose saved values must survive and rebase your changes on that file. Never push it blindly. |
| `config.yml` | Never commit it; keep it in `.gitignore`. Shared targets take `NTK_APIKEY` from the environment plus explicit `--store` and `--theme_id` flags. |
| Deploy ledger | Commit it, or keep it beside the repo where every deployer reads the same file. |

Spark's `make dev` runs `ntk watch` and `make push` pushes to whatever
`config.yml` names. Use them only against a personal dev theme. Shared preview
themes and the live theme get `scripts/theme-deploy.py` only.

## Branches And Review

- One branch per change, reviewed in a PR.
- Gate the merged combination, not each branch alone: run the repo's checks
  (for Spark forks `make verify-theme` and `make css-drift`, plus the repo's own
  tests) on the merge result, either the PR's merge ref or a local
  `git merge --no-commit` into current main. When stacked PRs land, gate the
  final combination again.
- Deploy only commits the gate passed on. Where branch protection is not
  available, hold this as a procedure.
- Shared previews run merged commits. A branch that needs its own preview gets
  its own theme id.

## Deploying

`scripts/theme-deploy.py` (Python 3, stdlib only) deploys one commit to one
theme. Copy it into the repo's tooling (for example `tools/`), or run it from
this skill with `--repo <path>`:

```bash
export NTK_APIKEY=...                               # never in a file in the repo
python3 tools/theme-deploy.py plan --theme-id 42    # dry run; prints the commit sha
python3 tools/theme-deploy.py push --theme-id 42 --commit <sha from plan> --yes
python3 tools/theme-deploy.py readback --theme-id 42
python3 tools/theme-deploy.py status
```

Approve the plan output, then push that exact commit with `--commit`. Without
it, `push` resolves HEAD again and can deploy a commit nobody approved.

Configure `.theme-deploy.json` at the repo root:

```json
{"store": "https://example.29next.store", "protected_theme_ids": [1],
 "ledger": ".theme-deploy/ledger.jsonl"}
```

What it does:

1. Exports the commit with `git archive` (uncommitted work is never pushed;
   an unknown commit is refused).
2. Diffs it against the commit the ledger last recorded as `ok` for that store
   and theme, filtered to ntk's upload paths. With no ledger entry it pushes
   every theme file and says so. `--full` forces that.
3. Holds back `configs/settings_data.json` and leaves it out of the readback
   compare. `--include-settings-data` pushes and compares it, even when it is
   unchanged since the ledger commit.
4. Refuses protected theme ids and a committed `config.yml`. Runs `ntk list`
   before and after the push and refuses the active theme unless
   `--allow-active` (then follow `references/active-theme-publish-and-qa.md`).
   Exits 4 if the active theme changed during the push.
5. Pushes only the changed files from the export directory. It never calls
   `ntk push` with an empty list, because a pathless push uploads everything.
   It checks that ntk's `Uploading N files` count matches the list; ntk can
   exit 0 on some failures.
6. Pulls the whole theme into a temp dir and compares it with the commit. Text
   files are compared without their final newline, which the store has been
   observed to drop on readback. Files on the theme but not in the commit are
   listed.
7. Appends `{commit, theme_id, pushed, held, deleted, status}` to the ledger.
   Only `ok` entries become the next diff base, so a failed push is retried in
   full on the next push. `unverified` means files were pushed but the
   after-push `ntk list` failed; run `readback`.

`readback` with no `--commit` compares the theme with its ledger commit. A pass
means every theme file in that commit is on the theme unchanged, settings data
aside. Run it before pushing when someone else may have pushed to the same
theme. Each diff assumes the theme still holds the ledger commit; after a
readback FAIL (another deployer, `make push`, a dashboard edit), re-run `push`
with `--full`.

## Deleted Files

`ntk push` never deletes. `plan` lists theme files removed since the ledger
commit, and `readback` lists files still on the theme. Remove them in the
dashboard, or with `ntk watch`, which sends a delete only when a file it is
watching disappears:

1. `ntk list --store <store>` confirms the target is not the active theme.
2. Pull the whole theme into an empty directory:
   `ntk pull --store <store> --theme_id <id>` (a single-file pull fails on
   1.3.0).
3. Start `ntk watch --store <store> --theme_id <id>` there, delete only the
   listed files, and stop watch.

Watch uploads any file added or changed while it runs, so create nothing in
that directory after step 3 starts.

## Tracking Spark Upstream

```bash
git remote add upstream https://github.com/NextCommerceCo/spark.git
git remote set-url --push upstream DISABLED   # a fork never pushes to Spark
git tag spark-fork-point <upstream-commit>
```

- Start the fork from Spark's history (clone, not copy) so `git merge-base`
  finds the fork point.
- Take an upstream release on a branch: `git merge <release-tag>`, rebuild
  `assets/main.css`, run the gate, review in a PR.

## Merge Drivers (Optional)

Compiled CSS conflicts whenever both sides changed CSS sources. Keep ours and
rebuild:

```
# .gitattributes
assets/main.css    merge=keep-ours
```

Define `keep-ours` with `driver = true` in each clone's `.git/config`. Merge
with `--no-commit`, rebuild (`make css`), add, then commit. `make css-drift`
in the gate catches a missed rebuild.

Resolve `configs/*.json` and `locales/*.json` conflicts key by key, keeping
the merchant's saved values.

## Activation Runbook Outline

1. Freeze pushes to the target theme. `readback` against the ledger commit
   passes, and that commit is on main.
2. Pull saved settings fresh from the live theme. Rebase the target's
   `settings_data.json` on that file (keep the merchant's values, add only keys
   the new schema introduces). Push it as its own deploy with
   `--include-settings-data`, then read back.
3. Store-level items outside the theme: confirm the checkout design in the
   dashboard, and any pages, menus, or apps the new theme expects.
4. Request each platform route the store uses on the preview
   (`<store>?preview_theme=<id>`). A 200 with an empty body can mean no
   template serves that route; check before publishing.
5. Record the current live theme id as the rollback target and add it to
   `protected_theme_ids`. Publish in the dashboard.
6. `ntk list` shows the new theme Active. Run the smoke checks in
   `references/active-theme-publish-and-qa.md`.
7. Rollback is republishing the previous theme, which nothing has pushed to.
