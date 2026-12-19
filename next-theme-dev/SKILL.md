---
name: next-theme-dev
version: 1.18.0
description: |
  Next Commerce theme development for Spark, Intro Bootstrap, and custom
  storefront themes. Use when building, modifying, or debugging themes with
  Django Template Language, Theme Settings, ntk CLI, storefront GraphQL,
  Tailwind/Spark Web Components, or Intro Bootstrap/SCSS patterns. Also use
  after next-theme-figma (Figma source) or next-theme-design (live site or its
  HTML) has prepared a storefront handoff package.
  Trigger when working in a theme directory with manifest.json, config.yml, or
  standard directories such as assets/, configs/, layouts/, templates/, and
  partials/.
allowed-tools:
  - Bash
  - Read
  - Write
  - Edit
  - Grep
  - Glob
  - AskUserQuestion
---

# Next Commerce Theme Development

> **Three linked theme skills.** `next-theme-figma`, `next-theme-design`, and
> `next-theme-dev` are installed and used together. `next-theme-figma` turns a
> Figma source into a handoff package and holds the Spark section roster and
> the copy lint that the other two use. `next-theme-design` turns a live site
> or its HTML into a handoff package and holds the in-page capture script.
> `next-theme-dev` validates the package and builds the theme from it, and
> holds the package format, scaffolder, validator, and geometry assertion.
> Work always runs from one source skill into `next-theme-dev`. If a sibling
> this skill needs is not installed, stop and name it with its install command
> (`./skills.sh install <target> <skill>`); never re-derive what it provides.

## Using This Skill

This skill works with any AI coding tool that can load a markdown file as context.

| Tool | How to Use |
|------|-----------|
| **Recommended** | Clone `NextCommerceCo/skills` and run `./skills.sh`; choose your local agent target and this skill. |
| **No checkout** | Use `npx skills add NextCommerceCo/skills -g --skill next-theme-dev` and add `-a <agent>` when you want a specific agent. |
| **Fallback** | Load this `SKILL.md` plus any `references/` file it routes to for your task as a system prompt, context file, rule, or chat upload if your tool does not support native skills. |
| **Version check** | From a source checkout, run `./skills.sh status all next-theme-dev`. `stale` means the installed copy is older, `modified` means equal versions differ, `local-newer` protects a newer installed copy, and `unknown-version` flags a version outside `X.Y.Z`. Review with `dry-run` before refreshing. |

---

## Reference Routing (load the files that apply to your task)

| Task / mode | Load |
|---|---|
| Ingesting a `next-theme-figma` or `next-theme-design` handoff package | `references/handoff-entry.md`, `references/design-handoff-format.md` |
| Starting from an empty store (choose Spark, Intro Bootstrap, or custom theme) | `references/greenfield-path.md` |
| Design-to-theme build and visual/geometry fidelity loop | `references/design-to-theme.md`, `references/geometry-and-readback-gates.md` |
| Feature implementation recipes (side cart, menus, templates, translations) | `references/task-recipes.md` |
| Adding, moving, or linking theme video, photography, or logos (Storefront > Assets) | `references/storefront-media-library.md` |
| Pushing and verifying a theme | `references/deployment-workflow.md`, `references/geometry-and-readback-gates.md` |
| Pushing to, publishing, or activating the active theme (conditional) | `references/active-theme-publish-and-qa.md` |
| Optional git-based deploy workflow (`scripts/theme-deploy.py`) | `references/git-theme-workflow.md` |
| Platform & Spark behaviors, gotchas, and checks | `references/platform-behaviors.md` |
| Editing an Intro Bootstrap theme (preservation contract) | `references/intro-preservation-contract.md` |

---

## Recommended Build Loop

For theme builds, follow **build → independent review → repair → verification**.
The main session owns the plan, integration, and final acceptance. Choose subagent
assignments and available models appropriate to the work, explicitly preferring
cheaper capable models for bounded implementation, inspection, and repair.

Have a fresh reviewer inspect the result against the source material and actual
theme preview and runtime evidence, without the builder's rationale. Keep one
writer at a time. Resolve concrete findings and rerun the relevant geometry, copy,
readback, and behavior checks before declaring completion. After two unsuccessful
repair rounds, reassess the approach or surface the blocker. Scale review depth to
the task and preserve the existing checks and approval boundaries.

If delegation is unavailable or disallowed, perform a distinct self-review in the
current session and disclose that no independent agent reviewed the result.

## Preamble — Environment Check

If the task starts from a Figma storefront design, run `next-theme-figma` first
when practical. That upstream skill validates the Figma source, classifies
sections/assets, records theme/platform divergences, captures reference
screenshots, and produces the implementation handoff. If the task starts from a
live website or its HTML, run `next-theme-design` first; it captures the page
and produces a live-site handoff package in the format this skill owns. Use
this skill after the handoff exists to make the actual DTL, Spark, CSS, ntk,
and storefront QA changes.

Run these checks at the start of every theme task to understand the working context:

```bash
# Check ntk installation
if command -v ntk >/dev/null 2>&1; then
  NTK_PATH="$(command -v ntk)"
  echo "$NTK_PATH"
  "$NTK_PATH" --help 2>&1 | sed -n '/NEXT Theme Kit version/{p;q;}'
else
  echo "ntk not installed — install via pipx, uv, or pip"
fi

# Check Python
python3 --version 2>/dev/null || python --version 2>/dev/null || echo "Python not found"

# Check for theme config
[ -f config.yml ] && echo "config.yml found" || echo "No config.yml — use 'ntk checkout' for an existing theme or 'ntk init' from a complete theme codebase"

# Identify theme
[ -f manifest.json ] && cat manifest.json || echo "No manifest.json"
```

