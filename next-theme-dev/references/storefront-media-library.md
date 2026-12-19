# next-theme-dev: Theme Media in Storefront > Assets

Companion to `SKILL.md`. Load this file before adding, moving, or linking a
theme's video, photography, or logos. Paths below (`references/...`,
`scripts/...`) are relative to the skill directory.

## Theme Media in Storefront > Assets

**Standard:** a theme's large media lives in the store's media library,
**Storefront > Assets**, which serves files from the store CDN. Templates link
to the CDN address of each file. The theme's `assets/` directory keeps code,
fonts, icons, and the exceptions listed below.

Bundled video and photography make a theme hundreds of megabytes. Every pull,
push, sync diff, readback, and git clone then carries that weight, and the
"Sync Before Editing" compare in `SKILL.md` slows down with it. With media in
the library, the theme stays a few megabytes of templates, CSS, and JS.

### What goes where

| Storefront > Assets (link by CDN address) | Theme `assets/` (link with `asset_url`) |
|---|---|
| Video (`.mp4`) | Theme CSS and JS, including the committed `assets/main.css` |
| Photography: heroes up to 2,000 px wide, lifestyle, product, and PDP imagery | Fonts (see "No relative `url()` to assets inside stylesheets" in `SKILL.md`) |
| Logos, press logos, badges, and illustrations | Icons and small UI SVGs, preferably inline |
| Any other media a template names in code | Images that Theme Editor settings select (see "Exceptions") |
| | Heroes that must stay wider than 2,000 px (see "Limits and processing") |

### Requirements

- **API key with library scopes.** Create or edit the OAuth app in Storefront
  admin under **Settings > API Access** and enable `assets:read` and
  `assets:write`. These are separate from the `themes:read` and
  `themes:write` scopes Theme Kit uses; the cleanup step also needs
  `themes:write`. Keep the key in an environment variable such as
  `NEXT_ADMIN_API_TOKEN`; never write it into the theme, a manifest, or a
  commit.
- **No `ntk watch` from staging through cleanup.** `ntk watch` uploads every
  file added or changed under the checkout and deletes the store file when a
  local file is removed. Staging exports under `assets/` (Step 3) would upload
  them to the theme, and removing them later would delete store files. Stop
  any running watch before Step 3 and keep it stopped until Step 8 is
  finished. Name files in every `ntk push` (never a bare push) so staged
  exports are never sent.
- **Operator approval.** An upload writes to the store's shared media
  library, and the cleanup step deletes theme files. Before uploading, show
  the operator the store and the list of file names, and get explicit
  confirmation. Before any delete, follow "Remove old theme copies" below.
  Uploads alone change nothing a visitor sees until a template links to them,
  and that template push still goes through the "Live Theme Mutation Approval
  Gate".

### Step 1: Inventory

List every media reference in the theme and the file behind it:

```bash
grep -rnoE "['\"][^'\"]+\.(mp4|webm|jpe?g|png|webp|gif|svg)['\"][^}]*\|asset_url" \
  templates partials layouts
grep -rnE "\|add:[^}]*\|asset_url" templates partials layouts
```

The second search finds names built with `add:`, such as
`{{ 'img/example-store/step-'|add:step.slug|add:'.jpg'|asset_url }}`. Each
one stands for every value it can produce; list them all.

Record the mapping in the asset manifest kept outside `assets/` (for example
`docs/<store>-asset-manifest.json`). Image entries use the fields
`scripts/validate-theme-assets.py` requires (see "Manifest pattern" in
`references/design-to-theme.md`) plus `library_name` and, after upload,
`cdn_url`; the validator accepts those two extra fields. Video entries record
`path`, `library_name`, and `cdn_url` in a separate `videos` list, because the
validator checks images only. Leave out the exceptions below.

### Step 2: Name files for a flat library

The library has no folders. Encode the folder in the name by replacing each
`/` in the theme asset path (without the `assets/` prefix) with `--`:

| Theme file | Library name |
|---|---|
| `assets/img/example-store/hero.jpg` | `img--example-store--hero.jpg` |
| `assets/img/example-store/logos/press-logo.svg` | `img--example-store--logos--press-logo.svg` |
| `assets/video/example-store/demo.mp4` | `video--example-store--demo.mp4` |

Use lowercase names without spaces, at most 200 characters. The name is part
of the CDN address, so it must stay unique in the store's library.

### Step 3: Prepare files

**Limits and processing** (verified on a live store, December 2026):

| Type | Limit | What the library does |
|---|---|---|
| Images | 10 MiB | Scales images down to 2,000 px wide. Recompresses many JPGs and PNGs. Returns SVG and WebP byte-identical. |
| `.mp4` | 100 MiB | Serves the uploaded file. |

- Export photography at 2,000 px wide or less. A hero that must stay wider
  remains a theme asset; otherwise export it at 2,000 px and move it.
- Use WebP or SVG where the bytes must not change.
- Compress video over 100 MiB before upload. For any other file type, make one
  test upload and check the result before relying on it.
