# Handoff Manifest

Use this reference when creating or validating a Figma-to-theme handoff package.

Generate a starter package:

```bash
node <skill-dir>/scripts/theme-figma.js new-package \
  --out /path/to/handoff \
  --project merchant-slug \
  --figma-url "<figma-url>" \
  --store merchant.29next.store \
  --repo /path/to/theme-project \
  --theme-family custom \
  --runtime-contract unknown \
  --mode implementation-handoff
```

Validate it:

```bash
node <skill-dir>/scripts/theme-figma.js validate-package /path/to/handoff
```

Validation is strict by default. Use `--non-strict` only for an explicitly incomplete draft. The generator refuses to overwrite existing package files; pass `--force` when replacement is intentional.

## Files

The package should contain:

- `figma-handoff.json`: top-level metadata and target context.
- `routes.json`: storefront route to Figma frame map.
- `sections.json`: section order, classification, optional `spark_section` and
  `roster_status`, target files, and gaps.
- `assets.json`: asset source and export manifest.
- `platform-divergence-ledger.json`: places where theme/platform behavior wins or needs guardrails.
- `viewport-coverage.json`: desktop/tablet/mobile coverage by route/section.
- `geometry.json`: per-element boxes, shared edges, and sibling gaps extracted from Figma metadata.
- `copy.json`: the verbatim text inventory and its allowed deviations.
- `tokens.json`: Figma variables, observed values, and implementation targets.
- `validation-checklist.md`: human-readable completion checklist.
- `notes.md`: concise operator notes and unresolved questions.

## Geometry And Copy Manifests

`geometry.json` (schema `next-theme-figma/geometry/v1`) and `copy.json`
(schema `next-theme-figma/copy/v1`) are required in strict validation when
`figma-handoff.json` has `mode: implementation-handoff`, and warn in other
modes. Legacy v0 packages predate both and are exempt.

`figma-handoff.json` names them in `manifests.geometry` and `manifests.copy`.
Their `source` fields are fixed at `figma-metadata` and `figma-text-layers`:
both manifests are extracted from the Figma source, never transcribed, and the
validator rejects any other value. Read `geometry-and-copy-manifests.md` for
the full schemas, the selector contract, and the extraction rules.

`tokens.json` records the variables alongside them. Its source is fixed at
`figma-variables`; read `tokens-manifest.md` for the schema, canonical names,
target guidance, and two-source extraction rules.

## Classification Values

Sections must use one of:

- `semantic-rebuild`
- `composed-asset`
- `background-asset`
- `live-commerce-component`
- `platform-app-hook`
- `screenshot-fallback`

`screenshot-fallback` requires explicit approval in `sections.json`.

## Roster Status Values

Spark packages may record a section's roster resolution with the optional
`spark_section` and `roster_status` fields in `sections.json`. Empty strings and
absent fields both mean not set. Use exactly one of:

- `shipped`: the resolved Spark section ships in the current section library.
- `unshipped`: the section is defined by the Spark section spec but is not yet
  shipped. Validation emits a warning, never an error, so the handoff remains
  usable while `next-theme-dev` builds the named template to that contract.
- `chrome`: the target is shared Spark chrome, such as the header or footer.
- `unmapped`: the design family is not listed and must not be guessed.

- An unknown `spark_section` (neither a roster primary nor alternate) is a hard
  error in strict and non-strict modes.
- A `roster_status` that contradicts the roster status for its named
  `spark_section` is a hard error in both modes.
- `shipped`, `unshipped`, and `chrome` without `spark_section` are hard errors;
  `unmapped` may stand alone.
- A missing `roster_status` warns only for `spark`-family packages and is silent
  for other theme families.
- `unshipped` warns and never errors when it agrees with the roster.
- Roster summary counts appear only when at least one section carries a
  `roster_status`.
- When inference resolves a roster entry, default
  `implementation_target.template` from infer-section's `spark_template`.

## Asset Prefix Values

Assets must use one of:

- `img`
- `bg`
- `img-group`

## Canonical Asset Schema

`assets.json` uses the downstream `next-theme-dev` manifest shape, extended with Figma handoff decisions. Its top level contains `schema_version`, `figma_file_key`, `project`, and `assets`. Every asset contains:

