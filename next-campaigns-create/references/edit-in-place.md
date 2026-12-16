# next-campaigns-create: change a campaign in place (Phase 7)

Companion to `SKILL.md`. Load this file when editing a campaign this skill created (`edit` / `--undo`). Paths below (`references/...`, `scripts/...`) are relative to the skill directory.

## Phase 7: Change the campaign in place

Use this when the operator asks to change a campaign this skill created and the
run directory is on hand: the plan and the `run-manifest.json` that `apply`
wrote. Plan the request as an edit first. When the engine refuses the change,
tell the operator which field forced it and take it to the update path (U3)
instead; offer teardown only when that refuses too. Teardown mints a new
campaign id and api_key and removes every offer on the campaign, including ones
the operator added in the dashboard, so it is never the first answer.

`edit` refuses a manifest with `origin: "adopted"`, because it proves a change
against the plan's landed prices and an adopted plan has none. Without that
run's plan and manifest there is nothing to edit from either: adopt the campaign
and use the update path.

What an edit can change, one operation each in an edit file:

| The operator asks to | Operation | Fields |
|---|---|---|
| change a package price | `set_package_price` | `package_keys`, `price` |
| change an offer's percentage or its price rounding | `set_offer_benefit` | `offer_key`, `value`, `price_rounding` |
| change the quantity an offer starts at, or between `any` and `count` | `set_offer_condition` | `offer_key`, `type`, `value` |
| change which packages an offer covers | `set_offer_scope` | `offer_key`, `package_keys` |
| pause or resume an offer | `set_offer_available` | `offer_key`, `available` |
| add an offer | `add_offer` | `offer` (shaped like a plan offer), optional `available` (sent on the create) |

What it cannot change. Each is refused with `cannot be edited in place: <field>`.
Most of these are the update path's business (U3), and the rest need teardown and
recreate or the dashboard:

- The campaign's currency. Immutable once the campaign exists; teardown.
- The campaign's language or gateway group, and its name, payment methods,
  express methods, shipping countries, statement descriptor and PayPal account
  id. Update path.
- The product or variant behind a package. Teardown.
- A package image. Update path, as a PUT op in the change set.
- An offer's type, its voucher code, its benefit type, and `all_packages`.
  Teardown, except that the update path can delete the offer and create a
  replacement.
- A shipping method's price. Update path.
- A price in an additional currency, and adding or removing a currency. Update
  path (`prices.<code>` and `campaign.additional_currencies`). `set_package_price`
  changes the campaign currency's price only; each fixed currency keeps its
  price, and its landed rows still have to be computable after the edit.
- Adding or removing a package or a shipping method. Update path.
- Deleting anything. An offer is paused, never deleted; the update path deletes
  under `--allow-delete`, and teardown removes the whole run.
- The percentage or condition of a buy-X-get-Y offer: both come from its paid
  and free quantities.

Three shapes are also refused, because the plan's landed prices could not
describe them. Each needs a fresh `recommend`, which means teardown and
recreate:

- Packages that share a landed row repriced to different prices. Reprice every
  variant of the product together.
- An offer scope that covers some of a row's packages and not others.
- Two live offers on the same packages at the same percentage.
- An upsell voucher whose new scope or condition would stop it applying to its
  own upsell row.

Write the edit file next to the plan as `campaign-edit.json`. This one doubles
the hero price and resets a four-tier ladder:

```json
{"operations": [
  {"op": "set_package_price", "package_keys": ["hero-23", "hero-24"], "price": "99.98"},
  {"op": "set_offer_benefit", "offer_key": "tier-1", "value": "50"},
  {"op": "set_offer_benefit", "offer_key": "tier-2", "value": "55"},
  {"op": "set_offer_benefit", "offer_key": "tier-3", "value": "60"},
  {"op": "set_offer_benefit", "offer_key": "tier-4", "value": "65"}
]}
```

Package and offer keys are the ones in the plan. Run `verify` first, so the
totals before the change are on record, then preview:

```bash
bash <skill-dir>/next-campaigns-create.sh edit \
  --manifest ./next-campaigns-create-runs/<subdomain>/run-manifest.json \
  --plan ./next-campaigns-create-runs/<subdomain>/campaign-plan.json \
  --changes ./next-campaigns-create-runs/<subdomain>/campaign-edit.json
```

The preview reads the campaign and every object it will change, writes nothing,
and exits 2. It prints each field as old value and new value, the landed prices
before and after for every row, the exact requests, any live offer this run does
not own, and an `Edit SHA-256`. Check it against `references/invariants.md`, then read
all of it to the operator. This is the gate,
and it needs two answers. Ask with `AskUserQuestion`:

> This changes campaign {id} on {subdomain} in place: {each field, old to new}.
> Landed prices move like this: {each row that changes, before and after}.
> {Offers this run does not own, if any: they are left exactly as they are.}
> Nothing is deleted and the campaign keeps its id and api_key.
>
> Is a funnel sending shoppers to this campaign right now?
>
> - A) Apply it, and no funnel is live on it yet
> - B) Apply it, and yes, shoppers are reaching it now (they see the new prices
>   the moment each request lands)
> - C) Change something first
> - D) Do not apply

On A or B, pass the hash the preview printed and the operator's answer:

```bash
bash <skill-dir>/next-campaigns-create.sh edit \
  --manifest ./next-campaigns-create-runs/<subdomain>/run-manifest.json \
  --plan ./next-campaigns-create-runs/<subdomain>/campaign-plan.json \
  --changes ./next-campaigns-create-runs/<subdomain>/campaign-edit.json \
  --yes --edit-sha256 <edit-sha256> --live-traffic <yes|no>
```

The hash covers the plan, the edit file and what the store held when the preview
read it. If any of those moved, the run prints a new preview and exits 2: show
the operator the new one and ask again. Never reuse a hash from an earlier
preview.

What the engine does, in order:

1. Checks the manifest belongs to this plan and store, that teardown has not
   touched the run, and that the live campaign is the one this run created.
2. Reads back every object it will change and checks its identity, as teardown
   does. An object the manifest does not record is refused. A live value that
   differs from the plan (someone changed it in the dashboard) is refused too.
3. Saves each object's before-image to `edit-<n>-receipt.json` next to the
   manifest, then journals the edit in the manifest, before the first write.
4. Sends one request per object. It re-reads the object just before the write
   and stops if it changed, and reads it again after and stops if the result is
   not what was intended. An answer of 200 is not taken as proof. A write is
   never retried.
5. Rewrites `campaign-plan.json` with the new values and recomputed landed
   prices, and records the new plan hash in the manifest, so `verify`, `--resume`
   and `teardown` work against the edited campaign.

`add_offer` sends the offer's `available` on its POST, so an offer added with
`"available": false` is created switched off. The preview lists it under
`Offers added`, marked `created switched off`, followed by the line
`then GET to prove available=false; PATCH {"available": false} only if the store ignored it on create`.
That PATCH is the same backstop `apply` uses (Phase 5), with the same
`ignored available=false on create` warning; if it fails, the edit stops naming
the offer as LIVE and re-running the same edit tries the pause again. An added
offer without `available`, or with `true`, is live from its POST.

Pausing a voucher a landed row depends on (an upsell voucher) is an ordinary
`set_offer_available`: its row keeps its offer and is priced at the package
price until it is resumed. Pausing or resuming any offer recomputes the landed
rows the same way the plan gate does.

To resume a campaign created with offers switched off, send one
`set_offer_available` with `available: true` per offer, all in one edit file or
one edit at a time:

```json
{"operations": [
  {"op": "set_offer_available", "offer_key": "tier-1", "available": true},
  {"op": "set_offer_available", "offer_key": "tier-2", "available": true},
  {"op": "set_offer_available", "offer_key": "tier-3", "available": true},
  {"op": "set_offer_available", "offer_key": "exit-pop", "available": true},
  {"op": "set_offer_available", "offer_key": "free-shipping", "available": true}
]}
```

Use the offer keys the plan holds; the ones above are what `recommend` names a
quantity campaign's tiers, exit voucher and free-shipping offer. The preview shows the landed rows moving from the package price to the
discounted price. Each offer goes live as soon as its PATCH lands, so the
live-traffic question matters here.

Then run `verify` again (Phase 6) and report it. If the campaign carries an offer
this run does not own, `verify` still fails on `campaign offers match the plan`,
exactly as it did before the edit: it cannot attribute cart totals to the plan
while that offer is live. The report says so and shows the fields this run owns
separately. In that case the edit's own read-back of each object is the proof
that the change landed, and the operator checks the cart totals by hand.

**If it stops partway.** Nothing is retried on its own. The manifest records how
far the edit got, and `verify`, `apply --resume`, `diff` and `update` all refuse
until it is settled, each saying "an in-place edit of this run is unfinished".
Give the operator both ways out:

- Finish it: run the same `edit` command again. It prints the progress and the
  edit's hash, and continues with `--yes --edit-sha256 <that hash>`. Each object
  is classified by what the store shows: the intended result is done, the saved
  before-image is written, anything else stops.
- Roll it back: `edit --undo <dir>/edit-<n>-receipt.json`, previewed and gated the
  same way. It restores only what the edit wrote and leaves alone anything it
  never reached.

`teardown` still works while an edit is unfinished. It reads the receipt to
identify an offer the edit created, and accepts whichever of the three plan
hashes an interrupted edit may have left on disk.

**Undo.** After a finished edit:

```bash
bash <skill-dir>/next-campaigns-create.sh edit \
  --manifest ./next-campaigns-create-runs/<subdomain>/run-manifest.json \
  --plan ./next-campaigns-create-runs/<subdomain>/campaign-plan.json \
  --undo ./next-campaigns-create-runs/<subdomain>/edit-<n>-receipt.json
```

It previews the reverse change and takes the same approval: ask the operator the
same question, then run it again with the hash that preview printed.

```bash
bash <skill-dir>/next-campaigns-create.sh edit \
  --manifest ./next-campaigns-create-runs/<subdomain>/run-manifest.json \
  --plan ./next-campaigns-create-runs/<subdomain>/campaign-plan.json \
  --undo ./next-campaigns-create-runs/<subdomain>/edit-<n>-receipt.json \
  --yes --edit-sha256 <edit-sha256> --live-traffic <yes|no>
```

Fields go back to their saved values. An offer the edit added is paused and kept, because edit
never deletes; `teardown` removes it with everything else. Undo works backwards
from the most recent edit.

---
