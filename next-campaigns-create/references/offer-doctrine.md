# Offer doctrine for Campaigns App campaigns

This is the reasoning the `recommend` subcommand encodes when it turns a store
snapshot into a campaign plan. The tool applies these rules; it does not make the
commercial calls behind them. Cost-to-consumer, the anchor price, any checkout
bumps and any post-purchase upsells are operator inputs, and the tool never infers
them from the catalogue or from a price.

## Cost-to-consumer decides the structure

Cost-to-consumer (CTC) is what the customer pays, not what the product costs to
make. A product that sells for $30 may cost a few dollars to manufacture; the
offer structure follows the $30.

Low CTC means the plan sells more units of the same product. Buying two or three
of a cheap item is normal behaviour, so the checkout offers Buy 1, Buy 2 and Buy 3
with escalating discounts. The plan creates one one-time package per variant and adds one
automatic tier offer per quantity.

High CTC means single-unit packages and no quantity tiers. A customer who has just
committed to an expensive purchase is unlikely to add a second unit of the same
thing on the checkout page. Order value comes from low-friction checkout bumps and
post-purchase upsells instead.

Bundling is also how a low-ticket product pays for its traffic. A single unit
often cannot carry a typical acquisition cost: as an illustration, a product that
sells for $30 cannot fund a $50 acquisition cost on one unit. Putting two units in
the first order, for example buy one and get the second at half price, lifts the
order value toward the acquisition cost. That works better than pushing the
acquisition cost down,
because a lower payout reduces what affiliates earn per click and they move their
traffic elsewhere.

## Standard tiers

The default tiers take a percentage off the anchor price:

| Tier | Discount off the anchor |
|---|---|
| Buy 1 | 50 percent |
| Buy 2 | 55 percent |
| Buy 3 | 60 percent |