- Run `scripts/validate-theme-assets.py` on the image exports while they still
  sit under the checkout's `assets/` (the validator reads files there). It
  checks image types only (`.gif`, `.ico`, `.jpg`, `.jpeg`, `.png`, `.svg`,
  `.webp`). Check video by hand: an `.mp4` file, under 100 MiB, that plays.
  The local copies are working files: confirm `ntk watch` is stopped before
  staging them, and do not push them.

### Step 4: Upload

Upload one file per request with multipart field `file`. The file name sent
becomes the library name:

```bash
STORE="https://<store-subdomain>.29next.store"
curl -sS -X POST "$STORE/api/admin/assets/" \
  -H "Authorization: Bearer $NEXT_ADMIN_API_TOKEN" \
  -H "X-29next-API-Version: 2024-04-01" \
  -F "file=@assets/img/example-store/hero.jpg;filename=img--example-store--hero.jpg"
```

A `201` response returns the asset's `id`, `name`, and `file`. `file` is the
CDN address:

```text
https://cdn.29next.store/media/<store-subdomain>/uploads/<file name>
```

Check that `name` and the last part of `file` both equal the name you sent.
If either differs, the library changed it: stop, find the conflict with the
list call below, and do not link an address you did not expect.

**Before a batch, check what is already there.** Library names are not
unique, and the `?name=` filter matches case-insensitive substrings, so a
filtered list is not proof that a name exists or is free. Build the full
listing with the Step 5 script and compare each name exactly (case-sensitive):

| Exact matches | Action |
|---|---|
| 0 | Upload. |
| 1 | Reuse it only after proving its content matches the export (Step 7, check 1). JPG and PNG are recompressed, so a match cannot be proved byte for byte: upload the export under a new name (for example `...--hero-v2.jpg`) instead. |
| More than 1 | Stop. Do not upload or link that name until the operator has decided which asset is correct and the others are renamed or removed. |

After the batch, run the listing again: every uploaded name must appear
exactly once.

### Step 5: List what is in the library

`GET` on the same endpoint lists the library with the same headers. Results
are cursor-paginated: follow `next` until it is `null`. Each result carries
`id`, `name`, and `file`.

The script below sends the API key only to the store's own
`/api/admin/assets/` path over HTTPS. It refuses a `next` link that leaves
that origin or path, and it refuses redirects. It writes every asset under
its exact name, keeps all assets that share a name, lists those names on
stderr, and exits with status 3 when there are any.

```bash
python3 - "$STORE" > library.json <<'PY'
import json, os, sys, urllib.error, urllib.parse, urllib.request

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, "refusing redirect to " + newurl, headers, fp)

base = urllib.parse.urlparse(sys.argv[1].rstrip("/") + "/api/admin/assets/")
if base.scheme != "https":
    sys.exit("store URL must be https")

def safe(next_url, current):
    url = urllib.parse.urljoin(current, next_url)
    p = urllib.parse.urlparse(url)
    if (p.scheme != "https" or p.hostname != base.hostname
            or p.port not in (None, 443) or not p.path.startswith(base.path)):
        sys.exit("refusing pagination link outside the store API: " + next_url)
    return url

opener = urllib.request.build_opener(NoRedirect)
headers = {
    "Authorization": "Bearer " + os.environ["NEXT_ADMIN_API_TOKEN"],
    "X-29next-API-Version": "2024-04-01",
}
url, found = base.geturl(), {}
while url:
    page = json.load(opener.open(urllib.request.Request(url, headers=headers)))
    for a in page["results"]:
        found.setdefault(a["name"], []).append({"id": a["id"], "file": a["file"]})
    url = safe(page["next"], url) if page.get("next") else None
json.dump(found, sys.stdout, indent=2, sort_keys=True)
dupes = sorted(n for n, items in found.items() if len(items) > 1)
for name in dupes:
    print("duplicate name:", name, file=sys.stderr)
sys.exit(3 if dupes else 0)
PY
```

Write `library.json` to a scratch or `docs/` location, not under `assets/`.
Before rewriting templates, confirm that every name in the manifest appears
in it exactly once and that its `file` is the `cdn_url` recorded for it.

### Step 6: Link templates to the CDN

Replace each moved reference with its absolute CDN address and drop
`|asset_url`. `asset_url` resolves a path inside the theme, so it is wrong for
a library file.

```django
{# Before #}
<img src="{{ 'img/example-store/hero.jpg'|asset_url }}" width="2000" height="1125" alt="...">
{# After #}
<img src="https://cdn.29next.store/media/<store-subdomain>/uploads/img--example-store--hero.jpg" width="2000" height="1125" alt="...">

{# Names built with add: keep add: and lose asset_url #}
{{ 'https://cdn.29next.store/media/<store-subdomain>/uploads/img--example-store--step-'|add:step.slug|add:'.jpg' }}
```

