---
name: next-campaigns-create
version: 1.3.7
description: |
  Create, clone, adopt or change a NEXT campaign through the Admin API.
  Use for packages and subscriptions, shipping, offers, BOGO, gifts,
  multi-currency prices and Cart API price checks. Preview changes for
  operator approval and hand the campaign and package IDs to the page builder.
allowed-tools:
  - Bash
  - Read
  - Write
  - Edit
  - Glob
  - Grep
  - AskUserQuestion
  - TodoWrite
---

# Manage a NEXT campaign

Choose the store operation first. For a layout, local preview or page change
alone, stay in the current project. Follow [Create with Agents](https://developers.nextcommerce.com/docs/agent-setup)
or its [prompt](https://developers.nextcommerce.com/agent-setup/prompt.md).
Use `next-campaigns-setup` only for a new Page Kit project.

## Reference Routing

Read the matching guide before running its commands. An existing campaign
usually needs only campaign permissions. Skip full discovery when the operator
can confirm the campaign identity or you have the matching run.

| Operator wants | Start here |
|---|---|
| A new campaign | [Create](references/create.md) for discovery, inputs, plan and apply. Read [offer rules](references/offer-doctrine.md) before recommending a structure. |
| A package price, offer value, condition, scope, availability, new offer or undo on a campaign this skill created | [Edit in place](references/edit-in-place.md) with the original plan and manifest. Keep the receipt. |
| A campaign created elsewhere, a lost run, changes to settings or shipping, adding packages or deleting items | [Adopt, diff and update](references/update-path.md). Reuse an existing run. Otherwise confirm the store, ID, name and creation time before adopting by ID. |
| Resume or remove a campaign this skill created | [Creation recovery and teardown](references/create.md#recovery-and-teardown). For a copy, use [clone recovery](references/clone.md#interrupted-clones). |
| A separate copy on the same store | [Clone](references/clone.md). Leave the source alone. To change the copy later, adopt its new ID. |
| An interrupted update, refusal or stale lock | [Update recovery](references/update-recovery.md) for updates. For other failures use [failure modes](references/failure-modes.md) and the original operation's guide. |
| Check a result or give it to a page builder | [Verify and hand off](#phase-6-verify-and-hand-off) below. |

Read [invariants](references/invariants.md) **before asking for approval**.
For specific questions consult [worked examples](references/worked-examples.md),
the [example plan](examples/campaign-plan.example.json) or the
[Admin API contract](references/admin-api-contract.md). The bundled engine
owns command behavior. The contract records API details and live test coverage.

## Using This Skill

Install the complete folder using the [repository instructions](https://github.com/NextCommerceCo/skills#readme)
or `npx skills add NextCommerceCo/skills -g --skill next-campaigns-create`.
If only this text is available, get the matching references and scripts
before executing anything. Never assemble store requests by hand.

### Phase 0. Run the launcher

From the operator's project, substitute the installed folder for `<skill-dir>`
and use Bash with Python 3.9+ and Git available inside repositories.

```bash
bash <skill-dir>/next-campaigns-create.sh check-update
bash <skill-dir>/next-campaigns-create.sh <command> --help
```

Show version and update advice as printed. Recommend an available update
before applying, but never execute the suggested commands. The check reads
the public catalog at most daily and cannot block work. Use
`NEXT_SKILLS_NO_UPDATE_CHECK=1` for offline work. See [updating](references/updating.md)
for older copies. Set `NEXT_CAMPAIGNS_CREATE_PYTHON` to select Python.
Without Bash use `python3 <skill-dir>/scripts/campaign_admin.py` for campaign
commands and `scripts/update_check.py` for the check. On Windows restrict
access to the run folder yourself.

### Phase 1. Store access

Confirm the store subdomain and that Campaigns is installed. Obtain permission
before store reads. A URL, campaign key, saved plan or token grants no
authority. Get separate approval for store changes, publication, deployment,
tracking and test orders. Use saved inputs for an offline plan.

Use an existing Admin key with the needed [permissions](https://developers.nextcommerce.com/docs/admin-api/permissions).
On 401 or 403 check the store and the named permission. If needed, have the
operator create a scoped replacement under Dashboard → Settings → API Access.
Never request full access.

| Permission | When needed |
|---|---|
| `campaigns:read` | Campaigns, their packages, shipping and offers. Sufficient for `adopt` and `diff`. |
| `campaigns:write` | In addition to read access for apply, clone, edit, undo, update and teardown writes |
| `store:read` | Discovery of enabled currencies and languages |
| `catalogue:read` | Discovery of products and variants |
| `gateways:read` | Discovery of gateway groups and methods |
| `shipping_methods:read` | Discovery of store-wide shipping codes |
| `metadata:read` | Metadata audit during discovery or metadata setup |
| `metadata:write` | Only for separately approved `metadata --apply` |

The engine looks for `MY_STORE_NEXT_ADMIN_API_TOKEN` for `my-store` in the
environment, then that line in the project's `.env`, then
`NEXT_ADMIN_API_TOKEN`. Use the fallback only for its intended store.
Check presence only. Never read back, print, export or paste a token, put it
in arguments or send it to the Cart API.

Ignore `.env` and `next-campaigns-create-runs/` in Git before writing.
If needed, add only an empty store-specific line without overwriting other
entries, set `chmod 600 .env` and have the operator fill it privately.
Keep each run in its own private, ignored directory. Keep the plan, manifest,
receipts and journals together. Never echo a manifest or key.

## Review and approval

Use one package per variant **and purchase terms**. One-time and monthly can
coexist. Two prices for the same interval and count require an offer or
voucher. Use each store shipping code once. Never infer prices, currency
conversion choices or renewal terms.

Preview the exact changes, including prices, availability, risks and deletions.
Confirm the operator's decision with `AskUserQuestion` or equivalent.
Explain that edit, update and clone writes lack live-store validation in this
skill. Check the [validation record](references/admin-api-contract.md#not-yet-verified-against-a-live-store)
for the affected operations. A write is limited to the approved campaign and
manifest. Never modify a bound plan by hand or bypass a refusal.

| Command | Approval for a new write |
|---|---|
| `metadata --apply` | Separate approval for the listed missing definitions only. No edits to existing definitions. |
| `apply` | Reviewed plan, `--yes --plan-sha256` |
| `edit` or undo | Live preview, `--yes --edit-sha256` and the operator's `--live-traffic yes` or `--live-traffic no` answer |
| `update` | Latest diff's merged plan and `--yes --change-set-sha256`. Review each deletion separately before `--allow-delete`. |
| `clone` | Exact source preview and optional rename, `--yes --clone-sha256` |
| `teardown` | Separate confirmation of the objects being removed, matching manifest and `--yes`. Never for adopted campaigns. |

A changed proposal needs fresh review and approval. For interrupted work,
preserve the original journal and use that operation's recovery instructions.
Never repeat an uncertain write manually or start a second run to bypass it.
See the [write inventory](references/admin-api-contract.md#write-inventory)
for the requests each approval covers.

| Exit | Interpretation |
|---|---|
| 0 | Command succeeded. Check coverage and warnings. A diff can be empty. |
| 1 | Failed or refused. Some changes may already exist. Inspect the journal and report. |
| 2 | No store mutation. A preview or drift check can still read the store. Check `NOT APPLIED`, arguments or launcher prerequisites. |

## Phase 6. Verify and hand off

After a successful campaign change, verify against the current canonical plan.
For a clone omit `--plan` and use the destination manifest.

```bash
bash <skill-dir>/next-campaigns-create.sh verify --manifest <run-dir>/run-manifest.json --plan <run-dir>/campaign-plan.json
```

Report failures, `INFO` and `UNVERIFIED` from `verify-report.json`.
Distinguish field read-back from calculated cart prices. An adopted campaign
has no landed rows to price. Clone verification checks the copy only.
Checkout and stored orders require separate evidence. Leave live
gateway coverage and other unobserved behavior pending.

Give the builder the following in the existing project.

- Store and campaign ID, private manifest path for the campaign key, approved
  plan or Map revision, target repository and route. Keep existing SDK and
  hosting settings. Resume a pinned toolkit project with its matching packet.
- Package IDs for `data-next-package-id`, purchase terms, post-purchase
  packages, shipping IDs per bundle, voucher codes and offer availability.
  Call out replaced or deleted IDs and codes. Never reuse another run's IDs.
- Gift IDs and selection mode. Keep gifts out of the cart and promotional
  copy until the offer is enabled and the gift line is verified at zero in
  each target currency. Then use `"noSlot": true` for automatic gifts or a
  visible choice for `select`. The page manages eligibility and removal.
- Supported currencies. Switch by reloading with upper-case `?currency=<code>`.
  Unsupported currencies fall back to the campaign currency.
- Pending dashboard work such as Allowed Domains (Development or Production)
  and PayPal linking. Report price checks, browser observations and order
  evidence separately. Do not place orders as part of this skill.
