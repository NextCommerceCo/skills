# next-theme-dev: Design to Theme Workflow

Companion to `SKILL.md`. Load this file when converting a design handoff into Spark or Intro Bootstrap templates and verifying visual/geometry fidelity. Paths below (`references/...`, `scripts/...`) are relative to the skill directory.

## Design to Theme Workflow

Step-by-step process for assembling a working theme from a design file. This is the primary workflow for the marketer persona.

### Step 1: Design Intake

Accept any of: Figma link, screenshot, PDF, or verbal description. Extract:
- **Color palette** — primary, secondary, accent, neutrals, backgrounds
- **Typography** — font families, size scale, weight usage, line heights
- **Spacing system** — section padding, component gaps, content margins
- **Component inventory** — header, footer, hero, product cards, CTAs, nav, cart drawer
- **Static vs dynamic split** — which elements show the same content for all visitors (DTL) vs per-user content (GraphQL)

Identify the theme family before implementation. Spark designs should map to Tailwind tokens, Web Components, homepage section partials, and app hooks. Intro Bootstrap designs should map to Bootstrap/SCSS and the existing jQuery/platform side cart where present. If a `DESIGN.md` exists in the project, it is the **source of truth** for all visual decisions. Read it before making UI choices. In `implementation-handoff` mode, the handoff package is the design source of record and `DESIGN.md` governs house style where the package is silent; surface direct conflicts to the operator per the Implementation-Handoff Entry Contract.

### Step 1.25: Effective Typography Preflight

Before styling any custom template, resolve the store's effective font stack in
this order: current theme settings first, including font or typography controls
supported by the identified family, then the derived rules in the base layout
and compiled styles. A store-derived base may hardcode families that its
upstream starter does not, so inspect the installed code and state rather than
assuming upstream defaults. Custom templates inherit this effective stack
unless they explicitly declare otherwise. Prefer settings-driven tokens, and
do not redeclare fonts per node to paper over drift. For the Intro Bootstrap
adapter, follow `references/intro-preservation-contract.md` section
`Typography Inheritance` rather than duplicating that family contract here.

### Step 1.5: Figma Fidelity Loop

When a Figma source is provided, treat the Figma file as a visual spec, not merely an asset bucket. Run this loop proactively so visual deltas are found, fixed, or documented before handoff.

1. **Map the design.** Identify the Figma file key, desktop/tablet/mobile frames, page/frame names, and section order. Record which storefront route/template each frame maps to. In `implementation-handoff` mode, this mapping already exists: take the file key, frames, section order, and route mapping from `figma-handoff.json`, `routes.json`, and `sections.json` instead of re-deriving them from the Figma file.
2. **Classify every section before building.** Decide what should be semantic HTML/CSS, what should use live platform data, what should be an exported image/vector asset, and what is intentionally a static composed frame. Text, buttons, controls, product selectors, prices, tables, FAQs, and nav/footer links should normally be rendered by the theme, not baked into a screenshot. In `implementation-handoff` mode with a Spark target, `roster_status` in `sections.json` decides `shipped` / `unshipped` / `chrome` routing per the Implementation-Handoff Entry Contract. In `implementation-handoff` mode, surfaces covered by unresolved `platform-divergence-ledger.json` entries, using the resolved and unresolved definitions in the Implementation-Handoff Entry Contract, must be surfaced to the operator before building them.
3. **Extract the smallest real assets.** Inspect children, fills, masks, vectors, and hidden variants. Export the underlying image fill/vector node or intended composed asset. Full-frame exports are diagnostic unless the design intentionally calls for a static bitmap composition.
4. **Assemble semantically.** Build sections with real DTL/HTML, CSS, accessible controls, and platform contracts. Use extracted assets only for visual media, logos, product art, iconography, or intentional composites.
4a. **Assert geometry before judging pixels.** In `implementation-handoff` mode, run `scripts/assert-geometry.mjs` against the package's `geometry.json` for the route and viewport, and run the copy lint against `copy.json`. Fix what they name before anything else. Mean per-section pixel mismatch is telemetry, never the acceptance instrument: a text block indented 40px too far moves well under 1% of a section's pixels and reads as plainly wrong, so a percentage plateaus at a "close enough" that is not. Every fix-round item cites the crop file **and** the manifest numbers for that element; the crop and the manifest win over anyone's recollection of the frame. Read `references/geometry-and-readback-gates.md` before the first run.
5. **Push and compare.** After upload, capture the preview URL and the matching Figma frame/section at the same viewport. In `implementation-handoff` mode, compare against the reference screenshots recorded in `viewport-coverage.json` for the matching route's `coverage` entry. A viewport has no design reference when it is globally unavailable or the route's entry lacks a `figma_ref` or marks the viewport missing (for example `documented-missing`): do not re-read the Figma file to invent one; implement responsive behavior at that viewport with theme judgment and record it in the handback as a package-documented gap. Compare section-by-section for image crop, asset choice, typography, spacing, alignment, colors, text wrapping, CTA size, touch targets, footer/header, and responsive behavior.
6. **Create a remediation queue.** For each mismatch, mark it `fix-now`, `intentional-platform-divergence`, or `blocked-input-needed`. In `implementation-handoff` mode, mismatches already recorded as resolved in `platform-divergence-ledger.json` are `intentional-platform-divergence` items and must not be re-opened. Platform divergences include the identified family's PDP/gallery behavior, live variant pickers, backend product imagery, app hooks, cart/auth state, and other dynamic commerce surfaces.
7. **Repeat.** Patch the `fix-now` items, push changed files only, and re-run visual/DOM checks. Continue until the page is close to Figma or every remaining difference is explicitly documented for the user.

