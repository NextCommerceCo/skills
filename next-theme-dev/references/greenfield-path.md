# next-theme-dev: From an Empty Store (Greenfield Path)

Companion to `SKILL.md`. Load this file when starting a theme on an empty store with no existing live theme. Paths below (`references/...`, `scripts/...`) are relative to the skill directory.

## From an Empty Store (Greenfield Path)

Use this path when the merchant store already exists but there is no theme
checkout, local theme directory, `config.yml`, or existing `theme_id`. The goal
is a new, unpublished theme in the selected family with a working preview URL.
Do not activate the new theme during development.

### 1. Identify and Choose the Theme Family

Identify the family before acquiring starter code or running setup. Use the
markers and runtime-contract tables in `Identify the Theme Family First` in
`SKILL.md` (under Architecture), then choose Spark, Intro Bootstrap, or a custom
theme with the operator. Do not default to Spark merely because the store is empty.

### 2. Acquire the Selected Theme

**Spark branch:** Clone the public Spark starter over HTTPS into a new local
directory:

```bash
git clone https://github.com/NextCommerceCo/spark.git theme
cd theme
```

Keep Spark's existing `.gitignore`; it already ignores `config.yml`.

**Intro Bootstrap branch:** Intro Bootstrap is distributed as a ZIP upload and
dashboard install, not as a public git clone. Obtain the approved ZIP from the
operator, use the Storefront dashboard theme-install flow to install it as an
unpublished theme, and then check out that installed theme after credentials
are available. Do not invent or recommend an upstream git URL.

**Custom-theme branch:** Obtain the owner-approved complete theme codebase or
installable package. Preserve its local runtime and build contract.

### 3. Get Theme API Credentials

In Storefront admin, go to **Settings > API Access**, create an OAuth app,
assign a user, and enable these permissions:

- `themes:read`
- `themes:write`

### 4. Create or Check Out the New Unpublished Theme

Install `ntk` first if it is missing (`pip install next-theme-kit`; see the
Preamble environment check).

**Spark branch:** From the Spark directory, run this invocation with the long
flags:

```bash
# Load THEME_API_KEY from a secret manager or protected environment file, then:
NTK_APIKEY="$THEME_API_KEY" ntk init --name="<theme name>" --store="https://<store-subdomain>.29next.store"
```

Set `THEME_API_KEY` from an environment file or in the shell without echoing
it. Spark's `.gitignore` does not cover conventional env files, so add the
chosen filename (for example `.theme-build.env`) to `.gitignore` before
creating it, or keep the file outside the checkout entirely. Rotate the key if
it was ever pasted literally into a command.

The short forms `-n`, `-a`, and `-s` also exist. Prefer the long flags in
handoffs and runbooks.

`ntk init` does not require an existing `theme_id`. It creates a new theme on
the store through the Admin themes API, then writes `config.yml` in the current
directory. That file includes the newly assigned `theme_id`.

`ntk init` does not create theme directories or starter files. Run it only
after cloning or copying a complete theme codebase.

**Intro Bootstrap branch:** After the dashboard ZIP install, use `ntk list` to
find the installed unpublished theme ID, then use the existing-theme
`ntk checkout` flow from the Preamble. Do not run `ntk init` from an empty
directory and do not substitute Spark files for the Intro package.

**Custom-theme branch:** Follow the owner-approved package/install path. Use
`ntk init` only when the local directory is already a complete theme codebase;
otherwise install it through the dashboard and check it out as an existing
theme.

The new theme is not active and does not affect the live storefront unless
someone activates it in the dashboard. Do not activate it during development.

Theme Kit 1.3.0 writes human-readable output. For automation, save and inspect
the complete output as well as the exit code. Invalid credentials, missing
resources, persistent connection or throttle failures, and a failed push exit
non-zero. Other server responses are not guaranteed to do so, so a zero exit
code alone is not proof that the intended state exists.

### 5. Preflight With `ntk list`

Before the first push, run:

```bash
ntk list
```

First inspect `config.yml` and confirm its `store:` value is the expected
`<store-subdomain>.29next.store` store and its `theme_id` is the intended new
theme. Never push until both values match.

Then use the `ntk list` output to confirm both conditions:

1. The intended new `theme_id` appears in the theme list. For Spark, use the
   ID written by `ntk init`. For Intro Bootstrap and dashboard-installed custom
   themes, use the ID written by `ntk checkout` after selecting the installed
   theme.
2. The theme marked `(Active)` is not the new theme.

Read the human-readable list and confirm the new theme appears before
continuing. Do not infer success from the exit code alone.

### 6. Build and Review the Initial Upload

Run the selected theme's own build and verification pipeline before uploading.
For Spark, use the standalone Tailwind CLI through its Make targets: run
`make install-tailwind` when needed, then `make verify-theme` (the complete
pre-upload check; fall back to `make build` or `make css` plus `make css-check`
if the target is absent). Its `test` step uses plain `python3`, so
Django-gated tests skip silently where that interpreter lacks Django 4.2; run
the gate under a Django 4.2 interpreter and check the skip count (the Spark
gates row in `references/platform-behaviors.md` lists what CI adds). For
Intro Bootstrap, preserve its `sass/main.scss` to
`assets/main.css` path and use `ntk watch` for local Sass compilation only after
the live-mutation approval gate; watch also pushes. The `ntk` CLI has no
CSS-build subcommand beyond `sass`.

**Spark branch:** Review every file intended for the first upload. After
satisfying the "Live Theme Mutation Approval Gate", upload the reviewed Spark
baseline:

```bash
# Initial Spark upload, excluding saved Theme Editor state.
# (css/ source is not an ntk-accepted directory; the compiled
# assets/main.css artifact is what uploads.)
for dir in assets configs layouts locales partials templates; do
  [ -d "$dir" ] && find "$dir" -type f
done \
  | grep -v '^configs/settings_data.json$' \
  | while IFS= read -r file; do ntk push "$file" || exit 1; done
```

This first reviewed baseline is the exception to the changed-files-only rule.
For later uploads, follow "ntk Push: Only Changed Files". The approval gate
applies to every push, including this non-active theme. `settings_data.json` is
saved Theme Editor state; seed it only as a deliberate, separately called-out
store-state change. Theme Kit 1.3.0 stops a push on the first failed upload and
exits non-zero, but it does not report per-file results or the files it did not
attempt. Keep the reviewed file list, read the complete output, and verify the
remote result before treating a multi-file upload as complete.

**Intro Bootstrap branch:** The dashboard ZIP install is the initial baseline;
do not replace it with a Spark upload. Review the SCSS source, obtain approval
before `ntk watch`, inspect the generated `assets/main.css`, and follow "ntk
Push: Only Changed Files" for subsequent targeted changes.

**Custom-theme branch:** Treat a dashboard-installed package as the baseline,
or use the Spark-style reviewed first-upload loop only when the approved custom
source is a complete local codebase that still needs registration.

### 7. Derive and Verify the Preview URL

The CLI prints the preview URL only while `ntk watch` is running. Do not start a
watch session merely to discover it. Derive it from the confirmed store
subdomain and the `theme_id` in `config.yml`:

```text
https://<store-subdomain>.29next.store/?preview_theme=<theme_id>
```

Open that URL and verify that it renders the uploaded unpublished theme. Confirm
the URL uses the new theme ID and that the live storefront remains on the theme
marked `(Active)` by `ntk list`.

### 8. Credential and CLI Safety

`ntk init` and `ntk checkout` write `config.yml`. A key supplied through
`--apikey` is saved there as plaintext; a key supplied through `NTK_APIKEY` is
not. `NTK_APIKEY` takes precedence over both `--apikey` and the saved key.
Choose the route by context as described in the preamble: `--apikey` for a
local developer checkout (README-standard, self-contained config.yml),
`NTK_APIKEY` for CI and ephemeral environments.
Spark's `.gitignore` already ignores `config.yml`. If working in a non-Spark
bare directory instead, add it to `.gitignore` before the first `ntk` command.
Never commit or share `config.yml`.

For named environments and target confirmation, follow the connection setup in
the preamble.

The complete Theme Kit 1.3.0 command set is `init`, `list`, `checkout`, `pull`,
`push`, `watch`, and `sass`. There is no `tailwind` subcommand. Run the theme's
own local tests and build checks before upload, then verify the rendered route
on the preview domain.

---