Use the public Theme Kit guide for connection setup and command behavior:
`https://developers.nextcommerce.com/docs/storefront/themes/theme-kit`.

The CLI guidance in this skill was checked against NEXT Theme Kit 1.3.0. Its
released commands are `init`, `list`, `checkout`, `pull`, `push`, `watch`, and
`sass`. 1.3.0 waits 0.4 s before every request and makes up to three attempts
when a request is throttled (429 "throttled"), times out, or loses its
connection. Each attempt times out after 30 s.
Identify the active CLI from the resolved executable and the version line it
emits. Do not infer its version from a different Python interpreter's package
metadata: pipx, uv, and system Python can each contain separate installations.

Create the API key in Storefront admin under **Settings > API Access**:

1. Create an OAuth app, give it a name, and assign a user.
2. Enable `themes:read` and `themes:write` in the Permissions tab.
3. Save the app and copy the generated API key.

For an existing store theme, list themes and then check out the intended
theme. Pick the key-handling route by context:

**Local developer checkout (default).** Follow the standard flow from the
Theme Kit README: pass `--apikey` once and let ntk save it into `config.yml`
so later commands need no flags. This is the expected shape for a long-lived
checkout on a developer machine, and it matches how existing checkouts in a
multi-store workspace are normally configured:

```bash
ntk list --env=development --apikey="$THEME_API_KEY" --store="https://<store-subdomain>.29next.store"
ntk checkout --env=development --apikey="$THEME_API_KEY" --theme_id=<id> --store="https://<store-subdomain>.29next.store"
```

**CI and ephemeral environments.** Load the key into `NTK_APIKEY` instead.
`ntk checkout` then downloads the files and writes `config.yml` without
saving an environment-supplied key, so no credential lands on disk:

```bash
export NTK_APIKEY="$THEME_API_KEY"
ntk list --env=development --store="https://<store-subdomain>.29next.store"
ntk checkout --env=development --theme_id=<id> --store="https://<store-subdomain>.29next.store"
```

For an agent-driven checkout on a developer's machine, ask the operator which
route they want before running it. Saving the key (`--apikey`) matches the
README and keeps the checkout self-contained like their other stores;
`NTK_APIKEY` avoids persisting the credential but leaves a `config.yml` that
needs the env var on every later command. Do not silently produce a checkout
whose `config.yml` shape differs from the operator's existing checkouts.

For a new theme, start from a complete theme codebase such as Spark, then run
`ntk init`. `ntk init` registers the current codebase and writes `config.yml`;
it does not scaffold or download theme files. Do not run it from an empty
directory.

Do not create `config.yml` by hand during normal setup. Manual configuration is
only a recovery path:

```yaml
development:
  apikey: <api_key>
  store: https://<store-subdomain>.29next.store
  theme_id: <theme_id>
```

When `--apikey` is used, `ntk init` and `ntk checkout` save the key in
`config.yml` as plaintext; that is the standard local-development shape, but
the key still lives unencrypted on disk — gitignoring `config.yml` only keeps
it out of source control, not out of disk snapshots, editor backups, or sync
clients. Use `NTK_APIKEY` in CI and other ephemeral environments because
Theme Kit 1.3.0 does not save an environment-supplied key. The environment value takes precedence over both
`--apikey` and the value in `config.yml`. Ensure `config.yml` is gitignored
before running either command, and never commit or share it.

The file can contain several environments. Commands use `development` by
default; use `-e` or `--env` to select another entry. Treat the environment,
store, and theme ID as one deployment target when requesting approval.

`ntk pull` downloads the same theme files without writing `config.yml`. Use
`checkout` for initial connection and `pull` for later downloads that must not
change the saved connection settings.

Pull the whole theme, into a scratch directory when the checkout must not
change. `ntk pull <file>` fails on 1.3.0: the templates endpoint ignores the
`?name=` filter and returns the full list, which the single-file path cannot
read. It logs an error, writes nothing and still exits 0, so never script it. A pull can also download `checkout/` files that push never uploads (see
"Directory Structure").

---

## Implementation-Handoff Entry Contract

When building from a `next-theme-figma` or `next-theme-design` package, load [`references/handoff-entry.md`](references/handoff-entry.md) and [`references/design-handoff-format.md`](references/design-handoff-format.md) before touching theme files. Validate Figma packages (`figma-handoff.json`) with `theme-figma.js validate-package` and live-site packages (`design-handoff.json`) with `scripts/design-handoff.py validate`, honor their Spark section roster and token/divergence contracts, and never build from an unvalidated handoff.

---

## From an Empty Store (Greenfield Path)

When starting on an empty store with no existing theme, load [`references/greenfield-path.md`](references/greenfield-path.md) to choose the theme family (Spark, Intro Bootstrap, or custom — do not default to Spark), configure `ntk`, and run initial verification.

---

## Architecture

### Directory Structure

Every Next Commerce theme follows this structure:

```
theme/
├── assets/          # CSS, JS, fonts, icons, settings-selected images (served via CDN)
├── configs/
│   ├── settings_schema.json   # Theme editor field definitions
│   └── settings_data.json     # Stored setting values
├── layouts/
│   └── base.html    # Main layout (all pages extend this)
├── locales/         # Translation JSON files (en.default.json is the default; fr.json, etc.)
├── partials/        # Reusable template fragments
├── sass/ or css/    # Source stylesheets (sass/ for SCSS, css/ for Tailwind)
└── templates/       # Page templates (index.html, catalogue/, blog/, etc.)
```