- A dynamic part must not contain `/`; it has to produce a name that exists in
  the library.
- Use the same addresses in `<video>`, `<source>`, `poster`, `srcset`, and
  inline `style` attributes.
- Keep `asset_url` for theme CSS and JS, fonts, and the exceptions below.
- **Keep the address prefix in one place.** Generate the rewritten addresses
  from one prefix constant in the rewrite script or manifest, and do not type
  CDN addresses into templates by hand. If the media host changes later, for
  example to put an image optimisation service in front of the CDN, the change
  is one exact-prefix replacement followed by the checks in Step 7. No such
  service is in place today.
- The CDN sends `Cache-Control: public, max-age=2592000` (30 days). To change
  a file, upload it under a new name (for example `...--hero-v2.jpg`) and
  relink; a replacement under the same name can keep serving the old copy for
  up to 30 days.
- The CDN sends `Access-Control-Allow-Origin: *`, so `crossorigin` use from
  the storefront works.

After the rewrite, `grep -rn "asset_url" templates partials layouts` should
show only CSS, JS, fonts, icon files (such as the favicon and icon SVGs), and
the exceptions.

### Exceptions that stay in the theme

- **Images Theme Editor settings select.** `configs/settings_data.json`
  stores them as `themes/<id>/assets/<file name>`, and a theme asset address
  drops the folder. They belong to the theme and to the merchant's saved
  settings: leave them as theme assets, do not rewrite their values, and never
  delete their files during cleanup.
- **Heroes wider than 2,000 px** that must keep their width, because the
  library scales images down to 2,000 px.
- **Fonts**, per the font rule in `SKILL.md`.

### Step 7: Verify

1. **Each CDN copy against the original.** SVG and WebP must match the
   original byte for byte (compare SHA-256). JPG and PNG may be recompressed
   or scaled: check the served dimensions and compare them by eye. For video,
   compare byte size and hash, and investigate any mismatch.
2. **Headers.** A `HEAD` on each address returns `200`,
   `Access-Control-Allow-Origin: *`, and `Cache-Control: public, max-age=2592000`.
3. **Pages.** After the approved template push, crawl every affected page on
   the preview URL at desktop, tablet, and mobile widths. Collect every media
   address in the served HTML and the rendered DOM (`src`, `srcset`, `poster`,
   `<source>`, inline `url()`), scroll lazy sections into view, and confirm
   each address returns `200`. No page may still request a moved file from
   the theme.

### Step 8: Remove old theme copies

Removing the local copies and pushing does not remove the store's copies:
`ntk push` never deletes, so moved files stay on the store theme. Theme Kit
has no delete command. `ntk watch` does delete a store file when its local
file is removed, so do not run watch while removing local copies.

Delete a store theme file with the Admin API (`themes:write`):

```bash
curl -sS -X DELETE "$STORE/api/admin/themes/<theme_id>/templates/?name=assets/img/example-store/hero.jpg" \
  -H "Authorization: Bearer $NEXT_ADMIN_API_TOKEN" \
  -H "X-29next-API-Version: 2024-04-01"
```

**`?name=` behaves differently on GET and DELETE.** GET on this endpoint
ignores `?name=` and returns every file, which is why a single-file `ntk pull`
fails (see "Preamble — Environment Check" in `SKILL.md`). DELETE honours it:
tested on a live store in December 2026, it removed only the named file. The
filter is not in the published schema, so a platform change could alter it,
and a DELETE that ignored it could remove more than one file. Run the canary
below on the same store before every cleanup.

**Canary first**, on the inactive theme, in this order:

1. **Back up.** Pull the whole theme into scratch (the fail-fast pull in "Sync
   Before Editing"). This is the backup and the baseline.
2. **Pick a name that does not exist.** A push to an existing path updates
   that file, so a fixed name could overwrite a real one. Generate a unique
   name, for example
   `assets/delete-canary-$(python3 -c 'import uuid; print(uuid.uuid4().hex)').css`,
   and confirm the backup has no file at that path.
3. **Push only the canary**, through the "Live Theme Mutation Approval Gate".
   Pull again and confirm the only change from the backup is the new canary.
4. **DELETE the canary by name.** Pull again and confirm the theme matches the
   backup exactly: the canary is gone and nothing else is missing or changed.

Stop at the first step that does not hold. Remove the local canary file
afterwards; watch is already stopped (see "Requirements").

Only delete a real file when all of these hold:

- The theme is **inactive**. Never delete files from the active theme.
- Step 7 passed, and a search of the full theme (templates, partials,
  layouts, CSS, JS, and `configs/settings_data.json`) and of the served HTML
  finds no reference to the file.
- The file is not a settings-selected image.
- The operator approved the exact list of paths. A delete cannot be undone,
  so keep a copy of each file (in git or a full pull) before deleting it.

After the canary, delete one real file, pull the whole theme into scratch,
and confirm that only that file is gone before deleting the rest. Pull and
compare again after the batch.