Narrated screen recordings are an optional, high-bandwidth review input.
Transcribe the narration, turn each concrete complaint into a remediation-queue
entry with route, section, viewport, severity, and mismatch status, then verify
each fix individually. These entries join the same remediation queue as step 6
and use its exact status set: `fix-now`, `intentional-platform-divergence`, or
`blocked-input-needed`. A recording never substitutes for the visual-QA loop
or its matching screenshots.

If the task covers several pages, walk one page or section group at a time. It is acceptable to use subagents for independent section audits, but give them raw Figma/build screenshots or URLs and ask for deltas, not implementation conclusions.

**Hard stop:** Do not ship a page made mostly of full-section screenshots as a shortcut unless the user explicitly asks for a static visual prototype. A photocopy can be useful for diagnosis, but production storefronts should preserve text, links, controls, SEO, accessibility, live product data, and responsive behavior.

### Step 2: Asset Preparation

This is the **#1 time bottleneck** — design assets are merchant-specific and can't be templated.

- **Fonts:** Preserve the identified family's typography contract. Add local
  `.woff2` assets and `@font-face` only when the design and current theme call
  for them. In Intro Bootstrap, inspect `font_script`, `font_body`, and
  `font_header` settings plus the derived base before changing typography.
- **Font file references:** Declare `@font-face` in a template with
  `src: url("{{ 'fonts/x.woff2'|asset_url }}")`, never inside
  `assets/main.css`. See Known Gotchas: *No relative `url()` to assets inside
  stylesheets*.
- **Images:** Hero images, product photography, lifestyle shots, product cutouts, and press logos must come from the merchant or the design source. Use placeholders only while blocked, and replace them before QA
- **Hosting:** Video, photography, and logos are hosted in Storefront > Assets and linked by CDN address, not pushed under the theme's `assets/`. Export and validate them as below, then upload and link them with [`storefront-media-library.md`](storefront-media-library.md). Only CSS, JS, fonts, icons, settings-selected images, and heroes that must stay wider than 2,000 px are pushed as theme assets
- **Icons:** Prefer inline SVG (smallest payload, style-able) or an icon font. Avoid individual image files for icons
- **Optimization:** All assets serve via CDN. Keep routine images under 200KB when quality allows. `ntk` supports WebP, but the current accepted extension list does not include AVIF.
- **Optimization timing:** Optimize after confirming the correct source asset is selected, but before assembling the design into the theme.
- **Manifest:** For merchant-specific exports, keep an export checklist or manifest mapping Figma node IDs to local filenames. Prefer `docs/<merchant>-asset-manifest.json` so source metadata does not become a CDN-served storefront asset. Use `assets/img/<merchant>/manifest.json` only when the manifest is intentionally public and contains no internal design provenance.

### Figma Asset Export Runbook

Use this runbook before exporting design assets into the identified theme. The
main rule: **do not export a visible Figma frame until you know whether it is
the real asset or a composed UI artifact.**

**Identify the file key and node IDs**

- Figma design URLs have this shape: `https://www.figma.com/design/<file_key>/<file_name>?node-id=<node_id>`.
- The `file_key` is the path segment after `/design/` or `/file/`.
- The URL `node-id` usually appears with hyphens, such as `123-456`; Figma APIs and tools may return the same node as `123:456`. Preserve the exact ID returned by the tool you are using in any manifest.
- If exporting several assets from one file, record the file URL, file key, page/frame name, node ID, local filename, intended usage, and export scale.

**Inspect the node hierarchy before export**

