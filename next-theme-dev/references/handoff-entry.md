# next-theme-dev: Implementation-Handoff Entry Contract

Companion to `SKILL.md`. Load this file before building from a `next-theme-figma` or `next-theme-design` handoff package. Paths below (`references/...`, `scripts/...`) are relative to the skill directory.

## Implementation-Handoff Entry Contract

Two package kinds enter this contract. Dispatch on the entry file in the
package directory: `figma-handoff.json` runs the Figma gate below, unchanged;
`design-handoff.json` runs the **Live-Site Package Entry** subsection at the
end of this contract. A directory with both entry files, or neither, is not a
package: stop and ask the operator. Neither path falls back to the other, and
neither falls back to re-reading the design source.

Apply this contract when the work mode is `implementation-handoff`: a
`next-theme-figma` handoff package exists or was promised because the task
references one or the upstream skill was run.

If the package directory was not provided, ask the operator for it. Do not
guess. Run the upstream strict validation gate before implementation:

```bash
node <next-theme-figma skill dir>/scripts/theme-figma.js validate-package /path/to/handoff
```

The validator script lives in the installed `next-theme-figma` skill directory,
which is a sibling of this skill in a `NextCommerceCo/skills` checkout or skills
install target. If that directory is unavailable, re-run `next-theme-figma` to
regenerate and validate the package. After `validate-package` passes, read
`figma-handoff.json` and confirm its `mode` is exactly
`implementation-handoff`.

**HARD STOP:** In `implementation-handoff` mode, if the package is missing or
`validate-package` fails, or `figma-handoff.json` has any other mode, STOP and
request the package or its regeneration in `implementation-handoff` mode from
the operator or `next-theme-figma`. Never silently fall back to re-reading the
Figma file or re-inferring the design. Do not re-infer the design from the
Figma source as a fallback.

### Prescribed Reading Order

Read the package in this order (the Step 1–Step 4 build stages referenced below
live in `references/design-to-theme.md`). The documented package has all eleven files;
the strict validator requires the first ten, but does not require `notes.md`.
`geometry.json` and `copy.json` are required in this mode specifically: they
are the deterministic acceptance instruments for fidelity and copy, and a
package without them cannot be gated, only eyeballed.

| Order | Package file | Implementation pass |
|------:|--------------|---------------------|
| 1 | `figma-handoff.json` | Task context: target store, repo, Figma source, theme family, and runtime contract. Read first. |
| 2 | `routes.json` | Templates plan for Step 4: Template Assembly: which templates/pages exist and their section order. |
| 3 | `sections.json` | Partials/section work: classification decides semantic rebuild vs. asset vs. live commerce component; for Spark, `spark_section` and `roster_status` route the implementation. Use for Step 4 partials and the Step 1 component inventory. |
| 4 | `assets.json` | Existing asset validation path: `scripts/validate-theme-assets.py --strict` in Step 2: Asset Preparation. Video, photography, and logos are then hosted in Storefront > Assets per `references/storefront-media-library.md`, not pushed with the theme. |
| 5 | `platform-divergence-ledger.json` | Intentional platform deviations: only entries with decision `platform-wins` or `figma-wins-with-guardrails` and status `approved`, `implemented`, or `accepted-gap` are pre-approved `intentional-platform-divergence` items. Do not re-litigate those resolved entries. Entries with decision `needs-approval` or `blocked`, or status `open` or `blocked`, are unresolved; surface them to the operator before implementing the affected surfaces. |
| 6 | `viewport-coverage.json` | Responsive QA: the desktop/tablet/mobile reference set the Figma Fidelity Loop compares against. Availability is per route: check the route's `coverage` entry (`figma_ref`/`status`), not just the global `viewports` flags. |
| 7 | `geometry.json` | The per-element boxes the build must reproduce, extracted from Figma metadata. Drives `scripts/assert-geometry.mjs`, which gates every fix round before pixel scoring. |
| 8 | `copy.json` | The verbatim text inventory and its allowed deviations. Drives the copy lint in the builder and repair gates. |
| 9 | `tokens.json` | The Figma variables inventory and its explicit implementation targets. Drives settings, custom properties, one-off CSS, and the unmapped-token handback. |
| 10 | `validation-checklist.md` | Completion review before handback. |
| 11 | `notes.md` | Operator notes and unresolved questions. Read before building when present. If absent, note its absence in the handback and proceed; its absence alone is not a hard stop. |

The package is the design source of record in this mode. Consult the Figma file
only through the package, such as when exporting an asset named by a manifest.
Manifest guarantees are lost if implementation re-derives the design. A theme's
`DESIGN.md` still governs house style conventions where the package is silent;
when the two conflict directly, surface the conflict to the operator instead of
picking a winner.

