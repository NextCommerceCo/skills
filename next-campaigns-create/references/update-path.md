# Update an existing campaign

Follow [SKILL.md](../SKILL.md) for authorization, credentials, the launcher
and handoff. `adopt` and `diff` read the store and write local files. Only
`update` can change the store. Stop at the requested step. A request for a
preview does not authorize sending it.

Use `campaigns:read` for adoption, diff and campaign read-back. A store
write also needs `campaigns:write`. Reading the campaign's own shipping
methods needs no store-wide shipping permission. Both `adopt` and `diff`
need the Offers API. Stop if the store lacks it.

## This path or `edit`?

For a campaign this skill created, prefer [edit](edit-in-place.md) for a
package price, an offer's percentage, rounding, condition or scope, pausing
or resuming an offer, or adding one offer. It recomputes landed prices and
supports undo. Use U1–U6 for adopted campaigns, changed settings, shipping,
other additions, deletions and fields `edit` cannot change. Report the
unsupported field. Never switch paths to bypass a refusal or unfinished run.

For a new campaign see [create](create.md). To change a [clone](clone.md),
adopt the **destination ID** in its own update directory. A clone manifest
cannot be used for `edit`, `diff` or `update`.

## U1 Identify the campaign

In the examples, set `skill_dir` to the installed skill directory and `run`
to the private, gitignored run directory. Run from the operator's project.

**Existing run.** Use its `run-manifest.json` and `campaign-plan.json`.
Check the store and campaign ID and go to U2. Never adopt twice. The
engine refuses an existing manifest but cannot detect another directory
managing the same campaign. Resolve interrupted work before proceeding.

**No run.** For a dashboard campaign or a lost run, confirm that no other
run manages it. Set `store` to the subdomain and `id` to the numeric
campaign ID. Names can repeat. Before adoption, have the operator explicitly
confirm the **store, ID, name and `created_at`** and agree to manage this
campaign from a local plan and manifest. Use the confirmed details directly.
If missing, ask the operator or use an authorized `discovery.json`.
Run `discover --store "$store"` only with permission for its broader reads
and the corresponding scopes.

If **Enable Package Retail Price & Quantity** is on in Settings → Advanced
→ Legacy options, ask the operator to check Products first. Any quantity
above one blocks adoption. The API omits that field.

```bash
bash "$skill_dir/next-campaigns-create.sh" adopt --store "$store" --campaign "$id"
```

The default `run` is `./next-campaigns-create-runs/<subdomain>-<id>/`.
Use `--out "$run"` for another private directory. Compare the returned ID,
name and creation time with the confirmation. Stop on a mismatch. Show the
identity, counts, inferred roles and any waivers. Success writes the plan
and an `origin: "adopted"` manifest containing the campaign key. Keep it
private. Adopted runs cannot use `apply --resume`, `edit` or `teardown`.

### Blockers

An adoption with `blockers[]` writes a plan but no manifest and exits 1.
Wait for resolution and repeat adoption. Do not proceed with the blocked plan.

- Have the operator reconcile duplicate purchase terms, shipping codes or
  offer names, missing recurring prices, non-integer count thresholds and
  other validation errors in the dashboard. Check which IDs pages use
  before removing anything. Move legacy multi-unit sales to a single
  package and quantity offer first.
- For `all_packages`, explain that pinning today's packages excludes future
  additions. Only with explicit approval for each affected offer, repeat
  adoption with `--convert-scope <offer_id>` for each. Preserve any custom
  `--out` and earlier approved scopes when using the printed retry command.
  Adoption records `waivers[]` and `scope_conversion_pending`. The first
  diff proposes a real PATCH requiring separate approval. Otherwise stop
  for the operator to resolve the scope.

## U2 Show the current state

```bash
bash "$skill_dir/next-campaigns-create.sh" plan --plan "$run/campaign-plan.json"
```

Review settings, package roles and prices, shipping and offer conditions
and benefits. Edits made before adoption are already in this baseline.
Review them even if the next diff shows no conflict. U4 reads the store again. Never
replay create requests or the `apply` line printed for a created campaign.

Adoption infers package roles from offers. Correct roles in the copy below
because verification uses them for hero and free-shipping checks. An
adopted plan lacks an anchor, cost-to-consumer and landed prices. It cannot
prove discount structure or cart totals.