Before exporting, inspect the layer tree and answer:

- Is the selected node a frame/card/section, a vector/logo layer, a masked image fill, or a nested bitmap?
- Are badges, prices, review stars, CTA text, shadows, gradients, or decorative labels children of the node?
- Is the asset clipped by a mask or frame that hides important subject matter on mobile?
- Does the node contain a clean image fill that should be exported instead of the containing frame?
- Are there hidden variants or responsive frames with cleaner desktop/mobile crops?

When using Figma MCP/API tools, fetch only the relevant node context, inspect children/visibility/fills, then export the smallest node that represents the intended asset.

**Export frames versus underlying fills**

- Export a frame when the whole composition is meant to be one static bitmap, such as a hero collage, UGC strip, lifestyle mosaic, or editorial block with intentionally baked layout.
- Export an underlying fill/image node when Spark will render the surrounding card, product title, price, CTA, sale badge, label, shadow, border, or responsive crop.
- Export a vector/SVG node when it is a clean logo or icon and does not contain raster screenshots, unwanted masks, or text that should remain rendered by the theme rather than baked into the asset.
- If the only available node is a composed product card, duplicate it in Figma or ask the designer/merchant for the source image, then hide the UI children before export.

**Badge doubling warning**

Always audit promotional labels in three places:

- Product/source image pixels: discount badges, "best value" stickers, price callouts, review badges, or guarantee marks baked into the image.
- Spark-rendered UI: product cards, PDP price blocks, on-sale sections, cart upsells, or custom homepage cards that add live sale labels.
- Dashboard/product pricing: compare-at/retail price states that cause Spark to render sale pricing or badges.

Only one layer should communicate the same discount. If product art already includes a "Save 50%" badge, disable/remove the Spark badge for that placement or export clean product art. If Spark needs live sale state, product art must be clean.

**Media and press logos**

- Export each logo as an individual transparent PNG or clean SVG, not as text typed into the theme.
- Preserve brand proportions. Set CSS max dimensions on the strip, but do not crop logos into identical boxes unless the design intentionally normalizes them.
- Use meaningful `alt` text for press/brand logos, such as `Women's Health`, `FOX`, or `The Verge`. If a repeated decorative logo is already announced in adjacent text, use empty `alt=""`.
- Prefer monochrome/grayscale treatment in CSS when possible; do not permanently recolor brand logos unless the design source and brand usage allow it.
- Verify the strip uses `<img>` elements backed by exported assets. Text fallbacks are acceptable only while blocked and should not survive final QA when the design uses real logos.

**Deterministic asset names**

Use lowercase, kebab-case names under a merchant folder. These are staging
paths: the Storefront > Assets library name is the same path without
`assets/`, with each `/` replaced by `--` (`img--<merchant>--hero.jpg`).

```text
assets/img/<merchant>/hero.jpg
assets/img/<merchant>/product-knee.png
assets/img/<merchant>/logos/press-logo.png
assets/img/<merchant>/pdp/how-pull-on.png
```

Name by storefront role, not the raw Figma layer name. Avoid spaces, version suffixes like `final-final`, and opaque export names like `Frame 184.png`. Record source node IDs in a manifest instead of encoding them into filenames.

**Format selection**

- **PNG:** Transparent logos, product cutouts, UI composites with alpha, or images that must preserve crisp edges.
- **JPG/JPEG:** Opaque photography and lifestyle imagery where smaller files matter more than transparency.
- **SVG:** Clean vector logos/icons with no unwanted embedded raster, no design-only text, and acceptable brand usage. Omit `requires_alpha` for SVG entries; the validator treats SVG transparency as not mechanically provable.
- **WebP:** Opaque or transparent optimized images when the theme/storefront target supports it; `ntk` accepts `.webp`.
- **AVIF:** Do not rely on it for theme pushes unless the local `ntk` accepted extension list has been updated; current known `ntk` patterns do not include `.avif`.

**Verify dimensions, transparency, and paths**

