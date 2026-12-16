# next-campaigns-create: clone an existing campaign

Companion to `SKILL.md`. Load this file when the operator asks to clone or copy an existing campaign. Paths below (`references/...`, `scripts/...`) are relative to the skill directory.

## Clone an existing campaign

Use `clone` when the operator wants a copy of an existing campaign on the same
store. It is separate from `apply` and does not create a campaign plan. Take
the source ID and requested name from the operator's request, then preview:

```bash
bash <skill-dir>/next-campaigns-create.sh clone --store <slug> --source <id> --out <run-dir>
```

Add `--name '<requested name>'` if the operator wants a rename. The server first
names the copy `{source name}-COPY`; setting a name requires a second request,
a PATCH to the new campaign. The preview lists copied settings and resource
rows, including offer codes, followed by the intended requests. It reads every
page and each offer's detail so package scope is part of approval. Unavailable
offers still copy; removed offers do not.

Check the preview against `references/invariants.md`, then show it and obtain
approval for its exact content. Run the generated
command with both `--yes` and `--clone-sha256 <preview hash>`. A missing or stale
hash exits 2 without creating a directory, lock or manifest. The final source
read must still match the approved hash. The API has no revision precondition,
so a change between that read and the clone transaction can still happen;
verification checks the resulting copy against the approved snapshot.

The clone endpoint was released to production on 2026-10-14
(https://developers.nextcommerce.com/docs/admin-api/reference/campaigns/campaignsCloneCreate).
An approved POST returning 404 or 405 stops as rejected with deployment
guidance. That status means the route is unavailable or the source campaign no
longer exists, so ask the operator to check the store's release and the source;
do not assume either cause. Do not make a trial clone outside the approval gate.
This skill has not yet run the clone POST or the rename PATCH against a live
store.

A clone gets a new campaign ID and key while preserving the package, shipping
and offer reference IDs used by funnel pages. Discount codes and package scope
copy unchanged, including `all_packages`. Prices in the campaign currency copy
exactly. When the source lacks a supported additional-currency price, the server
can derive it by forex; the report identifies those prices separately. Server
usage counters reset. The copy keeps package retail price/quantity only when the
source has it on and still has a package with quantity 2 or more; when the copy
turns it off, its retail prices are cleared. The report treats
unexposed resets as documented behavior, not verified facts.

### Interrupted clones

Resume with the same store, source, requested name and approval hash, adding
`--resume <run-dir>/run-manifest.json`. Keep the saved approval; do not replace it
with a new source snapshot after a POST may have been sent. A confirmed copy
resumes its rename or inventory reads. A rename that already landed needs no
second PATCH. An uncertain clone POST is never sent again automatically.

Recovery excludes preexisting IDs and reads the whole campaign list. It can
adopt only one matching copy within the persisted attempt window, from 60
seconds before sending to the original request timeout plus 60 seconds. It
then checks that candidate's identity and full copied content. Zero candidates,
multiple candidates or a missing window require manual resolution. A copy
created after the saved deadline cannot be adopted on a later resume. Another
operator could create an indistinguishable copy within the same window; the
API supplies no request marker or idempotency key to prove ownership.

The protected manifest saves the destination ID immediately after a valid
success response. The server answers 201 and the published spec documents 200;
either is accepted only when the body is a campaign detail with a positive id
that is neither the source nor any campaign that existed before the POST, the
expected name (the server's `-COPY` name or the requested one), a parseable
`created_at` and a nonempty `api_key`. Anything else leaves the request
uncertain for recovery.
A later resource read failure leaves incomplete inventory, which resume can
refresh without another POST. If enumeration succeeds but parity fails, the
copy remains recorded and can be torn down. Report the mismatch to the operator.

### Verify, teardown and handoff

```bash
bash <skill-dir>/next-campaigns-create.sh verify --manifest <run-dir>/run-manifest.json
bash <skill-dir>/next-campaigns-create.sh teardown --manifest <run-dir>/run-manifest.json --yes
```

Clone verification uses the immutable approval in the manifest; supplying a
plan is an error. It reports later source drift separately. It skips Cart API
probes because this run has no approved plan-derived landed prices.

Teardown checks the recorded destination identity and its own resource entries
before deleting anything. Incomplete inventory is refreshed only after the
campaign's exact creation instant and approved name have been checked. A parity
mismatch does not remove ownership. Teardown deletes the owned children first
and then refuses to delete the campaign itself while anything the run does not
own is still under it, because that delete would cascade through a dashboard
addition; the message lists what to remove in the dashboard before running
teardown again. Clone execution, resume and teardown take the run
directory's `.run.lock`, like every other writing command; a held lock refuses
another operation. After a crash,
remove a stale lock only after confirming that no operation still holds it.

Point the operator to the mode-600 manifest for the new campaign key, and list
the preserved funnel reference IDs. Never print either campaign key or the
Admin token. The source key is not saved. `edit`, `diff` and `update` refuse a
clone manifest before writing a receipt or lock. To change the copy, adopt it
by its new id (`adopt --store <subdomain> --campaign <id>`) into its own run
directory and use the update path from there.