- Consumer fields: `path` (starting with `assets/`), `asset_url_path` (without that prefix), `figma_node_id`, `role`, `alt`, `format`, `expected_width`, `expected_height`, and `clean_export_verified`. Raster assets also require `requires_alpha`; omit it for SVG assets.
- Handoff fields: `asset_id`, `section_id`, `source_layer_name`, `prefix`, `canvas_rendered`, `optimization_status`, `replace_with_backend_product_media`, and `notes`.
- Optional consumer checks where relevant: `max_bytes`, `forbid_badges`, `forbid_baked_text`, `decorative`, and `source`.

The downstream validator's `CANONICAL_REQUIRED_ASSET_FIELDS` constant is the
required consumer subset: `asset_url_path`, `role`, `alt`, `format`,
`expected_width`, `expected_height`, and `clean_export_verified`, plus
`requires_alpha` for raster assets only. Missing required keys are strict errors
and non-strict warnings; an empty value may still fail the field's semantic
validation.

This is intentionally the richer union of the generator and consumer contracts. Do not use the former generator-only names `target_path`, `source_node_id`, or nested `expected_dimensions`.

## Divergence Status Values

Use:

- `open`
- `approved`
- `implemented`
- `blocked`
- `accepted-gap`

The ledger is not a bug list. It is the record of intentional differences between Figma and the live commerce platform.

## Theme Identity

Handoff schema `next-theme-figma/handoff/v1` requires both identity fields under `target`:

- `theme_family`: `spark`, `intro-bootstrap`, or `custom`.
- `runtime_contract`: `web-components`, `jquery-core-js`, or `unknown`.

Spark uses `web-components`; Intro Bootstrap uses `jquery-core-js`. A `custom` theme may use any listed runtime contract. A family/runtime contradiction is always a hard validation error, including in non-strict mode.

For `new-package`, `--theme-family` and `--runtime-contract` set the identity
when no fixture handoff is supplied. When `--fixture` provides a handoff, its
`target.theme_family` and `target.runtime_contract` govern. Supplying either
identity flag with the same value is allowed; a flag that conflicts with the
fixture value is a hard error.

## Divergence Decision Values

Use:

- `platform-wins`
- `figma-wins-with-guardrails`
- `needs-approval`
- `blocked`

Each entry records the live contract in `platform_behavior`.

## Migration (v0 → v1)

Version 1 makes the handoff vocabulary family-neutral and adds explicit theme identity:

- Rename `spark-divergence-ledger.json` to `platform-divergence-ledger.json`.
- Rename the handoff manifest key `spark_divergence_ledger` to `platform_divergence_ledger`.
- Rename each ledger entry's `spark_platform_behavior` field to `platform_behavior`.
- Replace the `spark-wins` decision with `platform-wins`; the other decision values are unchanged.
- Change the handoff schema from `next-theme-figma/handoff/v0` to `next-theme-figma/handoff/v1`.
- Change the divergence schema from `next-theme-figma/spark-divergence/v0` to `next-theme-figma/platform-divergence/v1`.
- Add the required `target.theme_family` and `target.runtime_contract` fields using the values and combinations above.

The route, section, asset, and viewport-coverage schema strings remain at v0. Legacy v0 packages are interpreted as Spark with the `web-components` runtime and validate with a deprecation warning when their optional identity fields match that legacy identity. A foreign legacy family or runtime is an error in strict mode; non-strict mode reports it as a warning and accepts the package for migration. This compatibility path will be removed in a future minor release, version 0.5.0 or later, so downstream repositories have at least one release to migrate.

## Upgrading a package across a roster change

When a Spark release ships a section the roster listed as `unshipped`, or
retires an alternate, a package recorded earlier fails `validate-package` with
`roster_status "unshipped" contradicts the roster`, or with `spark_section ...
is not in references/spark-section-roster.json` for a retired alternate. Both
errors end with a pointer here. The validator never rewrites a package.

Change only `roster_status` on the listed sections in `sections.json`, to the
status the roster now gives. For a retired alternate, set `spark_section` to
the replacement and `implementation_target.template` to its partial
(`section_benefit_grid` became `section_value_props` in 0.10.0, so
`partials/section_value_props.html`); `validate-package` rejects a template
that still names a retired partial. Leave every other field as it is, then
validate again. A section that
moved to `shipped` is built inside the shipped partial, not as a new one;
record any partial already built for it in the divergence ledger.

## Completeness Check

Before handing to `next-theme-dev`, confirm:

- Routes have target storefront paths and Figma frame references.
- Sections are ordered and classified.
- Assets have source nodes and export decisions.
- Theme/platform divergences are explicit.
- Viewport refs are saved or missing viewports are called out.
- Mismatches have statuses.
- Screenshot fallbacks are approved.
- The package validates, or any validation failures are intentionally documented.
