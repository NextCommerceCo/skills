# Theme Development

Gives your AI assistant deep, working knowledge of Next Commerce storefront
themes — the Spark theme, Intro Bootstrap, and custom themes — so it can
build, change, and debug your storefront the way an experienced platform
developer would.

It knows:

- How the platform's page templates work and fit together.
- How theme settings are structured so merchants get a clean Theme Editor.
- The theme toolkit (ntk) workflow for syncing theme files with your store.
- How to publish a small, reviewed change to an active theme with a file
  manifest, rollback source, and storefront verification.
- What must be rendered on the server versus loaded live in the browser
  (cart contents, login state) because of the platform's page caching.
- The Spark theme's styling pipeline and its non-obvious build steps.
- How to debug stubborn CSS by checking computed styles, ancestor opacity,
  generated content, and selector scope before adding another override.
- How to separate shared diagnostics from Spark-, Intro Bootstrap-, and
  store-specific behavior before attributing a defect to a starter theme.
- How to collect desktop and mobile visual evidence without requiring a new
  browser automation dependency.
- Ready-made recipes: brand colors and fonts, custom pages, product page
  redesigns, side cart changes, navigation, translations.
- Where a theme's videos, photos, and logos belong: in your store's media
  library (**Storefront > Assets**), linked from the theme, so the theme
  itself stays small and quick to sync.
- The hard-won gotchas that silently break themes, plus the platform and
  Spark behaviors a theme must be built around, each with a check.

**Starting from a Figma design?** Run
[Theme Figma Handoff](../next-theme-figma/) first. It turns the design into a
precise implementation package; this skill then does the building. Using the
two together avoids the assistant guessing at what the design intends.

**Starting from a live website?** Run
[Theme Live-Site Handoff](../next-theme-design/) first. It records the page at
desktop, tablet, and phone widths and writes a package in a format this skill
owns and checks. The check reports two things: whether the package is
complete, and which sections are ready to build. Sections that still wait on a
decision, such as a price, a shipping promise, or a claim that needs proof,
are listed so you can settle them before they are built.

**Moving a NEXT store from an Intro Bootstrap or custom theme to Spark?**
That is an owner-approved project with its own sibling skill,
[Theme Migrate](../next-theme-migrate/).

## What You Need

- **Python 3.10 or newer** and **NEXT Theme Kit 1.3.0**. Your assistant checks
  the actual `ntk` executable in use, which avoids confusing a pipx or uv
  installation with a separate system Python package.
- **A Next Commerce store** with an API key that has theme permissions,
  created as an OAuth app under **Storefront admin > Settings > API Access**.
  To put the theme's videos, photos, and logos in your store's media library,
  the same key also needs the assets permissions (read and write).
- **The theme's folder on your computer**, with its connection settings file
  pointing at your store and theme. Your assistant sets this up if it's
  missing, and can look up the theme ID for you.
- For the Spark theme, one extra styling tool is needed — the theme's own
  setup command installs it, and your assistant handles that.
- For visual changes, use a browser or screenshot tool you already have, or
  capture the exact URLs and viewports manually when the assistant asks. The
  skill does not install Playwright or create a screenshot service unless you
  explicitly request one.

See the public
[Theme Kit guide](https://developers.nextcommerce.com/docs/storefront/themes/theme-kit)
for installation, OAuth app setup, and the current command reference.

## Install

> [!IMPORTANT]
> Theme Figma Handoff, Theme Live-Site Handoff, and Theme Development work as
> a set: the two handoff skills prepare a design package, and Theme
> Development checks it and builds the theme. Install all three. The installer
> adds one named skill at a time, so run it once for each:
>
> - `./skills.sh install <target> next-theme-figma`
> - `./skills.sh install <target> next-theme-design`
> - `./skills.sh install <target> next-theme-dev`
>
> Replace `<target>` with `claude`, `codex`, `agents`, or `all`. The
> [repo README](../README.md) covers other ways to install. If one of the three
> is missing, the assistant stops and tells you which one to install.

## How to Use

Work inside the theme's folder and just describe what you want:

> Add a free-shipping progress bar to the side cart on my Spark theme.

> The product page price stopped updating when I select a variant — debug it.

> Update this active theme, but show me the exact files, rollback source, and
> verification plan before pushing anything.

The skill first identifies which theme family you're on and keeps every change
consistent with how that theme is built.

For Spark, the handoff now says which sections Spark already has and which
ones need to be built new. The handback lists every new Spark section that was
built.

The handoff also carries design tokens as a manifest, so the skill can route
each value to a Theme setting, shared CSS custom property, or section-specific
style without guessing from the design again. Any tokens it cannot map are
listed clearly in the handback.

## Safety

- `ntk push` and `ntk watch` change the selected remote theme, whether it is an
  unpublished preview or the active storefront theme. The skill shows you the
  store, environment, theme ID, status, and exact file scope before asking for
  approval.
- Active-theme changes use an additional publish checklist. It requires a
  rollback source, compares the printed upload count with the approved file
  manifest, and verifies the served storefront result plus affected and
  representative unaffected routes.
- Your saved Theme Editor settings are treated as merchant-owned state — they
  are only touched when the task genuinely requires it.
- Verification happens first on the store's `.29next.store` network domain;
  the mapped public domain is only a final customer-path smoke test.
- Visual changes require real desktop and mobile screenshots. Existing local
  tools or manual captures are valid; DOM measurements do not replace images,
  and any missing coverage must be recorded explicitly.