Video, photography, and logos do not belong in `assets/`. They live in the
store's media library, **Storefront > Assets**, and templates link to their CDN
addresses (see "Theme Media in Storefront > Assets").

Checkout is not part of a theme. Checkout designs are store-global and set in
the dashboard. `ntk push` and `ntk watch` skip `checkout/` without an error,
and the Admin API rejects it. `ntk pull` of an older theme can still download
a `checkout/` file; treat it as a record only and check checkout on the served
`/checkout/` page. Spark owns the storefront cart plus the handoff to
`/checkout/`.

Design for the platform and Spark behaviors in
`references/platform-behaviors.md` (locale lookups, cart answers, settings
caps, readback, Spark gates and built-ins); each row has its check.

### Identify the Theme Family First

Do this before copying patterns between reference themes:

| Theme family | Markers | Use these patterns |
|--------------|---------|--------------------|
| **Spark** | `css/input.css`, committed `assets/main.css`, `scripts/sass-compat.py`, `assets/js/spark-cart.js`, `assets/js/components/spark-*`, `DESIGN.md` | Tailwind v4 standalone CLI, vanilla JS/Web Components, GraphQL-first side cart, roster-routed section partials (`roster_status`), fixed-order homepage section partials, app hooks |
| **Intro Bootstrap** | `sass/main.scss`, Bootstrap classes, `assets/js/cart.js`, `assets/js/side_cart.js`, jQuery before `{% core_js %}` | Bootstrap 5, SCSS, platform side cart scripts, jQuery/core_js integration |
| **Custom theme** | Mixed or merchant-specific structure | Preserve the local stack. Inspect README/CLAUDE/DESIGN docs before adding tools or renaming conventions |

For a v1 `next-theme-figma` handoff, `target.theme_family` and
`target.runtime_contract` are the recorded outcome of this identification.
Confirm those fields agree with the checked-out theme before implementation;
use the Implementation-Handoff Entry Contract when they do not.

Intro Bootstrap is a strong reference for DTL patterns, template contexts, URL names, and older storefront conventions. Spark is the modern starter direction: zero jQuery, zero Bootstrap, Tailwind CSS v4, GraphQL-first cart components, named homepage section partials, and public app-hook surfaces. Do not port stack-specific implementation details across themes unless the current theme already uses that stack.

Never recommend replacing a working Intro Bootstrap runtime -- including its
jQuery lifecycle, SCSS pipeline, and GraphQL fetch client -- with Spark's Web
Components or Tailwind stack merely because Spark is newer. A theme-family
migration is a separate, owner-approved project, not a byproduct of a design or
maintenance task. With the owner's approval, move a NEXT store from an Intro
Bootstrap or custom theme to Spark with the sibling skill `next-theme-migrate`.

Before attributing a defect to Spark or Intro Bootstrap, compare the exact
selector, template, asset, or line-ending behavior with the current upstream
starter and record the installed theme version when known. If the behavior is
absent upstream, classify it as store-local or version-specific rather than a
starter-theme defect.

Preserve the runtime contract for the identified family:

| Theme family | Runtime contract to preserve |
|--------------|------------------------------|
| **Spark** | `assets/js/spark-platform.js`; Web Components such as `<spark-cart-drawer>`, `<spark-add-to-cart>`, and `<spark-quantity>` from `assets/js/components/spark-*`; and `assets/js/spark-preview.js` when the theme exposes the preview indicator |
| **Intro Bootstrap** | jQuery loaded before `{% core_js %}`, plus the existing platform cart and side-cart scripts |
| **Custom theme** | Inspect the local base layout and scripts; do not infer either starter's contract |

### Template Language

Templates use Django Template Language (DTL):

- **Inheritance:** `{% extends "layouts/base.html" %}` + `{% block content %}...{% endblock %}`
- **Includes:** `{% include "partials/header.html" %}`
- **Variables:** `{{ product.get_title }}`, `{{ settings.primary_color }}`
- **Tags:** `{% for item in products %}...{% endfor %}`, `{% if condition %}...{% endif %}`
- **Filters:** `{{ price|currency:currency_code }}`, `{{ text|truncatewords:10 }}`

### Settings System

Theme settings let merchants customize their store without code:

- `settings_schema.json` defines the editor UI — groups of fields with types like `text`, `color`, `image_picker`, `select`, `menu`, `checkbox`
- `settings_data.json` stores the current live Theme Editor values
- Templates access values via `{{ settings.field_name }}`

**Settings Information Architecture:**
- **Organize by merchant mental model**, not developer taxonomy — use "Side Cart" not "Advanced > Cart Configuration"
- **5+ settings = own top-level section** — don't bury 14 cart settings inside a generic "Advanced" group
- **Use merchant-friendly labels** — "Suggested Products" not "Upsells", "Cart Title" not "cart_header_title"
- **Treat `settings_data.json` as merchant state, not code** — pushing it can overwrite Theme Editor changes made in the dashboard. For new controls, add the field/default to `settings_schema.json` and make templates handle missing values with `|default` or explicit fallback logic. Only push `settings_data.json` when intentionally changing the store's saved setting values.
- **Keep dev-only values out of the schema** — implementation details (e.g., `upsell_fallback_slots`) belong in `settings_data.json` defaults, not in the editor UI
- **Reward thresholds:** Core Spark ships one default threshold pair (`usd_goal_1`, `usd_goal_2`) with merchant-facing labels like "Free Shipping Threshold" and "Free Gift Threshold." Do not add hard-coded currency fields to a public starter unless the merchant specifically needs them. Theme developers can extend `partials/block_cart_progress_wrapper.html` and `settings_schema.json` for store-specific currency rules.
- **Geo/currency runtime data:** Templates can read active `currencies`, `storefront_geos`, `geo`, and `request.CURRENCY_CODE`, but `settings_schema.json` is static editor configuration. Do not assume Theme Settings can automatically generate fields from the store's configured markets.
- **Group ordering gotcha:** Display order is determined by first-seen in `settings_schema.json`, not JSON key order. Renaming a group key makes it appear last in the editor