## U3 Gather the change and edit a copy

Confirm the intended changes and edit the copy yourself. If a candidate
already exists, preserve it and choose a fresh filename for the copy and
diff. The manifest binds the original plan by hash.

```bash
cp -n "$run/campaign-plan.json" "$run/campaign-plan.next.json"
```

Use the [plan schema](admin-api-contract.md#campaign-planjson) for exact
shapes. Preserve all unrequested fields. Keep existing keys stable. New
keys must be unused in both the plan and manifest.

| Change | Edit in the candidate |
|---|---|
| Campaign | Set `campaign.name`, `language`, `payment_gateway_group_id`, `statement_descriptor` or `paypal_account_id`. Clear either of the last two with `null`. A different base `currency` requires a new campaign. |
| Markets and payments | Use alpha-2 codes in `available_shipping_countries` and gateway group codes in `available_payment_methods` and `available_express_payment_methods`. Clear a list with `[]`. |
| Package or shipping price | Set `price` to a two-place decimal string in the base currency. See additional currencies below. |
| Rename package | Set the full literal `name`, including the variant if desired. Review any warning about dropping it. A doubled suffix may read back as a single one. Use different text or ask the operator to fix it in the dashboard. |
| Add package | Supply `key`, `role`, `name`, `variant_title`, `product_id`, `product_variant_ids` and `price`. Omit the variant from the new name because creation appends it. Include the key in each intended offer's `condition.package_keys`. |
| Change product, variant or shipping code | These identify the existing object. Add a new package or shipping method under a fresh key and explicitly review removal of the old one. Keep one method per `shipping_method` code. |
| Package image | Use a durable public HTTPS `image.src` and a `file_name`. Only a new or changed source triggers a PUT. Dropping the image warns and leaves it intact. Removal is a dashboard action. |
| Add or change offer | Use `key`, unique `name`, `offer_type`, `condition`, `benefit` and a unique uppercase alphanumeric `code` for vouchers. No per-customer limits or date ranges. |
| Discount, threshold or scope | Set `benefit.value`, `benefit.price_rounding` (null, `"0.00"`, `"0.95"`, `"0.97"` or `"0.99"`), `condition.type` with integer `value` for `count`, or `condition.package_keys`. Check the complete condition and benefit in the diff. |
| Pause or resume | Set `available: false` to pause or create disabled. Use `true` or omit the field to enable. On this path only `verify` proves the resulting state. |
| Remove | Removing a package, shipping method or offer entry requests a permanent DELETE. To keep a live offer that references a package, narrow its scope in a separate approved update first. |

### Purchase terms

One variant can be sold once and on distinct subscription schedules. Two
one-time packages or two on the same interval and count conflict even at
different prices. Use an offer or voucher for the price difference.

Supply `price_recurring`, `interval` (`day`, `week`, `month`, `year`) and
integer `interval_count` of at least one together for a subscription.
Remove all three for one-time. A plan without `price_recurring` counts as
one-time. On read-back a blank interval means one-time even if an old
recurring price remains. A schedule with no count defaults to one.
A schedule with no readable recurring price
blocks adoption. Distinguish new keys such as `pkg-801` and
`pkg-801-2-week`. Release occupied terms before reusing them. A swap can
require two separately approved updates through a temporary schedule.

### Additional currencies

- Set `campaign.additional_currencies` (`[]` clears it via `null`). For
  each added currency use operator-supplied fixed prices on every package
  and shipping method, or let the store convert all of them. Never infer
  prices. Adding a currency fills converted prices first. Fixed prices
  follow by PATCH, including a dependent PATCH after a new object's POST.
- Each `prices.<code>` merges independently. Adoption retains readable
  prices regardless of origin. Omitting a fixed price leaves it unmanaged.
  A newly fixed price replaces a different live price even if the base
  plan had none. Changing only the base price leaves other currencies unchanged.
  Never send `recalculate_prices: true`. Report every warning, especially
  missing store prices restored from the candidate. Unpriced objects can
  disappear from checkout in that currency.
- **Removing a currency deletes all its prices, including manual prices.**
  Tell the operator before approval. Re-adding it uses conversion and will
  not restore them. Remove its `prices.<code>` entries everywhere too.

## U4 Diff

```bash
bash "$skill_dir/next-campaigns-create.sh" diff \
  --plan "$run/campaign-plan.next.json" --manifest "$run/run-manifest.json"
```

Compare the original, candidate and live values. The engine preserves
dashboard changes the candidate left alone, sends candidate-only changes
and skips values the store already matches. Different edits to the same
field block the whole diff. New keys create objects, removed keys delete
them and unmanaged live objects block the diff.

Image comparisons use the manifest's `image_src` or the verified base
plan's source on older runs. The store returns a thumbnail. An unchanged
source never triggers a retry, protecting later dashboard edits. A first
source on an adopted package is a change.

`diff` does not recompute `landed_prices`. A change in offer availability
can leave stale cart expectations on a created plan. Prefer `edit` where
supported. The engine drops advisory `landed_prices` and `voucher_codes`
rows for deleted objects with a warning. Unknown keys still fail validation.

**Review before approval**

1. Show the store and campaign ID, base and merged plan identifiers, live
   baseline, preserved dashboard changes, local-only differences, warnings
   and each request in order with path, body, dependencies and before/after
   values. The campaign PATCH comes first, then offer deletions, package
   and shipping changes, then offer edits and additions. Check deletions
   before replacements. Offer bodies may use placeholders for package IDs
   returned by POST.
2. Distinguish `no changes` (exit 0, no new files, stop even if an older
   change set exists) from a new zero-request change set (exit 0, approval
   still required to promote local changes such as a role correction).
   Report warnings in either case.
3. Name every permanent deletion. If an object changed since the baseline,
   review the printed old and live values and obtain explicit permission
   before repeating `diff` with `--delete-changed <section>:<key>` per object.
   Use plan keys in `packages`, `shipping_methods` or `offers`. This flag
   only permits proposing the deletion. Review the new diff in full.
4. Check [invariants](invariants.md) and tell the operator before the first
   update that **this engine's update writes have only been tested offline**.
   The [live observations](admin-api-contract.md#read-only-checks-2026-10-08)
   cover GETs only. Ask the operator to approve this exact change set, revise,
   or stop. On revision, edit the candidate and repeat U4. On refusal, stop.

## U5 Update

Only after approval, run the **exact arguments printed by the latest diff**
through the launcher. Use its `--manifest`, `--change-set` and byte-identical
merged `--plan` (`campaign-plan.<sha8>.json`), with `--yes` and the full
`--change-set-sha256` for `change-set.json`. A change set with any DELETE
also requires `--allow-delete`. Never reuse an earlier hash or substitute
the candidate or canonical plan.

Before writing, the engine checks run and plan bindings, routes, owned IDs,
delete approval, live ownership and the reviewed baseline. Drift requires a
new diff and approval. It journals each request before sending and after
success. Keep the archives. Success promotes the merged plan to
`campaign-plan.json` and updates the manifest hash.

## U6 Verify and hand off

```bash
bash "$skill_dir/next-campaigns-create.sh" verify \
  --manifest "$run/run-manifest.json" --plan "$run/campaign-plan.json"
```

Use the promoted plan. Verify fields, offer availability and every additional
currency, including which packages and shipping methods appear in each.
FAIL exits 1. Surface INFO and UNVERIFIED even on exit 0. For an adopted
campaign, `landed_prices: []` means **field read-back only**. Cart totals
remain unverified. Request separate pricing checks at the relevant
thresholds if needed.

Follow the handoff in [SKILL.md](../SKILL.md). List new and removed IDs,
changes to voucher codes and pages needing new `data-next-package-id` or
shipping IDs. Recreated objects receive new IDs. A PATCH preserves IDs and
the campaign key stays the same. Distinguish an existing paused offer from
a newly created disabled offer and check each `available` value. Neither
switches off the campaign.

## Interrupted runs

Stop and follow [update recovery](update-recovery.md#interrupted-runs).
Never remove a lock automatically, retry a write by hand or start another
change while this run is unfinished.

## Refusals

Check the [refusal table](update-recovery.md#refusals) before proceeding.
An exit 1 can follow successful writes. Preserve the journal and distinguish
an interrupted operation from a refusal before any write.
