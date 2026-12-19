# next-theme-dev: Task Recipes

Companion to `SKILL.md`. Load this file when implementing specific storefront features (custom templates, side cart, mega menu, translations, GraphQL cart, etc.). Paths below (`references/...`, `scripts/...`) are relative to the skill directory.

## Task Recipes

### Change Colors or Fonts

1. Add fields to `configs/settings_schema.json`:
```json
{
  "Theme Styles": {
    "Colors": [
      { "name": "primary_color", "type": "color", "label": "Primary Color", "default": "#1E293B" }
    ],
    "Typography": [
      { "name": "body_font", "type": "text", "label": "Body Font Family", "default": "system-ui, sans-serif", "max_length": 100 }
    ]
  }
}
```

2. Wire into `layouts/base.html` via CSS custom properties:
```django
<style>
:root {
    {% if settings.primary_color %}--primary-color: {{ settings.primary_color }};{% endif %}
    {% if settings.body_font %}--body-font: {{ settings.body_font }};{% endif %}
}
</style>
```

3. Push both files: `ntk push configs/settings_schema.json layouts/base.html`

### Generate a Family of Related Templates

When several similar pages share a design system, generate every template from
one source: a design-system module plus a per-item data dictionary or map. Any
scripting language is acceptable. Each feedback round should regenerate the
whole family identically, so merchant feedback becomes data edits rather than
hand-editing the same change into multiple files.

For example, the per-item data map can be keyed by template slug:

```json
{
  "overview": {
    "headline": "A clear overview",
    "hero_asset": "img--example-store--overview-hero.webp",
    "sections": ["hero", "features", "faq"]
  },
  "details": {
    "headline": "The useful details",
    "hero_asset": "img--example-store--details-hero.webp",
    "sections": ["hero", "specifications", "faq"]
  }
}
```

Media fields hold Storefront > Assets library names. The generator joins
each one to a single CDN prefix constant when it writes the templates, which
keeps the prefix in one place (see `references/storefront-media-library.md`).

Keep the generator and its data inside the theme project, for example in its
`scripts/` folder, and make every run regenerate every template in the family.

### Add a Custom Page Template

1. For the default page template, modify or create `templates/pages/page.html`. For a custom page template selectable from the dashboard/API, create `templates/pages/page.<template-name>.html` (replace `<template-name>` with the actual template slug):
```django
{% extends "layouts/base.html" %}
{% block content %}
<div class="container">
    <h1>{% if page.title %}{{ page.title }}{% else %}{{ flatpage.title }}{% endif %}</h1>
    {% firstof page.url flatpage.url as page_url %}
    {% if page_url %}
        <a href="{{ page_url }}">View page</a>
    {% elif page.slug %}
        {# Use this fallback only after confirming root-slug routes for the store. #}
        <a href="/{{ page.slug }}/">View page</a>
    {% endif %}
    {% if page.content %}
        <div>{{ page.content }}</div>
    {% elif flatpage.content %}
        <div>{{ flatpage.content }}</div>
    {% endif %}
</div>
{% endblock %}
```

2. Push: `ntk push templates/pages/page.html` or `ntk push templates/pages/page.<template-name>.html`.
3. Create or update the Page record in the dashboard and select the custom template. If using the Admin API, set `template` to the template slug for `page.<template-name>.html`; leave it blank for the default `page.html`.
4. Verify the actual storefront route. Many Next Commerce flatpages route at `/<slug>/`, not `/pages/<slug>/`. Do not hardcode page links until a `curl -I` or browser check confirms the store's route shape.

**Admin API page creation:** `ntk` manages theme files only; it does not create dashboard Page records. If an admin token has `content:write`, create pages through the Admin API:

```bash
curl -sS -H "Authorization: Bearer $ADMIN_TOKEN" \
  -H "X-29next-API-Version: 2024-04-01" \
  -H "Content-Type: application/json" \
  -d '{"title":"Our Technology","slug":"our-technology","content":"<p>Theme-rendered page.</p>","template":"","meta_title":"Our Technology","meta_description":"Theme-rendered page."}' \
  "https://{store}.29next.store/api/admin/pages/"
```