---

## Reference Documentation

For detailed reference on template tags, objects, filters, and settings types, use the public developer docs first. These are the source of truth — consult them before writing template code.

| Topic | Public docs |
|-------|-----------|
| Theme Kit setup and commands | `https://developers.nextcommerce.com/docs/storefront/themes/theme-kit` |
| Template tags | `https://developers.nextcommerce.com/docs/storefront/themes/templates/tags` |
| Template filters | `https://developers.nextcommerce.com/docs/storefront/themes/templates/filters` |
| Template objects | `https://developers.nextcommerce.com/docs/storefront/themes/templates/objects` |
| URLs & template paths | `https://developers.nextcommerce.com/docs/storefront/themes/templates/urls-and-template-paths` |
| Settings field types | `https://developers.nextcommerce.com/docs/storefront/themes/settings` |
| Translations / i18n | `https://developers.nextcommerce.com/docs/storefront/themes/translations` |
| Storefront GraphQL API | `https://developers.nextcommerce.com/docs/storefront/graphql` |

Bundled references in this skill are indexed in **Reference Routing** at the top of this file.

If a local `developer-docs` checkout is available, it is useful for source-level docs changes and exact MDX references. Public merchant guidance should still point to `developers.nextcommerce.com`, not local absolute paths.

When you need to know what variables a template has access to, the objects reference includes a **Template Contexts** table that maps every template path to its available view-specific variables, plus a **Dashboard Cross-Reference** showing where variable data is configured in the admin.

---

## Critical Warnings

These will silently break things if ignored:

### Full-Page Caching: The Server vs. Client Boundary

This is the most important architectural constraint in Next Commerce themes. All storefront pages are **fully cached for 5 minutes** on mapped domains. The `.29next.store` network domain bypasses that mapped-domain edge cache layer; it does not bypass the page cache itself. After a push, page-cache turnover remains per-edge and non-atomic on any domain. The cache is keyed by URL + language + currency combination — so each locale variant (EN+USD, FR+EUR, etc.) has its own cached page, and all visitors with that same locale see the same cached HTML.

This means product pricing is safe in templates (it varies by currency, and the cache handles that). But per-user data — cart, authentication, wishlists — is unique to each individual and fundamentally incompatible with page caching.

**Server-side templates (DTL) are for public content (same for all visitors in a locale):**
- Product details, pricing, categories, blog posts, pages
- Store info, settings-driven UI, navigation menus
- SEO metadata, structured data

**Client-side JavaScript (via GraphQL API) is required for per-user content:**
- Cart state (item count, totals, line items)
- User authentication state (logged in/out, username)
- Wishlists, saved items, order history

Never put `{{ cart.num_items }}` or `{{ user.is_authenticated }}` in a cached template — one user's data gets served to everyone in that locale. This is why Next Commerce themes don't show a cart item counter in the nav by default — displaying it requires a client-side GraphQL call on every page load, which is an intentional performance tradeoff.

```
SAFE in templates (cached per locale)    REQUIRES GraphQL (per-user, client-side JS)
─────────────────────────────────────    ──────────────────────────────────────────
{{ product.get_title }}                  Cart contents, count, totals
{{ session.price.price|currency:... }}   User login state / profile
{{ settings.* }}                         Wishlists, saved items
{{ store.name }}, {{ menus.*.items }}    Order history
Product prices, categories, filters      Checkout state
```

The `/cart/`, `/checkout/`, and `/accounts/` paths are excluded from full-page caching, but any content in shared layouts (headers, footers via `layouts/base.html`) renders on every cached page.

### Never Use `{% csrf_token %}` Form POSTs for Add-to-Cart in Custom Templates

Full-page caching bakes the **cache-priming visitor's** CSRF token into the cached HTML. Every other visitor in that locale gets served a token that doesn't match their own `csrftoken` cookie, so a form POST to `cart:add` fails with a 403 — intermittently, only for some visitors, and never for the developer who just primed the cache. This class of bug is extremely hard to reproduce (it presents as "add to cart randomly hangs for some users") and has caused real production incidents. The platform-recommended fix is to run the add through the Storefront GraphQL API with `X-CSRFToken` read from the `csrftoken` cookie (cookie-sourced tokens are per-visitor, so they are cache-safe).

Two traps to avoid:

1. **Do not "simplify" an existing GraphQL add-to-cart back to a form POST.** If a merchant theme has a custom GraphQL add-to-cart, it was almost certainly built to escape this exact bug. Reverting it reintroduces a known-solved production incident.
2. **Do not trust platform source as permission.** The platform codebase contains mechanisms (`refresh_csrf()`, the `openSideCart` cookie) that make cached-page form POSTs look supported. These are internal plumbing for the standard Intro Bootstrap product-page flow — not a sanctioned pattern for custom templates.

### Compiled CSS Must Be Committed (Installable Themes)

The platform does not compile CSS server-side. Build tools (Tailwind binary, npm, Sass CLIs) are not preserved on `ntk push` and don't come down on `ntk pull`. This means **the compiled, minified output (`assets/main.css` for Tailwind themes, the compiled CSS for SCSS themes that build locally) MUST be committed to the repo** for the theme to be installable.

