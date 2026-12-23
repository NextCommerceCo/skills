# next-campaigns-create: failure modes

Companion to `SKILL.md`. Load it when a command exits non-zero, prints a
refusal, or `verify` reports FAIL, and find the message in the Symptom column.
See [creation](create.md), [in-place edits](edit-in-place.md) or [update recovery](update-recovery.md) for the affected command.

## Create, clone, edit and verify

| Symptom | Cause | Fix |
|---|---|---|
| `Could not check for updates` | offline, GitHub unreachable, or Python missing; failures are cached for an hour | nothing to fix: continue. Compare versions by hand with the catalog link it prints if it matters for this run |
| `credential missing` | no token found for this store in the environment, `.env` or `NEXT_ADMIN_API_TOKEN` | add the `{SUBDOMAIN}_NEXT_ADMIN_API_TOKEN` line to `.env` (Phase 1); never paste it in chat |
| `still holds a placeholder` | the token value is a placeholder such as `<paste-token-here>` | have the user paste the real token over it in a text editor |
| 401 or 403 from the store | The key may be invalid or lack the permission named in the error. During `discover`, listing the store's shipping methods requires `shipping_methods:read`. | Check the key for this store under Dashboard > Settings > API Access. If a permission is missing, create a replacement with the [permissions for the task](admin-api-contract.md). Avoid granting full access. |
| `shipping code ... given twice` or `both use store code`; or a 400 from the store on a shipping create that names the `shipping_method` field as already on the campaign (the wording may vary by release) | the same store code at two prices | one campaign shipping method per code: use free shipping from a quantity, else a shipping offer on the one method, else a different store shipping method per price (the Shipping decision in Phase 3, under Shared, every type) |
| `upsell variant ... is already package ...` | an upsell at a different price from the package that variant already has | pass the variant at its package price and the percentage the error suggests |
| `bump variant ... is already package ...` or `both use variant` | a bump on a hero variant, or a hand-edited second package for one variant | choose a different variant for the bump; for a hand edit, reuse the one package and set the price with an offer |
| `--hero-variants: variant ... is not a variant of hero product ...` | the id belongs to another product (the message names it) or is not in the discovery | pass only ids listed under the hero product in the discovery product table; re-run `discover` if the catalogue changed |
| `--hero-variants: hero variant ... is not purchasable` | the variant's `purchase_availability` is not `available` | drop the id, or make the variant available in the dashboard and re-run `discover` |
| `... variant ... is a subscription variant` (from `--hero-variants`, `--bump`, `--upsell` or `--gift`) | the variant's option title names a subscription, usually a Shopify subscription variant synced by Shop Sync, or a mistyped id | pass a one-time variant id; read the option titles in the discovery product table |
| `--hero-variants expects comma-separated variant ids` or `names variant ... twice` | a non-numeric or empty entry, or a repeated id | pass each variant id once, separated by commas |
| `upsell variant ... given twice` | the same variant passed to `--upsell` more than once | pass each upsell variant once; variants of one product at the same percentage already share one voucher |
| `upsell percentage must be a whole number in [1, 99]; got 0` | a full-price upsell asked for as a 0% voucher | `--post-purchase <variant_id>:<price>` |
| `post-purchase variant ... is already package ...` | a post-purchase price that differs from the package that variant already has | pass the variant at its package price, or use an upsell voucher to discount it |
| `post-purchase variant ... which upsell voucher ... discounts on the upsell page` | the same variant passed to `--upsell` and `--post-purchase` | sell it after the order one way: at full price or with the voucher |
| `additional currency ... is not enabled on the store` | no Market makes that currency public, or the discovery predates it | add the Market (Settings > Markets), re-run `discover`, then `recommend` |
| `--additional-currencies names ... which is the campaign currency` | `--currency` repeated in the list | list only the currencies beside it |
| `gateway group ... does not list <codes>` | the chosen group has no gateway that accepts those currencies | add them to a gateway's Accepted Currencies under Settings > Payments and re-run `discover`, or drop them from `--additional-currencies` |
| `gateway group ... lists no currencies` | the group has no active gateway; its card method is listed for every group | add an active gateway to the group under Settings > Payments, re-run `discover` |
| `prices file: ... has field(s) [...] the engine does not read` | a merchant file with extra fields (rates, countries, a named upsell price) | rewrite it in the documented shape; a package price that differs from its variant's goes under `packages.<package key>` |
| `prices file: <code> has no price for package ...` or `for shipping method ...`, or `names ..., which the prices file does not price` | a gap in the file | add the price, or drop the currency from `--additional-currencies` |
| `prices file: package ... is ... in <campaign currency>, ... make them agree` | the file's campaign-currency row disagrees with `--anchor-price`, `--bump`, `--upsell`, `--post-purchase` or `--shipping` | correct one of them |
| `landed prices in <code>: ...` | a row cannot be priced in that currency: its variants have different prices there, or `--rounding` lifts a discounted price to or above the price it discounts from | give the variants of one row one price per currency, or change the rounding or the percentage |
| `additional currency ... has a fixed price on some packages and shipping methods and not on others` | a hand-edited plan that prices a currency partly | price it on every package and shipping method, or on none |
| `set packages ... prices ...: PATCH ... returned ...` or `answered 200 but holds ...` during `apply` | the per-currency PATCH after a create did not land; the object has forex prices in those currencies | fix the cause, then `apply ... --resume <manifest>` sends it again |
| verify `package ... price <code>` or `campaign listing in <code>` fails | a price changed or deleted in the dashboard, or a currency removed from the campaign | put the price back in the dashboard or through the update path, then verify again |
| verify `[<code>] ...` case `priced in USD, not <code>` | the campaign does not offer that currency | add it to the campaign (update path), or check the code |
| `products ... both shorten to voucher code name ...` or `would both get voucher code ...` | two products on this campaign land on the same short name, or the same finished code | ask the operator for a short name and pass `--short-name <product_id>:<NAME>` for one of them; never add a suffix on your own |
| `product title ... has no distinctive words for a voucher code` | the title is only generic words (Christmas, Ornament, Calendar) and numbers | ask the operator for a short name and pass `--short-name <product_id>:<NAME>` |
| `... lands it at ..., not below ...` | `--rounding` floors the discounted unit to the dollar and adds the ending, so a small discount rounds back up to or past the price it discounts from | pass a different `--rounding` ending, a larger percentage, or omit `--rounding` |
| `exit voucher code ... is also an upsell voucher code` | an upsell of the hero product at the exit percentage generates the same code | pass a short `--exit-code`, such as `SAVE10` |
| launcher exits 2 with a Python message | no Python 3.9 or newer found | install Python 3.9 or newer, or set `NEXT_CAMPAIGNS_CREATE_PYTHON` |
| `NOT APPLIED: pass --yes --plan-sha256` | the gate | re-run `plan`, copy the hash, pass it to `apply` |
| `plan has blockers` | metadata missing or conflicting, or a stale discovery after `metadata --apply` | follow [metadata approval](create.md#resolve-metadata-blockers), then repeat discovery and recommendation |
| `a campaign named ... already exists` | name collision | rename in the plan (re-run `recommend` with `--name`), or resume that run's manifest |
| `already holds a run` | `recommend` into a directory that has a `run-manifest.json` | pass `--out <new dir>` |
| `already holds a different run` | `--resume` or `--out` points at another run's manifest | resume with that run's own plan and manifest, or choose a new `--out` |
| `this run was torn down` | `--resume` on a manifest that teardown started or finished | re-run `teardown` if it was interrupted, then start a fresh run with `recommend --out <new dir>` |
| `not gitignored` | the run directory is inside a git repository that does not ignore it | add `next-campaigns-create-runs/` to `.gitignore`, or pass `--out` outside the repository |
| `cannot confirm ... is safe to write` | a `.git` directory was found but git could not be asked | install git, or pass `--out` outside the repository |
| offers POST returns 404/405 | store's Offers API not live | campaign, packages and shipping are created; build offers in the campaign's Offers tab in the dashboard |
| `--offers-available cannot apply` from `recommend` | the discovery says this store answers 404/405 on the offers endpoint, so the plan carries no offers to switch off | drop the flag; the offers are a dashboard hand-off on this store, so switch them off in the dashboard |
| `landed prices still describe them as live` from `apply`, or the same warning from `plan` | an offer's `available` was set to false by hand and the landed rows were not recomputed | `reland --plan <file>`, show the operator the new tables, approve the new hash |
| `already holds a run` and `changes only through edit (set_offer_available)` from `reland` | the plan is bound to a run, so rewriting it would break `--resume`, `verify` and `teardown` | change availability after apply with `edit set_offer_available` (Phase 7) |
| any other `landed row ...` refusal from `apply`, `plan` or `reland` on a plan with offers switched off | the plan's rows cannot be recomputed in place at all (hand-edited prices, a scope covering part of a row, two offers tied on one row), independent of availability | fix the named row's offers or packages in the plan, or start over with a fresh `recommend`; `reland` will not guess |
| `this store ignored available=false on create (build predates the 2026-10-14 platform release); paused with a PATCH and read back` | the store's build created the offer live despite `available: false`; the backstop PATCH switched it off and the manifest records `available_patched: true` | nothing to fix for this run; tell the operator the offer was briefly live. The store needs a build with the fix |
| `was created and is LIVE, but pausing it returned <status>` | the store ignored `available: false` on create and the backstop PATCH failed | the offer is taking orders at its discount: re-run `apply --resume` (or the same `edit`) to try the pause again, or switch it off in the dashboard at once |
| first image PUT returns 404/405 | store's build predates package images | everything is created; packages keep the catalogue image, set overrides in the dashboard. A 404 after an earlier success can mean that package is gone. |
| image PUT rejected (`image_status: failed`) | bad `src`, unreachable URL, wrong type, over 10 MB or 25 MP | terminal: `--resume` cannot help, the hash pins the `src`; fix in the dashboard, or teardown and recreate |
| `verify` fails `package ... image` | the catalogue image fetch failed silently at create | add an `image.src` override and recreate, or set it in the dashboard and accept the row |
| checkout `calculate` rows off by exactly the shipping price | the live free-shipping offer's condition or scope does not match the plan; or, on a store without the Offers API, the free-shipping offer was built in the dashboard as the handoff said, and the plan (which verify checks) has none | check the offer in the dashboard; the plan's condition is what verify expects. On a store without the Offers API this row is expected: prove the dashboard offer with your own `calculate` probes at the threshold and one below it |
| `campaign offers match the plan` fails | an offer was added to the campaign outside this run, usually in the dashboard | remove it, or treat the pricing as unproven: verify cannot isolate the plan's offers while it exists. The report's `sections` show the fields this run owns separately |
| `NOT APPLIED: nothing was written` from `edit` | the edit gate: no `--yes`, a hash that is not the one this preview printed, or no `--live-traffic` | show the operator the preview, ask, then pass the hash it printed with `--live-traffic yes` or `no` |
| `cannot be edited in place: <field>` | the request has no in-place route | tell the operator which field it is, then take it to the update path (U3); teardown and recreate only when that refuses too |
| `would no longer share one price`, `would cover only some of its packages`, or `both apply at N%` | the edit leaves a shape the plan's landed prices cannot describe | reprice a product's variants together, scope an offer to the whole row, or give the offers different percentages; otherwise a fresh `recommend`, which means teardown and recreate |
| `is ... live, ... in the plan` on `edit` | the object was changed outside this skill, usually in the dashboard | put the value back, or take the change through `diff`, which reconciles a dashboard change instead of refusing it; edit will not overwrite a change it cannot account for |
| `does not carry its full condition` or `does not carry available` | this store's read of the offer omits a field the write depends on | the change cannot be proven here; make it in the dashboard |
| `is not something this run created` or `did not create` on `edit` | the edit names a package or offer the manifest does not own | edit never touches it; change it in the dashboard |
| `changed since it was read`, `returned <status>; not retried`, or `not the intended state` during an edit | the edit stopped partway; it never retries a write | read the message to the operator, then either re-run the same `edit` to finish or `edit --undo <receipt>` to roll back (Phase 7) |
| `an in-place edit of this run is unfinished` | `verify`, `apply --resume`, `diff`, `update` or a second edit while one is half done | finish or undo that edit first |
| `neither its saved before-image nor this edit's result` on `--undo` | someone changed the object after the edit stopped | rollback will not guess: set it by hand to one or the other in the dashboard, then re-run the undo |
| `its receipt cannot be read` | the `edit-<n>-receipt.json` of an unfinished edit is missing | restore the file to the run directory; it holds the before-images and the identity of anything the edit created |
| `offer ... journalled` fails | apply stopped partway through the offers, so later ones were never created | `apply ... --resume <manifest>` |
| `offer ... free-shipping coverage` fails | no landed row sits at the threshold or just below it, another free-shipping offer would free those carts anyway, or the shipping price is too small for calculate to tell free from paid | add the missing landed row, drop the overlapping offer, or prove the threshold with your own calculate probes |
| apply stopped mid-run | any non-2xx | `apply ... --resume <manifest>` after fixing, or `teardown` |
| `pending package` with a different name on resume | the same variant and purchase terms already exist under another name | check the live package and the approved plan with the operator before resuming |
| `pending shipping method ... matches N remote entries` on resume | a shipping create lost its response, and the entries left on that code do not settle which one it made: none at the planned price (edited, or no readable price in the campaign currency), or two or more at it | check the campaign's shipping methods in the dashboard, delete the stray entry or restore its price, then resume |
| verify case `shipping method ... not created` | apply stopped before that shipping method, so the rows priced with it cannot be proven | `apply ... --resume <manifest>`, then verify again |
| `identity mismatch` on teardown | the manifest does not match what is live | do not force; investigate which campaign the manifest points at |

## Update path

For `adopt`, `diff` or `update` refusals, use the [refusal table](update-recovery.md#refusals).
For an interrupted update, keep the journal and follow [resume or settle](update-recovery.md#interrupted-runs).
Never substitute `apply --resume` for an update.