Each tier's percentage comes off **every** in-scope unit at that count; it is
not "Nth unit free". Tiers are automatic offers on the one package per variant,
never a package per quantity (see [Naming and scoping](#naming-and-scoping)).

The falling unit price rewards the larger order, and the anchor makes the
multi-unit option read as the better deal. The anchor is supplied by the operator
and may differ from the catalogue price.

Launch for conversion rate first, then work on order value. If the offer does not
convert, it is very hard to make that up with upsells, and affiliates stop sending
traffic to an offer that earns them little per click. Launch lean with the simplest
offer that converts, then add bumps and upsells once traffic is flowing.

Quantity Buy 1/2/3 is one of three offer kinds `recommend` can emit. The others
are a labeled buy-X-get-Y approximation and a gift-with-purchase composition.
Ask which kind first; do not mix a Buy 1 percentage with a lower BXGY rate on
the same packages. Worked numbers are in [worked-examples.md](worked-examples.md).

## Buy-X-get-Y approximation

The Campaigns App has no free-unit benefit, no cheapest-free allocator, and no
repeat/once switch. Condition types are `any` or `count >= N`. Benefit types are
percentages only, and `package_percentage` discounts the same packages the
condition matches.

`recommend --offer-type bxgy` therefore encodes buy X get Y free as **one**
automatic offer:

- `condition.type: count`, `value: X + Y`
- `benefit.type: package_percentage`, `value: 100 × Y / (X + Y)` (two decimal
  places)
- scoped to the hero packages, same as a quantity tier

At exactly `X + Y` equal-priced units the total is close to paying for X, and
exact only for some anchors. The percentage is held to two decimals, the
discount is rounded up to the cent, and `price_rounding` moves the unit price, so the
landed total can differ: buy 2 get 1 at 59.99 lands at 119.97, not 119.98, and
at 49.95 with `0.95` rounding it lands at 101.85, not 99.90. The plan's landed
table and rationale state the real total. It is not Nth-unit-free: every matching unit gets that percentage, including mixed-price
variants. Which unit is "free" is not a merchant choice. Cheapest-free would
save `min(prices)`; this saves `% × sum(prices)`.

The offer does not repeat per extra qualifying set. Extra units above `X + Y`
still get the same percentage, because one automatic `package_percentage`
offer prices every in-scope unit. A true repeating BOGO cannot be encoded. A
second offer at count `X + Y + 1` would win, because the engine prefers the
offer with the bigger minimum quantity, and its percentage would then apply to
every unit in the cart. `recommend` adds a landed row at `X + Y + 1` so
the operator sees the over-discount before approving.

`--offer-type bxgy` cannot take `--tiers`. A Buy 1 percentage above the BXGY
rate on the same packages (for example Buy 1 at 50% plus buy 2 get 1 free at
33.33%) is a non-monotonic mix. The engine gives quantity 3 the BXGY rate, the
offer with the bigger minimum, while the skill's landed-price forecast assumes
the deepest matching percentage wins, so the plan would misstate the price.
The default encode is Buy 1 at list (no offer) plus the BXGY offer. A deeper percentage at a higher count
than `X + Y` is allowed if the operator hand-authors it; `recommend` will not
emit a non-monotonic mix.

Different product or variant as the free item is a platform gap: the API has
no separate benefit `package_ids`. Putting both SKUs in one scope discounts
the paid item too. Scoping only the gift makes the condition track gift
quantity. For a separate gift package use `--offer-type gwp` and follow the
[gift activation checks](#gift-with-purchase) before offering it for free.

`--ctc high` refuses BXGY. It is a quantity structure.

Customer copy: say "3 for the price of 2" or "buy 2 get 1 free" only when the
landed `X + Y` total equals X times the anchor. Otherwise quote the landed
total, never a free unit or a percentage the cart does not deliver. Never
promise one specific unit free. Strike-through
on every unit at the effective price, on one consolidated line, is what the cart
actually shows, never a $0 FREE line.

## Gift with purchase

There is no min-spend condition, no engine auto-add/remove, and no way to
discount the gift only after the hero qualifies.

`recommend --offer-type gwp` (or `--gift` on a quantity or BXGY plan) creates:

- a package with `role: gift` at the operator-supplied price (never inferred)
- one automatic offer `gift-free`: `package_percentage` `100.00`,
  `condition.type: any`, scoped **only** to the gift package keys, with
  `price_rounding` omitted even if `--rounding` is set (100% plus charm cents
  would land at 0.95, not free)

With `--offer-type gwp` the hero sells at the anchor as a single unit with no
quantity tiers, at either CTC. To keep quantity tiers beside a gift, use
`--offer-type quantity --gift ...`.

With the 100% offer enabled, the gift is free whenever it is in the cart.
If the offer is off or missing, the shopper can pay the package price.
Keep gift selection, automatic addition and free-gift copy off until the
offer is active and the gift line is verified at zero in each currency.
A gift-only cart with the offer active is free on the
line and still pays shipping, because free-shipping offers stay on the hero
keys. Qualification is cart composition, not hero quantity or spend.

Give the page builder the gift package IDs. For `--gift-mode auto` (default),
add the gift package as a bundle item
with `"noSlot": true`. `--gift-mode select` asks for a visible gift choice.
This skill does not write funnel markup. The SDK behaviour if a shopper
removes a `noSlot` item, and whether the engine would auto-remove an
unqualified gift, are unverified. The Offers API will not do either.

Out of stock: `discover` already surfaces `purchase_availability`; `recommend`
refuses an unavailable gift variant.

Min-spend GWP, "discount the gift when the hero qty/spend is met", and engine
auto-add/remove are platform follow-ups. How a 100%-off line appears on
orders, fulfilment and refunds versus a true free gift is unverified; do not
invent accounting rules.

Admin API "Gift cards" are stored-value cards. Spark/theme free-gift auto-add
is storefront Offers. Neither is Campaigns App.

## Exit-pop voucher

Every campaign gets an exit voucher, shown when the customer signals they are
leaving. It offers an extra 5 to 10 percent, 10 by default, with added urgency.
It is the last chance to save the order.

The exit voucher stacks on the offer-adjusted price, so an extra 10 percent is 10
percent off the price the customer is already looking at, at every quantity tier.
See [Rounding and stacking](#rounding-and-stacking) for the arithmetic.

## Checkout bumps

A checkout bump is an add-to-order item on the checkout page. It has to be a quick
yes that does not interrupt the main purchase.

Good bumps:

- shipping insurance, especially on high-ticket products
- an extended warranty
- a small accessory that complements the hero product

Bad bumps:

- anything expensive enough to make the customer reconsider the whole order
- anything that needs its own decision

If you confuse, you lose. A bump that makes the customer think adds friction to the
original purchase and costs conversion rate.

Some stores require a standing bump on every campaign, such as a shipping-insurance
product. That is the operator's call and is passed to `recommend` explicitly. The
tool never infers a bump from the catalogue.

## Post-purchase upsells

Upsells run after the first order is placed.

- Keep them low-ticket. The customer is in a buying frame of mind, but only for
  small additions. This holds for high-CTC campaigns too: the high price sits on
  the hero product, not in the upsell flow.
- Discount them with vouchers. Site offers do not fire post-purchase.
- Put the upsell most likely to be taken first, while buying momentum is highest.
- Stop at 5 or 6. Past that, take rates drop and an extra upsell tends to lower
  total upsell revenue.
- One voucher per upsell product and percentage. All variants of that product go
  under the one voucher, scoped to every variant package. Splitting variants
  into separate offers gives the customer different codes for the same upsell.
- The hero product itself is a common upsell ("add one more"). When the upsell
  price is the price its package already has, `recommend` reuses that package
  rather than creating a second package for the same variant and price. The
  cost: a voucher works on every page, so that upsell code also applies at
  checkout if a shopper enters it there, stacking on the tier price. The exit
  voucher already has the same exposure on the hero packages. The funnel must
  never show the upsell code on the checkout page. The upsell price comes from
  the voucher percentage off that package's price: there is one one-time package
  per variant, so a second one at a lower price is not an option.

## Offer types and where they work

The Campaigns App has two offer types, and they work on different pages:

| Type | Where it works | Triggered by | Use for |
|---|---|---|---|
| Site `offer` | Checkout page only | Automatically, by quantity conditions | Tiered quantity pricing on the main checkout |
| `voucher` (coupon) | Every page: checkout, upsell, downsell, exit pop | A code | Upsell discounts, the exit pop, any discount off the checkout page |

In the dashboard's offer editor these are the two **Type** choices, **Offer**
and **Code**.

Rules:

- Upsell page offers must be vouchers.
- Exit-pop offers should be vouchers. The exit pop applies the code itself.
- The checkout can use either type. Site offers are preferred for tiered quantity
  pricing because they apply on their own when the cart meets the condition.

Site offers silently do nothing on upsell pages. There is no error and no warning;
the discount just does not apply. This is the single most common offer setup
mistake.

Offers are applied campaign-wide by the offer engine. The engine evaluates every
offer against the cart by its type and condition, and an offer is not scoped to the
page it is attached to. Removing an automatic offer from a page therefore does not
stop it firing. To stop an automatic offer from overriding the tiers, convert it to
a voucher.

Voucher codes are case-insensitive in the SDK but stored as entered, so write them
in uppercase.

## Naming and scoping

Package names:

- A single-variant package is named with the bare product name, for example
  `Travel Mug`.
- A variant package is `{Product Name} - {Variant}`, for example
  `Travel Mug - Blue`. The API appends the variant title itself when it creates a
  variant package, so the plan sends the bare product name and records the variant
  title separately. Packages for one variant on different purchase terms need names
  a person can tell apart, for example `Travel Mug` and `Travel Mug Monthly`.
- The old `2x Product` convention for quantity packages is deprecated. Tier pricing
  is done with offers, never with a separate package per quantity.

Package reuse:

- One package per variant and purchase terms, and one campaign shipping method per
  store code. A variant may have a one-time package and one per subscription
  schedule. The skill refuses a second package for the same variant on the same
  terms and a second shipping method on the same code; how the platform enforces it is in
  [the Admin API contract](admin-api-contract.md#field-notes-and-live-gotchas). A
  different price for the same product or shipping method is an offer or
  voucher.
- An upsell of a variant that already has a one-time package reuses it, and its voucher
  percentage sets the upsell price.
- A bump must be a variant no other package uses. A bump line on a hero package
  would count toward the hero quantity tiers, and a second one-time package for the
  hero variant is not allowed.

Offer names:

| Offer | Name | Code |
|---|---|---|
| Checkout tier (site offer) | `{Product} - Buy {n} - {pct}%` | none |
| Buy-X-get-Y (site offer, labeled approximation) | `{Product} - Buy {x} get {y} free (~{pct}%)` | none |
| Gift free (site offer, gift packages only) | `{Product} - Gift free` | none |
| Upsell voucher (one per product and percentage, never per variant) | `{Product} - {pct}%` | `{SHORT NAME}{PCT}`, for example `ALWAYSNEAR57` |
| Exit voucher | `{Product} - Exit - {pct}%` | `--exit-code` when given, else `{SHORT NAME}{PCT}`, for example `ALWAYSNEAR10` |

Voucher codes:

- A code is `{SHORT NAME}{PCT}`, uppercase A-Z0-9 only.
- The short name is the product's distinctive words. `recommend` drops
  number-only words (catalogue numbers, years) and the generic nouns ORNAMENT(S), CHRISTMAS, XMAS and
  CALENDAR(S), then drops leading words until it is 12 characters or fewer (a
  single long word is cut at 12). Always Near Ornament is `ALWAYSNEAR`, Our
  Family Christmas Ornament is `OURFAMILY`, Snapshot Ornament is `SNAPSHOT`,
  American Legacy Coin Ornament is `LEGACYCOIN`.
- The percentage is the offer's discount as a whole number, rounded down: 57.5
  percent is `57`.
- Two products on the campaign that land on the same short name, or the same
  finished code, stop `recommend`. The operator picks a short name for one of
  them with `--short-name <product_id>:<NAME>`; the tool never adds a suffix on
  its own. A title made only of generic words and numbers stops the same way.
- `plan` shows every voucher code before approval, with its product, short name
  and source, so the operator can override it.
- A code is fixed when the voucher is created. Editing the offer's percentage
  later in the Campaigns App does not rename the code, so re-create or rename it
  there if the number must match. This rule applies to new campaigns only; it
  does not rename vouchers that already exist.

Scoping rules:

- Every site offer is scoped to the specific package ids it discounts, never to
  "all packages". On a checkout that carries more than one product, an offer on all
  packages discounts every package, accessories and bumps included. "All packages"
  also covers packages created later.
- Variants added to a campaign after an offer was configured are silently excluded
  from that offer. They get no discount and do not count toward its quantity
  condition, so a mixed cart can drop a tier. Add every variant to each offer's
  package list.
- A "Buy 1 at 50 percent" site offer with a minimum quantity of 1 makes the
  discounted price the effective base price. The package list price becomes the
  compare-at anchor, not the price anyone pays.
- Voucher display names are visible to the customer in the cart summary, and the
  Campaigns App requires them to be unique within a campaign. The names
  `recommend` generates are readable as they stand. If you rename one in the plan,
  keep it customer-facing and never use an internal code.
- Exit codes appear in a popup, so they must be short and easy to type. The
  generated `{SHORT NAME}{PCT}` code is meant for that; pass `--exit-code` only
  when the operator wants something else, such as `SAVE10`.

## Offer availability

Every offer has an `available` flag. `true` means it is enabled and fires when
the cart meets its condition (or, for a voucher, when its code is entered).
`false` means it is disabled: it exists, keeps its id, name and code, and gives
no discount. The create request may carry the flag; left out, the API creates
the offer enabled.

Creating an offer is not activating it. A campaign can be built in full, with
every package, shipping method and offer in place and every id handed to the
funnel, while its offers stay switched off until the merchant is ready. Build
it that way whenever the operator says the discounts should not run yet: "all
offers disabled", "don't make the discounts available yet", a draft, an
inactive or unpublished campaign, "not live yet".
`recommend --offers-available false` switches every offer off. When the
operator says it is ready to go, or says nothing about it, leave the flag out
and the offers are created enabled. When only some discounts should wait
("don't make the exit discount available yet"), switch those offers off in the
plan and reland it.
Never create an offer live and switch it off afterwards: shoppers can reach it
in between.

Campaign reachability and offer availability are different things. The
campaign exists, and its api_key works, from the moment it is created; this
skill models no campaign status and sets none. Offers are on or off one at a
time. A campaign that exists, or that a funnel already points at, says nothing
about its offers, so never assume they are all on.

Landed prices are the prices a shopper pays now. While an offer is off its
discount is not in them: its rows take the best offer still on, or the package
price when none is left, and shipping a switched-off free-shipping offer would
have covered is charged. Switching off one quantity tier therefore moves that
row to the tier below it, not to full price. The plan gate
shows a second table with the prices once the offers are resumed, so the
operator can approve both the switched-off campaign and the discounts it will
carry. Resuming is one `edit set_offer_available` per offer, and a fresh
`verify` after it is what proves the discounts.

## Rounding and stacking

The Cart API `calculate` call is the source of truth for what a cart costs. A
landed price computed locally is a forecast until `calculate` confirms it, which is
what `verify` does.

Unit-price rounding:

- Each unit's percentage discount rounds up to the cent before it is subtracted.
  `calculate` showed it on 2026-11-07, on offers with no `price_rounding`: 89.99 at
  33.34% off is a 30.01 discount (30.0027 unrounded) and a 59.98 unit, and at
  44.45% a 40.01 discount and a 49.98 unit. Rounding to the nearest cent would
  forecast 59.99 and 49.99.
- Every qualifying unit rounds to the same unit price, and units of one package
  stay consolidated on one line. A bundle total is always quantity times unit.
  Splitting a quantity across variants costs the same as one line of that quantity.
- Charm totals that do not divide evenly are unreachable. $149.99 on 5 units is
  impossible, only $149.95 or $150.00. $99.99 on 3 units works, at $33.33 a unit.
  Check promised price points against this before the plan is approved.
- The per-line discount amounts `calculate` returns can show odd cents, because
  the aggregate absorbs the rounding remainder. The unit price and the grand total
  are still exact.

The offer's `price_rounding` setting pins the cents of the discounted unit price.
It changes the target, not the line structure. The skill asks the operator for
it on every run ([rounding and availability](create.md#rounding-and-availability)). The engine treats an
omitted `--rounding` as no rounding. The API accepts these values:

- `null` (no rounding)
- `"0.00"`
- `"0.95"`
- `"0.97"`
- `"0.99"`

Stacking:

- The engine applies discounts in order: the offer first, then the voucher.
- A percentage voucher takes its percentage of the offer-adjusted price of the
  lines it targets. It does not use the retail base price, and it does not use the
  cart subtotal. Lines the voucher does not target, such as a shipping-insurance
  bump, add nothing to its base and are left alone by it.
- Stacking is multiplicative. A 50 percent offer plus a 50 percent voucher is 75
  percent off, not free.
- Two automatic offers of the same discount type never combine. One automatic
  `package_percentage` offer prices a line and applies to every in-scope unit.
  When several match, the engine picks the one with the bigger minimum
  quantity, then an exact-count condition, then the bigger percentage; a tie
  goes to the oldest offer. On a ladder where a higher count always carries a
  deeper percentage, that is also the highest matching percentage, which is
  what the skill's landed-price forecasts assume. That is why `recommend`
  refuses a 50% Buy 1 next to a 33.33% BOGO on the same packages. Automatic
  shipping offers follow the same rule: one applies. Codes stack on top of
  any of them.
- The voucher discount is computed per unit and rounded up to the cent, and the line
  total is quantity times that unit. A cart total can therefore differ from a
  literal percentage of the total by a few cents. That is expected.
- `verify` allows a tolerance of one cent per unit when it compares a forecast to
  `calculate`.

Engineering a voucher to a target price:

- Starting percentage:
  `voucher % = (offer-adjusted unit - target unit) ÷ offer-adjusted unit × 100`.
- This is a first guess, not a guarantee. The engine rounds the per-unit discount
  up to the cent, so the landed unit can sit a cent below the target.
- Worked example: an offer-adjusted unit of $45.53 and a target of $40.99 give
  `(45.53 - 40.99) ÷ 45.53 × 100 = 9.97…`, so 9.97 percent. Checked back through
  the rounding, 9.97 percent of $45.53 is $4.5393, which rounds up to $4.54 and
  lands at $40.99. A plain 10 percent is $4.553, which rounds up to $4.56 and lands
  at $40.97.
- `recommend` takes whole percentages in `[1, 99]` for quantity tiers, upsells
  and the exit voucher. Buy-X-get-Y is the exception: it emits the exact
  `100 × Y / (X + Y)` rate, which may be fractional (buy 2 get 1 is 33.33).
  A 100% package benefit is reserved for a gift-scoped offer; quantity `recommend`
  still refuses it. A fractional voucher still goes into the plan file by hand
  before the `plan` review, which gives it a new hash to approve.

On the Cart API `calculate` call the coupon field is `vouchers: [...]`. The fields
`coupon` and `coupons` are silently ignored: the call returns 200 with no voucher
applied, which is easy to misread as a code that does not work.

## Campaign settings

- Name: the hero product name.
- Currency: must match the target market, and it cannot be changed after the
  campaign is created. Pick it together with the payment gateway group. The group
  must list that currency and every payment method code the campaign enables; a
  group with no gateway for the currency leaves the campaign with no payment
  methods.
- Language: must match the audience.
- Packages: all packages for one hero product live under one campaign. Campaign
  analytics are tied to the campaign API key, so splitting a product's packages
  across campaigns splits its reporting.
- A different language is a different campaign. Additional currencies and shipping
  countries fit inside one campaign.

The API does not cover these, and they stay dashboard work:

- Allowed Domains, for both Development and Production
- PayPal account linking (the API takes a `paypal_account_id` only)
- Map Builder

## Metadata definitions

A store running the Campaigns App should carry 11 metadata definitions. Two are
`order` fields, `nc_campaign_id` and `nc_campaign_name`, stamped onto each order
by the flow from the Campaigns API to the Admin API. The other nine are
`attribution` fields attached by the Campaign Cart SDK.

The definitions are not a checkout requirement. Campaign Cart sends the
attribution values with the order payload whether or not they exist. The
definitions make those values first-class in the dashboard, where they can be
filtered, exported and reported on; without the two `order` definitions nobody
can see which campaign created an order. A missing definition is a reporting
gap, not a checkout blocker. `recommend` still blocks a plan until all 11 exist,
which is this tool's own readiness rule, not a platform one.

Definitions are set once per store, not per campaign; every campaign on the store
shares them. The `discover` subcommand audits them, and `metadata --apply` creates
the missing ones. Every definition is created with export enabled.

| Name | Object | Key | Type | Max length | Filter |
|---|---|---|---|---|---|
| Campaign ID | order | `nc_campaign_id` | text | 255 | yes |
| Campaign Name | order | `nc_campaign_name` | text | 255 | yes |
| Conversion Timestamp | attribution | `conversion_timestamp` | integer | none | no |
| Device | attribution | `device` | text | 500 | no |
| Device Type | attribution | `device_type` | text | 50 | yes |
| Domain | attribution | `domain` | text | 500 | no |
| Landing Page | attribution | `landing_page` | text | 1000 | no |
| Referrer | attribution | `referrer` | text | 2000 | no |
| SDK Version | attribution | `sdk_version` | text | 50 | no |
| Timestamp | attribution | `timestamp` | integer | none | no |
| User IP | attribution | `user_ip` | text | 100 | no |

API gotcha: creating a definition with the `X-29next-API-Version` header sent
returns 201, but the field is then invisible in the dashboard and in the versioned
GET. The engine sends the version header on GET and omits it on POST.

Metadata keys are unique per store, not per object. A key that is already defined
on a different object is a conflict: the tool reports it and never edits the
existing definition.

Permissions: `metadata:read` for the audit, `metadata:write` for creation.
