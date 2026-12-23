# Campaign Setup and Continuation

You can start with a design, an offer sheet, a web address or a saved Map.
The [campaign guide in Developer Docs](https://developers.nextcommerce.com/docs/agent-setup)
helps you and your coding assistant decide what to build. If you already have
a campaign, open its project and continue there. A saved Map alone does not
require installing Campaigns OS.

For a new Campaign Page Kit project, this skill creates the starter files in
your current empty folder. You can review the layout before you have a store
or campaign key. If your team keeps a separate folder for each brand, tell
the assistant which workspace and brand to use.

## What you need

Use a coding assistant with Node.js and npm available. See the
[installation guide](../README.md) to add this skill.

| For a new campaign | Example |
|---|---|
| Campaign name | Grounding Mat |
| Campaign slug | grounding-mat |
| Starter template | Apollo for a one-page checkout, or Apollo MV for product variants |

If you don't know which template fits, describe your offer and the options
shoppers need to choose. Your assistant can recommend one.

## How to ask

> Set up Grounding Mat in this empty folder. Use grounding-mat as the slug
> and Apollo for checkout. I only want to review the layout for now.

> Continue the campaign in this project. Use my saved Map and keep the
> existing tools and hosting.

To add store details, provide the store name and web address. You can also
supply a support phone number, policy links and tracking IDs.

When you're ready to connect checkout, use the campaign's public API key.
With your approval, the assistant rebuilds the pages and checks the campaign
name, currency and ID when available. If it can't confirm the campaign,
it leaves the check pending. Test orders require separate approval.

## What happens next

The assistant checks where the first page was built. For example, a campaign
with the slug `grounding-mat` might open at `/grounding-mat/presell/`.
If it can't verify the path, it tells you what's missing.

The handoff lists the files created, pending settings and whether the campaign
still uses demo data. Follow the
[campaign guide](https://developers.nextcommerce.com/docs/agent-setup)
for a local preview, connecting the cart and checking an authorized test order.
For custom analytics, the handoff records what your developer needs to
implement using the [tracking guide](https://developers.nextcommerce.com/docs/campaigns/tracking).

## Safety

- The skill stops if the campaign folder or its entry in the project already exists.
  An existing Campaigns OS Build Packet stays with the project's pinned tools.
- A demo campaign uses the demo store's prices and checkout. Use it only for
  layout review. Never place orders against it.
- Campaign keys and store details appear in local files as plain text.
  Review those files before sharing. Never supply an Admin API token for setup.
- Setup leaves tracking disabled unless you request it and supply real IDs.
  Sending analytics, placing test orders and publishing require separate approval.