If `assets/main.css` is gitignored:
- Cloning the repo gives a styled-broken theme
- Pulling via ntk gives a styled-broken theme
- The merchant has to install a Tailwind toolchain just to get a working storefront

The right pattern:
- **Gitignore the binary** (`tailwindcss`, `node_modules/`) — platform-specific, large, and not needed at install time
- **Commit the artifact** (`assets/main.css`) — small, what actually ships, makes the theme self-contained
- **Add a `make release` (or equivalent) target** that rebuilds + stages the artifact so source and output stay in sync
- **Document the contract** in CLAUDE.md / README so future devs don't re-gitignore the artifact thinking it's "build output"

Treat the committed `main.css` as a versioned artifact. Drift between `css/input.css` and the committed output is a bug to be fixed before the next push, not a normal state.

### Tailwind + DTL: No Dynamic Class Construction

Never build Tailwind class names with template variables:
```django
{# BAD — Tailwind's purge scanner can't see runtime values #}
<div class="bg-{{ settings.primary_color }}">

{# GOOD — use CSS custom properties #}
<style>:root { --primary-color: {{ settings.primary_color|default:"#1E293B" }}; }</style>
<div class="bg-[var(--primary-color)]">
```

Tailwind scans source files at build time to determine which classes to include. Template variables only resolve at runtime on the server, so dynamically constructed class names get purged from the CSS output.

### No Non-ASCII in JavaScript Files

The platform processes all theme files through the DTL engine, including `.js` files. Non-ASCII characters (curly quotes, em dashes, emoji) in JS files cause encoding errors. Stick to plain ASCII in all JavaScript.

### Sync Before Editing: Pull and Diff First

The local checkout is not the source of truth. The store is. Merchants edit
in the Theme Editor, teammates push from other machines, and dashboard-side
tools write files, none of which reach a local directory until someone pulls.
A push sends the local file as-is and overwrites whatever the store had, so
editing a stale file and pushing it silently discards work done elsewhere.

Before editing any file on an existing store theme, and again before any
`ntk push` or `ntk watch` that was not preceded by one in the same session:

```bash
# Pull the remote theme into a fresh scratch directory, not over the checkout.
# Fail fast: a partial pull would make every remote file look like drift and
# could then copy truncated files over the checkout.
# The copied config.yml holds the API key: delete it as soon as the pull ends.
remote="$(mktemp -d)" && cp config.yml "$remote/"
(cd "$remote" && ntk pull); rc=$?; rm -f "$remote/config.yml"
[ "$rc" -eq 0 ] || { echo "ntk pull failed; aborting sync gate" >&2; exit 1; }

# Only after a verified pull: compare remote against local theme paths. The
# store strips a file's final newline on readback, so drop at most one trailing
# "\n" from each side before comparing. Anything printed is drift.
python3 - "$remote" . <<'PY'
import os, sys
DIRS = ("assets", "configs", "layouts", "locales", "partials", "sass", "templates", "checkout")
def files(root):
    out = set()
    for top in DIRS:
        for d, _, names in os.walk(os.path.join(root, top)):
            out.update(os.path.relpath(os.path.join(d, n), root) for n in names)
    return out
def body(path):
    data = open(path, "rb").read()
    return data[:-1] if data.endswith(b"\n") else data
remote, local = sys.argv[1], sys.argv[2]
r, l = files(remote), files(local)
for p in sorted(r - l): print("only remote:", p)
for p in sorted(l - r): print("only local: ", p)
for p in sorted(r & l):
    if body(os.path.join(remote, p)) != body(os.path.join(local, p)): print("differs:    ", p)
PY
```

A remote-only `checkout/` file is dashboard-owned and is not drift to push.

Read the complete `ntk pull` output as well as the exit code. Theme Kit 1.3.0
prints the file count it is pulling; if that count or the progress bar looks
short, treat the pull as failed and rerun it before diffing.

Resolve every drifted file before touching it:

- **Remote is newer:** copy the remote file into the checkout and continue
  from that version. This is the usual case.
- **Files only in the local checkout, or local edits the store lacks:** stop
  and confirm with the operator which side wins before editing. The compare is a
  filesystem comparison and knows nothing about git state, so a clean
  `git status` does not clear this case. Do not merge silently.
- **Line endings only:** `diff` after `tr -d '\r'` on both sides. If they
  then match, the file is not drifted; note it and move on.
- **`configs/settings_data.json` differs:** expected. It is saved Theme Editor
  state and changes whenever a merchant saves settings. Pull it, do not push
  it, unless the task is an intentional settings change.

Record the pull time in the approval prompt below so the operator can see
the push is built on a current copy. A push built on a checkout that was not
pulled this session is a live mutation of unknown scope and must not proceed.

### Live Theme Mutation Approval Gate

