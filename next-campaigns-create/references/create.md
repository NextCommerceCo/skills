# Create a campaign

Use this guide for a new campaign. Start with [store access](../SKILL.md#phase-1-store-access).
If the operator wants a copy or a change to an existing campaign, return to
[Reference Routing](../SKILL.md#reference-routing).

## Phase 2. Discover

With approval for store reads, confirm the subdomain. A public store check
that returns anything other than 200 needs operator confirmation. Use a new,
private run directory for this campaign, including a second campaign on
the same store. Substitute its path for `<dir>` throughout.

```bash
bash <skill-dir>/next-campaigns-create.sh discover --store <subdomain> --out <dir>
```

Discovery reads the store settings first, then gateway groups, shipping
methods, products, campaigns, offer support and metadata. Show the hero
product candidates with variant IDs and prices, gateway groups, shipping
methods and existing campaign names from `discovery.json`. Check whether
the intended campaign already exists before proposing a new one.

### Resolve metadata blockers

The 11 [metadata definitions](offer-doctrine.md#metadata-definitions) make
campaign attribution filterable and exportable in the dashboard. Orders can
still go through without them. The plan blocks until the audit succeeds.

| Discovery result | Action |
|---|---|
| `metadata_missing` | List the missing keys, count and store. Explain that all campaigns share them. Ask separately whether to create just those definitions. Stop if declined. |
| `metadata_conflicts` | The operator must resolve keys defined on the wrong object under Settings → Metadata. Never change an existing definition. |
| `metadata_checked` false or `metadata_error` | For 401/403 check the store key and `metadata:read`. Report 404/405 as unavailable. Do not bypass the audit. |

Omit `--apply` for a read-only metadata report. Only after explicit approval,
use `metadata:write` to create the missing definitions.

```bash
bash <skill-dir>/next-campaigns-create.sh metadata --store <subdomain> --apply
```

Repeat discovery after any correction. `recommend` carries blockers from
the saved discovery into the plan.

## Phase 3. Gather inputs

Read [offer rules](offer-doctrine.md) before recommending a structure. Start
with the offer type and ask only for decisions the operator hasn't supplied.
Use `AskUserQuestion` or the available equivalent. Get the cost-to-consumer
judgment (`--ctc low` or `high`) and `--anchor-price` directly from the
operator. A catalog price may already include a discount.

| Type | Inputs and decisions |
|---|---|
| Quantity, the default | Low CTC uses Buy 1/2/3 tiers. Override `--tiers` only on request. High CTC sells one at the anchor. Add `--gift` for a separate gift. |
| Buy X get Y | Low CTC only. Use `--offer-type bxgy --paid-qty X --free-qty Y` with positive whole numbers. No `--tiers`. Show the actual total and [limits](offer-doctrine.md#buy-x-get-y-approximation) before approval. A percentage approximates paying for X, selects no free unit and does not repeat per set. Use a gift for a different product. |
| Gift with purchase | `--offer-type gwp --gift <variant_id>:<price>[:<qty>]` for a gift without tiers. For a gift with tiers or BXGY, add `--gift` to that type instead. Ask for price and `--gift-mode auto` or `select`. The page must manage the gift. |

Keep gifts on distinct packages. Explain their eligibility limits, including
the risk of a gift-only cart. No per-customer limits or date ranges are
available as offer fields.

### Hero product and purchase terms

Choose `--hero <product_id>` from discovery. By default `recommend` packages
every purchasable variant, even ones with subscription titles. Inspect option
titles, especially on Shop Sync stores. A subscription variant can have no
NEXT renewal price and still start a subscription in Shopify.

For a mixed catalog, confirm the one-time variants with the operator and pass
`--hero-variants <id>,<id>`. Use only distinct, purchasable variants of the
hero product. Do not trim the generated plan by removing hero packages.
The selection determines package scope, tiers, exit, free shipping, BXGY and
cart cases. A left-out one-time variant can serve another role.

`recommend` builds one-time packages only. Never use subscription variants
as bumps, gifts or upsells. For recurring sales, confirm the renewal price,
interval and count and add those packages to the unbound plan explicitly.
Use the [plan schema](admin-api-contract.md#campaign-planjson) and revalidate.
Keep a single package per variant and set of terms.

### Markets and shipping

- Choose `--name` (normally the hero product, distinct from existing campaigns),
  `--currency`, `--language`, `--countries` and `--gateway-group`. The base
  currency is permanent. Check enabled payment and express methods. A card
  label alone proves no gateway is active. The group must list every currency
  and method. For an empty list ask the operator to configure an active
  gateway under Settings → Payments and repeat discovery.
- For `--additional-currencies EUR,GBP` use only enabled currencies other than
  the base. Re-run discovery after enabling a market. Ask how to price them.
  With forex, omit `--prices-file` and read the store's conversions back later.
  For fixed prices, provide every package and shipping method in every listed
  currency. Never infer these values. Disclose that multi-currency creation
  and verification have only been tested offline with this engine.
- Pass at least one `--shipping <code>:<price>[:<key>]` from discovery.
  For free shipping use either `--free-shipping` or `--free-shipping-min-qty N`
  with the operator's threshold. Both N and N−1 must occur in the landed
  rows. A single-unit plan cannot prove a threshold. Only hero units count.
- For different bundle charges, prefer a quantity threshold when it fits.
  A partial shipping offer needs manual proof because `verify` expects full
  shipping. Otherwise use distinct store codes with distinct keys. Set each
  affected row's `shipping_key` before review. Without it the first method
  applies. The page must send the corresponding campaign shipping ID.

For fixed prices use `--prices-file` with this shape.

```json
{
  "source": "Operator price list",
  "currencies": {
    "EUR": {
      "variants": {"501": 130, "502": 180},
      "packages": {"post-purchase-502": 174},
      "shipping": {"standard": 0}
    }
  }
}
```

Package keys override variant IDs. Shipping uses store codes. Match any
base-currency entry to the command. Unlisted currencies are ignored. Omit
extra fields and use whole numbers for currencies without minor units.

### Bumps and upsells

Ask whether a standing bump such as insurance is required. Confirm each
variant and price, plus the voucher percentage for discounted upsells.

| Placement | Flag | Scope |
|---|---|---|
| Checkout bump | `--bump <variant_id>:<price>` | Use a distinct variant outside the hero selection. A bump on a hero package would affect tiers. |
| Discounted upsell | `--upsell <variant_id>:<price>:<pct>` | Use 1–99%. Repeat for each variant of a product with the same percentage, grouped into one voucher. Reuse an existing package at its original price. The voucher can stack at checkout, so keep the code off checkout pages. |
| Full-price upsell | `--post-purchase <variant_id>:<price>` | Reuse a matching price if available. No voucher or shipping. Avoid a package already discounted by an upsell voucher. |

Resolve duplicate names, codes or packages by checking the grouping and
prices. Never split offers or rename packages to bypass a conflict.

### Rounding and availability

Always confirm price endings. Show the effect on the operator's anchor
using the [rounding rule](offer-doctrine.md#rounding-and-stacking).
For example, 50% off $59.99 gives $29.99 before an ending or $29.95 with
`--rounding 0.95`. Offer no rounding (omit the flag), .95, .97, .99 and
whole dollars (`0.00`). The same ending applies to all quantity, BXGY,
upsell and exit discounts. Gifts and free shipping are exempt. Warn that BXGY
totals can shift. If a rounded price reaches or exceeds the starting price,
including an exit discount stacked on a tier, ask for another ending, a
larger discount or no rounding.

| Requested offer state | Action |
|---|---|
| Draft, inactive or disabled | `--offers-available false` for every offer. If the store lacks offer creation, hand off disabled setup in the dashboard. |
| Ready or unspecified | Omit the flag. The API enables offers by default. State this during review. |
| Explicit `available: true` | `--offers-available true` |
| Only some off | Omit the flag and follow the `reland` step below. |
| Ambiguous | Ask which offers should be on. The campaign is reachable by its key even when all offers are off. |

## Phase 4. Recommend and review

Use the confirmed flags with this command. Run `recommend --help` for the
full list. Override the default exit voucher (`--exit`, `--exit-code`),
product code names (`--short-name <product_id>:<NAME>`), payment options
or statement descriptor only on request. A short name starts with a letter
and uses up to 12 uppercase letters or digits.

```bash
bash <skill-dir>/next-campaigns-create.sh recommend \
  --discovery <dir>/discovery.json --hero <product_id> \
  --ctc <low|high> --anchor-price <decimal> --shipping <code>:<price>
bash <skill-dir>/next-campaigns-create.sh plan --plan <dir>/campaign-plan.json --check-store
```

`recommend` writes beside discovery. Use a new `--out` directory if an
existing manifest owns that plan. `--check-store` checks the campaign name
against the store. Omit it for a local-only review and flag that lookup
as pending.

For selected offers off, set `"available": false` on those offers **before
any apply**, then run `reland --plan <dir>/campaign-plan.json` through the
launcher and review the new plan. Never reland an adopted or bound plan,
even if `apply --out` placed its manifest elsewhere. If this happened,
locate the `campaign-plan.before-reland-<hash>.json` backup matching the
manifest's full hash. After creation use `edit set_offer_available` for
an eligible run.

Stop on blockers. Fix the cause and regenerate the proposal. Before asking
for approval, check [invariants](invariants.md) and show the operator:

- The named store and campaign, ordered requests and counts, packages,
  shipping, offers, voucher codes, rationale and rounding.
- The actual landed prices, including shipping by variant mix or method,
  and fixed prices in every currency. Mark forex as pending read-back.
  Post-purchase rows carry no shipping.
- Each disabled offer and both price tables when present. Customers pay the
  first table until offers resume. Another enabled tier can still apply.

Ask whether to proceed exactly as shown, revise or stop. A revision requires
a new plan, SHA-256 and approval. The plan alone writes nothing to the store.
An earlier approval for metadata never authorizes campaign creation.

## Phase 5. Apply

Only after explicit approval, use the latest reviewed plan hash.

```bash
bash <skill-dir>/next-campaigns-create.sh apply \
  --plan <dir>/campaign-plan.json --yes --plan-sha256 <plan-sha256>
```

Track the resources as the engine journals their IDs in `run-manifest.json`.
It PATCHes fixed prices immediately after each package and shipping POST.
Forex may apply briefly. Disabled offers go out with `available: false`.
If a store ignored the field, report the brief exposure and the backstop
PATCH result. A failed pause can leave the offer **live**.

### Recovery and teardown

On failure consult [failure modes](failure-modes.md) and the manifest.
A nonzero exit can follow a completed campaign. Offers unavailable over the
API (404/405) and failed image overrides can require dashboard work even
when the rest succeeded. An extra product picked there can create an
unmanaged package. A rejected image is terminal. An uncertain image PUT or
pending currency PATCH can be resumed with the same plan.

For an interrupted creation, resolve the cause and ask whether to resume
or remove what this run created. To resume add
`--resume <dir>/run-manifest.json` to the original approved apply command.
Match a lost package response by variant, terms and exact name, allowing
only the expected variant suffix. A similar name or ambiguous result needs
operator reconciliation. Never replay a POST manually. An adopted run uses
[update recovery](update-recovery.md). A run touched by teardown can only
finish teardown, then start fresh in another directory.

Prefer edit or update for changes. Recreating changes the ID and key and
can remove dashboard additions. Before teardown, name the store, campaign,
dependent objects and any unmanaged changes. Get separate explicit approval.

```bash
bash <skill-dir>/next-campaigns-create.sh teardown \
  --manifest <dir>/run-manifest.json --plan <dir>/campaign-plan.json --yes
```

The engine compares the plan hash internally and checks each identity before
deleting, campaign last. Use [clone instructions](clone.md) for a copy.
Never tear down an adopted campaign.

## Phase 6. Check calculated prices

Return to [verify and hand off](../SKILL.md#phase-6-verify-and-hand-off).
Check tiers, mixed variants, gifts, exit and upsell vouchers. The engine
allows one cent per unit for rounding on cart totals. Before promoting or
adding a gift, verify the offer is enabled and the gift line is zero in
each target currency. Upsell calculations use `?upsell=true` without shipping.
Prove free shipping at the threshold without another qualifying offer and a
paid case just below. An unmanaged offer can hide a bad threshold.

For every currency confirm package and shipping prices, listing completeness
and the returned currency on each cart calculation. Upsells charge in the
first order's currency. A missing listing or fallback currency can conceal
a pricing error.

Check that paused offers read back as disabled and automatic discounts stay
off. Paused vouchers are not submitted. Verify again after resuming offers.
Report anything the engine could not prove, including missing cart cases.