All Admin API calls must use `https://{store}.29next.store/api/admin/`,
`Authorization: Bearer <api access token>`, and
`X-29next-API-Version: 2024-04-01`. Do not use `/api/v1/...` paths or
`Authorization: Token ...`; those commonly return storefront HTML 404 pages
instead of JSON. Confirm conventions against
https://developers.nextcommerce.com/docs/admin-api when adding new Admin API
requests.

For a custom template file such as `templates/pages/page.story.html`, send `"template":"story"` instead of the empty default-template value.

After creation, verify the route with the preview theme:

```bash
curl -I "https://{store}.29next.store/{slug}/?preview_theme={theme_id}"
```

**Context gotcha:** Some page routes expose `page.title`, `page.content`, `page.url`, and `page.slug`; older Spark examples use `flatpage.title`, `flatpage.content`, and `flatpage.url`. For merchant templates that need to be portable, support `page.*` first and keep `flatpage.*` as a fallback. Prefer `page.url` or `flatpage.url` when present; use `/<slug>/` only after confirming root-slug routes for the store. Admin page `content` is rich text; keep Django auto-escaping by default, and use `|safe` only for trusted admin-authored HTML after sanitizing any non-admin HTML.

### Add a Custom Product Template

1. Choose a stable `<template-key>` and create
   `templates/catalogue/product.<template-key>.html`. The product URL slug does
   not select this filename automatically. Until inheritance between product
   templates is proven safe for the target platform version, make the custom
   template standalone and extend only the base layout:
```django
{% extends "layouts/base.html" %}
{% load core_tags %}
{% block content %}
    {# Custom product layout #}
{% endblock %}
```

2. Run the theme's local tests and build checks, then push the exact file:

```bash
ntk push templates/catalogue/product.<template-key>.html
```

Read the complete command output and confirm the preview route after the push.

3. Set the product's `template` field to `<template-key>` in Dashboard or with
   the Admin API. `ntk` uploads theme files; it does not assign a product's
   template field.

   **Observed staged-rollout pattern (not a documented platform contract):**
   set the field while the custom template file exists only on the draft
   theme. On the live theme, `missing template ⇒ default template`.

   > **Observed behavior, not platform-documented:** Verify this fallback on
   > the target store before relying on it.

   Live traffic therefore stays on the default template while the preview uses
   the custom one. Cut over by pushing the custom file and its dependencies to
   the live theme ID; no product-field change is needed at cutover. Confirm the
   fallback and the custom resolution separately with the DOM marker below.

4. Request the product route on the preview/network domain with
   `?preview_theme=<theme-id>`. If the custom candidate is missing, invalid, or
   not assigned, resolution silently falls back to
   `templates/catalogue/product.html`. Detect that fallback with a
   template-specific DOM marker or structure and inspect the served HTML. For
   example, add `data-template="product.<template-key>"` to the custom
   template's existing root element and confirm that exact attribute is
   present in the response. Visual similarity alone is not proof that the
   custom template resolved.

Do not make a merchant-specific product template extend
`templates/catalogue/product.html` until that inheritance path has an explicit
platform regression test. Duplicate the required product/PDP contracts in the
standalone template and preserve the checklist below.

Use the identified family's preservation strategy at the available override
surface. **Spark:** prefer extending/overriding the theme's template blocks.
**Intro Bootstrap:** extract and preserve the working commerce core verbatim;
read `references/intro-preservation-contract.md` completely before changing an
Intro buy box, scripts, cart, settings, typography, or base-layout blocks.

### Custom Spark PDP Redesigns

Spark PDP work is behavior preservation first, visual matching second. A static Figma PDP can look correct while silently breaking variant matching, price updates, cart submission, subscriptions, reviews, or app tracking.

Before changing `templates/catalogue/product.html`, read the local Spark docs if available:

- `docs/pdp-customization.md` - PDP redesign preservation checklist, QA runbook, and partialization guidance
- `docs/pdp-variant-state.md` - selected-variant Interface for picker, price, gallery, and add-to-cart adapters

**Preservation checklist:**

