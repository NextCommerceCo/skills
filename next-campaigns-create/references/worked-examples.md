# Worked examples

Numbers use the Photo Bracelet fixture: anchor **49.95**, no `price_rounding`.
`landed_unit` subtracts a per-unit discount rounded up to the cent, as the cart
engine does (89.99 at 33.34% off is a 30.01 discount). These
are the forecasts `recommend` prints; `verify` confirms them against
`carts/calculate`.

Quantity Buy 1/2/3 is unchanged. Buy-X-get-Y and gift-with-purchase are
labeled approximations inside the existing percentage fields. See
[offer-doctrine.md](offer-doctrine.md).

## 1. Quantity Buy 1/2/3 (50 / 55 / 60)

`--offer-type quantity --ctc low --anchor-price 49.95 --tiers 50,55,60`

The doctrine's [standard tiers](offer-doctrine.md#standard-tiers), priced on
this fixture:

| Offer | Qty | % | Unit | Total |
|---|---|---|---|---|
| Buy 1 | 1 | 50 | 24.97 | 24.97 |
| Buy 2 | 2 | 55 | 22.47 | 44.94 |
| Buy 3 | 3 | 60 | 19.98 | 59.94 |

Buy 1: 50% of 49.95 is 24.975, rounds to 24.98 off, unit **24.97**.
Buy 2: 55% of 49.95 is 27.4725 → 27.48 off (rounded up), unit **22.47**, total 44.94.
Buy 3: 60% of 49.95 is 29.97 off, unit **19.98**, total 59.94.

Locked by `Recommendation.test_low_ctc_multi_variant`.

## 2. Buy 2 get 1 free (~33.33% at count 3)

`--offer-type bxgy --paid-qty 2 --free-qty 1 --ctc low --anchor-price 49.95`

Encoded as one automatic offer: `count = 3`, `package_percentage = 33.33`.
At exactly three equal-priced units the payable matches paying for two. That
holds for this anchor with `price_rounding` unset; leaving rounding off does not
guarantee it in general (at 59.99 the same offer lands at 119.97, not 119.98).
With `--rounding 0.95` this example lands at 33.95 a unit, 101.85 for three.

| Row | Qty | % | Unit | Full retail | Payable | vs true repeating BOGO |
|---|---|---|---|---|---|---|
| Buy 1 at list | 1 | 0 | 49.95 | 49.95 | 49.95 | n/a (count 3 not met) |
| Buy 2 get 1 free | 3 | 33.33 | 33.30 | 149.85 | 99.90 | 99.90 (one deal) |
| Qty 4 (engine; not true repeat) | 4 | 33.33 | 33.30 | 199.80 | 133.20 | 149.85 (one deal + one leftover at list) |

33.33% of 49.95 is 16.648335 → 16.65 off, unit **33.30**. Three units 99.90.
Four units still get 33.33% off all four (133.20), not one free-unit deal plus
a leftover at 49.95 (149.85). The engine cannot encode true repeating BOGO.

Buy 1 get 1 (50% at count 2) on the same anchor: unit 24.97, two-unit total
**49.94** versus paying for one at 49.95. That one-cent gap is the same
rounding as quantity Buy 1, not a second encoding.

## 3. Buy 3 get 2 free (40% at count 5)

`--offer-type bxgy --paid-qty 3 --free-qty 2 --ctc low --anchor-price 49.95`

| Row | Qty | % | Unit | Full retail | Payable |
|---|---|---|---|---|---|
| Buy 1 at list | 1 | 0 | 49.95 | 49.95 | 49.95 |
| Buy 3 get 2 free | 5 | 40 | 29.97 | 249.75 | 149.85 |
| Qty 6 (engine; not true repeat) | 6 | 40 | 29.97 | 299.70 | 179.82 |

40% of 49.95 is 19.98 off, unit **29.97**. Five units 149.85, which matches
paying for three. Qty 6 still gets 40% off all six (179.82), not one deal of
five plus one leftover at list (199.80).

