# next-campaigns-create: staying up to date

Companion to `SKILL.md`. Load it when the operator asks how to update the skill,
where release notes are, or runs a copy installed under the old
`next-create-campaign` name. Phase 0 in SKILL.md runs the version check itself.

- The installed version is the `version:` line in `SKILL.md`'s frontmatter, also
  printed by `bash <skill-dir>/next-campaigns-create.sh --version`.
- `bash <skill-dir>/next-campaigns-create.sh check-update` compares it with the
  published version and prints the update command for this copy (Phase 0 runs
  it). Add `--no-cache` to skip the one-day cache.
- From a checkout of `NextCommerceCo/skills`,
  `git pull --ff-only && ./skills.sh status` reports `stale` when a newer
  version exists, and
  `./skills.sh install <claude|codex|agents|all> next-campaigns-create` updates
  it. Use `--force` only after reviewing a `modified` row.
- Without a checkout, run `npx skills update`.
- To check for a newer version without a checkout, compare `--version` with the
  `version` of the `next-campaigns-create` entry in
  https://raw.githubusercontent.com/NextCommerceCo/skills/main/skills.json.
- Versions before 0.6.0 shipped as `next-create-campaign`. The installer does
  not update or remove a copy under that name: install `next-campaigns-create`,
  then delete the old directory (`~/.claude/skills/next-create-campaign`,
  `~/.codex/skills/next-create-campaign` or `~/.agents/skills/next-create-campaign`).
  A 0.5.0 copy's `check-update` looks up the old name, which is no longer in the
  catalog, so it reports that it could not check rather than naming 0.6.0.
  The launcher is now `next-campaigns-create.sh`, `discover` defaults to
  `./next-campaigns-create-runs/`, and the interpreter override is
  `NEXT_CAMPAIGNS_CREATE_PYTHON`. An existing `next-create-campaign-runs/`
  directory still works when its files are passed by path, as long as it stays
  gitignored.
- Release notes and breaking changes live in the merged pull request that
  carried each version bump, titled `next-campaigns-create X.Y.Z: ...` from
  0.6.0 and `next-create-campaign X.Y.Z: ...` before that (the first one is
  `Add next-create-campaign public skill`). They are listed at
  https://github.com/NextCommerceCo/skills/pulls?q=is%3Apr+is%3Amerged+next-campaigns-create
  (0.6.0 onward) and
  https://github.com/NextCommerceCo/skills/pulls?q=is%3Apr+is%3Amerged+next-create-campaign
  (earlier versions).
- There are no tags or releases. Copies older than 0.5.0 do not have
  `check-update`; they need one manual update before it starts working.
