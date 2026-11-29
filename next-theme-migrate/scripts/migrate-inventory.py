#!/usr/bin/env python3
"""Phase 0 inventory for moving a NEXT store's Intro Bootstrap or custom theme to Spark.

Reads a pulled source theme and a Spark checkout, both read-only and offline,
and writes inventory.json and migration-brief.md to --out. Standard library only.

Exit codes: 0 written, 1 bad input, 2 refused (output folder inside an input).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

SCHEMA = "next-theme-migrate/inventory/v1"
THEME_DIRS = ("assets", "checkout", "configs", "layouts", "locales", "partials", "sass", "templates")
SETTINGS_DATA = "configs/settings_data.json"
DTL_DIRS = ("layouts", "templates", "partials")
# config.yml holds the theme API key: never read, hash or list it.
SKIP_NAMES = {"config.yml", ".DS_Store"}

# Partial names shipped by stock Intro Bootstrap. Overlap separates a near-stock
# Intro theme from a custom theme built on it.
INTRO_STOCK_PARTIALS = {
    "account_only", "alert_messages", "announcement_bar", "cart_content", "cart_summary",
    "catalogue_filters", "footer", "footer_logo", "form_field", "form_fields", "main_logo",
    "nav_lang_currency_switcher", "pagination", "product_carousel", "product_carousel_fit",
    "recommended_products", "search", "side_cart", "social_links",
}

ROUTE_HINTS = {
    "index.html": "/",
    "cart.html": "/cart/",
    "search.html": "/search/?q=<term>",
    "catalogue/index.html": "/catalogue/",
    "catalogue/category.html": "a category URL",
    "catalogue/product.html": "a product URL",
    "blog/index.html": "/blog/",
    "blog/post.html": "a blog post URL",
    "pages/page.html": "each page record (terms, privacy, contact, ...)",
    "403.html": "a forbidden response",
    "404.html": "a missing path, plus a missing product, category and page",
    "500.html": "a server error",
}

BEHAVIOURS = {
    "side_cart": r"side[_ -]?cart|cart[_ -]?drawer|mini[_ -]?cart|cart[_ -]?modal",
    "upsell": r"upsell|cross[_ -]?sell",
    "order_bump": r"\bbumps?\b|order[_ -]?bump|order[_ -]?protection|shipping[_ -]?protection",
    "gift_or_progress_bar": r"free[_ -]?gift|gift[_ -]?product|progress[_ -]?bar|free[_ -]?shipping[_ -]?(?:goal|threshold)",
    "reviews": r"reviews?\b|rating|loox|judge\.me|yotpo|okendo|stamped",
    "subscriptions": r"subscription|subscribe[_ -]?(?:and|&)[_ -]?save|selling[_ -]?plan",
}

PIXEL_SIGNATURES = {
    "meta_pixel": r"\bfbq\s*\(",
    "google_tag": r"\bgtag\s*\(|googletagmanager\.com",
    "tiktok_pixel": r"\bttq\.",
    "klaviyo": r"klaviyo",
    "pinterest_tag": r"\bpintrk\s*\(",
    "snap_pixel": r"\bsnaptr\s*\(",
}

IGNORED_HOSTS = {"www.w3.org", "w3.org", "schema.org", "www.schema.org"}
TAG_RE = re.compile(r"\{%-?\s*([a-z_]+)")
T_RE = re.compile(r"""\{%-?\s*t\s+(?:(['"])([^'"]+)\1|([^\s%]+))""")
APP_HOOK_RE = re.compile(r"""\{%-?\s*app_hook\s+['"]([^'"]+)['"]""")
HOST = r"([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,})"
URL_RE = re.compile(r"(?:^|(?<=[\"'(=\s]))(?:https?:)?//" + HOST, re.M)
SCRIPT_SRC_RE = re.compile(r"""<script\b[^>]*\bsrc\s*=\s*["']([^"']+)""", re.I)
SCRIPT_BLOCK_RE = re.compile(r"<script\b[^>]*>(.*?)</script>", re.I | re.S)
COMPILED_NAME_RE = re.compile(r"\.min\.|bundle|vendor|chunk|jquery|bootstrap|slick", re.I)


class InputError(Exception):
    pass


def theme_files(root: Path) -> list[str]:
    files = []
    for name in THEME_DIRS:
        base = root / name
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*")):
            if path.is_symlink() or not path.is_file() or path.name in SKIP_NAMES:
                continue
            files.append(path.relative_to(root).as_posix())
    return files


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def load_json(path: Path, warnings: list[str]):
    if not path.is_file():
        return None
    try:
        return json.loads(read(path).lstrip("﻿"))
    except json.JSONDecodeError as exc:
        warnings.append(f"{path.name}: not valid JSON ({exc.msg}); treated as empty")
        return None


def file_hashes(root: Path, files: list[str]) -> dict[str, str]:
    return {f: hashlib.sha256((root / f).read_bytes()).hexdigest() for f in files}


def tree_sha256(hashes: dict[str, str]) -> str:
    lines = "".join(f"{h}  {f}\n" for f, h in hashes.items() if f != SETTINGS_DATA)
    return hashlib.sha256(lines.encode()).hexdigest()


def dtl_texts(root: Path, files: list[str]) -> dict[str, str]:
    return {f: read(root / f) for f in files if f.split("/")[0] in DTL_DIRS and f.endswith(".html")}


def manifest_name(root: Path, warnings: list[str]) -> str:
    data = load_json(root / "manifest.json", warnings)
    return str(data.get("name", "")) if isinstance(data, dict) else ""


def classify(root: Path, files: list[str], texts: dict[str, str], warnings: list[str]) -> dict:
    name = manifest_name(root, warnings)
    layouts = "".join(t for f, t in texts.items() if f.startswith("layouts/"))
    core_js = sorted(f for f, t in texts.items() if re.search(r"\{%-?\s*core_js\b", t))
    spark, intro = [], []
    if "spark" in name.lower():
        spark.append(f"manifest.json names {name!r}")
    if re.search(r"\{%-?\s*pixels\s*-?%\}", layouts):
        spark.append("layouts use {% pixels %}")
    if any(re.search(r"<spark-[a-z-]+", t) for t in texts.values()):
        spark.append("templates use <spark-*> components")
    if any(re.match(r"assets/js/spark-[^/]+\.js$", f) for f in files):
        spark.append("assets/js/spark-*.js present")
    if (root / "theme-contract.json").is_file():
        spark.append("theme-contract.json present")
    if core_js:
        intro.append("{% core_js %} in " + ", ".join(core_js))
    if "intro" in name.lower():
        intro.append(f"manifest.json names {name!r}")
    if (root / "sass" / "main.scss").is_file():
        intro.append("sass/main.scss present (Intro SCSS build)")
    if {"assets/js/theme.js", "assets/js/bootstrap.bundle.min.js"} <= set(files):
        intro.append("assets/js/theme.js with bootstrap.bundle")
    partials = {Path(f).stem for f in files if f.startswith("partials/")}
    overlap = len(partials & INTRO_STOCK_PARTIALS)
    if "spark" in name.lower() or (len(spark) >= 2 and not core_js):
        family, reasons = "spark", spark
    elif intro:
        family, reasons = "intro-derived", intro
    else:
        family = "custom"
        reasons = ([f"one Spark marker is not enough to classify as Spark: {spark[0]}"] if spark
                   else ["no Spark or Intro Bootstrap markers found"])
    return {
        "family": family,
        "reasons": reasons,
        "other_markers": {"spark": spark if family != "spark" else [], "intro": intro if family != "intro-derived" else []},
        "intro_stock_partials_present": overlap,
        "intro_stock_partials_total": len(INTRO_STOCK_PARTIALS),
        "custom_partials": len(partials - INTRO_STOCK_PARTIALS),
        "note": "{% core_js %} alone does not separate near-stock Intro from a custom theme built on it; "
                "read the stock-partial overlap and the compiled bundles too.",
    }


def template_set(root: Path) -> set[str]:
    base = root / "templates"
    return {p.relative_to(base).as_posix() for p in base.rglob("*.html") if p.is_file()} if base.is_dir() else set()


def templates(source: Path, spark: Path) -> dict:
    src, ref = template_set(source), template_set(spark)
    gaps = [{"template": t, "route_hint": ROUTE_HINTS.get(t, "confirm the route"),
             "flag": "check live: may serve blank"} for t in sorted(ref - src)]
    source_only = []
    for t in sorted(src - ref):
        base = re.sub(r"\.[^./]+\.html$", ".html", t)
        alt = base != t and base in ref
        source_only.append({"template": t, "alternate_of": base if alt else None,
                            "note": "alternate template: keep this file name so records that select it keep working"
                            if alt else "no Spark template at this path: build it on Spark or record why not"})
    return {"source": sorted(src), "spark": sorted(ref), "both": sorted(src & ref),
            "platform_routes_without_source_template": gaps, "source_only": source_only}


def walk_schema(node, group: list[str], out: dict) -> None:
    if isinstance(node, dict) and "name" in node and "type" in node:
        out[str(node["name"])] = {"type": node.get("type"), "group": " / ".join(group), "label": node.get("label")}
    elif isinstance(node, dict):
        for key, value in node.items():
            walk_schema(value, group + [str(key)], out)
    elif isinstance(node, list):
        for item in node:
            walk_schema(item, group, out)


def settings_of(root: Path, warnings: list[str]) -> tuple[dict, dict]:
    schema: dict = {}
    walk_schema(load_json(root / "configs" / "settings_schema.json", warnings) or {}, [], schema)
    data = load_json(root / "configs" / "settings_data.json", warnings) or {}
    if isinstance(data.get("current"), dict):
        data = data["current"]
    return schema, data if isinstance(data, dict) else {}


def settings(source: Path, spark: Path, warnings: list[str]) -> dict:
    s_schema, s_data = settings_of(source, warnings)
    r_schema, _ = settings_of(spark, warnings)
    matched, source_only = [], []
    for key in sorted(s_schema):
        row = {"id": key, "type": s_schema[key]["type"], "group": s_schema[key]["group"],
               "has_saved_value": key in s_data}
        if key in r_schema:
            row["spark_type"] = r_schema[key]["type"]
            row["same_type"] = row["type"] == row["spark_type"]
            matched.append(row)
        else:
            source_only.append(row)
    uploads = sorted(k for k, v in s_data.items() if isinstance(v, str) and "uploads/" in v)
    return {
        "matched": matched,
        "source_only": source_only,
        "spark_only": sorted(set(r_schema) - set(s_schema)),
        "source_only_types_spark_lacks": sorted({r["type"] for r in source_only}
                                                - {v["type"] for v in r_schema.values()}),
        "saved_without_schema": sorted(set(s_data) - set(s_schema)),
        "upload_values": uploads,
        "note": "settings_data.json values are dashboard state. Use them as a seed for the preview only; "
                "rebuild the file from a fresh pull of the live theme at activation.",
    }


def flatten(node, prefix: str = "") -> set[str]:
    if not isinstance(node, dict):
        return {prefix} if prefix else set()
    keys: set[str] = set()
    for key, value in node.items():
        keys |= flatten(value, f"{prefix}.{key}" if prefix else str(key))
    return keys


def has_key(keys: set[str], key: str) -> bool:
    """A key is present as a leaf or as a group of plural forms (key.one, key.other)."""
    return key in keys or any(k.startswith(key + ".") for k in keys)


def locale_keys(root: Path, warnings: list[str]) -> dict[str, set[str]]:
    base = root / "locales"
    if not base.is_dir():
        return {}
    return {p.name: flatten(load_json(p, warnings) or {}) for p in sorted(base.glob("*.json"))}


def locales(source: Path, spark: Path, texts: dict[str, str], warnings: list[str]) -> dict:
    used: dict[str, set[str]] = {}
    dynamic = 0
    for f, text in texts.items():
        for m in T_RE.finditer(text):
            if m.group(2):
                used.setdefault(m.group(2), set()).add(f)
            else:
                dynamic += 1
    spark_files = locale_keys(spark, warnings)
    source_files = locale_keys(source, warnings)
    default = next((n for n in source_files if n.endswith(".default.json")), None)
    missing_spark = {k: sorted(n for n, keys in spark_files.items() if not has_key(keys, k)) for k in sorted(used)}
    return {
        "keys_used": len(used),
        "dynamic_lookups": dynamic,
        "source_locale_files": sorted(source_files),
        "spark_locale_files": sorted(spark_files),
        "missing_in_spark": {k: v for k, v in missing_spark.items() if v},
        "source_default_file": default,
        "missing_in_source_default": sorted(k for k in used if default and not has_key(source_files[default], k)),
        "note": "Every key the fork uses must exist in every locale file. Keys missing from the source's own "
                "default file are lookups the live theme already makes without a value.",
    }


def assets(root: Path, files: list[str], warnings: list[str]) -> dict:
    vite = load_json(root / "assets" / "manifest.json", warnings)
    built = {str(v.get("file")) for v in vite.values() if isinstance(v, dict) and v.get("file")} if isinstance(vite, dict) else set()
    code, images, fonts = [], [0, 0], [0, 0]
    for f in files:
        if not f.startswith("assets/"):
            continue
        path, ext = root / f, Path(f).suffix.lower()
        size = path.stat().st_size
        if ext in (".js", ".css"):
            text = read(path)
            lines = max(1, text.count("\n") + 1)
            reasons = []
            if COMPILED_NAME_RE.search(Path(f).name):
                reasons.append("name looks compiled or vendored")
            if Path(f).name in built or f[len("assets/"):] in built:
                reasons.append("listed as build output in assets/manifest.json")
            if size > 20000 and size / lines > 500:
                reasons.append("minified (long lines)")
            code.append({"file": f, "bytes": size, "compiled": bool(reasons), "reasons": reasons,
                         "treatment": "reference only: read for behaviour, never port" if reasons else "custom code: read for behaviour"})
        elif ext in (".woff", ".woff2", ".ttf", ".otf", ".eot"):
            fonts[0] += 1; fonts[1] += size
        elif ext in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".avif", ".ico", ".mp4", ".webm"):
            images[0] += 1; images[1] += size
    return {"code": code, "images": {"count": images[0], "bytes": images[1]},
            "fonts": {"count": fonts[0], "bytes": fonts[1]}}


def hosts_in(text: str) -> set[str]:
    return {h.lower() for h in URL_RE.findall(text)} - IGNORED_HOSTS


def third_party(texts: dict[str, str], custom_js: dict[str, str], styles: dict[str, str]) -> dict:
    scripts: dict[str, set[str]] = {}
    other: dict[str, set[str]] = {}
    pixels: dict[str, set[str]] = {}
    for f, text in texts.items():
        in_scripts = set()
        for src in SCRIPT_SRC_RE.findall(text):
            in_scripts |= hosts_in(" " + src)
        for block in SCRIPT_BLOCK_RE.findall(text):
            in_scripts |= hosts_in(block)
        for h in in_scripts:
            scripts.setdefault(h, set()).add(f)
        for h in hosts_in(SCRIPT_BLOCK_RE.sub(" ", text)) - in_scripts:
            other.setdefault(h, set()).add(f)
    for f, text in styles.items():
        for h in hosts_in(text):
            other.setdefault(h, set()).add(f)
    for f, text in {**texts, **custom_js}.items():
        for name, pattern in PIXEL_SIGNATURES.items():
            if re.search(pattern, text, re.I):
                pixels.setdefault(name, set()).add(f)
    as_lists = lambda d: {k: sorted(v) for k, v in sorted(d.items())}
    return {"script_domains": as_lists(scripts), "other_domains": as_lists(other),
            "pixel_signatures": as_lists(pixels),
            "note": "Pixels that apps install arrive through {% pixels %} or app hooks; anything listed here is "
                    "hard-coded in the theme and needs an owner decision: carry behind a setting, or drop."}


def tags(texts: dict[str, str], spark_texts: dict[str, str]) -> dict:
    counts = Counter(m for t in texts.values() for m in TAG_RE.findall(t))
    hooks = lambda ts: sorted({h for t in ts.values() for h in APP_HOOK_RE.findall(t)})
    return {"counts": dict(sorted(counts.items())),
            "core_js": counts.get("core_js", 0), "pixels": counts.get("pixels", 0),
            "csrf_token": counts.get("csrf_token", 0),
            "app_hooks_source": hooks(texts), "app_hooks_spark": hooks(spark_texts)}


def behaviours(texts: dict[str, str], files: list[str], custom_js: dict[str, str]) -> dict:
    found = {}
    haystack = {**texts, **custom_js}
    for name, pattern in BEHAVIOURS.items():
        rx = re.compile(pattern, re.I)
        hits = {f for f, t in haystack.items() if rx.search(t)} | {f for f in files if rx.search(Path(f).name)}
        found[name] = {"detected": bool(hits), "files": sorted(hits)}
    return {"status": "heuristic: keyword seeds for the operator to confirm on the live theme", "seeds": found}


def fork_point(spark: Path, warnings: list[str]) -> dict:
    data = load_json(spark / "manifest.json", warnings)
    point = {"repo": "NextCommerceCo/spark", "version": (data or {}).get("version", "unknown"),
             "commit": "unknown", "dirty": None}
    try:
        top = subprocess.run(["git", "-C", str(spark), "rev-parse", "--show-toplevel"],
                             capture_output=True, text=True, check=True).stdout.strip()
        if Path(top).resolve() != spark.resolve():
            point["reason"] = "the Spark folder is not the root of a git checkout"
            return point
        point["commit"] = subprocess.run(["git", "-C", str(spark), "rev-parse", "HEAD"],
                                         capture_output=True, text=True, check=True).stdout.strip()
        status = subprocess.run(["git", "-C", str(spark), "status", "--porcelain"],
                                capture_output=True, text=True, check=True).stdout
        point["dirty"] = bool(status.strip())
    except (OSError, subprocess.CalledProcessError):
        point["reason"] = "git could not read the Spark folder"
    return point


def build(source: Path, spark: Path) -> dict:
    for label, root, need in (("--source", source, ("templates", "layouts")), ("--spark", spark, ("templates", "locales"))):
        if not root.is_dir():
            raise InputError(f"{label} {root} is not a folder")
        check = all if label == "--spark" else any
        if not check((root / n).is_dir() for n in need):
            raise InputError(f"{label} {root} needs {'all' if check is all else 'one'} of: {', '.join(need)}")
    warnings: list[str] = []
    files = theme_files(source)
    texts = dtl_texts(source, files)
    spark_texts = dtl_texts(spark, theme_files(spark))
    inventory_assets = assets(source, files, warnings)
    custom_js = {c["file"]: read(source / c["file"]) for c in inventory_assets["code"]
                 if not c["compiled"] and c["file"].endswith(".js")}
    checkout = [f for f in files if f.startswith("checkout/")]
    hashes = file_hashes(source, files)
    return {
        "schema": SCHEMA,
        "source": {"path": str(source), "files": len(files), "tree_sha256": tree_sha256(hashes),
                   "tree_rule": "sha256 over '<sha256>  <path>' lines of every file under the theme folders, "
                                f"sorted; config.yml and {SETTINGS_DATA} excluded",
                   "file_sha256": hashes,
                   "other_top_level": sorted(p.name for p in source.iterdir()
                                             if p.is_dir() and p.name not in THEME_DIRS and not p.name.startswith("."))},
        "classification": classify(source, files, texts, warnings),
        "fork_point": fork_point(spark, warnings),
        "templates": templates(source, spark),
        "checkout": {"files": checkout,
                     "note": "Checkout is store-level and set in the dashboard; ntk does not upload checkout/. "
                             "Keep this file as a record and confirm the store's checkout design before activation."
                     if checkout else "No checkout/ folder in the source."},
        "settings": settings(source, spark, warnings),
        "locales": locales(source, spark, texts, warnings),
        "assets": inventory_assets,
        "third_party": third_party(texts, custom_js, {f: read(source / f) for f in files
                                                      if f.endswith((".css", ".scss"))}),
        "tags": tags(texts, spark_texts),
        "behaviours": behaviours(texts, files, custom_js),
        "warnings": warnings,
    }


def capped(items: list, limit: int = 40) -> list[str]:
    lines = [f"- `{i}`" for i in items[:limit]]
    if len(items) > limit:
        lines.append(f"- ... {len(items) - limit} more in inventory.json")
    return lines or ["- none"]


def brief(inv: dict) -> str:
    c, t, s, loc, fp = inv["classification"], inv["templates"], inv["settings"], inv["locales"], inv["fork_point"]
    out = ["# Migration brief", "",
           f"Source: `{inv['source']['path']}`, {inv['source']['files']} files, tree sha256 `{inv['source']['tree_sha256']}`.",
           f"Spark fork point: {fp['repo']} {fp['version']} at `{fp['commit']}`"
           + (" (uncommitted changes)" if fp.get("dirty") else "") + (f" ({fp['reason']})" if fp.get("reason") else "") + ".", "",
           f"## Theme family: {c['family']}", ""]
    out += [f"- {r}" for r in c["reasons"]]
    out += [f"- Stock Intro partial names present: {c['intro_stock_partials_present']} of {c['intro_stock_partials_total']}; "
            f"custom partials: {c['custom_partials']}", "", "## Routes the source has no template for", "",
            "Spark ships these templates, so activation changes what these routes serve. Request each on the live "
            "theme and the preview and record status and content.", "", "| Template | Route | Flag |", "|---|---|---|"]
    out += [f"| `{g['template']}` | {g['route_hint']} | {g['flag']} |" for g in t["platform_routes_without_source_template"]] or ["| none | | |"]
    out += ["", "## Templates only in the source", ""]
    out += [f"- `{r['template']}`: {r['note']}" for r in t["source_only"]] or ["- none"]
    out += ["", "## Checkout", "", inv["checkout"]["note"], "", "## Settings crosswalk", "",
            f"{len(s['matched'])} source settings share an id with Spark "
            f"({sum(1 for r in s['matched'] if not r['same_type'])} with a different type); "
            f"{len(s['source_only'])} have no Spark setting; {len(s['spark_only'])} Spark settings are new to this store.", "",
            "Source settings with no Spark id:", ""]
    out += capped([r["id"] for r in s["source_only"]])
    out += ["", "Source-only setting types Spark's schema never uses (Spark's settings check may reject them):", ""]
    out += capped(s["source_only_types_spark_lacks"])
    out += ["", "Saved values that point at dashboard uploads (re-read from the live theme at activation):", ""]
    out += capped(s["upload_values"])
    out += ["", "Saved values with no schema entry:", ""] + capped(s["saved_without_schema"])
    out += ["", "## Locale keys", "",
            f"{loc['keys_used']} static keys used, {loc['dynamic_lookups']} dynamic lookups to check by hand.", "",
            "Missing from Spark's locale files:", ""]
    every = len(loc["spark_locale_files"])
    out += capped([f"{k} (missing in " + ("every file" if len(v) == every else ", ".join(v)) + ")"
                   for k, v in loc["missing_in_spark"].items()])
    if loc["source_default_file"]:
        out += ["", f"Used by the source but missing from its own default locale file ({loc['source_default_file']}):", ""]
        out += capped(loc["missing_in_source_default"])
    else:
        out += ["", "The source has no `*.default.json` locale file; check its default language by hand."]
    out += ["", "## Theme code", "", "| File | Bytes | Treatment |", "|---|---|---|"]
    out += [f"| `{a['file']}` | {a['bytes']} | {a['treatment']} |" for a in inv["assets"]["code"]] or ["| none | | |"]
    out += ["", f"Images: {inv['assets']['images']['count']}; fonts: {inv['assets']['fonts']['count']}.", "",
            "## Third-party scripts and pixels in the theme", ""]
    tp = inv["third_party"]
    out += [f"- script domain `{h}` in {', '.join(f)}" for h, f in tp["script_domains"].items()]
    out += [f"- pixel signature `{n}` in {', '.join(f)}" for n, f in tp["pixel_signatures"].items()]
    if not tp["script_domains"] and not tp["pixel_signatures"]:
        out.append("- none found")
    out += ["", "## Other external hosts (stylesheets, fonts, media, links)", "",
            "Check each that loads a resource on the live theme. A 4xx or blocked asset is a live-theme defect "
            "for the owner to rule on; never carry it.", ""]
    out += [f"- `{h}` in {', '.join(f)}" for h, f in tp["other_domains"].items()] or ["- none found"]
    tg = inv["tags"]
    out += ["", "## Tags and app hooks", "",
            f"- `core_js`: {tg['core_js']}; `pixels`: {tg['pixels']}; `csrf_token`: {tg['csrf_token']}",
            f"- app hooks in the source: {', '.join(tg['app_hooks_source']) or 'none'}",
            f"- app hooks in Spark: {', '.join(tg['app_hooks_spark']) or 'none'}", "",
            "## Behaviour seeds (heuristic: confirm each on the live theme)", ""]
    for name, seed in inv["behaviours"]["seeds"].items():
        out.append(f"- {name}: " + (", ".join(f"`{f}`" for f in seed["files"][:6]) if seed["detected"] else "not detected"))
    if inv["warnings"]:
        out += ["", "## Warnings", ""] + [f"- {w}" for w in inv["warnings"]]
    out += ["", "## Next", "",
            "Confirm the family and the behaviour seeds with the owner, record the fork point and the live theme's "
            "events, then fork Spark (next-theme-migrate phase 1).", ""]
    return "\n".join(out)


def inside(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--source", required=True, type=Path, help="pulled source theme folder")
    parser.add_argument("--spark", required=True, type=Path, help="Spark checkout at the fork point")
    parser.add_argument("--out", required=True, type=Path, help="folder for inventory.json and migration-brief.md")
    args = parser.parse_args(argv)
    for root in (args.source, args.spark):
        if inside(args.out, root):
            print(f"REFUSED: --out must not be inside {root}", file=sys.stderr)
            return 2
    try:
        inv = build(args.source, args.spark)
    except InputError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "inventory.json").write_text(json.dumps(inv, indent=2) + "\n", encoding="utf-8")
    (args.out / "migration-brief.md").write_text(brief(inv), encoding="utf-8")
    gaps = len(inv["templates"]["platform_routes_without_source_template"])
    print(f"family={inv['classification']['family']} route_gaps={gaps} "
          f"checkout={'yes' if inv['checkout']['files'] else 'no'} "
          f"locale_gaps={len(inv['locales']['missing_in_spark'])} out={args.out}")
    for w in inv["warnings"]:
        print(f"WARNING: {w}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