### Mixed-price divergence (not cheapest-free)

`recommend` prices every hero variant at one anchor, so mixed catalogue
prices do not appear in the landed table. The engine still applies the same
percentage to every matching unit.

If a count-3 cart held two units at 49.95 and one at 24.95, buy 2 get 1 at
33.33% would charge:

| Unit list | 33.33% off (this encode) | Cheapest-free (not available) |
|---|---|---|
| 49.95 | 33.30 | 49.95 (paid) |
| 49.95 | 33.30 | 49.95 (paid) |
| 24.95 | 16.63 | 0.00 (free) |
| **Payable** | **83.23** | **99.90** |

Proportional-off-all saves 41.62. Cheapest-free would save 24.95. The
Campaigns App has no cheapest/most-expensive selector, so the skill cannot
promise the right-hand column.

## 4. Gift with purchase

`--offer-type gwp --ctc high --anchor-price 49.95 --gift 7:24.95`

Hero packages stay at 49.95 with no quantity-tier percentages. Gift variant 7
is a separate package at 24.95. One automatic offer, `gift-free`, is 100%
`package_percentage` with `condition: any`, scoped **only** to that gift
package, and with `price_rounding` omitted.

| Row | Package | Qty | % | Unit | Total |
|---|---|---|---|---|---|
| Buy 1 | hero | 1 | 0 | 49.95 | 49.95 |
| Gift Memorial Ornament | gift-7 | 1 | 100 | 0.00 | 0.00 |

The table assumes `gift-free` is active. If it is paused or missing,
the shopper could pay 24.95. Keep the gift out of the cart and promotional
copy until the offer is active and the gift line is verified at zero in
each target currency. Then use `"noSlot": true` for automatic addition or
show a visible choice for customer selection.

The active offer also discounts a gift-only cart, which still pays shipping.
The page must enforce eligibility and add or remove the gift. The Offers API
checks neither minimum spend nor hero quantity for this offer.

`--offer-type quantity --gift 7:24.95` keeps the Buy 1/2/3 ladder on the
hero and adds the same gift composition. The 100% gift offer does not compete
with the hero percentages because they name different package keys.

## 5. Upsells: one voucher per product, package reuse

`--hero 10 --ctc high --anchor-price 189.95 --upsell 16:39.95:50 --upsell 17:39.95:50`

Both Music Photo Magnet variants land under one voucher, `Music Photo Magnet -
50%`, code `PHOTOMAGNET50`, scoped to `upsell-16` and `upsell-17`. There is
one landed row per variant, both pointing at that voucher, so `verify` prices
each variant with the code in upsell mode.

| Row | Package | % | Unit |
|---|---|---|---|
| Upsell Music Photo Magnet - 4 in - 50% (upsell-16) | upsell-16 | 50 | 19.97 |
| Upsell Music Photo Magnet - 6 in - 50% (upsell-17) | upsell-17 | 50 | 19.97 |

50% of 39.95 is 19.975, which rounds to 19.98 off, so the unit is **19.97**.

`--hero 22 --ctc low --anchor-price 49.95 --upsell 23:49.95:50` is the hero
product as its own upsell. Variant 23 is already `hero-23` at 49.95, so no
second package is created: voucher `BRACELET50` is scoped to `hero-23`. In
upsell mode the cart is 24.97. Entered at checkout the code stacks on the Buy 1
tier, 24.97 then 50% again, landing at 12.48. The plan's handoff says so, and the
funnel never shows that code on the checkout page. An upsell price other than
49.95 is refused, because there is one one-time package per variant. For example
`--upsell 23:39.95:50` asks for 19.97, and the error suggests
`--upsell 23:49.95:60`, which lands at 19.98 on the existing package.

## 6. Create with offers switched off

`--offer-type quantity --ctc low --anchor-price 49.95 --shipping standard:6.95 --free-shipping-min-qty 2 --offers-available false`

The operator asked for the campaign to be set up with "all offers disabled".
`recommend` emits the same five offers as an enabled campaign and stamps
`"available": false` on each. `plan` marks every one:

| Offer key | Type | What it does once resumed | Marker |
|---|---|---|---|
| `tier-1` | offer | Buy 1, 50% | `SWITCHED OFF (created with available=false)` |
| `tier-2` | offer | Buy 2, 55% | same |
| `tier-3` | offer | Buy 3, 60% | same |
| `exit-pop` | voucher | `BRACELET10`, a further 10% | same |
| `free-shipping` | offer | free shipping from 2 hero units | same |

The landed table is what the cart charges while the offers are off, so every
row is at the package price and pays shipping:

| Row | Qty | % | Unit | Total | Shipping |
|---|---|---|---|---|---|
| Buy 1 | 1 | 0 | 49.95 | 49.95 | 6.95 |
| Buy 2 | 2 | 0 | 49.95 | 99.90 | 6.95 |
| Buy 3 | 3 | 0 | 49.95 | 149.85 | 6.95 |

The second table, `Landed prices once the offers are resumed:`, is the same
campaign with every offer on. It matches example 1, plus free shipping from 2
units:

| Row | Qty | % | Unit | Total | Shipping |
|---|---|---|---|---|---|
| Buy 1 | 1 | 50 | 24.97 | 24.97 | 6.95 |
| Buy 2 | 2 | 55 | 22.47 | 44.94 | free |
| Buy 3 | 3 | 60 | 19.98 | 59.94 | free |

`plan` then prints
`5 of 5 offers are created switched off; resume with: edit set_offer_available`.
Each offer request carries the flag, for example:

```text
POST /api/admin/campaigns/{campaign_id}/offers/
{"name": "Photo Bracelet - Buy 1 - 50%", "offer_type": "offer",
 "condition": {"type": "count", "all_packages": false,
               "package_ids": ["<hero-23>", "<hero-24>", "<hero-25>", "<hero-26>"], "value": 1},
 "benefit": {"type": "package_percentage", "value": "50.00"},
 "available": false}
```

Leave out `--offers-available` (the operator said "ready to go", or nothing)
and the same request has no `available` key, so the API creates the offer
enabled. `--offers-available true` writes `"available": true` instead, which
means the same thing.

After `apply`, the campaign exists and its api_key works; only the discounts
are off. `verify` proves each offer reads back `available: false` and that
the checkout carts total at the package price. It sends no case with
`BRACELET10`, because how the cart treats a paused code has never been
observed. To resume, write one operation per offer:

```json
{"operations": [
  {"op": "set_offer_available", "offer_key": "tier-1", "available": true},
  {"op": "set_offer_available", "offer_key": "tier-2", "available": true},
  {"op": "set_offer_available", "offer_key": "tier-3", "available": true},
  {"op": "set_offer_available", "offer_key": "exit-pop", "available": true},
  {"op": "set_offer_available", "offer_key": "free-shipping", "available": true}
]}
```

Preview and approve it with [`edit`](edit-in-place.md), then run `verify` again.
That second run prices the discounted totals in the second table and the exit
voucher.

### Some offers off: hand edit and `reland`

The operator wants the campaign ready to go except that Buy 3 and the exit
discount should not be available yet. Run `recommend` without
`--offers-available`, then in `campaign-plan.json` (before `apply`, while no
`run-manifest.json` exists) add `"available": false` to the `tier-3` and
`exit-pop` offers. `plan` now warns:

```text
WARNING: the plan switches offer(s) ['tier-3', 'exit-pop'] off but its landed prices still describe them as live; run `reland --plan <file>` (or recommend --offers-available false) and approve the new hash
```

`apply` refuses the plan in that state. Recompute the rows:

```bash
bash <skill-dir>/next-campaigns-create.sh reland \
  --plan ./next-campaigns-create-runs/<subdomain>/campaign-plan.json
```

`reland` rewrites the plan and prints it with a new SHA-256:

| Row | Live now | Once resumed |
|---|---|---|
| Buy 1 | 50%, 24.97 | 50%, 24.97 |
| Buy 2 | 55%, 44.94, ships free | 55%, 44.94, ships free |
| Buy 3 | 55%, 67.41, ships free | 60%, 59.94, ships free |

Buy 3 does not fall to the package price. With `tier-3` off, the best live
offer for 3 units is `tier-2`, whose condition (2 or more) 3 units still meet,
so the row lands at 55%: 22.47 a unit, 67.41 in all. Tell the operator that
before approving; switching off one tier is not the same as removing that
quantity's discount. Approve the hash `reland` printed. After `apply`, resume
the two offers with `set_offer_available`; `reland` refuses once a manifest
sits beside the plan.

## Clone preview and interrupted copy

This example is synthetic. Preview a copy of campaign 42 on `example-store`:

```bash
bash <skill-dir>/next-campaigns-create.sh clone --store example-store --source 42 \
  --name 'Autumn copy' --out /tmp/example-campaign-clone
```

The preview contains the source settings and every copied resource row. For
example, package 8 can retain a campaign-currency price of `19.95`, shipping
method 3 can retain code `standard` and price `4.95`, and offer 6 can retain
voucher `EXAMPLE10`, a count condition of 1 and package scope `[8]`. An unavailable
nonremoved offer is included. The intended writes are:

```text
POST /api/admin/campaigns/42/clone/     body: none
PATCH /api/admin/campaigns/{new_id}/   body: {"name": "Autumn copy"}
```

The server first names the copy after the source with `-COPY` appended. Review
the whole preview, then use its actual hash:

```bash
bash <skill-dir>/next-campaigns-create.sh clone --store example-store --source 42 \
  --name 'Autumn copy' --out /tmp/example-campaign-clone \
  --yes --clone-sha256 '<hash from this preview>'
```

An abbreviated manifest after a successful clone might contain the following.
The omitted approval document and hash must remain intact in a real run; this
excerpt cannot be used as a resume manifest.

```json
{
  "kind": "clone",
  "plan_sha256": null,
  "source_campaign_id": 42,
  "source_name": "Autumn",
  "clone_sha256": "<redacted approval hash>",
  "clone_approval": "<omitted secret-free approval document>",
  "campaign": {
    "id": 81,
    "name": "Autumn copy",
    "status": "created",
    "created_at": "2026-10-08T03:00:01Z",
    "api_key": "<REDACTED>"
  },
  "clone_request": {
    "status": "confirmed",
    "attempted_at": "2026-10-08T03:00:00Z",
    "attempt_deadline": "2026-10-08T03:01:30Z",
    "preexisting_ids": [],
    "resolved_at": "2026-10-08T03:00:02Z"
  },
  "rename": {"status": "done", "name": "Autumn copy"},
  "inventory_complete": true,
  "parity": {"status": "match", "details": []}
}
```

If the POST response is lost, the journal stays uncertain. Resume the same run:

```bash
bash <skill-dir>/next-campaigns-create.sh clone --store example-store --source 42 \
  --name 'Autumn copy' --resume /tmp/example-campaign-clone/run-manifest.json \
  --yes --clone-sha256 '<original approved hash>'
```

The tool never sends another clone POST. It can adopt one matching copy created
within the original attempt window after excluding preexisting IDs. Zero or
multiple candidates require manual resolution. Waiting longer does not extend
the deadline, and an identical copy made by someone else inside the window is
still an ownership risk. Check the store's deployment if the approved POST
returns 404 or 405; this example does not establish endpoint availability.

```bash
bash <skill-dir>/next-campaigns-create.sh verify \
  --manifest /tmp/example-campaign-clone/run-manifest.json
bash <skill-dir>/next-campaigns-create.sh teardown \
  --manifest /tmp/example-campaign-clone/run-manifest.json --yes
```

These commands omit `--plan`. Verification checks the immutable source snapshot,
reports later source drift separately and skips cart pricing. Teardown owns only
the destination and can clean it up even if parity failed or inventory initially
could not be read. Make in-place changes to a clone in the dashboard.
