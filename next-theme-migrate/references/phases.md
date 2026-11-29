# Phase checklists

Detail for phases 2 to 6 of `SKILL.md`. Each list is what to check and record;
the build itself follows next-theme-dev.

## Behaviour inventory (every slice)

Before building a slice, list what the live theme does on that surface:
listeners, timers, locks, transitions, focus rules, heading levels, and what
each setting or empty slot changes. Read the live theme's templates and JS, and
confirm on the live site. Give each row one status:

| Status | Means | Needs |
|---|---|---|
| CARRIED | the fork does the same | the test or check that shows it |
| DIFFERENT | the fork does something else on purpose | the reason and the owner's ruling |

A live-theme defect is a DIFFERENT row, never a behaviour to copy unless the
owner rules so.

## Settings map

One row per source setting: source id and type, fork id and type, the Spark
setting it replaces, shadows or falls back to, and where it renders. Rules:

- A Spark setting that does the same job wins; map the saved value onto it.
- A setting Spark lacks keeps the source id and type so the saved value
  carries over.
- Settings that hold product ids break silently when the merchant re-creates a
  product (the old id goes private, the card links to a 404). Re-read every
  referenced id and its public state at activation.
- Render every `{% if %}` and fallback both ways. Faults hide in empty
  settings: an empty image `src`, `href=""` on a cleared link slot, carousel
  controls with no products. Fixtures where every optional slot is blank, or
  every product has no reviews and no variants, miss these.

## Shell

- Spark's cart loader (`assets/js/spark-cart-loader.js`) and theme contract
  (`theme-contract.json`, `must_contain: id="cart-badge"`) need an element with
  `id="cart-badge"`. A header with no visible count can keep the contract with
  an inert `<template id="cart-badge"></template>`.
- Spark disables decrease at quantity 1. A check that presses decrease at 1
  tests Spark's guard, not the migrated behaviour.
- A form integration (newsletter, contact) can ship as inert markup in the
  shell and get its handler in the attribution phase. A blank provider key
  leaves it inert.
- A third-party widget the live theme hard-codes (for example a review widget)
  carries as one boolean Theme Setting that replaces the matching Spark section
  when on.

## Cart and side cart

Intro-era and custom side carts differ from Spark's in ways that recur. Decide
each and record the ruling:

| Area | Typical live theme | Spark |
|---|---|---|
| Writes in flight | blocks the whole drawer until the write returns | asynchronous; the shopper can keep acting or close the drawer |
| Upsell and bump toggles | may reset at quantity 2 or more | may re-check any line |
| Free lines | bumps added as ordinary lines | presents every `isUpsell` line as a gift (Spark 1.6.0), while a matching Offer in the dashboard is what zeroes the price; add bumps without `isUpsell` |
| Reward goals | per-store order (gift first or shipping first), often per currency | one default order and pair of thresholds |
| Empty or gift-only footer | `pointer-events: none`, still keyboard-reachable | inert |
| Closed drawer with lines | may stay Tab-reachable | inert |
| Drawer open timing | after the add returns | in the click, before the add is forwarded |
| Product identity | often the first child variant's id; a standalone product cannot be added | a standalone product adds by its own id |

When the live drawer blocks during writes and the fork adds bumps, an
auto-added gift or reward goals, rebuild those guarantees on purpose: one
decision function for every bump write (the shopper's last choice plus the
latest accepted cart decide, never what is on screen), and checkout held until
every outstanding write is accepted. Test ordered pairs of actions against an
independent basket model. Read the offer rules from the live theme's source
and a live probe before writing the build order.

A cart write answered `{success: true, cart: null}` is not an accepted write.
A brand-new empty cart can answer `currency: null`.

## Product pages

- Keep every `product.<key>.html` file name; products select templates by key.
- List the product metadata keys the live templates read; fixtures need
  products with and without each.
- Reviews fixtures need products with reviews and with child variants, or a
  widget bound to the first child's id passes by accident.

## Routes

Per route: live status and visible content, preview status and visible
content, and the owner's ruling when they differ. Include the routes from the
brief's gap table, the error pages, a missing product, category, page and blog
post, and one request in each non-default language. Platform-owned pages (login
redirects, checkout landings) are identified as the same platform page on both
sides, not by theme.