- Check actual dimensions after export and put matching `width`/`height` attributes in templates to reduce layout shift.
- Confirm transparent logos/product cutouts have an alpha channel. A white-background logo exported as PNG is still wrong if the design expects transparency.
- Confirm file size and visual quality after compression. Do not crush medical/product detail just to hit an arbitrary byte target.
- Exports are staged under `assets/` so the validator below can read them, and `asset_url` paths are relative to the asset root: `assets/img/merchant-slug/hero.jpg` has the asset path `img/merchant-slug/hero.jpg`. A file hosted in Storefront > Assets takes that path with each `/` replaced by `--` as its library name, and the template links its CDN address instead of `{{ 'img/merchant-slug/hero.jpg'|asset_url }}`.
- For a file that stays in the theme, `ntk` pushes nested asset paths as their relative template names. Push exact changed files: `ntk push assets/img/merchant-slug/hero-wide.jpg partials/home.html`. Do not push staged exports that are hosted in the library.
- Root-level `manifest.json` is not part of the `ntk` accepted patterns. JSON under `assets/**/*.json`, `configs/**/*.json`, and `locales/**/*.json` is accepted. Do not store Figma file keys, node IDs, review notes, or clean-export attestations under `assets/` unless you are comfortable publishing that metadata through the storefront CDN.

**Manifest pattern**

Use a small JSON manifest when a design export has more than a few files or when product art/logos are easy to confuse:

```json
{
  "figma_file_key": "<figma_file_key>",
  "merchant": "merchant-slug",
  "assets": [
    {
      "path": "assets/img/merchant-slug/logos/example-magazine.png",
      "asset_url_path": "img/merchant-slug/logos/example-magazine.png",
      "figma_node_id": "<node_id>",
      "role": "press-logo",
      "alt": "Example Magazine",
      "expected_width": 148,
      "expected_height": 28,
      "requires_alpha": true,
      "max_bytes": 50000
    },
    {
      "path": "assets/img/merchant-slug/product-cutout.png",
      "asset_url_path": "img/merchant-slug/product-cutout.png",
      "figma_node_id": "<node_id>",
      "role": "clean-product-art",
      "alt": "Compression sleeve product cutout",
      "expected_width": 374,
      "expected_height": 312,
      "requires_alpha": true,
      "forbid_badges": true,
      "clean_export_verified": true
    }
  ]
}
```

The helper script at `scripts/validate-theme-assets.py` validates manifest paths, dimensions, alpha requirements, max file size, naming, expected `asset_url` paths, and explicit clean-export confirmations:

Pillow is required when the manifest contains PNG, JPEG, GIF, ICO, or WebP
assets. SVG-only manifests can be validated without Pillow.

```bash
cd /path/to/skills/next-theme-dev
python3 -m pip install Pillow
python3 scripts/validate-theme-assets.py \
  --theme /path/to/theme \
  --manifest docs/<merchant>-asset-manifest.json \
  --strict
```

The script cannot OCR an image or prove a badge is absent. It makes that limitation explicit by requiring `clean_export_verified: true` when `forbid_badges` or `forbid_baked_text` is set.

**Visual QA checks**

- Open the preview URL and scroll every lazy-loaded asset section into view. Watch the Network panel or DOM for broken images.
- Compare product cards, homepage product tiles, PDP galleries, and cart upsells for duplicated discount labels.
- Confirm media/press logos render as images, not fallback text, and that alt text is sensible.
- Check mobile crops at 375px and 390px widths. Product, joint/body, or logo subject matter should not be clipped out of the important region.
- Hard-refresh after asset pushes if the browser still holds an older asset.

### Step 3: Settings Schema Design

In `implementation-handoff` mode, design-token inputs come from `tokens.json`
per `Design Tokens From tokens.json` in the entry contract.

Map design tokens to merchant-configurable settings in `configs/settings_schema.json`:

Before hardcoding any copy into a template, run a settings-suitability pass.
Merchant-iterable copy such as trust lines, shipping promises, legal blocks,
and promotional text belongs in `settings_schema.json` and a wired template
region from the start. One settings edit should replace a template edit, push,
and cache-wait round trip for each copy iteration.

1. **Colors** → `color` type fields (primary, secondary, accent, background)
2. **Fonts** → `text` type fields for font family names
3. **Feature toggles** → `checkbox` type fields (show/hide sections)
4. **Content** → `text` fields for headlines, CTAs, placeholder copy
5. **Navigation** → `menu` type fields linked to dashboard menus
6. **Products** → `product` type fields for featured/upsell products

Follow the Settings IA principles: organize by merchant mental model, 5+ settings get their own section, use merchant-friendly labels.

### Step 4: Template Assembly

Build order:
1. **`layouts/base.html`** — Preserve the identified family's stylesheet and script order while wiring settings, global head/scripts, and header/footer includes. Independently injected global components must be wrapped in their own named blocks when the family exposes that override surface so page templates can override or suppress them without CSS hacks.
2. **Partials** — One per design component (`partials/header.html`, `partials/footer.html`, `partials/product_card.html`, etc.)
3. **Page templates** — `templates/index.html`, `templates/catalogue/product.html`, etc. using `{% extends %}` and `{% block %}`
4. **Cart/user features** — Keep per-user state client-side. In Spark, use the existing GraphQL/Web Component contract; in Intro Bootstrap, preserve the existing form POST, jQuery, GraphQL side-cart, and `{% core_js %}` integration described in `### Side Cart Customization` (in `references/task-recipes.md`) and `references/intro-preservation-contract.md`.

