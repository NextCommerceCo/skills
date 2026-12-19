---
name: next-theme-migrate
version: 0.1.2
description: |
  Migrate a NEXT store's live Intro Bootstrap or custom theme to a Spark fork
  as a new unpublished theme, preserving storefront behavior and analytics.
  Ships an offline source-theme inventory script; covers fork/push guard,
  settings/locale crosswalk, parity proof, and activation with rollback.
  Use when: migrating an Intro Bootstrap or custom theme to Spark, auditing
  what a live {% core_js %} theme does, or planning a Spark cutover.
  Not for Shopify themes (use the Shopify import skill) and not for
  single-section edits (use next-theme-dev).
allowed-tools:
  - Bash
  - Read
  - Write
  - Edit
  - Grep
  - Glob
  - AskUserQuestion
---

# NEXT Theme Migration (Intro Bootstrap or custom to Spark)

Moves a store from its live Intro Bootstrap or custom theme to a fork of
Spark. The live theme is both the design source and the behaviour oracle (the
reference every check compares against). This skill owns the procedure and
the phase 0 inventory. `next-theme-design` captures the live pages and
`next-theme-dev` builds, gates and uploads. A Shopify source belongs to the
Shopify import skill, which is separate from this catalog.

## Using This Skill

This skill works with any AI coding tool that can load a markdown file as context.

| Tool | How to Use |
|------|-----------|
| **Recommended** | Clone `NextCommerceCo/skills` and run `./skills.sh`; install this skill, `next-theme-dev`, `next-theme-design` and `next-theme-figma` into the same target. |
| **No checkout** | Use `npx skills add NextCommerceCo/skills -g --skill next-theme-migrate` (and the same for the three theme skills); add `-a <agent>` for a specific agent. |
| **Fallback** | Load this `SKILL.md` as a system prompt, context file, rule, or chat upload if your tool does not support native skills. |
| **Version check** | From a source checkout, run `./skills.sh status all next-theme-migrate`. |

If `next-theme-dev` or `next-theme-design` is not installed, stop and name it
with its install command (`./skills.sh install <target> <skill>`); never
re-derive what it provides.

## Before You Start

- **Owner.** Name the person who approves for this store (the merchant or the
  person they named). Four things always need their yes in their own words:
  any push to the store (creating the preview theme included), any upload to
  the store's media library (Storefront > Assets; they approve the file
  list), any write of `configs/settings_data.json`, and activation. A standing yes for pushing
  reviewed files to the one preview theme is fine; each deliberately altered
  push (a diagnostic template, a negative control) still needs its own yes.
- **Read-only themes.** The live theme and every theme that existed before
  this migration are never written. No `ntk watch`, no pathless `ntk push`.
- **Inputs.** A theme API key handled as next-theme-dev's credential section
  says, with `assets:read` and `assets:write` added when the fork hosts media
  in Storefront > Assets, a clone of `NextCommerceCo/spark` at the commit you will fork, Python
  3.10 or newer, and a headless browser for captures and checks.
- **No live side effects.** In every browser check, block the analytics hosts
  the store uses and assert on what the page publishes instead. Place no
  orders: stop at checkout start.

## The Porting Rule

Spark built-ins first. Carry source markup and behaviour only where Spark
lacks it. Never port compiled bundles or theme JS wholesale.

- Before each slice, list what Spark already ships at the fork commit for that
  surface: Theme Settings, locale keys with their translations, stock assets,
  components. Use them. A difference this causes from the live theme's exact
  text or art is declared and shown on the preview, not engineered away.
- Compiled bundles, vendor scripts and theme JS are reference: read them to
  learn what the live theme does, then build that behaviour on Spark's
  components.
- The live theme has its own defects. For each one found, record a ruling:
  carry for parity, fix and declare the difference, or report to the merchant.
  Merchant data problems (a retired product still picked in a setting, copy
  filed under the wrong SKU) are the merchant's to fix in the dashboard.
- Lean rule: make the smallest change per finding. If matching a live quirk
  needs disproportionate code for little shopper value, list it as residual
  risk instead of building it.

## Checkout

Checkout is store-level and global, set in the dashboard. The served
`/checkout/` page loads platform assets, not theme files, and ntk does not
upload `checkout/` (Theme Kit 1.3.0). A `checkout/checkout.html` in the pulled
theme is a record only. Never try to push it. Check checkout parity on the
served page, and at activation have the owner confirm the store's checkout
design is the intended one.

## Workflow

Each phase ends with an exit check. Do not start a phase until the previous
one's check holds. Phases 2 to 6 are slices: build each through next-theme-dev,
push to the preview, and compare against the live theme before moving on. An
early preview push and an owner look find more real faults than extra source
review rounds.

### 0. Classify and baseline

1. Record `ntk list`: every theme id that exists now. These are the protected
   ids for the push guard.
2. Pull the live theme read-only into a fresh scratch folder outside any git
   worktree, as next-theme-dev's "Sync Before Editing" describes.
