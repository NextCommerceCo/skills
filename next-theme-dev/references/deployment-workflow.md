# next-theme-dev: Deployment Workflow

Companion to `SKILL.md`. Load this file before pushing, verifying, or publishing a theme to a store. Paths below (`references/...`, `scripts/...`) are relative to the skill directory.

## Deployment Workflow

### Standard (SCSS themes)

```bash
ntk watch    # Watches for changes and auto-pushes
```

ntk watch handles Sass compilation automatically — `.scss` files in `sass/` are compiled to `assets/` before pushing.

### Tailwind Themes

Spark uses the Tailwind v4 standalone CLI with no Node dependency. In Spark, prefer the project commands:

```bash
make install-tailwind   # One-time local binary install
make dev                # Run the Tailwind watcher and ntk watch in parallel
ntk watch               # Watch and push files only; does not compile Tailwind
make css                # One-shot Tailwind compile + sass-compat
ntk push assets/main.css # Push the compiled CSS artifact
make release            # Compile, run sass-compat, and stage assets/main.css
```

`ntk watch` does not compile Tailwind or run `sass-compat.py`. Spark's
`make dev` target runs the Tailwind watcher and `ntk watch` together, and
`make push` runs `ntk push assets/main.css`. Both are live mutations: the
"Live Theme Mutation Approval Gate" applies to them as to the bare commands.

For custom Tailwind themes, use one of these setups:

**Standalone CLI (preferred when starting fresh).** Download the platform-specific binary from `tailwindlabs/tailwindcss` releases, gitignore it, and orchestrate via `Makefile`:

```makefile
TAILWIND = ./tailwindcss
COMPAT = python3 scripts/sass-compat.py

dev:
	@$(TAILWIND) -i css/input.css -o assets/main.css --watch &
	@ntk watch

css:
	$(TAILWIND) -i css/input.css -o assets/main.css --minify
	$(COMPAT) assets/main.css

release: css
	@git add assets/main.css
```

Add an `install-tailwind` Make target that detects the dev's OS/arch and curls the right release binary. The binary stays gitignored (76MB, platform-specific) but `assets/main.css` is **committed** (see "Compiled CSS Must Be Committed" critical warning).

**npm-based (only when the theme already has a Node toolchain).** Orchestrate via `package.json`:

```json
{
  "scripts": {
    "dev": "npm run tailwind:watch & ntk watch",
    "build": "npm run tailwind:build && npm run compat",
    "tailwind:watch": "npx @tailwindcss/cli -i css/input.css -o assets/main.css --watch",
    "tailwind:build": "npx @tailwindcss/cli -i css/input.css -o assets/main.css --minify",
    "compat": "python3 scripts/sass-compat.py assets/main.css"
  }
}
```

```bash
npm run dev    # Runs Tailwind watcher + ntk watch concurrently
```

ntk watch detects the Tailwind CSS output (`assets/main.css`) changes and pushes automatically. If you see partial CSS on the store (rare race condition), manually push after Tailwind finishes:
```bash
ntk push assets/main.css
```

**Either option:** `assets/main.css` must be committed to the repo so the theme is installable without a local toolchain. Recompile and recommit it on every CSS source change using the theme's release/build target.

### CSS Compatibility Pipeline (Required for Tailwind themes)

The platform's SCSS compiler rejects modern CSS features. **Every Tailwind build must run through `sass-compat.py`** — this is not optional. The script strips/converts: `@property` rules, `oklch()` → hex, `color-mix()`, `@layer`, logical properties (`margin-inline`), `:is()`/`:where()` pseudo-classes, and media range syntax (`width >= 768px`).

Run the theme's CSS build any time you edit `css/input.css` or templates/partials that introduce Tailwind classes:

```bash
make css          # compile Tailwind and run sass-compat
make css-check    # make css, then fail if generated CSS still has unsafe constructs
make verify-theme # preferred pre-upload/release check when present
```

`assets/main.css` is the uploaded artifact. The platform does not compile Tailwind or preserve local binaries on `ntk push`, so a theme can look correct locally and still ship broken styling if the generated CSS is stale, missing, or contains unsupported compiler syntax. Treat `assets/main.css` drift as a bug: rebuild and commit/push it with the source change.

Known risky generated CSS:

- `@supports`, `@property`, `@layer`
- `oklch()` and newer color functions
- `color-mix()` unless the local compat helper has an explicit safe conversion
- `:is()` / `:where()`
- logical properties such as `margin-inline`, `padding-block`, and `inset-inline-start`
- media range syntax such as `(width >= 768px)`
- scientific-notation lengths such as `3.40282e38px`
- `min()`, `max()`, and `clamp()` when debugging compiler-specific failures; do not ban these blindly unless the target platform path proves they fail

Add the compat step to the build pipeline:

```json
{
  "scripts": {
    "dev": "npm run tailwind:watch & ntk watch",
    "build": "npm run tailwind:build && npm run compat",
    "tailwind:watch": "npx @tailwindcss/cli -i css/input.css -o assets/main.css --watch",
    "tailwind:build": "npx @tailwindcss/cli -i css/input.css -o assets/main.css --minify",
    "compat": "python3 scripts/sass-compat.py"
  }
}
```

The compat script should be boring and predictable: transform only known patterns, fail loudly when unsupported CSS remains, and never silently "fix" unfamiliar syntax by guessing. If the theme has no checker yet, add one around `scripts/sass-compat.py --check assets/main.css` or a dedicated `make css-check` target.

Before upload, scan the generated artifact:

```bash
python3 scripts/sass-compat.py --check assets/main.css
ntk push assets/main.css
```

Troubleshooting CSS failures:

- **Local Tailwind/build failure:** `make css` fails before upload. Fix `css/input.css`, the local Tailwind binary, or the command setup.
- **Platform Sass/compiler failure:** local build passes but upload/storefront CSS parsing fails. Run `make css-check`; the failure should point to an unsupported construct and file. Minimize the generated CSS if needed, then extend `sass-compat.py` only for a safe, known transform.
- **CDN/cache issue:** pushed CSS is correct but the storefront looks stale. Test on the `.29next.store` network domain and hard-refresh before checking a mapped public domain.
- **Missing uploaded compiled CSS:** templates changed but styling did not. Rebuild `assets/main.css` and push that file explicitly.

Avoid dynamic Tailwind classes in DTL templates. Tailwind only emits classes it can see at build time, so `bg-{{ settings.primary_color }}` and string-built utilities disappear from `assets/main.css`. Use CSS custom properties (`bg-[var(--primary-color)]`) or static conditionals that include complete class names.

---
