---
name: next-campaigns-setup
version: 2.0.4
description: |
  Start or continue a NEXT campaign from a design, URL, existing repo or saved Map.
  Follow Developer Docs for intake and continuation. For a new Page Kit campaign,
  create the starter in the chosen folder and optionally configure store details
  and tracking. A layout review needs no store access or campaign key.

  Use when: "new CPK campaign", "set up a campaign", "scaffold and configure",
  "new funnel", "build a campaign from this URL", or "continue this campaign repo".
allowed-tools:
  - Bash
  - Read
  - Write
  - Edit
  - Glob
  - Grep
  - WebFetch
  - AskUserQuestion
---

# /next-campaigns-setup: Start or Continue a Campaign

## Using This Skill

Start with the [agent instructions](https://developers.nextcommerce.com/agent-setup/prompt.md) from Developer Docs. Read the supplied files, current directory and last handoff first. Preserve the project’s tools, versions, host and existing work.

| What you have | What to do |
|---|---|
| A URL, design or saved Map | Follow the agent instructions to identify the intended pages and offer. A saved Map alone does not require Campaigns OS. |
| An existing or cloned campaign, including a custom frontend | Continue in that repo using the agent instructions. Skip scaffolding. |
| A pinned Campaigns OS project or Build Packet (`campaign-runtime.build.json`) | Read the pinned instructions. When the installed version, campaign and packet revision match, run `npx --no-install campaigns-os next --packet <packet-path> --json` with the existing packet. Use the bundled `next-campaigns-os-setup` only when setup is due. Report any mismatch. Never reinstall, scaffold or write stage records by hand. |
| A new Campaign Page Kit (CPK) campaign | Use Phase 1 below. Store configuration in Phase 2 is optional. |
| A separate request to provision campaigns, packages or offers | Use `next-campaigns-create` with authorized Admin API access and its approval checks. |

Confirm the requested scope before writing local files. A supplied key or URL gives no permission for store access, store changes, test orders, analytics sends, deployment or publishing. Get separate authorization for those actions. Never put Admin API tokens in a campaign, log or handoff.

For installation, follow the [skills README](https://github.com/NextCommerceCo/skills#readme). Agents without native skill support can read this file directly.

## Phase 1 — Scaffold a new campaign

### Choose the project and campaign slug

Use the **current empty project directory** by default. No brand folder or `CPK_ROOT` is required. If the project uses a managed workspace, follow its existing convention. For a requested per-brand layout, use `<CPK_ROOT>/<brand-name>/` as the project directory. Resolve the root from the project or its environment and use the agreed lowercase brand slug. Ask for a path or brand only if this layout needs one. A configured environment variable alone does not select a workspace.

Reuse the supplied campaign name, campaign slug and starter family. Ask for any missing decisions together.

- Use `campaign.slug` from a supplied CampaignSpec when present. The slug identifies `src/<campaign-slug>/`. The first page can have a different path. Start the slug with a lowercase letter or digit and use only lowercase letters, digits and hyphens. Keep `spec_identity.map_id` separate for the handoff.
- Keep the chosen template. Otherwise check the [starter catalog](https://github.com/NextCommerceCo/campaign-cart-starter-templates/blob/main/templates.json) and recommend a family for the offer and pages. For example, `apollo` has a single-step checkout and `apollo-mv-single-step` handles variants. Use `landing` only for a standalone landing or presell page.

### Protect existing files

Before creating folders, installing dependencies or running the CLI, check the chosen project directory and the requested slug.

- **Stop if `src/<campaign-slug>/` already exists or `_data/campaigns.json` already contains that slug.** Report the conflict. Never use `--overwrite`. For edits, return to the existing project’s handoff.
- If the directory contains unrelated work, do not initialize it. Use a separate empty directory agreed for this campaign. Do not run setup inside a template source checkout.
- Add a new slug to an existing Page Kit project only when explicitly requested. Check the registry is readable and the local Page Kit dependency is present. Keep its package manager and lockfile. If the registry is invalid or tooling is missing, report the problem before writing.

### Run the Page Kit initializer

Run all commands from the chosen project directory. Create it if needed. For a new empty project, install Page Kit with Node.js and npm. Skip these two commands for an existing Page Kit workspace.

```bash
npm init -y
npm install next-campaign-page-kit
```

Check the installed flags with `npx --no-install campaign-init --help`. Replace the placeholders below. Set `AI_CONTEXT` to the active tool (`claude`, `codex`, `cursor` or `copilot`) or `none` to skip creating an agent file. Keep `--keep-ai-context` to preserve existing instructions.

```bash
npx --no-install campaign-init --non-interactive --json \
  --template "<template-slug>" \
  --slug "<campaign-slug>" \
  --name "<campaign-display-name>" \
  --ai-context "${AI_CONTEXT:-none}" \
  --keep-ai-context
```

Leave the key out of the initializer. Connect the campaign separately if requested.

| Exit code | Action |
|---|---|
| 0 | Check the JSON result and any warnings before reporting success. |
| 1 | Report the error and stop. |
| 2 | Ask for a valid template. |
| 3 | Report the occupied folder or registry entry and stop. |
| 4 | Check connectivity and retry once after checking the destination again. |
| 5 or 6 | Report the missing or invalid input. |
| 7 or 8 | Report the partial write or failed rollback and stop. |

If initialization fails, stop before configuration. Preserve the error without exposing keys. Do not copy a template, patch its registry or download agent files by hand to bypass a failure.

Check `campaign.sdk_version`, `writes.files_extracted`, `writes.ai_context` and `warnings`. Verify the new folder and registry entry. Report a missing SDK version or failed context write.

**For layout only, skip Phase 2 and [check the preview path](#check-the-preview-path).** Skip store, policy and tracking questions. Without a merchant key the starter uses demo pricing and checkout. Record that the campaign is demo-bound. Never place orders against the demo store or use its results to verify a merchant offer.

## Phase 2 — Configure the new campaign if requested

Connection and store details are independent. Complete only the requested steps.

### Connect the campaign

1. With approval, set `window.nextConfig.apiKey` in `src/<campaign-slug>/assets/config.js` to the public Campaign API key. Preserve other settings, including analytics keys. Use `npm run config` only in an interactive terminal. Otherwise it can exit successfully and leave the demo key in place.
2. [Build and check the preview path](#check-the-preview-path). Check the selected slug's output under `_site/` for the updated configuration without printing the key.
3. Get separate approval for store access before loading the connected preview. Keep external tracking isolated. Confirm the preview loads the updated configuration and use that key to [retrieve the campaign](https://developers.nextcommerce.com/docs/campaigns/api/campaigns/campaignRetrieve). Match `name` and `currency` to the intended campaign and compare `id` with the approved campaign ID when available.

Report the campaign as connected only after verification. If access is missing, the details conflict or the target is ambiguous, leave verification pending and confirm with the operator before testing checkout. A test order still requires separate approval.

### Gather and validate store details

Use the supplied store details and CampaignSpec first. Ask together for missing store name (`campaign.store_name`) and store URL. Leave store details pending if either is unavailable. Phone, policy links and tracking IDs are optional.

Use `campaign.footer_links[]` for policy and support links and `campaign.tracking` for tracking intent. Save `campaign.seo` for the later build. Check that supplied store and policy URLs use HTTPS and have a valid domain. Resolve invalid values before editing either file. Ask about tracking only when the user or spec requests it.

### Update the new campaign only

Read `src/<campaign-slug>/assets/config.js` and the matching `_data/campaigns.json` entry before editing. Preserve comments, other fields and every other campaign.

- In `config.js`, set `storeName` to the lowercase, hyphenated store name. Leave `apiKey` unchanged when updating store details.
- In `campaigns.json`, set `store_name` and `store_url`. Fill `store_phone` (display format), `store_phone_tel` (telephone format), `store_terms`, `store_privacy`, `store_contact`, `store_returns` and `store_shipping` from the supplied values. Use `""` for omitted optional fields.

### Tracking

For `unknown` or `not_configured`, leave tracking disabled and remove placeholder IDs. For `configured`, enable only the requested tools with real IDs. Leave any missing ID blank and its tool disabled.

| Tool | ID field in `campaigns.json` | If `config.js` uses `analytics.providers` | If it uses `analytics.destinations` |
|---|---|---|---|
| Google Tag Manager | `gtm_id` | `gtm.enabled` and `gtm.settings.containerId` | `gtm.enabled` |
| Facebook Pixel | `fb_pixel_id` | `facebook.enabled` and `facebook.settings.pixelId` | `meta.enabled` |

In SDK 0.5, `destinations` takes precedence over `providers`. Put IDs in the registry and only mirror them into the provider settings when the template uses providers. Destinations use the scripts loaded by the page.

For `custom_required`, record the requested endpoint or notes for the developer working on this project. SDK 0.5 uses a page listener such as `next.analytics.on('*', …)`. Do not add an `analytics.providers.custom` block or send events from setup. Link to the [tracking guide](https://developers.nextcommerce.com/docs/campaigns/tracking) and [SDK custom listener reference](https://cart-sdk.nextcommerce.com/latest/analytics-reference/destinations/overview/).

## Check the preview path

Leave the preview path pending until you check the build. Share `/<slug>/` only if the intended page builds there.

1. Use the requested page or read the campaign’s `entry_url` in `_data/campaigns.json`. Split at the first `?` and keep the query for the preview. For the source match, trim whitespace, surrounding slashes and a trailing `.html` (case-insensitive). Keep nested folders. For a missing or empty path, match only `src/<slug>/index.html`.
2. After the last change, use the project’s package manager to run the build with `--json`. For npm, run `npm run --silent build -- --json`. In the [build report](https://developers.nextcommerce.com/docs/campaigns/page-kit#json-build-output---json), match `pages[]` by `campaignSlug` and `inputFile`. Verify `status: "built"` and check that `outputFile` exists.
3. Check every built row across all campaigns. If another input writes the same `outputFile`, report both inputs and leave the preview pending. Only the later writer gets the `DUPLICATE_OUTPUT` warning.
4. Carry the intended preview parameters onto the matched page’s `url`. For example, `/presell.html?tier=3` selects `src/<slug>/presell.html`. If it builds at `/sale/`, check `/sale/?tier=3`. Page Kit’s local dev link adds `&debugger=true` to that query. Share a full link only after confirming the server address and that the link shows the intended page and offer.

If the build fails or the page is missing or ambiguous, report the gap and leave the preview pending.

## Handoff

Summarize the result in the project’s README or existing handoff note. Include the project directory, campaign slug, verified preview path or pending check, template, Map ID if supplied, installed Page Kit and SDK versions, file count, agent file outcome and unresolved warnings. State whether the project is demo-bound, connected or awaiting a key check. Never print the key.

Report store configuration as deferred or list the fields set and left blank. Include tracking status and any pending custom listener work. Continue with the [agent instructions](https://developers.nextcommerce.com/agent-setup/prompt.md) for the local preview and SDK wiring. After an authorized test order, follow them to compare the receipt with the saved order.