### Spark Section Routing By `roster_status`

When `target.theme_family` is `spark`, entries in `sections.json` carry
`spark_section` and `roster_status` when the package author recorded them.
These fields are resolved upstream by `next-theme-figma`'s `infer-section` from
`references/spark-section-roster.json`, the single roster. Do not re-derive or
duplicate that list here. Route each section by status:

- `shipped` -> implement inside the existing Spark partial named by
  `spark_section` (`partials/<spark_section>.html`) and its Theme Settings
  group. Do not create a parallel partial.
- `unshipped` -> build a new partial named exactly
  `partials/<spark_section>.html`, following Spark's `docs/section-specs/`
  authoring contract: add `docs/section-specs/<name>.md` and prefix settings
  keys with the section slug. This keeps the section ready to upstream to
  Spark instead of leaving it bespoke. Never invent a different name.
- `chrome` -> use the header/footer path: `partials/header.html` or
  `partials/footer.html` and its Theme Settings. Never create a section
  partial for shared chrome.
- `unmapped` -> use classification as today, name the partial after the design
  section, and flag it in the handback as a candidate roster addition.

If `roster_status` contradicts the checked-out theme--for example, a `shipped`
partial is absent from the checkout--surface the contradiction to the operator.
Do not silently rebuild the missing theme surface.

If `roster_status` is missing or empty on a Spark package section, do not guess:
run `infer-section` (from the installed `next-theme-figma` skill's
`scripts/theme-figma.js`) on the section's `figma_names.desktop` (or the first
non-empty viewport name). If it resolves, route by the returned `spark_status`
and record `<section_id>: resolved <spark_status> from frame name` in the
handback; if it returns `unmapped`, treat the section as `unmapped`. Never leave
a Spark section without a route.

**Handback:** List every `unshipped` target by `spark_section` on a line that
begins exactly `Unshipped Spark sections built:`. When there are none, write
`Unshipped Spark sections built: none`. List all `unmapped` sections on a line
that begins exactly `Unmapped sections:`; when there are none, write
`Unmapped sections: none`. List sections resolved from frame names because
`roster_status` was absent on a line that begins exactly
`Sections routed without roster_status:`. When there are none, write
`Sections routed without roster_status: none`.

The current v1 handoff records `target.theme_family` and
`target.runtime_contract` in `figma-handoff.json`; confirm that identity before
applying family-specific patterns. Legacy v0 packages remain readable during
the deprecation window: the `validate-package` command in `next-theme-figma`'s
bundled `scripts/theme-figma.js` normalizes `spark-divergence-ledger.json` and
`spark-wins` to the v1 contract and emits a deprecation warning. Treat that
warning as a migration prompt, not a validation failure. The strict
`validate-package` HARD STOP still applies to actual validation failures.

### Design Tokens From tokens.json

When `tokens.json` is present, route every token by `target.kind`. Never re-read
the Figma file for a token value when the manifest is present.

- `theme-setting` -> create a `configs/settings_schema.json` field whose `name`
  is `setting_id`. Derive its `type` from the token type: `color` becomes
  `color`, `font-family` becomes `text`, and every other type becomes `select`
  when the id is an existing Spark select or `text` otherwise. Give every new
  `text` field an explicit `max_length` (see `references/platform-behaviors.md`). Set `default`
  to `setting_value` when present, otherwise `value`, and seed the same value
  in `configs/settings_data.json`. For a NEW setting id, add a `layouts/base.html`
  `:root` line using exactly
  `{% if settings.<setting_id> %}--<css_var>: {{ settings.<setting_id> }};{% endif %}`.
  For an existing Spark id, seed the value only: do not add a second schema
  field and do not add a `:root` line, because Spark's `layouts/base.html`
  already maps every Style setting, including each select option, to its
  custom property. In either case
  `settings.*` must never appear as a filter argument; it causes a 500 response.
- `css-custom-property` -> add a literal `--<css_var>: <value>;` line to the
  same `:root` block. For `--primary-color` and `--accent-color`, the dashboard
  Branding value wins; record the token value in the handback instead.
- `one-off` -> add section-scoped CSS in the owning partial, never `:root`.
- `unmapped` -> build nothing and list the token in the handback.

**Handback:** List the applicable token ids on lines beginning exactly
`Tokens mapped to settings:`, `Tokens as custom properties:`, and
`Unmapped tokens:`. When a list is empty, write its `none` form:

`Tokens mapped to settings: none`

`Tokens as custom properties: none`

`Unmapped tokens: none`

