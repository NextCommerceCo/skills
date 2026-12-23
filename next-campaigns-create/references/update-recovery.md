# Update recovery

Use this guide for refused `adopt`, `diff` or `update` commands and interrupted
updates. Start with [SKILL.md](../SKILL.md) for authorization and credentials.
Keep the run directory private. Never paste a manifest or key, edit the
journal, retry an individual request or bypass a refusal with a second run.

## Interrupted runs

The message `an update is in progress; finish it with update --resume`
means the manifest has an `active_update` and an operation journal.
Each operation moves from `queued` to `in_flight` before sending, then to
`done` after success. Until the update is closed, `diff`, `verify`, `teardown`,
`edit`, `apply --resume` and a new update refuse. An unfinished in-place
edit instead needs [edit recovery](edit-in-place.md).

Confirm the store, campaign ID, operation and existing approval. Use the
original `update` arguments including the same merged `--plan`, `--manifest`,
`--change-set`, `--yes` and full `--change-set-sha256`. Choose **one**
recovery flag. If the approved files or instructions are missing, stop.

### `update --resume`

Resume only when authorized to finish the original change, for example
after a timeout, rate limit or process interruption. Retain `--allow-delete`
when the approved change set includes DELETEs. Read any differences to the
operator. The engine checks each uncertain operation before it can send more.

| In flight | How the engine decides |
|---|---|
| PATCH | Exact `after` completes the operation. Exact `before` allows resending. Any other state needs reconciliation. |
| POST | Check the recorded ID if already owned. Otherwise find a unique candidate and read back every expected field. Multiple candidates or different values block both resume and settle. With no candidate, resume can issue a pending POST. Never resend it yourself. |
| DELETE | Absence completes it. Resume can only delete an object still matching what the operator reviewed. |
| Image PUT | On an existing package, resume retries only if the thumbnail is unchanged. A different thumbnail is preserved. On a package created in this change set, the catalog image cannot prove the PUT landed, so an unconfirmed replacement may be sent again. |

For a lost package POST, match the variant **and purchase terms** and the
exact name, allowing only the expected variant suffix added at creation.
A similar prefix fails. With the same variant and terms but a different
name, stop and reconcile with the operator before proceeding. Shipping
candidates are unclaimed entries on the same store code. Offers use the exact name.
Identity alone never proves a match.

Resume also compares the entire campaign with the reviewed baseline plus
completed changes. This includes `all_packages`, even if the package list
looks identical. A new offer or a scope change pins specific package IDs.
Widening the scope in the dashboard blocks resume. Removing a currency
removes its prices. A changed field elsewhere in the campaign also blocks
resume. Never overwrite drift.

### `update --settle`

If the original work cannot finish, explain the partial result and confirm
closure with the operator. Settlement reads the store and **does no store
writes**. It needs no delete flag. It leaves completed operations in place.
If an in-flight DELETE's object still exists, settlement records the DELETE
as unapplied even if the object has changed.

Neither mode can guess a partial PATCH or claim an ambiguous POST. Have
the operator reconcile the named object in the dashboard before trying
again. Settlement validates a plan of what actually landed, drops advisory
rows for deleted objects, records outcomes in `history[]`, promotes the
plan and clears `active_update`. If validation fails, resolve the reported
state with the operator before settling again.

After either successful recovery, [verify and hand off](update-path.md#u6-verify-and-hand-off).
Report each applied and unapplied operation and any dropped rows. For work
left over, start a fresh [diff and approval](update-path.md#u4-diff).

### The run lock

On `another next-campaigns-create.sh command holds this run directory`,
wait. The exclusive `.run.lock` records the process ID and start time.
Only the operator may remove a stale lock, after confirming the process is
gone and no command is still running.

## Refusals

`adopt` and `diff` refusals exit 1 without store writes. An `update` gate
exits 2 with `NOT APPLIED`. Missing or mismatched approval prints the change
set and the required hash. Other gates print the reason and
`NOT APPLIED: nothing was sent to the store.` A baseline check can already
have read the store. Argument and launcher errors can also exit 2 without
this message. Exit 1 during an update can mean earlier writes succeeded.
Check the journal before choosing recovery.

### Adoption and diff

| Message or condition | Response |
|---|---|
| `is scoped to all_packages`, invalid count, duplicate packages, methods or offers, missing recurring price, invalid plan | Follow [adoption blockers](update-path.md#blockers). No manifest is written on blocked adoption. Obtain approval before each `--convert-scope`. |
| `conflicting edits` | Compare all three values. Keep the store value in the candidate or have the operator reconcile the live field before another diff. |
| `object(s) this run does not own` | Check dashboard additions, including packages added by selecting products on an offer. The operator can reconcile the objects or explicitly retire the old run and adopt a fresh baseline in a new directory. Never maintain both. |
| `cannot be deleted: the store changed it` | Show every field that changed. Follow the [per-object delete review](update-path.md#u4-diff) before using `--delete-changed`. |
| `cannot be deleted while live offer(s)` | Narrow or remove those offers in a separate approved update first. |
| Duplicate purchase terms or terms still held at a step | Check [purchase terms](update-path.md#purchase-terms). Release held terms first in package order or use a separately approved temporary schedule. |
| Offer name or voucher code still held | Release it first in offer order or use separately approved updates through a temporary value. |
| `already ends with the variant` | Omit the variant from a new package name. Creation appends it. |
| Immutable base currency, package product or variant, or shipping code | For base currency, use a new campaign. For the others use a new key and review removal of the old object separately. |
| `--plan is the canonical plan itself` or invalid merged plan | Edit a fresh copy. Reconcile dashboard values with the candidate and diff again. |

### Update and related commands

| Gate or failure | Response |
|---|---|
| Wrong hash, run, store, campaign, plan, route, owned ID, operation order or method, duplicate POST key (2) | Stop. Verify the run and exact files from the latest approved diff. Never patch the change set. |
| Missing `--allow-delete` (2) | Review and approve every named deletion before enabling it. |
| Already applied, stale plan or `campaign changed since you reviewed the diff` (2) | Re-run diff and review again. Even a dashboard image change can invalidate the baseline. |
| Wrong recovery flags, no matching `active_update` or a different pending change set (2) | Use the [interrupted run](#interrupted-runs) procedure only for the recorded change set. Other commands blocked by an active update exit 1. |
| `canonical plan has been edited in place` (1 for diff, 2 for update) | Restore the exact archived bytes matching the manifest hash. Diff a copy. |
| `ownership check failed` (1) | Stop. Check IDs, creation time, variant IDs and shipping codes. A fresh approval cannot repair lost ownership. |
| Incomplete creation, torn-down objects, invalid origin, inconsistent journal, missing promotion archive (1) | Stop. Recover the original run. For interrupted promotion restore the exact `merged_plan_file` archive, then repeat the command to finish promotion. |
| `op N` rejected, lost response, or interrupted state no longer matches (1) | Inspect the journal. Resolve the cause before resuming, or settle if finishing is unsafe. |
| Image override failure (1) | If active, use recovery above. If the plan was promoted, verify the other changes and correct the source in a fresh diff or have the operator set the image. A pending image from creation uses `apply --resume`. A failed source is terminal for that plan. |
| Adopted run refuses `edit`, undo, `apply --resume` or `teardown` (1) | Use an approved diff and update for changes. Deleting the campaign itself is a dashboard action. |