3. Run the inventory:

   ```bash
   python3 <migrate-dir>/scripts/migrate-inventory.py \
     --source <pulled live theme> --spark <spark clone> --out <scratch>/inventory
   ```

   It writes `inventory.json` and `migration-brief.md`: family, template gaps,
   checkout, settings crosswalk, locale gaps, theme code, third-party scripts
   and other external hosts, tags and app hooks, and behaviour seeds. Seeds are keyword heuristics:
   confirm each on the live theme. See [Inventory script](#inventory-script).
4. Record the fork point: Spark version and commit from the brief.
5. Capture the live pages with next-theme-design: each route at 390, 768 and
   1440, including open states (drawer, menus, pickers) at every width. Seed
   section targets from the include order in `templates/*.html`; each phase
   owes element targets for what it builds.

**Exit:** inventory and brief saved with the source tree hash, and the pull
kept for the rollback check; protected ids recorded; fork point recorded; the
owner has confirmed the family, the behaviour seeds, which third-party scripts
stay, and the installed apps in the dashboard (Apps). The theme API cannot list
apps, and server-side or checkout-only apps leave no trace in theme HTML.

### 1. Fork Spark and create the preview

1. Fork Spark with full history into the store's theme repo, record the fork
   point in the repo, and disable pushes to the upstream remote.
2. Set up next-theme-dev's optional git workflow:
   `references/git-theme-workflow.md` and `scripts/theme-deploy.py` in that
   skill. Its `protected_theme_ids` are every theme id from phase 0. Never pass
   `--allow-active` during a migration, and push `settings_data.json` only to
   the preview with `--include-settings-data` and the owner's yes. Confirm a
   push to the live id is refused before the first real push.
3. Create the unpublished preview theme (owner's yes). `ntk init` registers a
   blank Spark theme, not a copy of the live one: never publish it as a swap.
4. Push the first build and read it back.

**Exit:** preview id recorded; guard refusal of the live id shown; readback of
the first push matches the pushed commit; Spark's own checks pass with Django
installed, so render tests run instead of skipping.

### 2. Shell, settings and locales

Layout, header, footer, menus, tokens and fonts first, then:

- **Settings crosswalk.** Start from the inventory's `settings` section. Map
  each source value onto the Spark setting that does the same job; Spark's
  `docs/intro-bootstrap-comparison.md` seeds the Intro mappings. Where Spark
  has no equivalent, add the setting with the source id and type so the saved
  value carries over. Spark's gate scripts may reject setting types or URL
  names the source uses (at Spark 1.6.0: `file` in
  `scripts/check-settings-parity.py`, `core:set-storefront` in
  `scripts/url-name-allowlist.txt`; the brief lists source-only types Spark's
  schema never uses). Extend the gate in the fork, note it as an upstream
  candidate, and keep the source type.
  Keep a settings map: source id, fork id, Spark overlap.
  The repo's `settings_data.json` is a seed for the preview only. Activation
  replaces it with a file rebuilt from a fresh live pull, commits that, and
  pushes it to the new theme before publishing.
- **External assets.** Confirm each host under "Other external hosts" in the
  brief loads on the live theme. A 4xx or browser-blocked stylesheet, font or
  media file is a live-theme defect for the owner to rule on under the porting
  rule; never carry it unexamined.
- **Theme media.** Sort every media file the fork still uses by the "What
  goes where" table in next-theme-dev `references/storefront-media-library.md`.
  Video, photography, and logos go to Storefront > Assets and are linked by
  CDN address, not copied into the fork's `assets/`. These stay theme assets,
  as the SOP's exceptions say: images chosen in Theme Editor settings (with the
  saved values that point at them; activation re-syncs those from the live
  theme), heroes that must stay wider than 2,000 px (the library scales wider
  images down, which would break parity), icons, and fonts. The source
  theme's own files are never deleted: it is the rollback.
- **Locales.** Every key the theme uses must exist in every locale file: a
  lookup of an absent key can switch the rest of the page to the default
  language. Spark's tests also require all its locale files to share one key
  shape. New keys carry English in every file until translated; Spark's
  built-in keys keep their shipped translations; wording a shopper sees is
  carried as the live theme shows it. Check the preview in a non-default
  language, not only in local tests.

**Exit:** shell on the preview matches the live theme at 390, 768 and 1440
within the agreed tolerance; settings map written; every used key present in
every locale file; non-default language checked on the preview.

### 3. Attribution and analytics

1. Before changing any attribution code, record the live theme's customer
   events as the oracle: for each shopper action (page load on home, category
   and product; add to cart; quantity change; remove; checkout start), the
   events published and their payloads, with exact field paths taken from the
   recordings.
2. Intro themes load the platform's pixels bundle through `{% core_js %}`.
   Spark uses `{% pixels %}` inside its `pixels` block, a fleet requirement in
   Spark's `theme-contract.json`. The fork has no `{% core_js %}`.
3. Keep every app hook the live theme renders (the inventory lists both sides);
   `global_header` stays in `<head>`.
4. The pixels bundle wraps `window.fetch` to publish events from GraphQL
   responses, so cart code must call the live `window.fetch` at call time.
5. Hard-coded third-party scripts from the inventory: carry each behind a
   Theme Setting or drop it, as the owner ruled.

**Exit:** the preview publishes the same events, with the same ids, for each
action as the oracle; removing `{% pixels %}` on a scratch build makes the
check fail.

### 4. Cart and side cart

Spark's drawer, progress bar, gift and upsell settings come first. Work
through the side-cart differences list in
[references/phases.md](references/phases.md#cart-and-side-cart) and record a
ruling for each. The header cart count stays client-side because pages are
cached.

**Exit:** cart rows pass on the preview in every currency the store sells,
including an empty cart, a standalone product and a product with variants.

### 5. Product page buy box

Keep every product template file name the live theme has
(`templates/catalogue/product.<key>.html`), so products that select one keep
working. Use Spark's variant picker and add-to-cart. A standalone product adds
by its own id. List the product metadata keys the live templates read and
check each renders.

**Exit:** each product template on the preview matches the live theme at the
three widths, and add to cart publishes the oracle's events.

### 6. Home, catalogue and content routes

Check every platform route the live theme serves, including the ones the
source has no template for (the brief's route table). For each, request it on
the live theme and on the preview, and record status and content. On a custom
theme, a route with no template may serve a blank 200 page: check, do not
assume. Activating Spark changes those routes, so the owner rules on each. Also
request a missing product, category, page and blog post on the preview: each
should answer 404, not 500.

**Exit:** every route has a recorded before and after and an owner ruling
where they differ.

### 7. Proof

Choose a proof tier with the owner. Light: visual, route and event checks.
Full: differential recordings of live against preview. Details, row design and
the instrument's failure modes are in
[references/proof-tiers.md](references/proof-tiers.md).
Inconclusive never counts as pass.
Settle fine visual detail on the preview against the live site with the owner,
not in source review.

**Exit:** every row passes or has a difference the owner accepted.

### 8. Activation

Follow [references/activation-runbook.md](references/activation-runbook.md):
re-pull live settings and rebuild `settings_data.json` on them, check the
preview's theme files equal the recorded commit by readback with no orphan
files left on the preview, get the owner's
approval, the owner publishes, read back, and keep the old theme ready for
rollback.

**Exit:** the new theme is active, readback matches, first checks pass, and the
rollback target is unchanged.

## Platform Traps

Platform behaviour that bites a migration (readback differences, upload paths,
locale lookups, template errors) lives in next-theme-dev's
`references/platform-behaviors.md`; caching is in next-theme-dev's SKILL.md
("Full-Page Caching"). Read it before phase 1. Two checks to run
here: the store strips a file's final newline on readback (observed), so
compare with the final newline dropped from each side; and a route the source
has no template for may serve blank on the live theme.

## Inventory Script

`scripts/migrate-inventory.py` is standard library only and makes no network
request. It reads the source theme folders (`assets`, `checkout`, `configs`,
`layouts`, `locales`, `partials`, `sass`, `templates`) and never reads
`config.yml`.

| Output | Holds |
|---|---|
| `classification` | `spark` (manifest names Spark, or two or more Spark markers without `{% core_js %}`), `intro-derived` (`{% core_js %}` or Intro markers), or `custom`, with reasons and stock-Intro partial overlap |
| `fork_point` | Spark version, commit and dirty state from the `--spark` checkout |
| `templates` | source, Spark, both; platform routes with no source template flagged `check live: may serve blank`; source-only templates, with alternates marked |
| `checkout` | `checkout/` files and the dashboard-only note |
| `settings` | source settings matched to Spark by id (with type check), source-only, Spark-only, saved values without schema, values pointing at `uploads/`, source-only types Spark's schema never uses |
| `locales` | `{% t %}` keys missing from Spark's locale files (per file), keys missing from the source's own default file, dynamic lookups to check by hand |
| `assets` | theme JS and CSS with sizes; compiled or vendored files marked reference only; image and font counts (the image count also includes `.mp4`, `.webm`, `.svg`, and `.ico`; sort each file the fork uses under "Theme media") |
| `third_party` | script domains, other external hosts (stylesheets, fonts, media, links), pixel signatures hard-coded in templates |
| `tags` | tag counts, `core_js`, `pixels`, `csrf_token`, app hooks on both sides |
| `behaviours` | heuristic seeds: side cart, upsell, order bump, gift or progress bar, reviews, subscriptions |

`source.tree_sha256` is the baseline hash of the theme files, leaving out
`configs/settings_data.json` because dashboard edits change it routinely.
`source.file_sha256` holds per-file hashes, so a changed hash can be traced to
its files when the phase 0 pull is gone. Exit codes: 0 written, 1 bad input,
2 refused (`--out` inside an input folder).

## Hand-offs

| Need | Skill |
|---|---|
| Capture live pages, sections, geometry, copy, behaviours | next-theme-design |
| Package format, build, gates, uploads, media hosting in Storefront > Assets, git workflow, platform traps | next-theme-dev |
| Spark section roster | next-theme-figma `references/spark-section-roster.md` |

Record each declared difference as a divergence-ledger entry in the handoff
package (next-theme-dev `references/design-handoff-format.md`).
