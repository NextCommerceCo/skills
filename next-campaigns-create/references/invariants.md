# next-campaigns-create: invariants

Companion to `SKILL.md`. These hold on every path. Load this file before asking
the operator to approve anything: the Phase 4 plan, an edit preview (Phase 7), a
change set (U4) or a clone preview. Check what you are about to show against it.

## Offer construction

The offer-construction rules are the ones in
[offer-doctrine.md](offer-doctrine.md), and they bind `recommend` and `apply`:
cost-to-consumer and the anchor price come from the operator, tiers are offers
on the hero packages and never quantity packages or `all_packages`, buy-X-get-Y
is a labeled percentage approximation, a gift's 100% offer is scoped only to the
gift packages without `price_rounding`, one upsell voucher per product and
percentage, and platform gaps (min-spend, a separate benefit package list, an
Offers API auto-add) are said in the handoff, never invented. Clone preserves
existing offer semantics, including `all_packages`.

Beside the doctrine:

- One package per variant and purchase terms (one-time, or each interval and
  interval count), and one campaign shipping method per store code (SKILL.md,
  Platform uniqueness rules).
- A full-price package sold after the order is `--post-purchase`, never a
  bump.
- Never infer a price in an additional currency. It comes from a prices file the
  operator supplies, or it is the store's forex price and the plan says so.
- An additional currency is priced on every package and shipping method or on
  none. Never send `recalculate_prices: true`.
- Never remove a currency from a campaign without telling the operator that it
  deletes that currency's prices everywhere, hand-set ones included.

## Ownership

- Never touch a campaign the run manifest does not own, under any flag. `adopt`
  is the only way ownership is taken, by campaign id, and only after the
  operator has confirmed the id, the name and the created_at of the campaign
  being adopted. Edit changes and teardown deletes only what this run created,
  after reading each object back and checking its identity. An offer the
  manifest does not record is listed to the operator and left alone.
- Never resolve a campaign by name without confirming its id. Campaign names are
  not unique on a store, and `adopt` takes an id for that reason.
- Offer an in-place edit before teardown for a field change on a campaign this
  skill created, and the update path for anything the edit ops do not cover.
  Offer teardown only when both refuse, and name the field.
- Never mutate the clone source. Clone creates a new destination campaign and
  the source id is refused as a delete or rename target.
- Never repeat an uncertain clone POST. Recovery requires a unique candidate
  within the saved attempt window and cannot prove request identity against
  another operator making an identical copy.
- Check live-store validation status before running mutating paths on a campaign
  that matters: see "Not yet verified against a live store" and "Read-only
  checks, 2026-10-08" in `admin-api-contract.md` (the single record of which
  paths have been run against live stores).
- Keep the entire run directory gitignored inside any repository (`run-manifest.json`
  is mode 600 and holds the campaign `api_key`).

## Gates and edits

- Never apply an edit without showing the operator its preview and asking
  whether shoppers are on the campaign. Never reuse an edit hash.
- Never retry an edit write, and never delete as part of an edit. An offer is
  paused.
- Keep every `edit-<n>-receipt.json`. It is the before-image an undo replays.
- Never edit `campaign-plan.json` in place by hand once a run manifest exists.
  It is hash-bound to the manifest and is the only record of the state a diff
  compares against. Operator edits go in a copy, by convention
  `campaign-plan.next.json`; `edit` and a completed `update` are the only things
  that rewrite the canonical plan, and both move the manifest's hash with it.
  Before `apply`, a hand edit of an offer's `available` is always followed by
  `reland --plan`, and the hash it prints is the one approved.
- Never run `update` with a change-set hash other than the one the latest `diff`
  printed, and never with a `--plan` other than the merged plan file that same
  diff wrote.
- Never pass `--allow-delete` or `--delete-changed` before the operator has
  seen the DELETE steps those flags approve, named one by one.
- Never delete a `.run.lock` without confirming with the operator that no
  command is running. The engine removes its own lock when it exits and never
  decides on its own that another process is gone.

## Offer availability

- Never create live an offer the plan marks off. A switched-off offer goes out
  with `available: false` on its POST; the PATCH after it is only a backstop
  for a store that ignored the field, never the way an offer is switched off.
- Campaign reachability and offer availability are separate facts. A campaign
  exists and answers its api_key whatever its offers say; never report a
  campaign as live, or its offers as on, without reading each offer's
  `available`.
- Landed prices always describe the cart as it is now. A switched-off offer's
  discount is not in them; the prices once resumed are a separate table, never
  the approved landed prices.

## Images, secrets and metadata

- Never PUT an image on a package the run manifest does not own, and never use
  the DELETE image route. Removing an image is a dashboard action; `diff` warns
  and sends nothing.
- Never put base64 in a plan. A package image is an https URL, and it should be a
  durable public one: whatever goes in `src` is printed at the gate and stored in
  the plan and the manifest.
- Never print or paste the store's Admin API token: it is a secret. The
  campaign `api_key` is the public Campaign Cart key and belongs in the funnel
  config; the engine still leaves it out of its printed output, so hand it over
  by pointing at the run manifest.
- A token that reached a chat or ticket is rotated after the work.
- Never edit an existing metadata definition. `metadata --apply` only creates
  missing ones.