### Step 5: Styling

- Spark/Tailwind themes: configure tokens in `css/input.css`, compile to committed `assets/main.css`, and run `scripts/sass-compat.py`
- Intro Bootstrap/SCSS themes: use the existing `sass/` entrypoint and Bootstrap variable/utility patterns
- Wire CSS custom properties from theme settings in `layouts/base.html`:
  ```django
  <style>:root { --primary: {{ settings.primary_color|default:"#1E293B" }}; }</style>
  ```
- For Tailwind output, **run sass-compat.py before every push** (required — platform rejects modern CSS)
- No `url()` to a theme asset inside `assets/main.css` or any compiled stylesheet. See Known Gotchas: *No relative `url()` to assets inside stylesheets*
- Test responsive breakpoints: mobile (375px), tablet (768px), desktop (1280px+)
- Put decorative hover-only behavior behind `@media (hover: hover)`. Touch
  devices need an explicit tap/button interaction; do not rely on sticky
  emulated `:hover` state.

#### CSS Override Triage

When a visual property survives an apparently correct CSS change, inspect the
rendered element before adding another override:

1. Check the winning declaration and computed styles on the element and its
   ancestors, including inherited `color`, ancestor opacity, filters, and
   visibility.
2. Inspect `::before`, `::after`, and `::marker`; generated content can be the
   visible layer even when the element's own color is correct.
3. Check whether broad list or typography selectors are leaking into a custom
   component. Scope fixes to the component and prefer a direct child selector
   when only one list level should change.
4. Express de-emphasis with a muted color token when opacity would also fade
   child content or generated decoration.
5. Re-check the affected route on the `.29next.store` network domain, then
   compare the exact behavior with the relevant starter and version before
   treating it as a starter-theme or platform defect.

### Step 6: Client-Side Features

For per-user content (cart, auth, wishlists):
- Use the identified family's existing client-side API and transport contract.
- In Spark, preserve its `/api/graphql/` requests with CSRF, Web Components,
  document event bus, and `sessionStorage` plus cookie cart identity.
- In Intro Bootstrap, preserve its jQuery runtime, existing GraphQL side-cart
  fetch transport and injected endpoint, `storefront_cart_id` cookie, and
  platform `{% core_js %}` wiring; do not retrofit Spark components or add
  Spark transport assumptions.
- In a custom theme, inspect and preserve the local client/runtime contract.

### Step 7: Verify & Deploy

1. Preview unpublished changes: `https://<store-subdomain>.29next.store/?preview_theme=<theme_id>`
2. Always verify on the `.29next.store` network domain before checking a mapped public domain
3. Push only changed files: `ntk push templates/index.html partials/header.html`
3a. Run the readback gate immediately after every push:

   ```bash
   python3 <skill-dir>/scripts/readback-assert.py \
     --expect ./qa-output/readback-expectations.json --repo-root .
   ```

   It checks route status, that the served `assets/main.css` is byte-identical
   to the committed file, that the mapped sections rendered, and that the page
   is a plausible height rather than a collapsed shell. Those failures are
   otherwise found by a scoring round or a bisect of diagnostic pushes. See
   `references/geometry-and-readback-gates.md`.
4. Check dashboard-side requirements: free shipping/gift features need matching Offers (see Dashboard-Theme Bridge)
5. Verify cart operations work end-to-end (add, remove, quantity change, checkout)
6. When asserting on served markup, remember that `grep -c` counts lines, not
   occurrences; minified single-line HTML therefore caps the result at one.
   Count each match instead:

   ```bash
   grep -o 'data-template="product.<template-key>"' served.html | wc -l
   ```

Before handoff, use screenshot capability already available in the work
environment and save real PNGs under `./qa-output`. Capture desktop at
1440px and mobile at 390px. Do not install or bundle a new browser automation
dependency solely for this gate. If direct capture is unavailable, give the
operator the exact preview URLs and viewports for manual capture; if that also
cannot happen, record an explicit accepted gap with owner and scope. Wait for
fonts and lazy media to load, inspect both images, and record any route or
viewport that could not be captured.
DOM metrics can supplement screenshots but never replace them. For an
active-theme change, use the complete evidence ladder in
`references/active-theme-publish-and-qa.md`.

---
