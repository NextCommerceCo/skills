# Activation runbook

Write this per store in the theme repo before activation day, and run it with
the owner. Activation and rollback are the owner's actions in the dashboard.

Terms: **old theme** is the live theme today; **new theme** is the preview
built from the fork; **readback** is a fresh read-only pull of a theme compared
file by file with what should be there.

## 1. Before the day

1. **Identity.** The new theme holds the recorded commit. Run next-theme-dev's
   `scripts/theme-deploy.py readback --theme-id <new> --commit <sha>`: it
   compares only the paths ntk pushes, with the final newline dropped (the
   store strips it on readback, observed), and leaves settings data aside. It
   must pass. ntk push never deletes remote files, so every remote-only file it
   lists is either under `checkout/` or has an owner decision and is removed
   from the new theme before publishing; a diagnostic template left there goes
   live. Record the commit.
2. **Proof.** Every row of the chosen proof tier passes or has an accepted
   difference. Link the proof.
3. **Freeze the rollback target.** Pull the old theme read-only and compare it
   with the phase 0 pull: `diff -r <phase 0 pull> <fresh pull>`, leaving
   `configs/settings_data.json` to step 4. If the phase 0 pull is gone, re-run
   `migrate-inventory.py` on the fresh pull and compare `source.tree_sha256`
   (it leaves out settings data) with the baseline; where it differs, compare
   `source.file_sha256` entry by entry, skipping `configs/settings_data.json`. A difference means the merchant changed the
   old theme: carry those changes or record why not.
4. **Re-sync settings.** The new theme carries saved values from the day they
   were copied.
   - Start from `configs/settings_data.json` in the fresh old-theme pull, never
     the repo copy. Uploads, menus and product picks live only there.
   - Overlay only the keys the settings map adds or renames.
   - Diff against the old theme's file: every `uploads/` path, menu and
     product id still matches, and every referenced product is still public.
   - Copy the rebuilt file into the repo as `configs/settings_data.json` and
     commit it alone; the guard pushes committed files only. Push that commit
     to the new theme with `--include-settings-data`, with the owner's yes,
     and read back with the same flag.
5. **Store-level items no theme carries.** The owner confirms the store's
   checkout design in the dashboard is the intended one. List store pages the
   new theme links to that do not exist yet, and decide each.
6. **Smoke test** on the preview, headless, analytics hosts blocked, no order:
   home, a category, a product, add to cart, the drawer, the checkout link, in
   every language and every currency the store sells.

## 2. Activation (owner)

1. Pick the store's quietest hour.
2. Publish the new theme in the dashboard.
3. Allow for the page cache before judging what the store's own domain serves
   (next-theme-dev, "Full-Page Caching" and "Cache Issues").

## 3. First 15 minutes

1. Page assets load from the new theme's path.
2. Home, a product, the drawer and the checkout link work in each language.
3. In a fresh session add one product; the drawer and the cart count agree.
   No order.
4. The owner confirms in their own analytics tools that page views and adds to
   cart arrive. Your checks blocked analytics hosts and cannot see this.
5. Read back the new theme with `theme-deploy.py readback --include-settings-data`
   at the settings commit: theme files and the re-synced settings both match.

## 4. First 24 hours

- Orders and add-to-cart rate against the same weekday the week before.
- Payment errors and support tickets that mention cart or checkout.
- Theme editor edits now land on the new theme. Note them: a rollback leaves
  them behind.

## 5. Rollback

Roll back if adding to cart fails, the checkout link breaks, payment errors
rise, events stop arriving, or a page is visibly broken in any language.

1. The owner publishes the old theme again. The push guard never wrote to it,
   and step 1.3 shows it unchanged.
2. Wait out the page cache, then confirm assets load from the old theme's path.
3. The new theme stays unpublished for the fix. Re-run the affected proof rows
   before trying again.
4. Copy across by hand any theme editor edits made while the new theme was
   live.
