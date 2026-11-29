# Proof tiers

Proof compares the preview against the live theme. Every check has three
outcomes: PASS, FAIL, INCONCLUSIVE. Inconclusive never counts as pass: an
incomplete recording, a reset, a timeout or a transient 5xx is re-recorded. A
row passes only when every observer agrees.

## Choosing a tier

The owner picks the tier in phase 7, before recording.

| Tier | Checks | Fits |
|---|---|---|
| Light | visual, route and event checks | the cart is close to Spark's stock behaviour and attribution is app pixels only |
| Full | differential recordings of live against preview, per row | the side cart carries revenue logic (bumps, gifts, reward goals, per-currency thresholds) or event payloads must match exactly |

Full costs far more to build and run than the theme slices it proves. Choose
it only where a missed difference would cost the store money or attribution.

## Light tier

- **Visual.** Capture each route at 390, 768 and 1440 on the live theme and the
  preview, including open states, and compare with next-theme-dev's geometry
  gate. Fine visual detail settles on the preview with the owner: keep a
  preview pass list where each item is FIX or DECLARE.
- **Routes.** The phase 6 route table, re-run on the final build.
- **Events.** For each shopper action in the phase 3 oracle, the preview
  publishes the same event names with the same ids and the same payload values
  at the recorded field paths.

## Full tier: differential rows

Each row runs one stimulus on the live theme and on the preview and compares
named observers (events, cart state, drawer text, storage, page content). A
row written as absolute expected values can assert things the live theme does
not do; a differential row cannot.

- Pin every choice that could change a verdict: viewport, how an item is
  added, quantities, network delay, scroll offsets, press timings. Give every
  fixture field one stated value. Name pages by path, not by description.
- Add a self-check: live against live must report no differences, or every
  row is suspect. Add negative controls (a build without `{% pixels %}`,
  swapped reward goals, a bump added as `isUpsell`); each must FAIL for its
  intended reason. Negative-control pushes need the owner's yes.
- Arm the in-page recorder before page scripts run (a before-load init script
  in a headless browser), behind a proxy that blocks analytics hosts.
- Assert event fields at exact paths taken from recordings, with a stated rule
  for which event instance counts.
- Read text as a shopper does: DOM order, whitespace collapsed once, every
  visible instance. Parse numbers locale-aware (some locales write a decimal
  comma).
- Stimuli the preview cannot produce (a currency the store does not sell, an
  exact-boundary basket, a redeemable discount) become repo unit tests with
  stated fixtures. Page-cache behaviour is checked after publishing, by
  fetching served pages once the cache has turned over.

## Instrument failure modes

A record-and-compare instrument can report a false PASS. Test for each:

| Failure | Guard |
|---|---|
| Both sides empty or blank compare equal | require non-empty acquisition per observer |
| Recording from the wrong theme or stimulus | derive the theme from page assets on every document; one run id per paired recording |
| Normalisation rewrites analytics values | compare analytics strings exactly; only money and quantity as decimals; strip only the preview parameter from URLs |
| Recorder turns `NaN` or `undefined` into `null` or absent | record type alongside value |
| Inert or commented snippets counted as loaded | count only executable scripts |
| Only the first difference reported | report every difference per row |

Hold the instrument to a stricter bar than theme code: do not rely on it while
it has known test gaps.