| Surface | Preserve this |
| --- | --- |
| Product data JSON | Keep `{{ product.data|json_script:"product-data" }}` in `extrascripts`; `SparkVariantState` depends on `#product-data`. |
| Variant controls | Keep real controls named `attr_<code>` from `variant_form`. Custom swatches/buttons must update those real controls and values. |
| Price bindings | Keep a visible price node with `data-price` and a compare-at node with `data-price-retail`, hidden when empty. |
| Quantity | Keep a real `quantity` field or `<spark-quantity name="quantity">` inside the cart form. |
| Add-to-cart form | Resolve `{% firstof product.children.first.pk product.pk as atc_pk %}` before the wrapper and form. Initialize both `<spark-add-to-cart product-id="{{ atc_pk }}">` and the POST action `{% url 'cart:add' pk=atc_pk %}` from that identity. Keep `id="add-to-cart"`, CSRF, hidden `cart_form` fields, and the submit button. If the PDP has a variant chooser, preserve [`SparkVariantState.updateFormAction()`](https://github.com/NextCommerceCo/spark/blob/1.1.3/assets/js/spark-variant-state.js#L75-L80) so the form action follows the selected child. The [Spark add-to-cart resolver](https://github.com/NextCommerceCo/spark/blob/1.1.3/assets/js/components/spark-add-to-cart.js#L132-L145) gives that form action precedence over its fallback `product-id`. |
| Subscription hooks | Preserve `<spark-subscription>` when `product.get_interval` and `interval_count_choices` exist. |
| App hooks | Preserve PDP app hooks such as `product_rating_summary`, `product_info`, `product_footer`, `product_reviews`, `product_review_cta`, `view_product`, and `add_to_cart`. |
| Inventory states | Preserve `session.availability.is_available_to_buy` branches and selected-variant CTA disablement. |
| Sticky/mobile CTA | The sticky CTA should click the real submit button; it should not duplicate cart logic. Check that it does not cover content on mobile. |
| Fallbacks | Products with no image, incomplete product data, no reviews, or no JS should still render usable UI. |

Missing product data, `attr_*` controls, price bindings, CSRF/quantity/cart fields, app hooks, or sold-out behavior is a hard stop before upload unless the merchant explicitly accepts that behavior change.

**Safe picker pattern:** visual markup can change, but the underlying control name and value must come from `variant_form`.

```django
{% for field in variant_form %}
    {% if 'attr' in field.id_for_label %}
        {% for choice in field.field.choices %}
            <label>
                <input type="radio" name="{{ field.html_name }}" value="{{ choice.0 }}">
                <span>{{ choice.1 }}</span>
            </label>
        {% endfor %}
    {% endif %}
{% endfor %}
```

**DOM smoke audit:** run this in the browser console after a redesign. It catches missing contracts, but it does not replace selecting variants and actually adding to cart.

```js
(function() {
  var form = document.getElementById('add-to-cart');
  var controls = Array.prototype.slice.call(document.querySelectorAll('[name^="attr_"]'));
  console.table({
    productData: !!document.getElementById('product-data'),
    variantControls: controls.length,
    variantNames: Array.from(new Set(controls.map(function(control) { return control.name; }))).join(', '),
    priceNode: !!document.querySelector('[data-price]'),
    retailPriceNode: !!document.querySelector('[data-price-retail]'),
    addToCartForm: !!form,
    csrf: !!(form && form.querySelector('[name="csrfmiddlewaretoken"]')),
    quantity: !!(form && form.querySelector('[name="quantity"], spark-quantity')),
    submitButton: !!(form && form.querySelector('button[type="submit"]')),
    subscription: !!document.querySelector('spark-subscription'),
    stickyCta: !!document.getElementById('sticky-atc'),
    horizontalOverflow: document.documentElement.scrollWidth > window.innerWidth
  });
})();
```

**QA before push:**

1. Select all variants and confirm price, compare-at price, gallery image, form action, and CTA availability update.
2. Add to cart with quantity greater than 1 and confirm the selected child product reaches the cart.
3. Test subscription products, sold-out products, no-image products, and products with no reviews when available.
4. Check mobile widths around 375-430px for horizontal overflow and sticky CTA coverage.
5. Verify review/app hook surfaces still render or remain present for apps.

`configs/settings_data.json` is merchant Theme Editor state. Add controls to `settings_schema.json` and use template fallbacks for missing values. Push `settings_data.json` only for an intentional store-state change. One merchant's `variant_picker = radio` change was design-relevant, but it was still merchant state and should be called out when pushed.

Do not split Spark's PDP into partials just for one merchant design. If repeated custom PDP work justifies it, prefer stable partials for gallery/media, buy box, variant picker, quantity/cart controls, trust/benefit strip, size guide, reviews, and related products.

### Update Product Media From Figma

Use this recipe only when the user explicitly wants Figma PDP gallery/product imagery copied into the store's backend product listings. Product media is store data, not a theme asset, so `ntk` is not the upload path.

1. Consult the local `developer-docs/` checkout or public Admin API docs before writing requests. Confirm the product image endpoints, required permissions, request schema, and whether the current token has `catalogue:write`. Every Admin API request must use `https://{store}.29next.store/api/admin/`, `Authorization: Bearer <api access token>`, and `X-29next-API-Version: 2024-04-01`. If the token lacks `catalogue:write`, stop before any mutating call, report the exact missing scope, and point the user to the Admin API authentication docs for minting a scoped token.
2. Build or receive a product-media manifest from `next-theme-figma`: parent product ID, route, variant IDs, source Figma node IDs, captions, intended display order, replacement policy, and rollback notes.
3. Export original or canvas-rendered Figma media only. Do not use thumbnails, preview screenshots, estimated crops, or full PDP screenshots. If the product listing requires square media, produce square source files before upload.
4. Optimize after source selection is stable. Prefer WebP when supported by the store/theme pipeline; `cwebp -q 85..90` is a starting point for large PNG exports, but product/PDP media often merits `-q 95` when q85-90 shows softness or artifacts. Decide from visual review plus byte size, not a fixed quality number.
5. Upload with the Admin API product images endpoint, usually `POST /api/admin/products/{id}/images/` with `file_name`, `caption`, and `display_order`. The current Admin API supports JSON and `multipart/form-data`; base64 JSON `attachment` is acceptable for small optimized files, but prefer multipart or further optimization when the optimized source is over about 2 MB or the API reports body-size/rate-limit headers.
6. Treat create plus variant association as a transactional pair. As soon as a `POST` succeeds, record the new `imageId` and rollback command (`DELETE /api/admin/products/{id}/images/{imageId}/`) in the manifest. If variant associations are needed and the create endpoint does not persist them, patch each image afterward with `PATCH /api/admin/products/{id}/images/{imageId}/` and the documented `variants` payload; if any patch fails, abort the batch and roll back newly created images before touching old media.
7. Preserve Spark PDP behavior: the gallery should read backend product media, variant pickers keep their real `attr_*` controls, and product art should not be forced into theme static assets unless it is a non-commerce decorative asset.
8. Before deleting old product images, save a rollback manifest with old image IDs, URLs, captions, display order, and variant associations. Delete old media only after explicit user approval or when the user's current request explicitly named the existing images being replaced by URL, alt text, filename, or image ID.
9. Verify by API and storefront preview: re-fetch `GET /api/admin/products/{id}/images/` and diff IDs, `display_order`, captions, and variants against the manifest; confirm Admin API rate-limit or `Retry-After` headers were not hit; then check PDP gallery hero and thumbnails, product listing/card imagery when relevant, desktop/mobile viewport screenshots, and browser console errors.

Call out any platform-owned divergence in the final report, especially default variant image ordering or PDP galleries that do not dynamically swap images after a variant (`attr_*`) control changes.

### Add a Partial

1. Create `partials/{name}.html` with the fragment
2. Include it: `{% include "partials/{name}.html" %}`
3. Pass context if needed: `{% include "partials/product_card.html" with product=item %}`
4. Push both files

### Modify Navigation

Navigation menus are managed in Dashboard > Storefront > Navigation. The theme accesses them via the `menus` global object and a `menu` settings field:

1. Add a menu field to `configs/settings_schema.json`:
```json
{
  "Navigation": {
    "Menus": [
      { "name": "main_menu", "type": "menu", "label": "Main Navigation", "default": "main_menu" }
    ]
  }
}
```

2. Render in the template:
```django
{% for item in settings.main_menu.items %}
    <a href="{{ item.url }}" class="{% if item.current %}active{% endif %}">
        {{ item.name }}
    </a>
    {% if item.level > 0 %}
        {# Has children — render dropdown #}
        {% for child in item.items %}
            <a href="{{ child.url }}">{{ child.name }}</a>
        {% endfor %}
    {% endif %}
{% endfor %}
```

Menus support up to 3 levels of nesting. Read the objects reference for all `item` properties.

### Add Translations

1. Add three-part keys (`section.group.key`) to each locale file in `locales/`:
```json
{
  "cart": {
    "drawer": {
      "empty_message": "Your cart is empty",
      "checkout_button": "Proceed to Checkout"
    }
  }
}
```

2. Use in templates: `{% t "cart.drawer.empty_message" %}`
3. With variables: `{% t "cart.drawer.item_count" with count=cart.num_items %}`
4. Push all changed locale files

Every looked-up key must exist in every locale file and use three parts (two-part
keys can render empty on non-default languages and switch the rest of the
response to the default language; fixed in Spark 1.10.0). A lookup of an absent
key also switches the rest of the response to the default language; an
empty-valued key is safe. Give computed keys an empty value in every file. In
Spark, all locale files must share `locales/en.default.json`'s key shape.

### Cart and User State (Client-Side State Required)

Because of full-page caching, cart and user state must be resolved client-side;
server-side template variables for that per-visitor data can be cached and show
stale or wrong data. Use the storefront GraphQL API at `/api/graphql/` for
client-side cart reads/mutations and user queries. Preserve a family's existing
server form POST where it is the established add-to-cart contract. The
existence of Intro Bootstrap's server-side add-to-cart POST does not permit
rendering per-visitor cart state in cached DTL templates; cart and user state
must still be fetched client-side.

Use GraphQL for:
- Cart operations: `createCart`, `addCartLines`, `updateCartLines`, `removeCartLines`
- Reading cart state: `cart` query (item count, totals, line items)
- User state: `me` query (authentication, profile)
- Any data that varies per visitor

For new Spark-style GraphQL requests, include the CSRF token:
```javascript
function getCookie(name) {
    const value = `; ${document.cookie}`;
    const parts = value.split(`; ${name}=`);
    if (parts.length === 2) return parts.pop().split(';').shift();
}

fetch('/api/graphql/', {
    method: 'POST',
    headers: {
        'Content-Type': 'application/json',
        'X-CSRFToken': getCookie('csrftoken')
    },
    body: JSON.stringify({
        query: 'query GetCart($id: ID!) { cart(id: $id) { id currency numItems totalExclTax } }',
        variables: { id: cartId } // the stored cart id; see "Cart persistence" below
    })
})
```

These are the field names Spark's `assets/js/spark-cart.js` uses. An empty
cart answers `currency: null`; see `references/platform-behaviors.md` for that
and the other cart answers a client must accept.

Do not force that transport example onto an existing family client. Intro
Bootstrap's side cart uses the endpoint injected by `partials/side_cart.html`
and its established plain fetch contract; preserve it together with the
platform runtime.

Read the public GraphQL reference for the full schema, all available queries/mutations, and example payloads.

For cart-line selections, `properties { key value }` is the current storefront
schema in both Spark and Intro Bootstrap. The former CartLineNode `attributes`
field was removed platform-side. Keep `properties { key value }` aligned in
create, update, and remove operations; changing only one operation leaves the
other cart paths incompatible.

### Side Cart Customization

Side carts are one of the most common theme customization requests. Start by identifying the theme family.

**Intro Bootstrap / platform side cart pattern:**
- Preserve `partials/side_cart.html`, `assets/js/cart.js`, and `assets/js/side_cart.js` unless intentionally replacing the cart stack.
- Keep jQuery before `{% core_js %}` in `layouts/base.html`.
- Style with Bootstrap 5 and existing SCSS partials.
- Use DTL for the static shell and translations, and the existing JS for cart mutations.
- Apply the family-neutral cart-line schema rule in
  `### Cart and User State (Client-Side State Required)`. In Intro Bootstrap,
  the create, update, and remove operations in `assets/js/side_cart.js` must
  move together.
- Preserve the `storefront_cart_id` cookie, the single delegated `change`
  listener on `#cart-modal`, and platform-owned remove/population wiring in
  `{% core_js %}`. See `references/intro-preservation-contract.md`.

**Spark side cart pattern:**
- Use `assets/js/spark-cart.js` as the GraphQL cart client.
- Use `assets/js/spark-platform.js` instead of `{% core_js %}`.
- Use these Web Components: `<spark-cart-drawer>`, `<spark-progress-bar>`, `<spark-upsell-item>`, `<spark-add-to-cart>`, `<spark-quantity>`.
- Keep the shell in `partials/side_cart.html`; keep progress and suggested-product fragments in `partials/block_cart_progress_wrapper.html`, `partials/block_cart_progress_bar.html`, `partials/block_cart_upsell.html`, and `partials/block_cart_upsell_item.html`.
- Treat `partials/block_cart_progress_wrapper.html` as the extension point for merchant-specific reward threshold logic.

**Spark Theme Settings shape:**

```json
{
  "Side Cart": {
    "General": [
      { "name": "cart_header_title", "type": "text", "label": "Cart Title", "default": "Your Cart", "max_length": 100 },
      { "name": "sidecart_open_on_add", "type": "checkbox", "label": "Open Cart After Add", "default": true }
    ],
    "Rewards Progress": [
      { "name": "enable_progress_bar", "type": "checkbox", "label": "Enable Progress Bar", "default": true },
      { "name": "usd_goal_1", "type": "number", "label": "Free Shipping Threshold", "default": 50 },
      { "name": "usd_goal_2", "type": "number", "label": "Free Gift Threshold", "default": 100 },
      { "name": "gift_product", "type": "product", "label": "Free Gift Product" },
      { "name": "step_1_message", "type": "text", "label": "Shipping Message", "default": "You are {amount} away from FREE shipping", "max_length": 100 },
      { "name": "step_2_message", "type": "text", "label": "Gift Message", "default": "You are {amount} away from a FREE gift!", "max_length": 100 },
      { "name": "final_step_message", "type": "text", "label": "Complete Message", "default": "You unlocked free shipping and a free gift!", "max_length": 100 }
    ],
    "Suggested Products": [
      { "name": "enable_upsells", "type": "checkbox", "label": "Enable Suggested Products", "default": true },
      { "name": "upsell_section_title", "type": "text", "label": "Section Title", "default": "You may also like", "max_length": 100 },
      { "name": "upsell_product_1", "type": "product", "label": "Product 1" },
      { "name": "upsell_product_2", "type": "product", "label": "Product 2" },
      { "name": "upsell_product_3", "type": "product", "label": "Product 3" }
    ]
  }
}
```

**Key implementation patterns:**

- **Event bus**: Spark cart components communicate via custom events on `document`: `spark:cart:updated` (after any mutation), `spark:cart:added` (item added), `spark:cart:toggle` (open/close drawer). Other components listen on `document` for these events — no direct component coupling. Since Spark 1.10.0, a `<spark-bundle-builder>` add dispatches `spark:cart:added` once with `productId: null`, `quantity` set to the total picked, `source: "bundle"`, and `lines: [{ productPk, quantity }, ...]` — listeners that inspect `productId` must handle `null` and read `lines` instead. Do not replay `spark:cart:added` to wake a lazy-loaded drawer.

- **Cart persistence**: Cart ID stored in both `sessionStorage` (fast access) and a 30-day cookie (cross-tab persistence). On page load, check `sessionStorage` first, fall back to cookie. Always sync both after cart creation. **Never trust a stored cart ID blindly**: a completed checkout closes the cart and expiry kills it, but the stored ID lives on. Mutations against a dead cart return HTTP 200 with `data.addCartLines: null` plus `errors` — code that only checks for a truthy payload fails silently, and the dead ID bricks add-to-cart for the rest of the tab's life. On any mutation failure: discard the stored ID, run `createCart` (it returns the session's current cart — cheap and always valid), and retry once. Simplest robust pattern: skip caching entirely and `createCart` before each mutation, exactly like the platform's own side_cart.js does on every drawer open.