### Live-Site Package Entry (`design-handoff.json`)

Apply this subsection when the package directory holds `design-handoff.json`:
a live-site package that `next-theme-design` produced from a rendered website
or its HTML. This skill owns its format; read
`references/design-handoff-format.md` for every file and field. Run this
skill's own validator before implementation:

```bash
python3 <next-theme-dev skill dir>/scripts/design-handoff.py validate /path/to/package \
  --report ./qa-output/design-handoff-report.json
```

The validator reads the Spark section roster from the sibling
`next-theme-figma` skill. If that skill is missing it stops, names it, and
prints its install command; install it rather than routing sections by guess.

**HARD STOP (live-site):** if the package is missing, the validator reports
`STRUCTURE: INVALID`, `source.kind` is not `live-site`, or `mode` is
`intake-only`, STOP and request the package or its regeneration from the
operator or `next-theme-design`. Never capture the source site again, re-read
its HTML, or re-derive the design as a fallback, and never run the Figma
`theme-figma.js` gate on a live-site package.

A structurally valid package can still be not ready. The validator prints
`READINESS` with an entry per section. Build only sections marked `READY`.
Before building a section, surface to the operator the items the validator
lists for it: `omit` and `unresolved` copy decisions, assets without a
treatment or needing a replacement, and unresolved divergence-ledger entries.
The package counts as ready only when every in-scope section is. A recorded
gap never permits inventing the missing content.

Read the package in this order:

| Order | Package file | Implementation pass |
|------:|--------------|---------------------|
| 1 | `design-handoff.json` | Source URLs, capture date, the operator's rights statement, target store/repo/theme, theme family, runtime contract, and gaps. Read first. |
| 2 | `captures.json` | The capture records: viewport, state, screenshot, and page-relative boxes. Screenshots in `captures/` are the visual reference at 1440, 768, and 390. |
| 3 | `routes.json` | Templates plan for Step 4: source URL, storefront path, theme template, and section order per route. |
| 4 | `sections.json` | Classification and routing. Every Spark section carries `roster_status`; route it as in Spark Section Routing By `roster_status`. The `infer-section` fallback does not apply: there is no Figma frame name. |
| 5 | `assets.json` | Each asset is `reference-only` (build with its `treatment`), `downloaded` (stage `local_path` under `assets/`, run `scripts/validate-theme-assets.py --strict`, then host video, photography, and logos in Storefront > Assets per `references/storefront-media-library.md`), or `replacement-needed` (blocked until supplied). |
| 6 | `platform-divergence-ledger.json` | Entries with decision `platform-wins` or `source-wins-with-guardrails` and status `approved`, `implemented`, or `accepted-gap` are resolved; do not re-litigate them. Surface the rest before building their sections. |
| 7 | `viewport-coverage.json` | The capture and screenshot that are the reference for each route and width, or the gap that replaces it. |
| 8 | `geometry.json` | Schema `next-theme-dev/handoff-geometry/v1`, same coordinate rules as Figma: section boxes page-relative, element boxes section-relative. `selector` is the hook the build carries. Drives `scripts/assert-geometry.mjs`. |
| 9 | `copy.json` | Schema `next-theme-dev/handoff-copy/v1`. `text` is the only text the build may show; `source_text` is evidence, never build copy. Drives `next-theme-figma`'s `copy-lint.py`, unchanged. |
| 10 | `observed-styles.json` | Computed values seen on the page, not design variables. Route each to a Theme setting, a custom property, or section CSS by the Design Tokens rules' judgment, and list the unmapped ones in the handback. |
| 11 | `behaviors.json` | Responsive order, sticky elements, motion, media, and CTA destinations to reproduce; video-frame claims link to ledger entries and are never rebuilt as copy. |
| 12 | `validation-checklist.md` | Completion review before handback. |
| 13 | `notes.md` | Evidence origin, inferred entries, blocked sections, and limits of automated capture. Required in a live-site package. |

The package is the design source of record in this mode. A theme's
`DESIGN.md` still governs house style where the package is silent; surface a
direct conflict to the operator instead of picking a winner. Prices, product
identity, offers, shipping, coupons, and checkout URLs come from NEXT, never
from the source page.

Compare the preview with the capture screenshots at the same widths: 1440,
768, and 390. Run `assert-geometry.mjs` and the copy lint on every fix round,
as in Step 1.5 (in `references/design-to-theme.md`).

**Handback:** besides the Spark handback lines above, list blocked sections on
a line that begins exactly `Blocked sections:` (write
`Blocked sections: none` when there are none) and unmapped observed styles on
a line that begins exactly `Unmapped observed styles:` (`none` form likewise).

---
