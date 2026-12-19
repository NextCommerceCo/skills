# Theme Migration to Spark

Moves a Next Commerce store from its current storefront theme, either Intro
Bootstrap or a custom theme, to Spark, NEXT's default theme. Your assistant
builds the new theme next to the live one, checks it against the live store
page by page, and hands you a step-by-step plan for switching over. Shoppers
see nothing until you publish the new theme yourself.

It works with [Theme Live-Site Handoff](../next-theme-design/), which records
how the live pages look, and [Theme Development](../next-theme-dev/), which
builds and uploads the theme. Moving a store from Shopify is a different job
with its own skill.

## What You Get

| Stage | What you receive |
|---|---|
| Start | A plain report on the current theme: what kind it is, which pages it has, which settings and translations it uses, which outside scripts it loads, and features it seems to have (side cart, upsells, gifts, reviews) for you to confirm |
| Build | A new, unpublished theme on your store, built in stages: page frame, analytics, cart, product pages, then the remaining pages |
| Checks | Side-by-side comparisons with the live store at phone, tablet and desktop widths, a list of every page address and what it shows, and a check that the new theme sends the same analytics events, with the same details, as the live theme (you confirm delivery in your own analytics tools at switch-over) |
| Switch-over | A runbook: what to check the day before, how to publish, what to watch in the first day, and how to switch back |

> [!IMPORTANT]
> Your live theme is never changed. The assistant only uploads to the new,
> unpublished theme and, for its videos, photos and logos, to your store's
> media library (Storefront > Assets), and only after you say yes. Changing saved theme settings
> and publishing the new theme also need your yes, and publishing is done by
> you in the dashboard.

## What You Need

| Item | Why |
|---|---|
| Who approves for the store | Uploads, media library uploads, settings changes and the switch-over need that person's yes |
| A theme access key for the store, with the assets permissions (read and write) | To read the live theme, upload the new one, and put its videos, photos and logos in your store's media library |
| The list of apps installed on the store | The theme key cannot see apps; read them from Apps in the dashboard |
| A copy of the Spark theme | The starting point for the new theme |
| A browser your assistant can drive in the background | For screenshots and checks; nothing is ordered |
| Theme Development and Theme Live-Site Handoff installed | This skill hands work to both |

## How to Ask

Ask your AI assistant something like:

> Use next-theme-migrate to move our store from its current theme to Spark.
> I approve uploads to a new unpublished theme. Start with the report on the
> current theme.

The assistant works through the stages in order and stops at the end of each
one to show you what it found. You will be asked to decide things such as
which outside scripts to keep, how pages the old theme left blank should look,
and how closely each detail must match.

> [!IMPORTANT]
> Checkout looks the same for every theme on your store, because its design is
> set in the dashboard, not in the theme. Before switching over, confirm in the
> dashboard that the checkout design is the one you want.

## What It Will Not Do

- Change your live theme, products, offers, apps or checkout design.
- Place orders or sign up to your newsletter with real details.
- Send test traffic to your analytics tools; it blocks them during checks.
- Publish the new theme. You do that, with the runbook in hand.

## Install

Install this skill together with Theme Development, Theme Live-Site Handoff and
Theme Figma Handoff. The [repo README](../README.md) shows how.