- **Mutation guard**: All cart mutations must check/set an `_isMutating` flag to prevent race conditions from rapid clicks (e.g., quantity +/+ before first response returns). Reset the flag in `finally` block.

- **Success validation**: Check `result.success` not `result.cart.numItems > 0`. The latter fails on empty cart after removing last item. Surface `result.errors` array for descriptive messages instead of generic "Could not add to cart".

- **Cart product identity**: cart lines require a purchasable product PK. Resolve
  a parent product to the selected child variant; let a standalone product use
  its own PK. For a server-rendered default with no chooser, use
  `{% firstof product.children.first.pk product.pk as atc_pk %}`. On
  platform-pinned Django 4.2, the
  [`firstof`](https://docs.djangoproject.com/en/4.2/ref/templates/builtins/#firstof)
  tag resolves candidates left-to-right, so an empty child lookup falls back to
  the standalone PK. The same identity rule applies to form posts and GraphQL
  `addCartLines`. For GraphQL, require `result.success`, surface `result.errors`,
  and compare the returned or re-fetched cart with its pre-mutation state. First
  capture the purchasable leaf PK actually submitted: `atc_pk` for the
  server-rendered default, or the selected child PK from the updated form action
  or GraphQL `productId` after a variant choice. Sum quantities across every
  line whose `product.pk` matches that submitted leaf PK; the aggregate must
  increase by the requested amount whether the server merges an existing line
  or creates a new one. Apply the same before/after cart check to the native
  form path after its response completes.

- **Reward thresholds**: Core Spark uses one default threshold pair (`usd_goal_1`, `usd_goal_2`). Do not expose hard-coded multi-currency fields in the starter. If a merchant needs store-specific currency logic, extend the wrapper partial and schema deliberately.

- **Suggested product visibility**: Products may have metadata defining which suggested-product slots to show. When the cart changes, JS checks each cart product's metadata and hides products already in the cart.

- **Free gift auto-add/remove**: When cart total crosses the gift threshold, JS automatically adds the gift product via `addCartLines` with `isUpsell: true`. When it drops below, JS removes the gift line. The gift product is configured via a `product` type theme setting. **Note:** This only adds the product to cart — making it actually free requires a matching Offer in the dashboard (see Dashboard-Theme Bridge section).

- **Cart count badge**: Updated via JS after every cart operation by selecting all `[data-cart-count]` elements in the DOM and setting their text content. This is the only way to show cart count — never use `{{ cart.num_items }}` in cached templates.

- **Web Component timing**: Load component scripts BEFORE template inclusion. Use `_ensureRefs()` lazy pattern since `connectedCallback` fires before children parse. For slotted content styling, inject `<style>` into `document.head` with a guard flag (Shadow DOM styles don't reach slotted elements).

- **Design from Figma (Spark)**: When a design targets Spark, map visual
  elements to this component architecture. For Intro Bootstrap or a custom
  family, preserve that family's CSS and behavior contracts instead of
  introducing Spark Web Components.

**Files to create/modify:**

| File | Purpose |
|------|---------|
| `assets/js/spark-cart.js` | Spark GraphQL cart client |
| `assets/js/components/spark-cart-drawer.js` | Spark cart drawer Web Component |
| `assets/js/components/spark-progress-bar.js` | Spark reward progress Web Component |
| `assets/js/components/spark-upsell-item.js` | Spark suggested-product Web Component |
| `partials/side_cart.html` | Main cart drawer shell (included in `layouts/base.html`) |
| `partials/block_cart_progress_bar.html` | Progress bar with step indicators |
| `partials/block_cart_progress_wrapper.html` | Default threshold selector and extension point |
| `partials/block_cart_upsell.html` | Suggested product section |
| `partials/block_cart_upsell_item.html` | Individual suggested product row |
| `configs/settings_schema.json` | Add Side Cart settings section |
| `css/input.css` or `sass/components/_sidecart.scss` | Side cart styling, depending on theme stack |

**Important Spark constraints:**
- No non-ASCII characters in JS files (platform processes through DTL engine)
- All cart mutations require CSRF token (`X-CSRFToken` header from `csrftoken` cookie)
- Cart ID stored in both `sessionStorage` and cookie for cross-tab persistence — stale IDs (post-checkout, expiry) must be discarded and recovered via `createCart`, never retried
- Use `Intl.NumberFormat` for client-side currency formatting (matches browser locale)
- Only push changed files with ntk, never the entire theme

---
