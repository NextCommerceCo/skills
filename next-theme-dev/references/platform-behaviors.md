# Platform and Spark Behaviors

Behaviors a theme must be designed for. Each row gives the rule and the check
that proves it. Rows marked *observed* were seen on one store; run the check
before relying on them. ntk paths and `checkout/` are in SKILL.md ("Directory
Structure", "Known Gotchas"); single-file pulls are in "Preamble — Environment
Check".

## Theme files and readback

| Behavior | Rule | Check |
|----------|------|-------|
| The store strips a file's final newline on readback (*observed*) | Compare readbacks with at most one trailing `\n` dropped from each side. Normalize nothing else. | After a push, pull the whole theme into scratch and run the compare from "Sync Before Editing". |
| Pushes are not atomic and never delete | `ntk push` uploads one file at a time and stops at the first failure, which can leave the theme mixed. It never deletes a remote file; only `ntk watch` deletes, when a local file is removed. | Compare the printed upload count with the files named, read back, and list remote-only files after any local removal. |

## Templates and settings

| Behavior | Rule | Check |
|----------|------|-------|
| A `t` lookup of an absent key switches the language (*observed*) | The lookup prints nothing and every later `t` in the same response renders in the default language. A key present with an empty value is safe. `{% language %}` does not undo it. Never look up an absent key: give computed keys an empty value in every locale file, and gate per-item lookups on a list key that always exists. | Render a non-default-language page and confirm text after every computed lookup stays in that language. Local `t` stand-ins do not reproduce the switch, so test on the preview. |
| A `text` setting value is capped at 20 characters unless the schema declares `max_length` (undocumented; observed 2026-09) | Give every `text` setting an explicit `max_length`. `ntk push` writes `settings_data.json` without validation, so an overlong value fails only at the next Theme Editor save, which then rejects the whole form. | List `text` settings in `configs/settings_schema.json` that lack `max_length`, and compare their saved values' lengths. |
| Media values are File objects, not strings | `image.original` and image settings render as File objects: `{{ value }}` prints the storage name. Output addresses with `value.url`, test file type on `value.name\|lower`, and use `{% firstof value.url value %}` where a value may be a string or a file. | Template tests feed a real Django File, not a string. |
| Thumbnail URLs are opaque hashes | A thumbnail URL shares no substring with its original. Match gallery tiles to variants by a server-written attribute, not by comparing URLs. | Fixtures use hashed thumbnail URLs; the gallery shows no duplicate tile after a variant change. |

## Storefront GraphQL cart

| Behavior | Rule | Check |
|----------|------|-------|
| An empty cart answers `currency: null` | New and emptied carts return `currency: null` with `numItems: 0` and `lines: []`. Accept it and keep the page currency; do not reject the answer. | Include an emptied-cart response with `currency: null` in fixtures; remove the last line on the preview and confirm the drawer clears. |
| `createCart` can return the session's existing cart | Recovery from a dead cart id (discard, `createCart`, retry) may land in the cart the session already owns. | Tests and parity rows do not assume recovery yields a new cart id. |
| Cart ids are Relay global ids | An id is base64 of `CartNode:<integer>` and must keep its `=` padding. A malformed id returns a parse error; a well-formed id for no cart returns `cart: null` with no errors. | Generated ids in tests are padded; a `cart: null` read is handled as "no cart". |
| Spark's stock cart client is heavy and serial | `spark-cart.js` requests the full `CART_FIELDS` (line image transforms, product metadata) on every call and, with no stored cart, runs `createCart` then `addCartLines` in series under a 5 s fetch timeout. | If drawer speed matters, measure click-to-open and click-to-line on the preview, then vary the selection set. Workstation timings alone are not platform evidence. |

## Routes, events and verification

| Behavior | Rule | Check |
|----------|------|-------|
| Language-prefixed sessions redirect | After a storefront language switch, unprefixed paths 302 to the prefixed form, including `/checkout/` to `/fr/checkout/`. Build links with `{% url %}`; accept prefixed paths in test allowlists. | Switch language, follow a header link and checkout, and count redirects. |
| A route with no template may serve a blank 200 (*observed*) | A theme that lacks a template for a platform route can answer 200 with an empty body. | For every route the store links (`/cart/`, `/search/`, `/contact/`, `/terms/`, `/privacy/`, support pages), confirm the theme renders real content. |
| `{% pixels %}` raised on a missing-category 404 (*observed* in a Spark fork) | The 404 for a nonexistent category served the store's 500 page. If it reproduces, override the 404's pixels block: `{% if request.resolver_match.view_name != 'catalogue:category' or category %}{% pixels %}{% endif %}`. | Request a category URL that does not exist on stock Spark and on the theme; expect 404. |
| The Theme Editor preview suppresses customer-event iframes | Pixels and analytics look broken inside the Theme Editor frame whether or not they work. | Verify events on the storefront (`?preview_theme=<id>` or published), never in the Theme Editor. |
| Served HTML varies between fetches | The platform may inject a browser monitoring agent on some responses and not others. An unpublished preview adds `preview_theme` to event URLs and a preview badge that can cover bottom-fixed UI. | Do not diff raw HTML byte for byte. Exclude platform-injected hosts and preview artifacts from parity comparisons, and sample a URL more than once. |

## Spark

| Behavior | Rule | Check |
|----------|------|-------|
| `make verify-theme` can pass with tests skipped | Since Spark 1.8.3–1.8.4 it runs `css-check`, `test`, `dtl`, `contract`, settings parity (`check-settings-parity.py`), template integrity (`check-templates.py`), and JS tests (skipped with a notice without Node). `test` uses plain `python3`, so Django-gated tests skip silently without Django 4.2 (`dtl` falls back to `uv`). CI also runs `css-drift` and `check-dtl.py --require`. The theme-contract checker ignores required tags inside HTML comments, so a commented-out tag is not proof. Guard Django imports in test modules so the plain run still loads them. | Run the steps in `.github/workflows/ci.yml` locally under a Django 4.2 interpreter and confirm no unexpected skips. Run `make contract THEME_ARGS="--store https://<store>.29next.store --theme-id <id>"` against the pushed theme to check `theme-contract.json`. |
| All locale files share one key shape (three-part keys) | `tests/test_localization_contracts.py` requires every file in `locales/` (11 in Spark) to have exactly `en.default.json`'s keys, and every template `t` key to exist in each. Keep every language file the store offers and use three-part translation keys (fixed in Spark 1.10.0: two-part keys can render empty on non-default languages and fall back mid-page). New keys go in every file, in English until translated. | `python3 -m unittest discover -s tests -p test_localization_contracts.py` |
| `assets/main.css` is committed and served as built | A source change without a rebuilt, committed `main.css` ships stale styling. | `make css-drift` passes. |
| Spark ships built-ins a custom theme often hand-builds | Payment icons (`assets/img/pay/`) with a `pay_icons` setting, a translated copyright line, shipped translations, split Homepage settings menus (1.8.1: Homepage, Homepage Products, Homepage Content, Homepage Trust, Homepage Promotions — saved keys unchanged), a single multi-market region selector posted to `core:set-storefront` (1.9.0, for stores with two or more markets), and the mix-and-match Bundle Builder product template (`templates/catalogue/product.bundle.html`, `<spark-bundle-builder>`, `SparkCartClient.addLines`, and `product_purchase` / `product_sticky_atc` blocks in `product.html`, 1.10.0). Use Spark's settings, keys, blocks and assets first, carry only what Spark lacks, and declare any visible difference. | Before building a section or product template, search `configs/settings_schema.json`, `locales/en.default.json`, `templates/` and `assets/` for an existing equivalent. |