`ntk push` and `ntk watch` both mutate the selected remote store theme. Before
running either command, use `AskUserQuestion` to show the operator the exact
store, environment, theme ID and status, files or watch scope, and when the
checkout was last pulled and diffed against the store (see "Sync Before
Editing" above), then obtain explicit confirmation. Do not push or start a
watch session without that confirmation; approval for one command or watch
session does not authorize a later one.

If the selected target is the active theme, read
`references/active-theme-publish-and-qa.md` completely before publishing. Its
manifest, rollback, publish-order, cache-bypass, smoke-test, and evidence gates
are required in addition to this approval. A targeted push reduces scope, but
it is still a sequential live mutation rather than an atomic deployment.

While `ntk watch` is running, deleting a recognized local theme file deletes
the corresponding file from the store. Include that behavior in the approval
prompt, and do not run watch across cleanup or generator steps that may remove
files unexpectedly.

### ntk Push: Only Changed Files

After the operator confirms the live mutation, push specific files, never the
entire theme:
```bash
# Good
ntk push templates/index.html
ntk push assets/main.css configs/settings_schema.json

# Bad — pushes everything, slow, unnecessary
ntk push
```

Be especially careful with `configs/settings_data.json`: it is the store's saved Theme Editor state. Do not include it in a push just because you added a schema field. Prefer schema defaults plus template fallbacks:
```django
{% if not settings.hide_media_bar %}
    {# media bar #}
{% endif %}
```

Push `settings_data.json` only when the task explicitly requires updating current saved values, and call that out in the summary.

When the theme lives in git, an optional workflow is in
`references/git-theme-workflow.md` with `scripts/theme-deploy.py`: it exports a
commit, pushes only files changed since the commit recorded for that theme,
refuses protected theme ids, reads back and compares, and appends to a deploy
ledger. The approval gate still applies to each run.

### jQuery Before core_js (Intro Bootstrap / jQuery Themes)

Intro Bootstrap and other jQuery themes must load jQuery before the platform's `{% core_js %}` tag:
```django
<script src="{{ 'jquery.min.js'|asset_url }}"></script>
{% core_js %}
```

Spark does not use jQuery or `{% core_js %}`. It uses `assets/js/spark-platform.js` plus Spark Web Components instead.

### CDN Caching

CloudFront aggressively caches assets and full pages (5 minutes on mapped domains):
- **Always develop, preview, debug, and verify on the `.29next.store` network domain** — it bypasses the 5-minute mapped-domain edge cache layer, not the page cache itself
- Do not use a mapped public storefront domain to decide whether a change landed
- Check the public domain only after network-domain verification, as a final customer-path smoke test
- Do not require undocumented query parameters or response headers as proof of deployment
- Verify the served HTML, expected asset URLs, visible behavior, and screenshots on the network domain
- Asset changes (CSS/JS) may take a moment to propagate on CDN

### DTL Comments: Single-Line Only

Django template comments must be single-line. Multi-line comment blocks render as visible text:
```django
{# This is correct — single line #}

{# This is WRONG —
   it will render as visible text on the page #}
```

### Anti-Slop Design Rules

When building or modifying theme UI, enforce these rules to avoid generic "AI-generated" aesthetics:
- No 3-column icon grids (the default lazy layout)
- No centered-everything layouts
- No generic hero text ("Welcome to our store")
- No uniform rounded corners on everything
- No default blue buttons
- No decorative gradient blobs or abstract shapes
- No emoji in UI elements
- Default `text-sm` (14px) feels too small for marketing storefronts — prefer `text-base` (16px) for body copy
- In Spark, follow the theme's own `DESIGN.md`: sharp, minimal commerce UI; no Bootstrap imports, jQuery patterns, or app-dashboard design tokens

### Text Sizing

For marketing-forward storefronts, `text-sm` (14px) as the body default feels cramped. Use `text-base` (16px) minimum for body copy. Headlines should have clear hierarchy — don't let Tailwind defaults flatten your type scale.

---

## Known Gotchas

Start with shared diagnostics, then apply only the contracts for the identified
theme family. A merchant-session observation is not a starter-theme defect
until the exact behavior is confirmed in that starter and version.

| Scope | Gotcha | Details |
|-------|--------|---------|
| **Shared** | **Settings group ordering** | Group display order = first-seen in `settings_schema.json`, not JSON key order. Renaming a group makes it appear last |
| **Shared** | **Settings schema shape** | `settings_schema.json` is top-level section -> group -> array of setting objects. Do not use ad hoc object maps for new public examples |
| **Shared** | **Theme-family attribution** | Confirm the exact behavior in the current upstream starter and version before calling a merchant-theme issue a Spark or Intro Bootstrap defect |
| **Shared** | **CRLF line endings** | Theme files may use CRLF endings. Byte-exact text edits can then fail confusingly; detect line endings first and preserve or normalize them deliberately |
| **Shared** | **Stale local checkout** | The store is the source of truth, not the checkout. Merchants and teammates change files on the store without pulling locally. Pull into scratch and compare before every edit and push; a push of a stale file silently overwrites their work (see "Sync Before Editing") |
| **Shared** | **manifest.json can't be pushed** | ntk excludes `manifest.json` from push/watch. Version is set at `ntk init` only |
| **Shared** | **Preview URL** | `https://<store-subdomain>.29next.store/?preview_theme=<theme_id>` is the canonical URL for testing unpublished theme changes |
| **Shared** | **Preview session pinning** | Visiting `?preview_theme=<theme_id>` pins that browser session with a cookie. Use the preview indicator's **Exit preview** action or visit `/?deactivate-theme=true`; a plain URL does not exit preview |
| **Shared** | **ntk accepted directories** | Push and watch upload only assets, configs, layouts, locales, partials, templates, and sass (`.scss` only), with the extensions under "Supported File Types". Anything else, including `checkout/`, `manifest.json`, and root files, is dropped without an error; the printed upload count is the only signal |
| **Shared** | **Push never deletes** | `ntk push` uploads named files one by one, stops at the first failure, and never deletes remote files. Only `ntk watch` deletes (when a local file is removed). A file removed locally stays on the theme until deleted another way; read back after every push |
| **Shared** | **Theme media in the theme** | Video, photography, and logos under `assets/` make every pull, push, and sync diff carry hundreds of megabytes. Host them in Storefront > Assets and link the CDN address (see "Theme Media in Storefront > Assets"). A file removed from the theme this way stays on the store until deleted through the Admin API |
| **Shared** | **Asset path mapping** | For files that stay in the theme, a local file like `assets/img/merchant/hero.jpg` is uploaded as `assets/img/merchant/hero.jpg`, but templates reference it without the `assets/` prefix: `{{ 'img/merchant/hero.jpg'|asset_url }}` |
| **Shared** | **No relative `url()` to assets inside stylesheets** | `.css` and `.js` are stored in the store database and served through the application (CloudFront host); every other asset is served from a shared S3 bucket on a different host, and S3 renames re-uploaded files. A relative `url('fonts/x.woff2')` inside `assets/main.css` therefore requests the wrong host and returns an empty HTTP 200, not a 404: the font never decodes and no request fails. Reference fonts, background images, masks, and cursors from a template with `{{ 'fonts/x.woff2'|asset_url }}` (e.g. an inline `<style>` in `layouts/base.html`), never from a relative URL or a hard-coded theme-asset CDN URL. A Storefront > Assets address is not a theme asset: it is absolute and fixed, so it does not have this problem. See the Assets note at `https://developers.nextcommerce.com/docs/storefront/themes#assets` |
| **Shared** | **Figma export overlays** | Figma frames often include labels, badges, card UI, shadows, or text that the theme also renders. Inspect the node tree before export; export the clean underlying image/fill when the overlay is theme UI |
| **Shared** | **Build artifacts must be committed** | The platform doesn't compile CSS/JS server-side and doesn't preserve binaries on push. Compiled CSS must be checked in or the theme is unstyled on install. Gitignore the toolchain and commit the artifact |
| **Shared** | **Stale stored cart IDs** | A cached cart ID (sessionStorage/cookie) goes dead after checkout completion or expiry, but mutations against it return HTTP 200 with a null payload + `errors` — silent failure if you only check truthiness. Discard the ID and recover via `createCart` (returns the session's current cart); never retry the dead ID |
| **Intro Bootstrap** | **jQuery before core_js** | Preserve jQuery before `{% core_js %}` and retain the existing platform cart/side-cart scripts unless intentionally replacing that stack |
| **Spark** | **Resolve purchasable cart identity** | A product picker can return a parent or a standalone product. For a server-rendered default, use `{% firstof settings.gift_product.children.first.pk settings.gift_product.pk as gift_product_pk %}`. Platform-pinned Django 4.2 resolves `firstof` candidates left-to-right and treats a missing `children.first.pk` lookup as false, so the standalone PK is the fallback. If the UI exposes variant choice, submit the selected child's PK rather than always using the first child. |
| **Spark** | **Reward thresholds** | Spark core exposes one default threshold pair. Currency-specific reward rules belong in a theme-developer extension, not hard-coded starter settings |
| **Spark** | **Shadow DOM ≠ slotted styles** | Shadow DOM styles don't apply to slotted light-DOM content. Inject a guarded `<style>` tag into `document.head` when that pattern is required |
| **Spark** | **connectedCallback fires early** | `connectedCallback` can fire before child elements are parsed. Use a lazy `_ensureRefs()` pattern plus `requestAnimationFrame` for initial updates |
| **Spark** | **Concurrent mutation guard** | Cart mutations must use an `_isMutating` flag to prevent races from rapid clicks |
| **Spark** | **sass-compat is required** | Every Tailwind build must run through `sass-compat.py`; the platform SCSS compiler rejects several modern CSS constructs |
| **Spark** | **App hooks are extension surfaces** | Use existing `{% app_hook %}` slots before forking Spark templates for app integrations |

---

## Dashboard-Theme Bridge

Some theme features require **both** theme settings AND dashboard configuration to work correctly. The theme handles the UI, but the actual discount/shipping logic lives in Dashboard > Marketing > Offers.

| Feature | Theme Side | Dashboard Side |
|---------|-----------|----------------|
| Free shipping progress bar | Settings: threshold amount, progress messages, bar UI | Requires: Conditional free shipping Offer matching the threshold |
| Free gift auto-add | Settings: gift product picker, threshold, auto-add JS | Requires: Conditional discount Offer that makes the gift $0 |
| Suggested products | Settings: product pickers, display logic | No Offer needed (products added at full price) |
| Discount codes | Coupon input UI in cart | Requires: Discount code created in Dashboard |

**Without the matching Offer, the theme UI will promise something it can't deliver** — e.g., the progress bar says "Free shipping at $50!" but checkout still charges shipping.

When adding these settings to `settings_schema.json`, include help text pointing merchants to the relevant dashboard setup. A link to documentation is the minimum viable approach.

---

## Theme Media in Storefront > Assets

Host a theme's video, photography, and logos in the store's media library,
**Storefront > Assets**, and link templates to the CDN address of each file.
Do not bundle them under the theme's `assets/`. Load
[`references/storefront-media-library.md`](references/storefront-media-library.md)
before adding, moving, or linking theme media. The procedure:

1. **Inventory** every media reference, including names built with `add:`.
2. **Name** each file for a flat library: the asset path with each `/`
   replaced by `--` (`img/example-store/hero.jpg` becomes
   `img--example-store--hero.jpg`).
3. **Prepare** images at 2,000 px wide or less (the library scales wider
   images down and recompresses many JPGs and PNGs) and video under 100 MiB.
   Stop `ntk watch` first and keep it stopped through cleanup: it would upload
   the staged exports.
4. **Upload** with the Admin API (`POST /api/admin/assets/`, scopes
   `assets:read` and `assets:write`) after the operator approves the file
   list. Library names are not unique: match names exactly against a full
   listing, stop on duplicates, and check each returned name.
5. **Link** templates to the returned CDN address and drop `|asset_url` from
   those values. Generate addresses from one prefix so the host can change in
   one place.
6. **Keep in the theme** CSS, JS, fonts, icons, images selected by Theme
   Editor settings, and heroes that must stay wider than 2,000 px.
7. **Verify** each CDN copy against its original, then check every media
   address on every affected page at desktop, tablet, and mobile widths.
8. **Clean up** old theme copies only on an inactive theme, only after
   verification and a canary delete, and only with operator approval:
   `ntk push` never deletes.

---

## Design to Theme Workflow

For design-led builds (Figma or live-site handoffs), load [`references/design-to-theme.md`](references/design-to-theme.md) and [`references/geometry-and-readback-gates.md`](references/geometry-and-readback-gates.md). **Assert geometry before judging pixels** using `scripts/assert-geometry.mjs`, and run post-push readback with `scripts/readback-assert.py`.

---

## Task Recipes

For concrete implementation recipes (custom page/product templates, navigation menus, translations with three-part keys, client-side GraphQL cart, Spark side cart & `spark:cart:added` event bus), load [`references/task-recipes.md`](references/task-recipes.md).

---

## Deployment Workflow

Before pushing a theme, load [`references/deployment-workflow.md`](references/deployment-workflow.md) and [`references/geometry-and-readback-gates.md`](references/geometry-and-readback-gates.md). Load [`references/active-theme-publish-and-qa.md`](references/active-theme-publish-and-qa.md) only when the target is the active theme (including an ordinary file push to it) or you are activating a theme, and [`references/git-theme-workflow.md`](references/git-theme-workflow.md) only when using the optional git-based deploy script (`scripts/theme-deploy.py`). Always run `make verify-theme` (on Spark) and post-push readback (`scripts/readback-assert.py`) before claiming a push succeeded.

---

## Debugging

### Common ntk Errors

| Error | Cause | Fix |
|-------|-------|-----|
| `401 Unauthorized` | Bad API key or expired | Create or update the OAuth app in Storefront admin under Settings > API Access |
| `404 Not Found` | Wrong theme_id or store URL | Run `ntk list` to verify, check `config.yml` |
| Printed `Uploading N files` is lower than the files named | A named path is outside the accepted patterns (`checkout/`, `manifest.json`, a root file, an unlisted extension). ntk drops it without an error | Move the file under an accepted directory. Checkout designs are set in the dashboard, not pushed |
| `MissingSchema: Invalid URL '/api/admin/themes/'` | `store` is a bare domain | Use the full `https://<store-subdomain>.29next.store` URL |
| `Connection refused` | Store URL wrong or store offline | Verify `store` value in config.yml uses the `.29next.store` domain |

### Template Syntax Errors

Template errors show as 500 pages on the storefront. Common causes:
- Unclosed tags (`{% if %}` without `{% endif %}`)
- Wrong variable paths (`product.title` vs `product.get_title`)
- Missing `{% load %}` tags for custom template tag libraries
- Using `{% url 'name' %}` with wrong URL name — check the URLs reference

To debug: check the store's `.29next.store` domain (it bypasses the mapped-domain edge cache layer, not the page cache itself), look at the browser's network tab for 500 responses, and read the error message in the response body.

### GraphQL Issues

- **403 Forbidden:** Missing or invalid CSRF token. Ensure you're reading the `csrftoken` cookie and sending it as `X-CSRFToken` header.
- **Queries return null:** Check field names against the GraphQL schema. Use the interactive explorer at `https://{store}.29next.store/api/graphql/` (GraphiQL).

### Cache Issues

If changes aren't appearing:
1. Page-cache turnover is per-edge and non-atomic on any domain. After a push, consecutive
   fetches of the same URL can alternate between old and new responses for
   several minutes. Sample repeatedly; never judge cache turnover from one fetch.
2. Make cookie-less requests against the `.29next.store` network domain so a
   preview-session cookie does not select another theme.
3. Confirm the preview URL contains the intended `preview_theme` ID when
   verifying an unpublished theme.
4. Assert on the exact template-specific DOM marker or changed HTML string,
   not general appearance.
5. For asset changes, request the asset URL found in the served HTML and confirm an exact changed CSS or JavaScript token. When the platform serves the built file byte-for-byte, compare the downloaded and local file checksums.
6. Hard-refresh the browser (Cmd+Shift+R).
7. Exercise the affected behavior and compare desktop/mobile screenshots before diagnosing a propagation problem. Repeated fetches and DOM markers supplement these screenshots; they do not replace them.

---

## Supported File Types

ntk recognizes these extensions:

- **Templates:** `.html`
- **Config:** `.json`
- **Styles:** `.css`, `.scss`
- **Scripts:** `.js`
- **Media:** `.woff2`, `.gif`, `.ico`, `.png`, `.jpg`, `.jpeg`, `.svg`, `.eot`, `.ttf`, `.woff`, `.webp`, `.mp4`, `.webm`, `.mp3`, `.pdf`

Theme Kit accepting a media type does not make the theme the place for it:
video, photography, and logos go to Storefront > Assets (see "Theme Media in
Storefront > Assets").

Theme Kit 1.3.0 ignores files outside its accepted path and extension patterns
when `ntk push` builds the upload list. It does not validate those files or
report per-file status, so review the printed upload count and verify the
remote result.
