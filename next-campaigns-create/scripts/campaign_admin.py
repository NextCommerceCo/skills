#!/usr/bin/env python3
"""Provision a Campaigns App campaign over the NEXT Admin API.

Backs the `/next-campaigns-create` skill and is normally run through
`next-campaigns-create.sh`. The create path, in the usual order:

    discover  --store <slug>                      read-only store snapshot
    metadata  --store <slug> [--apply]            audit or create the campaign metadata definitions
    recommend --discovery ... --hero ... --ctc ... [--offer-type quantity|bxgy|gwp] build campaign-plan.json
    plan      --plan campaign-plan.json           validate + print requests + hash
    reland    --plan campaign-plan.json           recompute landed_prices after switching offers off by hand
    apply     --plan ... --yes --plan-sha256 ...  create campaign/packages/shipping/offers
    clone     --store ... --source ...            copy with preserved funnel IDs (gated)
    verify    --manifest ... [--plan ...]         read back + Cart API calculate for creation runs
    edit      --manifest ... --plan ... --changes campaign-edit.json
                                                  change what THIS run created, in place (gated)
    teardown  --manifest ... --plan ... --yes     delete what THIS run created

And the update path, for a campaign that already exists:

    adopt     --store <slug> --campaign <id>      write a plan and manifest for a live campaign
    diff      --plan <edited copy> --manifest ... three-way diff -> change-set.json (read-only)
    update    --plan <merged> --manifest ... --change-set ... --yes --change-set-sha256 ...
                                                  apply that reviewed change set

References: references/admin-api-contract.md (API contract and file schemas) and
references/offer-doctrine.md (the reasoning `recommend` encodes).

Credentials: the Admin API token comes from {STORE}_NEXT_ADMIN_API_TOKEN in the
environment, else from that one line of .env in the current directory (the file
is read as text, never executed), else from NEXT_ADMIN_API_TOKEN. It is never
taken from the command line.

Safety properties (each has a unit test in tests/test_campaign_admin.py):
- The Admin token only ever travels to https://<slug>.29next.store, where <slug>
  is a single DNS label supplied on the command line. Pagination `next` links and
  redirects to any other origin abort the run.
- Run files land in a run directory that must be gitignored when it sits inside a
  git repository (checked with git check-ignore before the first write, and
  refused when git cannot answer). The run manifest, the only file holding the
  campaign api_key, is written atomically with mode 600.
- `apply` refuses to write without --yes and a --plan-sha256 matching the plan
  file on disk. A two-phase journal (pending -> created) plus reconcile-by-identity
  on --resume means a lost response never duplicates or orphans a resource.
- `teardown` deletes only ids recorded in the manifest, after reading each one back
  and checking its identity.
- `edit` writes only to ids recorded in the manifest, after the same read-back and
  identity check. It refuses without --yes and an --edit-sha256 that covers the
  plan, the change list and the live state it read; saves each object's
  before-image in a receipt before the first write; re-reads each object just
  before its write and again after it; and never retries a write.
- Requests are paced under the documented 4 req/s limit; only GETs are retried.

Stdlib only. Python 3.9+.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import math
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections import Counter, namedtuple
from datetime import datetime, timezone, timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path

API_VERSION = "2024-04-01"
TIMEOUT = 30
MIN_INTERVAL = 0.3          # seconds between requests: 4 req/s documented limit
MAX_PAGES = 1000
MAX_GET_RETRIES = 3
MAX_RETRY_AFTER = 30
TRANSIENT_STATUSES = (429, 500, 502, 503, 504)
STORE_DOMAIN = "29next.store"
CART_API_ORIGIN = "https://campaigns.apps.29next.com"
SLUG_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
DECIMAL_RE = re.compile(r"^\d{1,8}(?:\.\d{1,2})?$")
CURRENCY_RE = re.compile(r"^[A-Z]{3}$")
# ISO 4217 currencies with no minor unit. A fixed price in one of them must be a
# whole number; the cart engine still rounds a discount up to the cent in every currency.
ZERO_DECIMAL_CURRENCIES = frozenset({"BIF", "CLP", "DJF", "GNF", "ISK", "JPY", "KMF", "KRW", "PYG",
                                     "RWF", "UGX", "UYI", "VND", "VUV", "XAF", "XOF", "XPF"})
CODE_RE = re.compile(r"^[A-Z0-9]{1,64}$")
CODE_STEM_MAX = 12
# A short name starts with a letter: a leading number reads as a catalogue
# number, which code_stem drops from generated names for the same reason.
CODE_STEM_RE = re.compile(r"^[A-Z][A-Z0-9]{0,%d}$" % (CODE_STEM_MAX - 1))
# Generic nouns that say nothing about which product a code belongs to. Extend
# here and in references/offer-doctrine.md together.
GENERIC_CODE_WORDS = frozenset({"ORNAMENT", "ORNAMENTS", "CHRISTMAS", "XMAS", "CALENDAR", "CALENDARS"})
PRICE_ROUNDINGS = (None, "0.00", "0.95", "0.97", "0.99")
BENEFIT_TYPES = ("package_percentage", "shipping_percentage", "order_percentage")
CONDITION_TYPES = ("any", "count")
OFFER_TYPES = ("offer", "voucher")
OFFER_KINDS = ("quantity", "bxgy", "gwp")
# Where a plan's desired state came from: a run of this skill, or a campaign that
# already existed and was adopted. A plan or manifest without the field was
# written before the field existed, so it was created.
PLAN_ORIGINS = ("created", "adopted")
DEFAULT_TIERS = (50, 55, 60)
DEFAULT_EXIT_PCT = 10

PROG = "next-campaigns-create.sh"
RUNS_DIR_NAME = "next-campaigns-create-runs"
MANIFEST_NAME = "run-manifest.json"
PLAN_NAME = "campaign-plan.json"
RUN_LOCK_NAME = ".run.lock"
DOTENV_NAME = ".env"
GENERIC_TOKEN_ENV = "NEXT_ADMIN_API_TOKEN"
TOKEN_SUFFIX = "_NEXT_ADMIN_API_TOKEN"
# Every scope the engine's requests need, per the published Admin API spec
# (2024-04-01). store:read covers GET /store/, the first request discover sends.
REQUIRED_SCOPES = ("store:read, campaigns:read, campaigns:write, catalogue:read, gateways:read, "
                   "shipping_methods:read, metadata:read, metadata:write")
METADATA_SCOPES = "metadata:read, metadata:write"
# Path prefix -> (scope for GET, scope for writes).
_SCOPE_TABLE = (
    ("/api/admin/store/", "store:read", None),
    ("/api/admin/gateway-groups/", "gateways:read", None),
    ("/api/admin/products/", "catalogue:read", "catalogue:write"),
    ("/api/admin/metadata/", "metadata:read", "metadata:write"),
    ("/api/admin/campaigns/", "campaigns:read", "campaigns:write"),
    ("/api/admin/shipping-methods/", "shipping_methods:read", None),
)


class CampaignAdminError(Exception):
    """Operator-facing failure. The CLI prints the message and exits 1."""


class HttpStatusError(CampaignAdminError):
    """A GET that did not answer 200. `status` is the HTTP status (None for a
    network failure), so callers can branch on it and build messages that never
    carry the response body."""

    def __init__(self, message: str, status, path: str):
        super().__init__(message)
        self.status = status
        self.path = path


# --------------------------------------------------------------------------- #
# Slug, origin, credentials
# --------------------------------------------------------------------------- #

def validate_slug(slug: str) -> str:
    if not isinstance(slug, str) or not SLUG_RE.match(slug):
        raise CampaignAdminError(
            f"store slug {slug!r} is not a single lowercase DNS label "
            "(letters, digits, hyphens; no dots, slashes or '@'); "
            f"pass the bare subdomain (mystore) or mystore.{STORE_DOMAIN}"
        )
    return slug


def normalize_store(value) -> str:
    """Accept mystore, mystore.29next.store or https://mystore.29next.store/...
    and return the bare subdomain. Anything else still fails validate_slug."""
    if not isinstance(value, str):
        return validate_slug(value)
    s = value.strip()
    had_scheme = False
    for scheme in ("https://", "http://"):
        if s.lower().startswith(scheme):
            s, had_scheme = s[len(scheme):], True
            break
    suffix = "." + STORE_DOMAIN
    host, sep, _ = s.partition("/")
    if sep and (had_scheme or host.lower().endswith(suffix)):
        s = host
    if s.lower().endswith(suffix):
        s = s[: -len(suffix)]
    return validate_slug(s.lower())


def slug_to_origin(slug: str) -> str:
    return f"https://{validate_slug(slug)}.{STORE_DOMAIN}"


def slug_to_env(slug: str) -> str:
    return validate_slug(slug).upper().replace("-", "_") + TOKEN_SUFFIX


def check_origin_binding(doc: dict, label: str) -> str:
    """A saved file must carry a slug and the origin derived from that slug."""
    slug = doc.get("store_slug")
    origin = doc.get("store_origin")
    expected = slug_to_origin(slug) if isinstance(slug, str) else None
    if expected is None or origin != expected:
        raise CampaignAdminError(
            f"{label}: store_origin {origin!r} does not match the origin derived "
            f"from store_slug {slug!r} ({expected!r}); refusing to use it"
        )
    return origin


def _dotenv_value(path: Path, name: str):
    """The value of the one `name=` line in a dotenv file, or None when there is no
    such line. The file is read as text; every other line is ignored and nothing
    in it is executed."""
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        if not line.startswith(name + "="):
            continue
        value = line[len(name) + 1:].strip()
        if value[:1] in ("'", '"'):
            if len(value) < 2 or value[-1] != value[0]:
                # Name the line, never the value: it is a credential.
                raise CampaignAdminError(f"the {name} line in {path} has an unterminated quote; fix it in a text editor")
            value = value[1:-1]
        return value
    return None


def load_token(slug: str, env: dict | None = None, dotenv: Path | None = None) -> str:
    """Admin token for this store. Order: {STORE}_NEXT_ADMIN_API_TOKEN in the
    environment, then that one line of .env in the current directory, then
    NEXT_ADMIN_API_TOKEN. Store-specific first, so a generic token exported for
    one store is never preferred over the named store's own credential."""
    env = os.environ if env is None else env
    name = slug_to_env(slug)
    dotenv = Path.cwd() / DOTENV_NAME if dotenv is None else Path(dotenv)
    value, source = env.get(name), name
    if not value and dotenv.is_file():
        found = _dotenv_value(dotenv, name)
        if found is not None:
            if not found:
                raise CampaignAdminError(f"{name} in {dotenv} is empty; paste the token after '=' and save the file")
            value, source = found, f"{name} in {dotenv}"
    if not value:
        value, source = env.get(GENERIC_TOKEN_ENV), GENERIC_TOKEN_ENV
    if not value:
        raise CampaignAdminError(
            f"credential missing: set {name} in the environment, add a {name}=<token> line to "
            f"{dotenv}, or set {GENERIC_TOKEN_ENV}. Never pass the token on the command line "
            "or paste it into chat."
        )
    if value.startswith("<"):
        raise CampaignAdminError(f"{source} still holds a placeholder; paste the real token in its place")
    return value


# --------------------------------------------------------------------------- #
# HTTP client
# --------------------------------------------------------------------------- #

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: N802
        raise urllib.error.HTTPError(req.full_url, code, f"redirect to {newurl} refused", headers, fp)


def _urllib_transport(req: urllib.request.Request, timeout: int):
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(req, timeout=timeout) as resp:
            return resp.status, dict(resp.headers), resp.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers or {}), e.read().decode(errors="replace")


class Client:
    """Same-origin, paced, redirect-refusing JSON client.

    `transport(req, timeout) -> (status, headers, text)` and `clock`/`sleep`
    are injectable so tests run with no network and no real waiting.
    """

    def __init__(self, origin: str, token: str | None, *, auth_scheme: str = "bearer",
                 send_version_header: bool = True, transport=_urllib_transport,
                 clock=time.monotonic, sleep=time.sleep):
        self.origin = origin.rstrip("/")
        self.token = token
        self.auth_scheme = auth_scheme
        self.send_version_header = send_version_header
        self._transport = transport
        self._clock = clock
        self._sleep = sleep
        self._last_done = None
        self.calls = 0

    # -- url handling ------------------------------------------------------ #
    def _absolute(self, path_or_url: str) -> str:
        if path_or_url.startswith(("http://", "https://")):
            url = path_or_url
        else:
            url = self.origin + ("" if path_or_url.startswith("/") else "/") + path_or_url
        p = urllib.parse.urlsplit(url)
        if p.scheme != "https" or p.username or p.password or p.port:
            raise CampaignAdminError(f"refusing non-https or credentialed URL: {url}")
        if f"{p.scheme}://{p.netloc}" != self.origin:
            raise CampaignAdminError(
                f"refusing cross-origin request: {url} is not on {self.origin}"
            )
        return url

    def _headers(self, body, send_version_header=None) -> dict:
        h = {"Accept": "application/json"}
        if body is not None:
            h["Content-Type"] = "application/json"
        if self.token:
            h["Authorization"] = f"Bearer {self.token}" if self.auth_scheme == "bearer" else self.token
        version = self.send_version_header if send_version_header is None else send_version_header
        if version:
            h["X-29next-API-Version"] = API_VERSION
        return h

    def _pace(self):
        if self._last_done is not None:
            wait = MIN_INTERVAL - (self._clock() - self._last_done)
            if wait > 0:
                self._sleep(wait)

    # -- public ------------------------------------------------------------ #
    def request(self, method: str, path_or_url: str, body=None, *, send_version_header=None, clone_decode=False):
        """Return (status, parsed_json_or_text). Never raises on HTTP status.
        `send_version_header` overrides the client default for this one call."""
        url = self._absolute(path_or_url)
        attempts = MAX_GET_RETRIES + 1 if method == "GET" else 1
        for attempt in range(attempts):
            self._pace()
            data = json.dumps(body).encode() if body is not None else None
            req = urllib.request.Request(url, data=data, method=method,
                                         headers=self._headers(body, send_version_header))
            try:
                status, headers, text = self._transport(req, TIMEOUT)
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                status, headers, text = None, {}, f"ERR: {type(e).__name__}: {getattr(e, 'reason', e)}"
            finally:
                self._last_done = self._clock()
                self.calls += 1
            if method == "GET" and (status is None or status in TRANSIENT_STATUSES) and attempt < attempts - 1:
                # Retry transient failures: network errors (status None) and the
                # documented transient HTTP statuses. Retry-After is clamped to a
                # finite, non-negative range so a hostile or malformed value
                # (negative, NaN, inf, or an RFC 7231 HTTP-date) never reaches
                # time.sleep(); an unparseable value falls back to 1s.
                retry_after = headers.get("Retry-After") or headers.get("retry-after")
                delay = 1.0
                if retry_after:
                    try:
                        parsed = float(retry_after)
                        if math.isfinite(parsed):
                            delay = min(max(parsed, 0.0), MAX_RETRY_AFTER)
                    except (ValueError, TypeError):
                        delay = 1.0
                self._sleep(delay)
                continue
            if status is not None and 300 <= status < 400:
                raise CampaignAdminError(f"{method} {url} answered {status}; redirects are refused")
            try:
                if not text:
                    return status, None
                return status, json.loads(text, parse_float=Decimal) if clone_decode else json.loads(text)
            except json.JSONDecodeError:
                return status, text
        return status, text  # pragma: no cover

    def get_ok(self, path: str):
        status, body = self.request("GET", path)
        if status in (401, 403):
            raise HttpStatusError(
                f"GET {path} returned {status} from {self.origin}."
                + auth_hint(status, "GET", path), status, path)
        if status != 200:
            raise HttpStatusError(f"GET {path} returned {status}: {_short(body)}", status, path)
        return body

    def paginate(self, path: str) -> list:
        """Follow DRF `next` links (same origin only). Handles list or envelope."""
        out, url, seen = [], path, set()
        for _ in range(MAX_PAGES):
            if url in seen:
                raise CampaignAdminError(f"pagination loop: server repeated next URL {url}")
            seen.add(url)
            body = self.get_ok(url)
            if isinstance(body, dict):
                out.extend(body.get("results") or body.get("data") or [])
                url = body.get("next")
            elif isinstance(body, list):
                out.extend(body)
                url = None
            else:
                url = None
            if not url:
                return out
        raise CampaignAdminError(f"pagination exceeded {MAX_PAGES} pages for {path}")


def scope_for(method: str, path_or_url: str):
    """Return the scope a request needs, or None if unknown. Absolute
    URLs (pagination `next` links) and query strings are reduced to the path first."""
    path = urllib.parse.urlsplit(path_or_url).path
    best = None
    for prefix, read, write in _SCOPE_TABLE:
        if path.startswith(prefix) and (best is None or len(prefix) > len(best[0])):
            best = (prefix, read, write)
    if best is None:
        return None
    return best[1] if method.upper() == "GET" else best[2]


def auth_hint(status, method: str, path_or_url: str) -> str:
    """Why a 401/403 happened and what fixes it; empty for any other status."""
    if status not in (401, 403):
        return ""
    scope = scope_for(method, path_or_url)
    need = f" {method} on this endpoint needs the {scope} permission." if scope else ""
    return (f"{need} Check this store's API key under Dashboard > Settings > API Access. "
            f"The full provisioning workflow uses {REQUIRED_SCOPES}.")


def _short(body, n: int = 300) -> str:
    s = body if isinstance(body, str) else json.dumps(body)
    return s if len(s) <= n else s[:n] + "..."


# --------------------------------------------------------------------------- #
# Files
# --------------------------------------------------------------------------- #

def utcnow() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _parse_instant(x):
    """Parse an ISO-8601 timestamp to an aware datetime. A value with no offset is
    treated as UTC, so a naive/aware comparison never raises TypeError."""
    if not x:
        return None
    try:
        dt = datetime.fromisoformat(str(x).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def _at_or_after(a, b) -> bool:
    """True if instant a is the same as or later than instant b (timezone-aware)."""
    da, db = _parse_instant(a), _parse_instant(b)
    return da is not None and db is not None and da >= db


def same_instant(a, b) -> bool:
    """Compare two ISO-8601 timestamps as instants. The API echoes the same moment
    in different timezone offsets (create response in +02:00, retrieve in -07:00),
    so a string compare is wrong; parse both and compare the moment."""
    if a == b:
        return True
    da, db = _parse_instant(a), _parse_instant(b)
    return da is not None and db is not None and da == db


def sha256_file(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def json_bytes(data) -> bytes:
    """The exact bytes `atomic_write_json` writes for `data`, so a file's hash can be
    journalled before the file is replaced. `diff` serialises the merged plan through
    here once, hashes those bytes and writes them, so the hash in the change set is
    the hash of the file on disk and promotion can copy the bytes rather than
    re-serialise them."""
    return (json.dumps(data, indent=2, sort_keys=False) + "\n").encode()


def canonical_sha256(obj) -> str:
    """SHA-256 of an in-memory value, independent of key order and whitespace."""
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def atomic_write_bytes(path: Path, data: bytes, mode: int = 0o600) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", dir=str(path.parent))
    try:
        if hasattr(os, "fchmod"):  # not on Windows; mode 600 is not enforced there
            os.fchmod(fd, mode)  # restrict before any secret bytes are written
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def atomic_write_json(path: Path, data, mode: int = 0o600) -> None:
    atomic_write_bytes(path, json_bytes(data), mode)


def _git_ignored(path: Path, repo_root: Path):
    """True if git says the path is ignored, False if git says it is not, None if
    git could not answer. check-ignore exits 0 (ignored), 1 (not ignored) or 128
    (fatal: not a repository, dubious ownership...); the last is never a verdict
    for the path guarding the campaign api_key."""
    try:
        r = subprocess.run(["git", "-C", str(repo_root), "check-ignore", "-q", str(path)],
                           capture_output=True)
    except OSError:
        return None
    if r.returncode == 0:
        return True
    if r.returncode == 1:
        return False
    return None


def _nearest_existing(path: Path) -> Path:
    p = Path(path)
    while not p.exists() and p.parent != p:
        p = p.parent
    return p.parent if p.is_file() else p


def _repo_marker(physical: Path):
    """The nearest directory at or above `physical` holding a .git entry (the
    directory, or the file a worktree or submodule uses), or None. Filesystem only,
    so the answer does not depend on git being installed."""
    p = _nearest_existing(physical)
    for d in (p, *p.parents):
        if (d / ".git").exists():
            return d
    return None


def _git_toplevel(physical: Path):
    """The root of the repository containing `physical`, or None when no repository
    does. When a .git entry is present but git cannot confirm the root, refuse: the
    caller is about to write a file that can hold the campaign api_key."""
    marker = _repo_marker(physical)
    if marker is None:
        return None
    try:
        r = subprocess.run(["git", "-C", str(_nearest_existing(physical)), "rev-parse", "--show-toplevel"],
                           capture_output=True, text=True)
    except OSError:
        r = None
    if r is None or r.returncode != 0 or not r.stdout.strip():
        raise CampaignAdminError(
            f"cannot confirm {physical} is safe to write: a .git entry was found at {marker} but git "
            "could not be asked; refusing to write run files that can hold the campaign api_key. "
            "Install git, or pass --out <dir outside any repository>."
        )
    return Path(r.stdout.strip()).resolve()


def resolve_out_dir(out_arg, default, manifest_name: str = MANIFEST_NAME) -> Path:
    """Where a run's files go: --out when given, else `default`. When the physical
    location is inside a git repository, the manifest filename there must be
    gitignored (asked about the concrete file that will hold the api_key) and no
    in-repo path component may be a symlink. Outside any repository it is allowed."""
    out = Path(out_arg).expanduser() if out_arg else Path(default)
    if not out.is_absolute():
        out = Path.cwd() / out
    physical = out.resolve()
    top = _git_toplevel(physical)
    if top is not None:
        # A symlink among the components under the repo could make the gitignore
        # verdict apply to a different location than where writes land. Only the
        # in-repo components matter here; system-dir symlinks (e.g. /var) do not.
        cur = out
        while True:
            try:
                in_repo = cur.resolve().is_relative_to(top)  # py3.9+
            except (AttributeError, OSError):  # pragma: no cover
                in_repo = str(cur.resolve()).startswith(str(top))
            if not in_repo:
                break
            if cur.is_symlink():
                raise CampaignAdminError(f"output path {out} traverses a symlink ({cur}); refusing for secret safety")
            if cur.parent == cur:
                break
            cur = cur.parent
        verdict = _git_ignored(physical / manifest_name, top)
        if verdict is None:
            raise CampaignAdminError(
                f"cannot confirm {out} is gitignored (git could not be asked); "
                "refusing to write run files that can hold the campaign api_key"
            )
        if not verdict:
            raise CampaignAdminError(
                f"output directory {out} is inside the git repository at {top} but not gitignored; "
                f'add "{RUNS_DIR_NAME}/" to {top}/.gitignore or pass --out <dir outside the repository> '
                "(run files can hold the campaign api_key)"
            )
    out.mkdir(parents=True, exist_ok=True)
    return out


def run_dir_for(input_path) -> Path:
    """Default run directory for a subcommand that reads a run file: that file's own
    directory, so a run's discovery, plan, manifest and report stay together."""
    p = Path(input_path).expanduser()
    return (p if p.is_absolute() else Path.cwd() / p).parent


def guard_manifest_path(manifest_arg) -> Path:
    """Checks for a manifest the operator names, before anything writes to it: it
    must not be a symlink, and its directory passes the run-directory gitignore
    guard, asked about this exact filename."""
    p = Path(manifest_arg).expanduser()
    if p.is_symlink():
        raise CampaignAdminError(f"manifest {p} is a symlink; refusing to write through it")
    resolve_out_dir(None, run_dir_for(p), manifest_name=p.name)
    return p


@contextlib.contextmanager
def run_lock(run_dir):
    """Exclusive access to one run directory, for the whole life of a command that
    can write it. `Manifest.save` gives persistence, not exclusion: two updates could
    both pass the baseline and `active_update` checks before either saves, then send
    duplicate writes. The lock is a file created with O_CREAT | O_EXCL (stdlib only,
    so it works where `fcntl` does not) holding the pid and start time of the holder,
    and removed in a `finally`. A stale lock is removed by the operator: this never
    decides on its own that another process is gone."""
    path = Path(run_dir) / RUN_LOCK_NAME
    try:
        fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        try:
            held = json.loads(path.read_text())
        except (OSError, ValueError):
            held = {}
        raise CampaignAdminError(
            f"another {PROG} command holds this run directory: {path} (pid {held.get('pid')}, "
            f"started {held.get('started_at')}). Wait for it to finish. If that process is gone, "
            f"delete {path} by hand; it is never removed automatically.")
    try:
        try:
            os.write(fd, json_bytes({"pid": os.getpid(), "started_at": utcnow()}))
        finally:
            os.close(fd)
        yield path
    finally:
        try:
            os.unlink(path)
        except OSError:  # pragma: no cover - the operator removed it mid-run
            pass


def _same_file(a: Path, b: Path) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def load_json(path) -> dict:
    return load_json_and_hash(path)[0]


def load_json_and_hash(path):
    """Read the file once; return (parsed, sha256). Hashing and parsing the same
    bytes closes the gap where a concurrent save could make the shown plan and the
    approval hash disagree."""
    p = Path(path)
    if not p.exists():
        raise CampaignAdminError(f"file not found: {p}")
    raw = p.read_bytes()
    try:
        return json.loads(raw), hashlib.sha256(raw).hexdigest()
    except json.JSONDecodeError as e:
        raise CampaignAdminError(f"{p} is not valid JSON: {e}")


# --------------------------------------------------------------------------- #
# Campaign metadata definitions (references/offer-doctrine.md, Metadata definitions)
# --------------------------------------------------------------------------- #

MetadataField = namedtuple("MetadataField", "name object key type max_length enable_filter")

# Order fields are stamped onto each order by the Campaigns API -> Admin API flow;
# attribution fields are attached by the Campaign Cart SDK.
METADATA_FIELDS = [
    #             name                    object         key                     type       max_length  enable_filter
    MetadataField("Campaign ID",          "order",       "nc_campaign_id",       "text",    255,  True),
    MetadataField("Campaign Name",        "order",       "nc_campaign_name",     "text",    255,  True),
    MetadataField("Conversion Timestamp", "attribution", "conversion_timestamp", "integer", None, False),
    MetadataField("Device",               "attribution", "device",               "text",    500,  False),
    MetadataField("Device Type",          "attribution", "device_type",          "text",    50,   True),
    MetadataField("Domain",               "attribution", "domain",               "text",    500,  False),
    MetadataField("Landing Page",         "attribution", "landing_page",         "text",    1000, False),
    MetadataField("Referrer",             "attribution", "referrer",             "text",    2000, False),
    MetadataField("SDK Version",          "attribution", "sdk_version",          "text",    50,   False),
    MetadataField("Timestamp",            "attribution", "timestamp",            "integer", None, False),
    MetadataField("User IP",              "attribution", "user_ip",              "text",    100,  False),
]
REQUIRED_METADATA_KEYS = [f.key for f in METADATA_FIELDS]
METADATA_PATH = "/api/admin/metadata/"
METADATA_ERROR_REASONS = {
    401: "token rejected or missing the metadata:read permission",
    403: "token rejected or missing the metadata:read permission",
    404: "metadata endpoint not available on this store",
    405: "metadata endpoint not available on this store",
}


def metadata_payload(f: MetadataField) -> dict:
    body = {"name": f.name, "object": f.object, "key": f.key, "type": f.type,
            "enable_export": True, "enable_filter": f.enable_filter}
    if f.max_length is not None:
        body["validations"] = [{"type": "maximum_length", "value": f.max_length}]
    return body


def metadata_audit(client: Client) -> dict:
    """Compare the store's metadata definitions with METADATA_FIELDS.

    Keyed by `key` alone because a metadata key is unique per store, not per object:
    a key defined under another object is a conflict, never "missing" (a POST for it
    would only answer 400). Raises HttpStatusError when the list cannot be read."""
    present, objects = {}, {}
    for d in client.paginate(METADATA_PATH):
        if isinstance(d, dict) and d.get("key"):
            present[d["key"]] = d.get("object")
            objects.setdefault(d["key"], set()).add(d.get("object"))
    missing, conflicts = [], []
    for f in METADATA_FIELDS:
        if f.key not in present:
            missing.append(f)
            continue
        # Every object the key appears under is checked, so a listing that repeats
        # a key under a second object is still reported rather than overwritten.
        wrong = sorted(o for o in objects[f.key] if isinstance(o, str) and o and o != f.object)
        if wrong:
            conflicts.append({"key": f.key, "defined_on": ", ".join(wrong), "needs": f.object})
    return {"present": present, "missing": missing, "conflicts": conflicts}


def metadata_error_for(e: Exception) -> dict:
    """A persistable description of a failed metadata audit: the HTTP status and a
    fixed reason. Never the response body or the exception text, which can echo
    whatever the server sent."""
    if isinstance(e, HttpStatusError):
        if e.status is None:
            return {"status": None, "reason": "network error"}
        return {"status": e.status, "reason": METADATA_ERROR_REASONS.get(e.status, f"HTTP {e.status}")}
    return {"status": None, "reason": "metadata listing stopped by a client safety check"}


def metadata_provision(client: Client, slug: str, apply_changes: bool) -> int:
    """Print the audit; with apply_changes, POST each missing definition. Never edits
    an existing definition. Returns 1 if a POST failed or a conflict remains."""
    audit = metadata_audit(client)
    present, missing, conflicts = audit["present"], audit["missing"], audit["conflicts"]
    missing_keys = {f.key for f in missing}
    conflict_keys = {c["key"] for c in conflicts}
    print(f"Store: {client.origin}")
    print(f"Existing definitions: {len(present)}")
    for f in METADATA_FIELDS:
        label = "MISSING" if f.key in missing_keys else (
            f"on {present.get(f.key)}" if f.key in conflict_keys else "exists")
        print(f"  [{label:<16}] {f.object:<11} {f.key}")
    if conflicts:
        print("Conflicts (fix these in Settings > Metadata; this tool never edits an existing definition):")
        for c in conflicts:
            print(f"  {c['key']}: defined on {c['defined_on']}, needs {c['needs']}")
    if not missing:
        if not conflicts:
            print(f"All {len(METADATA_FIELDS)} definitions present. Nothing to do.")
        return 1 if conflicts else 0
    if not apply_changes:
        print(f"(dry run: {len(missing)} missing; re-run with --apply to create them; the key needs metadata:write)")
        return 1 if conflicts else 0
    print(f"Creating {len(missing)} definitions (POST without the version header)...")
    created, failed = 0, 0
    for f in missing:
        # The version header must be absent on this POST: a definition created with it
        # answers 201 but is invisible in the dashboard and the versioned GET.
        status, resp = client.request("POST", METADATA_PATH, metadata_payload(f), send_version_header=False)
        if status in (200, 201):
            created += 1
            print(f"  [created] {f.object:<11} {f.key}")
        else:
            failed += 1
            print(f"  [FAILED {status}] {f.object:<11} {f.key}: {_short(resp)}"
                  + auth_hint(status, "POST", METADATA_PATH))
    print(f"Done: {created} created, {failed} failed.")
    if failed or conflicts:
        return 1
    print(f"Saved discovery files are now stale. Re-run: {PROG} discover --store {slug}")
    return 0


# --------------------------------------------------------------------------- #
# discover
# --------------------------------------------------------------------------- #

def discover(client: Client, slug: str) -> dict:
    store = client.get_ok("/api/admin/store/")
    gateway_groups = client.paginate("/api/admin/gateway-groups/")
    shipping_methods = client.paginate("/api/admin/shipping-methods/")
    products = client.paginate("/api/admin/products/")
    campaigns = client.paginate("/api/admin/campaigns/?page_size=100")

    offers_supported = "unknown"
    if campaigns:
        status, _ = client.request("GET", f"/api/admin/campaigns/{campaigns[0]['id']}/offers/")
        offers_supported = True if status == 200 else (False if status in (404, 405) else "unknown")

    try:
        audit = metadata_audit(client)
        metadata_missing = [f.key for f in audit["missing"]]
        metadata_conflicts = audit["conflicts"]
        metadata_checked, metadata_error = True, None
    except CampaignAdminError as e:
        metadata_missing, metadata_conflicts, metadata_checked = [], [], False
        metadata_error = metadata_error_for(e)

    return {
        "store_slug": slug,
        "store_origin": client.origin,
        "discovered_at": utcnow(),
        "store": {
            "name": store.get("name"),
            "available_currencies": [c["code"] for c in store.get("available_currencies", [])],
            "available_languages": [l["code"] for l in store.get("available_languages", [])],
        },
        "gateway_groups": [
            {
                "id": g["id"], "name": g.get("name"),
                "is_default": g.get("is_default"),
                "currencies": [c["code"] for c in g.get("available_currencies", [])],
                "payment_methods": [m["code"] for m in g.get("available_payment_methods", [])],
                "express_payment_methods": [m["code"] for m in g.get("available_express_payment_methods", [])],
            } for g in gateway_groups
        ],
        "shipping_methods": [
            {"code": s.get("code"), "name": s.get("name"),
             "prices": s.get("prices", []), "countries": [c.get("code") for c in s.get("countries", [])]}
            for s in shipping_methods
        ],
        "products": [
            {
                "id": p["id"], "title": p.get("title"), "structure": p.get("structure"),
                "enable_subscription": p.get("enable_subscription", False),
                "variants": [
                    {"id": v["id"], "title": v.get("title"), "sku": v.get("sku"),
                     "purchase_availability": v.get("purchase_availability"),
                     "prices": v.get("prices", [])}
                    for v in p.get("variants", [])
                ],
            } for p in products
        ],
        "campaigns": [
            {"id": c["id"], "name": c.get("name"), "currency": c.get("currency"),
             "language": c.get("language"), "created_at": c.get("created_at")}
            for c in campaigns
        ],
        "offers_supported": offers_supported,
        "metadata_checked": metadata_checked,
        "metadata_missing": metadata_missing,
        "metadata_conflicts": metadata_conflicts,
        "metadata_error": metadata_error,
    }


def print_discovery(d: dict) -> None:
    s = d["store"]
    print(f"Store: {s['name']}  ({d['store_origin']})")
    print(f"  currencies: {', '.join(s['available_currencies'])}   languages: {', '.join(s['available_languages'])}")
    print("Gateway groups:")
    for g in d["gateway_groups"]:
        default = "  (store default)" if g.get("is_default") else ""
        print(f"  [{g['id']}] {g['name']}{default}: currencies={g['currencies']} methods={g['payment_methods']} express={g['express_payment_methods']}")
    print("Shipping methods:")
    for m in d["shipping_methods"]:
        print(f"  {m['code']}: {m['name']} prices={m['prices']}")
    print("Products:")
    for p in d["products"]:
        print(f"  [{p['id']}] {p['title']}")
        for v in p["variants"]:
            price = next((x.get("price") for x in v["prices"]), None)
            print(f"      variant {v['id']}  {v['sku']}  {v['title']}  price={price}  {v['purchase_availability']}")
    print(f"Existing campaigns: {len(d['campaigns'])}")
    for c in d["campaigns"]:
        print(f"  [{c['id']}] {c['name']} {c['currency']}/{c['language']}")
    print(f"Offers API supported: {d['offers_supported']}")
    if d["metadata_checked"]:
        missing = d.get("metadata_missing") or []
        conflicts = d.get("metadata_conflicts") or []
        if not missing and not conflicts:
            print("Campaign metadata definitions: all present")
        if missing:
            print(f"Campaign metadata definitions: MISSING {missing}; "
                  f"run {PROG} metadata --store {d['store_slug']} --apply")
        for c in conflicts:
            print(f"Campaign metadata conflict: {c['key']} is defined on {c['defined_on']}, "
                  f"needs {c['needs']}; fix it in Settings > Metadata")
    else:
        err = d.get("metadata_error") or {}
        print(f"Campaign metadata definitions: not checked "
              f"(status {err.get('status')}: {err.get('reason', 'the metadata read failed')})")


# --------------------------------------------------------------------------- #
# recommend
# --------------------------------------------------------------------------- #

def D(x) -> Decimal:
    try:
        return Decimal(str(x))
    except InvalidOperation:
        raise CampaignAdminError(f"not a decimal: {x!r}")


def money(x: Decimal) -> str:
    return str(x.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def landed_unit(anchor: Decimal, pct: Decimal, rounding: str | None) -> Decimal:
    """Engine behaviour (offer doctrine: Rounding and stacking): the per-unit discount is
    rounded up to the cent, then subtracted. carts/calculate showed it on 2026-11-07:
    89.99 at 33.34% off is a 30.01 discount (30.0027 unrounded), a 59.98 unit, and at
    44.45% a 40.01 discount, a 49.98 unit, on offers with no price_rounding. A
    price_rounding value pins the cents of the result; that step is engine-defined
    and confirmed by `verify` against carts/calculate, not assumed. With it, a cent
    of discount near a whole dollar moves the pinned unit by a dollar, so the
    rounded-up discount is not yet confirmed on that path; verify is the check."""
    discount = (anchor * pct / Decimal(100)).quantize(Decimal("0.01"), rounding=ROUND_CEILING)
    unit = anchor - discount
    if rounding:
        cents = Decimal(rounding)
        unit = unit.to_integral_value(rounding="ROUND_FLOOR") + cents
    return unit


def check_rounding_discount(offer: str, before: Decimal, pct: Decimal, rounding: str | None) -> Decimal:
    """Return landed_unit(before, pct, rounding); raise when price_rounding lifts
    the discounted unit to or above the price it discounts from. The floor-then-add
    step can undo a small discount (20.50 at 1% is 20.29, pinned to 20.95), and the
    offer would still be named and sold as a discount."""
    unit = landed_unit(before, pct, rounding)
    if rounding and unit >= before:
        raw = landed_unit(before, pct, None)
        raise CampaignAdminError(
            f"{offer}: {_pct_for_landed(pct)}% off {money(before)} is {money(raw)} unrounded, but price_rounding "
            f"{rounding} lands it at {money(unit)}, not below {money(before)}; pass a different "
            f"--rounding ending ({', '.join(PRICE_ROUNDINGS[1:])}) or omit --rounding")
    return unit


BXGY_QTY_MAX = 99


def bxgy_percentage(paid: int, free: int) -> Decimal:
    """Percentage-off-all-units that matches a true free-unit deal at exactly paid+free
    units, before per-unit rounding. The Campaigns App has no free-qty benefit, so
    recommend encodes buy-X-get-Y this way and labels it an approximation."""
    if type(paid) is not int or type(free) is not int or paid < 1 or free < 1:
        raise CampaignAdminError(
            f"buy-X-get-Y needs paid and free quantities that are integers >= 1; got paid={paid!r} free={free!r}")
    if paid > BXGY_QTY_MAX or free > BXGY_QTY_MAX:
        raise CampaignAdminError(
            f"buy-X-get-Y paid and free quantities must be <= {BXGY_QTY_MAX}; got paid={paid} free={free}")
    return Decimal(free) * Decimal(100) / Decimal(paid + free)


def true_bxgy_payable(anchor: Decimal, paid: int, free: int, qty: int) -> Decimal:
    """What a repeating free-unit deal would charge: complete deals of (paid+free),
    leftover units at full price. The engine cannot do this; it applies one % to
    every in-scope unit once the count is met."""
    if qty < 1:
        raise CampaignAdminError(f"quantity must be >= 1; got {qty!r}")
    deal = paid + free
    deals, rem = divmod(qty, deal)
    return anchor * (deals * paid + rem)


def _pct_for_landed(pct: Decimal):
    """Landed `pct` for BXGY rows: int when whole (matches quantity tiers), else a
    money string so fractional rates such as 33.33 stay exact. See admin-api-contract."""
    if pct == pct.to_integral_value():
        return int(pct)
    return money(pct)


def _bxgy_landed_row(tier, kind, qty, offer_key, hero_keys, anchor, pct, unit,
                     paid, free, note=None) -> dict:
    full = anchor * qty
    payable = unit * qty
    savings = full - payable
    row = {
        "tier": tier, "kind": kind, "qty": qty, "offer_key": offer_key,
        "package_keys": list(hero_keys),
        "anchor": money(anchor), "pct": _pct_for_landed(pct),
        "unit_after": money(unit), "order_total": money(payable),
        "paid_qty": paid, "free_qty": free, "total_qty": qty,
        "full_retail": money(full), "payable": money(payable),
        "savings": money(savings), "effective_pct": money(pct),
        "effective_unit": money(unit),
        "approximation": True,
    }
    if note:
        row["note"] = note
    return row


def short_name(title: str) -> str:
    return re.sub(r"\s+", " ", title).strip()


def code_stem(title: str) -> str:
    """The short product name a voucher code starts with: the title's distinctive
    words, without catalogue numbers, years or generic nouns, trimmed from the
    front to CODE_STEM_MAX characters. A bare number would run into the
    percentage suffix (SNAPSHOT2025 + 10), so number-only words never count."""
    words = [w for w in re.split(r"[^A-Z0-9]+", title.upper())
             if w and not w.isdigit() and w not in GENERIC_CODE_WORDS]
    if not words:
        raise CampaignAdminError(
            f"product title {title!r} has no distinctive words for a voucher code; "
            f"pass --short-name <product_id>:<NAME> (A-Z0-9, at most {CODE_STEM_MAX} characters)")
    while len("".join(words)) > CODE_STEM_MAX and len(words) > 1:
        words.pop(0)
    return "".join(words)[:CODE_STEM_MAX]


def code_from(stem: str, pct) -> str:
    """{STEM}{PCT}, the percentage as a whole number rounded down (57.5 -> 57)."""
    return f"{stem}{int(Decimal(str(pct)).to_integral_value(ROUND_FLOOR))}"


def _parse_short_names(specs, products) -> dict:
    known = {p["id"] for p in products}
    out = {}
    for spec in specs or []:
        pid_s, sep, name = spec.partition(":")
        try:
            pid = int(pid_s)
        except ValueError:
            pid = None
        name = name.strip().upper()
        if not sep or pid is None or not CODE_STEM_RE.match(name):
            raise CampaignAdminError(
                f"--short-name expects <product_id>:<NAME> with NAME A-Z0-9, starting with a letter, at most {CODE_STEM_MAX} "
                f"characters, got {spec!r}")
        if pid not in known:
            raise CampaignAdminError(f"--short-name product {pid} not found in discovery")
        if pid in out:
            raise CampaignAdminError(f"--short-name product {pid} given twice")
        out[pid] = name
    return out


def _parse_kv(spec: str, parts: int, label: str) -> list:
    bits = spec.split(":")
    if len(bits) != parts:
        raise CampaignAdminError(f"--{label} expects {parts} colon-separated values, got {spec!r}")
    return bits


EMPTY_GROUP_REASON = (
    "the store's gateway group read lists every currency an active gateway in the group accepts, and "
    "a gateway with no currency list counts as accepting them all, so an empty list means the group "
    "has no active gateway. The card method it shows is listed for every group. Add an active gateway "
    "to the group under Settings > Payments, then re-run discover")


def _resolve_gateway_group(discovery: dict, currency: str, requested, additional=()):
    """Auto-select only when exactly one group lists every campaign currency;
    otherwise the operator must name one. Never guesses between candidates.

    Stricter than the Campaigns API on purpose. The API accepts a group whose
    `available_currencies` is empty and never checks the additional currencies,
    but checkout charges through an active gateway of the group that accepts the
    order's currency, so a currency the group does not list cannot be paid in."""
    wanted = [currency] + [c for c in additional if c != currency]

    def missing(g):
        return [c for c in wanted if c not in g["currencies"]]

    eligible = [g for g in discovery["gateway_groups"] if not missing(g)]
    if requested is not None:
        group = next((g for g in discovery["gateway_groups"] if g["id"] == requested), None)
        if group is None:
            raise CampaignAdminError(f"gateway group {requested} not found on the store")
        if not group["currencies"]:
            raise CampaignAdminError(f"gateway group {group['id']} ({group['name']}) lists no currencies: "
                                     f"{EMPTY_GROUP_REASON}")
        if currency not in group["currencies"]:
            raise CampaignAdminError(f"gateway group {group['id']} ({group['name']}) does not list {currency}")
        gap = missing(group)
        if gap:
            raise CampaignAdminError(
                f"gateway group {group['id']} ({group['name']}) does not list {', '.join(gap)} "
                f"(it lists {', '.join(group['currencies'])}), so no gateway in it can charge an order in "
                f"{'that currency' if len(gap) == 1 else 'those currencies'}. Add {'it' if len(gap) == 1 else 'them'} "
                "to a gateway's Accepted Currencies under Settings > Payments and re-run discover, or drop "
                f"{'it' if len(gap) == 1 else 'them'} from --additional-currencies")
        return group
    if len(eligible) == 1:
        return eligible[0]
    if not eligible:
        empty = [f"[{g['id']}] {g['name']}" for g in discovery["gateway_groups"] if not g["currencies"]]
        note = (f"; group(s) {', '.join(empty)} list no currencies: {EMPTY_GROUP_REASON}" if empty else "")
        raise CampaignAdminError(f"no gateway group on the store lists {', '.join(wanted)}{note}")
    opts = ", ".join(f"[{g['id']}] {g['name']}" + (" (store default)" if g.get("is_default") else "")
                     for g in eligible)
    raise CampaignAdminError(f"{len(eligible)} gateway groups list {', '.join(wanted)}; pass --gateway-group: {opts}")


def _subscription_option(product: dict, v: dict):
    """The variant's option title when it names a subscription, else None.

    A store that syncs from Shopify can carry a product's subscription variants as
    ordinary variants, with no NEXT subscription price, so the option title is the
    only signal. The product title is stripped first, so a one-time product whose
    own name says Subscription does not match."""
    title = v.get("title") or ""
    head = f"{product.get('title') or ''} - "
    option = title[len(head):] if product.get("title") and title.startswith(head) else title
    return option if re.search(r"\bsubscription\b", option, re.I) else None


def _refuse_subscription(what: str, product: dict, v: dict) -> None:
    """Every package recommend builds is one-time (it never sends the recurring
    fields), so a subscription variant in any role would sell a subscription item
    at a one-time price."""
    option = _subscription_option(product, v)
    if option is not None:
        raise CampaignAdminError(f"{what} {v['id']} is a subscription variant (option {option!r}); "
                                 "recommend builds one-time packages only, so pick a one-time variant")


def _select_hero_variants(hero: dict, spec: str, products: list) -> list:
    """The hero variants --hero-variants names, in catalogue order. Every id must be
    a purchasable variant of the hero product: a wrong id stops the run instead of
    quietly packaging fewer variants than the operator asked for."""
    ids = []
    for bit in str(spec).split(","):
        bit = bit.strip()
        try:
            vid = int(bit)
        except ValueError:
            raise CampaignAdminError(f"--hero-variants expects comma-separated variant ids; got {bit!r}")
        if vid in ids:
            raise CampaignAdminError(f"--hero-variants names variant {vid} twice; pass each variant once")
        ids.append(vid)
    own = {v["id"]: v for v in hero["variants"]}
    for vid in ids:
        v = own.get(vid)
        if v is None:
            owner = next((p for p in products for x in p["variants"] if x["id"] == vid), None)
            where = (f"it belongs to product {owner['id']} ({owner['title']!r})" if owner
                     else "it is not in the discovery")
            raise CampaignAdminError(
                f"--hero-variants: variant {vid} is not a variant of hero product {hero['id']} "
                f"({hero['title']!r}); {where}. The hero's variants are {sorted(own)}")
        if v.get("purchase_availability", "available") != "available":
            raise CampaignAdminError(
                f"--hero-variants: hero variant {vid} ({v.get('title')!r}) is not purchasable "
                f"(purchase_availability={v.get('purchase_availability')!r}); drop it or pick an available variant")
        _refuse_subscription("--hero-variants: hero variant", hero, v)
    return [v for v in hero["variants"] if v["id"] in ids]


def _parse_additional_currencies(spec, store: dict, currency: str) -> list:
    """--additional-currencies as a sorted list of codes the store has enabled. The
    campaign currency is refused, as the Campaigns API refuses it."""
    if spec is None:
        return []
    out = []
    for bit in str(spec).split(","):
        code = bit.strip().upper()
        if not code:
            continue
        if not CURRENCY_RE.match(code):
            raise CampaignAdminError(f"--additional-currencies expects comma-separated ISO 4217 codes; got {bit!r}")
        if code == currency:
            raise CampaignAdminError(f"--additional-currencies names {code}, which is the campaign currency "
                                     "(--currency); list only the currencies offered beside it")
        if code in out:
            raise CampaignAdminError(f"--additional-currencies names {code} twice")
        if code not in store["available_currencies"]:
            raise CampaignAdminError(
                f"additional currency {code} is not enabled on the store ({store['available_currencies']}); "
                "a currency is enabled by a Market that makes it public (Settings > Markets), then re-run discover")
        out.append(code)
    if not out:
        raise CampaignAdminError("--additional-currencies names no currency")
    return sorted(out)


PRICES_FILE_TOP = ("currencies", "source", "note")
PRICES_FILE_CURRENCY = ("variants", "packages", "shipping", "note")


def _fixed_price(value, code: str, where: str) -> str:
    """One price from a prices file, in plan form. A bool is refused before the
    number check because JSON true is an int to Python."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise CampaignAdminError(f"prices file: {where} in {code} must be a number; got {value!r}")
    d = _finite(_num(value))
    if d is None or d < 0:
        raise CampaignAdminError(f"prices file: {where} in {code} must be a number >= 0; got {value!r}")
    price = money(d)
    if not DECIMAL_RE.match(price):
        raise CampaignAdminError(f"prices file: {where} in {code} is {price}, more than 8 digits before the point")
    if code in ZERO_DECIMAL_CURRENCIES and D(price) != D(price).to_integral_value():
        raise CampaignAdminError(f"prices file: {where} in {code} is {price}; {code} has no minor unit, so a "
                                 "fixed price in it is a whole number")
    return price


def load_prices_file(path) -> dict:
    """A --prices-file, shape-checked: {"currencies": {CODE: {"variants": {variant_id:
    price}, "packages": {package_key: price}, "shipping": {store_code: price}}}}.
    A field the engine does not read is refused rather than skipped, because it may
    hold a price the operator expects to be used."""
    raw = load_json(path)
    if not isinstance(raw, dict) or not isinstance(raw.get("currencies"), dict) or not raw["currencies"]:
        raise CampaignAdminError(f"prices file {path}: expected an object with a non-empty \"currencies\" object")
    extra = sorted(set(raw) - set(PRICES_FILE_TOP))
    if extra:
        raise CampaignAdminError(f"prices file {path}: unsupported top-level field(s) {extra}; only "
                                 f"{', '.join(PRICES_FILE_TOP)} are read")
    out = {}
    for code, entry in raw["currencies"].items():
        if not isinstance(code, str) or not CURRENCY_RE.match(code):
            raise CampaignAdminError(f"prices file {path}: {code!r} is not an upper-case ISO 4217 code")
        if not isinstance(entry, dict):
            raise CampaignAdminError(f"prices file {path}: currencies.{code} must be an object")
        extra = sorted(set(entry) - set(PRICES_FILE_CURRENCY))
        if extra:
            raise CampaignAdminError(
                f"prices file {path}: currencies.{code} has field(s) {extra} the engine does not read. A package "
                "price that differs from its variant's price goes under packages.<package key> (the keys the "
                "plan prints, such as post-purchase-502); remove everything else")
        parsed = {}
        for section in ("variants", "packages", "shipping"):
            rows = entry.get(section) or {}
            if not isinstance(rows, dict):
                raise CampaignAdminError(f"prices file {path}: currencies.{code}.{section} must be an object")
            parsed[section] = {str(k): _fixed_price(v, code, f"{section}.{k}") for k, v in rows.items()}
        out[code] = parsed
    return out


def _attach_fixed_prices(packages: list, shipping: list, prices: dict, currency: str,
                         additional: list, rationale: list) -> None:
    """Give every package and shipping method its fixed price in each additional
    currency, from the parsed prices file. A package takes `packages[key]`, else
    `variants[variant id]`; a shipping method takes `shipping[store code]`. Every
    additional currency must be in the file, and every package and shipping method
    priced in it: a partly priced currency would leave the rest to forex, and the plan
    could not say what the cart charges in it."""
    missing = [c for c in additional if c not in prices]
    if missing:
        raise CampaignAdminError(
            f"--additional-currencies names {', '.join(missing)}, which the prices file does not price; add "
            f"{'it' if len(missing) == 1 else 'them'} to the file or drop {'it' if len(missing) == 1 else 'them'} "
            "from --additional-currencies")
    keys = {p["key"] for p in packages}
    for code, entry in sorted(prices.items()):
        stray = sorted(set(entry["packages"]) - keys)
        if stray:
            raise CampaignAdminError(f"prices file: currencies.{code}.packages names {stray}, which this plan "
                                     f"does not have; its package keys are {sorted(keys)}")
    for code in [currency] + additional:
        entry = prices.get(code)
        if entry is None:
            continue
        for p in packages:
            vid = str(p["product_variant_ids"][0])
            got = entry["packages"].get(p["key"], entry["variants"].get(vid))
            if got is None:
                raise CampaignAdminError(
                    f"prices file: {code} has no price for package {p['key']} (variant {vid}); add "
                    f"currencies.{code}.variants.{vid}, or currencies.{code}.packages.{p['key']} when the "
                    "package price differs from the variant's")
            if code == currency:
                if D(got) != D(p["price"]):
                    raise CampaignAdminError(
                        f"prices file: package {p['key']} is {got} in {code}, the campaign currency, and the "
                        f"plan prices it at {p['price']} from the command line; make them agree")
                continue
            if (D(got) == 0) != (D(p["price"]) == 0):
                raise CampaignAdminError(f"prices file: package {p['key']} is {got} in {code} and {p['price']} in "
                                         f"{currency}; a package is free in every currency or in none")
            p.setdefault("prices", {})[code] = got
        for s in shipping:
            got = entry["shipping"].get(s["shipping_method"])
            if got is None:
                raise CampaignAdminError(f"prices file: {code} has no price for shipping method "
                                         f"{s['shipping_method']}; add currencies.{code}.shipping.{s['shipping_method']}")
            if code == currency:
                if D(got) != D(s["price"]):
                    raise CampaignAdminError(
                        f"prices file: shipping {s['shipping_method']} is {got} in {code}, the campaign currency, "
                        f"and the plan charges {s['price']} from --shipping; make them agree")
                continue
            s.setdefault("prices", {})[code] = got
    unused = sorted(set(prices) - set(additional) - {currency})
    if unused:
        rationale.append(f"The prices file also prices {', '.join(unused)}; this plan does not offer "
                         f"{'it' if len(unused) == 1 else 'them'} (not in --additional-currencies).")


def recommend(discovery: dict, a: argparse.Namespace) -> dict:
    check_origin_binding(discovery, "discovery")
    store = discovery["store"]
    currency = (a.currency or (store["available_currencies"][0] if store["available_currencies"] else "USD")).upper()
    language = (a.language or (store["available_languages"][0] if store["available_languages"] else "en")).lower()
    if currency not in store["available_currencies"]:
        raise CampaignAdminError(f"currency {currency} is not enabled on the store ({store['available_currencies']})")
    if language not in store["available_languages"]:
        raise CampaignAdminError(f"language {language} is not enabled on the store ({store['available_languages']})")
    if a.ctc not in ("low", "high"):
        raise CampaignAdminError("--ctc must be low or high (operator judgement, never inferred)")
    if not DECIMAL_RE.match(str(a.anchor_price)):
        raise CampaignAdminError(f"--anchor-price {a.anchor_price!r} must be a positive decimal with at most 2 places")
    anchor = D(a.anchor_price)
    if anchor <= 0:
        raise CampaignAdminError(f"--anchor-price must be greater than 0; got {a.anchor_price}")
    additional = _parse_additional_currencies(getattr(a, "additional_currencies", None), store, currency)
    prices_file = getattr(a, "prices_file", None)
    fixed = load_prices_file(prices_file) if prices_file else None
    if fixed is not None and not additional:
        raise CampaignAdminError("--prices-file sets prices for additional currencies; pass "
                                 "--additional-currencies to say which ones this campaign offers")

    group = _resolve_gateway_group(discovery, currency, a.gateway_group, additional)

    methods = [m.strip() for m in a.payment_methods.split(",")] if a.payment_methods else list(group["payment_methods"])
    express = [m.strip() for m in a.express_methods.split(",")] if a.express_methods else list(group["express_payment_methods"])
    bad = [m for m in methods if m not in group["payment_methods"]]
    if bad:
        raise CampaignAdminError(f"payment methods {bad} are not offered by gateway group {group['id']} ({group['payment_methods']})")
    bad = [m for m in express if m not in group["express_payment_methods"]]
    if bad:
        raise CampaignAdminError(f"express methods {bad} are not offered by gateway group {group['id']} ({group['express_payment_methods']})")

    # hero product
    hero = next((p for p in discovery["products"] if p["id"] == a.hero), None)
    if hero is None:
        raise CampaignAdminError(f"hero product {a.hero} not found in discovery")
    hero_variants_spec = getattr(a, "hero_variants", None)
    if hero_variants_spec is None:
        variants = [v for v in hero["variants"] if v.get("purchase_availability", "available") == "available"]
        if not variants:
            raise CampaignAdminError(f"hero product {a.hero} has no purchasable variants")
    else:
        variants = _select_hero_variants(hero, hero_variants_spec, discovery["products"])
    hero_title = short_name(hero["title"])
    short_names = _parse_short_names(getattr(a, "short_name", None), discovery["products"])
    # The API appends " - {variant}" to the package name for variant packages,
    # so the plan sends the bare product name and records the variant separately.
    packages, keys_by_variant = [], {}
    for v in variants:
        key = f"hero-{v['id']}"
        keys_by_variant[v["id"]] = key
        packages.append({
            "key": key, "role": "hero", "name": hero_title, "variant_title": v.get("title"),
            "product_id": hero["id"], "product_variant_ids": [v["id"]], "price": money(anchor),
        })
    hero_keys = [p["key"] for p in packages]

    # shipping (required, explicit)
    if not a.shipping:
        raise CampaignAdminError("at least one --shipping <code>:<price>[:<key>] is required")
    codes = {m["code"] for m in discovery["shipping_methods"]}
    shipping = []
    for spec in a.shipping:
        # <code>:<price>[:<key>]. The platform allows one campaign shipping method
        # per store code, so a code appears once; the optional key only names it.
        bits = spec.split(":")
        if len(bits) not in (2, 3):
            raise CampaignAdminError(f"--shipping expects <code>:<price>[:<key>], got {spec!r}")
        code, price = bits[0], bits[1]
        if code not in codes:
            raise CampaignAdminError(f"shipping code {code!r} is not configured on the store ({sorted(codes)})")
        if not DECIMAL_RE.match(price):
            raise CampaignAdminError(f"shipping price {price!r} is not a decimal")
        entry = {"shipping_method": code, "price": money(D(price))}
        if len(bits) == 3:
            if not bits[2]:
                raise CampaignAdminError(f"--shipping {spec!r}: the key after the price is empty")
            entry["key"] = bits[2]
        if any(s["shipping_method"] == code for s in shipping):
            raise CampaignAdminError(
                f"shipping code {code!r} given twice; the Campaigns API allows one campaign shipping method "
                "per store code. A different price per bundle needs a different store shipping method, "
                "or one method plus a shipping discount offer")
        if any(ship_key(s) == ship_key(entry) for s in shipping):
            raise CampaignAdminError(f"shipping key {ship_key(entry)!r} given twice")
        shipping.append(entry)

    # bumps / upsells: explicit variant, price, pct; nothing inferred
    variant_index = {v["id"]: (p, v) for p in discovery["products"] for v in p["variants"]}
    seen_upsell_variants, seen_post_variants = set(), set()

    def add_extra(spec: str, role: str):
        """(package, pct, title, reused). An upsell reuses any hero or bump package
        for the same variant at the same price instead of creating a twin. Every
        bump is built before any upsell (they are separate argument lists), so the
        flag order on the command line does not matter. A bump always gets its own
        package so it never counts toward hero tiers."""
        parts = _parse_kv(spec, 3 if role == "upsell" else 2, role)
        try:
            vid = int(parts[0])
        except ValueError:
            raise CampaignAdminError(f"--{role} variant id must be an integer; got {parts[0]!r}")
        if vid not in variant_index:
            raise CampaignAdminError(f"{role} variant {vid} not found in discovery")
        if not DECIMAL_RE.match(parts[1]):
            raise CampaignAdminError(f"{role} price {parts[1]!r} is not a decimal")
        p, v = variant_index[vid]
        if v.get("purchase_availability", "available") != "available":
            raise CampaignAdminError(f"{role} variant {vid} is not purchasable "
                                     f"(purchase_availability={v.get('purchase_availability')!r}); pick an available variant")
        _refuse_subscription(f"{role} variant", p, v)
        title = short_name(p["title"])
        price = money(D(parts[1]))
        # Validated here, before the reuse check compares it: NaN or Infinity would
        # otherwise escape as an InvalidOperation traceback.
        pct = Decimal(whole_pct(parts[2], "upsell")) if role == "upsell" else None
        if role == "bump":
            held = next((x for x in packages if x.get("product_variant_ids") == [vid]), None)
            if held is not None:
                raise CampaignAdminError(
                    f"bump variant {vid} is already package {held['key']}; recommend builds one one-time "
                    "package per variant, and a bump on a hero variant would count toward the hero "
                    "quantity tiers. Choose a different variant or product for the bump")
        if role == "upsell":
            # Tracked apart from package roles: a reused hero or bump package keeps its
            # role, so a role check could never see the second occurrence.
            if vid in seen_upsell_variants:
                raise CampaignAdminError(f"upsell variant {vid} given twice; pass each upsell variant once")
            seen_upsell_variants.add(vid)
            # Match the (variant, price) pair across every package, not the variant
            # first: a differently priced hero must not hide an exact bump match.
            same = next((x for x in packages if x.get("product_variant_ids") == [vid]
                         and D(x["price"]) == D(price)), None)
            if same is not None:
                rationale.append(f"Upsell {title} ({v.get('title')}) reuses package {same['key']}: same variant "
                                 "at the same price, so no second package is created.")
                return same, pct, title, True
            held = next((x for x in packages if x.get("product_variant_ids") == [vid]), None)
            if held is not None:
                # One one-time package per variant: the price difference has to come from the
                # voucher. Suggest the whole percentage that lands nearest the target,
                # priced with the plan's --rounding, which the upsell voucher carries.
                # The landing is searched, not inverted: with an ending it moves in
                # whole-dollar steps, so the nearest percentage by arithmetic can land
                # a dollar off. Ties go to the percentage nearest the arithmetic one.
                ending = a.rounding or None
                base = D(held["price"])
                target = landed_unit(D(price), pct, ending) if Decimal(0) < pct < Decimal(100) else None
                hint = ""
                if target is not None and base > target:
                    exact = (base - target) / base * 100
                    lands = {w: landed_unit(base, Decimal(w), ending) for w in range(1, 100)}
                    fits = [w for w in lands if lands[w] < base]
                    if fits:
                        whole = min(fits, key=lambda w: (abs(lands[w] - target), abs(Decimal(w) - exact)))
                        hint = (f" To land near {money(target)}, pass --upsell {vid}:{held['price']}:{whole} "
                                f"(lands at {money(lands[whole])}).")
                raise CampaignAdminError(
                    f"upsell variant {vid} is already package {held['key']} at {held['price']}; the Campaigns "
                    f"API allows one one-time package per variant, so the upsell reuses that package at its price and "
                    f"the voucher percentage sets the upsell price.{hint}")
        if role == "post-purchase":
            if vid in seen_post_variants:
                raise CampaignAdminError(f"post-purchase variant {vid} given twice; pass each variant once")
            seen_post_variants.add(vid)
            held = next((x for x in packages if x.get("product_variant_ids") == [vid]), None)
            if held is not None:
                # The upsell vouchers are all built by now. One scoped to this package
                # is redeemable on the same upsell page, so the package would carry two
                # prices there: its voucher's and this full one.
                voucher = next((o for o in offers if o.get("offer_type") == "voucher"
                                and held["key"] in o["condition"]["package_keys"]), None)
                if voucher is not None:
                    raise CampaignAdminError(
                        f"post-purchase variant {vid} is package {held['key']}, which upsell voucher "
                        f"{voucher['code']} ({voucher['key']}) discounts on the upsell page; sell it there at its "
                        "full price (--post-purchase) or with that voucher (--upsell), not both")
                if D(held["price"]) == D(price):
                    rationale.append(f"Post-purchase {title} ({v.get('title')}) reuses package {held['key']}: same "
                                     "variant at the same price, so no second package is created.")
                    return held, None, title, True
                raise CampaignAdminError(
                    f"post-purchase variant {vid} is already package {held['key']} at {held['price']}; the "
                    "Campaigns API allows one one-time package per variant. Pass --post-purchase "
                    f"{vid}:{held['price']} to sell that package after the order at its price, or an upsell "
                    "voucher to discount it")
        pkg = {"key": f"{role}-{vid}", "role": role, "name": title, "variant_title": v.get("title"),
               "product_id": p["id"], "product_variant_ids": [vid], "price": price}
        packages.append(pkg)
        return pkg, pct, title, False

    offers, landed, rationale, handoff, blockers = [], [], [], [], []
    if hero_variants_spec is not None:
        # Every hero-scoped row and offer below is built from hero_keys, so the
        # left-out variants are named once here for the plan review.
        left_out = [f"{v['id']} ({v.get('title')})" for v in hero["variants"] if v["id"] not in keys_by_variant]
        rationale.append(f"Hero packages restricted by --hero-variants to {sorted(keys_by_variant)}. "
                         f"Left out of the hero packages and every hero-scoped offer: "
                         f"{', '.join(left_out) or 'none'}.")
    else:
        subs = [f"{v['id']} ({_subscription_option(hero, v)})" for v in variants if _subscription_option(hero, v)]
        if subs:
            rationale.append(f"Hero variants whose option title names a subscription are packaged one-time at the "
                             f"anchor: {', '.join(subs)}. A one-time funnel must not sell them; pass "
                             "--hero-variants with the one-time variant ids.")
    rounding = a.rounding if a.rounding else None
    if rounding not in PRICE_ROUNDINGS:
        raise CampaignAdminError(f"--rounding must be one of {PRICE_ROUNDINGS[1:]}")

    offers_supported = discovery.get("offers_supported", "unknown")
    if offers_supported is False:
        handoff.append("Offers API not available on this store: create tier/voucher offers in the dashboard (the campaign's Offers tab).")

    def whole_pct(x, what):
        try:
            d = D(x)
        except CampaignAdminError:
            raise CampaignAdminError(f"{what} percentage must be a whole number in [1, 99]; got {x}")
        # A 100% discount yields a zero-priced unit, which this tool never creates on
        # purpose; reject it here so it fails at plan time, not at checkout.
        if d != d.to_integral_value() or not (Decimal(0) < d < Decimal(100)):
            hint = ("; for a full-price package sold after the order, pass --post-purchase "
                    "<variant_id>:<price> instead" if what == "upsell" and d == 0 else "")
            raise CampaignAdminError(f"{what} percentage must be a whole number in [1, 99]; got {x}{hint}")
        return int(d)

    offer_kind = getattr(a, "offer_type", None) or "quantity"
    if offer_kind not in OFFER_KINDS:
        raise CampaignAdminError(f"--offer-type must be one of {', '.join(OFFER_KINDS)}; got {offer_kind!r}")
    paid_qty = getattr(a, "paid_qty", None)
    free_qty = getattr(a, "free_qty", None)
    gift_specs = getattr(a, "gift", None) or []
    gift_mode = getattr(a, "gift_mode", None) or "auto"
    if gift_mode not in ("auto", "select"):
        raise CampaignAdminError("--gift-mode must be auto (funnel silent-add) or select (customer picks)")

    if offer_kind == "quantity":
        if paid_qty is not None or free_qty is not None:
            raise CampaignAdminError(
                "quantity offers use --tiers (Buy 1/2/3 percentages), not --paid-qty/--free-qty; "
                "pass --offer-type bxgy for a buy-X-get-Y approximation")
    elif offer_kind == "bxgy":
        if a.ctc == "high":
            raise CampaignAdminError(
                "buy-X-get-Y is a quantity structure; --ctc high refuses quantity deals. "
                "Use --ctc low, or --offer-type quantity for a high-CTC single-unit plan")
        if a.tiers is not None:
            raise CampaignAdminError(
                "--tiers is the quantity-offer ladder and cannot be combined with --offer-type bxgy: "
                "a Buy 1 percentage above the BXGY rate is a non-monotonic mix, where the engine "
                "prefers the offer with the bigger minimum quantity but the landed-price forecast "
                "assumes the deepest percentage wins, so the plan would misstate the price. "
                "Omit --tiers for Buy 1 at list plus the BXGY offer")
        if paid_qty is None or free_qty is None:
            raise CampaignAdminError("--offer-type bxgy requires --paid-qty and --free-qty")
        bxgy_percentage(paid_qty, free_qty)
    else:
        if not gift_specs:
            raise CampaignAdminError(
                "--offer-type gwp requires at least one --gift <variant_id>:<price>[:<qty>]")
        if paid_qty is not None or free_qty is not None:
            raise CampaignAdminError(
                "gift-with-purchase cannot discount a different product based on hero quantity "
                "(condition and benefit share one package list). Use --offer-type bxgy for "
                "same-product buy-X-get-Y, or --offer-type quantity --gift ... to add a gift "
                "beside quantity tiers")
        if a.tiers is not None:
            raise CampaignAdminError(
                "--tiers is for --offer-type quantity; to combine quantity tiers with a gift, "
                "use --offer-type quantity and pass --gift")

    if offer_kind == "quantity":
        tiers = [whole_pct(t, "tier") for t in (a.tiers.split(",") if a.tiers else DEFAULT_TIERS)]
        if a.ctc == "low":
            rationale.append("Low CTC: one one-time package per variant at the anchor price; Buy 1/2/3 automatic tier offers "
                             "(offer doctrine: Cost-to-consumer). Tiers are offers, never quantity packages "
                             "(offer doctrine: Naming and scoping).")
            for qty, pct in enumerate(tiers, start=1):
                unit = check_rounding_discount(f"{hero_title} - Buy {qty} - {pct}%", anchor, D(pct), rounding)
                if unit <= 0:
                    raise CampaignAdminError(f"Buy {qty} tier at {pct}% yields a non-positive unit price ({unit}); "
                                             "lower the discount or raise the anchor")
                landed.append({"tier": f"Buy {qty}", "kind": "tier", "qty": qty,
                               "offer_key": f"tier-{qty}" if offers_supported is not False else None,
                               "package_keys": list(hero_keys),
                               "anchor": money(anchor), "pct": pct,
                               "unit_after": money(unit), "order_total": money(unit * qty)})
                if offers_supported is not False:
                    offers.append({
                        "key": f"tier-{qty}", "name": f"{hero_title} - Buy {qty} - {pct}%",
                        "offer_type": "offer", "code": None,
                        "condition": {"type": "count", "value": qty, "package_keys": list(hero_keys)},
                        "benefit": {"type": "package_percentage", "value": money(D(pct)), "price_rounding": rounding},
                    })
        else:
            rationale.append("High CTC: single-unit packages, no quantity tiers; AOV comes from low-friction bumps "
                             "and post-purchase upsells (offer doctrine: Cost-to-consumer).")
            landed.append({"tier": "Buy 1", "kind": "single", "qty": 1, "offer_key": None,
                           "package_keys": list(hero_keys),
                           "anchor": money(anchor), "pct": 0,
                           "unit_after": money(anchor), "order_total": money(anchor)})
    elif offer_kind == "bxgy":
        pct = D(money(bxgy_percentage(paid_qty, free_qty)))
        total_qty = paid_qty + free_qty
        unit = check_rounding_discount(
            f"{hero_title} - Buy {paid_qty} get {free_qty} free (~{money(pct)}%)", anchor, pct, rounding)
        if unit <= 0:
            raise CampaignAdminError(
                f"buy {paid_qty} get {free_qty} free at {money(pct)}% yields a non-positive unit price ({unit}); "
                "lower the free quantity or raise the anchor")
        landed_total = unit * total_qty
        paid_total = anchor * paid_qty
        if landed_total == paid_total:
            match = (f"At exactly {total_qty} equal-priced units it lands at {money(landed_total)}, which "
                     f"matches paying for the paid quantity; it is not Nth-unit-free.")
        else:
            match = (f"At exactly {total_qty} equal-priced units it lands at {money(landed_total)}, not the "
                     f"{money(paid_total)} that paying for {paid_qty} at the anchor would cost: the percentage is held to "
                     "2 decimals, the discount is rounded up to the cent, and price_rounding (when set) moves the "
                     "unit price. Customer copy must quote the landed total, not 'for the price of "
                     f"{paid_qty}'. It is not Nth-unit-free.")
        rationale.append(
            f"Buy {paid_qty} get {free_qty} free is an approximation: the Campaigns App has no free-unit "
            f"benefit, so this is a count-{total_qty} automatic offer at {money(pct)}% off every in-scope unit "
            f"(offer doctrine: Buy-X-get-Y approximation). " + match)
        rationale.append(
            "Which unit is free is not merchant-chosen: the engine applies the same percentage to every "
            "matching unit, including mixed-price variants (proportional-off-all, not cheapest-free or "
            "most-expensive-free).")
        extra_qty = total_qty + 1
        extra_engine = unit * extra_qty
        extra_true = true_bxgy_payable(anchor, paid_qty, free_qty, extra_qty)
        rationale.append(
            f"The offer does not repeat per extra qualifying set. Qty {extra_qty} still gets {money(pct)}% off "
            f"all {extra_qty} units (engine {money(extra_engine)}) rather than one complete deal plus leftover "
            f"units at full price (true repeating BOGO {money(extra_true)}).")
        # Buy 1 at list uses the standard landed shape (no BXGY columns); only the
        # deal and over-qty rows carry paid_qty / free_qty / approximation fields.
        landed.append({"tier": "Buy 1", "kind": "single", "qty": 1, "offer_key": None,
                       "package_keys": list(hero_keys),
                       "anchor": money(anchor), "pct": 0,
                       "unit_after": money(anchor), "order_total": money(anchor)})
        offer_key = f"bxgy-{paid_qty}-{free_qty}" if offers_supported is not False else None
        landed.append(_bxgy_landed_row(
            f"Buy {paid_qty} get {free_qty} free", "tier", total_qty, offer_key,
            hero_keys, anchor, pct, unit, paid_qty, free_qty))
        landed.append(_bxgy_landed_row(
            f"Buy {extra_qty} (engine; not true repeat)", "tier", extra_qty, offer_key,
            hero_keys, anchor, pct, unit, paid_qty, free_qty,
            note=f"engine applies {money(pct)}% to all units once count {total_qty} is met"))
        if offers_supported is not False:
            offers.append({
                "key": offer_key,
                "name": f"{hero_title} - Buy {paid_qty} get {free_qty} free (~{money(pct)}%)",
                "offer_type": "offer", "code": None,
                "condition": {"type": "count", "value": total_qty, "package_keys": list(hero_keys)},
                "benefit": {"type": "package_percentage", "value": money(pct), "price_rounding": rounding},
            })
    else:
        rationale.append(
            "Gift with purchase: the hero sells at the anchor with no quantity-tier percentages. "
            "A 100% package_percentage scoped only to the gift package makes the gift free when it is "
            "in the cart. The Offers API cannot key that on hero quantity or spend, cannot auto-add or "
            "auto-remove the gift, and cannot discount the gift based on a different product "
            "(offer doctrine: Gift with purchase).")
        if a.ctc == "low":
            rationale.append(
                "GWP at low CTC: no Buy 1/2/3 ladder on the hero; the gift package is the only "
                "offer-engine hook for this offer type. To keep quantity tiers beside a gift, use "
                "--offer-type quantity --gift ...")
        landed.append({"tier": "Buy 1", "kind": "single", "qty": 1, "offer_key": None,
                       "package_keys": list(hero_keys),
                       "anchor": money(anchor), "pct": 0,
                       "unit_after": money(anchor), "order_total": money(anchor)})

    # A free-shipping threshold is only worth emitting if verify can pin it: it
    # needs a landed row at exactly N units and one at N - 1 (see
    # _free_shipping_coverage). Tier rows run Buy 1..len(tiers) with no gaps, so
    # N in [2, top] guarantees both.
    min_qty = a.free_shipping_min_qty
    if min_qty is not None:
        if a.free_shipping:
            raise CampaignAdminError("pass --free-shipping (every order) or --free-shipping-min-qty N (Buy N+), "
                                     "not both")
        if type(min_qty) is not int or min_qty < 2:
            raise CampaignAdminError("--free-shipping-min-qty must be a whole number >= 2; "
                                     "use --free-shipping alone for free shipping on every order")
        top = max(l["qty"] for l in landed)
        if min_qty > top:
            covered = f"Buy 1..{top}" if top > 1 else "Buy 1"
            raise CampaignAdminError(
                f"--free-shipping-min-qty {min_qty} cannot be verified: landed rows only cover {covered}; "
                "add tiers, lower it, or hand-author the plan and prove it with your own calculate probes")
    free_ship = bool(a.free_shipping) or min_qty is not None

    for spec in a.bump or []:
        pkg, _, _, _ = add_extra(spec, "bump")
        rationale.append(f"Checkout bump {pkg['name']} at {pkg['price']} (operator-specified).")

    # Upsells: one voucher per (product, percentage), scoped to every variant package
    # of that product at that percentage.
    groups = {}
    for spec in a.upsell or []:
        pkg, pct, title, reused = add_extra(spec, "upsell")
        pct = whole_pct(pct, "upsell")
        g = groups.setdefault((pkg["product_id"], pct), {"title": title, "pct": pct, "items": []})
        g["items"].append((pkg, reused))
    groups_per_product = {}
    for (pid, _), g in groups.items():
        groups_per_product[pid] = groups_per_product.get(pid, 0) + 1
    products_per_title = {}
    for (pid, _), g in groups.items():
        products_per_title.setdefault(g["title"], set()).add(pid)

    # Voucher codes are {SHORT NAME}{PCT}. A stem is resolved only for a product
    # whose voucher is actually generated, so an unused hero or an offers-less
    # store never trips the empty-stem error. Two products that land on the same
    # stem or the same code stop the run: the operator picks a --short-name.
    stem_owner, code_owner, stems, voucher_codes = {}, {}, {}, []

    def stem_for(pid, title):
        if pid not in stems:
            source = "short-name" if pid in short_names else "generated"
            stem = short_names.get(pid) or code_stem(title)
            prev = stem_owner.get(stem)
            if prev is not None and prev[0] != pid:
                raise CampaignAdminError(
                    f"products {prev[0]} ({prev[1]!r}) and {pid} ({title!r}) both shorten to voucher code "
                    f"name {stem}; pass --short-name <product_id>:<NAME> for one of them")
            stem_owner[stem] = (pid, title)
            stems[pid] = (stem, source)
            rationale.append(f"Voucher code name {stem} for {title}" +
                             (" (--short-name)." if source == "short-name" else "."))
        return stems[pid]

    def claim_code(pid, title, code):
        prev = code_owner.get(code)
        if prev is not None and prev[0] != pid:
            raise CampaignAdminError(
                f"products {prev[0]} ({prev[1]!r}) and {pid} ({title!r}) would both get voucher code {code}; "
                "pass --short-name <product_id>:<NAME> for one of them")
        code_owner[code] = (pid, title)

    upsell_codes = set()
    for (pid, pct), g in groups.items():
        title, items = g["title"], g["items"]
        key = f"upsell-{pid}-{pct}"
        # Two upsold products can share a title; fold the product id into the
        # offer name only then, so names stay unique in the campaign.
        twin = len(products_per_title[title]) > 1
        offer_name = f"{title} ({pid}) - {pct}%" if twin else f"{title} - {pct}%"
        code = None
        if offers_supported is not False:
            stem, source = stem_for(pid, title)
            code = code_from(stem, pct)
            claim_code(pid, title, code)
            upsell_codes.add(code)
            voucher_codes.append({"offer_key": key, "product_id": pid, "title": title,
                                  "short_name": stem, "generated_code": code, "source": source})
        solo = (groups_per_product[pid] == 1 and len(items) == 1
                and len(products_per_title[title]) == 1)
        who = f"{title} ({pid})" if twin else title
        for pkg, _ in items:
            unit = check_rounding_discount(f"{offer_name} ({pkg['key']})", D(pkg["price"]), Decimal(pct), rounding)
            # Labels become verify case names, so they must be unique: the bare product
            # name only when this product has exactly one upsell package in the plan.
            label = (f"Upsell {title}" if solo else
                     f"Upsell {pkg.get('variant_title') or pkg['name']} - {pct}% ({pkg['key']})")
            landed.append({"tier": label, "kind": "upsell", "qty": 1,
                           "offer_key": key if offers_supported is not False else None,
                           "package_keys": [pkg["key"]],
                           "anchor": pkg["price"], "pct": pct,
                           "unit_after": money(unit), "order_total": money(unit)})
        keys = [pkg["key"] for pkg, _ in items]
        if offers_supported is not False:
            offers.append({
                "key": key, "name": offer_name,
                "offer_type": "voucher", "code": code,
                "condition": {"type": "any", "value": None, "package_keys": keys},
                "benefit": {"type": "package_percentage", "value": money(D(pct)), "price_rounding": rounding},
            })
        voucher = f"one voucher {code}" if code else "one voucher (not created: offers unavailable)"
        rationale.append(f"Upsell {who}: {voucher} scoped to {len(keys)} variant package(s) {keys}; "
                         "variants at one percentage share one voucher (site offers do not apply post-purchase).")
        shared = [pkg["key"] for pkg, reused in items if reused]
        if shared and code:
            handoff.append(
                f"Upsell voucher {code} is scoped to {shared}, which are also sold on the checkout page. "
                "A voucher works on every page, so the code also applies at checkout if a shopper enters "
                "it there, stacking on any checkout offer. Never show this code on the checkout page.")
    # Surface a partial or split upsell rather than let it pass quietly: the operator
    # chooses which variants to upsell, so this informs instead of refusing.
    for pid in groups_per_product:
        pcts = sorted(pct for (gp, pct) in groups if gp == pid)
        title = next(g["title"] for (gp, _), g in groups.items() if gp == pid)
        if len(pcts) > 1:
            rationale.append(f"Upsell {title} is split across {len(pcts)} vouchers because its variants were "
                             f"given different percentages ({pcts}). Give them one percentage for one voucher.")
        product = next((x for x in discovery["products"] if x["id"] == pid), None)
        if product:
            buyable = {v["id"] for v in product["variants"]
                       if v.get("purchase_availability", "available") == "available"}
            given = {vid for (gp, _), g in groups.items() if gp == pid
                     for pkg, _ in g["items"] for vid in pkg["product_variant_ids"]}
            if buyable - given:
                rationale.append(f"Upsell {title} covers {len(given & buyable)} of its {len(buyable)} purchasable "
                                 f"variants; variants {sorted(buyable - given)} are not in any upsell voucher.")
    # Post-purchase packages: sold on an upsell page at their package price, with no
    # voucher. The row is an upsell row at 0%, so verify prices it in upsell mode.
    post_items = [add_extra(spec, "post-purchase") for spec in getattr(a, "post_purchase", None) or []]
    hero_post_keys = []  # post-purchase packages that are hero packages, for the exit-voucher note below
    post_per_product = {}
    for pkg, _, _, _ in post_items:
        post_per_product[pkg["product_id"]] = post_per_product.get(pkg["product_id"], 0) + 1
    for pkg, _, title, reused in post_items:
        solo = post_per_product[pkg["product_id"]] == 1
        label = (f"Post-purchase {title}" if solo else
                 f"Post-purchase {pkg.get('variant_title') or pkg['name']} ({pkg['key']})")
        landed.append({"tier": label, "kind": "upsell", "qty": 1, "offer_key": None,
                       "package_keys": [pkg["key"]],
                       "anchor": pkg["price"], "pct": 0,
                       "unit_after": pkg["price"], "order_total": pkg["price"]})
        rationale.append(f"Post-purchase {title} ({pkg.get('variant_title')}) at {pkg['price']}, its package price: "
                         "an upsell-page package with no voucher (operator-specified). The order is charged "
                         "in the currency the first order was placed in.")
        if reused and pkg.get("role") == "hero":
            hero_post_keys.append(pkg["key"])
            handoff.append(f"Post-purchase package {pkg['key']} is also a hero package on the checkout page; "
                           "the upsell page sells it again at the same price.")
    upsell_labels = [l["tier"] for l in landed if l["kind"] == "upsell"]
    if len(upsell_labels) != len(set(upsell_labels)):
        raise CampaignAdminError(f"upsell landed labels are not unique: {upsell_labels} (bug)")

    gift_keys = []
    for spec in gift_specs:
        bits = spec.split(":")
        if len(bits) not in (2, 3):
            raise CampaignAdminError(f"--gift expects <variant_id>:<price>[:<qty>], got {spec!r}")
        try:
            vid = int(bits[0])
        except ValueError:
            raise CampaignAdminError(f"--gift variant id must be an integer; got {bits[0]!r}")
        if not DECIMAL_RE.match(bits[1]):
            raise CampaignAdminError(f"--gift price {bits[1]!r} is not a decimal")
        gift_price = D(bits[1])
        if gift_price <= 0:
            raise CampaignAdminError(f"--gift price must be greater than 0; got {bits[1]!r}")
        qty = 1
        if len(bits) == 3:
            try:
                qty = int(bits[2])
            except ValueError:
                raise CampaignAdminError(f"--gift qty must be an integer >= 1; got {bits[2]!r}")
            if qty < 1:
                raise CampaignAdminError(f"--gift qty must be an integer >= 1; got {bits[2]!r}")
        if vid not in variant_index:
            raise CampaignAdminError(f"gift variant {vid} not found in discovery")
        p, v = variant_index[vid]
        if v.get("purchase_availability", "available") != "available":
            raise CampaignAdminError(
                f"gift variant {vid} is not purchasable "
                f"(purchase_availability={v.get('purchase_availability')!r}); pick an available variant")
        _refuse_subscription("gift variant", p, v)
        used = {x for pkg in packages for x in (pkg.get("product_variant_ids") or [])}
        if vid in used:
            raise CampaignAdminError(
                f"gift variant {vid} is already a hero, bump, upsell or gift package; "
                "the 100% gift offer must not share a variant with a paid item")
        title = short_name(p["title"])
        pkg = {"key": f"gift-{vid}", "role": "gift", "name": title, "variant_title": v.get("title"),
               "product_id": p["id"], "product_variant_ids": [vid], "price": money(gift_price)}
        packages.append(pkg)
        gift_keys.append(pkg["key"])
        unit = landed_unit(gift_price, Decimal(100), None)
        landed.append({"tier": f"Gift {title}", "kind": "single", "qty": qty,
                       "offer_key": "gift-free" if offers_supported is not False else None,
                       "package_keys": [pkg["key"]],
                       "anchor": pkg["price"], "pct": 100,
                       "unit_after": money(unit), "order_total": money(unit * qty)})
        rationale.append(f"Gift package {title} at {pkg['price']}; a 100% package_percentage scoped only "
                         "to this package makes it free when it is in the cart "
                         "(offer doctrine: Gift with purchase).")
    if gift_keys:
        if offers_supported is not False:
            offers.append({
                "key": "gift-free", "name": f"{hero_title} - Gift free",
                "offer_type": "offer", "code": None,
                "condition": {"type": "any", "value": None, "package_keys": list(gift_keys)},
                "benefit": {"type": "package_percentage", "value": "100.00", "price_rounding": None},
            })
        if rounding:
            rationale.append("The gift offer omits price_rounding even though --rounding was set: "
                             "100% with charm rounding would land at the charm cents, not free.")
        if gift_mode == "auto":
            handoff.append(
                "Give the page builder the gift package IDs. In the checkout markup, add "
                "each gift package as a bundle item with \"noSlot\": true so the SDK silently adds it. "
                "This skill does not write funnel markup. The engine will not remove the gift if the "
                "shopper no longer qualifies; qualification is only that the gift is in the cart.")
        else:
            handoff.append(
                "Gift selection is funnel work: show the gift package as a visible choice (not a silent "
                "noSlot add). This skill does not write funnel markup. The 100% offer fires whenever "
                "the gift package is in the cart, whether or not the hero is present.")
        handoff.append(
            "Campaigns App cannot key a gift on hero quantity or spend, cannot auto-add or auto-remove "
            "it from the offer engine, and cannot discount a different product than the one that "
            "qualified. Min-spend GWP is a platform gap. How a 100%-off line appears on orders, "
            "fulfilment and refunds versus a true free gift is unverified; do not invent accounting rules.")

    def _is_zero(x):
        try:
            return D(x) == 0
        except CampaignAdminError:
            return False
    exit_pct = DEFAULT_EXIT_PCT if a.exit is None else (0 if _is_zero(a.exit) else whole_pct(a.exit, "exit"))
    if exit_pct and offers_supported is not False:
        if a.exit_code:
            exit_code, exit_stem, exit_source = a.exit_code, short_names.get(hero["id"]), "exit-code"
        else:
            exit_stem, exit_source = stem_for(hero["id"], hero_title)
            exit_code = code_from(exit_stem, exit_pct)
        if exit_code in upsell_codes:
            raise CampaignAdminError(
                f"the exit voucher code {exit_code} is also an upsell voucher code (an upsell of the hero "
                f"product at {exit_pct}%); pass a short --exit-code such as SAVE{exit_pct}")
        claim_code(hero["id"], hero_title, exit_code)
        voucher_codes.append({"offer_key": "exit-pop", "product_id": hero["id"], "title": hero_title,
                              "short_name": exit_stem, "generated_code": exit_code, "source": exit_source})
        offers.append({
            "key": "exit-pop", "name": f"{hero_title} - Exit - {exit_pct}%",
            "offer_type": "voucher", "code": exit_code,
            "condition": {"type": "any", "value": None, "package_keys": list(hero_keys)},
            "benefit": {"type": "package_percentage", "value": money(D(exit_pct)), "price_rounding": rounding},
        })
        # The exit voucher stacks on the tier price, so every hero row it can meet
        # must still come out below that row's price. Gift rows are out of scope.
        for row in landed:
            if row["kind"] in ("tier", "single") and set(row["package_keys"]) <= set(hero_keys):
                check_rounding_discount(f"{hero_title} - Exit - {exit_pct}% on {row['tier']}",
                                        D(row["unit_after"]), D(exit_pct), rounding)
        rationale.append(f"Exit-pop voucher for an additional {exit_pct}% applies on top of the tier price "
                         "(offer doctrine: Rounding and stacking).")
        if hero_post_keys:
            handoff.append(f"Exit voucher {exit_code} is scoped to the hero packages, so it also works on the "
                           f"upsell page for post-purchase package(s) {hero_post_keys} if a shopper enters it. "
                           "Never show that code on the upsell page.")
    if free_ship:
        rule = "every order" if min_qty is None else f"Buy {min_qty}+"
        if offers_supported is not False:
            if min_qty is None:
                name = f"{hero_title} - Free Shipping"
                cond = {"type": "any", "value": None, "package_keys": list(hero_keys)}
                rationale.append("Free shipping on every checkout order (automatic offer on the hero packages).")
            else:
                name = f"{hero_title} - Free Shipping - Buy {min_qty}+"
                cond = {"type": "count", "value": min_qty, "package_keys": list(hero_keys)}
                checkout = [l for l in landed if l["kind"] in ("tier", "single")]
                free = ", ".join(l["tier"] for l in checkout if l["qty"] >= min_qty) or "none"
                paid = ", ".join(l["tier"] for l in checkout if l["qty"] < min_qty) or "none"
                rationale.append(f"Free shipping on Buy {min_qty}+ (count condition on the hero packages): "
                                 f"ships free: {free}; pays shipping: {paid}. Upsells carry no shipping.")
            offers.append({
                "key": "free-shipping", "name": name,
                "offer_type": "offer", "code": None,
                "condition": cond,
                "benefit": {"type": "shipping_percentage", "value": "100.00", "price_rounding": None},
            })
        else:
            # verify refuses a plan whose hash changed after apply, so a dashboard
            # offer can never be folded back into this plan; it is proven by hand.
            probe = "1 unit" if min_qty is None else f"{min_qty - 1} and {min_qty} units"
            handoff.append(f"Free shipping requested ({rule}): create the automatic 100% shipping offer on the "
                           "hero packages in the dashboard (the campaign's Offers tab), then prove it with "
                           f"carts/calculate probes at {probe}.")
            rationale.append(f"Free shipping ({rule}) is not in this plan because the Offers API is unavailable; "
                             "verify will expect paid shipping on every checkout case, so the dashboard offer "
                             "is proven by hand probes, not by verify.")

    if not discovery.get("metadata_checked", True):
        err = discovery.get("metadata_error") or {}
        status, reason = err.get("status"), err.get("reason") or "the metadata read failed"
        hint = (f" The API key needs {METADATA_SCOPES}; create a key that has them, then re-run discover."
                if status in (401, 403) else
                " Re-run discover and confirm the 11 definitions exist before apply.")
        blockers.append(f"Campaign metadata definitions could not be audited (status {status}: {reason}).{hint}")
    else:
        if discovery.get("metadata_missing"):
            blockers.append("Campaign metadata definitions missing on the store: "
                            f"{discovery['metadata_missing']}. Run \"{PROG} metadata --store "
                            f"{discovery['store_slug']} --apply\" (the key needs metadata:write), "
                            "then re-run discover, then recommend again.")
        for c in discovery.get("metadata_conflicts") or []:
            blockers.append(f"Metadata key {c['key']} is defined on {c['defined_on']} but campaigns need it on "
                            f"{c['needs']}; correct it in Settings > Metadata, then re-run discover. "
                            "This tool never edits an existing definition.")
    plan_name = a.name or hero_title
    if any(c.get("name") == plan_name for c in discovery.get("campaigns", [])):
        blockers.append(f"A campaign named {plan_name!r} already exists on the store; choose another name "
                        "with --name.")

    handoff += [
        "Allowed Domains (Development/Production) are set in the dashboard: Campaign > Settings.",
        "PayPal account (if any) is linked in the dashboard; the API takes paypal_account_id only.",
        "Build the funnel with the campaign api_key from the run manifest and the package ids below.",
    ]
    if a.countries:
        countries = [c.strip().upper() for c in a.countries.split(",")]
    else:
        chosen = {sm["shipping_method"] for sm in shipping}
        countries = sorted({c for m in discovery["shipping_methods"] if m["code"] in chosen
                            for c in (m.get("countries") or []) if c})
    for pid in sorted(set(short_names) - {v["product_id"] for v in voucher_codes if v["source"] == "short-name"}):
        rationale.append(f"--short-name {pid}:{short_names[pid]} was not used: product {pid} gets no generated "
                         "voucher code in this plan (not an upsell, or not the hero of a generated exit code).")
    # Read before anything is built from it, so an offer-less store is refused
    # with its own reason rather than by reland further down.
    offers_available = getattr(a, "offers_available", None)
    if offers_available is not None:
        if offers_available not in ("true", "false"):
            raise CampaignAdminError(f"--offers-available must be true or false; got {offers_available!r}")
        if offers_supported is False:
            raise CampaignAdminError(
                "--offers-available cannot apply: this store answers 404/405 on the offers endpoint, so the plan "
                "carries no offers (they are a dashboard hand-off) and nothing can be switched off here; switch "
                "them off in the dashboard instead")
    if fixed is not None:
        _attach_fixed_prices(packages, shipping, fixed, currency, additional, rationale)
    if additional:
        rationale.append(
            f"Also offered in {', '.join(additional)} (--additional-currencies). "
            + ("Every package and shipping method has a fixed price in each, from --prices-file; apply "
               "sets them right after creating each one, with recalculate_prices false."
               if fixed is not None else
               "No --prices-file: the store converts each price from "
               f"{currency} by forex when a package or shipping method is created, so the plan cannot say "
               "what the cart charges in them; verify reads those prices back and prices carts from them."))
        zero = [c for c in additional if c in ZERO_DECIMAL_CURRENCIES]
        if zero and any(o["benefit"]["type"] == "package_percentage" and D(o["benefit"]["value"]) < 100
                        for o in offers):
            rationale.append(f"{', '.join(zero)} {'has' if len(zero) == 1 else 'have'} no minor unit, but the cart "
                             "engine rounds a percentage discount up to the cent in every currency, so a discounted "
                             "price there can land on a fraction. Check the landed prices per currency.")
        if group.get("is_default") is not None:
            rationale.append(f"Gateway group [{group['id']}] {group['name']}"
                             f"{' (the store default)' if group.get('is_default') else ''} lists "
                             f"{', '.join(group['currencies'])}, which covers {currency} and "
                             f"{', '.join(additional)}.")
    result = {
        "store_slug": discovery["store_slug"],
        "store_origin": discovery["store_origin"],
        "generated_at": utcnow(),
        "ctc": a.ctc,
        "offer_kind": offer_kind,
        "campaign": {
            "name": a.name or hero_title,
            "currency": currency, "language": language,
            "payment_gateway_group_id": group["id"],
            "additional_currencies": list(additional),
            "available_payment_methods": methods,
            "available_express_payment_methods": express,
            "available_shipping_countries": countries,
            "statement_descriptor": a.statement_descriptor or None,
        },
        "packages": packages,
        "shipping_methods": shipping,
        "offers": offers,
        "voucher_codes": voucher_codes,
        "landed_prices": landed,
        "rationale": rationale,
        "blockers": blockers,
        "waivers": [],
        "handoff": handoff,
    }
    if offers_available is not None:
        # Every pricing gate above ran on the design with its offers live, so the
        # discounts were proven sound before they are switched off. Omitted, no
        # offer carries the key and the API default (true) applies.
        on = offers_available == "true"
        for o in offers:
            o["available"] = on
        if not on:
            # Landed prices describe the cart as it is now: package prices, until
            # the offers are resumed. print_plan shows the resumed prices too.
            result["landed_prices"] = reland(result)
            rationale.append(
                "Every offer is created with available=false (--offers-available false): the campaign exists but "
                "no discount fires until the offers are resumed with edit set_offer_available, so the landed "
                "prices above are the package prices. The prices once resumed are listed separately.")
    # Every pricing gate above ran in the campaign currency. The same rows priced in
    # each fixed currency go through reland's gates too (rounding that lifts a
    # discounted price, variants of one row priced apart), with every offer live, so
    # a switched-off plan is proven sound for the moment it is resumed. A store
    # without the Offers API carries discounted rows with no offer behind them, which
    # nothing can reprice; their offers are a dashboard hand-off in every currency.
    if offers_supported is not False:
        currency_landed(_as_live(result))
        currency_landed(result)
    return result


# --------------------------------------------------------------------------- #
# plan validation + request rendering
# --------------------------------------------------------------------------- #

IMAGE_FIELDS = ("src", "file_name")
MAX_IMAGE_SRC = 2048
MAX_IMAGE_FILE_NAME = 100


def _image_errors(key, img) -> list:
    """Rules for a package's optional image override.

    The plan carries a URL, never base64: the manifest that records what a run did
    is mode 600 and holds the campaign api_key, and it has to stay readable by a
    human. A rejected image is terminal (there is no in-place repair once the plan
    hash is fixed), so anything cheap to catch locally is caught here rather than
    spent on a server round trip."""
    errs = []
    if not isinstance(img, dict):
        return [f"package {key}: image must be an object with an https src (got {img!r})"]
    if "attachment" in img:
        errs.append(f"package {key}: image.attachment is not supported; plans carry an https src only")
    extra = sorted(k for k in img if k not in IMAGE_FIELDS and k != "attachment")
    if extra:
        errs.append(f"package {key}: image has unsupported field(s) {extra}; only src and file_name are allowed")

    src = img.get("src")
    if not isinstance(src, str) or not src:
        errs.append(f"package {key}: image.src is required and must be a string")
    else:
        if len(src) > MAX_IMAGE_SRC:
            errs.append(f"package {key}: image.src exceeds {MAX_IMAGE_SRC} characters")
        if any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in src):
            errs.append(f"package {key}: image.src contains whitespace or control characters")
        else:
            try:
                # Both accessors parse the authority, and either can raise: `hostname` on a
                # malformed IPv6 literal, `port` on a non-numeric or out-of-range port. The
                # parse is the check — a bad port would otherwise reach the server and come
                # back as a terminal 400 with no in-place repair.
                u = urllib.parse.urlsplit(src)
                host = u.hostname
                u.port
            except ValueError as exc:
                # Carry the real reason. "must be a plain https URL" is baffling when the
                # scheme is fine and the port is the problem.
                errs.append(f"package {key}: image.src {src!r} is not a parseable URL ({exc})")
            else:
                if u.scheme != "https" or not host or u.username or u.password:
                    # `hostname`, not `netloc`: "https://:8080/a.png" has a truthy netloc and no host.
                    errs.append(f"package {key}: image.src {src!r} must be a plain https URL "
                                "(no http, data:, relative paths or credentials)")

    if "file_name" in img:
        fn = img["file_name"]
        if not isinstance(fn, str) or not fn.strip():
            errs.append(f"package {key}: image.file_name must be a non-empty string")
        elif len(fn) > MAX_IMAGE_FILE_NAME or fn in (".", "..") or any(c in fn for c in ("/", "\\", "\0")):
            errs.append(f"package {key}: image.file_name must be a bare file name "
                        f"(no path separators, <= {MAX_IMAGE_FILE_NAME} chars)")
    return errs


def validate_plan(plan: dict, for_create: bool = True) -> list:
    """Every problem with a plan as a list of messages. A hand-edited plan with the
    wrong shape somewhere is reported, never allowed to escape as a traceback, and
    an empty list is the only answer that lets a caller proceed.

    for_create adds the Campaigns API's uniqueness rules: one package per variant
    and purchase terms, and one campaign shipping method per store code. recommend, plan and apply
    check them; verify does not, so a run created before those rules can still be
    read back and priced."""
    try:
        errs = _validate_plan(plan)
        if for_create and not errs and plan.get("origin") != "adopted":
            # A currency some objects fix and others leave to forex is one the plan
            # cannot state the cart price in. An adopted plan records what is live,
            # gaps included, so it is not held to this.
            partial = [c for c, kind in currency_coverage(plan).items() if kind == "partial"]
            errs += [f"additional currency {c} has a fixed price on some packages and shipping methods and "
                     "not on others; give every one a price in it (prices.<code>), or none" for c in partial]
        return errs + (_terms_errors(plan) + _uniqueness_errors(plan) if for_create else [])
    except (TypeError, AttributeError, KeyError, ValueError, InvalidOperation) as e:
        return [f"plan is malformed ({type(e).__name__}: {e}); regenerate it with recommend "
                "or correct the field by hand"]


SUBSCRIPTION_INTERVALS = ("day", "week", "month", "year")


def plan_terms(p: dict):
    """How a plan package is sold: None for one-time, (interval, interval_count) for a
    subscription. `price_recurring` is what makes it one, as in `package_body`."""
    if not p.get("price_recurring"):
        return None
    return p.get("interval", "month"), p.get("interval_count", 1)


def live_terms(x: dict):
    """`plan_terms` for a package the store returned, raw or normalised: a one-time
    package reads back with `interval` "" (null once normalised). A missing count is 1,
    as in the plan `adopt` writes."""
    if not x.get("interval"):
        return None
    count = x.get("interval_count")
    return x["interval"], 1 if count is None else count


def terms_label(terms) -> str:
    if terms is None:
        return "one-time"
    interval, count = terms
    return f"every {interval}" if count == 1 else f"every {count} {interval}s"


def _terms_errors(plan: dict) -> list:
    """A subscription's schedule in the shape the API takes. The uniqueness check
    compares these values, so 1 and "1" must not pass as two schedules."""
    if not isinstance(plan, dict):
        return []
    errs = []
    for p in plan.get("packages", []):
        terms = plan_terms(p)
        if terms is None:
            continue
        interval, count = terms
        if interval not in SUBSCRIPTION_INTERVALS:
            errs.append(f"package {p.get('key')}: interval {interval!r} must be one of "
                        f"{', '.join(SUBSCRIPTION_INTERVALS)}")
        if type(count) is not int or count < 1:
            errs.append(f"package {p.get('key')}: interval_count {count!r} must be a whole number of at least 1")
    return errs


def _uniqueness_errors(plan: dict) -> list:
    """The platform's duplicate rule: the same variant on the same purchase terms.
    Its key also holds the package quantity, but the Admin API always creates with
    quantity 1 and never returns it, so quantity cannot tell two packages apart here."""
    if not isinstance(plan, dict):
        return []
    errs, by_terms, by_code = [], {}, {}
    for p in plan.get("packages", []):
        terms = plan_terms(p)
        for vid in p.get("product_variant_ids") or []:
            slot = (vid, repr(terms))  # a malformed schedule may not be hashable
            if slot in by_terms:
                errs.append(f"packages {by_terms[slot]} and {p.get('key')} both use variant {vid} "
                            f"with the same purchase terms ({terms_label(terms)}); the Campaigns API allows one "
                            "package per variant and purchase terms (one-time, or each interval and "
                            "interval_count). Reuse the one package and set the price difference with an offer "
                            "or voucher. A package is a subscription only when it sets price_recurring")
            else:
                by_terms[slot] = p.get("key")
    for sm in plan.get("shipping_methods", []):
        code = sm.get("shipping_method")
        if code in by_code:
            errs.append(f"shipping methods {by_code[code]} and {ship_key(sm)} both use store code {code!r}; the "
                        "Campaigns API allows one campaign shipping method per store code")
        elif code:
            by_code[code] = ship_key(sm)
    return errs


def _validate_plan(plan: dict) -> list:
    if not isinstance(plan, dict):
        return ["plan must be a JSON object"]
    errs = []
    try:
        check_origin_binding(plan, "plan")
    except CampaignAdminError as e:
        errs.append(str(e))
    if "origin" in plan and plan["origin"] not in PLAN_ORIGINS:
        errs.append(f"plan origin {plan['origin']!r} invalid; one of {', '.join(PLAN_ORIGINS)} "
                    "(a plan with no origin was created by a run of this skill)")
    c = plan.get("campaign", {})
    for f in ("name", "currency", "language", "payment_gateway_group_id"):
        if c.get(f) in (None, ""):
            errs.append(f"campaign.{f} is required")
    if len(str(c.get("name", ""))) > 200:
        errs.append("campaign.name exceeds 200 characters")
    sd = c.get("statement_descriptor")
    if sd and (not isinstance(sd, str) or len(sd) > 255):
        errs.append("campaign.statement_descriptor must be a string of at most 255 characters")
    if type(c.get("payment_gateway_group_id")) is not int:
        errs.append("campaign.payment_gateway_group_id must be an integer")
    addl = c.get("additional_currencies")
    if addl is not None and not isinstance(addl, list):
        errs.append("campaign.additional_currencies must be a list of currency codes")
        addl = []
    addl = list(addl or [])
    for code in addl:
        if not isinstance(code, str) or not CURRENCY_RE.match(code):
            errs.append(f"campaign.additional_currencies: {code!r} is not an upper-case ISO 4217 code")
    if len({str(x) for x in addl}) != len(addl):
        errs.append("campaign.additional_currencies names a currency twice")
    if c.get("currency") in addl:
        errs.append(f"campaign.additional_currencies includes the campaign currency {c.get('currency')}")

    def prices_errors(tag, obj):
        raw = obj.get("prices")
        if raw is None:
            return []
        if not isinstance(raw, dict):
            return [f"{tag}: prices must be an object of currency code to price"]
        out = []
        for code, v in raw.items():
            if code not in addl:
                out.append(f"{tag}: prices.{code} is not one of campaign.additional_currencies {addl}"
                           + (" (the campaign currency's price is `price`)" if code == c.get("currency") else ""))
            elif not DECIMAL_RE.match(str(v)):
                out.append(f"{tag}: prices.{code} {v!r} is not a decimal (max 8 digits, 2 places)")
        return out

    keys = set()
    for p in plan.get("packages", []):
        k = p.get("key")
        if not k or k in keys:
            errs.append(f"package key missing or duplicate: {k!r}")
        keys.add(k)
        vids = p.get("product_variant_ids") or []
        if not isinstance(vids, list) or len(vids) != 1 or type(vids[0]) is not int:
            errs.append(f"package {k}: product_variant_ids must be exactly one integer (got {vids!r}); "
                        "the API creates one package per variant id and only the first is journalled")
        pname = p.get("name")
        if not isinstance(pname, str) or not pname or len(pname) > 200:
            errs.append(f"package {k}: name must be a non-empty string of at most 200 characters")
        elif re.match(r"^\d+\s*x\s", pname, re.I):
            errs.append(f"package {k}: quantity-style name {p['name']!r} is deprecated; tiers are offers")
        if type(p.get("product_id")) is not int:
            errs.append(f"package {k}: product_id must be an integer")
        if not DECIMAL_RE.match(str(p.get("price", ""))):
            errs.append(f"package {k}: price {p.get('price')!r} is not a decimal (max 8 digits, 2 places)")
        if p.get("image") is not None:
            errs.extend(_image_errors(k, p["image"]))
        errs.extend(prices_errors(f"package {k}", p))
    if not plan.get("packages"):
        errs.append("at least one package is required")

    if not plan.get("shipping_methods"):
        errs.append("at least one shipping method is required")
    # The plan-level key (default: the code) is the identity; the store returns no
    # key. Keys are deduped here on every path, so a plan from before the
    # one-method-per-code rule that repeats a code only validates because each
    # entry carries its own key and its own price.
    ship_keys, ship_code_prices = {}, set()
    for s in plan.get("shipping_methods", []):
        code = s.get("shipping_method")
        if not code:
            errs.append("shipping_method code is required")
        if "key" in s and (not isinstance(s["key"], str) or not s["key"]):
            errs.append(f"shipping {code}: key must be a non-empty string")
            continue
        k = ship_key(s)
        if k in ship_keys:
            first = ship_keys[k]
            if "key" not in s and "key" not in first:
                hint = f" (give each entry on code {code!r} its own key)"
            else:
                hint = (f" (entries on code {first.get('shipping_method')!r} at {first.get('price')} and "
                        f"code {code!r} at {s.get('price')}; shipping keys must be unique)")
            errs.append(f"duplicate shipping key {k!r}{hint}")
        else:
            ship_keys[k] = s
        errs.extend(prices_errors(f"shipping {k}", s))
        price = str(s.get("price", ""))
        if not DECIMAL_RE.match(price):
            errs.append(f"shipping {k}: price {s.get('price')!r} is not a decimal")
        elif code:
            if (code, D(price)) in ship_code_prices:
                errs.append(f"shipping {k}: duplicates code {code!r} at {price} (same code and price as another entry)")
            ship_code_prices.add((code, D(price)))

    names, codes, offer_keys = set(), set(), set()
    for o in plan.get("offers", []):
        k = o.get("key", "?")
        if not o.get("key") or k in offer_keys:
            errs.append(f"offer key missing or duplicate: {k!r}")
        offer_keys.add(k)
        n = o.get("name", "")
        if not isinstance(n, str) or not n or len(n) > 128:
            errs.append(f"offer {k}: name must be a non-empty string of at most 128 characters")
        elif n in names:
            errs.append(f"offer {k}: duplicate offer name {n!r}")
        else:
            names.add(n)
        ot = o.get("offer_type", "offer")
        if ot not in OFFER_TYPES:
            errs.append(f"offer {k}: offer_type {ot!r} invalid")
        # An offer the dashboard switched off is still part of the campaign and
        # still owned, so it is modelled rather than dropped; the pricing gates
        # skip it because it fires on no cart.
        if "available" in o and type(o["available"]) is not bool:
            errs.append(f"offer {k}: available must be true or false (got {o['available']!r})")
        if "offer_type" not in o and o.get("code"):
            # apply would send this as an automatic offer and drop the code, so a
            # voucher that forgot the field would silently fire on every cart
            errs.append(f"offer {k}: has a code but no offer_type; set offer_type to 'voucher' or remove the code")
        if ot == "voucher":
            code = o.get("code") or ""
            if not isinstance(code, str) or not CODE_RE.match(code):
                errs.append(f"offer {k}: voucher needs an uppercase alphanumeric code (<=64), got {code!r}")
            elif code in codes:
                errs.append(f"offer {k}: duplicate voucher code {code!r}")
            else:
                codes.add(code)
        cond = o.get("condition", {})
        if cond.get("type") not in CONDITION_TYPES:
            errs.append(f"offer {k}: condition.type {cond.get('type')!r} invalid")
        if cond.get("type") == "count" and not (type(cond.get("value")) is int and cond["value"] >= 1):
            errs.append(f"offer {k}: count condition needs an integer value >= 1")
        if cond.get("all_packages"):
            errs.append(f"offer {k}: all_packages is never allowed (offer doctrine: Naming and scoping)")
        pk = cond.get("package_keys") or []
        if not pk:
            errs.append(f"offer {k}: package_keys must name at least one package")
        for x in pk:
            if x not in keys:
                errs.append(f"offer {k}: package key {x!r} does not resolve")
        ben = o.get("benefit", {})
        if ben.get("type") not in BENEFIT_TYPES:
            errs.append(f"offer {k}: benefit.type {ben.get('type')!r} invalid")
        v = str(ben.get("value", ""))
        if not DECIMAL_RE.match(v) or not (Decimal(0) < D(v) <= Decimal(100)):
            errs.append(f"offer {k}: benefit.value {v!r} must be a percentage in (0, 100]")
        if ben.get("price_rounding") not in PRICE_ROUNDINGS:
            errs.append(f"offer {k}: price_rounding {ben.get('price_rounding')!r} invalid")

    # landed_prices is what verify asserts against the live cart engine, so it is
    # schema-checked like everything else rather than parsed back out of labels.
    for i, l in enumerate(plan.get("landed_prices", [])):
        tag = f"landed_prices[{i}]"
        if l.get("kind") not in ("tier", "single", "upsell"):
            errs.append(f"{tag}: kind must be tier|single|upsell")
        if type(l.get("qty")) is not int or l["qty"] < 1:
            errs.append(f"{tag}: qty must be an integer >= 1")
        for f in ("anchor", "unit_after", "order_total"):
            if not DECIMAL_RE.match(str(l.get(f, ""))):
                errs.append(f"{tag}: {f} {l.get(f)!r} is not a decimal")
        pk = l.get("package_keys") or []
        if not pk or any(x not in keys for x in pk):
            errs.append(f"{tag}: package_keys must name existing packages (got {pk!r})")
        ok_ = l.get("offer_key")
        if ok_ is not None and ok_ not in offer_keys:
            errs.append(f"{tag}: offer_key {ok_!r} does not resolve")
        sk = l.get("shipping_key")
        if sk is not None:
            if l.get("kind") == "upsell":
                errs.append(f"{tag}: upsell rows carry no shipping method; remove shipping_key")
            elif sk not in ship_keys:
                errs.append(f"{tag}: shipping_key {sk!r} does not resolve")
        if l.get("kind") == "upsell" and ok_ is not None:
            up = next((o for o in plan.get("offers", []) if o.get("key") == ok_), None)
            if up and up.get("offer_type") != "voucher":
                errs.append(f"{tag}: upsell offer {ok_!r} must be a voucher")
    return errs


def ship_key(s: dict):
    """Plan-level identity of a campaign shipping method: its `key`, else the store code."""
    return s.get("key") or s.get("shipping_method")


def campaign_body(plan: dict) -> dict:
    c = plan["campaign"]
    body = {"name": c["name"], "currency": c["currency"], "language": c["language"],
            "payment_gateway_group_id": c["payment_gateway_group_id"]}
    for f in ("additional_currencies", "available_payment_methods",
              "available_express_payment_methods", "available_shipping_countries"):
        if c.get(f):
            body[f] = c[f]
    if c.get("statement_descriptor"):
        body["statement_descriptor"] = c["statement_descriptor"]
    if c.get("paypal_account_id"):
        body["paypal_account_id"] = c["paypal_account_id"]
    return body


def _variant_tails(title) -> list:
    """What create may append for a variant title. A store can title a variant
    "{product} - {variant}", and create then appends only the part after the product."""
    if not isinstance(title, str) or not title.strip():
        return []
    parts = title.strip().split(" - ")
    return [" - ".join(parts[i:]) for i in range(len(parts))]


def _names_variant(name: str, title) -> bool:
    """Whether `name` holds the variant as whole words, so "M" is not found in "Summer"."""
    return any(re.search(r"(?<!\w)" + re.escape(t) + r"(?!\w)", name, re.I) for t in _variant_tails(title))


def doubled_variant_warning(p: dict, variant_title=None):
    """A warning when a package to be created already ends its name with the variant.
    Package create appends " - {variant}" to the name it is sent, so "Serum - Citrus"
    is stored as "Serum - Citrus - Citrus". A warning and not a refusal, because the
    store appends nothing for a product without variants and the plan cannot tell."""
    title, name = p.get("variant_title") or variant_title, p.get("name")
    if not isinstance(name, str):
        return None
    for i, tail in enumerate(_variant_tails(title)):
        # A name that is the whole title is a product without variants; one that is
        # only the variant part of a longer title is doubled like any other.
        before = r"[\s\-\u2013\u2014:/|,(]" if i == 0 else r"(?:^|[\s\-\u2013\u2014:/|,(])"
        if re.search(before + re.escape(tail) + r"\)?\s*$", name, re.I):
            return (f"package {p.get('key')}: the name {name!r} already ends with the variant ({title!r}), and "
                    "the store appends the variant when it creates a package, so the variant would show twice. "
                    "Leave the variant out of `name`.")
    return None


def package_body(p: dict) -> dict:
    body = {"name": p["name"], "product_id": p["product_id"], "price": p["price"]}
    if p.get("product_variant_ids"):
        body["product_variant_ids"] = p["product_variant_ids"]
    if p.get("price_recurring"):
        body.update(price_recurring=p["price_recurring"], interval=p.get("interval", "month"),
                    interval_count=p.get("interval_count", 1))
    return body


def image_body(p: dict):
    """The image PUT body for a package, or None when the plan sets no override.

    Single source for both `render_requests` and `apply`, so the request list the
    operator approves cannot drift from what actually goes on the wire."""
    img = p.get("image")
    if not img:
        return None
    body = {"src": img["src"]}
    if img.get("file_name"):
        body["file_name"] = img["file_name"]
    return body


def offer_body(o: dict, package_ids: dict) -> dict:
    missing = [k for k in o["condition"]["package_keys"] if k not in package_ids]
    if missing:
        raise CampaignAdminError(
            f"offer {o.get('key', o.get('name'))!r} references package key(s) {missing} "
            "that are not created; cannot build the offer (resume the packages first or fix the plan)")
    cond = {"type": o["condition"]["type"], "all_packages": False,
            "package_ids": [package_ids[k] for k in o["condition"]["package_keys"]]}
    if o["condition"]["type"] == "count":
        cond["value"] = o["condition"]["value"]
    body = {"name": o["name"], "offer_type": o.get("offer_type", "offer"), "condition": cond,
            "benefit": {"type": o["benefit"]["type"], "value": o["benefit"]["value"]}}
    if o["benefit"].get("price_rounding"):
        body["benefit"]["price_rounding"] = o["benefit"]["price_rounding"]
    if "available" in o:
        # Omitted means the API's own default (true); sent only when the plan says
        # so, so a create path that never mentions availability is unchanged.
        body["available"] = o["available"]
    if body["offer_type"] == "voucher":
        body["code"] = o["code"]
    return body


# Campaign fields an update may change, by how they are cleared. `currency` is
# absent on purpose: it is immutable once the campaign exists.
CAMPAIGN_SCALARS = ("name", "language", "payment_gateway_group_id")
CAMPAIGN_CODE_LISTS = ("available_payment_methods", "available_express_payment_methods",
                       "available_shipping_countries")
CAMPAIGN_NULLABLE = ("statement_descriptor", "paypal_account_id")
# Plan-space field names the diff walks per section. Plan-only fields (role,
# variant_title, image) are merged but never produce an op.
PACKAGE_DIFF_FIELDS = ("name", "price", "price_recurring", "interval", "interval_count")
OFFER_DIFF_FIELDS = ("name", "offer_type", "code", "available", "condition_type",
                     "condition_value", "package_keys", "benefit_type", "benefit_value",
                     "price_rounding")


def plan_campaign_n(c: dict) -> dict:
    """A plan's campaign in the same shape `normalize_snapshot` produces, so desired
    and live are compared field by field without either side being re-read."""
    return {
        "name": c.get("name"), "currency": c.get("currency"), "language": c.get("language"),
        "payment_gateway_group_id": c.get("payment_gateway_group_id"),
        "paypal_account_id": c.get("paypal_account_id") or None,
        "statement_descriptor": c.get("statement_descriptor") or None,
        "additional_currencies": sorted(c.get("additional_currencies") or []),
        "available_payment_methods": sorted(c.get("available_payment_methods") or []),
        "available_express_payment_methods": sorted(c.get("available_express_payment_methods") or []),
        "available_shipping_countries": sorted(c.get("available_shipping_countries") or []),
    }


def plan_package_n(p: dict) -> dict:
    """A plan package in normalised shape. The recurring trio is absent-or-set as one
    thing: a package the plan does not price recurringly has all three at None, which
    is what the store reads back for it."""
    rec = p.get("price_recurring")
    return {
        "name": p.get("name"), "price": money(D(p["price"])) if p.get("price") is not None else None,
        "price_recurring": money(D(rec)) if rec else None,
        "interval": (p.get("interval", "month") or None) if rec else None,
        "interval_count": (p.get("interval_count", 1)) if rec else None,
    }


def plan_offer_n(o: dict) -> dict:
    """A plan offer in normalised shape, with the scope as package KEYS. Live offer
    ids are translated into keys through the manifest before anything is compared, so
    the whole diff happens in plan space."""
    cond, ben = o.get("condition") or {}, o.get("benefit") or {}
    return {
        "name": o.get("name"), "offer_type": o.get("offer_type", "offer"),
        "code": o.get("code") or None, "available": o.get("available", True),
        "condition_type": cond.get("type"),
        "condition_value": cond.get("value") if cond.get("type") == "count" else None,
        "package_keys": sorted(cond.get("package_keys") or []),
        "benefit_type": ben.get("type"),
        "benefit_value": money(D(ben["value"])) if ben.get("value") is not None else None,
        "price_rounding": ben.get("price_rounding") or None,
    }


def campaign_patch_body(live_n: dict, desired_n: dict) -> dict:
    """Every campaign field whose desired value differs from live, with the explicit
    clearing value the API wants: `[]` for the code lists, `null` for
    `additional_currencies`, `statement_descriptor` and `paypal_account_id`. Never
    `currency`, which cannot change."""
    body = {}
    for f in CAMPAIGN_SCALARS + CAMPAIGN_NULLABLE:
        if desired_n.get(f) != live_n.get(f):
            body[f] = desired_n.get(f)
    for f in CAMPAIGN_CODE_LISTS:
        want = list(desired_n.get(f) or [])
        if want != list(live_n.get(f) or []):
            body[f] = want
    want = list(desired_n.get("additional_currencies") or [])
    if want != list(live_n.get("additional_currencies") or []):
        body["additional_currencies"] = want or None
    return body


def _with_currency_rows(body: dict, changed: dict) -> dict:
    """Add the additional-currency rows an op changes (`prices.CODE` keys of
    `changed`, valued (live, new)) to a PATCH body, with `recalculate_prices` false
    so nothing else is converted. Each row names its currency and price only, so a
    recurring price in that currency is left as the store holds it (the plan has
    none per currency). A body with no such row is returned as it was."""
    rows = [{"currency": f[len("prices."):], "price": new}
            for f, (_old, new) in sorted((changed or {}).items()) if f.startswith("prices.")]
    if not rows:
        return body
    out = dict(body)
    out["prices"] = list(out.get("prices") or []) + rows
    out["recalculate_prices"] = False
    return out


def package_patch_body(live_n: dict, desired: dict, currency: str) -> dict:
    """A package PATCH: the changed name, one `prices` row for the campaign currency
    when either price moved, and the recurring pair, always both, when either half
    changed (the API refuses one without the other). `prices` is a
    list because prices are per currency and the endpoint merges them (the published
    spec: currencies not included are left unchanged); `price` on its own is
    create-only. `recalculate_prices` is never sent: it would convert every other
    currency from this one by forex and overwrite prices someone set by hand, so
    `diff` warns about the untouched currencies instead."""
    want = plan_package_n(desired)
    body = {}
    if want["name"] != live_n.get("name"):
        body["name"] = want["name"]
    if want["price"] != live_n.get("price") or want["price_recurring"] != live_n.get("price_recurring"):
        body["prices"] = [{"currency": currency, "price": want["price"],
                           "price_recurring": want["price_recurring"]}]
    pair = ("interval", "interval_count")
    if any(want[f] != live_n.get(f) for f in pair):
        body.update({f: want[f] for f in pair})
    return body


def shipping_patch_body(live_n: dict, desired: dict, currency: str) -> dict:
    """A campaign shipping method PATCH: one `prices` row for the campaign currency.
    Its store code is its identity and sending another method's code is a 400, so the
    diff refuses a code change instead of trying to send one. `prices` merges per
    currency the way a package's does, and `recalculate_prices` is not sent here
    either."""
    want = money(D(desired["price"]))
    if want == live_n.get("price"):
        return {}
    return {"prices": [{"currency": currency, "price": want}]}


def render_requests(plan: dict) -> list:
    """Ordered (method, path, body) the apply step will send. Ids shown as placeholders."""
    reqs = [("POST", "/api/admin/campaigns/", campaign_body(plan))]
    for p in plan["packages"]:
        reqs.append(("POST", "/api/admin/campaigns/{campaign_id}/packages/", package_body(p)))
        fixed = prices_patch_body(p)
        if fixed is not None:
            reqs.append(("PATCH", f"/api/admin/campaigns/{{campaign_id}}/packages/<{p['key']}>/", fixed))
        img = image_body(p)
        if img is not None:
            reqs.append(("PUT", f"/api/admin/campaigns/{{campaign_id}}/packages/<{p['key']}>/image/", img))
    for s in plan["shipping_methods"]:
        reqs.append(("POST", "/api/admin/campaigns/{campaign_id}/shipping-methods/",
                     {"shipping_method": s["shipping_method"], "price": s["price"]}))
        fixed = prices_patch_body(s)
        if fixed is not None:
            reqs.append(("PATCH", f"/api/admin/campaigns/{{campaign_id}}/shipping-methods/<{ship_key(s)}>/",
                         fixed))
    placeholder = {p["key"]: f"<{p['key']}>" for p in plan["packages"]}
    for o in plan.get("offers", []):
        reqs.append(("POST", "/api/admin/campaigns/{campaign_id}/offers/", offer_body(o, placeholder)))
    return reqs


def _print_landed_row(plan: dict, l: dict) -> None:
    """One landed row as the plan gate prints it; `plan` supplies the offers
    and shipping methods the shipping column is worked out from."""
    extra = ""
    if l.get("paid_qty") is not None and l.get("free_qty") is not None and l.get("full_retail") is not None:
        extra = (f"  paid {l['paid_qty']} free {l['free_qty']}  retail {l['full_retail']} "
                 f"payable {l.get('payable')}  save {l.get('savings')}")
    if l.get("note"):
        extra += f"  ({l['note']})"
    print(f"  {l['tier']:<28} qty {l['qty']}  anchor {l['anchor']}  -{l['pct']}%  unit {l['unit_after']}  "
          f"total {l['order_total']}  {_landed_shipping(plan, l)}{extra}")


# What print_plan tolerates from a plan it has not validated (the apply gate
# prints before apply validates) while it reprices for the resumed table.
_PREVIEW_ERRORS = (CampaignAdminError, KeyError, TypeError, ValueError, AttributeError, InvalidOperation)


def _print_currencies(plan: dict, resumed_too: bool) -> None:
    """The plan gate's per-currency block: each additional currency's prices and,
    for a currency the plan fixes in full, its landed rows priced the same way as
    the campaign currency's (and once resumed, when offers start switched off)."""
    coverage = currency_coverage(plan)
    for code, kind in coverage.items():
        if kind == "forex":
            print(f"Prices in {code}: forex. The store converts each price from {plan['campaign']['currency']} "
                  "when the package or shipping method is created; verify reads them back and prices carts "
                  "from them.")
            continue
        rows = [f"{p['key']} {fixed_prices(p).get(code, 'forex')}" for p in plan.get("packages") or []]
        rows += [f"shipping {ship_key(s)} {fixed_prices(s).get(code, 'forex')}"
                 for s in plan.get("shipping_methods") or []]
        print(f"Prices in {code} ({kind}): " + ", ".join(rows))
        if kind == "partial":
            print(f"  {code} is fixed on some objects only, so its landed prices cannot be stated; apply refuses "
                  "this plan")
            continue
        if not plan.get("landed_prices"):
            continue  # an adopted plan: nothing says what the discounts came off
        pk = {p["key"]: fixed_prices(p)[code] for p in plan["packages"]}
        sm = {ship_key(s): fixed_prices(s)[code] for s in plan["shipping_methods"]}
        for title, source in ((f"Landed prices in {code} (confirm these):", plan),
                              (f"Landed prices in {code} once the offers are resumed:",
                               _as_live(plan) if resumed_too else None)):
            if source is None:
                continue
            try:
                priced = plan_in_currency(source, code, pk, sm)
            except _PREVIEW_ERRORS as e:
                print(f"{title}\n  cannot be computed: {e}")
                continue
            print(title)
            for l in priced["landed_prices"]:
                _print_landed_row(priced, l)


def _terms_note(p: dict) -> str:
    """The subscription half of a printed package line; nothing for a one-time one."""
    terms = plan_terms(p)
    return "" if terms is None else f"  recurring {p['price_recurring']} {terms_label(terms)}"


def print_plan(plan: dict, plan_path: Path | None) -> None:
    c = plan["campaign"]
    adopted = plan.get("origin") == "adopted"
    paused = set(_paused_offer_keys(plan))
    kind = plan.get("offer_kind") or "quantity"
    print(f"Campaign: {c['name']}  {c['currency']}/{c['language']}  gateway group {c['payment_gateway_group_id']}  store {plan['store_origin']}  offer {kind}")
    print(f"  payment methods: {c['available_payment_methods']}  express: {c['available_express_payment_methods']}  countries: {c['available_shipping_countries'] or 'all'}")
    if additional_currencies(plan):
        print(f"  additional currencies: {', '.join(additional_currencies(plan))}")
    print("Packages:")
    for p in plan["packages"]:
        img_spec = p.get("image")
        img = f"  image {img_spec['src']}" if isinstance(img_spec, dict) and img_spec.get("src") else ""
        print(f"  {p['key']:<14} {p['role']:<7} {p['name']}  variant {p['product_variant_ids']} ({p.get('variant_title')})  price {p['price']}{_terms_note(p)}{img}")
        doubled = None if adopted else doubled_variant_warning(p)
        if doubled:
            print(f"    WARNING: {doubled}")
    print("Shipping methods:")
    for s in plan["shipping_methods"]:
        print(f"  {s['shipping_method']}  {s['price']}" + (f"  key {s['key']}" if s.get("key") else ""))
    print("Offers:")
    for o in plan.get("offers", []):
        cond = o["condition"]
        crit = f"qty>={cond['value']}" if cond["type"] == "count" else "any"
        code = f" code={o['code']}" if o.get("offer_type") == "voucher" else ""
        off = ""
        if o.get("key") in paused:
            # An adopted campaign's offer was switched off in the dashboard, not created that way.
            off = "  SWITCHED OFF (available=false)" if adopted else "  SWITCHED OFF (created with available=false)"
        print(f"  {o['key']:<14} {o.get('offer_type','offer'):<7} {o['name']}  {crit} on {cond['package_keys']}  {o['benefit']['type']} {o['benefit']['value']}%{code}{off}")
    vouchers = [o for o in plan.get("offers", []) if o.get("offer_type") == "voucher"]
    if vouchers:
        print("Voucher codes (override with --short-name <product_id>:<NAME> or --exit-code):")
        raw = plan.get("voucher_codes")
        prov = {v.get("offer_key"): v for v in (raw if isinstance(raw, list) else []) if isinstance(v, dict)}
        for o in vouchers:
            v = prov.get(o["key"])
            if v is None:
                print(f"  {o['key']:<14} {o.get('code')}  source unknown")
                continue
            source = v.get("source") if v.get("generated_code") == o.get("code") else "edited in plan"
            name = v.get("short_name") or "-"
            print(f"  {o['key']:<14} {o.get('code')}  {v.get('title')} ({v.get('product_id')})  "
                  f"short name {name}  source {source}")
    print("Landed prices (confirm these):")
    for l in plan["landed_prices"]:
        _print_landed_row(plan, l)
    if paused and not adopted:
        # The rows above are what the cart charges now, with these offers off.
        # The same plan with every offer resumed shows what the discounts give.
        try:
            stale = _paused_rows_problem(plan)
        except _PREVIEW_ERRORS as e:
            stale = f"the landed prices cannot be recomputed from the plan's offers: {e}"
        if stale:
            print(f"WARNING: {stale}")
        print("Landed prices once the offers are resumed:")
        live = _as_live(plan)
        try:
            for l in reland(live):
                _print_landed_row(live, l)
        except _PREVIEW_ERRORS as e:
            print(f"  cannot be recomputed: {e}")
        print(f"{len(paused)} of {len(plan.get('offers') or [])} offers are created switched off; resume with: "
              "edit set_offer_available")
    _print_currencies(plan, paused and not adopted)
    for r in plan.get("rationale", []):
        print(f"  why: {r}")
    if plan.get("blockers"):
        print("BLOCKERS (apply will refuse):")
        for b in plan["blockers"]:
            print(f"  - {b}")
    if plan.get("waivers"):
        print("Waivers recorded:")
        for w in plan["waivers"]:
            print(f"  - {w}")
    # An adopted plan describes a campaign that already exists: apply would refuse it,
    # so the request list is shown as a description and no apply command is offered.
    print("What this campaign holds, as the requests that would create it:" if adopted
          else "Requests apply will send, in order:")
    for i, (m, path, body) in enumerate(render_requests(plan), 1):
        print(f"  {i:>2}. {m} {path}  {json.dumps(body)}")
    if plan_path:
        sha = sha256_file(plan_path)
        print(f"Plan SHA-256: {sha}")
        if adopted:
            print(f"This campaign was adopted, so nothing here is sent. Change it with {PROG} diff and update.")
        else:
            print(f"Approve with: {PROG} apply --plan {plan_path} --yes --plan-sha256 {sha}")


# --------------------------------------------------------------------------- #
# apply (two-phase journal + reconcile)
# --------------------------------------------------------------------------- #

class Manifest:
    def __init__(self, path: Path, data: dict):
        self.path = Path(path)
        self.data = data

    @classmethod
    def new(cls, path: Path, plan: dict, plan_sha: str) -> "Manifest":
        return cls(path, {
            "store_slug": plan["store_slug"], "store_origin": plan["store_origin"],
            "origin": "created",
            "plan_sha256": plan_sha, "run_id": str(uuid.uuid4()), "started_at": utcnow(),
            "campaign": {"status": "pending", "key": "campaign", "name": plan["campaign"]["name"]},
            "packages": [], "shipping_methods": [], "offers": [],
        })

    @classmethod
    def load(cls, path: Path) -> "Manifest":
        return cls(path, load_json(path))

    def save(self):
        atomic_write_json(self.path, self.data, mode=0o600)

    def entry(self, section: str, key: str) -> dict | None:
        if section == "campaign":
            return self.data["campaign"]
        return next((e for e in self.data[section] if e.get("key") == key), None)

    def mark(self, section: str, key: str, **fields):
        e = self.entry(section, key)
        if e is None:
            e = {"key": key}
            self.data[section].append(e)
        e.update(fields)
        self.save()
        return e


def manifest_origin(man: Manifest) -> str:
    """How this run's campaign came to be ours. Manifests written before the field
    existed (0.7.5 and earlier) are all from a run that created the campaign, so a
    missing value reads as `created`."""
    return man.data.get("origin") or "created"


def _created(client: Client, method: str, path: str, body: dict, what: str) -> dict:
    """POST and return the created object. Package create answers with a one-element
    list (one package per variant id sent); everything else answers with an object."""
    status, resp = client.request(method, path, body)
    if isinstance(resp, list) and len(resp) == 1 and isinstance(resp[0], dict):
        resp = resp[0]
    if status not in (200, 201) or not isinstance(resp, dict):
        raise CampaignAdminError(f"{what}: {method} {path} returned {status}: {_short(resp)}"
                                 + auth_hint(status, method, path))
    return resp


def _created_variant_suffix(live: dict, plan_p=None) -> str:
    """Create removes one leading parent title from the variant before appending it."""
    variant = live.get("product_variant_name") or (plan_p or {}).get("variant_title")
    parent = live.get("product_name")
    if not isinstance(variant, str) or variant == parent:
        return ""
    return variant.removeprefix(f"{parent} - ") if parent else variant


def _live_package_name_ok(live: dict, p: dict) -> bool:
    """A name is stored literally on rename. Create can append the variant."""
    name = p["name"]
    suffix = _created_variant_suffix(live, p)
    return live.get("name") == name or bool(suffix and live.get("name") == f"{name} - {suffix}")


def find_pending_candidates(client: Client, man: Manifest, plan: dict, section: str, key: str,
                            items=None) -> list:
    """The live objects that could be the one `key` names, by identity only. Read-only:
    it never marks the manifest and never claims anything, so a caller can read a
    candidate back in full before deciding it is ours. `items` is the section's live
    list when the caller already holds it (`reconcile` reads one list per section with
    something pending); without it the collection is read here."""
    if items is None:
        cid = (man.data.get("campaign") or {}).get("id")
        items = client.paginate(f"/api/admin/campaigns/{cid}/{SECTION_ROUTES[section]}/")
    if section == "packages":
        p = next((x for x in plan.get("packages") or [] if x.get("key") == key), None)
        if p is None:
            raise CampaignAdminError(f"manifest package entry {key} is not in the plan")
        vid = p["product_variant_ids"][0] if p.get("product_variant_ids") else None
        # One variant can hold several packages, so the terms are part of the identity:
        # without them a lost one-time create could claim the variant's subscription.
        same_terms = [x for x in items if x.get("product_variant_id") == vid
                      and live_terms(x) == plan_terms(p)]
        matches = [x for x in same_terms if _live_package_name_ok(x, p)]
        if same_terms and not matches:
            # An empty result would let resume send the POST again.
            raise CampaignAdminError(
                f"pending package {key}: variant {vid} already has a package on these terms "
                "with a different name. Check the campaign before resuming.")
        return matches
    if section == "shipping_methods":
        s = next((x for x in plan.get("shipping_methods") or [] if ship_key(x) == key), None)
        if s is None:
            raise CampaignAdminError(f"manifest shipping entry {key} is not in the plan")
        # The store returns no plan key, so a lost response is claimed by code and
        # price. Entries already journalled under another key are never candidates
        # (recomputed per call, so one claimed a moment ago is excluded too).
        claimed = {x.get("id") for x in man.data.get("shipping_methods") or []
                   if x.get("status") == "created" and x.get("id") is not None}
        return [x for x in items if x.get("shipping_method") == s["shipping_method"]
                and x.get("id") not in claimed]
    o = next((x for x in plan.get("offers") or [] if x.get("key") == key), None)
    if o is None:
        raise CampaignAdminError(f"manifest offer entry {key} is not in the plan")
    return [x for x in items if x.get("name") == o["name"]]


def reconcile(client: Client, man: Manifest, plan: dict) -> None:
    """Claim anything left `pending` by a lost response, by identity only."""
    camp = man.data["campaign"]
    if camp.get("status") == "pending":
        day = man.data["started_at"][:10]
        q = urllib.parse.urlencode({"name": camp["name"], "created_date_from": day, "page_size": 100})
        started = man.data["started_at"]
        now = utcnow()
        # No writable per-campaign marker exists on this API and the name is the only
        # identifier, so bound ownership to the run window [started_at, now] on top of the
        # exact-name and exactly-one-candidate checks. The residual (another operator
        # creating the identical name on the same store inside this window) is documented
        # in references/admin-api-contract.md (Reconcile residual).
        cands = [c for c in client.paginate(f"/api/admin/campaigns/?{q}")
                 if c.get("name") == camp["name"]
                 and _at_or_after(c.get("created_at"), started)
                 and _at_or_after(now, c.get("created_at"))]
        if len(cands) == 1:
            full = client.get_ok(f"/api/admin/campaigns/{cands[0]['id']}/")
            man.mark("campaign", "campaign", status="created", id=full["id"], api_key=full.get("api_key"),
                     created_at=full.get("created_at"), reconciled=True)
        elif not cands:
            man.mark("campaign", "campaign", status="absent")
        else:
            ids = [c["id"] for c in cands]
            raise CampaignAdminError(f"pending campaign {camp['name']!r} matches {len(cands)} candidates {ids}; resolve by hand")
    if man.data["campaign"].get("status") != "created":
        return
    cid = man.data["campaign"]["id"]

    def _pending(section):
        return any(e.get("status") == "pending" for e in man.data[section])
    # Only read back the sections that actually have something to reconcile; a
    # resume with nothing pending costs zero paginated GETs here.
    pkgs = client.paginate(f"/api/admin/campaigns/{cid}/packages/") if _pending("packages") else []
    ships = client.paginate(f"/api/admin/campaigns/{cid}/shipping-methods/") if _pending("shipping_methods") else []
    offers = client.paginate(f"/api/admin/campaigns/{cid}/offers/") if (plan.get("offers") and _pending("offers")) else []
    for e in man.data["packages"]:
        if e.get("status") == "pending":
            hit = find_pending_candidates(client, man, plan, "packages", e["key"], items=pkgs)
            if len(hit) == 1:
                man.mark("packages", e["key"], status="created", id=hit[0]["id"],
                         name=hit[0].get("name"), product_variant_id=hit[0].get("product_variant_id"),
                         reconciled=True)
            elif not hit:
                man.mark("packages", e["key"], status="absent")
            else:
                raise CampaignAdminError(f"pending package {e['key']} matches {len(hit)} remote packages; resolve by hand")
    plan_sm = {ship_key(s): s for s in plan["shipping_methods"]}
    currency = plan["campaign"]["currency"]
    for e in man.data["shipping_methods"]:
        if e.get("status") != "pending":
            continue
        s = plan_sm.get(e["key"])
        if s is None:
            raise CampaignAdminError(f"manifest shipping entry {e['key']} is not in the plan")
        cands = find_pending_candidates(client, man, plan, "shipping_methods", e["key"], items=ships)
        if not cands:
            # the only path that lets apply POST this entry again
            man.mark("shipping_methods", e["key"], status="absent")
            continue
        # Anything short of one exact price match among readable prices stops: a
        # re-POST from here could leave a duplicate method on the campaign.
        read = [(x.get("id"), _finite(_num(_price_in(x, currency)))) for x in cands]
        priced = [i for i, p in read if p is not None and p == D(s["price"])]
        if len(priced) == 1 and all(p is not None for _, p in read):
            man.mark("shipping_methods", e["key"], status="created", id=priced[0],
                     shipping_method=s["shipping_method"], reconciled=True, intent=None)
        else:
            seen = ", ".join(f"{i} at {'unreadable' if p is None else money(p)}" for i, p in read)
            raise CampaignAdminError(
                f"pending shipping method {e['key']} ({s['shipping_method']} at {s['price']}) matches "
                f"{len(priced)} remote entries at that price; unclaimed entries on that code: {seen}; resolve by hand")
    for e in man.data["offers"]:
        if e.get("status") == "pending":
            hit = find_pending_candidates(client, man, plan, "offers", e["key"], items=offers)
            if len(hit) == 1:
                man.mark("offers", e["key"], status="created", id=hit[0]["id"],
                         name=hit[0].get("name"), reconciled=True)
            elif not hit:
                man.mark("offers", e["key"], status="absent")
            else:
                raise CampaignAdminError(f"pending offer {e['key']} matches {len(hit)} remote offers")


def create_offer(client: Client, man: Manifest, cid, o: dict, package_ids: dict, **journal) -> bool:
    """Journal and POST one planned offer (pending -> created). False when the
    store has no offers endpoint (404/405): the entry is journalled `unsupported`
    and nothing was created. Shared by apply and edit so both journal alike.

    `available` goes on the POST when the plan offer carries it (offer_body);
    the caller settles a switched-off offer afterwards with
    _settle_availability, which proves it off and pauses it only if the store
    ignored the field."""
    body = offer_body(o, package_ids)
    man.mark("offers", o["key"], status="pending", intent=body, **journal)
    path = f"/api/admin/campaigns/{cid}/offers/"
    status, resp = client.request("POST", path, body)
    if status in (404, 405):
        man.mark("offers", o["key"], status="unsupported", intent=None)
        return False
    if status not in (200, 201) or not isinstance(resp, dict):
        raise CampaignAdminError(f"create offer {o['key']}: POST returned {status}: {_short(resp)}"
                                 + auth_hint(status, "POST", path))
    man.mark("offers", o["key"], status="created", id=resp["id"], name=resp.get("name"), intent=None)
    print(f"created offer {resp['id']} {o['name']!r}")
    return True


TORN_DOWN_STATUSES = ("deleting", "deleted")


def torn_down_entries(man: Manifest) -> list:
    """Manifest entries teardown has started or finished deleting, as labels."""
    torn = []
    if man.data["campaign"].get("status") in TORN_DOWN_STATUSES:
        torn.append(f"campaign {man.data['campaign'].get('status')}")
    for section in ("packages", "shipping_methods", "offers"):
        for e in man.data.get(section, []):
            if e.get("status") in TORN_DOWN_STATUSES:
                torn.append(f"{section} {e.get('key')} {e['status']}")
    return torn


def _put_image(client: Client, man: Manifest, cid, p: dict, e: dict, st: dict,
               done_op=None) -> None:
    """One package's image override, journalled. `st` is the state the caller keeps
    across packages: `unsupported` (this store has no image endpoint), `set_ok` (one
    PUT has already landed, so a 404 is about this package alone) and `failures`
    (lines for the caller's report). Shared by `apply` and `update`, so an approved
    image op behaves exactly as it does on the create path.

    `done_op` is the change-set op number this PUT belongs to, on the update path
    only. Every terminal state is written together with that op's completion in one
    manifest save, so no interruption can leave the package finished and its op still
    in flight."""
    img = image_body(p)
    if img is None:
        return

    def settle(**fields):
        """A terminal image state and, on an update, the op that reached it: one save."""
        _set_entry(man, "packages", p["key"], **fields)
        if done_op is not None:
            _set_op(man, done_op, "done")
        man.save()

    st_img = e.get("image_status")
    if st_img in ("set", "unsupported", "failed"):
        # Terminal. `unsupported` means the endpoint is absent; `failed` means the
        # server rejected this src, and the src cannot change without changing the
        # plan hash, so a retry would reproduce the same rejection forever.
        st["unsupported"] = st["unsupported"] or st_img == "unsupported"
        if st_img == "failed":
            st["failures"].append(f"{p['key']}: {e.get('image_error')}")
        return
    if st["unsupported"]:
        settle(image_status="unsupported", image_intent=None)
        return

    man.mark("packages", p["key"], image_status="pending", image_intent=img)
    status, resp = client.request("PUT", f"/api/admin/campaigns/{cid}/packages/{e['id']}/image/", img)
    if status in (404, 405):
        # 405 is unambiguous: the route exists and will not take a PUT. A 404 is not
        # — it is equally "this package id is gone". Only conclude the store lacks the
        # endpoint while nothing has proved otherwise; once one PUT has landed, the
        # route demonstrably exists and a 404 is about that package alone.
        if status == 405 or not st["set_ok"]:
            settle(image_status="unsupported", image_intent=None)
            st["unsupported"] = True
        else:
            # `unsupported` would be a lie here — it is documented as "this store has
            # no image endpoint", and one has already answered. This is a per-package
            # failure: terminal like any other, reported, and never store-wide.
            detail = "404 after another package's image landed; the package id is likely gone"
            settle(image_status="failed", image_intent=None, image_error=detail)
            st["failures"].append(f"{p['key']}: {detail}; not retried")
    elif status is None or status == 429 or status >= 500:
        # Not a verdict on the request: the write may well have landed. Every 5xx
        # counts, not just the five the GET retry loop lists, because the promise in
        # SKILL.md is that a server-side failure is resumable. A PUT is a replace and
        # a resume runs against the identical plan, so leaving this `pending` makes it
        # retryable without any risk of a duplicate.
        man.mark("packages", p["key"], image_error=_short(resp))
        st["failures"].append(f"{p['key']}: no answer from the image endpoint "
                              f"(left pending, --resume will retry): {_short(resp)}")
    elif status != 200 or not isinstance(resp, dict) or not resp.get("image"):
        settle(image_status="failed", image_intent=None, image_error=_short(resp))
        st["failures"].append(f"{p['key']}: PUT returned {status}: {_short(resp)}"
                              + auth_hint(status, "PUT", f"/api/admin/campaigns/{cid}/packages/{e['id']}/image/"))
    else:
        settle(image_status="set", image_intent=None, image=resp.get("image"),
               image_src=img["src"], image_error=None)
        st["set_ok"] = True
        print(f"set image on package {e['id']} {p['key']!r}")


def _set_fixed_prices(client: Client, man: Manifest, cid, section: str, key: str, obj: dict) -> None:
    """PATCH one created package or shipping method with its fixed prices in the
    additional currencies, journalled. The create filled those currencies by forex
    from the campaign-currency price; this replaces them. The PATCH is an upsert of
    the currencies it names, so a resume after a lost response sends it again
    safely. The answer is read back: a 200 whose prices are not the ones sent stops
    the run, because the cart would charge them."""
    body = prices_patch_body(obj)
    e = man.entry(section, key)
    if body is None or (e or {}).get("prices_status") == "set":
        return
    path = f"/api/admin/campaigns/{cid}/{SECTION_ROUTES[section]}/{e['id']}/"
    man.mark(section, key, prices_status="pending", prices_intent=body)
    status, resp = client.request("PATCH", path, body)
    if status != 200 or not isinstance(resp, dict):
        raise CampaignAdminError(
            f"set {section} {key} prices in {', '.join(r['currency'] for r in body['prices'])}: PATCH {path} "
            f"returned {status}: {_short(resp)}. The object exists with forex prices in those currencies; "
            "apply --resume sends the PATCH again" + auth_hint(status, "PATCH", path))
    def held(code):
        v = _price_in(resp, code)
        return f"{code} {v}" if v is not None else f"no {code} price row"
    wrong = [f"{held(r['currency'])} (sent {r['price']})" for r in body["prices"]
             if _finite(_num(_price_in(resp, r["currency"]))) != D(r["price"])]
    if wrong:
        raise CampaignAdminError(f"set {section} {key} prices: the store answered 200 but holds {', '.join(wrong)}; "
                                 "apply --resume sends the PATCH again")
    man.mark(section, key, prices_status="set", prices_intent=None)
    print(f"set {section} {key} prices in {', '.join(r['currency'] for r in body['prices'])}")


def apply(client: Client, plan: dict, plan_sha: str, manifest_path: Path, resume_path: Path | None) -> Manifest:
    errs = validate_plan(plan)
    if errs:
        raise CampaignAdminError("plan is invalid:\n  - " + "\n  - ".join(errs))
    if plan.get("blockers"):
        raise CampaignAdminError("plan has blockers; clear them and re-run recommend:\n  - " + "\n  - ".join(plan["blockers"]))
    # An offer the plan marks `available: false` is created switched off. Its
    # landed rows must already price it that way, or the approved prices would
    # describe discounts the store will not give. An adopted plan carries no rows
    # (and is refused below for what it is).
    stale = None if plan.get("origin") == "adopted" else _paused_rows_problem(plan)
    if stale:
        raise CampaignAdminError(stale)
    # The landed prices in every fixed currency have to be computable, or the plan
    # the operator approved could not have shown them. Rows discounted by an offer
    # the store's missing Offers API left to the dashboard cannot be repriced
    # anywhere, so such a plan is left to verify, as it is in the campaign currency.
    if plan.get("origin") != "adopted" and not any(
            l.get("offer_key") is None and (_num(l.get("pct")) or Decimal(0)) != 0
            for l in plan.get("landed_prices") or []):
        currency_landed(plan)

    if resume_path:
        man = Manifest.load(resume_path)
        if man.data.get("kind") == "clone":
            raise CampaignAdminError("use clone --resume for a clone manifest")
        if manifest_path.exists() and not _same_file(manifest_path, resume_path):
            other = load_json(manifest_path)
            if other.get("run_id") != man.data.get("run_id"):
                raise CampaignAdminError(
                    f"{manifest_path} already holds a different run ({other.get('run_id')}); refusing to "
                    "overwrite it. Resume into the run directory of the manifest being resumed (the "
                    "default), or pass --out <that directory>.")
        # Writes go to the gitignored out-dir manifest, never back to an arbitrary
        # --resume path that might be tracked (the manifest holds the campaign api_key).
        man.path = manifest_path
        check_origin_binding(man.data, "manifest")
        if manifest_origin(man) == "adopted":
            # Resume finishes a build this skill started. An adopted campaign was
            # built elsewhere: there is nothing half-created to claim, and every
            # POST here would duplicate something that already exists.
            raise CampaignAdminError(
                f"{man.path} was adopted from an existing campaign, not created by a run; apply --resume "
                "only finishes a run it started. Change an adopted campaign with diff and update.")
        if man.data["store_slug"] != plan["store_slug"]:
            raise CampaignAdminError("manifest store_slug does not match the plan")
        if man.data.get("pending_edit"):
            raise CampaignAdminError(PENDING_EDIT_MSG + " before resuming.")
        if man.data["plan_sha256"] != plan_sha:
            raise CampaignAdminError("manifest plan_sha256 does not match this plan file; resume needs the same plan")
        torn = torn_down_entries(man)
        if torn:
            # Resume only finishes a build. Re-creating something teardown deleted, or
            # something whose DELETE never confirmed, would duplicate it or undo the
            # teardown, so a run teardown has touched is refused before any request.
            raise CampaignAdminError(
                f"this run was torn down, fully or in part ({', '.join(torn)}); resume cannot rebuild it. "
                "Re-run teardown to finish a partial one, then start a fresh run in a new directory "
                "(recommend --out <dir>).")
        if man.data["campaign"].get("status") == "created":
            live = client.get_ok(f"/api/admin/campaigns/{man.data['campaign']['id']}/")
            if live.get("name") != man.data["campaign"].get("name"):
                raise CampaignAdminError("manifest campaign name does not match the live campaign; refusing to resume")
            if not same_instant(live.get("created_at"), man.data["campaign"].get("created_at")):
                raise CampaignAdminError("manifest campaign created_at does not match the live campaign; refusing to resume")
        reconcile(client, man, plan)
    else:
        if manifest_path.exists():
            raise CampaignAdminError(f"{manifest_path} already exists; pass --resume {manifest_path} or move it aside")
        q = urllib.parse.urlencode({"name": plan["campaign"]["name"], "page_size": 100})
        if any(c.get("name") == plan["campaign"]["name"] for c in client.paginate(f"/api/admin/campaigns/?{q}")):
            raise CampaignAdminError(f"a campaign named {plan['campaign']['name']!r} already exists on the store; "
                                     "rename it in the plan or resume from that run's manifest")
        man = Manifest.new(manifest_path, plan, plan_sha)
        man.save()

    # campaign
    camp = man.data["campaign"]
    if camp.get("status") != "created":
        body = campaign_body(plan)
        man.mark("campaign", "campaign", status="pending", intent=body, started_at=utcnow())
        resp = _created(client, "POST", "/api/admin/campaigns/", body, "create campaign")
        man.mark("campaign", "campaign", status="created", id=resp["id"], api_key=resp.get("api_key"),
                 created_at=resp.get("created_at"), intent=None)
        print(f"created campaign {resp['id']} {plan['campaign']['name']!r} (api_key stored in the run manifest)")
    cid = man.data["campaign"]["id"]

    # packages, each followed immediately by its optional image override
    img_state = {"unsupported": False, "failures": [],
                 "set_ok": any(e.get("image_status") == "set" for e in man.data["packages"])}
    for p in plan["packages"]:
        e = man.entry("packages", p["key"])
        if not (e and e.get("status") == "created"):
            body = package_body(p)
            man.mark("packages", p["key"], status="pending", intent=body)
            resp = _created(client, "POST", f"/api/admin/campaigns/{cid}/packages/", body, f"create package {p['key']}")
            e = man.mark("packages", p["key"], status="created", id=resp["id"], name=resp.get("name"),
                         product_variant_id=resp.get("product_variant_id"),
                         image_at_create=resp.get("image"), intent=None)
            print(f"created package {resp['id']} {p['name']!r}")

        # Outside the created-guard above on purpose: a resumed run whose package
        # already exists must still be able to land its prices and its image.
        _set_fixed_prices(client, man, cid, "packages", p["key"], p)
        _put_image(client, man, cid, p, e, img_state)
    images_unsupported, image_failures = img_state["unsupported"], img_state["failures"]

    # shipping
    for s in plan["shipping_methods"]:
        key = ship_key(s)
        e = man.entry("shipping_methods", key)
        if e and e.get("status") == "created":
            _set_fixed_prices(client, man, cid, "shipping_methods", key, s)
            continue
        body = {"shipping_method": s["shipping_method"], "price": s["price"]}
        man.mark("shipping_methods", key, status="pending", intent=body)
        resp = _created(client, "POST", f"/api/admin/campaigns/{cid}/shipping-methods/", body, f"create shipping {key}")
        # The store code goes in the entry: it is the shipping method's immutable
        # identity, and a manifest that carries it does not have to reach back into
        # the plan to know what it owns.
        man.mark("shipping_methods", key, status="created", id=resp["id"],
                 shipping_method=resp.get("shipping_method") or s["shipping_method"], intent=None)
        print(f"created shipping method {resp['id']} {key!r} ({s['shipping_method']} at {s['price']})")
        _set_fixed_prices(client, man, cid, "shipping_methods", key, s)

    # offers
    package_ids = {e["key"]: e["id"] for e in man.data["packages"] if e.get("status") == "created"}
    offers_unsupported = False
    for o in plan.get("offers", []):
        # A switched-off offer is POSTed with available=false, then read back once
        # (a pause_pending entry is one whose read-back has not yet proven it off).
        # Live offers are not read back here; verify reads every offer.
        want_paused = o.get("available") is False
        e = man.entry("offers", o["key"])
        if e and e.get("status") in ("created", "unsupported"):
            # `unsupported` is terminal: a resume must not re-POST it into the same
            # 404/405, which would loop forever. It stays a dashboard hand-off.
            offers_unsupported = offers_unsupported or (e.get("status") == "unsupported")
            if e.get("status") == "created" and e.get("pause_pending"):
                _settle_availability(client, man, cid, {"key": o["key"], "offer": o}, package_ids, want_paused,
                                     requested_off=want_paused, retry_hint=APPLY_PAUSE_RETRY)
            continue
        if offers_unsupported:
            man.mark("offers", o["key"], status="unsupported", intent=None)
            continue
        if not create_offer(client, man, cid, o, package_ids, **({"pause_pending": True} if want_paused else {})):
            offers_unsupported = True
            continue
        if want_paused:
            _settle_availability(client, man, cid, {"key": o["key"], "offer": o}, package_ids, True,
                                 requested_off=True, retry_hint=APPLY_PAUSE_RETRY)
    man.data["completed_at"] = utcnow()
    man.save()

    # Everything that degraded is reported together: one problem must never hide
    # another, and the run itself completed, so this is a report, not a rollback.
    problems = []
    if offers_unsupported:
        problems.append(
            "offers endpoint answered 404/405: this store does not accept offers over the API yet. "
            "Campaign, packages and shipping are created and journalled (offers marked unsupported); "
            "create the offers in the dashboard (the campaign's Offers tab), or teardown. A --resume will "
            "not retry the unsupported offers.")
    if images_unsupported:
        problems.append(
            "package image endpoint answered 404/405: this store's build predates package images. "
            "Every resource is created; packages keep whatever image the catalogue supplied at create "
            "time. Set the overrides in the dashboard. A --resume will not retry them.")
    if image_failures:
        problems.append(
            "package image override(s) did not land:\n    - " + "\n    - ".join(image_failures) +
            "\n  The packages exist and are usable. Anything left pending is retried by --resume; a "
            "rejected src is terminal, because changing it changes the plan hash, which --resume "
            "refuses and a fresh run refuses as a duplicate campaign. Set that image in the dashboard, "
            "or teardown and recreate from a corrected plan.")
    if problems:
        raise CampaignAdminError("\n  ".join(problems))
    return man


# --------------------------------------------------------------------------- #
# teardown
# --------------------------------------------------------------------------- #

# Identity of a journalled object against its live read-back. teardown and edit
# share these, so "is this the thing this run created" has one answer.

def campaign_identity_ok(live, camp: dict) -> bool:
    return (isinstance(live, dict) and live.get("name") == camp.get("name")
            and same_instant(live.get("created_at"), camp.get("created_at")))


def offer_identity_ok(e: dict, x: dict, plan_of: dict) -> bool:
    return x.get("name") == plan_of.get(e["key"], {}).get("name")


def package_identity_ok(e: dict, x: dict, plan_pk: dict) -> bool:
    return (x.get("product_variant_id") == e.get("product_variant_id")
            and x.get("name") == (e.get("name") or plan_pk.get(e["key"], {}).get("name")))


def shipping_identity_ok(e: dict, x: dict, plan_sm: dict, currency: str) -> bool:
    # The GET is by the journalled id; the code must match, and so must the
    # price whenever the store reports one in the campaign currency.
    s = plan_sm.get(e["key"], {})
    if not s or x.get("shipping_method") != s.get("shipping_method"):
        return False
    live_price = _price_in(x, currency)
    # A price that is present but unreadable (NaN, Infinity, garbage) is not a
    # match: teardown fails closed on it, as resume does.
    return live_price is None or _finite(_num(live_price)) == _num(s.get("price"))


PENDING_EDIT_MSG = ("an in-place edit of this run is unfinished: re-run the same edit to finish it, "
                    "or edit --undo <its receipt> to roll it back,")


def pending_edit_hashes(man: Manifest) -> set:
    """Plan hashes an unfinished edit can leave on disk: the plan it started
    from, the plan it is writing, and the plan a rollback of it writes."""
    pe = man.data.get("pending_edit") or {}
    hashes = {pe.get("old_plan_sha256"), pe.get("new_plan_sha256"), (pe.get("rollback") or {}).get("plan_sha256")}
    return {h for h in hashes if h}


def load_edit_receipt(man: Manifest, pe: dict) -> dict:
    """The receipt of the manifest's unfinished edit, from the manifest's own
    directory. It holds the before-images and the identity of anything the edit
    created, so nothing that depends on them proceeds without it."""
    path = man.path.parent / Path(str(pe.get("receipt") or "missing")).name
    try:
        receipt = load_json(path)
    except CampaignAdminError as exc:
        raise CampaignAdminError(f"an edit is unfinished but its receipt cannot be read ({exc}); "
                                 "restore that file before doing anything else with this run")
    if receipt.get("run_id") != man.data.get("run_id") or receipt.get("edit") != pe.get("edit"):
        raise CampaignAdminError(f"{path} is not the receipt of this run's unfinished edit")
    return receipt


def find_added_offer(client: Client, cid, man: Manifest, receipt: dict, name: str):
    """The live offer an edit created under `name`, for a lost POST response. An
    offer that was live before the edit, or that the manifest already owns, is
    never a candidate, so a dashboard offer cannot be claimed by name."""
    before = set(receipt.get("preexisting_offer_ids") or [])
    owned = {e.get("id") for e in man.data["offers"] if e.get("id") is not None}
    hits = [x for x in client.paginate(f"/api/admin/campaigns/{cid}/offers/")
            if x.get("name") == name and x.get("id") not in before and x.get("id") not in owned]
    if len(hits) > 1:
        raise CampaignAdminError(f"{len(hits)} live offers named {name!r} appeared since the edit began "
                                 f"({[x.get('id') for x in hits]}); resolve by hand")
    return hits[0] if hits else None


def teardown(client: Client, man: Manifest, plan: dict, plan_sha: str, confirm) -> None:
    if man.data.get("kind") == "clone" or not plan_sha:
        raise CampaignAdminError("creation teardown requires a matching nonempty plan hash; use clone lifecycle without --plan")
    check_origin_binding(man.data, "manifest")
    if manifest_origin(man) == "adopted":
        raise CampaignAdminError(
            "teardown deletes what this run created; reduce an adopted campaign with update --allow-delete")
    # An unfinished edit may have left the plan on disk at one of three hashes, so
    # each of them still belongs to this manifest.
    pe = man.data.get("pending_edit")
    accepted = {man.data["plan_sha256"]} | pending_edit_hashes(man)
    if man.data["store_slug"] != plan["store_slug"] or plan_sha not in accepted:
        raise CampaignAdminError("manifest does not belong to this plan (slug or plan hash differs)")
    camp = man.data["campaign"]
    if camp.get("status") not in ("created", "deleting", "deleted"):
        print("nothing to tear down: the campaign was never created")
        return
    cid = camp.get("id")
    plan_pk = {p["key"]: p for p in plan["packages"]}
    plan_of = {o["key"]: o for o in plan.get("offers", [])}
    plan_sm = {ship_key(s): s for s in plan["shipping_methods"]}
    currency = plan["campaign"]["currency"]
    # An unfinished edit may have created an offer the plan on disk does not know
    # yet. Its identity comes from the edit's receipt, read before any request.
    receipt = load_edit_receipt(man, pe) if pe else None
    for a in (receipt or {}).get("adds", []):
        plan_of.setdefault(a["key"], a["offer"])

    # Phase 1: read everything back and verify identity BEFORE any DELETE.
    todo = []  # (section, key, path)
    status, live = client.request("GET", f"/api/admin/campaigns/{cid}/")
    if status == 404:
        man.mark("campaign", "campaign", status="deleted")
        print(f"campaign {cid} already gone; nothing left to delete")
        return
    if status != 200 or not campaign_identity_ok(live, camp):
        raise CampaignAdminError(f"campaign {cid} identity mismatch (name/created_at); refusing to delete anything"
                                 + (f" (GET returned {status})" + auth_hint(status, "GET", f"/api/admin/campaigns/{cid}/")
                                    if status in (401, 403) else ""))

    for a in (receipt or {}).get("adds", []):
        e = man.entry("offers", a["key"])
        if e and not e.get("id") and e.get("status") == "pending":
            hit = find_added_offer(client, cid, man, receipt, a["offer"]["name"])
            if hit:
                man.mark("offers", a["key"], status="created", id=hit["id"], name=hit.get("name"), reconciled=True)
            else:
                man.mark("offers", a["key"], status="absent")

    for section, path_part, ident in (
        ("offers", "offers", lambda e, x: offer_identity_ok(e, x, plan_of)),
        ("shipping_methods", "shipping-methods", lambda e, x: shipping_identity_ok(e, x, plan_sm, currency)),
        ("packages", "packages", lambda e, x: package_identity_ok(e, x, plan_pk)),
    ):
        for e in man.data[section]:
            if e.get("status") not in ("created", "deleting") or not e.get("id"):
                continue
            path = f"/api/admin/campaigns/{cid}/{path_part}/{e['id']}/"
            st, x = client.request("GET", path)
            if st == 404:
                man.mark(section, e["key"], status="deleted")
                continue
            if st != 200 or not ident(e, x):
                raise CampaignAdminError(f"{section} {e['key']} (id {e['id']}) identity mismatch; aborting before any delete"
                                         + (f" (GET returned {st})" + auth_hint(st, "GET", path) if st in (401, 403) else ""))
            todo.append((section, e["key"], path))
    todo.append(("campaign", "campaign", f"/api/admin/campaigns/{cid}/"))

    print(f"Teardown target: {man.data['store_origin']} campaign {cid} {camp.get('name')!r}")
    print(f"  {sum(1 for t in todo if t[0]=='offers')} offers, {sum(1 for t in todo if t[0]=='shipping_methods')} shipping methods, "
          f"{sum(1 for t in todo if t[0]=='packages')} packages, then the campaign")
    if not confirm():
        raise CampaignAdminError("teardown not confirmed (pass --yes)")

    # Phase 2: delete, journalling deleting -> deleted.
    for section, key, path in todo:
        man.mark(section, key, status="deleting")
        st, body = client.request("DELETE", path)
        if st in (200, 202, 204, 404):
            man.mark(section, key, status="deleted")
            print(f"deleted {section} {key}")
        else:
            raise CampaignAdminError(f"DELETE {path} returned {st}: {_short(body)}; rerun teardown to continue"
                                     + auth_hint(st, "DELETE", path))
    man.data["torn_down_at"] = utcnow()
    man.save()


# --------------------------------------------------------------------------- #
# verify
# --------------------------------------------------------------------------- #

def _num(x) -> Decimal | None:
    try:
        return D(x) if x is not None else None
    except CampaignAdminError:
        return None


def _finite(d: Decimal | None) -> Decimal | None:
    """d when it is a finite number, else None (NaN and Infinity parse as Decimals)."""
    return d if d is not None and d.is_finite() else None


def _price_in(obj: dict, currency: str):
    """The raw price for `currency` in an Admin API object's `prices` list, or None."""
    prices = obj.get("prices") if isinstance(obj, dict) else None
    return next((x.get("price") for x in (prices or []) if isinstance(x, dict) and x.get("currency") == currency), None)


def _offer_live(o: dict) -> bool:
    """Whether an offer fires at all. The field is optional and defaults to true, so
    only an explicit false switches an offer off: an offer an edit paused, or one the
    dashboard switched off on a campaign this run adopted."""
    return o.get("available") is not False


def _condition_met(cond: dict, qty: int) -> bool:
    if cond.get("type") == "any":
        return True
    return cond.get("type") == "count" and type(cond.get("value")) is int and cond["value"] <= qty


def _voucher_covers(o: dict, keys: list, qty: int) -> bool:
    """Whether a voucher is shaped to discount a cart of `qty` units drawn from
    `keys`, availability aside: its scope covers every one of them and its
    condition is met."""
    cond = o.get("condition") or {}
    return set(keys) <= set(cond.get("package_keys") or []) and _condition_met(cond, qty)


def _voucher_applies(o: dict, keys: list, qty: int) -> bool:
    """Whether a voucher discounts a cart of `qty` units drawn from `keys`: it
    is live, its scope covers every one of them, and its condition is met."""
    return _offer_live(o) and _voucher_covers(o, keys, qty)


def _as_live(plan: dict) -> dict:
    """A deep copy of the plan with every offer resumed (`available` dropped, so
    each takes the API default of true). The plan gate prices this copy to show
    what a switched-off campaign charges once its offers are resumed; reland and
    the shipping column both read it, so the two agree."""
    live = json.loads(json.dumps(plan))
    for o in live.get("offers") or []:
        if isinstance(o, dict):
            o.pop("available", None)
    return live


def _paused_offer_keys(plan: dict) -> list:
    """Keys of the plan's offers marked `available: false`, in plan order. Reads
    defensively because print_plan calls it on plans not yet validated."""
    return [o.get("key") for o in plan.get("offers") or []
            if isinstance(o, dict) and o.get("available") is False]


def _paused_rows_problem(plan: dict):
    """The refusal sentence when a plan switches offers off but its landed rows
    do not match what reland makes of them (an `available` edited by hand
    without relanding), else None. A plan with every offer live is never
    checked, so plans that do not mention availability are unaffected. reland's
    own refusal propagates."""
    paused = _paused_offer_keys(plan)
    if not paused or _rows_agree(reland(plan), plan.get("landed_prices", [])):
        return None
    return (f"the plan switches offer(s) {paused} off but its landed prices still describe them as live; "
            "run `reland --plan <file>` (or recommend --offers-available false) and approve the new hash")


def _free_shipping_offers(plan: dict) -> list:
    """Automatic 100% shipping offers as (key, threshold, scope_keys); `any` is a
    threshold of 1. Vouchers are skipped: no cart case enters a shipping code.
    Reads defensively because print_plan calls it on plans not yet validated."""
    out = []
    for o in plan.get("offers") or []:
        ben, cond = o.get("benefit") or {}, o.get("condition") or {}
        if (o.get("offer_type", "offer") != "offer" or ben.get("type") != "shipping_percentage"
                or _num(ben.get("value")) != Decimal(100) or not _offer_live(o)):
            continue
        if cond.get("type") == "any":
            n = 1
        elif cond.get("type") == "count" and type(cond.get("value")) is int and cond["value"] >= 1:
            n = cond["value"]
        else:
            continue
        out.append((o.get("key"), n, frozenset(cond.get("package_keys") or [])))
    return out


def _in_scope(line_keys: list, scope) -> int:
    return sum(q for k, q in line_keys if k in scope)


def _ships_free(plan: dict, line_keys: list) -> bool:
    """Whether a free-shipping offer's condition is met by these (package_key,
    quantity) pairs: `any` needs one in-scope unit, `count` needs `value`."""
    return any(_in_scope(line_keys, scope) >= n for _, n, scope in _free_shipping_offers(plan))


def _partial_shipping_offers(plan: dict) -> list:
    """Automatic shipping_percentage offers below 100%, as frozenset scopes.
    Vouchers are skipped: no cart case enters a shipping code. A missing
    offer_type means 'offer', as it does in validate_plan and offer_body, so the
    gate describes what apply sends; validate_plan rejects the ambiguous case of
    a code with no offer_type. Reads defensively because print_plan calls it on
    plans not yet validated."""
    out = []
    for o in plan.get("offers") or []:
        if o.get("offer_type", "offer") != "offer" or not _offer_live(o):
            continue
        ben, cond = o.get("benefit") or {}, o.get("condition") or {}
        if ben.get("type") != "shipping_percentage" or _num(ben.get("value")) == Decimal(100):
            continue
        out.append(frozenset(cond.get("package_keys") or []))
    return out


def _landed_shipping(plan: dict, l: dict) -> str:
    """The plan gate's shipping column for one landed row. It has to hold for
    every variant mix the row allows, not for one sampled cart, and it is
    computed from the offers rather than stored on the row, so a hand-edited
    offer shows here too. Mixed-scope cases the two cheap rules cannot settle
    are reported as depending on the mix."""
    if l.get("kind") == "upsell":
        return "no shipping (post-purchase)"
    keys, qty = list(l.get("package_keys") or []), l.get("qty") or 0
    if any(n <= qty and all(k in scope for k in keys) for _, n, scope in _free_shipping_offers(plan)):
        return "shipping free"
    # Partial shipping discounts are not modelled here or in verify; say so
    # rather than print the full price for a row one of them may touch.
    keys_set = set(keys)
    if any(scope & keys_set for scope in _partial_shipping_offers(plan)):
        return "shipping partly discounted (not modelled; prove by hand)"
    # Every single-variant cart paying means every mix pays: no offer both
    # covers one of these keys and has a threshold within qty.
    if not any(_ships_free(plan, [(k, qty)]) for k in keys):
        ships = plan.get("shipping_methods") or [{}]
        sk = l.get("shipping_key")
        if sk is None:
            chosen = ships[0]
        else:
            # print_plan runs on plans that may not have passed validation yet, so an
            # unresolved key must say so rather than show another method's price.
            chosen = next((s for s in ships if ship_key(s) == sk), None)
            if chosen is None:
                return f"shipping ? (key {sk!r} unresolved)"
        return f"shipping {chosen.get('price', '?')}"
    return "shipping depends on variant mix"


CartCase = namedtuple("CartCase", "name lines vouchers expected ship line_keys shipping_key")
CartCase.__new__.__defaults__ = (None,)


def _cart_cases_from_plan(plan: dict, ids: dict) -> list:
    """Build carts/calculate cases straight from the structured landed_prices rows.

    Each case is a CartCase (name, lines, vouchers, expected_subtotal, ship,
    line_keys, shipping_key).
    `ship` is "paid" or "free" for a checkout cart, decided by whether that cart
    meets a free-shipping offer's condition, and "none" for an upsell voucher:
    a post-purchase upsell adds lines to a placed order and carries no shipping
    method. `line_keys` is the (package_key, quantity) list the cart was built
    from. `shipping_key` is the row's own shipping method, or None to use the
    campaign's first (always None for an upsell). Each row names its
    package_keys and offer_key, so nothing is parsed back out of display labels. Rows whose packages were not created are
    skipped (the admin read-back has already recorded that failure)."""
    # An offer with `available: false` discounts nothing, so it builds no cart case
    # and never stacks into one (the exit voucher and the upsell lookups below).
    # The rows themselves are relanded upstream (recommend --offers-available
    # false, reland, edit) so a row a paused offer used to price carries the
    # package price, and its tier/single cases prove the paused offer does not fire.
    offers = {o["key"]: o for o in plan.get("offers", []) if _offer_live(o)}
    exit_offer = offers.get("exit-pop")
    free_scopes = [scope for _, _, scope in _free_shipping_offers(plan)]
    cases = []

    def add(name, line_keys, vouchers, total, ship=None, shipping_key=None):
        if ship is None:
            ship = "free" if _ships_free(plan, line_keys) else "paid"
        lines = [{"package_id": ids[k], "quantity": q} for k, q in line_keys]
        cases.append(CartCase(name, lines, vouchers, total, ship, line_keys, shipping_key))

    for l in plan.get("landed_prices", []):
        keys = [k for k in l["package_keys"] if ids.get(k)]
        if not keys:
            continue
        qty, total = l["qty"], D(l["order_total"])
        sk = l.get("shipping_key")
        if l["kind"] in ("tier", "single"):
            # A free-shipping offer scoped to a variant other than the row's first
            # would never meet a cart it can fire on, so each such scope gets a
            # single-variant cart of its own. Every key in a row prices alike.
            leads = [keys[0]]
            for scope in free_scopes:
                k = next((x for x in keys if x in scope), None)
                if k is not None and keys[0] not in scope and k not in leads:
                    leads.append(k)
            for i, k in enumerate(leads):
                add(f"{l['tier']} single variant" + (f" {k}" if i else ""), [(k, qty)], [], total, shipping_key=sk)
            if qty > 1 and len(keys) > 1:
                add(f"{l['tier']} mixed variants", [(keys[i % len(keys)], 1) for i in range(qty)], [], total,
                    shipping_key=sk)
            if exit_offer and _voucher_applies(exit_offer, l["package_keys"], qty):
                unit = landed_unit(D(l["unit_after"]), D(exit_offer["benefit"]["value"]),
                                   exit_offer["benefit"].get("price_rounding"))
                add(f"{l['tier']} + exit voucher", [(keys[0], qty)], [exit_offer["code"]], unit * qty, shipping_key=sk)
        elif l["kind"] == "upsell":
            up = offers.get(l.get("offer_key")) if l.get("offer_key") else None
            if up and up.get("offer_type") == "voucher":
                add(f"{l['tier']} voucher", [(keys[0], 1)], [up["code"]], D(l["unit_after"]), ship="none")
            elif l.get("offer_key") is None and _num(l.get("pct")) == 0:
                # A post-purchase package at its package price: upsell mode, no code.
                add(l["tier"], [(keys[0], 1)], [], D(l["unit_after"]), ship="none")

    # Hero and gift package_percentage offers run in the same cart when a gift is
    # present; prove they do not shadow each other (separate single-line cases alone
    # would miss that regression). One mixed case per gift covers multi-gift plans.
    roles = {p["key"]: p.get("role") for p in plan.get("packages", [])}
    hero_one = next((l for l in plan.get("landed_prices", [])
                     if l.get("kind") in ("tier", "single") and l.get("qty") == 1
                     and l.get("package_keys")
                     and all(roles.get(k) == "hero" for k in l["package_keys"])
                     and ids.get(l["package_keys"][0])), None)
    gift_rows = [l for l in plan.get("landed_prices", [])
                 if l.get("kind") == "single" and l.get("package_keys")
                 and all(roles.get(k) == "gift" for k in l["package_keys"])
                 and all(ids.get(k) for k in l["package_keys"])]
    if hero_one:
        hk = hero_one["package_keys"][0]
        for gift_one in gift_rows:
            gk = gift_one["package_keys"][0]
            add(f"{hero_one['tier']} + {gift_one['tier']}",
                [(hk, hero_one["qty"]), (gk, gift_one["qty"])], [],
                D(hero_one["order_total"]) + D(gift_one["order_total"]),
                shipping_key=hero_one.get("shipping_key"))
    return cases


def _free_shipping_coverage(cases: list, offers: list, key, n: int, scope, price_of) -> tuple:
    """(ok, detail) for one free-shipping offer. calculate pins its threshold only
    with a checkout cart at exactly n in-scope units that no other free-shipping
    offer would free on its own, and, for n > 1, one at exactly n - 1 that pays.
    Wider gaps would pass a live offer that starts earlier or later, and a cart
    another offer frees anyway says nothing about this one. A cart also only
    counts when the shipping price clears its rounding tolerance (0.01 a unit);
    below that, a free cart and a paid one price the same. price_of(case) is the
    shipping price that case is probed with, or None when it has no shipping
    method to carry (none on the campaign, or its row's method was never
    created); such a case is not probed with shipping and proves nothing. Cases
    may sit on different methods: each is compared against its own price."""
    def units(x):
        return f"{x} in-scope unit" + ("" if x == 1 else "s")

    def freed_by_other(lk):
        return next((k for k, m, s in offers if k != key and _in_scope(lk, s) >= m), None)

    priced = [(c[4], c[5], price_of(c)) for c in cases if c[4] != "none"]
    if priced and all(p is None for _, _, p in priced):
        return False, "no shipping method on the campaign, so calculate cannot tell free shipping from paid"
    checkout_candidates = [(ship, _in_scope(lk, scope), lk, p) for ship, lk, p in priced if p is not None]
    checkout = [c for c in checkout_candidates if c[3] > Decimal("0.01") * sum(q for _, q in c[2])]
    tiny = ", ".join(sorted({money(c[3]) for c in checkout_candidates if c not in checkout}))
    if checkout_candidates and not checkout:
        return False, (f"shipping price {tiny} is within calculate's rounding tolerance, "
                       "so a free cart and a paid one price the same")
    seen = ", ".join(str(u) for u in sorted({u for _, u, _, _ in checkout if u})) or "none"
    problems = []
    at = [lk for _, u, lk, _ in checkout if u == n]
    if not at:
        problems.append(f"no calculate case with exactly {units(n)}")
    elif all(freed_by_other(lk) for lk in at):
        problems.append(f"threshold masked by offer {freed_by_other(at[0])} at {units(n)}; "
                        "calculate cannot prove it")
    if n > 1:
        below = [(ship, lk) for ship, u, lk, _ in checkout if u == n - 1]
        if not below:
            problems.append(f"no calculate case with exactly {units(n - 1)}")
        elif all(ship == "free" for ship, _ in below):
            # a cart below this offer's threshold can only be free through another
            # offer (keys are unique in a validated plan), so this names one
            problems.append(f"threshold masked by offer {freed_by_other(below[0][1])} at "
                            f"{units(n - 1)}; calculate cannot prove it")
    if problems:
        dropped = len(checkout_candidates) - len(checkout)
        note = (f" ({dropped} cart(s) left out: shipping {tiny} is within their rounding tolerance)"
                if dropped else "")
        return False, "; ".join(problems) + f"; cases cover {seen} in-scope units{note}"
    return True, f"cases at {n - 1} and {units(n)}" if n > 1 else f"a case at {units(1)}"


OFFER_SET_CHECK = "campaign offers match the plan"


def verify(client: Client, cart: Client, man: Manifest, plan: dict, plan_sha: str) -> dict:
    if man.data.get("kind") == "clone" or not plan_sha:
        raise CampaignAdminError("creation verification requires a matching nonempty plan hash; use clone lifecycle without --plan")
    errs = validate_plan(plan, for_create=False)
    if errs:
        raise CampaignAdminError("plan is invalid, cannot verify:\n  - " + "\n  - ".join(errs))
    check_origin_binding(man.data, "manifest")
    if man.data.get("pending_edit"):
        raise CampaignAdminError(PENDING_EDIT_MSG + " then verify.")
    if man.data["plan_sha256"] != plan_sha:
        raise CampaignAdminError("manifest plan_sha256 does not match this plan file")
    camp = man.data["campaign"]
    if camp.get("status") != "created":
        raise CampaignAdminError("campaign is not in created state; nothing to verify")
    cid = camp["id"]
    checks, cases = [], []

    def row(name, result, detail=""):
        """A read-back row with its own verdict. Only FAIL fails the report:
        UNVERIFIED marks a field this store does not report, INFO something that
        was not provable and is not a defect."""
        checks.append({"check": name, "result": result, "detail": detail})

    def check(name, ok, detail=""):
        row(name, "PASS" if ok else "FAIL", detail)

    live = client.get_ok(f"/api/admin/campaigns/{cid}/")
    c = plan["campaign"]
    check("campaign.name", live.get("name") == c["name"], str(live.get("name")))
    check("campaign.currency", live.get("currency") == c["currency"], str(live.get("currency")))
    check("campaign.language", live.get("language") == c["language"], str(live.get("language")))
    check("campaign.gateway_group", live.get("payment_gateway_group_id") == c["payment_gateway_group_id"], str(live.get("payment_gateway_group_id")))
    live_methods = sorted(m["code"] for m in live.get("available_payment_methods", []))
    check("campaign.payment_methods", live_methods == sorted(c["available_payment_methods"]), str(live_methods))
    live_express = sorted(m["code"] for m in live.get("available_express_payment_methods", []))
    check("campaign.express_methods", live_express == sorted(c.get("available_express_payment_methods", [])), str(live_express))
    live_countries = sorted(x["code"] for x in live.get("available_shipping_countries", []))
    check("campaign.shipping_countries", live_countries == sorted(c.get("available_shipping_countries", [])), str(live_countries))
    # A campaign cleared of its extra currencies answers with null, not []
    live_addl = sorted(live.get("additional_currencies") or [])
    check("campaign.additional_currencies", live_addl == sorted(c.get("additional_currencies") or []), str(live_addl))
    check("campaign.statement_descriptor", (live.get("statement_descriptor") or "") == (c.get("statement_descriptor") or ""), str(live.get("statement_descriptor")))
    check("campaign.paypal_account_id", (live.get("paypal_account_id") or None) == (c.get("paypal_account_id") or None),
          str(live.get("paypal_account_id")))
    check("campaign.api_key_present", bool(live.get("api_key")))

    pkgs = {p["id"]: p for p in client.paginate(f"/api/admin/campaigns/{cid}/packages/")}
    ids = {}
    addl = additional_currencies(plan)
    # What each created object costs in each additional currency, read back: the
    # plan's fixed price once the store holds it, else the store's forex price.
    # Carts in that currency are priced from these.
    in_currency = {code: {"packages": {}, "shipping_methods": {}} for code in addl}

    def currency_rows(section, label, key, obj, live_obj):
        for code in addl:
            got = _finite(_num(_price_in(live_obj, code)))
            want = fixed_prices(obj).get(code)
            if got is not None:
                in_currency[code][section][key] = money(got)
            if want is not None:
                check(f"{label} {key} price {code}", got == D(want),
                      f"{money(got)} vs {want}" if got is not None else
                      f"no {code} price (plan {want}): the Cart API leaves it out of {code} carts and listings")
            else:
                check(f"{label} {key} price {code}", got is not None,
                      f"forex {money(got)}" if got is not None else
                      f"no {code} price: the Cart API leaves it out of {code} carts and listings")
    # The loop below walks the manifest, so a planned package that never reached the
    # journal would otherwise produce no row at all and fail nothing.
    journalled = {e.get("key") for e in man.data["packages"]}
    for p in plan["packages"]:
        if p["key"] not in journalled:
            check(f"package {p['key']} journalled", False, "no manifest entry for this planned package")
    for e in man.data["packages"]:
        if e.get("status") != "created":
            check(f"package {e['key']}", False, f"status {e.get('status')}")
            continue
        p = next((x for x in plan["packages"] if x["key"] == e["key"]), None)
        if p is None:
            # A key the plan no longer carries cannot be read back against anything;
            # the pair is out of step, which is the finding.
            check(f"package {e['key']}", False, "manifest entry not in plan")
            continue
        live_p = pkgs.get(e.get("id"))
        ids[e["key"]] = e.get("id")
        if not live_p:
            check(f"package {e['key']}", False, "missing remotely")
            continue
        live_prices = live_p.get("prices") or []
        price = next((x.get("price") for x in live_prices if x.get("currency") == c["currency"]), None)
        check(f"package {e['key']} price", _num(price) == D(p["price"]), f"{price} vs {p['price']}")
        currency_rows("packages", "package", e["key"], p, live_p)
        check(f"package {e['key']} name", _live_package_name_ok(live_p, p),
              f"{live_p.get('name')} vs {p['name']}")
        check(f"package {e['key']} variant", live_p.get("product_variant_id") == p["product_variant_ids"][0], str(live_p.get("product_variant_id")))
        terms = plan_terms(p)
        if terms is not None:
            # Only a subscription package has these, and only the plan can say so:
            # a one-off package reads back interval "" and interval_count null.
            recurring = next((x.get("price_recurring") for x in live_prices if x.get("currency") == c["currency"]), None)
            check(f"package {e['key']} price_recurring", _num(recurring) == D(p["price_recurring"]),
                  f"{recurring} vs {p['price_recurring']}")
            interval, count = terms
            live_interval, live_count = live_terms(live_p) or (None, None)
            check(f"package {e['key']} interval", live_interval == interval, f"{live_interval} vs {interval}")
            check(f"package {e['key']} interval_count", live_count == count, f"{live_count} vs {count}")
        else:
            # The other half of the same claim: a plan that prices a package once
            # asserts the package is NOT recurring. Without this row a monthly charge
            # left on a supposedly one-off package reads back as PASS, because the
            # rows above only run when the plan asked for a subscription. Fields a
            # store does not report are absent rather than false, and absent is not
            # recurring.
            recurring = next((x.get("price_recurring") for x in live_prices
                              if x.get("currency") == c["currency"]), None)
            check(f"package {e['key']} not_recurring",
                  not live_p.get("is_recurring") and _finite(_num(recurring)) is None,
                  f"is_recurring {live_p.get('is_recurring')}, price_recurring {recurring}")
        check(f"package {e['key']} purchasable", live_p.get("product_purchase_availability") == "available", str(live_p.get("product_purchase_availability")))
        # Presence covers every package, not just overridden ones: package create
        # inherits the catalogue image and swallows a failed fetch, so this row is the
        # only thing that surfaces a package that silently ended up with no picture.
        check(f"package {e['key']} image", bool(live_p.get("image")), str(live_p.get("image") or "none"))
        if p.get("image"):
            # Never compare against the src that was sent: the returned URL is a
            # server-built thumbnail. The receipt this run recorded is the only
            # evidence that our PUT is the image now live.
            check(f"package {e['key']} image override",
                  e.get("image_status") == "set" and live_p.get("image") == e.get("image"),
                  f"{e.get('image_status')} {live_p.get('image')}")

    plan_sm = {ship_key(s): s for s in plan["shipping_methods"]}
    journalled_ships = {e.get("key") for e in man.data["shipping_methods"]}
    for k in plan_sm:
        if k not in journalled_ships:
            check(f"shipping {k} journalled", False, "no manifest entry for this planned shipping method")
    ships = {s["id"]: s for s in client.paginate(f"/api/admin/campaigns/{cid}/shipping-methods/")}
    ship_by_key = {}  # shipping key -> (created id, planned price), in manifest order
    for e in man.data["shipping_methods"]:
        s = plan_sm.get(e.get("key"))
        if s is None:
            check(f"shipping {e.get('key')}", False, "manifest entry is not in the plan")
            continue
        if e.get("status") != "created" or not e.get("id"):
            check(f"shipping {e['key']}", False, f"status {e.get('status')}")
            continue
        live_s = ships.get(e.get("id"))
        if not live_s:
            check(f"shipping {e['key']}", False, "missing remotely")
            continue
        check(f"shipping {e['key']} code", live_s.get("shipping_method") == s["shipping_method"],
              f"{live_s.get('shipping_method')} vs {s['shipping_method']}")
        price = _price_in(live_s, c["currency"])
        live_price = _finite(_num(price))
        check(f"shipping {e['key']} price", live_price == D(s["price"]),
              f"{'unreadable' if live_price is None else price} vs {s['price']}")
        currency_rows("shipping_methods", "shipping", e["key"], s, live_s)
        if live_s.get("shipping_method") == s["shipping_method"]:
            ship_by_key.setdefault(e["key"], (e["id"], D(s["price"])))
    # A row without its own shipping_key carries the PLAN's first shipping method,
    # not the first journalled one. If that method was not created, those rows fail
    # rather than borrow another rung's price.
    plan_default_key = ship_key(plan["shipping_methods"][0]) if plan.get("shipping_methods") else None

    def case_ship_key(case):
        return None if case.ship == "none" else (case.shipping_key or plan_default_key)

    def case_ship_price(case):
        sk = case_ship_key(case)
        return ship_by_key[sk][1] if sk in ship_by_key else None

    # apply journals an offer only as it creates it, so a run that stopped partway
    # leaves later planned offers with no entry and no row below.
    journalled_offers = {e.get("key") for e in man.data["offers"]}
    for o in plan.get("offers", []):
        if o["key"] not in journalled_offers:
            check(f"offer {o['key']} journalled", False, "no manifest entry for this planned offer")

    if plan.get("offers"):
        # The offers LIST omits condition.packages; only the per-offer RETRIEVE
        # carries the scope, so read each offer back by id.
        for e in man.data["offers"]:
            o = next((x for x in plan["offers"] if x["key"] == e["key"]), None)
            if o is None:
                check(f"offer {e['key']}", False, "manifest entry not in plan")
                continue
            if e.get("status") != "created" or not e.get("id"):
                check(f"offer {e['key']}", False, f"status {e.get('status')}")
                continue
            st, live_o = client.request("GET", f"/api/admin/campaigns/{cid}/offers/{e['id']}/")
            if st != 200 or not isinstance(live_o, dict):
                check(f"offer {e['key']}", False, f"retrieve returned {st}"
                      + auth_hint(st, "GET", f"/api/admin/campaigns/{cid}/offers/{e['id']}/"))
                continue
            unresolved = [k for k in o["condition"]["package_keys"] if k not in ids]
            if unresolved:
                check(f"offer {e['key']} scope", False, f"package key(s) {unresolved} were never created")
                continue
            want = sorted(ids[k] for k in o["condition"]["package_keys"])
            cond = live_o.get("condition") or {}
            ben = live_o.get("benefit") or {}
            got = sorted(p.get("id") for p in cond.get("packages", []))
            check(f"offer {e['key']} scope", got == want and not cond.get("all_packages"), f"{got} vs {want}")
            check(f"offer {e['key']} benefit", _num(ben.get("value")) == D(o["benefit"]["value"]), str(ben.get("value")))
            check(f"offer {e['key']} type", live_o.get("offer_type") == o.get("offer_type", "offer"), str(live_o.get("offer_type")))
            check(f"offer {e['key']} name", live_o.get("name") == o["name"], str(live_o.get("name")))
            # Availability defaults to true on both sides: the plan omits the field
            # for every offer that fires, and so does a store that does not report it.
            check(f"offer {e['key']} available", bool(live_o.get("available", True)) == _offer_live(o),
                  f"{live_o.get('available')} vs {_offer_live(o)}")
            check(f"offer {e['key']} condition.type", cond.get("type") == o["condition"]["type"],
                  f"{cond.get('type')} vs {o['condition']['type']}")
            if o["condition"]["type"] == "count":
                # The threshold comes back as a decimal string ("2.00"), so it is
                # compared as a number. A store whose read-back omits it proves
                # nothing either way, which is not the same as a wrong threshold.
                live_value = _finite(_num(cond.get("value")))
                if live_value is None:
                    row(f"offer {e['key']} condition.value", "UNVERIFIED",
                        "this store's offer read-back carries no threshold; check it in the dashboard")
                else:
                    check(f"offer {e['key']} condition.value", live_value == D(o["condition"]["value"]),
                          f"{cond.get('value')} vs {o['condition']['value']}")
            check(f"offer {e['key']} benefit.type", ben.get("type") == o["benefit"]["type"],
                  f"{ben.get('type')} vs {o['benefit']['type']}")
            # "" and null are the same absence of rounding; only one of them is sent
            check(f"offer {e['key']} benefit.price_rounding",
                  (ben.get("price_rounding") or None) == (o["benefit"].get("price_rounding") or None),
                  f"{ben.get('price_rounding')} vs {o['benefit'].get('price_rounding')}")
            if o.get("offer_type") == "voucher":
                check(f"offer {e['key']} code", live_o.get("code") == o["code"], str(live_o.get("code")))

    # Pricing truth: carts/calculate with the campaign key.
    # Only a plan that declares a hero can be missing one. A campaign whose plan
    # names no hero role (one adopted from the dashboard, say) is not thereby broken.
    hero_declared = any(p.get("role") == "hero" for p in plan["packages"])
    hero_present = any(p.get("role") == "hero" and ids.get(p["key"]) for p in plan["packages"])
    if hero_declared and not hero_present:
        check("hero packages present", False, "no created hero package ids in the manifest")
    cart_cases = _cart_cases_from_plan(plan, ids)
    if not plan.get("landed_prices"):
        # Without landed rows there are no carts, so every free-shipping offer would
        # fail the coverage gate for the lack of cases it could never have had. The
        # offers above are still read back; the pricing is simply unproven, once.
        row("pricing coverage unproven: no landed rows", "INFO",
            "the plan carries no landed_prices, so calculate proves no offer threshold")
    elif hero_present:
        free_offers = _free_shipping_offers(plan)
        for key, n, scope in free_offers:
            ok, detail = _free_shipping_coverage(cart_cases, free_offers, key, n, scope, case_ship_price)
            check(f"offer {key} free-shipping coverage", ok, detail)

    def run_case(case, ships, code=None):
        """POST one cart to calculate and record it. `ships` is shipping key ->
        (created id, price in this cart's currency). `code` is an additional currency
        the cart is priced in, sent as `currency`; the Cart API answers a code the
        campaign does not offer in the campaign currency instead, so the answer's
        currency is checked too."""
        name, lines, vouchers, expected, ship = case.name, case.lines, case.vouchers, case.expected, case.ship
        if code:
            name = f"[{code}] {name}"
        body = {"lines": lines}
        if vouchers:
            body["vouchers"] = vouchers
        if code:
            body["currency"] = code
        path = "/api/v1/carts/calculate/"
        sk = case_ship_key(case)
        shipping_price = Decimal(0)
        units = sum(l["quantity"] for l in lines)
        tol = Decimal("0.01") * units  # documented per-unit rounding bound (offer doctrine: Rounding and stacking)
        if ship == "none":
            # The Cart API's upsell mode skips site-wide automatic offers, as a real
            # upsell page does; an upsell has no shipping method of its own.
            path += "?upsell=true"
        elif sk is not None and sk not in ships:
            # Probing without the row's method would price a different cart and
            # could pass; the row is unproven, so it fails without a call.
            cases.append({"case": name, "result": "FAIL", "status": None, "currency": code or c["currency"],
                          "expected_total": None, "got_total": None, "delta": None,
                          "tolerance": money(tol), "units": units,
                          "shipping": ship, "expected_shipping": None, "shipping_key": sk,
                          "path": path, "request": body, "response_keys": None,
                          "error": f"shipping method {sk!r} was not created; cannot price this row"})
            return
        elif sk is not None:
            body["shipping_method"], shipping_price = ships[sk]
        status, resp = cart.request("POST", path, body)
        got_total = _num((resp or {}).get("total")) if isinstance(resp, dict) else None
        got_currency = resp.get("currency") if isinstance(resp, dict) else None
        shipped = "shipping_method" in body
        ship_component = shipping_price if (ship == "paid" and shipped) else Decimal(0)
        want_total = expected + ship_component
        delta = None if got_total is None else (got_total - want_total)
        want_currency = code or c["currency"]
        # The campaign currency's carts predate this check: a response that names no
        # currency is read as that currency. An additional currency has to be named.
        currency_ok = got_currency == want_currency or (code is None and got_currency is None)
        ok = status == 200 and delta is not None and abs(delta) <= tol and currency_ok
        error = None
        if not ok:
            error = (f"priced in {got_currency or 'no named currency'}, not {want_currency}: the Cart API "
                     "answers a currency the campaign does not offer in the campaign currency"
                     if status == 200 and not currency_ok else _short(resp))
        cases.append({"case": name, "result": "PASS" if ok else "FAIL", "status": status,
                      "currency": want_currency,
                      "expected_total": money(want_total), "got_total": None if got_total is None else money(got_total),
                      "delta": None if delta is None else money(delta),
                      "tolerance": money(tol), "units": units,
                      "shipping": ship, "expected_shipping": money(ship_component) if shipped else None,
                      "shipping_key": sk if shipped else None,
                      "path": path, "request": body,
                      "response_keys": sorted(resp.keys()) if isinstance(resp, dict) else None,
                      "error": error})

    for case in cart_cases:
        run_case(case, ship_by_key)

    def expected_in(code, section):
        """What each created object should cost in `code`: the plan's fixed price,
        or for a currency the plan leaves to forex, the price the store read back."""
        objs = plan["packages"] if section == "packages" else plan["shipping_methods"]
        out = {}
        for o in objs:
            k = o["key"] if section == "packages" else ship_key(o)
            v = fixed_prices(o).get(code, in_currency[code][section].get(k))
            if v is not None:
                out[k] = v
        return out

    if addl:
        # The public campaign read drops every package and shipping method that has
        # no price in the requested currency, and answers a currency the campaign
        # does not offer in the campaign currency. Each currency is read once.
        want_pk = {c["currency"]: {p["key"]: D(p["price"]) for p in plan["packages"] if p["key"] in ids}}
        want_sm = {c["currency"]: {k: price for k, (_sid, price) in ship_by_key.items()}}
        for code in addl:
            want_pk[code] = {k: D(v) for k, v in expected_in(code, "packages").items() if k in ids}
            want_sm[code] = {k: D(v) for k, v in expected_in(code, "shipping_methods").items()
                             if k in ship_by_key}
        for code in [c["currency"]] + addl:
            path = f"/api/v1/campaigns/?currency={code}"
            st, resp = cart.request("GET", path)
            if st != 200 or not isinstance(resp, dict):
                check(f"campaign listing in {code}", False, f"GET {path} returned {st}: {_short(resp)}")
                continue
            listed_pk = {x.get("ref_id"): x for x in resp.get("packages") or [] if isinstance(x, dict)}
            listed_sm = {x.get("ref_id"): x for x in resp.get("shipping_methods") or [] if isinstance(x, dict)}
            problems = []
            if resp.get("currency") != code:
                problems.append(f"answered in {resp.get('currency')}, so {code} is not offered")
            for k, price in sorted(want_pk[code].items()):
                x = listed_pk.get(ids[k])
                if x is None:
                    problems.append(f"package {k} (id {ids[k]}) is not listed")
                elif _finite(_num(x.get("price"))) != price:
                    problems.append(f"package {k} lists at {x.get('price')}, not {money(price)}")
            for k, price in sorted(want_sm[code].items()):
                x = listed_sm.get(ship_by_key[k][0])
                if x is None:
                    problems.append(f"shipping {k} (id {ship_by_key[k][0]}) is not listed")
                elif _finite(_num(x.get("price"))) != price:
                    problems.append(f"shipping {k} lists at {x.get('price')}, not {money(price)}")
            check(f"campaign listing in {code}", not problems,
                  "; ".join(problems) if problems else
                  f"{len(want_pk[code])} package(s) and {len(want_sm[code])} shipping method(s) listed at their prices")

    for code in addl:
        # The landed rows priced in this currency the way the campaign currency's
        # are: from the plan's fixed prices, or, where the plan leaves a currency to
        # forex, from the prices the store read back. An object the store holds no
        # price for in it is left out of every cart in it, so those carts are not sent.
        exp_pk, exp_sm, gaps = expected_in(code, "packages"), expected_in(code, "shipping_methods"), []
        pk = {}
        for p in plan["packages"]:
            if p["key"] in ids and p["key"] not in in_currency[code]["packages"]:
                gaps.append(f"package {p['key']}")
            pk[p["key"]] = exp_pk.get(p["key"], p["price"])
        sm = {}
        for s in plan["shipping_methods"]:
            k = ship_key(s)
            if k in ship_by_key and k not in in_currency[code]["shipping_methods"]:
                gaps.append(f"shipping {k}")
            sm[k] = exp_sm.get(k, s["price"])
        if gaps:
            check(f"calculate in {code}", False, f"not priced: {', '.join(gaps)} has no {code} price")
            continue
        try:
            priced = plan_in_currency(plan, code, pk, sm)
        except CampaignAdminError as exc:
            check(f"calculate in {code}", False, str(exc))
            continue
        ships = {k: (sid, D(sm[k])) for k, (sid, _price) in ship_by_key.items()}
        for case in _cart_cases_from_plan(priced, ids):
            run_case(case, ships, code)

    # An offer added in the dashboard can free or discount a cart the way a
    # planned offer should, so calculate would pass a wrong or missing threshold.
    # The live set has to be exactly what this run created, read after the probes
    # so an offer added while they ran is caught too.
    unowned = []
    try:
        live_offers = client.paginate(f"/api/admin/campaigns/{cid}/offers/")
    except CampaignAdminError as exc:
        # Skip the check only when both hold: the store has no offers endpoint
        # (404/405) and the plan has no offers, so there is nothing to compare.
        # Any other failure to list leaves the live set unknown, which is not a pass.
        endpoint_absent = getattr(exc, "status", None) in (404, 405)
        nothing_planned = not plan.get("offers")
        if not (endpoint_absent and nothing_planned):
            check(OFFER_SET_CHECK, False, f"could not list live offers: {exc}")
    else:
        ours = {e.get("id") for e in man.data["offers"]
                if e.get("status") == "created" and e.get("id") is not None}
        extra = [f"{x.get('id')} {x.get('name')!r}" for x in live_offers if x.get("id") not in ours]
        unowned = [{"id": x.get("id"), "name": x.get("name")} for x in live_offers if x.get("id") not in ours]
        # an offer deleted after its read-back and probes would otherwise pass
        live_ids = {x.get("id") for x in live_offers}
        gone = sorted(str(i) for i in ours - live_ids)
        problems = ([f"unplanned live offer(s): {', '.join(extra)}"] if extra else []) + \
                   ([f"created offer(s) no longer live: {', '.join(gone)}"] if gone else [])
        check(OFFER_SET_CHECK, not problems,
              "; ".join(problems) if problems else f"{len(live_offers)} live, all created by this run")

    # Only a FAIL fails the report: an INFO or UNVERIFIED row records something
    # that could not be proven here, which is not the same as a wrong value.
    def part(rows):
        return "FAIL" if any(x["result"] == "FAIL" for x in rows) else "PASS"
    result = part(checks + cases)
    # The overall result is unchanged by this breakdown. It says which part
    # failed: with an offer this run does not own live on the campaign, the
    # carts price through an offer set the plan cannot account for, so a cart
    # result is not evidence about the plan either way.
    sections = {
        "owned_fields": part([x for x in checks if x["check"] != OFFER_SET_CHECK]),
        "calculate": "NOT ATTRIBUTABLE" if unowned else part(cases),
        "live_offer_set": part([x for x in checks if x["check"] == OFFER_SET_CHECK]),
    }
    return {"manifest_run_id": man.data["run_id"], "plan_sha256": plan_sha, "verified_at": utcnow(),
            "admin_checks": checks, "calculate_cases": cases, "sections": sections,
            "unowned_live_offers": unowned, "result": result}


def print_verify(report: dict) -> None:
    for x in report["admin_checks"]:
        print(f"  {x['result']}  {x['check']}  {x['detail']}")
    for x in report["calculate_cases"]:
        extra = "" if x["result"] == "PASS" else f"  ({x['error']})"
        if x.get("shipping") == "none":
            ship = "no shipping, upsell"
        elif x.get("expected_shipping") is None and x.get("shipping_key"):
            ship = f"shipping method {x['shipping_key']} not created"
        elif x.get("expected_shipping") is None:
            ship = "no shipping method"
        elif x.get("shipping") == "free":
            ship = "free shipping"
        else:
            ship = f"shipping {x['expected_shipping']}"
        print(f"  {x['result']}  calculate {x['case']}: expected {x['expected_total']} ({ship}) "
              f"got {x['got_total']}{extra}")
    if report.get("unowned_live_offers"):
        s = report.get("sections") or {}
        names = ", ".join(f"{x.get('id')} {x.get('name')!r}" for x in report["unowned_live_offers"])
        print(f"  Offer(s) this run does not own are live: {names}. They are left alone. Fields this run "
              f"owns: {s.get('owned_fields')}. The cart totals above cannot be attributed to the plan "
              "while those offers are live.")
    # Rows that are neither PASS nor FAIL do not change the verdict, so the verdict
    # line says how many of them there were rather than leaving them in the scroll.
    unproven = [x["result"] for x in report["admin_checks"] + report["calculate_cases"]
                if x["result"] not in ("PASS", "FAIL")]
    print(f"VERIFY: {report['result']}"
          + (f"  ({len(unproven)} row(s) not proven: {', '.join(sorted(set(unproven)))})"
             if unproven else ""))


# --------------------------------------------------------------------------- #
# adopt / diff / update
# --------------------------------------------------------------------------- #

CHANGE_SET_NAME = "change-set.json"
CHANGE_SET_SCHEMA = 1
# Printed by every command that reads a run while an update is journalled but not
# finished. The docs copy this string, so it lives in one place.
ACTIVE_UPDATE_MSG = "an update is in progress; finish it with update --resume"
# manifest section -> the path segment its collection lives under
SECTION_ROUTES = {"packages": "packages", "shipping_methods": "shipping-methods", "offers": "offers"}
PKG_KEY_PREFIX = "pkg-"
OFFER_KEY_PREFIX = "offer-"


def snapshot_live(client: Client, cid) -> dict:
    """Everything an update has to reason about, read-only: the campaign, its
    paginated packages, shipping methods and offers, then each offer by id because
    the offers list omits `condition.packages`."""
    campaign = client.get_ok(f"/api/admin/campaigns/{cid}/")
    packages = client.paginate(f"/api/admin/campaigns/{cid}/packages/")
    shipping = client.paginate(f"/api/admin/campaigns/{cid}/shipping-methods/")
    offers = [client.get_ok(f"/api/admin/campaigns/{cid}/offers/{o['id']}/")
              for o in client.paginate(f"/api/admin/campaigns/{cid}/offers/") if o.get("id")]
    return {"campaign": campaign, "packages": packages, "shipping_methods": shipping, "offers": offers}


def _money_or_none(raw):
    """A price in plan form, or None when the store reports none or reports one that
    is not a finite number. None never equals a plan price, so an unreadable price
    shows up as a difference rather than passing as a match."""
    v = _finite(_num(raw))
    return None if v is None else money(v)


def _whole(raw):
    """A count threshold as an int ("2.00" -> 2), or None when it is missing or not a
    whole number. None is a blocker on adopt and a difference in a diff: the engine
    never guesses a threshold."""
    v = _finite(_num(raw))
    if v is None:
        return None
    try:
        q = v.to_integral_value()
    except (InvalidOperation, ValueError):  # pragma: no cover - _finite already filtered these
        return None
    return int(q) if q == v else None


def _codes(value) -> list:
    """The code strings in one of the campaign's code lists, which read back as
    objects (`[{"code": "US"}]`) and are sent as plain strings."""
    out = [x.get("code") if isinstance(x, dict) else x for x in value or []]
    return [x for x in out if x]


def _entries_by_id(man, section: str) -> dict:
    """id -> manifest entry for the entries of one section this run still owns."""
    if man is None:
        return {}
    return {e["id"]: e for e in man.data.get(section) or []
            if e.get("status") == "created" and e.get("id") is not None}


def _bare_package_name(live_name, variant_name, plan_p=None, man_name=None):
    """A live package name in plan space. Package create appends " - {variant}" to
    the name it is sent (an update stores the name as sent), so the plan holds the
    bare name and the live one has to be stripped before the two can be compared. In order: the live
    name equals the plan's, the plan's `name - variant_title`, the live
    `product_variant_name` suffix, and last the name this run journalled (the plan's
    own name is then the bare form).

    The journalled name comes last on purpose. A rename that landed refreshes that
    field from the response, so it holds the NEW live name while the plan still holds
    the old one: matching on it first would read the applied rename back as the old
    name, and a resume would refuse the rename it had just made itself as drift. For
    the same reason it only counts when it is the plan's name plus a suffix."""
    plan_name = (plan_p or {}).get("name")
    if plan_name:
        if live_name == plan_name:
            return plan_name
        vt = (plan_p or {}).get("variant_title")
        if vt is not None and live_name == f"{plan_name} - {vt}":
            return plan_name
    if isinstance(live_name, str) and variant_name:
        suffix = f" - {variant_name}"
        if live_name.endswith(suffix):
            return live_name[: -len(suffix)]
    if (plan_name and man_name is not None and live_name == man_name
            and live_name.startswith(plan_name + " - ")):
        return plan_name
    return live_name


def normalize_snapshot(snap: dict, currency: str, man=None, plan=None, renamed=None) -> dict:
    """A live campaign in plan space: the only input to the baseline hash and to the
    diff. Everything that cannot be desired state is dropped (api_key, timestamps,
    purchase and inventory availability, product name and sku, the `description`
    fields), `""` and `null` collapse where they mean the same absence, prices and
    thresholds become plan-shaped, and code and id lists are sorted so the hash does
    not move with the order the store happens to list things in.

    `renamed` is {package id: name} for the renames an interrupted update sent. The
    store keeps such a name as sent, so a live name equal to it is already in plan
    space and nothing is stripped, even when it ends with the variant.

    `image` is a receipt, not desired state: it is the server-built thumbnail, so it
    is hashed into the baseline (a dashboard image change between diff and update is
    drift) and never compared with a plan."""
    pkg_entries = _entries_by_id(man, "packages")
    plan_pk = {p.get("key"): p for p in (plan or {}).get("packages") or []}
    plan_by_terms = {}
    for p in (plan or {}).get("packages") or []:
        vids = p.get("product_variant_ids") or []
        if vids:
            plan_by_terms.setdefault((vids[0], plan_terms(p)), p)

    c = snap.get("campaign") or {}
    out = {"campaign": {
        "id": c.get("id"), "name": c.get("name"), "currency": c.get("currency"),
        "language": c.get("language"), "payment_gateway_group_id": c.get("payment_gateway_group_id"),
        "paypal_account_id": c.get("paypal_account_id") or None,
        "statement_descriptor": c.get("statement_descriptor") or None,
        "additional_currencies": sorted(c.get("additional_currencies") or []),
        "available_payment_methods": sorted(_codes(c.get("available_payment_methods"))),
        "available_express_payment_methods": sorted(_codes(c.get("available_express_payment_methods"))),
        "available_shipping_countries": sorted(_codes(c.get("available_shipping_countries"))),
    }, "packages": [], "shipping_methods": [], "offers": []}

    def other_prices(x):
        """The object's price in every currency but the campaign's, in plan form.
        Present only when there are any, so a one-currency campaign normalises (and
        hashes) exactly as it did before additional currencies were modelled."""
        rows = {p.get("currency"): _money_or_none(p.get("price")) for p in x.get("prices") or []
                if isinstance(p, dict) and isinstance(p.get("currency"), str) and p.get("currency") != currency}
        return {"prices": dict(sorted(rows.items()))} if rows else {}

    for x in snap.get("packages") or []:
        vid = x.get("product_variant_id")
        e = pkg_entries.get(x.get("id"))
        terms = live_terms(x)
        interval, count = terms or (None, None)
        plan_p = plan_pk.get(e.get("key")) if e else plan_by_terms.get((vid, terms))
        recurring = next((p.get("price_recurring") for p in x.get("prices") or []
                          if isinstance(p, dict) and p.get("currency") == currency), None)
        out["packages"].append(dict({
            "id": x.get("id"), "product_id": x.get("product_id"), "product_variant_id": vid,
            "name": (x.get("name") if x.get("name") is not None and x.get("name") == (renamed or {}).get(x.get("id"))
                     else _bare_package_name(x.get("name"), _created_variant_suffix(x, plan_p), plan_p,
                                             (e or {}).get("name"))),
            "price": _money_or_none(_price_in(x, currency)),
            # A cleared schedule can leave a stale price behind. Keep it out of
            # the plan and diff. Verification still checks the raw store value.
            "price_recurring": _money_or_none(recurring) if terms is not None else None,
            "interval": interval,
            "interval_count": count,
            "image": x.get("image") or None,
        }, **other_prices(x)))
    for x in snap.get("shipping_methods") or []:
        out["shipping_methods"].append(dict({
            "id": x.get("id"), "shipping_method": x.get("shipping_method"),
            "price": _money_or_none(_price_in(x, currency)),
        }, **other_prices(x)))
    for x in snap.get("offers") or []:
        cond, ben = x.get("condition") or {}, x.get("benefit") or {}
        out["offers"].append({
            "id": x.get("id"), "name": x.get("name"), "offer_type": x.get("offer_type") or "offer",
            "code": x.get("code") or None,
            # The field is optional and defaults to true, as _available reads it.
            "available": x.get("available", True) is not False,
            "condition": {
                "type": cond.get("type"),
                "value": _whole(cond.get("value")) if cond.get("type") == "count" else None,
                "all_packages": bool(cond.get("all_packages")),
                "package_ids": sorted(p.get("id") for p in cond.get("packages") or []
                                      if isinstance(p, dict) and p.get("id") is not None),
            },
            "benefit": {"type": ben.get("type"), "value": _money_or_none(ben.get("value")),
                        "price_rounding": ben.get("price_rounding") or None},
        })
    for section in ("packages", "shipping_methods", "offers"):
        out[section].sort(key=lambda x: (x["id"] is None, x["id"]))
    return out


def baseline_sha256(norm: dict) -> str:
    """The reviewed state of the campaign as one hash. `update` re-reads the campaign
    and recomputes this; a different answer means the store moved after the operator
    read the diff."""
    return hashlib.sha256(json.dumps(norm, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def derive_role(pkg_id, offers: list) -> str:
    """The `role` an adopted package gets, from the offers that scope it. A fixed
    heuristic, printed by `adopt` so the operator can correct it: role is plan-only
    and is never sent, so changing it is never an op. It still lands on its own,
    because `diff` writes a change set whenever the merged plan differs from the base
    plan, ops or no ops, and `update` then promotes it without a request."""
    mine = [o for o in offers if pkg_id in (o["condition"]["package_ids"] or [])]
    if any(o["condition"]["type"] == "count" and o["benefit"]["type"] == "package_percentage"
           for o in mine):
        return "hero"
    if mine and all(o["benefit"]["type"] == "package_percentage"
                    and _num(o["benefit"]["value"]) == Decimal(100) for o in mine):
        return "gift"
    if mine and all(o["offer_type"] == "voucher" for o in mine):
        return "upsell"
    return "bump"


def adopted_package_keys(packages: list) -> dict:
    """{live package id: plan key}. `pkg-{variant}`, and a subscription that shares its
    variant with another package adds its schedule: `pkg-801-2-week`."""
    held = Counter(p["product_variant_id"] for p in packages)
    out = {}
    for p in packages:
        key, terms = f"{PKG_KEY_PREFIX}{p['product_variant_id']}", live_terms(p)
        if terms is not None and held[p["product_variant_id"]] > 1:
            key += f"-{terms[1]}-{terms[0]}"
        out[p["id"]] = key
    return out


def plan_from_live(snap: dict, slug: str, *, convert_scope=()) -> tuple:
    """(plan, blockers) for a campaign that already exists: a plan whose desired
    state is exactly what is live. Blockers are the things the engine refuses to
    guess at; with any of them the campaign is not adopted."""
    currency = (snap.get("campaign") or {}).get("currency")
    norm = normalize_snapshot(snap, currency)
    convert = {int(x) for x in convert_scope or []}
    variant_names = {x.get("id"): x.get("product_variant_name") for x in snap.get("packages") or []}
    raw_value = {x.get("id"): (x.get("condition") or {}).get("value") for x in snap.get("offers") or []}
    blockers, waivers = [], []

    c = norm["campaign"]

    def live_fixed(x):
        """The live prices in the campaign's additional currencies, as the plan's
        fixed prices: the store holds them whether forex set them or a person did,
        and a plan cannot tell which. A missing or unreadable one is left out, and
        verify reports that gap."""
        rows = {code: v for code, v in (x.get("prices") or {}).items()
                if code in c["additional_currencies"] and v is not None}
        return {"prices": rows} if rows else {}

    packages, key_by_id, seen_terms = [], adopted_package_keys(norm["packages"]), {}
    for p in norm["packages"]:
        vid, terms, key = p["product_variant_id"], live_terms(p), key_by_id[p["id"]]
        if (vid, terms) in seen_terms:
            blockers.append(
                f"packages {seen_terms[(vid, terms)]} and {p['id']} are both on product variant {vid} with "
                f"the same purchase terms ({terms_label(terms)}); the Campaigns API allows one package per "
                "variant and purchase terms, so this campaign cannot be represented as a plan. Remove one "
                "of them in the dashboard, then adopt again.")
        else:
            seen_terms[(vid, terms)] = p["id"]
        entry = {"key": key, "role": derive_role(p["id"], norm["offers"]), "name": p["name"],
                 "variant_title": variant_names.get(p["id"]), "product_id": p["product_id"],
                 "product_variant_ids": [vid], "price": p["price"]}
        if terms is not None:
            if p["price_recurring"] is None:
                blockers.append(f"package {p['id']} has a subscription schedule but no readable recurring "
                                f"price in {currency}. Check the package in the dashboard before adopting.")
            else:
                entry["price_recurring"] = p["price_recurring"]
                entry["interval"], entry["interval_count"] = terms
        entry.update(live_fixed(p))
        packages.append(entry)

    shipping, seen_code = [], {}
    for s in norm["shipping_methods"]:
        code = s["shipping_method"]
        if code in seen_code:
            blockers.append(
                f"campaign shipping methods {seen_code[code]} and {s['id']} are both on store code "
                f"{code!r}; a plan carries one campaign method per store code. Remove one of them in "
                "the dashboard, then adopt again.")
        else:
            seen_code[code] = s["id"]
        shipping.append(dict({"shipping_method": code, "price": s["price"]}, **live_fixed(s)))

    all_keys = [p["key"] for p in packages]
    offers, seen_name, converted = [], {}, set()
    for o in norm["offers"]:
        key = f"{OFFER_KEY_PREFIX}{o['id']}"
        if o["name"] in seen_name:
            blockers.append(
                f"offers {seen_name[o['name']]} and {o['id']} share the name {o['name']!r}; offer names "
                "are unique per campaign, so the engine cannot tell them apart. Rename one in the "
                "dashboard, then adopt again.")
        else:
            seen_name[o["name"]] = o["id"]
        cond = o["condition"]
        if cond["all_packages"]:
            scope = list(all_keys)
            if o["id"] in convert:
                converted.add(key)
                waivers.append(
                    f"offer {key} ({o['name']!r}) was scoped to all_packages on the store; "
                    f"--convert-scope {o['id']} pinned it to the campaign's current {len(all_keys)} "
                    f"package(s) {scope}. The first diff sends that conversion as a PATCH.")
            else:
                blockers.append(
                    f"offer {o['id']} ({o['name']!r}) is scoped to all_packages, which a plan cannot "
                    f"represent: it would also cover packages created later. Re-run with "
                    f"--convert-scope {o['id']} to pin it to the campaign's current {len(all_keys)} "
                    "package(s), or narrow it in the dashboard.")
        else:
            scope = [key_by_id[i] for i in cond["package_ids"] if i in key_by_id]
        if cond["type"] == "count" and cond["value"] is None:
            blockers.append(
                f"offer {o['id']} ({o['name']!r}) is a count offer whose threshold reads back as "
                f"{raw_value.get(o['id'])!r}; adopt needs a whole number and never guesses one. Read "
                "the threshold in the dashboard and correct the offer there, then adopt again.")
        offers.append({
            "key": key, "name": o["name"], "offer_type": o["offer_type"], "code": o["code"],
            "available": o["available"],
            "condition": {"type": cond["type"], "value": cond["value"], "package_keys": scope},
            "benefit": {"type": o["benefit"]["type"], "value": o["benefit"]["value"],
                        "price_rounding": o["benefit"]["price_rounding"]},
        })

    plan = {
        "store_slug": slug, "store_origin": slug_to_origin(slug),
        "origin": "adopted", "adopted_from_campaign_id": c["id"], "generated_at": utcnow(),
        "campaign": {
            "name": c["name"], "currency": c["currency"], "language": c["language"],
            "payment_gateway_group_id": c["payment_gateway_group_id"],
            "additional_currencies": list(c["additional_currencies"]),
            "available_payment_methods": list(c["available_payment_methods"]),
            "available_express_payment_methods": list(c["available_express_payment_methods"]),
            "available_shipping_countries": list(c["available_shipping_countries"]),
            "statement_descriptor": c["statement_descriptor"],
            "paypal_account_id": c["paypal_account_id"],
        },
        "packages": packages, "shipping_methods": shipping, "offers": offers,
        # No landed prices are synthesised: nothing read from the store says what the
        # cart engine charges, and verify says so once rather than guessing.
        "voucher_codes": [], "landed_prices": [], "rationale": [], "handoff": [],
        "blockers": [], "waivers": waivers, "converted_scopes": sorted(converted),
    }
    # Anything the engine cannot represent is a blocker too, so adopt never writes a
    # manifest for a campaign that later commands would refuse.
    for e in validate_plan(plan):
        if e not in blockers:
            blockers.append(e)
    plan["blockers"] = list(blockers)
    return plan, blockers


def adopt(client: Client, slug: str, cid, out: Path, *, convert_scope=()) -> tuple:
    """Take ownership of a campaign that already exists. Returns (plan path, manifest
    path), the manifest path None when the campaign has blockers."""
    out = Path(out)
    manifest_path = out / MANIFEST_NAME
    if manifest_path.exists():
        raise CampaignAdminError(
            f"{manifest_path} already exists; that file is the record of a campaign this skill already "
            "owns, and its plan is the only thing that can update or tear that campaign down. Pass "
            "--out <new directory> to adopt another campaign.")
    snap = snapshot_live(client, cid)
    live_c = snap["campaign"] or {}
    plan, blockers = plan_from_live(snap, slug, convert_scope=convert_scope)
    converted = set(plan.pop("converted_scopes"))
    plan_path = out / PLAN_NAME
    atomic_write_json(plan_path, plan)

    print(f"Campaign {live_c.get('id')} {live_c.get('name')!r} created {live_c.get('created_at')} "
          f"on {slug_to_origin(slug)}")
    print(f"  {len(plan['packages'])} package(s), {len(plan['shipping_methods'])} shipping method(s), "
          f"{len(plan['offers'])} offer(s)")
    print("Roles (a heuristic from the offers; correct one in your edited copy and diff it. "
          "A role correction lands on its own, with nothing sent to the store):")
    for p in plan["packages"]:
        print(f"  {p['key']:<14} variant {p['product_variant_ids'][0]} "
              f"({p.get('variant_title')})  {p['role']}{_terms_note(p)}")
    for w in plan["waivers"]:
        print(f"  waiver: {w}")
    print(f"wrote {plan_path}")

    if blockers:
        print("BLOCKERS (this campaign is not adopted; no manifest was written):")
        for b in blockers:
            print(f"  - {b}")
        pending = [x.get("id") for x in snap["offers"]
                   if (x.get("condition") or {}).get("all_packages")
                   and x.get("id") not in {int(i) for i in convert_scope or []}]
        rerun = (f"{PROG} adopt --store {slug} --campaign {cid}"
                 + "".join(f" --convert-scope {i}" for i in pending))
        print(f"Fix them in the dashboard, then re-run: {rerun}")
        return plan_path, None

    pkg_key = adopted_package_keys(normalize_snapshot(snap, live_c.get("currency"))["packages"])
    live_pkg = {pkg_key[x.get("id")]: x for x in snap["packages"]}
    live_ship = {x.get("shipping_method"): x for x in snap["shipping_methods"]}
    now = utcnow()
    man = Manifest(manifest_path, {
        "store_slug": slug, "store_origin": slug_to_origin(slug),
        "origin": "adopted", "adopted_at": now, "adopted_from_campaign_id": live_c.get("id"),
        "plan_sha256": sha256_file(plan_path), "run_id": str(uuid.uuid4()), "started_at": now,
        "campaign": {"status": "created", "key": "campaign", "name": live_c.get("name"),
                     "id": live_c.get("id"), "api_key": live_c.get("api_key"),
                     "created_at": live_c.get("created_at"), "intent": None},
        "packages": [
            {"key": p["key"], "status": "created", "id": live_pkg[p["key"]].get("id"),
             "name": live_pkg[p["key"]].get("name"),
             "product_variant_id": p["product_variant_ids"][0], "intent": None}
            for p in plan["packages"]],
        "shipping_methods": [
            {"key": ship_key(s), "status": "created", "id": live_ship[s["shipping_method"]].get("id"),
             "shipping_method": s["shipping_method"], "price": s["price"], "intent": None}
            for s in plan["shipping_methods"]],
        "offers": [
            dict({"key": o["key"], "status": "created",
                  "id": int(o["key"][len(OFFER_KEY_PREFIX):]), "name": o["name"],
                  "code": o["code"], "intent": None},
                 **({"scope_conversion_pending": True} if o["key"] in converted else {}))
            for o in plan["offers"]],
        "completed_at": now,
    })
    man.save()
    print(f"wrote {manifest_path} (mode 600; it holds the campaign api_key, which is never printed)")
    print(f"Next: copy {plan_path.name} to campaign-plan.next.json, edit that copy, then "
          f"{PROG} diff --plan <that copy> --manifest {manifest_path}")
    return plan_path, manifest_path


# --------------------------------------------------------------------------- #
# diff: three-way merge and change set
# --------------------------------------------------------------------------- #

def check_identity(man, plan: dict, snap: dict, ops=None) -> list:
    """What cannot legitimately change, compared with the store: campaign id and
    created_at, package id and product_variant_id, shipping id and store code, offer
    id. Mutable fields are not ownership: a dashboard rename with an untouched
    candidate has to flow through the three-way merge as a preserved value, so
    mutable drift is the diff's and the baseline hash's job, not this one's. Never
    writes. A missing object is a problem unless a DELETE op in `ops` names it."""
    problems = []
    deleted = {(o.get("section"), o.get("key")) for o in (ops or []) if o.get("method") == "DELETE"}
    camp, live_c = man.data.get("campaign") or {}, snap.get("campaign") or {}
    if live_c.get("id") != camp.get("id"):
        problems.append(f"campaign {live_c.get('id')} is not the campaign this run owns "
                        f"({camp.get('id')})")
    elif camp.get("created_at") and not same_instant(live_c.get("created_at"), camp.get("created_at")):
        problems.append(f"campaign {camp.get('id')} was created at {live_c.get('created_at')}, not at "
                        f"{camp.get('created_at')} as this run recorded; the id names another campaign")
    live = {s: {x.get("id"): x for x in snap.get(s) or []}
            for s in ("packages", "shipping_methods", "offers")}
    # 0.7.5 manifests record a shipping entry's key and id but not its store code, so
    # for an entry without one the code comes from the hash-verified base plan.
    plan_sm = {ship_key(s): s for s in plan.get("shipping_methods") or []}
    for section in ("packages", "shipping_methods", "offers"):
        for e in man.data.get(section) or []:
            if e.get("status") != "created" or e.get("id") is None:
                continue
            x = live[section].get(e["id"])
            if x is None:
                if (section, e.get("key")) not in deleted:
                    problems.append(f"{section} {e.get('key')} (id {e['id']}) is no longer on the campaign")
                continue
            if section == "packages" and e.get("product_variant_id") is not None \
                    and x.get("product_variant_id") != e.get("product_variant_id"):
                problems.append(
                    f"package {e.get('key')} (id {e['id']}) is on product variant "
                    f"{x.get('product_variant_id')}, not {e.get('product_variant_id')}; that id is "
                    "another package now")
            if section == "shipping_methods":
                code = e.get("shipping_method") or (plan_sm.get(e.get("key")) or {}).get("shipping_method")
                if code is not None and x.get("shipping_method") != code:
                    problems.append(f"shipping {e.get('key')} (id {e['id']}) is on store code "
                                    f"{x.get('shipping_method')!r}, not {code!r}")
    return problems


def _show(v) -> str:
    """One value in a refusal or a preserved line, readable and unambiguous."""
    return json.dumps(v, default=str)


def _apply_package_n(p: dict, n: dict) -> dict:
    """A merged plan package: the candidate entry with the merged live-backed values.
    The recurring trio is set or absent as one thing, the way a plan carries it."""
    out = dict(p)
    out["name"], out["price"] = n["name"], n["price"]
    if n["price_recurring"]:
        out["price_recurring"] = n["price_recurring"]
        out["interval"] = n["interval"] or "month"
        out["interval_count"] = 1 if n["interval_count"] is None else n["interval_count"]
    else:
        for f in ("price_recurring", "interval", "interval_count"):
            out.pop(f, None)
    return out


def _apply_offer_n(o: dict, n: dict) -> dict:
    out = dict(o)
    out["name"], out["offer_type"] = n["name"], n["offer_type"]
    if "code" in o or n["code"] is not None:
        out["code"] = n["code"]
    if "available" in o or n["available"] is not True:
        out["available"] = n["available"]
    out["condition"] = dict(o.get("condition") or {})
    out["condition"].update(type=n["condition_type"], value=n["condition_value"],
                            package_keys=list(n["package_keys"]))
    out["benefit"] = dict(o.get("benefit") or {})
    out["benefit"].update(type=n["benefit_type"], value=n["benefit_value"],
                          price_rounding=n["price_rounding"])
    return out


def _apply_campaign_n(c: dict, n: dict) -> dict:
    out = dict(c)
    for f in CAMPAIGN_SCALARS:
        out[f] = n[f]
    for f in CAMPAIGN_CODE_LISTS:
        out[f] = list(n[f])
    out["additional_currencies"] = list(n["additional_currencies"])
    for f in CAMPAIGN_NULLABLE:
        if f in c or n[f] is not None:
            out[f] = n[f]
    return out


def _plan_keys(plan: dict, section: str) -> set:
    """Every key one section of a plan carries, read tolerantly: this runs before
    `validate_plan` has had a chance to reject a malformed file."""
    out = set()
    raw = plan.get(section) if isinstance(plan, dict) else None
    for x in raw if isinstance(raw, list) else []:
        if isinstance(x, dict):
            k = ship_key(x) if section == "shipping_methods" else x.get("key")
            if k is not None:
                out.add(k)
    return out


def drop_stale_advisory_rows(plan: dict, gone_packages=(), gone_offers=()) -> list:
    """Advisory rows naming a package or offer key a change deletes are dropped from
    `plan`, with one note per row.

    `landed_prices` and `voucher_codes` are receipts: what the cart engine should
    charge and which code belongs to which offer. Nothing is ever sent from either,
    and `verify` is their only reader. Deleting the object a row names makes the row
    stale rather than wrong, so it is dropped and said out loud: refusing instead
    would make the operator hand-edit advice to get a delete through. A row that
    still resolves is untouched, and a row naming a key that never existed is left
    for `validate_plan` to reject as the mistake it is."""
    gone_pk, gone_of = set(gone_packages), set(gone_offers)
    notes = []
    if not (gone_pk or gone_of):
        return notes
    rows = plan.get("landed_prices")
    if isinstance(rows, list):
        kept = []
        for row in rows:
            if not isinstance(row, dict):
                kept.append(row)
                continue
            pk = sorted(set(row.get("package_keys") or []) & gone_pk)
            of = row.get("offer_key") if row.get("offer_key") in gone_of else None
            if not pk and of is None:
                kept.append(row)
                continue
            named = ([f"package(s) {', '.join(pk)}"] if pk else []) + ([f"offer {of}"] if of else [])
            notes.append(
                f"landed_prices row {row.get('tier')!r} names {' and '.join(named)}, which this "
                "change deletes: the row is dropped from the plan. It is pricing advice, never "
                f"desired state, so nothing is sent for it and {PROG} verify prices one row fewer.")
        if len(kept) != len(rows):
            plan["landed_prices"] = kept
    rows = plan.get("voucher_codes")
    if isinstance(rows, list):
        kept = [r for r in rows
                if not (isinstance(r, dict) and r.get("offer_key") in gone_of)]
        for r in rows:
            if isinstance(r, dict) and r.get("offer_key") in gone_of:
                notes.append(f"voucher_codes row for offer {r.get('offer_key')} is dropped from the "
                             "plan: this change deletes that offer, so the code it records is gone.")
        if len(kept) != len(rows):
            plan["voucher_codes"] = kept
    return notes


def _live_offer_n(lo: dict, key_of_package) -> dict:
    """A normalised live offer in plan space: its scope as package keys.

    `all_packages` rides along although no plan can hold it, because every reader of
    this view has to be able to see it. A dashboard switch to the whole campaign
    widens an approved discount over packages nobody reviewed, and leaving the field
    out of the field space made that expansion invisible to the resume read-back:
    the scope's package list is untouched by it, so offer against offer the two read
    as identical. `OFFER_DIFF_FIELDS` does not name it, so it still produces no op of
    its own; `diff` refuses a live all_packages offer outright instead."""
    cond, ben = lo["condition"], lo["benefit"]
    return {"name": lo["name"], "offer_type": lo["offer_type"], "code": lo["code"],
            "available": lo["available"], "condition_type": cond["type"],
            "condition_value": cond["value"],
            "all_packages": cond["all_packages"],
            "package_keys": sorted(key_of_package[i] for i in cond["package_ids"]),
            "benefit_type": ben["type"], "benefit_value": ben["value"],
            "price_rounding": ben["price_rounding"]}


# Plan field -> the name an op's `before`/`after` uses for it, per section. A plan
# field absent from this map cannot produce a request at all (`role`,
# `variant_title`, a package's `image.alt`), so a difference in one is plan-only by
# construction.
_OP_FIELD = {
    "campaign": {f: f for f in (CAMPAIGN_SCALARS + CAMPAIGN_NULLABLE + CAMPAIGN_CODE_LISTS
                                + ("additional_currencies",))},
    "packages": dict({f: f for f in PACKAGE_DIFF_FIELDS}, **{"image.src": "image_src"}),
    "shipping_methods": {"price": "price"},
    "offers": {"name": "name", "offer_type": "offer_type", "code": "code",
               "available": "available", "condition.type": "condition_type",
               "condition.value": "condition_value",
               "condition.package_keys": "package_keys", "benefit.type": "benefit_type",
               "benefit.value": "benefit_value", "benefit.price_rounding": "price_rounding"},
}


def _op_field(section: str, f: str):
    """The op field name a flattened plan field is sent under, or None when no
    request carries it. A per-currency price is sent as itself (`prices.EUR`)."""
    if section in ("packages", "shipping_methods") and f.startswith("prices."):
        return f
    return _OP_FIELD[section].get(f)


def _flat_plan_obj(o) -> dict:
    """One plan object with its `condition`, `benefit`, `image` and `prices`
    sub-objects flattened to `parent.field`, so two of them compare field by field
    and a field present on only one side still shows up."""
    out = {}
    for f, v in (o if isinstance(o, dict) else {}).items():
        if f in ("condition", "benefit", "image", "prices") and isinstance(v, dict):
            for g, w in v.items():
                out[f"{f}.{g}"] = w
        else:
            out[f] = v
    return out


def plan_only_differences(base: dict, merged: dict, ops: list, kept=()) -> list:
    """Everything the merged plan says differently from the base plan that no request
    carries: a plan-only field such as `role`, a value the candidate and the dashboard
    independently converged on, an advisory row dropped with the object it priced.

    This is what makes a change set worth writing with 0 ops. Deciding "no changes" by
    counting ops instead discarded the merged plan whenever the only differences were
    these, which left the canonical baseline stale and made a role correction
    impossible to land on its own.

    `kept` is the (section, key, field) of every value the merge preserved from the
    store. Those move the plan without a request too, but they have their own block in
    the printout, so they are not repeated here."""
    sent = set(kept or ())
    for op in ops or []:
        for f in (op.get("after") or {}):
            sent.add((op["section"], op["key"], f))
        if op["method"] in ("POST", "DELETE"):
            sent.add((op["section"], op["key"], None))  # the whole object is the change
    out = []
    sections = ("campaign", "packages", "shipping_methods", "offers")
    for f in sorted(set(base) | set(merged)):
        if f in sections:
            continue
        if base.get(f) != merged.get(f):
            out.append(f"{f}: {_show(base.get(f))} -> {_show(merged.get(f))}")
    bc, mc = _flat_plan_obj(base.get("campaign")), _flat_plan_obj(merged.get("campaign"))
    for f in sorted(set(bc) | set(mc)):
        if bc.get(f) != mc.get(f) and ("campaign", "campaign", _op_field("campaign", f)) \
                not in sent:
            out.append(f"campaign.{f}: {_show(bc.get(f))} -> {_show(mc.get(f))}")
    for section, label in (("packages", "package"), ("shipping_methods", "shipping"),
                           ("offers", "offer")):
        def key_of(x, section=section):
            return ship_key(x) if section == "shipping_methods" else x.get("key")
        b = {key_of(x): x for x in base.get(section) or [] if isinstance(x, dict)}
        m = {key_of(x): x for x in merged.get(section) or [] if isinstance(x, dict)}
        for key in sorted(set(b) | set(m), key=str):
            if (section, key, None) in sent:
                continue
            if key not in b or key not in m:
                out.append(f"{label} {key} is only in the "
                           + ("merged plan" if key in m else "base plan"))
                continue
            bo, mo = _flat_plan_obj(b[key]), _flat_plan_obj(m[key])
            for f in sorted(set(bo) | set(mo)):
                if bo.get(f) != mo.get(f) and (section, key, _op_field(section, f)) not in sent:
                    out.append(f"{label} {key}.{f}: {_show(bo.get(f))} -> {_show(mo.get(f))}")
    return out


def _recorded_image_src(entry: dict, base_p: dict):
    """The `image.src` this run last asked the store for on one package, which is what
    a candidate's src is diffed against. Never the server-built thumbnail.

    A completed image PUT records it as `image_src` on the manifest entry. A manifest
    written before that field existed (0.7.5, 0.8.0) carries only `image_status` and
    the thumbnail receipt, so for a package whose BASE plan holds `image.src` that
    value is the recorded intent: the base plan is hash-verified against the manifest,
    which makes it this run's own record of what it asked for. Reading the absent
    field as "no src was ever sent" made a diff of an unchanged legacy plan emit a
    PUT, and that PUT would overwrite an image changed in the dashboard since with
    the original source.
    """
    if entry.get("image_src") is not None:
        return entry["image_src"]
    img = (base_p or {}).get("image")
    return img.get("src") if isinstance(img, dict) else None


def diff_change_set(base: dict, cand: dict, man, snap: dict, *, delete_changed=()) -> dict:
    """The reviewed change set for one update: base (the canonical plan), candidate
    (the edited copy) and live, merged in plan space.

    Per field: the candidate left it alone and the store changed it, so the store
    wins and the value is preserved; the candidate changed it and the store did not,
    so it is a PATCH; the store is already at the candidate's value, so nothing is
    sent; all three differ, so it is a conflict and the whole diff refuses. Per key:
    only in the candidate is a POST, only in the base is a DELETE, and a live object
    in neither plan is unmanaged and refuses."""
    # The merged plan is built from the candidate, so the candidate's own advisory
    # rows are pruned here, before it is validated: a row that prices an object this
    # change deletes is stale advice, not an invalid plan. The caller's dict is left
    # as it was.
    cand = json.loads(json.dumps(cand))
    advisory = drop_stale_advisory_rows(
        cand,
        _plan_keys(base, "packages") - _plan_keys(cand, "packages"),
        _plan_keys(base, "offers") - _plan_keys(cand, "offers"))
    errs = validate_plan(cand)
    if errs:
        raise CampaignAdminError("candidate plan is invalid:\n  - " + "\n  - ".join(errs))
    # The base plan is this engine's own output and is hash-bound to the manifest, so a
    # base that does not validate means the file was edited in place past the hash
    # check or written by something else. Everything below reads fields out of it.
    errs = validate_plan(base, for_create=False)
    if errs:
        raise CampaignAdminError(
            "the canonical plan in the run directory is invalid, so there is nothing to diff "
            "against:\n  - " + "\n  - ".join(errs)
            + "\n  Restore it (the archives in this directory are byte copies) or adopt the campaign "
              "into a fresh run directory.")
    if cand.get("blockers"):
        raise CampaignAdminError("candidate plan has blockers; clear them before diffing:\n  - "
                                 + "\n  - ".join(cand["blockers"]))
    check_origin_binding(base, "base plan")
    check_origin_binding(cand, "candidate plan")
    check_origin_binding(man.data, "manifest")
    if cand.get("store_slug") != base.get("store_slug") or man.data.get("store_slug") != base.get("store_slug"):
        raise CampaignAdminError("the base plan, the candidate plan and the manifest must all name one "
                                 f"store (the base plan names {base.get('store_slug')!r})")
    if man.data.get("active_update"):
        raise CampaignAdminError(ACTIVE_UPDATE_MSG)
    torn = torn_down_entries(man)
    if torn:
        raise CampaignAdminError(f"this run was torn down, fully or in part ({', '.join(torn)}); there "
                                 "is nothing left to update")
    camp_entry = man.data.get("campaign") or {}
    if camp_entry.get("status") != "created":
        raise CampaignAdminError(f"the manifest's campaign is {camp_entry.get('status')!r}, not created; "
                                 "there is nothing to update")
    unfinished = [f"{s} {e.get('key')} is {e.get('status')!r}"
                  for s in ("packages", "shipping_methods", "offers")
                  for e in man.data.get(s) or [] if e.get("status") != "created"]
    if unfinished:
        raise CampaignAdminError(
            "this run never finished:\n  - " + "\n  - ".join(unfinished)
            + "\n  Finish it with apply --resume, or tear it down, before updating anything.")

    currency = base["campaign"]["currency"]
    if cand["campaign"].get("currency") != currency:
        raise CampaignAdminError(
            f"campaign currency cannot change once the campaign exists (base {currency!r}, candidate "
            f"{cand['campaign'].get('currency')!r}); a different currency needs a new campaign")
    live_currency = (snap.get("campaign") or {}).get("currency")
    if live_currency != currency:
        raise CampaignAdminError(
            f"the campaign on the store is in {live_currency!r} and the base plan in {currency!r}; "
            "currency is immutable, so this manifest does not describe that campaign")

    problems = check_identity(man, base, snap)
    if problems:
        raise CampaignAdminError("ownership check failed; refusing to diff:\n  - " + "\n  - ".join(problems))

    cid = camp_entry["id"]
    live = normalize_snapshot(snap, currency, man, base)

    key_by_id, id_by_key, man_entry = {}, {}, {}
    for section in ("packages", "shipping_methods", "offers"):
        for e in man.data.get(section) or []:
            man_entry[(section, e.get("key"))] = e
            if e.get("status") == "created" and e.get("id") is not None:
                key_by_id[(section, e["id"])] = e["key"]
                id_by_key[(section, e["key"])] = e["id"]

    unmanaged = []
    for section, label in (("packages", "package"), ("shipping_methods", "shipping method"),
                           ("offers", "offer")):
        for x in live[section]:
            if (section, x["id"]) not in key_by_id:
                what = x.get("name") or x.get("shipping_method")
                unmanaged.append(f"{label} {x['id']} ({what!r})")
    if unmanaged:
        raise CampaignAdminError(
            "the campaign carries object(s) this run does not own: " + ", ".join(unmanaged)
            + ". An update only touches what the manifest records. Remove them in the dashboard, or "
            "adopt the campaign into a fresh run directory and edit that plan instead.")

    base_pk = {p["key"]: p for p in base.get("packages") or []}
    base_sm = {ship_key(s): s for s in base.get("shipping_methods") or []}
    base_of = {o["key"]: o for o in base.get("offers") or []}
    cand_pk = {p["key"]: p for p in cand.get("packages") or []}
    cand_sm = {ship_key(s): s for s in cand.get("shipping_methods") or []}
    cand_of = {o["key"]: o for o in cand.get("offers") or []}
    in_base = {"packages": base_pk, "shipping_methods": base_sm, "offers": base_of}
    stray = [f"{section} {key}" for (section, key) in sorted(id_by_key)
             if key not in in_base[section]]
    if stray:
        raise CampaignAdminError("the manifest records object(s) the base plan does not: "
                                 + ", ".join(stray) + "; this run directory is out of step")
    # The mirror of the check above: every key in the base plan has to be an object this
    # run owns, or there is nothing on the store to diff that key against.
    unowned = sorted(f"{section} {key}" for section, keys in in_base.items() for key in keys
                     if (section, key) not in id_by_key)
    if unowned:
        raise CampaignAdminError(
            "the base plan names object(s) the manifest does not own: " + ", ".join(unowned)
            + "; the run that created them never finished. Finish it with apply --resume, or adopt "
            "the campaign into a fresh run directory.")

    live_by_key = {(section, key_by_id[(section, x["id"])]): x
                   for section in ("packages", "shipping_methods", "offers") for x in live[section]}
    key_of_package = {pid: key for (section, pid), key in key_by_id.items() if section == "packages"}
    authorised = set(delete_changed or [])
    preserved, warnings, conflicts = [], list(advisory), []
    kept_at = set()

    def merge(label, b, c, l, *, force_op=False, at=None):
        """One field, three ways. Returns (the merged plan's value, whether it is an op).
        `at` is the field's (section, key, field) so a value preserved from the store is
        recorded once, for the one block that prints it."""
        if force_op:
            return c, True
        if c == b:
            if l == b:
                return b, False
            preserved.append(f"{label}: the store's {_show(l)} is kept (the candidate did not change it)")
            if at is not None:
                kept_at.add(at)
            return l, False
        if l == b:
            return c, True
        if l == c:
            return c, False
        conflicts.append(f"{label}: base {_show(b)}, candidate {_show(c)}, store {_show(l)}")
        return c, False

    def deletable(section, key, fields, b_n, l_n):
        """A DELETE is only safe when the live object still matches the base plan: the
        baseline hash protects edits made after the diff, not before it."""
        changed = [f"{f}: base {_show(b_n[f])}, store {_show(l_n[f])}"
                   for f in fields if b_n[f] != l_n[f]]
        if not changed:
            return
        token = f"{section}:{key}"
        if token in authorised:
            warnings.append(f"{section} {key} is deleted although the store changed it since the base "
                            f"plan ({'; '.join(changed)}); authorised with --delete-changed {token}")
            return
        raise CampaignAdminError(
            f"{section} {key} cannot be deleted: the store changed it since the base plan "
            f"({'; '.join(changed)}). Review those values, then re-run with --delete-changed {token} "
            "to delete it anyway.")

    def merge_prices(label, section, key, b_obj, c_obj, l_obj):
        """The candidate's fixed prices in the additional currencies, one currency at
        a time, for the currencies the candidate prices.

        - The store holds no price in it: the candidate's price is sent. There is
          no store value to keep or to conflict with, and a package or shipping
          method with no price in a currency the campaign offers is left out of
          that currency's carts and listings. When the campaign already offers the
          currency (a gap, not one this change adds), a warning says the store had
          lost it, so the PATCH the operator approves is never a quiet one.
        - The store prices it and the base plan did not fix it (one the plan starts
          to fix): the store's value stands in for the base, so the candidate's
          price is sent whenever it differs.
        - The store prices it and the base fixed it: an ordinary three-way merge,
          conflicts included.

        Returns ({`prices.CODE`: (live, merged)} for each currency to send, the
        merged plan's prices)."""
        b_fix, l_fix = fixed_prices(b_obj), (l_obj or {}).get("prices") or {}
        offered_live = set(live["campaign"].get("additional_currencies") or [])
        changed, merged_fix = {}, {}
        for code, raw in sorted(fixed_prices(c_obj).items()):
            f, c_v, l_v = f"prices.{code}", money(D(raw)), l_fix.get(code)
            if l_v is None:
                if code in offered_live:
                    warnings.append(
                        f"{label}: the store has no {code} price, so the Cart API leaves it out of {code} carts "
                        f"and listings; this change set sets {f} to {c_v}"
                        + (f" (the plan had {money(D(b_fix[code]))})" if code in b_fix and D(b_fix[code]) != D(c_v)
                           else "") + ".")
                changed[f] = (None, c_v)
                merged_fix[code] = c_v
                continue
            b_v = money(D(b_fix[code])) if code in b_fix else l_v
            v, needs = merge(f"{label}.{f}", b_v, c_v, l_v, at=(section, key, f))
            merged_fix[code] = v
            if needs:
                changed[f] = (l_v, v)
        return changed, merged_fix

    def base_fixed(obj):
        return {f"prices.{code}": money(D(v)) for code, v in fixed_prices(obj).items()}

    def live_fixed_n(obj):
        return {f"prices.{code}": v for code, v in (obj.get("prices") or {}).items()}

    def with_prices(obj, merged_fix):
        out = dict(obj)
        out.pop("prices", None)
        if merged_fix:
            out["prices"] = merged_fix
        return out

    # ---- campaign ---------------------------------------------------------- #
    base_c, cand_c = plan_campaign_n(base["campaign"]), plan_campaign_n(cand["campaign"])
    live_c = {k: v for k, v in live["campaign"].items() if k != "id"}
    merged_c, camp_changed = {}, {}
    for f in CAMPAIGN_SCALARS + CAMPAIGN_NULLABLE + CAMPAIGN_CODE_LISTS + ("additional_currencies",):
        v, needs = merge(f"campaign.{f}", base_c.get(f), cand_c.get(f), live_c.get(f),
                         at=("campaign", "campaign", f))
        merged_c[f] = v
        if needs:
            camp_changed[f] = (live_c.get(f), v)
    merged_c["currency"] = currency

    # ---- packages ---------------------------------------------------------- #
    merged_packages, pkg_patches, pkg_posts, pkg_deletes, image_puts = [], [], [], [], {}
    new_pkg_keys = {k for k in cand_pk if k not in base_pk}
    recorded_src = {}
    raw_by_id = {x.get("id"): x for x in snap.get("packages") or []}
    title_of_variant = {x.get("product_variant_id"): x.get("product_variant_name") for x in raw_by_id.values()}
    for key, p in cand_pk.items():
        img = p.get("image") if isinstance(p.get("image"), dict) else None
        src = (img or {}).get("src")
        was_src = _recorded_image_src(man_entry.get(("packages", key)) or {}, base_pk.get(key))
        recorded_src[key] = was_src
        if key not in base_pk:
            merged_packages.append(dict(p))
            pkg_posts.append(key)
            doubled = doubled_variant_warning(p, title_of_variant.get((p.get("product_variant_ids") or [None])[0]))
            if doubled:
                warnings.append(doubled)
            if src:
                image_puts[key] = src
            continue
        bp, lp = base_pk[key], live_by_key.get(("packages", key))
        if (p.get("product_id") != bp.get("product_id")
                or list(p.get("product_variant_ids") or []) != list(bp.get("product_variant_ids") or [])):
            raise CampaignAdminError(
                f"package {key}: product_id and product_variant_ids cannot change on a package that "
                f"exists (base {bp.get('product_id')}/{bp.get('product_variant_ids')}, candidate "
                f"{p.get('product_id')}/{p.get('product_variant_ids')}); give the new variant its own "
                "package key and delete the old one")
        bn, cn = plan_package_n(bp), plan_package_n(p)
        ln = {f: lp.get(f) for f in PACKAGE_DIFF_FIELDS}
        merged_n, changed = {}, {}
        for f in PACKAGE_DIFF_FIELDS:
            v, needs = merge(f"package {key}.{f}", bn[f], cn[f], ln[f],
                             at=("packages", key, f))
            merged_n[f] = v
            if needs:
                changed[f] = (ln[f], v)
        cur_changed, merged_fix = merge_prices(f"package {key}", "packages", key, bp, p, lp)
        changed.update(cur_changed)
        merged_packages.append(with_prices(_apply_package_n(p, merged_n), merged_fix))
        if changed:
            pkg_patches.append((key, changed, merged_n))
        if "name" in changed:
            raw = raw_by_id[lp["id"]]
            old_name = raw.get("name")
            variant = raw.get("product_variant_name") or p.get("variant_title")
            # Create can append the variant, or a prior rename can include it literally.
            had_variant = old_name != ln["name"] or _names_variant(old_name or "", variant)
            if had_variant and not _names_variant(merged_n["name"], variant):
                warnings.append(
                    f"package {key}: the store saves a renamed package exactly as sent and does not append the "
                    f"variant again, so {old_name!r} becomes {merged_n['name']!r}. Put the "
                    "variant in the new name if shoppers should still see it.")
        # Images are diffed by intent: the candidate's src against the src this run
        # recorded, never against the server-built thumbnail the store reads back.
        if src and src != was_src:
            image_puts[key] = src
        elif not src and was_src:
            warnings.append(f"package {key}: the candidate dropped image.src {was_src}; the image on the "
                            "store is left as it is (there is no delete-image route)")
    for key, bp in base_pk.items():
        if key in cand_pk:
            continue
        lp = live_by_key[("packages", key)]
        cur = tuple(f"prices.{code}" for code in sorted(fixed_prices(bp)))
        deletable("packages", key, PACKAGE_DIFF_FIELDS + cur,
                  dict(plan_package_n(bp), **base_fixed(bp)),
                  dict({f: lp.get(f) for f in PACKAGE_DIFF_FIELDS}, **live_fixed_n(lp)))
        pkg_deletes.append((key, bp, lp))

    # ---- shipping ---------------------------------------------------------- #
    merged_shipping, ship_patches, ship_posts, ship_deletes = [], [], [], []
    for key, s in cand_sm.items():
        if key not in base_sm:
            merged_shipping.append(dict(s))
            ship_posts.append(key)
            continue
        bs, ls = base_sm[key], live_by_key.get(("shipping_methods", key))
        if s.get("shipping_method") != bs.get("shipping_method"):
            raise CampaignAdminError(
                f"shipping {key}: the store code cannot change on a campaign shipping method that "
                f"exists (base {bs.get('shipping_method')!r}, candidate {s.get('shipping_method')!r}); "
                "add a method on the new code and delete this one")
        v, needs = merge(f"shipping {key}.price", money(D(bs["price"])), money(D(s["price"])),
                         ls.get("price"), at=("shipping_methods", key, "price"))
        cur_changed, merged_fix = merge_prices(f"shipping {key}", "shipping_methods", key, bs, s, ls)
        merged = with_prices(s, merged_fix)
        merged["price"] = v
        merged_shipping.append(merged)
        changed = dict({"price": (ls.get("price"), v)} if needs else {}, **cur_changed)
        if changed:
            ship_patches.append((key, changed, merged))
    for key, bs in base_sm.items():
        if key in cand_sm:
            continue
        ls = live_by_key[("shipping_methods", key)]
        cur = tuple(f"prices.{code}" for code in sorted(fixed_prices(bs)))
        deletable("shipping_methods", key, ("shipping_method", "price") + cur,
                  dict({"shipping_method": bs.get("shipping_method"), "price": money(D(bs["price"]))},
                       **base_fixed(bs)),
                  dict({"shipping_method": ls.get("shipping_method"), "price": ls.get("price")},
                       **live_fixed_n(ls)))
        ship_deletes.append((key, bs, ls))

    # ---- offers ------------------------------------------------------------ #
    merged_offers, offer_patches, offer_posts, offer_deletes = [], [], [], []
    for key, o in cand_of.items():
        if key not in base_of:
            merged_offers.append(dict(o))
            offer_posts.append(key)
            continue
        bo, lo = base_of[key], live_by_key.get(("offers", key))
        all_pk = lo["condition"]["all_packages"]
        if all_pk and not (man_entry.get(("offers", key)) or {}).get("scope_conversion_pending"):
            raise CampaignAdminError(
                f"offer {key} (id {lo['id']}) is scoped to all_packages on the store; a plan cannot "
                "represent that, so the engine will not update it. Adopt the campaign again with "
                f"--convert-scope {lo['id']} to approve the conversion, or narrow the offer in the "
                "dashboard")
        bn, cn, ln = plan_offer_n(bo), plan_offer_n(o), _live_offer_n(lo, key_of_package)
        merged_n, changed = {}, {}
        for f in OFFER_DIFF_FIELDS:
            # all_packages is the one live value that is never preserved: the plan
            # cannot hold it, so an approved conversion is always a PATCH.
            v, needs = merge(f"offer {key}.{f}", bn[f], cn[f], ln[f],
                             force_op=all_pk and f == "package_keys",
                             at=("offers", key, f))
            merged_n[f] = v
            if needs:
                changed[f] = (ln[f], v)
        merged_offers.append(_apply_offer_n(o, merged_n))
        if changed:
            offer_patches.append((key, changed, merged_offers[-1]))
    for key, bo in base_of.items():
        if key in cand_of:
            continue
        lo = live_by_key[("offers", key)]
        deletable("offers", key, OFFER_DIFF_FIELDS, plan_offer_n(bo),
                  _live_offer_n(lo, key_of_package))
        offer_deletes.append((key, bo, lo))

    # A package an offer still scopes cannot be deleted: the API answers 400 rather
    # than narrowing the offer, so the refusal belongs here, before any write.
    surviving = [lo for (section, k), lo in live_by_key.items() if section == "offers" and k in cand_of]
    for key, _bp, lp in pkg_deletes:
        refs = [f"{lo['id']} ({lo['name']!r})" for lo in surviving
                if lp["id"] in lo["condition"]["package_ids"]]
        if refs:
            raise CampaignAdminError(
                f"package {key} (id {lp['id']}) cannot be deleted while live offer(s) "
                f"{', '.join(sorted(refs))} scope it; the API refuses that delete. Narrow or delete "
                "those offers in their own update first, then delete the package")

    # A package or shipping price PATCH carries the campaign currency only, and the
    # update endpoints leave a currency they are not sent unchanged. Create fills the
    # additional currencies by forex; an update does not, and `recalculate_prices`
    # would overwrite a price someone set by hand, so the engine never sends it and
    # says what it is leaving behind instead.
    live_addl = set(live["campaign"].get("additional_currencies") or [])
    merged_addl = set(merged_c.get("additional_currencies") or [])
    others = sorted(live_addl | merged_addl)
    if others:
        repriced = [(f"package {k}", changed) for k, changed, _n in pkg_patches
                    if {"price", "price_recurring"} & set(changed)]
        repriced += [(f"shipping {k}", changed) for k, changed, _m in ship_patches if "price" in changed]
        kept = live_addl & merged_addl  # a removed currency's prices go; an added one has its own line
        for what, changed in repriced:
            left = [code for code in others if code in kept and f"prices.{code}" not in changed]
            if not left:
                continue
            warnings.append(
                f"{what}: the price op sets {currency} only. This campaign also prices in "
                f"{', '.join(left)}, and the update endpoint leaves a currency it is not sent "
                "unchanged, so those prices stay as they are on the store. Set them under "
                "prices.<code> in the candidate to change them.")
    for code in sorted(live_addl - merged_addl):
        warnings.append(
            f"campaign: removing {code} deletes every {code} price on the campaign's packages and "
            f"shipping methods, including prices set by hand in the dashboard. Adding {code} back later "
            f"fills them by forex from {currency}, not with the prices deleted now.")
    for code in sorted(merged_addl - live_addl):
        unfixed = [p["key"] for p in merged_packages if code not in fixed_prices(p)]
        unfixed += [ship_key(s) for s in merged_shipping if code not in fixed_prices(s)]
        warnings.append(
            f"campaign: adding {code} makes the store fill every package and shipping method's {code} "
            f"price by forex from {currency}"
            + (f"; {', '.join(unfixed)} {'keeps' if len(unfixed) == 1 else 'keep'} that forex price, because "
               f"the candidate gives {'it' if len(unfixed) == 1 else 'them'} no prices.{code}" if unfixed else
               f", then the requests below set the candidate's fixed {code} prices"))

    if conflicts:
        raise CampaignAdminError(
            "conflicting edits: the store changed what you changed:\n  - " + "\n  - ".join(conflicts)
            + "\n  Decide which value wins: set the candidate to the store's value to keep it, or put "
              "the store back to the base value, then re-run diff.")

    # ---- ops, in the order update sends them ------------------------------- #
    ops = []

    def add(method, section, key, path, body, before, after, *, oid=None, depends_on=None,
            body_template=None, package_keys=None):
        op = {"n": len(ops) + 1, "method": method, "section": section, "key": key}
        if oid is not None:
            op["id"] = oid
        op["path"] = path
        op["body"] = body
        if body_template is not None:
            op["body_template"] = body_template
        if package_keys is not None:
            op["package_keys"] = list(package_keys)
        if depends_on is not None:
            op["depends_on"] = depends_on
        op["before"], op["after"] = before, after
        ops.append(op)
        return op

    def item_path(section, oid):
        return f"/api/admin/campaigns/{cid}/{SECTION_ROUTES[section]}/{oid}/"

    def collection_path(section):
        return f"/api/admin/campaigns/{cid}/{SECTION_ROUTES[section]}/"

    def offer_op_bodies(merged_o, changed):
        """(body, body_template, package_keys) for one offer op. When the scope names a
        package this change set creates, the final body cannot exist yet: `body` is
        None, `body_template` is the same body with `<pkg-key>` placeholders for the
        operator to read, and `package_keys` is the ordered scope. The executor (M4)
        builds the real body with offer_body(o, package_ids) once those POSTs have
        answered."""
        keys = merged_o["condition"]["package_keys"]
        deferred = any(k in new_pkg_keys for k in keys)
        ids = ({k: f"<{k}>" for k in keys} if deferred
               else {k: id_by_key[("packages", k)] for k in keys})
        full = offer_body(merged_o, ids)
        if changed is None:
            built = full
        else:
            built = {f: changed[f][1] for f in ("name", "offer_type", "code", "available")
                     if f in changed}
            if {"condition_type", "condition_value", "package_keys"} & set(changed):
                built["condition"] = full["condition"]
            if {"benefit_type", "benefit_value", "price_rounding"} & set(changed):
                # A PATCH MERGES `benefit`: a field the body leaves out keeps the
                # value the store has. offer_body omits `price_rounding` when there
                # is none, which a create may do (no rounding is the API's own
                # default) but an update may not: omitting it would leave the old
                # rounding live while this change set promoted a plan that said it
                # was cleared. A benefit PATCH names it every time, null included.
                built["benefit"] = dict(full["benefit"])
                built["benefit"].setdefault("price_rounding", None)
        return (None, built, keys) if deferred else (built, None, None)

    if camp_changed:
        add("PATCH", "campaign", "campaign", f"/api/admin/campaigns/{cid}/",
            campaign_patch_body(live_c, merged_c),
            {f: v[0] for f, v in camp_changed.items()}, {f: v[1] for f, v in camp_changed.items()},
            oid=cid)

    for key, bo, lo in offer_deletes:
        add("DELETE", "offers", key, item_path("offers", lo["id"]), None,
            _live_offer_n(lo, key_of_package), {}, oid=lo["id"])

    for key, _bp, lp in pkg_deletes:
        add("DELETE", "packages", key, item_path("packages", lp["id"]), None,
            {f: lp.get(f) for f in PACKAGE_DIFF_FIELDS}, {}, oid=lp["id"])
    patch_by_key = {k: (changed, merged_n) for k, changed, merged_n in pkg_patches}
    for key in cand_pk:
        if key not in base_pk:
            continue  # a new package is a POST, below
        pid = id_by_key[("packages", key)]
        if key in patch_by_key:
            changed, merged_n = patch_by_key[key]
            add("PATCH", "packages", key, item_path("packages", pid),
                _with_currency_rows(package_patch_body(live_by_key[("packages", key)],
                                                       _apply_package_n(cand_pk[key], merged_n), currency),
                                    changed),
                {f: v[0] for f, v in changed.items()}, {f: v[1] for f, v in changed.items()}, oid=pid)
        if key in image_puts:
            lp = live_by_key[("packages", key)]
            add("PUT", "packages", key, f"{item_path('packages', pid)}image/",
                image_body(cand_pk[key]),
                {"image": lp.get("image"), "image_src": recorded_src.get(key)},
                {"image_src": image_puts[key]}, oid=pid)
    for key in pkg_posts:
        p = cand_pk[key]
        post = add("POST", "packages", key, collection_path("packages"), package_body(p), {},
                   dict(plan_package_n(p), product_variant_id=(p.get("product_variant_ids") or [None])[0]))
        fixed = prices_patch_body(p)
        if fixed is not None:
            # The create fills every additional currency by forex; this sets the
            # candidate's fixed prices on the package the POST above returns.
            add("PATCH", "packages", key, f"/api/admin/campaigns/{cid}/packages/<{key}>/", fixed, {},
                {f"prices.{r['currency']}": r["price"] for r in fixed["prices"]}, depends_on=post["n"])
        if key in image_puts:
            # No id yet: the route is rebuilt at run time from the id the POST returns.
            add("PUT", "packages", key, f"/api/admin/campaigns/{cid}/packages/<{key}>/image/",
                image_body(p), {"image": None, "image_src": None}, {"image_src": image_puts[key]},
                depends_on=post["n"])

    for key, bs, ls in ship_deletes:
        add("DELETE", "shipping_methods", key, item_path("shipping_methods", ls["id"]), None,
            {"shipping_method": ls.get("shipping_method"), "price": ls.get("price")}, {}, oid=ls["id"])
    for key, changed, merged in ship_patches:
        sid = id_by_key[("shipping_methods", key)]
        add("PATCH", "shipping_methods", key, item_path("shipping_methods", sid),
            _with_currency_rows(shipping_patch_body(live_by_key[("shipping_methods", key)], merged, currency),
                                changed),
            {f: v[0] for f, v in changed.items()}, {f: v[1] for f, v in changed.items()}, oid=sid)
    for key in ship_posts:
        s = cand_sm[key]
        post = add("POST", "shipping_methods", key, collection_path("shipping_methods"),
                   {"shipping_method": s["shipping_method"], "price": s["price"]}, {},
                   {"shipping_method": s["shipping_method"], "price": money(D(s["price"]))})
        fixed = prices_patch_body(s)
        if fixed is not None:
            add("PATCH", "shipping_methods", key, f"/api/admin/campaigns/{cid}/shipping-methods/<{key}>/",
                fixed, {}, {f"prices.{r['currency']}": r["price"] for r in fixed["prices"]},
                depends_on=post["n"])

    for key, changed, merged_o in offer_patches:
        oid = id_by_key[("offers", key)]
        body, template, keys = offer_op_bodies(merged_o, changed)
        add("PATCH", "offers", key, item_path("offers", oid), body,
            {f: v[0] for f, v in changed.items()}, {f: v[1] for f, v in changed.items()},
            oid=oid, body_template=template, package_keys=keys)
    for key in offer_posts:
        o = cand_of[key]
        body, template, keys = offer_op_bodies(o, None)
        add("POST", "offers", key, collection_path("offers"), body, {}, plan_offer_n(o),
            body_template=template, package_keys=keys)

    merged = dict(cand)
    merged["campaign"] = _apply_campaign_n(cand["campaign"], merged_c)
    merged["packages"] = merged_packages
    merged["shipping_methods"] = merged_shipping
    merged["offers"] = merged_offers
    errs = validate_plan(merged)
    if errs:
        raise CampaignAdminError(
            "the merged plan (your edits plus the values preserved from the store) is invalid:\n  - "
            + "\n  - ".join(errs)
            + "\n  A value the store changed collides with one of your edits. Reconcile them in the "
              "candidate and re-run diff.")

    # A valid final state is not enough: every op has to be legal at the moment it is
    # sent. Packages first: two that swap schedules collide halfway through.
    held_terms = {x["id"]: (x["product_variant_id"], live_terms(x)) for x in live["packages"]}
    for op in ops:
        if op["section"] != "packages" or op["method"] == "PUT":
            continue
        if op["method"] == "DELETE":
            held_terms.pop(op["id"], None)
            continue
        body = op["body"]
        if op["method"] == "PATCH" and "interval" not in body:
            continue
        slot = op.get("id", op["key"])  # a package not created yet has no id
        vid = held_terms[slot][0] if op["method"] == "PATCH" else body["product_variant_ids"][0]
        want = (vid, live_terms(body))
        clash = [i for i, v in held_terms.items() if v == want and i != slot]
        if clash:
            raise CampaignAdminError(
                f"package {op['key']}: step {op['n']} would put variant {vid} on the purchase terms "
                f"{terms_label(want[1])}, which package {clash[0]} still holds at that point; the API allows one "
                "package per variant and purchase terms. Put the package that gives those terms up first in "
                "`packages`; to swap two schedules, do 2 updates through a temporary schedule.")
        held_terms[slot] = want

    # Offer names and voucher codes are unique per campaign, so they are walked too.
    held_names = {x["id"]: x["name"] for x in live["offers"]}
    held_codes = {x["id"]: x["code"] for x in live["offers"] if x["code"]}
    unborn = 0
    for op in ops:
        if op["section"] != "offers":
            continue
        if op["method"] == "DELETE":
            held_names.pop(op["id"], None)
            held_codes.pop(op["id"], None)
            continue
        oid = op.get("id")
        if oid is None:
            unborn -= 1
            oid = unborn  # an object that does not exist yet still needs a slot
        sent = op.get("body") or op.get("body_template") or {}
        for field, held, what in (("name", held_names, "name"),
                                  ("code", held_codes, "voucher code")):
            want = sent.get(field)
            if not want:
                if field in sent:
                    # The op names the field and sends nothing for it, which is how a
                    # voucher code is given up (an offer that stops being a voucher
                    # releases its code). From this step on the code is free, so a
                    # later op in the same change set may take it; keeping the old
                    # value held here refused a sequence the API accepts.
                    held.pop(oid, None)
                continue
            clash = sorted(i for i, v in held.items() if v == want and i != oid)
            if clash:
                raise CampaignAdminError(
                    f"offer {op['key']}: step {op['n']} would set the {what} {want!r}, which live offer "
                    f"{clash[0]} still holds at that point; offer names and voucher codes are unique per "
                    "campaign. Do it as 2 updates through a temporary name, or reorder the edits so the "
                    "offer holding it is changed first.")
            held[oid] = want

    return {
        "schema": CHANGE_SET_SCHEMA, "run_id": man.data.get("run_id"),
        "store_slug": base["store_slug"], "campaign_id": cid, "created_at": utcnow(),
        "base_plan_sha256": man.data.get("plan_sha256"),
        "merged_plan_sha256": "", "merged_plan_file": "",
        "baseline_sha256": baseline_sha256(live), "baseline": live,
        "has_deletes": any(o["method"] == "DELETE" for o in ops),
        "warnings": warnings, "preserved": preserved,
        "plan_only": plan_only_differences(base, merged, ops, kept=kept_at),
        "ops": ops, "merged_plan": merged,
    }


def write_change_set(out: Path, cs: dict) -> tuple:
    """`diff` is the only writer of the merged plan: it serialises it once here,
    hashes those exact bytes and writes them, so `update --plan` hashes to
    `merged_plan_sha256` and promotion copies bytes rather than re-serialising."""
    merged_bytes = json_bytes(cs["merged_plan"])
    sha = hashlib.sha256(merged_bytes).hexdigest()
    cs["merged_plan_sha256"] = sha
    cs["merged_plan_file"] = f"campaign-plan.{sha[:8]}.json"
    plan_path = Path(out) / cs["merged_plan_file"]
    atomic_write_bytes(plan_path, merged_bytes)
    cs_path = Path(out) / CHANGE_SET_NAME
    atomic_write_json(cs_path, cs)
    return plan_path, cs_path


def print_change_set(cs: dict) -> None:
    print(f"Change set for campaign {cs['campaign_id']} on store {cs['store_slug']}  "
          f"(run {cs['run_id']})")
    print(f"  base plan     {cs['base_plan_sha256'][:8]}")
    print(f"  merged plan   {cs['merged_plan_file'] or '(not written yet)'}")
    print(f"  baseline      {cs['baseline_sha256'][:8]}")
    if cs["preserved"]:
        print("Kept from the store (the candidate did not touch these):")
        for x in cs["preserved"]:
            print(f"  - {x}")
    if cs.get("plan_only"):
        print("Plan only, nothing sent (the store has no field for these, or is already "
              "at the value):")
        for x in cs["plan_only"]:
            print(f"  - {x}")
    if cs["warnings"]:
        print("Warnings:")
        for x in cs["warnings"]:
            print(f"  - {x}")
    if not cs["ops"]:
        print("No requests: this change set only records values preserved from the store "
              "and differences no request can carry.")
        return
    print(f"Requests update will send, in order ({len(cs['ops'])}"
          + (", including DELETEs" if cs["has_deletes"] else "") + "):")
    for op in cs["ops"]:
        body = op["body"] if op["body"] is not None else op.get("body_template")
        shown = "" if body is None else "  " + json.dumps(body)
        dep = f"  (after step {op['depends_on']})" if op.get("depends_on") else ""
        print(f"  {op['n']:>2}. {op['method']:<6} {op['section']} {op['key']}  {op['path']}{shown}{dep}")
        if op["before"] or op["after"]:
            print(f"      before {json.dumps(op['before'])}  after {json.dumps(op['after'])}")


def update_command(cs: dict, plan_path: Path, manifest_path: Path, cs_path: Path, cs_sha: str) -> str:
    """The exact command that approves this change set."""
    return (f"{PROG} update --plan {plan_path} --manifest {manifest_path} "
            f"--change-set {cs_path} --yes --change-set-sha256 {cs_sha}"
            + (" --allow-delete" if cs["has_deletes"] else ""))


# --------------------------------------------------------------------------- #
# update: gate, journal, execution
# --------------------------------------------------------------------------- #

class ChangeSetNotApplied(CampaignAdminError):
    """A gate, not a failure: nothing was sent, and the operator has something to read
    or a flag to add. `main` turns it into exit 2, the same code the apply gate uses."""


# Everything resume compares on a campaign, and the per-section views it compares.
CAMPAIGN_DIFF_FIELDS = (CAMPAIGN_SCALARS + CAMPAIGN_NULLABLE + CAMPAIGN_CODE_LISTS
                        + ("additional_currencies",))
RESUME_PACKAGE_FIELDS = PACKAGE_DIFF_FIELDS + ("product_variant_id", "image")


def check_change_set(man: Manifest, base: dict, base_sha: str, plan: dict, plan_sha: str,
                     cs: dict, *, resume: bool = False) -> None:
    """Bind a change set to this run before anything is sent: it was written for this
    run, this store and this campaign, against the canonical plan that is on disk now,
    and every op names an object this run owns on the exact route for it. Raises
    `ChangeSetNotApplied`, so a refusal here is exit 2 and nothing went out."""
    if cs.get("schema") != CHANGE_SET_SCHEMA:
        raise ChangeSetNotApplied(
            f"this change set is schema {cs.get('schema')!r} and this engine writes schema "
            f"{CHANGE_SET_SCHEMA}; re-run diff to write it again")
    camp = man.data.get("campaign") or {}
    cid = camp.get("id")
    for what, got, want in (("run_id", cs.get("run_id"), man.data.get("run_id")),
                            ("store_slug", cs.get("store_slug"), man.data.get("store_slug")),
                            ("campaign_id", cs.get("campaign_id"), cid)):
        if got != want:
            raise ChangeSetNotApplied(
                f"this change set names {what} {got!r} and this run's manifest names {want!r}; a "
                "change set belongs to the one run and the one campaign it was written for")
    if plan.get("store_slug") != man.data.get("store_slug"):
        raise ChangeSetNotApplied(
            f"the plan passed with --plan names store {plan.get('store_slug')!r}, not "
            f"{man.data.get('store_slug')!r} as this run's manifest does")
    if cs.get("base_plan_sha256") != man.data.get("plan_sha256"):
        if cs.get("merged_plan_sha256") == man.data.get("plan_sha256"):
            raise ChangeSetNotApplied(
                "this change set has already been applied: its merged plan is this run's canonical "
                "plan. Run diff again for the next change.")
        raise ChangeSetNotApplied(
            f"this change set was written against plan {str(cs.get('base_plan_sha256'))[:8]} and this "
            f"run is on plan {str(man.data.get('plan_sha256'))[:8]}; the run moved on after the diff. "
            "Re-run diff and review the new change set.")
    if cs.get("base_plan_sha256") != base_sha:
        raise ChangeSetNotApplied(
            f"{PLAN_NAME} in the run directory hashes to {base_sha[:8]}, not the "
            f"{str(cs.get('base_plan_sha256'))[:8]} this change set was written against; the canonical "
            "plan has been edited in place. Restore it (the archives in this directory are byte "
            "copies) and re-run diff.")

    active, deleting, base_keys = {}, {}, {}
    for section in SECTION_ROUTES:
        for e in man.data.get(section) or []:
            if e.get("id") is None:
                continue
            if e.get("status") == "created":
                active[(section, e.get("key"))] = e["id"]
            elif e.get("status") == "deleting":
                deleting[(section, e.get("key"))] = e["id"]
    base_keys["packages"] = {p.get("key") for p in base.get("packages") or []}
    base_keys["shipping_methods"] = {ship_key(s) for s in base.get("shipping_methods") or []}
    base_keys["offers"] = {o.get("key") for o in base.get("offers") or []}
    removed_by_op = {x.get("op"): x for x in man.data.get("removed") or []}
    by_n = {o.get("n"): o for o in cs.get("ops") or []}
    # On a resume or a settle the journal says which ops have already landed. A POST
    # that landed owns an object in the active section from that moment, so without
    # the journal the duplicate checks below would reject the very op that created it.
    journal = {x.get("n"): x for x in man.data.get("ops") or []} if resume else {}

    for n, op in enumerate(cs.get("ops") or [], 1):
        if op.get("n") != n:
            raise ChangeSetNotApplied(
                f"change set op {op.get('n')!r} is out of step: ops are numbered from 1 in the order "
                "update sends them")
        method, section, key = op.get("method"), op.get("section"), op.get("key")
        if method not in ("PATCH", "POST", "PUT", "DELETE"):
            raise ChangeSetNotApplied(f"op {n}: {method!r} is not a method this engine sends")
        if section == "campaign":
            if method != "PATCH" or key != "campaign" or op.get("id") != cid:
                raise ChangeSetNotApplied(
                    f"op {n}: the campaign section takes one PATCH on campaign {cid}, not "
                    f"{method} {key!r} id {op.get('id')!r}")
            want = f"/api/admin/campaigns/{cid}/"
        elif section not in SECTION_ROUTES:
            raise ChangeSetNotApplied(f"op {n}: {section!r} is not a section of a campaign")
        elif method == "POST":
            if "id" in op:
                raise ChangeSetNotApplied(
                    f"op {n}: a POST creates the object, so it cannot name id {op.get('id')!r}")
            jstat = (journal.get(n) or {}).get("status")
            if jstat == "done":
                # This POST already created its object in the update being resumed or
                # settled: the object is this run's now, and the journal says which id
                # it got.
                created, got = active.get((section, key)), (journal.get(n) or {}).get("id")
                if created is None or (got is not None and created != got):
                    raise ChangeSetNotApplied(
                        f"op {n}: the journal records this POST as done with id {got!r}, and the "
                        f"manifest does not own {section} {key} under that id; the manifest and "
                        "the change set are out of step")
            elif jstat == "in_flight" and (section, key) in active:
                # A manifest written by an engine that saved the ownership and the
                # completed op separately, interrupted between the two. The object is
                # this run's and the op is the one that made it, so this is a POST to
                # finish, not a duplicate to refuse: `_resolve_in_flight` reads the
                # object back in full before it trusts it.
                pass
            elif (section, key) in active:
                raise ChangeSetNotApplied(
                    f"op {n}: {section} {key} is already an object this run owns (id "
                    f"{active[(section, key)]}); a POST would duplicate it")
            elif key in base_keys[section]:
                raise ChangeSetNotApplied(
                    f"op {n}: {section} {key} is in the canonical plan already; a POST would "
                    "duplicate it")
            want = f"/api/admin/campaigns/{cid}/{SECTION_ROUTES[section]}/"
        elif method in ("PUT", "PATCH") and op.get("depends_on"):
            if "id" in op:
                raise ChangeSetNotApplied(
                    f"op {n}: this {method} waits for the POST in step {op['depends_on']}, so it cannot "
                    f"name id {op.get('id')!r}; its route is built from the id that POST returns")
            if method == "PUT" and section != "packages":
                raise ChangeSetNotApplied(f"op {n}: only a package takes an image PUT")
            dep = by_n.get(op["depends_on"])
            if (dep is None or dep.get("method") != "POST" or dep.get("section") != section
                    or dep.get("key") != key or dep.get("n") >= n):
                raise ChangeSetNotApplied(
                    f"op {n}: depends_on {op['depends_on']} is not an earlier POST of {section} "
                    f"{key} in this change set")
            want = f"/api/admin/campaigns/{cid}/{SECTION_ROUTES[section]}/<{key}>/" + (
                "image/" if method == "PUT" else "")
        else:
            oid, owned = op.get("id"), active.get((section, key))
            if owned is None and resume and method == "DELETE":
                # A DELETE caught in flight left its entry `deleting`, and one this run
                # already journalled `done` left no entry at all: its receipt in
                # removed[] is matched by op number.
                owned = deleting.get((section, key))
            if owned is None and resume and method == "DELETE":
                rec = removed_by_op.get(n) or {}
                if rec.get("section") == section and rec.get("key") == key:
                    owned = rec.get("id")
            if oid is None or owned is None or oid != owned:
                raise ChangeSetNotApplied(
                    f"op {n}: {method} names {section} {key} id {oid!r}, which is not an object this "
                    "run owns" + (f"; the manifest records id {owned}" if owned is not None else ""))
            want = f"/api/admin/campaigns/{cid}/{SECTION_ROUTES[section]}/{oid}/"
            if method == "PUT":
                want += "image/"
        if op.get("path") != want:
            raise ChangeSetNotApplied(
                f"op {n}: path {op.get('path')!r} is not the route for {method} {section} {key} on "
                f"campaign {cid} ({want})")

    if cs.get("merged_plan") != plan:
        raise ChangeSetNotApplied(
            "the merged plan inside the change set is not the plan passed with --plan; pass the file "
            f"diff wrote ({cs.get('merged_plan_file')}) and nothing else")
    if plan_sha != cs.get("merged_plan_sha256"):
        raise ChangeSetNotApplied(
            f"--plan hashes to {plan_sha[:8]}, not the {str(cs.get('merged_plan_sha256'))[:8]} this "
            "change set names; diff is the only writer of that file")


def _set_entry(man: Manifest, section: str, key: str, **fields) -> dict:
    """`Manifest.mark` without the save, for the few places that have to make several
    changes land as one write."""
    e = man.entry(section, key)
    if e is None:
        e = {"key": key}
        man.data[section].append(e)
    e.update(fields)
    return e


def _set_op(man: Manifest, n, status: str, **fields) -> None:
    for x in man.data.get("ops") or []:
        if x.get("n") == n:
            x["status"] = status
            x.update(fields)


def _save_op(man: Manifest, n, status: str, **fields) -> None:
    """One op's state, durably. Saved as `in_flight` before its request goes out, so a
    lost response is never mistaken for an op that was never attempted.

    This is also the one write that commits an op as `done`, and everything the op
    changed about the manifest is mutated in memory before it: `_set_entry`,
    `_set_op` and `_remove_entry` never save on their own, so an object this run now
    owns and the op that produced it land in the same file or in neither of them. An
    interruption between the two would leave a POST's object `created` with the op
    still `in_flight`, which both `--resume` and `--settle` used to read as a
    duplicate."""
    _set_op(man, n, status, **fields)
    man.save()


def _start_update(man: Manifest, cs: dict, cs_sha: str) -> None:
    """The journal, before the first write: what this update is and every op queued."""
    man.data["active_update"] = {"change_set_sha256": cs_sha,
                                 "merged_plan_sha256": cs.get("merged_plan_sha256"),
                                 "started_at": utcnow()}
    man.data["ops"] = [{"n": o["n"], "method": o["method"], "section": o["section"],
                        "key": o["key"], "status": "queued"} for o in cs.get("ops") or []]
    man.save()


def _remove_entry(man: Manifest, section: str, key: str, n) -> None:
    """A deleted object's entry leaves the active section and becomes a receipt in
    `removed[]`, so the section only ever holds what is on the campaign. In memory
    only: the caller commits it with the op that did the deleting."""
    kept, rec = [], None
    for e in man.data.get(section) or []:
        if e.get("key") == key and rec is None:
            rec = dict(e, section=section, status="deleted", op=n, removed_at=utcnow())
        else:
            kept.append(e)
    man.data[section] = kept
    if rec is not None:
        man.data.setdefault("removed", []).append(rec)


def _op_route(op: dict, cid, package_ids: dict, man_entry=None) -> str:
    """The path one op goes to. A PUT or a prices PATCH on an object created in the
    same change set has no id when the operator reviews it, so its route is rebuilt
    from the id its POST returned (journalled in the manifest entry)."""
    if op.get("depends_on"):
        if op["section"] == "packages":
            oid = (package_ids or {}).get(op["key"])
        else:
            oid = (man_entry or {}).get("id")
        if oid is None:
            raise CampaignAdminError(
                f"op {op['n']}: {op['section']} {op['key']} has no id yet, so there is no route to "
                f"{op['method']} to; step {op['depends_on']} has to create it first")
        route = f"/api/admin/campaigns/{cid}/{SECTION_ROUTES[op['section']]}/{oid}/"
        return route + "image/" if op["method"] == "PUT" else route
    return op["path"]


def _op_body(op: dict, plan: dict, package_ids: dict):
    """The body one op sends. `body: null` on an offer op means its scope names a
    package this change set creates, so the real body cannot exist until that POST
    has answered: it is built here from the merged plan and the ids in hand. A null
    body is never sent."""
    if op["method"] == "DELETE":
        return None
    if op.get("body") is not None:
        return op["body"]
    if op["section"] != "offers":
        raise CampaignAdminError(f"op {op['n']}: {op['method']} {op['section']} carries no body")
    o = next((x for x in plan.get("offers") or [] if x.get("key") == op["key"]), None)
    if o is None:
        raise CampaignAdminError(f"op {op['n']}: offer {op['key']} is not in the merged plan")
    keys = list(op.get("package_keys") or o["condition"]["package_keys"])
    missing = [k for k in keys if package_ids.get(k) is None]
    if missing:
        raise CampaignAdminError(
            f"op {op['n']}: offer {op['key']} is scoped to package key(s) {missing} that have no id "
            "yet; their POSTs come first in this change set")
    full = offer_body(o, {k: package_ids[k] for k in keys})
    tmpl = op.get("body_template")
    if op["method"] == "PATCH" and isinstance(tmpl, dict):
        # Send exactly the fields the operator reviewed, with the scope's ids filled
        # in. `condition` is the only one that holds ids; `benefit` goes as reviewed,
        # because rebuilding it from the plan would drop an explicit
        # `price_rounding: null` the way offer_body does and the PATCH's merge would
        # leave the old rounding live.
        return {f: (full[f] if f == "condition" else v) for f, v in tmpl.items()}
    return full


def _refresh_identity(man: Manifest, op: dict, resp: dict, package_ids=None) -> None:
    """The entry's identity and recorded mutable fields, from the response to its own
    op: a POST is what creates the entry, a PATCH refreshes what it changed. In memory
    only, so the caller's `_save_op(..., "done")` writes the ownership and the
    completed op as one file."""
    section, key, method = op["section"], op["key"], op["method"]
    if section == "campaign":
        if resp.get("name") is not None:
            _set_entry(man, "campaign", "campaign", name=resp.get("name"))
        return
    if method == "POST":
        fields = {"status": "created", "id": resp.get("id"), "intent": None}
        if section == "packages":
            fields.update(name=resp.get("name"), product_variant_id=resp.get("product_variant_id"),
                          image_at_create=resp.get("image"))
        elif section == "shipping_methods":
            fields.update(shipping_method=resp.get("shipping_method"))
        else:
            fields.update(name=resp.get("name"), code=resp.get("code"))
        _set_entry(man, section, key, **fields)
        if section == "packages" and package_ids is not None:
            package_ids[key] = resp.get("id")
        return
    fields, e = {}, man.entry(section, key) or {}
    if section in ("packages", "offers") and resp.get("name") is not None:
        fields["name"] = resp.get("name")
    if section == "shipping_methods" and resp.get("shipping_method") is not None:
        fields["shipping_method"] = resp.get("shipping_method")
    if section == "offers" and "code" in e:
        fields["code"] = resp.get("code")
    if fields:
        _set_entry(man, section, key, **fields)


def _run_op(client: Client, man: Manifest, plan: dict, op: dict, package_ids: dict, cid,
            img_state: dict) -> None:
    """One request from the change set, journalled `in_flight` and durably saved before
    it goes out and `done` once the response is in.

    Every op kind commits in ONE manifest save: whatever the response says about the
    object (a POST's id, a refreshed name, a deleted entry moving to `removed[]`, an
    image receipt) is mutated in memory and written together with the op's `done`.
    Two saves would leave a window where the manifest owns the object and the op is
    still `in_flight`, which recovery would have to read as a duplicate."""
    section, key, method, n = op["section"], op["key"], op["method"], op["n"]
    path = _op_route(op, cid, package_ids, man.entry(section, key) if section != "campaign" else None)

    if method == "PUT":
        p = next((x for x in plan.get("packages") or [] if x.get("key") == key), None)
        e = man.entry("packages", key)
        if p is None or e is None or e.get("id") is None:
            raise CampaignAdminError(
                f"op {n}: package {key} is not an object this run owns, so its image cannot be set")
        # `set` is terminal in the shared image handler, so an approved re-send starts
        # that package's image over.
        _set_entry(man, "packages", key, image_status="pending")
        _save_op(man, n, "in_flight")
        _put_image(client, man, cid, p, e, img_state, done_op=n)
        if (man.entry("packages", key) or {}).get("image_status") == "pending":
            raise CampaignAdminError(
                "the package image endpoint gave no answer: " + "; ".join(img_state["failures"])
                + f"\n  Op {n} is left in flight and the image may or may not have landed. Re-run "
                "the same update with --resume.")
        # A terminal state the handler reached on an earlier attempt returns without
        # writing anything, so the op is closed here instead.
        _save_op(man, n, "done")
        return

    if method == "DELETE":
        _set_entry(man, section, key, status="deleting")
        _save_op(man, n, "in_flight")
        status, body = client.request("DELETE", path)
        if status not in (200, 202, 204, 404):
            raise CampaignAdminError(
                f"op {n}: DELETE {path} returned {status}: {_short(body)}; the entry is left "
                "`deleting`. Re-run the same update with --resume, or close the update with "
                "--settle." + auth_hint(status, "DELETE", path))
        _remove_entry(man, section, key, n)
        _save_op(man, n, "done")
        print(f"deleted {section} {key}")
        return

    body = _op_body(op, plan, package_ids)
    _save_op(man, n, "in_flight")
    status, resp = client.request(method, path, body)
    if isinstance(resp, list) and len(resp) == 1 and isinstance(resp[0], dict):
        resp = resp[0]  # package create answers with a one-element list
    if status not in (200, 201) or not isinstance(resp, dict):
        raise CampaignAdminError(
            f"op {n}: {method} {path} returned {status}: {_short(resp)}; nothing after it was sent. "
            "Re-run the same update with --resume once the cause is fixed, or close the update with "
            "--settle." + auth_hint(status, method, path))
    _refresh_identity(man, op, resp, package_ids)
    _save_op(man, n, "done", **({"id": resp.get("id")} if method == "POST" else {}))
    if method == "POST":
        print(f"created {section} {key} id {resp.get('id')}")
    else:
        print(f"updated {section} {key}")


def _refresh_entries(man: Manifest, snap: dict, currency: str, patched: set) -> None:
    """Every active entry's recorded mutable fields, from the final live read: values
    this update preserved from the store included, so a later diff, verify or teardown
    compares against what is live rather than against what the plan used to say."""
    live = {s: {x.get("id"): x for x in snap.get(s) or []} for s in SECTION_ROUTES}
    lc = snap.get("campaign") or {}
    camp = man.data.get("campaign") or {}
    if lc.get("name") is not None:
        camp["name"] = lc.get("name")
    for section, fields in (("packages", ("name",)),
                            ("shipping_methods", ("shipping_method", "price")),
                            ("offers", ("name", "code"))):
        for e in man.data.get(section) or []:
            if e.get("status") != "created" or e.get("id") is None:
                continue
            x = live[section].get(e["id"])
            if x is None:
                continue
            for f in fields:
                if f == "price":
                    # Only entries that already record a price keep one (adopt writes it,
                    # apply does not); a refresh never adds a field the run did not have.
                    v = _money_or_none(_price_in(x, currency))
                    if "price" in e and v is not None:
                        e["price"] = v
                elif f == "code" and "code" not in e:
                    continue
                elif x.get(f) is not None or f in e:
                    e[f] = x.get(f)
            if section == "offers" and e.get("scope_conversion_pending") \
                    and (section, e.get("key")) in patched \
                    and not (x.get("condition") or {}).get("all_packages"):
                # The approved conversion landed: the offer is pinned to package ids now.
                e.pop("scope_conversion_pending", None)
    man.save()


# --------------------------------------------------------------------------- #
# promotion: the merged plan becomes the run's canonical plan, in 4 steps
# --------------------------------------------------------------------------- #

def archive_bytes(src, dest, expect_sha: str) -> None:
    """Copy `src` onto `dest` byte for byte, with both ends proved against
    `expect_sha`. Plan files are never re-serialised on the way: the bytes the
    operator reviewed are the bytes that land, so a merged plan re-indented by hand
    keeps its own formatting."""
    src, dest = Path(src), Path(dest)
    data = src.read_bytes()
    got = hashlib.sha256(data).hexdigest()
    if got != expect_sha:
        raise CampaignAdminError(
            f"{src} hashes to {got[:8]}, not the {expect_sha[:8]} this run recorded; refusing to copy "
            f"it onto {dest}")
    if _same_file(src, dest):
        return
    atomic_write_bytes(dest, data)
    landed = sha256_file(dest)
    if landed != expect_sha:  # pragma: no cover - a filesystem that changed the bytes
        raise CampaignAdminError(f"{dest} hashes to {landed[:8]} after the copy, not {expect_sha[:8]}")


def finish_promotion(man: Manifest, plan_path) -> bool:
    """Steps 3 and 4 of a promotion: copy the merged archive's bytes onto the canonical
    plan and write the manifest without `pending_promotion` or `active_update`. Safe to
    run again at any point, which is what makes an interrupted promotion recoverable.
    Returns True when it finished one."""
    pending = man.data.get("pending_promotion")
    if not pending:
        return False
    plan_path = Path(plan_path)
    src = plan_path.parent / str(pending.get("archived"))
    if not src.exists():
        raise CampaignAdminError(
            f"this run's plan promotion was interrupted and the merged plan it promotes to ({src}) is "
            "gone. Restore that file (the change set names it in merged_plan_file) and run the command "
            "again.")
    archive_bytes(src, plan_path, pending["sha256"])
    man.data.pop("pending_promotion", None)
    man.data.pop("active_update", None)
    man.data.pop("ops", None)
    man.data["promoted_at"] = utcnow()
    man.save()
    return True


def promote_plan(man: Manifest, plan_path, merged_archive, new_sha: str, *, history=None) -> None:
    """The merged plan becomes this run's canonical plan, in 4 steps that can each be
    interrupted without losing the run: 1 the old canonical plan is archived byte for
    byte, 2 the manifest commits to the new hash with a `history[]` entry and a
    `pending_promotion` naming the bytes to copy, 3 those bytes land on
    `campaign-plan.json`, 4 the manifest drops `pending_promotion` and
    `active_update`. Neither the archive nor the file the operator passed is consumed
    or moved."""
    plan_path, merged_archive = Path(plan_path), Path(merged_archive)
    old_sha = man.data.get("plan_sha256")
    archived = f"campaign-plan.{str(old_sha)[:8]}.json"
    if plan_path.exists():
        archive_bytes(plan_path, plan_path.parent / archived, old_sha)
    entry = dict(history or {})
    entry.setdefault("at", utcnow())
    entry["from_plan_sha256"] = old_sha
    entry["to_plan_sha256"] = new_sha
    entry["archived"] = archived
    man.data["plan_sha256"] = new_sha
    man.data.setdefault("history", []).append(entry)
    man.data["pending_promotion"] = {"archived": merged_archive.name, "sha256": new_sha}
    man.save()
    finish_promotion(man, plan_path)


def open_run(plan_arg, manifest_arg, *, allow_active_update: bool = False, guard: bool = True,
             need_plan: bool = True, allow_pending_edit: bool = False) -> tuple:
    """The one way a command opens a run directory: guard the manifest path, load the
    manifest, finish a promotion a crash interrupted, and only then read the plan and
    its hash in ONE read. Recovery can rewrite the canonical plan, so nothing may parse
    a plan before this has run. Returns (manifest, plan, plan_sha256, plan path).

    An update in flight and an unfinished in-place edit both mean the plan on disk and
    the store are mid-move, so a command that reads a run refuses both unless it is the
    one that can finish them. `edit` and `teardown` carry on with a journalled edit
    (they read its receipt); `verify` and `apply --resume` refuse in their own words."""
    manifest_path = guard_manifest_path(manifest_arg) if guard else Path(manifest_arg)
    man = Manifest.load(manifest_path)
    check_origin_binding(man.data, "manifest")
    canonical = run_dir_for(manifest_path) / PLAN_NAME
    finish_promotion(man, canonical)
    if man.data.get("active_update") and not allow_active_update:
        raise CampaignAdminError(ACTIVE_UPDATE_MSG)
    if man.data.get("pending_edit") and not allow_pending_edit:
        raise CampaignAdminError(PENDING_EDIT_MSG + " then run this command again.")
    if not need_plan:
        return man, None, None, canonical
    plan_path = Path(plan_arg).expanduser() if plan_arg else canonical
    plan, sha = load_json_and_hash(plan_path)
    return man, plan, sha, plan_path


# --------------------------------------------------------------------------- #
# update: resume and settle
# --------------------------------------------------------------------------- #

def _resume_view(section: str, obj: dict, key_of_package=None) -> dict:
    """One object in the field space the change set's `before` and `after` speak."""
    if section == "campaign":
        return {f: obj.get(f) for f in CAMPAIGN_DIFF_FIELDS}
    other = {f"prices.{code}": v for code, v in (obj.get("prices") or {}).items()}
    if section == "packages":
        return dict({f: obj.get(f) for f in RESUME_PACKAGE_FIELDS}, **other)
    if section == "shipping_methods":
        return dict({f: obj.get(f) for f in ("shipping_method", "price")}, **other)
    return _live_offer_n(obj, key_of_package)


def _derived_after(op: dict) -> dict:
    """The fields of `_resume_view` an op leaves behind without naming them in its
    `after`, so expected state and live state are built in one field space.

    An op's `after` speaks the plan's field space, and `all_packages` is the one value
    the offer view compares that no plan field holds, so no op field can carry it. It
    is derived from the op instead: every offer op that sends a `condition` (a POST, or
    a PATCH whose `after` names `package_keys`) pins the offer to package ids, and
    `offer_body` says `all_packages: false` in that condition, so false is what the op
    lands. Leaving it out of a completed POST's expected state hid a dashboard
    expansion of a newly created offer from the read-back; carrying the baseline's
    `true` over a completed conversion made resume reject its own PATCH.
    """
    if op.get("section") != "offers":
        return {}
    if op["method"] == "POST" or (op["method"] == "PATCH"
                                  and "package_keys" in (op.get("after") or {})):
        return {"all_packages": False}
    return {}


def _key_map(man: Manifest) -> dict:
    """(section, live id) -> manifest key, for everything this run owns now plus the
    receipts of what it has deleted (the change set's baseline still names those)."""
    out = {}
    for section in SECTION_ROUTES:
        for e in man.data.get(section) or []:
            if e.get("id") is not None:
                out[(section, e["id"])] = e.get("key")
    for rec in man.data.get("removed") or []:
        if rec.get("id") is not None:
            out[(rec.get("section"), rec["id"])] = rec.get("key")
    return out


def _package_keys_for(norm: dict, key_by_id: dict) -> dict:
    """package id -> key for every live package, so an offer's scope reads in plan
    space even when one of its packages is not (yet) ours."""
    out = {pid: key for (section, pid), key in key_by_id.items() if section == "packages"}
    for x in norm.get("packages") or []:
        out.setdefault(x["id"], f"<unowned {x['id']}>")
    return out


def _one_live(section: str, obj: dict, currency: str, plan: dict, kop: dict) -> dict:
    """A single live object normalised into plan space, for a full read-back."""
    snap = {"campaign": {}, "packages": [], "shipping_methods": [], "offers": []}
    snap[section] = [obj]
    norm = normalize_snapshot(snap, currency, None, plan)
    return _resume_view(section, norm[section][0], kop)


def _resolve_in_flight(client: Client, man: Manifest, plan: dict, cs: dict, snap: dict,
                       norm: dict, currency: str, cid, journal: dict, settling: bool = False) -> None:
    """Every op left `in_flight` by an interruption, decided by reading the store: it
    landed with its response lost (mark it done), or it never went out (leave it to be
    sent). Anything in between refuses and names the object and the field, because no
    engine can tell a half-applied write from a dashboard edit."""
    live_raw = {s: {x.get("id"): x for x in snap.get(s) or []} for s in SECTION_ROUTES}
    for op in cs.get("ops") or []:
        if (journal.get(op["n"]) or {}).get("status") != "in_flight":
            continue
        section, key, method, n = op["section"], op["key"], op["method"], op["n"]
        kop = _package_keys_for(norm, _key_map(man))
        if method == "POST":
            e = man.entry(section, key) or {}
            if e.get("status") == "created" and e.get("id") is not None:
                # The manifest already owns what this POST creates: a run that saved
                # the ownership and the completed op separately was interrupted
                # between the two. The entry names the only candidate, and it is read
                # back in full below exactly like one found by identity.
                cands = [{"id": e["id"]}]
            else:
                cands = find_pending_candidates(client, man, plan, section, key)
            if not cands:
                continue  # never left, or never landed: the op is sent below
            if len(cands) > 1:
                raise CampaignAdminError(
                    f"op {n}: {section} {key} matches {len(cands)} objects on the campaign "
                    f"({[c.get('id') for c in cands]}); this engine never guesses which one it "
                    "created. Remove the duplicates in the dashboard, then resume.")
            full = client.get_ok(f"/api/admin/campaigns/{cid}/{SECTION_ROUTES[section]}/"
                                 f"{cands[0]['id']}/")
            got = _one_live(section, full, currency, plan, kop)
            want = dict(op["after"])
            diffs = [f"{f}: the store has {_show(got.get(f))}, this op would have created "
                     f"{_show(v)}" for f, v in want.items() if got.get(f) != v]
            if diffs:
                raise CampaignAdminError(
                    f"op {n}: {section} {key} was not created by this run: {section[:-1]} "
                    f"{full.get('id')} answers to the same identity but holds different values "
                    f"({'; '.join(diffs)}). It is not ours to claim, and neither --resume nor --settle "
                    "can go past it. Remove it in the dashboard, then run the same command again.")
            # One save: ownership and the completed op land together or not at all.
            fields = {"status": "created", "id": full.get("id"), "intent": None, "reconciled": True}
            if section == "packages":
                fields.update(name=full.get("name"),
                              product_variant_id=full.get("product_variant_id"))
            elif section == "shipping_methods":
                fields.update(shipping_method=full.get("shipping_method"))
            else:
                fields.update(name=full.get("name"), code=full.get("code"))
            _set_entry(man, section, key, **fields)
            _set_op(man, n, "done", id=full.get("id"))
            journal[n]["status"] = "done"
            man.save()
            continue

        if method == "DELETE":
            x = live_raw[section].get(op.get("id"))
            if x is None:
                _remove_entry(man, section, key, n)
                _save_op(man, n, "done")
                journal[n]["status"] = "done"
                continue
            if settling:
                # Still on the campaign, so the DELETE did not land. Settle records it
                # as not applied whatever else happened to the object; only a resume,
                # which would send the DELETE, has to care that it changed.
                continue
            got = _resume_view(section, next(o for o in norm[section] if o["id"] == op["id"]), kop)
            diffs = [f for f, v in (op.get("before") or {}).items() if got.get(f) != v]
            if diffs:
                raise CampaignAdminError(
                    f"op {n}: {section} {key} (id {op['id']}) is still on the campaign and no longer "
                    f"matches what the diff showed ({', '.join(diffs)}); it was changed while this "
                    "update was not running. Review it, then close this update with update --settle.")
            continue

        if method == "PUT":
            e = man.entry("packages", key) or {}
            x = live_raw["packages"].get(op.get("id") or e.get("id"))
            if x is None:
                continue
            if op.get("depends_on") and e.get("image_status") != "set":
                # The package was created by this same change set, so `before.image`
                # was null when the operator reviewed the op and the create attached
                # the catalogue image by itself: the live thumbnail says nothing about
                # whether this PUT went out. A PUT replaces the image, so it is sent
                # again rather than recording the catalogue image as the override.
                continue
            if (x.get("image") or None) == (op.get("before") or {}).get("image"):
                continue  # the PUT never landed: it is re-sent below
            # It landed, or the image was changed outside this run. Either way the live
            # URL is the receipt and nothing is overwritten.
            _set_entry(man, "packages", key, image_status="set", image=x.get("image"),
                       image_src=(op.get("after") or {}).get("image_src"), image_intent=None,
                       image_error=None)
            _set_op(man, n, "done")
            journal[n]["status"] = "done"
            man.save()
            continue

        # PATCH: every field it sends is either still at `before` or already at `after`.
        if section == "campaign":
            obj = norm["campaign"]
        else:
            # A prices PATCH on an object this change set created names no id; the
            # POST it depends on journalled it in the manifest entry.
            oid = op.get("id") if not op.get("depends_on") else (man.entry(section, key) or {}).get("id")
            obj = next((o for o in norm[section] if o["id"] == oid), None)
            if obj is None:
                continue
        got = _resume_view(section, obj, kop)
        before, after = op.get("before") or {}, op.get("after") or {}
        if all(got.get(f) == v for f, v in after.items()):
            _set_op(man, n, "done")
            journal[n]["status"] = "done"
            man.save()
            continue
        if all(got.get(f) == v for f, v in before.items()):
            continue
        detail = "; ".join(f"{f}: the store has {_show(got.get(f))}, before was {_show(before.get(f))}, "
                           f"after is {_show(v)}" for f, v in after.items() if got.get(f) != v)
        raise CampaignAdminError(
            f"op {n}: {section} {key} is at neither the value before this update nor the value after "
            f"it ({detail}); it was changed while the update was not running. Put it back to one of "
            "them in the dashboard, then run --resume or --settle again; neither can tell a "
            "half-applied write from a dashboard edit.")


def _resume_check(man: Manifest, cs: dict, norm: dict, journal: dict) -> None:
    """The whole live snapshot against the state this interrupted update left: the
    reviewed baseline with the `after` of every op journalled `done`, plus whatever
    else those ops determine (`_derived_after`). A `queued` op was never sent, so its
    fields are still at `before`; anything else that differs is a dashboard edit made
    during the interruption, and it refuses by name."""
    key_by_id = _key_map(man)
    kop = _package_keys_for(norm, key_by_id)
    baseline = cs.get("baseline") or {}
    exp = {("campaign", "campaign"): _resume_view("campaign", baseline.get("campaign") or {})}
    for section in SECTION_ROUTES:
        for obj in baseline.get(section) or []:
            k = key_by_id.get((section, obj.get("id")))
            if k is None:
                raise CampaignAdminError(
                    f"the change set's baseline names {section} {obj.get('id')}, which this run does "
                    "not own; the run directory and the change set are out of step")
            exp[(section, k)] = _resume_view(section, obj, kop)
    skip = set()
    for op in cs.get("ops") or []:
        if (journal.get(op["n"]) or {}).get("status") != "done":
            continue
        at = (op["section"], op["key"])
        if op["method"] == "DELETE":
            exp.pop(at, None)
        elif op["method"] == "POST":
            exp[at] = dict(op.get("after") or {}, **_derived_after(op))
            if op["section"] == "packages":
                skip.add((at, "image"))
        elif op["method"] == "PUT":
            # The store builds the thumbnail, so its value after a PUT is not knowable.
            skip.add((at, "image"))
        else:
            at_exp = exp.setdefault(at, {})
            at_exp.update(op.get("after") or {})
            at_exp.update(_derived_after(op))
            if op["section"] == "campaign" and "additional_currencies" in (op.get("after") or {}):
                # Removing a currency deletes its prices on every package and shipping
                # method; the store's forex price in an added one is not knowable, and
                # a later prices PATCH of this change set names what it sets.
                kept = set(op["after"]["additional_currencies"] or [])
                for (section, _k), fields in exp.items():
                    if section in ("packages", "shipping_methods"):
                        for f in [f for f in fields if f.startswith("prices.") and f[len("prices."):] not in kept]:
                            fields.pop(f)

    live, unmanaged = {("campaign", "campaign"): _resume_view("campaign", norm["campaign"])}, []
    for section in SECTION_ROUTES:
        for obj in norm[section]:
            k = key_by_id.get((section, obj["id"]))
            if k is None:
                what = obj.get("name") or obj.get("shipping_method")
                unmanaged.append(f"{section} {obj['id']} ({what!r})")
                continue
            live[(section, k)] = _resume_view(section, obj, kop)
    if unmanaged:
        raise CampaignAdminError(
            "the campaign carries object(s) this run does not own: " + ", ".join(sorted(unmanaged))
            + ". An interrupted update never claims an object it cannot prove it created. Remove them "
            "in the dashboard, or close this update with update --settle.")

    problems = []
    for at in sorted(exp, key=lambda x: (x[0], str(x[1]))):
        if at not in live:
            problems.append(f"{at[0]} {at[1]} is no longer on the campaign")
            continue
        for f, want in sorted(exp[at].items()):
            if (at, f) in skip:
                continue
            got = live[at].get(f)
            if got != want:
                problems.append(f"{at[0]} {at[1]}: {f} is {_show(got)} on the store, and this update "
                                f"left it at {_show(want)}")
    if problems:
        raise CampaignAdminError(
            "the campaign is not in the state this interrupted update left it in:\n  - "
            + "\n  - ".join(problems)
            + "\n  Something changed it while the update was not running, so resuming would overwrite "
              "that change. Review those values, then close this update with update --settle and run a "
              "fresh diff.")


def _settled_plan(base: dict, plan: dict, cs: dict, applied: set) -> tuple:
    """(plan, notes) for an update that cannot finish: the base plan with the `after`
    of every op that landed. Keys an applied POST created are added from the merged
    plan, keys an applied DELETE removed are dropped, advisory rows that priced a
    dropped key go with them (one note each), and nothing else moves."""
    out = json.loads(json.dumps(base))
    pk = {p["key"]: p for p in out.get("packages") or []}
    sm = {ship_key(s): s for s in out.get("shipping_methods") or []}
    of = {o["key"]: o for o in out.get("offers") or []}
    mp = {p["key"]: p for p in plan.get("packages") or []}
    ms = {ship_key(s): s for s in plan.get("shipping_methods") or []}
    mo = {o["key"]: o for o in plan.get("offers") or []}
    merged = {"packages": mp, "shipping_methods": ms, "offers": mo}
    drop = {s: set() for s in SECTION_ROUTES}
    add = {s: [] for s in SECTION_ROUTES}
    for op in cs.get("ops") or []:
        if op["n"] not in applied:
            continue
        section, key, method, after = op["section"], op["key"], op["method"], op.get("after") or {}
        if section == "campaign":
            out["campaign"].update(after)
            continue
        if method == "DELETE":
            drop[section].add(key)
            continue
        if method == "POST":
            add[section].append(key)
            continue
        if method == "PUT":
            if key in pk and key in mp:
                img = mp[key].get("image")
                if img:
                    pk[key]["image"] = img
            continue
        if method == "PATCH" and op.get("depends_on"):
            continue  # the prices of an object an applied POST added: taken with it below
        fixed_after = {f[len("prices."):]: v for f, v in after.items() if f.startswith("prices.")}
        if section == "packages":
            n = dict(plan_package_n(pk[key]))
            n.update(after)
            new = _apply_package_n(pk[key], n)
            if fixed_after:
                new["prices"] = dict(fixed_prices(new), **fixed_after)
            pk[key].clear()
            pk[key].update(new)
        elif section == "shipping_methods":
            sm[key]["price"] = after.get("price", sm[key]["price"])
            if fixed_after:
                sm[key]["prices"] = dict(fixed_prices(sm[key]), **fixed_after)
        else:
            n = dict(plan_offer_n(of[key]))
            n.update(after)
            new = _apply_offer_n(of[key], n)
            of[key].clear()
            of[key].update(new)
    # An added object keeps its fixed prices only if the PATCH that set them landed;
    # otherwise the store holds the forex prices its create filled in.
    priced = {(op["section"], op["key"]) for op in cs.get("ops") or []
              if op["method"] == "PATCH" and op.get("depends_on") and op["n"] in applied}
    for section in ("packages", "shipping_methods", "offers"):
        kept = [x for x in out.get(section) or []
                if (ship_key(x) if section == "shipping_methods" else x.get("key"))
                not in drop[section]]
        added = []
        for k in add[section]:
            if k not in merged[section]:
                continue
            obj = json.loads(json.dumps(merged[section][k]))
            if section != "offers" and (section, k) not in priced:
                obj.pop("prices", None)
            added.append(obj)
        out[section] = kept + added
    # A currency the campaign no longer offers has no prices left on the store.
    offered = set(additional_currencies(out))
    for section in ("packages", "shipping_methods"):
        for x in out.get(section) or []:
            if fixed_prices(x):
                rows = {c: v for c, v in fixed_prices(x).items() if c in offered}
                if rows:
                    x["prices"] = rows
                else:
                    x.pop("prices", None)
    notes = drop_stale_advisory_rows(out, drop["packages"], drop["offers"])
    return out, notes


def _settle(client: Client, man: Manifest, base: dict, base_path: Path, plan: dict, cs: dict,
            cs_sha: str, snap: dict, norm: dict, currency: str, cid, journal: dict) -> Manifest:
    """Close an update that cannot finish. Sends nothing to the store: it reads back
    every op left in flight, writes the plan that describes what actually landed,
    promotes it through the same 4 steps and clears `active_update`. The operator then
    runs a fresh diff for the remainder."""
    _resolve_in_flight(client, man, plan, cs, snap, norm, currency, cid, journal, settling=True)
    applied = {o["n"] for o in cs.get("ops") or []
               if (journal.get(o["n"]) or {}).get("status") == "done"}
    # An op that did not land leaves its object alone: a DELETE marked `deleting`
    # before the run stopped goes back to `created`, or every later command would read
    # the run as torn down.
    for op in cs.get("ops") or []:
        if op["n"] in applied or op["method"] != "DELETE":
            continue
        e = man.entry(op["section"], op["key"])
        if e is not None and e.get("status") == "deleting":
            _set_entry(man, op["section"], op["key"], status="created")
    outcomes = [{"n": o["n"], "method": o["method"], "section": o["section"], "key": o["key"],
                 "outcome": "applied" if o["n"] in applied else "not applied"}
                for o in cs.get("ops") or []]
    settled, advisory = _settled_plan(base, plan, cs, applied)
    errs = validate_plan(settled)
    if errs:
        raise CampaignAdminError(
            "the settled plan (the base plan plus what this update landed) is invalid, so it cannot "
            "become this run's plan:\n  - " + "\n  - ".join(errs)
            + "\n  Put the campaign into a state a plan can describe (the dashboard), then run "
              "update --settle again.")
    data = json_bytes(settled)
    new_sha = hashlib.sha256(data).hexdigest()
    archive = Path(base_path).parent / f"campaign-plan.{new_sha[:8]}.json"
    atomic_write_bytes(archive, data)
    patched = {(o["section"], o["key"]) for o in cs.get("ops") or []
               if o["method"] == "PATCH" and o["n"] in applied}
    _refresh_entries(man, snap, currency, patched)
    promote_plan(man, base_path, archive, new_sha, history={
        "change_set_sha256": cs_sha, "settled": True, "ops": outcomes})
    print(f"settled: {sum(1 for o in outcomes if o['outcome'] == 'applied')} of {len(outcomes)} "
          f"op(s) had landed; nothing was sent to the store")
    for o in outcomes:
        print(f"  {o['n']:>2}. {o['method']:<6} {o['section']} {o['key']}  {o['outcome']}")
    for note in advisory:
        print(f"  note: {note}")
    print(f"this run's plan is now {archive.name}'s bytes, as {PLAN_NAME}")
    print("Run diff again for the work that is left.")
    return man


def update(client: Client, man: Manifest, plan: dict, plan_sha: str, cs: dict, cs_sha: str, *,
           allow_delete: bool = False, resume: bool = False, settle: bool = False,
           plan_path=None) -> Manifest:
    """Apply one reviewed change set. `plan` is the merged plan `diff` wrote and `cs`
    the change set that names it; every gate runs before the first request, and the
    journal records each op `in_flight` before it is sent."""
    if resume and settle:
        raise ChangeSetNotApplied("pass --resume or --settle, not both")
    check_origin_binding(man.data, "manifest")
    camp = man.data.get("campaign") or {}
    if camp.get("status") != "created":
        raise CampaignAdminError(
            f"the manifest's campaign is {camp.get('status')!r}, not created; there is nothing to "
            "update")
    cid = camp["id"]
    base_path = run_dir_for(man.path) / PLAN_NAME
    base, base_sha = load_json_and_hash(base_path)
    check_change_set(man, base, base_sha, plan, plan_sha, cs, resume=resume or settle)

    active = man.data.get("active_update") or {}
    if resume or settle:
        if not active:
            raise ChangeSetNotApplied(
                "no update is in progress in this run, so there is nothing to resume or settle; run "
                "diff for the change you want")
        if active.get("change_set_sha256") != cs_sha:
            raise ChangeSetNotApplied(
                f"the update in progress was started from change set "
                f"{str(active.get('change_set_sha256'))[:8]}, not {cs_sha[:8]}; finish that one first")
        journal = {x.get("n"): x for x in man.data.get("ops") or []}
        missing = [o["n"] for o in cs.get("ops") or [] if o["n"] not in journal]
        if missing:
            raise CampaignAdminError(
                f"the journal in {man.path} does not describe op(s) {missing} of this change set; the "
                "manifest and the change set are out of step")
    elif active:
        raise ChangeSetNotApplied(
            ACTIVE_UPDATE_MSG + ", or close it with update --settle")
    else:
        journal = {}

    delete_keys = {(o["section"], o["key"]) for o in cs.get("ops") or [] if o["method"] == "DELETE"}
    for section in SECTION_ROUTES:
        for e in man.data.get(section) or []:
            st = e.get("status")
            if st == "created":
                continue
            if (resume or settle) and st == "deleting" and (section, e.get("key")) in delete_keys:
                continue  # this change set's own DELETE, caught mid-flight
            if st in TORN_DOWN_STATUSES:
                raise CampaignAdminError(
                    f"{section} {e.get('key')} is {st!r}: this run was torn down, fully or in part, "
                    "so there is nothing left to update")
            raise CampaignAdminError(
                f"{section} {e.get('key')} is {st!r}, not created; finish the run with apply --resume, "
                "or tear it down, before updating anything")

    # --settle sends nothing, so the delete approval is not its gate: it closes an
    # update by reading the store, and a DELETE that landed is already a fact.
    if not settle and any(o["method"] == "DELETE" for o in cs.get("ops") or []) \
            and not allow_delete:
        raise ChangeSetNotApplied(
            "this change set deletes object(s) from the campaign and --allow-delete was not passed; "
            "nothing was sent. Re-read the DELETE steps above, then add --allow-delete to the same "
            "command.")

    currency = base["campaign"]["currency"]
    snap = snapshot_live(client, cid)
    renamed = {o["id"]: o["body"]["name"] for o in cs.get("ops") or []
               if o["section"] == "packages" and o["method"] == "PATCH" and o.get("id") is not None
               and "name" in (o.get("body") or {})
               and (journal.get(o["n"]) or {}).get("status") in ("in_flight", "done")}
    norm = normalize_snapshot(snap, currency, man, base, renamed)
    problems = check_identity(man, base, snap, ops=cs.get("ops"))
    if problems:
        raise CampaignAdminError("ownership check failed; refusing to update:\n  - "
                                 + "\n  - ".join(problems))
    if settle:
        return _settle(client, man, base, base_path, plan, cs, cs_sha, snap, norm, currency, cid,
                       journal)
    if resume:
        _resolve_in_flight(client, man, plan, cs, snap, norm, currency, cid, journal)
        # The claims above are local, so the snapshot in hand is still current; it is
        # re-normalised because a claimed entry changes how a package name reads.
        _resume_check(man, cs, normalize_snapshot(snap, currency, man, base, renamed), journal)
    else:
        got = baseline_sha256(norm)
        if got != cs.get("baseline_sha256"):
            raise ChangeSetNotApplied(
                f"campaign changed since you reviewed the diff; re-run diff (the campaign now reads "
                f"back as {got[:8]}, and the change set was reviewed against "
                f"{str(cs.get('baseline_sha256'))[:8]})")
        _start_update(man, cs, cs_sha)
        journal = {x.get("n"): x for x in man.data.get("ops") or []}

    package_ids = {e["key"]: e["id"] for e in man.data.get("packages") or []
                   if e.get("status") == "created" and e.get("id") is not None}
    img_state = {"unsupported": False, "failures": [],
                 "set_ok": any(e.get("image_status") == "set" for e in man.data.get("packages") or [])}
    ran = False
    for op in cs.get("ops") or []:
        if (journal.get(op["n"]) or {}).get("status") == "done":
            continue
        _run_op(client, man, plan, op, package_ids, cid, img_state)
        ran = True

    patched = {(o["section"], o["key"]) for o in cs.get("ops") or [] if o["method"] == "PATCH"}
    # The campaign is re-read only when this run changed it; a change set that sent
    # nothing (0 ops, or a resume with everything already done) is already in hand.
    _refresh_entries(man, snapshot_live(client, cid) if ran else snap, currency, patched)

    merged_archive = Path(base_path).parent / (cs.get("merged_plan_file")
                                               or f"campaign-plan.{plan_sha[:8]}.json")
    if not merged_archive.exists():
        # diff is the only writer of that file; if it is gone, the reviewed bytes are
        # still the ones --plan carries, and they are hash-bound to the change set.
        archive_bytes(plan_path or merged_archive, merged_archive, plan_sha)
    promote_plan(man, base_path, merged_archive, plan_sha, history={
        "change_set_sha256": cs_sha,
        "ops": [{"n": o["n"], "method": o["method"], "section": o["section"], "key": o["key"],
                 "outcome": "applied"} for o in cs.get("ops") or []]})

    if img_state["failures"]:
        raise CampaignAdminError(
            "package image override(s) did not land:\n    - " + "\n    - ".join(img_state["failures"])
            + f"\n  Everything else in this change set landed and {PLAN_NAME} is the merged plan now. "
              "A rejected src is terminal: set that image in the dashboard, or diff a corrected plan.")
    return man


# --------------------------------------------------------------------------- #
# edit (in-place changes to a campaign this run created)
# --------------------------------------------------------------------------- #

# Operation -> the fields it may carry. Anything else is not editable in place.
EDIT_OPS = {
    "set_package_price": ("package_keys", "price"),
    "set_offer_benefit": ("offer_key", "value", "price_rounding"),
    "set_offer_condition": ("offer_key", "type", "value"),
    "set_offer_scope": ("offer_key", "package_keys"),
    "set_offer_available": ("offer_key", "available"),
    "add_offer": ("offer", "available"),
}
ADD_OFFER_FIELDS = ("key", "name", "offer_type", "code", "condition", "benefit")
# Requests an operator may reasonably make that have no in-place route. Naming
# them lets the refusal say which field forces a teardown.
NOT_EDITABLE = {
    "set_campaign_currency": "campaign.currency",
    "set_campaign_language": "campaign.language",
    "set_campaign_gateway_group": "campaign.payment_gateway_group_id",
    "set_package_product": "package.product_id",
    "set_package_variant": "package.product_variant_ids",
    "set_package_image": "package.image",
    "set_offer_type": "offer.offer_type",
    "set_offer_code": "offer.code",
    "set_offer_all_packages": "offer.condition.all_packages",
    "set_offer_benefit_type": "offer.benefit.type",
    "set_shipping_price": "shipping_method.price",
    "delete_offer": "deleting an offer (pause it with set_offer_available instead)",
    "delete_package": "deleting a package",
    "delete_shipping_method": "deleting a shipping method",
    "delete_campaign": "deleting the campaign",
}
RECREATE = "teardown and recreate"


def _not_editable(tag: str, field: str) -> CampaignAdminError:
    return CampaignAdminError(f"{tag}: cannot be edited in place: {field}; {RECREATE}")


def _rows_agree(a: list, b: list) -> bool:
    """Whether two landed_prices lists price alike, ignoring number formatting."""
    def sig(l):
        return (l.get("offer_key"), _num(l.get("anchor")), _num(l.get("pct")),
                _num(l.get("unit_after")), _num(l.get("order_total")))
    return [sig(l) for l in a] == [sig(l) for l in b]


def reland(plan: dict) -> list:
    """landed_prices recomputed from the plan's own packages and offers.

    Each existing row keeps its label, quantity and packages; its price is
    worked out again by the skill's forecast rule: among the live automatic
    package offers whose scope covers the row and whose condition the quantity
    meets, the highest percentage wins, and rounding is applied to the winner
    (offer doctrine: Rounding and stacking). The engine itself prefers the offer
    with the bigger minimum quantity. The two agree on the monotonic ladders
    `recommend` emits; on a hand-authored mix, `verify` catches a difference
    beyond its 1-cent-per-unit tolerance in the cart cases it builds from the
    landed rows, not at every quantity. No winner means the package price. Upsell rows are priced by their own voucher and never enter that
    contest. Shapes the rows cannot express are refused rather than guessed.

    Rows describe the cart as it is now, so a switched-off (`available: false`)
    offer prices nothing. An automatic tier row it priced falls to the next live
    offer or to the package price with no offer_key. An upsell row whose voucher
    is switched off, and a buy-X-get-Y row whose own offer is, keep their
    offer_key and kind fields and are priced at the package price, so resuming
    that offer prices them again. A gift row (every package role gift) may land
    at 100% off, which is what resuming a paused gift offer gives back."""
    prices = {p["key"]: D(p["price"]) for p in plan["packages"]}
    roles = {p["key"]: p.get("role") for p in plan["packages"]}
    offers = {o["key"]: o for o in plan.get("offers", [])}
    auto = [o for o in plan.get("offers", [])
            if o.get("offer_type", "offer") == "offer" and o["benefit"]["type"] == "package_percentage"
            and _offer_live(o)]
    exit_offer = offers.get("exit-pop")
    old_rows = plan.get("landed_prices", [])
    bxgy_keys = {l.get("offer_key") for l in old_rows if l.get("paid_qty") is not None}
    out = []
    for old in old_rows:
        row = dict(old)
        keys, qty, tag = list(row["package_keys"]), row["qty"], row.get("tier")
        anchors = {prices[k] for k in keys}
        if len(anchors) != 1:
            raise CampaignAdminError(
                f"landed row {tag!r}: its packages {keys} would no longer share one price. The packages "
                f"of a row are repriced together; a different price per variant needs a fresh "
                f"recommend ({RECREATE})")
        anchor = anchors.pop()
        if row["kind"] == "upsell":
            up = offers.get(row.get("offer_key")) if row.get("offer_key") else None
            if up is None and row.get("offer_key") is None and _num(row.get("pct")) == 0:
                # A post-purchase row: sold at its package price, with no voucher.
                row.update(anchor=money(anchor), unit_after=money(anchor), order_total=money(anchor * qty))
                out.append(row)
                continue
            if up is None:
                if _num(row.get("anchor")) != anchor:
                    raise CampaignAdminError(
                        f"landed row {tag!r} has no voucher in the plan, so its price cannot be recomputed")
                out.append(row)
                continue
            if not _voucher_covers(up, keys, qty):
                raise CampaignAdminError(
                    f"landed row {tag!r}: voucher {up['key']!r} would no longer apply to it (its scope must "
                    f"cover {keys} and its condition must be met at quantity {qty}), so the upsell would sell "
                    f"at the package price under a discounted label. That needs a fresh recommend ({RECREATE})")
            if not _offer_live(up):
                # Switched off: the code discounts nothing, so the upsell sells at
                # the package price. The row keeps its voucher so a resume reprices it.
                row.update(anchor=money(anchor), pct=_pct_for_landed(Decimal(0)), unit_after=money(anchor),
                           order_total=money(anchor * qty))
                out.append(row)
                continue
            pct = D(up["benefit"]["value"])
            unit = check_rounding_discount(f"{up['name']} ({keys[0]})", anchor, pct,
                                           up["benefit"].get("price_rounding"))
            if unit <= 0:
                raise CampaignAdminError(f"landed row {tag!r}: {_pct_for_landed(pct)}% leaves a non-positive "
                                         f"unit price ({unit})")
            row.update(anchor=money(anchor), pct=_pct_for_landed(pct), unit_after=money(unit),
                       order_total=money(unit * qty))
            out.append(row)
            continue

        if row.get("offer_key") is None and (_num(row.get("pct")) or Decimal(0)) != 0:
            raise CampaignAdminError(
                f"landed row {tag!r} carries a discount with no offer in the plan (its offers were handed "
                "to the dashboard), so its price cannot be recomputed in place")
        scoped = auto + ([exit_offer] if exit_offer else [])
        partial = [o["key"] for o in scoped
                   if 0 < len(set(keys) & set(o["condition"]["package_keys"])) < len(set(keys))]
        if partial:
            raise CampaignAdminError(
                f"landed row {tag!r}: offer(s) {partial} would cover only some of its packages {keys}, so "
                "single-variant and mixed-variant carts would price differently. A scope covers a row's "
                f"packages entirely or not at all; anything else needs a fresh recommend ({RECREATE})")
        eligible = [o for o in auto if set(keys) <= set(o["condition"]["package_keys"])
                    and _condition_met(o["condition"], qty)]
        win = None
        if eligible:
            top = max(D(o["benefit"]["value"]) for o in eligible)
            winners = [o for o in eligible if D(o["benefit"]["value"]) == top]
            if len(winners) > 1:
                raise CampaignAdminError(
                    f"landed row {tag!r}: offers {[o['key'] for o in winners]} both apply at "
                    f"{_pct_for_landed(top)}%, so which one prices the row is not determined; give them "
                    "different percentages or pause one")
            win = winners[0]
        was_bxgy = row.get("paid_qty") is not None
        own = offers.get(old.get("offer_key")) if old.get("offer_key") else None
        if was_bxgy and win is None and own is not None and not _offer_live(own):
            # Its own buy-X-get-Y offer is switched off and nothing else prices the
            # row: it keeps its deal fields and offer_key, and every price field is
            # the package price, so a repriced package leaves a consistent row.
            full = anchor * qty
            row.update(anchor=money(anchor), full_retail=money(full), pct=_pct_for_landed(Decimal(0)),
                       unit_after=money(anchor), order_total=money(full), payable=money(full),
                       savings=money(Decimal(0)), effective_pct=money(Decimal(0)),
                       effective_unit=money(anchor))
            out.append(row)
            continue
        if was_bxgy != (win is not None and win["key"] in bxgy_keys) or (was_bxgy and win["key"] != old.get("offer_key")):
            raise CampaignAdminError(
                f"landed row {tag!r} would be priced by {win['key'] if win else 'no offer'} instead of "
                f"{old.get('offer_key') or 'no offer'}, which changes what kind of row it is; that needs a "
                f"fresh recommend ({RECREATE})")
        pct = D(win["benefit"]["value"]) if win else Decimal(0)
        unit = check_rounding_discount(win["name"], anchor, pct, win["benefit"].get("price_rounding")) if win else anchor
        # 100% off is refused unless the row already landed there or every
        # package in it is a gift: a gift row priced at its package price while
        # its offer was switched off goes back to free when it is resumed.
        gift_row = bool(keys) and all(roles.get(k) == "gift" for k in keys)
        if unit < 0 or (unit == 0 and _num(old.get("unit_after")) != 0 and not gift_row):
            raise CampaignAdminError(f"landed row {tag!r}: {_pct_for_landed(pct)}% off {money(anchor)} leaves a "
                                     f"non-positive unit price ({unit})")
        if was_bxgy:
            row.update(_bxgy_landed_row(tag, row["kind"], qty, win["key"], keys, anchor, pct, unit,
                                        row["paid_qty"], row["free_qty"], note=row.get("note")))
        else:
            row.update(offer_key=win["key"] if win else None, anchor=money(anchor),
                       pct=_pct_for_landed(pct), unit_after=money(unit), order_total=money(unit * qty))
        out.append(row)

    # The exit voucher stacks on the row price, so every row it can meet must
    # still come out below that price, as recommend checks.
    if exit_offer and exit_offer["benefit"]["type"] == "package_percentage":
        for row in out:
            if (row["kind"] in ("tier", "single") and D(row["unit_after"]) > 0
                    and _voucher_applies(exit_offer, row["package_keys"], row["qty"])):
                check_rounding_discount(f"{exit_offer['name']} on {row['tier']}", D(row["unit_after"]),
                                        D(exit_offer["benefit"]["value"]),
                                        exit_offer["benefit"].get("price_rounding"))
    return out


def additional_currencies(plan: dict) -> list:
    """The plan's additional currencies, read tolerantly (print_plan runs on plans
    not yet validated)."""
    raw = (plan.get("campaign") or {}).get("additional_currencies") if isinstance(plan, dict) else None
    return [c for c in raw or [] if isinstance(c, str)]


def fixed_prices(obj) -> dict:
    """A plan package's or shipping method's fixed prices in the additional
    currencies, {CODE: price}; {} when it has none."""
    raw = obj.get("prices") if isinstance(obj, dict) else None
    return raw if isinstance(raw, dict) else {}


def currency_coverage(plan: dict) -> dict:
    """{CODE: "fixed" | "forex" | "partial"} for each additional currency: fixed when
    every package and shipping method has a fixed price in it, forex when none has
    (the store converts them at create), partial otherwise."""
    objs = list(plan.get("packages") or []) + list(plan.get("shipping_methods") or [])
    out = {}
    for code in additional_currencies(plan):
        n = sum(1 for o in objs if code in fixed_prices(o))
        out[code] = "fixed" if objs and n == len(objs) else ("forex" if n == 0 else "partial")
    return out


def plan_in_currency(plan: dict, code: str, package_prices: dict, shipping_prices: dict) -> dict:
    """A copy of the plan priced in `code`: each package's and shipping method's
    `price` replaced from the maps given (by package key, by shipping key) and the
    landed rows recomputed from them by reland, the same forecast rule the plan's own
    rows follow. Raises, naming the currency, when a row cannot be priced in it."""
    out = json.loads(json.dumps(plan))
    for p in out.get("packages") or []:
        if p["key"] not in package_prices:
            raise CampaignAdminError(f"{code}: package {p['key']} has no {code} price")
        p["price"] = package_prices[p["key"]]
        p.pop("prices", None)
    for s in out.get("shipping_methods") or []:
        if ship_key(s) not in shipping_prices:
            raise CampaignAdminError(f"{code}: shipping method {ship_key(s)} has no {code} price")
        s["price"] = shipping_prices[ship_key(s)]
        s.pop("prices", None)
    out["campaign"]["currency"] = code
    try:
        out["landed_prices"] = reland(out)
    except CampaignAdminError as e:
        raise CampaignAdminError(f"landed prices in {code}: {e}")
    return out


def currency_landed(plan: dict) -> dict:
    """{CODE: landed rows} for every additional currency the plan fixes in full,
    priced from its fixed prices. Forex and partly fixed currencies are not here:
    their prices are not known until the store has set them."""
    out = {}
    for code, kind in currency_coverage(plan).items():
        if kind != "fixed":
            continue
        pk = {p["key"]: fixed_prices(p)[code] for p in plan.get("packages") or []}
        sm = {ship_key(s): fixed_prices(s)[code] for s in plan.get("shipping_methods") or []}
        out[code] = plan_in_currency(plan, code, pk, sm)["landed_prices"]
    return out


def prices_patch_body(obj: dict, codes=None) -> dict | None:
    """The PATCH body that sets an object's fixed prices in the additional
    currencies (all of them, or those in `codes`), or None when there are none.
    `prices` upserts only the currencies it names, and `recalculate_prices` is sent
    false so the store converts nothing else. A row names its currency and price
    only: the plan holds no recurring price per currency, so a package's recurring
    price in that currency is left as the store holds it."""
    rows = [(c, v) for c, v in sorted(fixed_prices(obj).items()) if codes is None or c in codes]
    if not rows:
        return None
    return {"prices": [{"currency": c, "price": v} for c, v in rows], "recalculate_prices": False}


def _edit_ops(spec) -> list:
    if not isinstance(spec, dict) or not isinstance(spec.get("operations"), list) or not spec["operations"]:
        raise CampaignAdminError('the edit file must be a JSON object with a non-empty "operations" list')
    extra = sorted(set(spec) - {"operations", "note"})
    if extra:
        raise CampaignAdminError(f"the edit file has unsupported field(s) {extra}; only operations and note are read")
    return spec["operations"]


def _pct_value(tag: str, v) -> str:
    s = str(v)
    if isinstance(v, bool) or not DECIMAL_RE.match(s) or not (Decimal(0) < D(s) <= Decimal(100)):
        raise CampaignAdminError(f"{tag}: value {v!r} must be a percentage in (0, 100]")
    return money(D(s))


def build_edit(plan: dict, spec: dict) -> tuple:
    """Apply an edit file to a copy of the plan. Returns (new_plan, changed,
    added): `changed` is the [(section, key)] whose plan object differs,
    `added` the keys of offers the edit creates. Nothing is read from the
    store here; every refusal names the operation and the field."""
    if not _rows_agree(reland(plan), plan.get("landed_prices", [])):
        raise CampaignAdminError(
            "this plan's landed prices are not what its own packages and offers produce (it was edited by "
            f"hand), so an edit cannot recompute them; {RECREATE} from a fresh recommend")
    new = json.loads(json.dumps(plan))
    pk = {p["key"]: p for p in new["packages"]}
    of = {o["key"]: o for o in new.get("offers", [])}
    rows = plan.get("landed_prices", [])
    bxgy_keys = {l.get("offer_key") for l in rows if l.get("paid_qty") is not None}
    added = []

    def keys_of(tag, op):
        ks = op.get("package_keys")
        if not isinstance(ks, list) or not ks or len(set(map(str, ks))) != len(ks):
            raise CampaignAdminError(f"{tag}: package_keys must be a non-empty list of distinct package keys")
        missing = [k for k in ks if k not in pk]
        if missing:
            raise CampaignAdminError(f"{tag}: package key(s) {missing} are not in the plan; edit never "
                                     "touches a package this run did not create")
        return list(ks)

    def offer_of(tag, op):
        k = op.get("offer_key")
        if k in added:
            raise CampaignAdminError(f"{tag}: offer {k!r} is added by this same edit; set it in add_offer")
        if k not in of:
            raise CampaignAdminError(f"{tag}: offer {k!r} is not in the plan; edit never touches an offer "
                                     "this run did not create")
        return of[k]

    for i, op in enumerate(_edit_ops(spec)):
        tag = f"operations[{i}]"
        if not isinstance(op, dict):
            raise CampaignAdminError(f"{tag}: must be an object with an op")
        name = op.get("op")
        if name in NOT_EDITABLE:
            raise _not_editable(tag, NOT_EDITABLE[name])
        if name not in EDIT_OPS:
            raise CampaignAdminError(f"{tag}: unknown op {name!r}; expected one of {sorted(EDIT_OPS)}")
        tag = f"{tag} {name}"
        extra = sorted(set(op) - {"op"} - set(EDIT_OPS[name]))
        if extra:
            raise _not_editable(tag, ", ".join(extra))

        if name == "set_package_price":
            price = str(op.get("price", ""))
            if isinstance(op.get("price"), bool) or not DECIMAL_RE.match(price) or D(price) <= 0:
                raise CampaignAdminError(f"{tag}: price {op.get('price')!r} must be a decimal greater than 0 "
                                         "(max 8 digits, 2 places)")
            for k in keys_of(tag, op):
                pk[k]["price"] = money(D(price))
        elif name == "set_offer_benefit":
            o = offer_of(tag, op)
            if "value" not in op and "price_rounding" not in op:
                raise CampaignAdminError(f"{tag}: give value, price_rounding or both")
            if "value" in op:
                if o["key"] in bxgy_keys:
                    raise _not_editable(tag, "benefit.value of a buy-X-get-Y offer (the percentage is derived "
                                             "from its paid and free quantities)")
                o["benefit"]["value"] = _pct_value(tag, op["value"])
            if "price_rounding" in op:
                if op["price_rounding"] not in PRICE_ROUNDINGS:
                    raise CampaignAdminError(f"{tag}: price_rounding {op['price_rounding']!r} must be null or one "
                                             f"of {', '.join(PRICE_ROUNDINGS[1:])}")
                o["benefit"]["price_rounding"] = op["price_rounding"]
        elif name == "set_offer_condition":
            o = offer_of(tag, op)
            if "type" not in op and "value" not in op:
                raise CampaignAdminError(f"{tag}: give type, value or both")
            if o["key"] in bxgy_keys:
                raise _not_editable(tag, "the condition of a buy-X-get-Y offer (its landed rows are built on "
                                         "that quantity)")
            ctype = op.get("type", o["condition"]["type"])
            if ctype not in CONDITION_TYPES:
                raise CampaignAdminError(f"{tag}: type {ctype!r} must be one of {', '.join(CONDITION_TYPES)}")
            if ctype == "any":
                if op.get("value") is not None:
                    raise CampaignAdminError(f"{tag}: an 'any' condition takes no value")
                value = None
            else:
                value = op.get("value", o["condition"].get("value"))
                if type(value) is not int or value < 1:
                    raise CampaignAdminError(f"{tag}: a count condition needs an integer value >= 1")
            o["condition"]["type"], o["condition"]["value"] = ctype, value
        elif name == "set_offer_scope":
            o = offer_of(tag, op)
            o["condition"]["package_keys"] = keys_of(tag, op)
        elif name == "set_offer_available":
            o = offer_of(tag, op)
            if type(op.get("available")) is not bool:
                raise CampaignAdminError(f"{tag}: available must be true or false")
            if op["available"]:
                o.pop("available", None)
            else:
                # reland prices whatever the paused offer priced at the package
                # price, and verify never submits a paused code.
                o["available"] = False
        else:  # add_offer
            src = op.get("offer")
            if not isinstance(src, dict):
                raise CampaignAdminError(f"{tag}: offer must be an object shaped like a plan offer")
            extra = sorted(set(src) - set(ADD_OFFER_FIELDS))
            if extra:
                raise CampaignAdminError(f"{tag}: offer has unsupported field(s) {extra}")
            cond, ben = src.get("condition"), src.get("benefit")
            if not isinstance(cond, dict) or not isinstance(ben, dict) or not src.get("key"):
                raise CampaignAdminError(f"{tag}: offer needs a key, a condition and a benefit")
            if src["key"] in of:
                raise CampaignAdminError(f"{tag}: offer key {src['key']!r} is already in the plan")
            if cond.get("all_packages"):
                raise _not_editable(tag, "offer.condition.all_packages")
            if cond.get("type") == "any" and cond.get("value") is not None:
                raise CampaignAdminError(f"{tag}: an 'any' condition takes no value")
            if ben.get("price_rounding") not in PRICE_ROUNDINGS:
                raise CampaignAdminError(f"{tag}: price_rounding {ben.get('price_rounding')!r} must be null or "
                                         f"one of {', '.join(PRICE_ROUNDINGS[1:])}")
            o = {"key": src["key"], "name": src.get("name"), "offer_type": src.get("offer_type", "offer"),
                 "code": src.get("code"),
                 "condition": {"type": cond.get("type"), "value": cond.get("value") if cond.get("type") == "count" else None,
                               "package_keys": list(cond.get("package_keys") or [])},
                 "benefit": {"type": ben.get("type"), "value": _pct_value(tag, ben.get("value")),
                             "price_rounding": ben.get("price_rounding")}}
            if "available" in op:
                if type(op["available"]) is not bool:
                    raise CampaignAdminError(f"{tag}: available must be true or false")
                if not op["available"]:
                    o["available"] = False
            new.setdefault("offers", []).append(o)
            of[o["key"]] = o
            added.append(o["key"])

    errs = validate_plan(new, for_create=False)
    if errs:
        raise CampaignAdminError("the edit would leave an invalid plan:\n  - " + "\n  - ".join(errs))
    new["landed_prices"] = reland(new)
    # The edit changes the campaign currency's prices and the offers; each fixed
    # currency keeps its own prices, and its rows have to stay computable from them.
    currency_landed(new)
    old_pk = {p["key"]: p for p in plan["packages"]}
    old_of = {o["key"]: o for o in plan.get("offers", [])}
    changed = ([("packages", k) for k in old_pk if pk[k] != old_pk[k]]
               + [("offers", k) for k in old_of if of[k] != old_of[k]])
    if not changed and not added:
        raise CampaignAdminError("the edit changes nothing: every value it sets is already in the plan")
    return new, changed, added


def _norm_money(x):
    d = _finite(_num(x))
    return money(d) if d is not None else (None if x is None else str(x))


def _norm_count(x):
    """A condition threshold as the plan carries it: a plain integer. The store
    returns the count as a decimal string ("2.00"), so the two have to be compared
    as numbers or every read-back of an unchanged offer looks like drift. A value
    that is neither absent nor a whole number is left as it came, so it reads as a
    mismatch rather than being rounded into one."""
    if x is None or isinstance(x, bool):
        return x
    d = _finite(_num(x))
    if d is None or d != d.to_integral_value():
        return x
    return int(d)


def norm_package(x: dict) -> dict:
    """The parts of a package read body an edit can change or relies on."""
    rows = []
    for r in x.get("prices") or []:
        if isinstance(r, dict):
            row = {"currency": r.get("currency"), "price": _norm_money(r.get("price"))}
            if r.get("price_recurring") is not None:
                row["price_recurring"] = _norm_money(r["price_recurring"])
            rows.append(row)
    return {"id": x.get("id"), "name": x.get("name"), "product_variant_id": x.get("product_variant_id"),
            "prices": sorted(rows, key=lambda r: str(r["currency"]))}


def norm_offer(x: dict) -> dict:
    """The parts of an offer read body an edit can change or relies on. A field
    the store did not send is recorded as absent, never assumed."""
    cond, ben = x.get("condition") or {}, x.get("benefit") or {}
    pkgs = cond.get("packages")
    rounding = ben.get("price_rounding")
    return {
        "id": x.get("id"), "name": x.get("name"), "offer_type": x.get("offer_type"), "code": x.get("code") or None,
        "available": x.get("available") if isinstance(x.get("available"), bool) else None,
        "condition": {"type": cond.get("type"), "has_value": "value" in cond,
                      "value": _norm_count(cond.get("value")),
                      "all_packages": bool(cond.get("all_packages")),
                      "package_ids": sorted(p.get("id") for p in pkgs if isinstance(p, dict))
                      if isinstance(pkgs, list) else None},
        "benefit": {"type": ben.get("type"), "value": _norm_money(ben.get("value")),
                    "price_rounding": None if rounding in (None, "") else _norm_money(rounding)},
    }


def _offer_vs_plan(n: dict, o: dict, package_ids: dict, need_condition: bool, need_available: bool) -> list:
    """Where a live offer (normalised) disagrees with its plan offer, as
    messages. need_* demand that the store actually sent the field, because a
    write is about to depend on it."""
    out = []
    # What the percentage means depends on these three, so a live offer that
    # differs here is not the offer the plan prices, whatever its value. No edit
    # writes them, so a read that omits one is inconclusive, not a mismatch.
    if n["benefit"]["type"] is not None and n["benefit"]["type"] != o["benefit"]["type"]:
        out.append(f"benefit.type is {n['benefit']['type']} live, {o['benefit']['type']} in the plan")
    if n["offer_type"] is not None and n["offer_type"] != o.get("offer_type", "offer"):
        out.append(f"offer_type is {n['offer_type']} live, {o.get('offer_type', 'offer')} in the plan")
    if o.get("offer_type", "offer") == "voucher" and n["code"] is not None and n["code"] != o.get("code"):
        out.append(f"code is {n['code']!r} live, {o.get('code')!r} in the plan")
    if n["benefit"]["value"] != money(D(o["benefit"]["value"])):
        out.append(f"benefit.value is {n['benefit']['value']} live, {o['benefit']['value']} in the plan")
    if n["benefit"]["price_rounding"] != (o["benefit"].get("price_rounding") or None):
        out.append(f"benefit.price_rounding is {n['benefit']['price_rounding']} live, "
                   f"{o['benefit'].get('price_rounding')} in the plan")
    c = n["condition"]
    if need_condition and (c["type"] not in CONDITION_TYPES or not c["has_value"] or c["package_ids"] is None):
        out.append("the store's read of this offer does not carry its full condition (type, value and "
                   "packages), and a condition write replaces all of it, so the change cannot be proven")
    if c["type"] is not None and c["type"] != o["condition"]["type"]:
        out.append(f"condition.type is {c['type']} live, {o['condition']['type']} in the plan")
    if c["has_value"] and o["condition"]["type"] == "count" and c["value"] != o["condition"]["value"]:
        out.append(f"condition.value is {c['value']} live, {o['condition']['value']} in the plan")
    missing = [k for k in o["condition"]["package_keys"] if k not in package_ids]
    if missing:
        out.append(f"its plan scope names package(s) {missing} this run did not create")
    else:
        want = sorted(package_ids[k] for k in o["condition"]["package_keys"])
        if c["package_ids"] is not None and c["package_ids"] != want:
            out.append(f"condition packages are {c['package_ids']} live, {want} in the plan")
    if c["all_packages"]:
        out.append("condition.all_packages is set live")
    if need_available and n["available"] is None:
        out.append("the store's read of this offer does not carry `available`, so pausing or resuming it "
                   "cannot be proven")
    if n["available"] is not None and n["available"] != _offer_live(o):
        out.append(f"available is {n['available']} live, {_offer_live(o)} in the plan")
    return out


def _offer_patch(old: dict, new: dict, package_ids: dict) -> dict:
    """The one PATCH body that takes an offer from its `old` plan shape to
    `new`. benefit is merged by the server, so only what changes is sent; a
    condition is replaced whole, so it is always sent in full."""
    body = {}
    ob, nb = old["benefit"], new["benefit"]
    rounding_changed = (ob.get("price_rounding") or None) != (nb.get("price_rounding") or None)
    if D(ob["value"]) != D(nb["value"]) or rounding_changed:
        body["benefit"] = {"value": nb["value"]}
        if rounding_changed:
            body["benefit"]["price_rounding"] = nb.get("price_rounding") or None
    if old["condition"] != new["condition"]:
        body["condition"] = offer_body(new, package_ids)["condition"]
    if _offer_live(old) != _offer_live(new):
        body["available"] = _offer_live(new)
    return body


def _offer_expected(before: dict, new: dict, package_ids: dict, patch: dict) -> dict:
    """The normalised read an offer must show after `patch` lands."""
    exp = json.loads(json.dumps(before))
    if "benefit" in patch:
        exp["benefit"]["value"] = money(D(new["benefit"]["value"]))
        if "price_rounding" in patch["benefit"]:
            exp["benefit"]["price_rounding"] = new["benefit"].get("price_rounding") or None
    if "condition" in patch:
        exp["condition"].update(type=new["condition"]["type"], has_value=True,
                                value=new["condition"]["value"] if new["condition"]["type"] == "count" else None,
                                all_packages=False,
                                package_ids=sorted(package_ids[k] for k in new["condition"]["package_keys"]))
    if "available" in patch:
        exp["available"] = patch["available"]
    return exp


def _edit_ownership(client: Client, man: Manifest, plan: dict, plan_sha: str, accepted=None) -> None:
    """The checks every edit path passes before it reads or writes an object:
    the manifest belongs to this store and plan, the run is a built campaign
    that teardown has not touched, and the live campaign is the one it made."""
    if man.data.get("kind") == "clone" or not plan_sha:
        raise CampaignAdminError("in-place edits of a cloned campaign are not supported; adopt the copy by its id and use the update path")
    check_origin_binding(man.data, "manifest")
    if man.data["store_slug"] != plan["store_slug"]:
        raise CampaignAdminError("manifest store_slug does not match the plan")
    if plan_sha not in (accepted or {man.data["plan_sha256"]}):
        raise CampaignAdminError("manifest plan_sha256 does not match this plan file; edit needs the plan "
                                 "this run's manifest records")
    camp = man.data["campaign"]
    torn = torn_down_entries(man)
    if torn:
        raise CampaignAdminError(f"this run was torn down, fully or in part ({', '.join(torn)}); there is "
                                 "nothing to edit")
    if camp.get("status") != "created" or not camp.get("id"):
        raise CampaignAdminError("the campaign is not in created state; edit only changes a campaign this "
                                 "run finished creating")
    live = client.get_ok(f"/api/admin/campaigns/{camp['id']}/")
    if not campaign_identity_ok(live, camp):
        raise CampaignAdminError(f"campaign {camp['id']} identity mismatch (name/created_at); refusing to "
                                 "edit anything")


def _read_object(client: Client, obj: dict) -> dict:
    st, x = client.request("GET", obj["path"])
    if st != 200 or not isinstance(x, dict):
        raise CampaignAdminError(f"{obj['section']} {obj['key']} (id {obj['id']}): GET returned {st}"
                                 + auth_hint(st, "GET", obj["path"]))
    return norm_package(x) if obj["section"] == "packages" else norm_offer(x)


def edit_prepare(client: Client, man: Manifest, plan: dict, plan_sha: str, spec: dict, kind: str = "edit") -> dict:
    """Everything an edit will do, worked out and read back, with nothing
    written. The returned edit_sha256 covers the plan, the change list and the
    before-image of every object the edit will write."""
    _edit_ownership(client, man, plan, plan_sha)
    new_plan, changed, added = build_edit(plan, spec)
    cid = man.data["campaign"]["id"]
    currency = plan["campaign"]["currency"]
    package_ids = {e["key"]: e["id"] for e in man.data["packages"] if e.get("status") == "created" and e.get("id")}
    plan_pk = {p["key"]: p for p in plan["packages"]}
    old_of = {o["key"]: o for o in plan.get("offers", [])}
    new_pk = {p["key"]: p for p in new_plan["packages"]}
    new_of = {o["key"]: o for o in new_plan.get("offers", [])}
    touches_offers = bool(added) or any(s == "offers" for s, _ in changed)

    try:
        live_offers = client.paginate(f"/api/admin/campaigns/{cid}/offers/")
    except HttpStatusError as exc:
        if touches_offers or exc.status not in (404, 405):
            raise
        live_offers = []
    owned = {e["id"] for e in man.data["offers"] if e.get("status") == "created" and e.get("id") is not None}
    unowned = [{"id": x.get("id"), "name": x.get("name")} for x in live_offers if x.get("id") not in owned]
    for k in added:
        o = new_of[k]
        clash = [x for x in live_offers
                 if x.get("name") == o["name"] or (o.get("code") and x.get("code") == o["code"])]
        if clash or man.entry("offers", k):
            who = f"live offer {clash[0].get('id')} {clash[0].get('name')!r}" if clash else "a manifest entry"
            raise CampaignAdminError(f"add_offer {k!r}: its name or code is already taken by {who}; choose "
                                     "another. Nothing was written.")

    objects = []
    for section, key in changed:
        e = man.entry(section, key)
        if not e or e.get("status") != "created" or not e.get("id"):
            raise CampaignAdminError(
                f"{section} {key} is not something this run created (manifest status "
                f"{(e or {}).get('status')!r}); edit never touches an object the manifest does not own")
        part = "packages" if section == "packages" else "offers"
        obj = {"section": section, "key": key, "id": e["id"],
               "path": f"/api/admin/campaigns/{cid}/{part}/{e['id']}/"}
        st, x = client.request("GET", obj["path"])
        if st != 200 or not isinstance(x, dict):
            raise CampaignAdminError(f"{section} {key} (id {e['id']}): GET returned {st}; nothing was written"
                                     + auth_hint(st, "GET", obj["path"]))
        ok = package_identity_ok(e, x, plan_pk) if section == "packages" else offer_identity_ok(e, x, old_of)
        if not ok:
            raise CampaignAdminError(f"{section} {key} (id {e['id']}) identity mismatch; refusing to edit anything")
        if section == "packages":
            before = norm_package(x)
            old_price, new_price = money(D(plan_pk[key]["price"])), money(D(new_pk[key]["price"]))
            live_price = next((r["price"] for r in before["prices"] if r["currency"] == currency), None)
            if live_price != old_price:
                raise CampaignAdminError(
                    f"package {key} (id {e['id']}): its {currency} price is {live_price} live, {old_price} in "
                    "the plan. It was changed outside this skill; put it back or " + RECREATE)

            def rows(price, source):
                return [dict(r, price=price) if r.get("currency") == currency else dict(r) for r in source]
            # The request resends the rows as the store returned them, so a field
            # on a price row this tool does not model goes back untouched.
            raw = [r for r in x.get("prices") or [] if isinstance(r, dict)]
            obj.update(before=before, expected=dict(before, prices=rows(new_price, before["prices"])),
                       patch={"prices": rows(new_price, raw)}, restore={"prices": rows(old_price, raw)},
                       diff=[["price", old_price, new_price]])
        else:
            before = norm_offer(x)
            old, new = old_of[key], new_of[key]
            patch = _offer_patch(old, new, package_ids)
            problems = _offer_vs_plan(before, old, package_ids, "condition" in patch, "available" in patch)
            if problems:
                raise CampaignAdminError(f"offer {key} (id {e['id']}) cannot be edited as it stands:\n  - "
                                         + "\n  - ".join(problems)
                                         + f"\n  Nothing was written. Put the offer back, or {RECREATE}.")
            diff = []
            for label, a, b in (
                ("benefit.value", old["benefit"]["value"], new["benefit"]["value"]),
                ("benefit.price_rounding", old["benefit"].get("price_rounding"), new["benefit"].get("price_rounding")),
                ("condition.type", old["condition"]["type"], new["condition"]["type"]),
                ("condition.value", old["condition"].get("value"), new["condition"].get("value")),
                ("condition.package_keys", old["condition"]["package_keys"], new["condition"]["package_keys"]),
                ("available", _offer_live(old), _offer_live(new)),
            ):
                if a != b:
                    diff.append([label, a, b])
            obj.update(before=before, expected=_offer_expected(before, new, package_ids, patch), patch=patch,
                       restore=_offer_patch(new, old, package_ids), diff=diff)
        obj["before_sha256"] = canonical_sha256(obj["before"])
        objects.append(obj)

    # The create body carries `available: false` for an offer added switched off.
    # Its read-back proves it off; a PATCH follows only on a store that ignored
    # the field on create, so that store cannot leave it live unnoticed.
    adds = [{"key": k, "offer": new_of[k], "body": offer_body(new_of[k], package_ids),
             "paused": not _offer_live(new_of[k])} for k in added]
    edit_sha = canonical_sha256({"kind": kind, "plan_sha256": plan_sha, "spec": spec,
                                 "before": {f"{o['section']}:{o['key']}": o["before_sha256"] for o in objects}})
    return {"kind": kind, "spec": spec, "old_plan_sha256": plan_sha, "new_plan": new_plan,
            "new_plan_sha256": hashlib.sha256(json_bytes(new_plan)).hexdigest(),
            "objects": objects, "adds": adds, "unowned_offers": unowned,
            "preexisting_offer_ids": sorted(x.get("id") for x in live_offers if x.get("id") is not None),
            "edit_sha256": edit_sha, "campaign_id": cid}


def print_edit(prep: dict, plan: dict, man: Manifest) -> None:
    camp = man.data["campaign"]
    what = "Undo" if prep["kind"] == "undo" else "Edit"
    print(f"{what} target: {man.data['store_origin']} campaign {camp['id']} {camp.get('name')!r}")
    if prep["objects"]:
        print("Changes (old -> new):")
    for o in prep["objects"]:
        for label, a, b in o["diff"]:
            print(f"  {o['section'][:-1]} {o['key']} (id {o['id']})  {label}: {a} -> {b}")
    if prep["adds"]:
        print("Offers added (created with the availability shown; an added offer is live unless available "
              "is false):")
    for a in prep["adds"]:
        o = a["offer"]
        crit = f"qty>={o['condition']['value']}" if o["condition"]["type"] == "count" else "any"
        code = f" code={o['code']}" if o.get("offer_type") == "voucher" else ""
        note = "  created switched off" if a["paused"] else ""
        print(f"  {o['key']}  {o['name']}  {crit} on {o['condition']['package_keys']}  "
              f"{o['benefit']['type']} {o['benefit']['value']}%{code}{note}")
    print("Landed prices (before -> after):")
    for b, a in zip(plan.get("landed_prices", []), prep["new_plan"]["landed_prices"]):
        mark = "" if (b.get("unit_after"), b.get("order_total"), b.get("offer_key")) == \
            (a.get("unit_after"), a.get("order_total"), a.get("offer_key")) else "  *"
        print(f"  {a['tier']:<28} qty {a['qty']}  anchor {b['anchor']} -> {a['anchor']}  "
              f"-{b['pct']}% -> -{a['pct']}%  unit {b['unit_after']} -> {a['unit_after']}  "
              f"total {b['order_total']} -> {a['order_total']}  "
              f"priced by {b.get('offer_key') or 'no offer'} -> {a.get('offer_key') or 'no offer'}{mark}")
    if prep["unowned_offers"]:
        print("Live offers this run does not own (listed, never written; verify will report them):")
        for x in prep["unowned_offers"]:
            print(f"  offer {x['id']} {x['name']!r}")
    print("Requests this will send, in order (each object is re-read just before and just after):")
    i = 0
    for o in prep["objects"]:
        i += 1
        print(f"  {i:>2}. PATCH {o['path']}  {json.dumps(o['patch'])}")
    for a in prep["adds"]:
        i += 1
        print(f"  {i:>2}. POST /api/admin/campaigns/{prep['campaign_id']}/offers/  {json.dumps(a['body'])}")
        if a["paused"]:
            print('      then GET to prove available=false; PATCH {"available": false} only if the store '
                  "ignored it on create")
    if prep["adds"]:
        print("Undo of an added offer pauses it; edit never deletes. teardown removes it with the rest.")
    print(f"Edit SHA-256: {prep['edit_sha256']}")


def _journal(man: Manifest, bucket: str, label: str, status: str, scope: str = None) -> None:
    pe = man.data["pending_edit"]
    (pe[scope] if scope else pe)[bucket][label] = status
    man.save()


def edit_apply(client: Client, man: Manifest, plan_path: Path, plan_text: str, prep: dict,
               live_traffic: bool, undoes=None) -> None:
    """Run a prepared, approved edit: receipt first, then the journal, then the
    writes."""
    n = len(man.data.get("edits", [])) + 1
    name = f"edit-{n}-receipt.json"
    # A file already at this name belongs to an edit that stopped before it was
    # journalled, so it wrote nothing: the number is only taken once an edit is
    # recorded in the manifest, and the run-directory lock keeps two apart.
    path = man.path.parent / name
    receipt = {
        "edit": n, "kind": prep["kind"], "undoes": undoes, "run_id": man.data["run_id"], "created_at": utcnow(),
        "store_origin": man.data["store_origin"], "campaign_id": prep["campaign_id"],
        "edit_sha256": prep["edit_sha256"], "live_traffic_acknowledged": bool(live_traffic),
        "spec": prep["spec"], "old_plan_sha256": prep["old_plan_sha256"], "old_plan_text": plan_text,
        "new_plan_sha256": prep["new_plan_sha256"], "new_plan": prep["new_plan"],
        "preexisting_offer_ids": prep["preexisting_offer_ids"], "unowned_offers": prep["unowned_offers"],
        "objects": prep["objects"], "adds": prep["adds"],
    }
    atomic_write_json(path, receipt)
    man.data["pending_edit"] = {
        "edit": n, "kind": prep["kind"], "receipt": name, "started_at": utcnow(),
        "old_plan_sha256": prep["old_plan_sha256"], "new_plan_sha256": prep["new_plan_sha256"],
        "objects": {f"{o['section']}:{o['key']}": "pending" for o in prep["objects"]},
        "adds": {a["key"]: "pending" for a in prep["adds"]},
    }
    man.save()
    print(f"saved before-images to {path}")
    edit_run(client, man, plan_path, receipt)


APPLY_PAUSE_RETRY = "Re-run apply --resume to try the pause again."
EDIT_PAUSE_RETRY = "Re-run the same edit to try the pause again."
UNDO_PAUSE_RETRY = "Re-run the same undo to try the pause again."


def _settle_availability(client: Client, man: Manifest, cid, a: dict, package_ids: dict, expect_paused: bool,
                         *, requested_off: bool, retry_hint: str) -> None:
    """Bring a created offer to its intended availability and prove the whole
    offer by read-back. `a` is {"key", "offer"}: the plan offer as it was sent.

    The create POST carries `available: false` for a switched-off offer, so on
    a current store the first read already shows it off and nothing is
    written. Only when the read shows it live is it paused with a PATCH: a
    store that ignored the field on create (a build before the 2026-10-14 platform release),
    an old edit receipt whose POST never carried it, or rollback pausing an
    offer that was created live on purpose. `requested_off` says whether the
    POST asked for available=false; only then is the PATCH journalled as
    `available_patched` and reported as the store ignoring the field.
    `retry_hint` is the caller's own way to try the pause again."""
    e = man.entry("offers", a["key"])
    obj = {"section": "offers", "key": a["key"], "id": e["id"],
           "path": f"/api/admin/campaigns/{cid}/offers/{e['id']}/"}
    live = _read_object(client, obj)

    def problems_with(read, paused):
        found = _offer_vs_plan(read, dict(a["offer"], available=not paused), package_ids, True, expect_paused)
        if read["name"] != a["offer"]["name"]:
            found.append(f"name is {read['name']!r}, not the {a['offer']['name']!r} that was sent")
        return found

    if expect_paused and live["available"] is not False:
        # Identity and fields first: nothing is written to an offer that is not
        # the one this edit created, as it was created.
        early = problems_with(live, False)
        if early:
            raise CampaignAdminError(f"offer {a['key']} (id {e['id']}) is not what this edit created; it was "
                                     "not paused or changed:\n  - " + "\n  - ".join(early))
        status, resp = client.request("PATCH", obj["path"], {"available": False})
        if status != 200:
            raise CampaignAdminError(
                f"offer {a['key']} (id {e['id']}) was created and is LIVE, but pausing it returned {status}: "
                f"{_short(resp)}; not retried. {retry_hint}"
                + auth_hint(status, "PATCH", obj["path"]))
        live = _read_object(client, obj)
        problems = problems_with(live, expect_paused)
        if not problems and requested_off:
            # Journalled only once the read-back proves the pause, so the manifest
            # never claims a settle that did not happen.
            man.mark("offers", a["key"], available_patched=True)
            print(f"offer {a['key']} (id {e['id']}): this store ignored available=false on create (build "
                  "predates the 2026-10-14 platform release); paused with a PATCH and read back")
    else:
        problems = problems_with(live, expect_paused)
    if problems:
        raise CampaignAdminError(f"offer {a['key']} (id {e['id']}) was created but its read-back is not what "
                                 "was intended; stopped, not retried:\n  - " + "\n  - ".join(problems))
    man.mark("offers", a["key"], pause_pending=False)


def edit_run(client: Client, man: Manifest, plan_path: Path, receipt: dict) -> None:
    """Carry an edit from wherever its journal says it is to done. Each object
    is classified by what the store shows now: the intended result means done,
    the saved before-image means write, anything else stops."""
    pe = man.data["pending_edit"]
    cid = man.data["campaign"]["id"]
    undo_hint = f" Roll back with: {PROG} edit --manifest {man.path} --plan {plan_path} --undo " \
                f"{man.path.parent / pe['receipt']}"
    for obj in receipt["objects"]:
        label = f"{obj['section']}:{obj['key']}"
        live = _read_object(client, obj)
        if pe["objects"].get(label) == "verified":
            # Written and proven on an earlier run. It is read again so the plan
            # is never committed over a store that has moved since.
            if live != obj["expected"]:
                raise CampaignAdminError(
                    f"{label} (id {obj['id']}) was edited and verified, and has changed again since. The "
                    "plan was not rewritten." + undo_hint)
            continue
        if live != obj["expected"]:
            if live != obj["before"]:
                raise CampaignAdminError(
                    f"{label} (id {obj['id']}) changed since it was read: it is neither the saved "
                    "before-image nor this edit's result. Nothing was written to it." + undo_hint)
            _journal(man, "objects", label, "sending")
            status, resp = client.request("PATCH", obj["path"], obj["patch"])
            if status != 200:
                raise CampaignAdminError(
                    f"PATCH {obj['path']} returned {status}: {_short(resp)}; not retried. Re-run the same "
                    "edit to continue." + undo_hint + auth_hint(status, "PATCH", obj["path"]))
            live = _read_object(client, obj)
            if live != obj["expected"]:
                raise CampaignAdminError(
                    f"PATCH {obj['path']} answered 200 but the read-back is not the intended state; stopped, "
                    f"not retried.\n  intended: {json.dumps(obj['expected'], sort_keys=True)}\n  live:     "
                    f"{json.dumps(live, sort_keys=True)}\n " + undo_hint)
            print(f"edited {obj['section'][:-1]} {obj['key']} (id {obj['id']})")
        _journal(man, "objects", label, "verified")

    package_ids = {e["key"]: e["id"] for e in man.data["packages"] if e.get("status") == "created" and e.get("id")}
    for a in receipt["adds"]:
        if pe["adds"].get(a["key"]) == "verified":
            continue
        e = man.entry("offers", a["key"])
        if not (e and e.get("status") == "created" and e.get("id")):
            # A journalled entry with no id is a POST whose answer was lost: look
            # for it before sending another.
            hit = find_added_offer(client, cid, man, receipt, a["offer"]["name"]) if e else None
            if hit:
                man.mark("offers", a["key"], status="created", id=hit["id"], name=hit.get("name"),
                         intent=None, reconciled=True)
            elif not create_offer(client, man, cid, a["offer"], package_ids, pause_pending=a["paused"]):
                raise CampaignAdminError("the offers endpoint answered 404/405: this store does not accept "
                                         "offers over the API, so one cannot be added here." + undo_hint)
        # An old receipt's POST body never carried `available`, so its pause is a
        # planned PATCH and not a store ignoring the field.
        _settle_availability(client, man, cid, a, package_ids, a["paused"],
                             requested_off=a["body"].get("available") is False, retry_hint=EDIT_PAUSE_RETRY)
        _journal(man, "adds", a["key"], "verified")

    # Plan first, then the manifest's hash. A stop between the two leaves the new
    # plan on disk and pending_edit naming its hash, which this function accepts.
    atomic_write_bytes(plan_path, json_bytes(receipt["new_plan"]))
    man.data["plan_sha256"] = pe["new_plan_sha256"]
    man.data.setdefault("edits", []).append({
        "edit": pe["edit"], "kind": pe.get("kind", "edit"), "receipt": pe["receipt"], "applied_at": utcnow(),
        "edit_sha256": receipt["edit_sha256"], "old_plan_sha256": pe["old_plan_sha256"],
        "new_plan_sha256": pe["new_plan_sha256"]})
    del man.data["pending_edit"]
    man.save()


def inverse_spec(receipt: dict) -> dict:
    """The edit file that puts back what a finished edit changed. Fields return
    to their saved values; an offer the edit added is paused, never deleted."""
    old = json.loads(receipt["old_plan_text"])
    new = receipt["new_plan"]
    old_pk = {p["key"]: p for p in old["packages"]}
    old_of = {o["key"]: o for o in old.get("offers", [])}
    new_of = {o["key"]: o for o in new.get("offers", [])}
    ops = []
    for p in new["packages"]:
        if p["price"] != old_pk[p["key"]]["price"]:
            ops.append({"op": "set_package_price", "package_keys": [p["key"]], "price": old_pk[p["key"]]["price"]})
    for k, o in old_of.items():
        n = new_of[k]
        ben = {}
        if o["benefit"]["value"] != n["benefit"]["value"]:
            ben["value"] = o["benefit"]["value"]
        if (o["benefit"].get("price_rounding") or None) != (n["benefit"].get("price_rounding") or None):
            ben["price_rounding"] = o["benefit"].get("price_rounding") or None
        if ben:
            ops.append(dict({"op": "set_offer_benefit", "offer_key": k}, **ben))
        if (o["condition"]["type"], o["condition"].get("value")) != (n["condition"]["type"], n["condition"].get("value")):
            cond = {"op": "set_offer_condition", "offer_key": k, "type": o["condition"]["type"]}
            if o["condition"]["type"] == "count":
                cond["value"] = o["condition"]["value"]
            ops.append(cond)
        if o["condition"]["package_keys"] != n["condition"]["package_keys"]:
            ops.append({"op": "set_offer_scope", "offer_key": k, "package_keys": o["condition"]["package_keys"]})
        if _offer_live(o) != _offer_live(n):
            ops.append({"op": "set_offer_available", "offer_key": k, "available": _offer_live(o)})
    for a in receipt.get("adds", []):
        if _offer_live(new_of[a["key"]]):
            ops.append({"op": "set_offer_available", "offer_key": a["key"], "available": False})
    if not ops:
        raise CampaignAdminError("nothing to undo: that edit only added offers that are already paused")
    return {"operations": ops, "note": f"undo of edit {receipt['edit']}"}


def rollback_prepare(client: Client, man: Manifest, receipt: dict) -> dict:
    """What rolling back an unfinished edit will do, from the journal and the
    live state. Nothing is written and nothing is ever created."""
    pe = man.data["pending_edit"]
    cid = man.data["campaign"]["id"]
    actions = []
    for obj in receipt["objects"]:
        label = f"{obj['section']}:{obj['key']}"
        if pe["objects"].get(label) == "pending":
            actions.append([label, "leave", "this edit never wrote to it"])
            continue
        live = _read_object(client, obj)
        if live == obj["before"]:
            actions.append([label, "none", "already at its saved before-image"])
        elif live == obj["expected"]:
            actions.append([label, "restore", json.dumps(obj["restore"])])
        else:
            raise CampaignAdminError(
                f"{label} (id {obj['id']}) is neither its saved before-image nor this edit's result: it was "
                "changed elsewhere. Rollback will not guess. Set it by hand to one or the other, then re-run.")
    for a in receipt["adds"]:
        e = man.entry("offers", a["key"])
        if e and e.get("status") == "created" and e.get("id"):
            actions.append([f"offers:{a['key']}", "pause", f"created as id {e['id']}; kept and paused"])
        elif e and find_added_offer(client, cid, man, receipt, a["offer"]["name"]):
            actions.append([f"offers:{a['key']}", "claim", "created but its answer was lost; claimed, kept and paused"])
        else:
            actions.append([f"offers:{a['key']}", "drop", "never created; removed from the manifest"])
    return {"actions": actions,
            "sha256": canonical_sha256({"rollback_of": receipt["edit_sha256"],
                                        "actions": [a[:2] for a in actions]})}


def rollback_execute(client: Client, man: Manifest, plan_path: Path, receipt: dict, prep: dict) -> None:
    pe = man.data["pending_edit"]
    cid = man.data["campaign"]["id"]
    if "rollback" not in pe:
        pe["rollback"] = {"approved_sha256": prep["sha256"], "started_at": utcnow(), "objects": {},
                          "adds": {}, "plan_sha256": None}
        man.save()
    rb = pe["rollback"]
    by_label = {f"{o['section']}:{o['key']}": o for o in receipt["objects"]}
    adds = {f"offers:{a['key']}": a for a in receipt["adds"]}
    package_ids = {e["key"]: e["id"] for e in man.data["packages"] if e.get("status") == "created" and e.get("id")}
    kept, dropped = [], []
    for label, action, _ in prep["actions"]:
        if label in by_label:
            obj = by_label[label]
            if action == "restore":
                # Same rule as a forward write: re-read just before it, and never
                # overwrite a state this edit did not leave.
                if _read_object(client, obj) != obj["expected"]:
                    raise CampaignAdminError(
                        f"{label} (id {obj['id']}) changed since the rollback preview read it; nothing was "
                        "written to it. Re-run the undo to see where it stands.")
                status, resp = client.request("PATCH", obj["path"], obj["restore"])
                if status != 200:
                    raise CampaignAdminError(f"PATCH {obj['path']} returned {status}: {_short(resp)}; not "
                                             "retried. Re-run the same undo to continue."
                                             + auth_hint(status, "PATCH", obj["path"]))
                live = _read_object(client, obj)
                if live != obj["before"]:
                    raise CampaignAdminError(
                        f"PATCH {obj['path']} answered 200 but the read-back is not the saved before-image; "
                        f"stopped, not retried.\n  before: {json.dumps(obj['before'], sort_keys=True)}\n  "
                        f"live:   {json.dumps(live, sort_keys=True)}")
                print(f"restored {obj['section'][:-1]} {obj['key']} (id {obj['id']})")
            _journal(man, "objects", label, "done" if action != "leave" else "left", scope="rollback")
            continue
        a = adds[label]
        if action == "drop":
            entry = man.entry("offers", a["key"])
            if entry is not None:
                man.data["offers"].remove(entry)
            dropped.append(a["key"])
            _journal(man, "adds", a["key"], "dropped", scope="rollback")
            continue
        if action == "claim":
            hit = find_added_offer(client, cid, man, receipt, a["offer"]["name"])
            if not hit:
                raise CampaignAdminError(f"offer {a['key']} was live a moment ago and is now gone; re-run the undo")
            man.mark("offers", a["key"], status="created", id=hit["id"], name=hit.get("name"),
                     intent=None, reconciled=True)
        # Rollback pauses on purpose, whatever the create asked for.
        _settle_availability(client, man, cid, a, package_ids, True, requested_off=False,
                             retry_hint=UNDO_PAUSE_RETRY)
        kept.append(a)
        _journal(man, "adds", a["key"], "paused", scope="rollback")

    # The plan a rollback leaves is the old plan, plus any offer the edit did
    # create, kept and paused. It is a third plan, so its hash is journalled
    # before the file is replaced.
    if kept:
        plan = json.loads(receipt["old_plan_text"])
        for a in kept:
            plan.setdefault("offers", []).append(dict(a["offer"], available=False))
        raw = json_bytes(plan)
    else:
        raw = receipt["old_plan_text"].encode()
    sha = hashlib.sha256(raw).hexdigest()
    name = f"edit-{pe['edit']}-rollback.json"
    atomic_write_json(man.path.parent / name, {
        "edit": pe["edit"], "run_id": man.data["run_id"], "rolled_back_at": utcnow(),
        "approved_sha256": rb["approved_sha256"], "actions": prep["actions"],
        "kept_added_offers": [a["key"] for a in kept], "dropped_added_offers": dropped,
        "plan_sha256": sha, "plan_text": raw.decode()})
    rb["plan_sha256"] = sha
    man.save()
    atomic_write_bytes(plan_path, raw)
    man.data["plan_sha256"] = sha
    man.data.setdefault("edits", []).append({
        "edit": pe["edit"], "kind": "rolled_back", "receipt": pe["receipt"], "rollback": name,
        "rolled_back_at": utcnow(), "old_plan_sha256": pe["old_plan_sha256"], "new_plan_sha256": sha,
        "kept_added_offers": [a["key"] for a in kept], "dropped_added_offers": dropped})
    del man.data["pending_edit"]
    man.save()


def print_rollback(prep: dict, man: Manifest, receipt: dict) -> None:
    camp = man.data["campaign"]
    print(f"Rollback target: {man.data['store_origin']} campaign {camp['id']} {camp.get('name')!r}, "
          f"unfinished edit {receipt['edit']}")
    for label, action, detail in prep["actions"]:
        print(f"  {label}  {action}  {detail}")
    print("Rollback never creates or deletes anything. An offer the edit created is kept and paused.")


def _unchanged_under_lock(man: Manifest) -> None:
    """With the run lock held, the manifest on disk must still be the one this
    command read and previewed from. Nothing that respects the lock can have moved
    it, so this is the lock's own invariant, checked rather than assumed."""
    if load_json(man.path) != man.data:
        raise CampaignAdminError("the run manifest changed while this edit was being prepared (another "
                                 "command wrote it); nothing was written. Preview again.")


def run_edit(args) -> int:
    """`edit` under the run-directory lock, which it holds for the whole command:
    one writer per run, whichever subcommand it is, and the receipt number an edit
    picks cannot be picked twice."""
    man_path = guard_manifest_path(args.manifest)
    # A clone manifest is refused before the lock or any receipt exists; to change
    # the copy, adopt it by its new id and use the update path.
    if Manifest.load(man_path).data.get("kind") == "clone":
        raise CampaignAdminError("in-place edits of a cloned campaign are not supported; adopt the copy by "
                                 "its id (adopt --store <slug> --campaign <id>) and use the update path")
    if not args.plan:
        raise CampaignAdminError("creation manifests require --plan")
    with run_lock(run_dir_for(man_path)):
        return _edit_cmd(args, man_path)


def _edit_cmd(args, man_path: Path) -> int:
    plan_path = Path(args.plan).expanduser()
    if plan_path.is_symlink():
        raise CampaignAdminError(f"plan {plan_path} is a symlink; refusing to write through it")
    # open_run first: it finishes a promotion an update left half-done, refuses while
    # an update is in flight, and only then reads the plan, so an edit never works
    # from bytes the run has already moved past.
    man, plan, plan_sha, plan_path = open_run(args.plan, man_path, guard=False,
                                              allow_pending_edit=True)
    plan_text = plan_path.read_bytes().decode()
    if hashlib.sha256(plan_text.encode()).hexdigest() != plan_sha:
        raise CampaignAdminError(f"{plan_path} changed while it was being read; run the command again")
    errs = validate_plan(plan, for_create=False)
    if errs:
        raise CampaignAdminError("plan is invalid, cannot edit:\n  - " + "\n  - ".join(errs))
    if manifest_origin(man) == "adopted":
        # edit proves a change by comparing the live object with the plan and then
        # recomputing the landed prices from it. An adopted plan describes a campaign
        # built elsewhere: it carries no landed rows to recompute, and its offers were
        # never priced by this skill, so there is nothing for the proof to rest on.
        raise CampaignAdminError(
            f"{man.path} was adopted from an existing campaign, not created by a run; edit changes a "
            "campaign this skill built and proves it against the plan's landed prices, which an adopted "
            "plan does not have. Change an adopted campaign with diff and update.")
    pe = man.data.get("pending_edit")
    if args.changes and args.undo:
        raise CampaignAdminError("pass --changes or --undo, not both")
    if not args.changes and not args.undo and not pe:
        raise CampaignAdminError("pass --changes <edit file> to edit, or --undo <receipt> to undo an edit")
    client = _client_for(plan["store_slug"])
    base = f"{PROG} edit --manifest {man_path} --plan {plan_path}"

    def gate(sha, command, extra=""):
        if args.yes and args.edit_sha256 == sha:
            return True
        print(f"\nNOT APPLIED: nothing was written.{extra} Approve this exact change with:\n  "
              f"{command} --yes --edit-sha256 {sha}", file=sys.stderr)
        return False

    if args.undo:
        receipt = load_json(args.undo)
        if receipt.get("run_id") != man.data.get("run_id"):
            raise CampaignAdminError(f"{args.undo} is not a receipt of this run")
        if pe and pe.get("edit") == receipt.get("edit"):
            _edit_ownership(client, man, plan, plan_sha, accepted=pending_edit_hashes(man))
            receipt = load_edit_receipt(man, pe)
            prep = rollback_prepare(client, man, receipt)
            print_rollback(prep, man, receipt)
            # A rollback that was approved and then interrupted continues under
            # that approval: its remaining actions shrink as it progresses.
            sha = (pe.get("rollback") or {}).get("approved_sha256") or prep["sha256"]
            print(f"Edit SHA-256: {sha}")
            if not gate(sha, f"{base} --undo {args.undo}"):
                return 2
            _unchanged_under_lock(man)
            rollback_execute(client, man, plan_path, receipt, prep)
            print(f"\nDONE: edit {receipt['edit']} rolled back; plan and manifest are in line")
            return 0
        if pe:
            raise CampaignAdminError(PENDING_EDIT_MSG + f" (edit {pe.get('edit')}) before undoing another.")
        done = [x for x in man.data.get("edits", []) if x.get("kind") != "rolled_back"]
        last = man.data.get("edits", [])[-1] if man.data.get("edits") else None
        if not last or last not in done or last.get("edit") != receipt.get("edit") \
                or receipt.get("new_plan_sha256") != man.data["plan_sha256"]:
            raise CampaignAdminError(
                f"edit {receipt.get('edit')} is not this run's most recent applied edit; undo works "
                "backwards from the latest one")
        spec, kind, undoes = inverse_spec(receipt), "undo", receipt["edit"]
        command = f"{base} --undo {args.undo}"
    elif pe:
        if pe.get("rollback"):
            raise CampaignAdminError(
                f"edit {pe.get('edit')} is being rolled back; finish with: {base} --undo "
                f"{man_path.parent / pe['receipt']}")
        receipt = load_edit_receipt(man, pe)
        if args.changes and load_json(args.changes) != receipt["spec"]:
            raise CampaignAdminError(PENDING_EDIT_MSG + " before starting a different one.")
        _edit_ownership(client, man, plan, plan_sha,
                        accepted={pe["old_plan_sha256"], pe["new_plan_sha256"]})
        print(f"Edit {pe['edit']} is unfinished. Recorded progress:")
        for label, st in list(pe["objects"].items()) + [(f"offers:{k} (added)", v) for k, v in pe["adds"].items()]:
            print(f"  {label}  {st}")
        print(f"Edit SHA-256: {receipt['edit_sha256']}")
        resume = base + (f" --changes {args.changes}" if args.changes else "")
        if not gate(receipt["edit_sha256"], resume, " This continues the edit that was already approved."):
            return 2
        _unchanged_under_lock(man)
        edit_run(client, man, plan_path, receipt)
        print(f"\nDONE: edit {receipt['edit']} finished; plan and manifest are in line. Run verify.")
        return 0
    else:
        spec, kind, undoes = load_json(args.changes), "edit", None
        command = f"{base} --changes {args.changes}"

    prep = edit_prepare(client, man, plan, plan_sha, spec, kind=kind)
    print_edit(prep, plan, man)
    if not gate(prep["edit_sha256"], command + " --live-traffic <yes|no>"):
        return 2
    if args.live_traffic is None:
        print("\nNOT APPLIED: nothing was written. Say whether a funnel is sending shoppers to this campaign "
              "right now with --live-traffic yes or --live-traffic no; the answer is recorded in the receipt.",
              file=sys.stderr)
        return 2
    _unchanged_under_lock(man)
    edit_apply(client, man, plan_path, plan_text, prep, args.live_traffic == "yes", undoes=undoes)
    n = man.data["edits"][-1]["edit"]
    print(f"\nDONE: edit {n} applied; plan and manifest are in line. Run verify.")
    print(f"  undo with: {base} --undo {man_path.parent / man.data['edits'][-1]['receipt']}")
    return 0


# --------------------------------------------------------------------------- #
# Clone: immutable approval, single-attempt journal and destination ownership.
# --------------------------------------------------------------------------- #

CLONE_SETTINGS = ("currency", "additional_currencies", "language",
                  "available_shipping_countries", "payment_gateway_group_id",
                  "available_payment_methods", "available_express_payment_methods",
                  "paypal_account_id", "statement_descriptor")
CLONE_SETS = ("additional_currencies", "available_shipping_countries",
              "available_payment_methods", "available_express_payment_methods")
CLONE_COLLECTIONS = {"packages": "packages", "shipping_methods": "shipping-methods", "offers": "offers"}


def clone_get(client, path):
    status, body = client.request("GET", path, clone_decode=True)
    if status != 200 or not isinstance(body, (dict, list)):
        shape = "no JSON object" if status == 200 else "an error"
        raise CampaignAdminError(f"clone read failed: GET {path} returned {status} with {shape}; "
                                 "response body not displayed" + auth_hint(status, "GET", path))
    return body


def clone_list(client, path):
    rows, seen = [], set()
    expected_count = None
    for _ in range(MAX_PAGES):
        if path in seen:
            raise CampaignAdminError("clone collection pagination loop")
        seen.add(path)
        body = clone_get(client, path)
        if isinstance(body, list):
            page, nxt = body, None
        elif "results" in body:
            page, nxt = body["results"], body.get("next")
            if "count" in body:
                count = body["count"]
                if (isinstance(count, bool) or not isinstance(count, int) or count < 0
                        or (expected_count is not None and count != expected_count)):
                    raise CampaignAdminError("clone collection count is invalid or changed during pagination")
                expected_count = count
        else:
            raise CampaignAdminError("clone collection response is incomplete")
        if not isinstance(page, list) or any(not isinstance(x, dict) for x in page):
            raise CampaignAdminError("clone collection rows are invalid")
        rows.extend(page)
        if expected_count is not None and len(rows) > expected_count:
            raise CampaignAdminError("clone collection exceeds its advertised count")
        if nxt is None:
            if expected_count is not None and len(rows) != expected_count:
                raise CampaignAdminError("clone collection is incomplete: advertised count differs from rows read")
            return rows
        if not isinstance(nxt, str) or not nxt:
            raise CampaignAdminError("clone collection next link is invalid")
        path = nxt
    raise CampaignAdminError("clone collection exceeded pagination limit")


def clone_campaigns(client):
    rows = clone_list(client, "/api/admin/campaigns/")
    for row in rows:
        clone_require(row, ("id", "name", "created_at"), "campaign list")
        clone_id(row["id"])
        if not isinstance(row["name"], str) or not _parse_instant(row["created_at"]):
            raise CampaignAdminError("clone campaign list identity is incomplete")
    return rows


def clone_require(obj, fields, label):
    if not isinstance(obj, dict) or any(k not in obj for k in fields):
        raise CampaignAdminError(f"{label}: missing required preservation fields")


def clone_id(value):
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise CampaignAdminError("clone response has an invalid reference ID")
    return value


def clone_number(value):
    try:
        number = Decimal(str(value))
        if not number.is_finite():
            raise InvalidOperation
        # Decimal.normalize() rounds at the active context precision. Avoid it.
        if number == 0:
            return "0"
        text = format(number, "f")
        return text.rstrip("0").rstrip(".") if "." in text else text
    except (InvalidOperation, ValueError):
        raise CampaignAdminError("clone response has an invalid decimal value")


def clone_set(values):
    if not isinstance(values, list):
        raise CampaignAdminError("clone response has an invalid set-valued field")
    out = []
    for value in values:
        if isinstance(value, dict):
            value = value.get("code")
        if not isinstance(value, str) or not value:
            raise CampaignAdminError("clone response has an invalid set member")
        out.append(value)
    return sorted(set(out))


def clone_prices(rows, currency):
    if not isinstance(rows, list):
        raise CampaignAdminError("clone response has no prices")
    result = []
    for row in rows:
        clone_require(row, ("currency", "price"), "price")
        if not isinstance(row["currency"], str) or not row["currency"]:
            raise CampaignAdminError("clone price currency is invalid")
        price = {"currency": row["currency"], "price": clone_number(row["price"])}
        if "price_recurring" in row:
            price["price_recurring"] = (None if row["price_recurring"] is None
                                        else clone_number(row["price_recurring"]))
        result.append(price)
    codes = [r["currency"] for r in result]
    if currency not in codes or len(set(codes)) != len(codes):
        raise CampaignAdminError("clone prices omit campaign currency or repeat a currency")
    return sorted(result, key=lambda r: r["currency"])


def clone_resource(section, row, currency):
    clone_require(row, ("id",), section)
    result = {"id": clone_id(row["id"])}
    if section in ("packages", "shipping_methods"):
        fields = ("name", "product_variant_id", "prices") if section == "packages" else ("shipping_method", "prices")
        clone_require(row, fields, section)
        result.update({k: row[k] for k in fields if k != "prices"})
        if section == "packages":
            # Subscription billing is part of what the copy must preserve.
            for k in ("is_recurring", "interval", "interval_count"):
                if k in row:
                    result[k] = row[k]
        result["prices"] = clone_prices(row["prices"], currency)
        return result
    clone_require(row, ("name", "offer_type", "code", "available", "condition", "benefit"), "offer")
    if not isinstance(row["available"], bool):
        raise CampaignAdminError("offer availability is missing or invalid")
    result.update({k: row[k] for k in ("name", "offer_type", "code", "available")})
    cond, benefit = row["condition"], row["benefit"]
    clone_require(cond, ("type", "value", "all_packages", "packages"), "offer condition")
    clone_require(benefit, ("type", "value", "price_rounding"), "offer benefit")
    if not isinstance(cond["all_packages"], bool) or not isinstance(cond["packages"], list):
        raise CampaignAdminError("offer package scope is unavailable")
    result["condition"] = {"type": cond["type"],
                           "value": None if cond["value"] is None else clone_number(cond["value"]),
                           "all_packages": cond["all_packages"],
                           "package_ids": None}
    if any(not isinstance(p, dict) or "id" not in p for p in cond["packages"]):
        raise CampaignAdminError("offer package scope has an entry without an id")
    scope = [clone_id(p["id"]) for p in cond["packages"]]
    if len(set(scope)) != len(scope):
        raise CampaignAdminError("offer package scope lists the same package twice")
    result["condition"]["package_ids"] = sorted(set(scope))
    result["benefit"] = {"type": benefit["type"], "value": clone_number(benefit["value"]),
                         "price_rounding": None if benefit["price_rounding"] in (None, "")
                         else clone_number(benefit["price_rounding"])}
    return result


def clone_read(client, cid):
    base = f"/api/admin/campaigns/{clone_id(cid)}/"
    campaign = clone_get(client, base)
    clone_require(campaign, ("id", "name", "created_at", "api_key") + CLONE_SETTINGS, "campaign")
    if (campaign["id"] != cid or not _parse_instant(campaign["created_at"])
            or not isinstance(campaign["name"], str) or not campaign["name"]
            or not isinstance(campaign["api_key"], str) or not campaign["api_key"]):
        raise CampaignAdminError("clone campaign identity is incomplete")
    settings = {k: clone_set(campaign[k]) if k in CLONE_SETS else campaign[k] for k in CLONE_SETTINGS}
    snapshot = {"settings": settings}
    for section, part in CLONE_COLLECTIONS.items():
        rows = []
        for row in clone_list(client, base + part + "/"):
            if section == "offers":
                if row.get("is_removed") is True:
                    continue
                rid = clone_id(row.get("id"))
                row = clone_get(client, base + f"offers/{rid}/")
                if not isinstance(row, dict) or row.get("id") != rid:
                    raise CampaignAdminError("offer detail reference ID differs from its list entry")
                if row.get("is_removed") is True:
                    continue
            rows.append(clone_resource(section, row, settings["currency"]))
        ids = [r["id"] for r in rows]
        if len(set(ids)) != len(ids):
            raise CampaignAdminError("clone collection contains duplicate reference IDs")
        snapshot[section] = sorted(rows, key=lambda r: r["id"])
    return campaign, snapshot


def clone_approval(client, slug, source, name):
    campaign, snapshot = clone_read(client, source)
    server_name = campaign["name"] + "-COPY"
    requests = [{"method": "POST", "path": f"/api/admin/campaigns/{source}/clone/", "body": None}]
    if name is not None:
        requests.append({"method": "PATCH", "path": "/api/admin/campaigns/{new_id}/", "body": {"name": name}})
    return {"version": 1, "store_slug": slug, "store_origin": slug_to_origin(slug),
            "source_campaign_id": source, "source_name": campaign["name"],
            "source_created_at": _parse_instant(campaign["created_at"]).astimezone(timezone.utc).isoformat(),
            "snapshot": snapshot, "requested_name": name, "server_name": server_name, "requests": requests}


def clone_preview(approval, args):
    sha = canonical_sha256(approval)
    print(json.dumps(approval, indent=2, sort_keys=True))
    print("Clone preserves funnel package/shipping/offer reference IDs and discount codes; it gets a new campaign key.")
    print("Server resets usage counters and disables retail price/quantity. These are not normally exposed by the API.")
    print("The clone POST has no body. Store deployment must support this route. There is no source revision precondition.")
    cmd = [PROG, "clone", "--store", approval["store_slug"], "--source", str(approval["source_campaign_id"])]
    if approval["requested_name"] is not None:
        cmd += ["--name", approval["requested_name"]]
    if args.out:
        cmd += ["--out", args.out]
    if args.resume:
        cmd += ["--resume", args.resume]
    print("Approve: " + shlex.join(cmd + ["--yes", "--clone-sha256", sha]))
    print(f"NOT APPLIED: pass --yes --clone-sha256 {sha} to send the clone request; nothing was sent.",
          file=sys.stderr)


def validate_clone(man, client):
    d = man.data
    a = d.get("clone_approval")
    if d.get("kind") != "clone":
        raise CampaignAdminError("creation manifests require --plan")
    if not isinstance(a, dict) or a.get("version") != 1 or canonical_sha256(a) != d.get("clone_sha256"):
        raise CampaignAdminError("clone approval hash is invalid")
    if d.get("plan_sha256") is not None:
        raise CampaignAdminError("clone manifest must not carry a plan hash")
    if check_origin_binding(d, "clone manifest") != client.origin or any(
            d.get(k) != a.get(k) for k in ("store_slug", "store_origin", "source_campaign_id", "source_name")) or not (
            d.get("source_created_at") and a.get("source_created_at")
            and same_instant(d["source_created_at"], a["source_created_at"])):
        raise CampaignAdminError("clone store/source binding differs")
    clone_id(d["source_campaign_id"])
    if d.get("campaign", {}).get("id") == d["source_campaign_id"]:
        raise CampaignAdminError("source campaign cannot be the clone destination")
    request = d.get("clone_request", {})
    if request.get("status") == "not_sent" and (request.get("attempted_at") or request.get("attempt_deadline")
                                                or d.get("campaign", {}).get("id")):
        raise CampaignAdminError("clone journal has attempt evidence despite not_sent; resolve manually; POST will not be repeated")
    if request.get("status") == "confirmed":
        campaign = d.get("campaign", {})
        clone_id(campaign.get("id"))
        if not _parse_instant(campaign.get("created_at")) or not campaign.get("api_key"):
            raise CampaignAdminError("confirmed clone has incomplete destination identity")
    if d.get("rename", {}).get("name") != a["requested_name"]:
        raise CampaignAdminError("clone rename differs from approval")
    return a


def clone_identity(live, man):
    c, a = man.data["campaign"], man.data["clone_approval"]
    return (isinstance(live, dict) and live.get("id") == c.get("id")
            and live.get("id") != a["source_campaign_id"]
            and _parse_instant(c.get("created_at")) is not None
            and _parse_instant(live.get("created_at")) is not None
            and same_instant(live.get("created_at"), c.get("created_at"))
            and live.get("name") in {a["server_name"], a["requested_name"] or a["server_name"]})


def clone_compare(expected, actual):
    checks = []
    def add(name, match):
        checks.append({"check": name, "result": "PASS" if match else "FAIL",
                       "detail": "matches approved snapshot" if match else "differs from approved snapshot"})
    for key in CLONE_SETTINGS:
        add("settings." + key, expected["settings"].get(key) == actual["settings"].get(key))
    currencies = set(expected["settings"]["additional_currencies"] + [expected["settings"]["currency"]])
    for section in CLONE_COLLECTIONS:
        want = {r["id"]: r for r in expected[section]}
        got = {r["id"]: r for r in actual[section]}
        add(section + ".reference_ids", want.keys() == got.keys())
        for rid, row in want.items():
            other = got.get(rid, {})
            for field, value in row.items():
                if field == "prices":
                    prices = {p["currency"]: p for p in other.get("prices", [])}
                    match = all(prices.get(p["currency"]) == p for p in value if p["currency"] in currencies)
                else:
                    match = other.get(field) == value
                add(f"{section}.{rid}.{field}", match)
    return checks


def clone_inventory(man, snapshot):
    """Own only the reference ids the approved source snapshot listed. Anything else
    under the destination (a dashboard addition after the clone) is never claimed,
    so teardown cannot delete it; parity reports it as an extra."""
    approved = man.data["clone_approval"]["snapshot"]
    for section in CLONE_COLLECTIONS:
        owned = {row["id"] for row in approved[section]}
        man.data[section] = [dict(row, key=f"{section}-{row['id']}", origin="cloned", status="created")
                             for row in snapshot[section] if row["id"] in owned]
    man.data["inventory_complete"] = True
    man.save()


def clone_record(man, campaign):
    a = man.data["clone_approval"]
    clone_require(campaign, ("id", "name", "created_at", "api_key"), "clone response")
    cid = clone_id(campaign["id"])
    # A campaign that existed before the POST can never be this run's copy, whatever the
    # status said; refusing it leaves the request uncertain for recovery to settle.
    preexisting = set(man.data["clone_request"].get("preexisting_ids") or [])
    if (cid == a["source_campaign_id"] or cid in preexisting or not _parse_instant(campaign["created_at"])
            or not isinstance(campaign["api_key"], str) or not campaign["api_key"]
            or campaign["name"] not in {a["server_name"], a["requested_name"] or a["server_name"]}):
        raise CampaignAdminError("clone response identity is invalid; resolve uncertain request manually")
    man.data["campaign"] = {k: campaign[k] for k in ("id", "name", "created_at", "api_key")}
    man.data["campaign"].update(status="created", key="campaign")
    man.data["clone_request"].update(status="confirmed", resolved_at=utcnow())
    man.save()


def clone_recover(client, man):
    a, request = man.data["clone_approval"], man.data["clone_request"]
    start, end = _parse_instant(request.get("attempted_at")), _parse_instant(request.get("attempt_deadline"))
    if not start or not end or end != start + timedelta(seconds=TIMEOUT + 60) or "preexisting_ids" not in request:
        raise CampaignAdminError("uncertain clone has no valid persisted attempt window; resolve manually; POST will not be repeated")
    excluded = set(request["preexisting_ids"]) | {a["source_campaign_id"]}
    candidates = []
    for row in clone_campaigns(client):
        at = _parse_instant(row.get("created_at"))
        if (row.get("id") not in excluded and row.get("name") in {a["server_name"], a["requested_name"] or a["server_name"]}
                and at and start - timedelta(seconds=60) <= at <= end):
            candidates.append(row)
    if len(candidates) != 1:
        ids = [row.get("id") for row in candidates]
        raise CampaignAdminError(f"uncertain clone: {len(candidates)} candidates {ids}; resolve manually; POST will not be repeated")
    candidate = candidates[0]
    campaign, snapshot = clone_read(client, clone_id(candidate.get("id")))
    failing = [c["check"] for c in clone_compare(a["snapshot"], snapshot) if c["result"] == "FAIL"]
    if campaign["name"] != candidate["name"] or not same_instant(campaign["created_at"], candidate["created_at"]):
        failing.insert(0, "campaign identity")
    if failing:
        raise CampaignAdminError("uncertain clone candidate " + str(campaign["id"]) + " differs from the approved snapshot ("
                                 + ", ".join(failing) + "); resolve manually; POST will not be repeated")
    clone_record(man, campaign)


def clone_finish(client, man):
    a = validate_clone(man, client)
    if torn_down_entries(man) or man.data.get("torn_down_at"):
        raise CampaignAdminError("clone teardown has started; cannot resume cloning")
    request = man.data["clone_request"]
    if request["status"] == "rejected":
        raise CampaignAdminError("clone request was rejected; inspect deployment/permissions and preview a new run")
    if request["status"] == "not_sent":
        existing = clone_campaigns(client)
        fresh = clone_approval(client, a["store_slug"], a["source_campaign_id"], a["requested_name"])
        if canonical_sha256(fresh) != man.data["clone_sha256"]:
            raise CampaignAdminError("source changed before POST; saved clone approval no longer matches")
        start = datetime.now(timezone.utc)
        request.update(status="sending", attempted_at=start.isoformat(),
                       attempt_deadline=(start + timedelta(seconds=TIMEOUT + 60)).isoformat(),
                       # Every campaign that existed before the POST, whatever its name: a later
                       # rename must not turn an unrelated campaign into a recovery candidate.
                       preexisting_ids=[clone_id(r.get("id")) for r in existing])
        man.save()
        path = f"/api/admin/campaigns/{a['source_campaign_id']}/clone/"
        try:
            status, body = client.request("POST", path, body=None, clone_decode=True)
            # The server answers 201; the published 2024-04-01 spec documents 200. Accept
            # either: clone_record validates the body, which is what is actually trusted.
            if status in (200, 201):
                clone_record(man, body)
            else:
                request["status"] = "rejected" if status is not None and 400 <= status < 500 else "uncertain"
                man.save()
                if status in (404, 405):
                    raise CampaignAdminError(f"clone POST returned {status}: the clone route is unavailable or the source campaign "
                                             "no longer exists; check the store's deployment and the source campaign")
                raise CampaignAdminError(f"clone POST returned {status}; {request['status']}; POST will not be repeated"
                                         + auth_hint(status, "POST", path))
        except Exception:
            if request["status"] == "sending":
                request["status"] = "uncertain"
                man.save()
            raise
    elif request["status"] in ("sending", "uncertain"):
        clone_recover(client, man)
    elif request["status"] != "confirmed":
        raise CampaignAdminError("unknown clone request state; resolve manually")
    cid = clone_id(man.data["campaign"].get("id"))
    path = f"/api/admin/campaigns/{cid}/"
    live = clone_get(client, path)
    if not clone_identity(live, man):
        raise CampaignAdminError("destination campaign identity mismatch; refusing rename/inventory")
    rename = man.data["rename"]
    if a["requested_name"] is not None:
        if live["name"] != a["requested_name"]:
            if rename["status"] == "done":
                raise CampaignAdminError("completed clone rename changed in the dashboard; refusing to overwrite it")
            rename["status"] = "pending"
            man.save()
            status, _ = client.request("PATCH", path, {"name": a["requested_name"]}, clone_decode=True)
            live = clone_get(client, path)
            if not clone_identity(live, man) or live["name"] != a["requested_name"]:
                raise CampaignAdminError(f"clone rename not verified (PATCH returned {status}); resume this manifest")
        rename["status"] = "done"
        man.data["campaign"]["name"] = a["requested_name"]
        man.save()
    live, snapshot = clone_read(client, cid)
    if not clone_identity(live, man):
        raise CampaignAdminError("destination identity changed during enumeration")
    if not man.data.get("inventory_complete"):
        clone_inventory(man, snapshot)
    checks = clone_compare(a["snapshot"], snapshot)
    man.data["parity"] = {"status": "mismatch" if any(c["result"] == "FAIL" for c in checks) else "match",
                          "details": [c["check"] for c in checks if c["result"] == "FAIL"]}
    man.data["completed_at"] = utcnow()
    man.save()
    print(f"Clone campaign {cid} complete; parity: {man.data['parity']['status']}. Key is stored only in {man.path} (mode 600).")
    for detail in man.data["parity"]["details"]:
        print(f"  mismatch: {detail}")
    for section in CLONE_COLLECTIONS:
        print(f"  {section} reference IDs: {[e['id'] for e in man.data[section]]}")


def run_clone(args):
    slug = normalize_store(args.store)
    if args.source <= 0 or (args.name is not None and not args.name.strip()):
        raise CampaignAdminError("clone requires a positive source ID and a nonempty explicit name")
    client = _client_for(slug)
    if args.resume:
        path = guard_manifest_path(args.resume)
        if args.out and Path(args.out).expanduser().resolve() != path.parent.resolve():
            raise CampaignAdminError("resume --out must be the saved run directory")
        with run_lock(path.parent):
            man = Manifest.load(path)
            a = validate_clone(man, client)
            if (slug, args.source, args.name) != (a["store_slug"], a["source_campaign_id"], a["requested_name"]):
                raise CampaignAdminError("resume arguments differ from the saved clone approval")
            if not args.yes or args.clone_sha256 != man.data["clone_sha256"]:
                clone_preview(a, args)
                return 2
            clone_finish(client, man)
        return 0
    a = clone_approval(client, slug, args.source, args.name)
    sha = canonical_sha256(a)
    if not args.yes or args.clone_sha256 != sha:
        clone_preview(a, args)
        return 2
    out = resolve_out_dir(args.out, Path.cwd() / RUNS_DIR_NAME / slug / f"clone-{args.source}")
    path = guard_manifest_path(out / MANIFEST_NAME)
    with run_lock(out):
        if path.exists():
            raise CampaignAdminError("clone run already exists; use --resume or a new --out directory")
        man = Manifest(path, {"kind": "clone", "plan_sha256": None, "clone_approval": a, "clone_sha256": sha,
                             "run_id": str(uuid.uuid4()), "started_at": utcnow(),
                             **{k: a[k] for k in ("store_slug", "store_origin", "source_campaign_id", "source_name", "source_created_at")},
                             "campaign": {"key": "campaign", "status": "pending", "name": a["server_name"]},
                             "clone_request": {"status": "not_sent", "attempted_at": None, "resolved_at": None},
                             "rename": {"name": args.name, "status": "pending" if args.name is not None else "skipped"},
                             "inventory_complete": False, "parity": {"status": "unchecked", "details": []},
                             "packages": [], "shipping_methods": [], "offers": []})
        man.save()
        clone_finish(client, man)
    return 0


def clone_verify(client, man):
    a = validate_clone(man, client)
    source_error = None
    try:
        source, current = clone_read(client, a["source_campaign_id"])
    except CampaignAdminError as exc:
        # The approval snapshot is the contract; a deleted or unreadable source only
        # removes the drift report, never the verification of the copy.
        source, current, source_error = None, None, str(exc)
    dest, snapshot = clone_read(client, clone_id(man.data["campaign"].get("id")))
    checks = clone_compare(a["snapshot"], snapshot)
    for name, match in (("destination identity", clone_identity(dest, man)),
                        ("destination name", dest["name"] == (a["requested_name"] or a["server_name"])),
                        ("distinct campaign key", dest["api_key"] == man.data["campaign"].get("api_key")
                         and (source is None or dest["api_key"] != source["api_key"]))):
        checks.append({"check": name, "result": "PASS" if match else "FAIL", "detail": "verified" if match else "mismatch"})
    derived = []
    supported = set(a["snapshot"]["settings"]["additional_currencies"])
    every = supported | {a["snapshot"]["settings"]["currency"]}
    for section in ("packages", "shipping_methods"):
        for row in a["snapshot"][section]:
            missing = supported - {p["currency"] for p in row["prices"]}
            if missing:
                derived.append({"section": section, "id": row["id"], "currencies": sorted(missing)})
        # Every supported currency must be priced on the copy, whether copied or forex-derived.
        for row in snapshot[section]:
            absent = every - {p["currency"] for p in row["prices"]}
            checks.append({"check": f"{section}.{row['id']}.currency_coverage", "result": "FAIL" if absent else "PASS",
                           "detail": ("missing prices for " + ", ".join(sorted(absent))) if absent else "every supported currency priced"})
    resets = {}
    if "enable_retail_price_and_quantity" in dest:
        match = dest["enable_retail_price_and_quantity"] is False
        checks.append({"check": "reset.enable_retail_price_and_quantity", "result": "PASS" if match else "FAIL",
                       "detail": "exposed by API"})
        resets["enable_retail_price_and_quantity"] = "checked"
    else:
        resets["enable_retail_price_and_quantity"] = "documented server behavior; not exposed by API"
    for row in snapshot["offers"]:
        live_offer = clone_get(client, f"/api/admin/campaigns/{dest['id']}/offers/{row['id']}/")
        for field in ("num_applications", "num_orders", "total_discount"):
            label = f"offers.{row['id']}.{field}"
            if field in live_offer:
                match = clone_number(live_offer[field]) == "0"
                checks.append({"check": "reset." + label, "result": "PASS" if match else "FAIL", "detail": "exposed by API"})
                resets[label] = "checked"
            else:
                resets[label] = "documented server behavior; not exposed by API"
    if source is None:
        drift = ["source unavailable: " + source_error]
    else:
        drift = [c["check"] for c in clone_compare(a["snapshot"], current) if c["result"] == "FAIL"]
        if source["name"] != a["source_name"] or not same_instant(source["created_at"], a["source_created_at"]):
            drift.append("source identity/name")
    return {"kind": "clone", "result": "FAIL" if any(c["result"] == "FAIL" for c in checks) else "PASS",
            "admin_checks": checks, "source_drift": drift, "calculate_cases": [],
            "cart_probes": {"status": "skipped", "reason": "No approved plan-derived landed prices for a clone."},
            "forex_derived_prices": derived, "resets": resets, "parity_at_creation": man.data.get("parity")}


def clone_teardown(client, man, confirm):
    a = validate_clone(man, client)
    if man.data["clone_request"]["status"] in ("sending", "uncertain"):
        clone_recover(client, man)
    if man.data["clone_request"]["status"] != "confirmed":
        raise CampaignAdminError("no confirmed clone destination to tear down")
    cid = clone_id(man.data["campaign"].get("id"))
    path = f"/api/admin/campaigns/{cid}/"
    status, live = client.request("GET", path, clone_decode=True)
    if status == 404:
        # The campaign is already gone, and the server cascades through its children.
        for section in ("offers", "shipping_methods", "packages"):
            for entry in man.data[section]:
                if entry.get("status") != "deleted":
                    man.mark(section, entry["key"], status="deleted")
        man.mark("campaign", "campaign", status="deleted")
        man.data["torn_down_at"] = utcnow()
        man.save()
        return
    if status != 200 or not clone_identity(live, man):
        raise CampaignAdminError("clone destination identity mismatch; refusing all deletes")
    if not man.data.get("inventory_complete"):
        live, snapshot = clone_read(client, cid)
        if not clone_identity(live, man):
            raise CampaignAdminError("clone identity changed during inventory refresh; refusing all deletes")
        clone_inventory(man, snapshot)
    todo = []
    for section in ("offers", "shipping_methods", "packages"):
        for entry in man.data[section]:
            if entry.get("status") == "deleted":
                continue
            child = path + f"{CLONE_COLLECTIONS[section]}/{clone_id(entry.get('id'))}/"
            status, row = client.request("GET", child, clone_decode=True)
            if status == 404:
                continue
            if status != 200:
                raise CampaignAdminError("clone child read failed; refusing all deletes" + auth_hint(status, "GET", child))
            observed = clone_resource(section, row, a["snapshot"]["settings"]["currency"])
            if any(observed.get(k) != v for k, v in entry.items() if k in observed):
                raise CampaignAdminError("clone child identity mismatch; refusing all deletes")
            todo.append((section, entry["key"], child))
    if not confirm():
        raise CampaignAdminError("teardown not confirmed (pass --yes)")
    for section, key, target in todo:
        man.mark(section, key, status="deleting")
        status, _ = client.request("DELETE", target, clone_decode=True)
        if status not in (200, 202, 204, 404):
            raise CampaignAdminError(f"clone DELETE returned {status}; resume teardown" + auth_hint(status, "DELETE", target))
        man.mark(section, key, status="deleted")
    # Deleting the campaign cascades through everything under it, so anything the run
    # does not own must be gone first. Refuse rather than take a dashboard addition with it.
    leftover = []
    for section, part in CLONE_COLLECTIONS.items():
        owned = {e.get("id") for e in man.data[section]}
        for row in clone_list(client, path + part + "/"):
            if section == "offers" and row.get("is_removed") is True:
                continue
            if row.get("id") not in owned:
                leftover.append(f"{part}/{row.get('id')}")
    if leftover:
        raise CampaignAdminError("clone campaign " + str(cid) + " not deleted: it still holds objects this run does not own ("
                                 + ", ".join(leftover) + "). Remove them in the dashboard, then run teardown again.")
    man.mark("campaign", "campaign", status="deleting")
    status, _ = client.request("DELETE", path, clone_decode=True)
    if status not in (200, 202, 204, 404):
        raise CampaignAdminError(f"clone DELETE returned {status}; resume teardown" + auth_hint(status, "DELETE", path))
    man.mark("campaign", "campaign", status="deleted")
    man.data["torn_down_at"] = utcnow()
    man.save()


def clone_lifecycle(args):
    path = guard_manifest_path(args.manifest)
    # Lock before the first manifest read, including kind discovery.
    with run_lock(path.parent):
        man = Manifest.load(path)
        if man.data.get("kind") != "clone":
            raise CampaignAdminError("creation manifests require --plan")
        client = _client_for(man.data["store_slug"])
        if args.cmd == "teardown":
            def confirm():
                return args.yes or (sys.stdin.isatty() and input("Type DELETE to confirm: ").strip() == "DELETE")
            clone_teardown(client, man, confirm)
            return 0
        report = clone_verify(client, man)
        out = resolve_out_dir(args.out, path.parent)
        atomic_write_json(out / "verify-report.json", report)
        print_verify(report)
        return 0 if report["result"] == "PASS" else 1


def _client_for(slug: str) -> Client:
    return Client(slug_to_origin(slug), load_token(slug))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog=PROG, description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    d = sub.add_parser("discover", help="read-only store snapshot")
    d.add_argument("--store", required=True, help="store subdomain, e.g. mystore or mystore.29next.store")
    d.add_argument("--out")

    r = sub.add_parser("recommend", help="build campaign-plan.json from discovery + operator inputs")
    r.add_argument("--discovery", required=True)
    r.add_argument("--hero", type=int, required=True, help="hero product id")
    r.add_argument("--hero-variants", metavar="ID,ID,...",
                   help="package only these hero variant ids (default: every purchasable variant), "
                        "e.g. the one-time variants of a product that also syncs subscription variants")
    r.add_argument("--ctc", required=True, choices=["low", "high"])
    r.add_argument("--anchor-price", required=True, help="package price tiers discount from")
    r.add_argument("--shipping", action="append", required=True,
                   help="<code>:<price>[:<key>], repeatable; each store code once (one campaign method per code)")
    r.add_argument("--name", help="campaign name (default: hero product title)")
    r.add_argument("--gateway-group", type=int)
    r.add_argument("--payment-methods")
    r.add_argument("--express-methods")
    r.add_argument("--currency")
    r.add_argument("--additional-currencies", metavar="CODE,CODE,...",
                   help="currencies offered beside --currency, each enabled on the store and listed by the gateway "
                        "group; without --prices-file the store converts their prices by forex")
    r.add_argument("--prices-file", metavar="JSON",
                   help="fixed prices per additional currency: {\"currencies\": {CODE: {\"variants\": {id: price}, "
                        "\"packages\": {key: price}, \"shipping\": {code: price}}}}")
    r.add_argument("--language")
    r.add_argument("--countries", help="comma-separated ISO alpha-2")
    r.add_argument("--offer-type", choices=["quantity", "bxgy", "gwp"], default="quantity",
                   help="quantity (Buy 1/2/3, default), bxgy (buy-X-get-Y approximation), or gwp (gift with purchase)")
    r.add_argument("--paid-qty", type=int, help="paid units for --offer-type bxgy")
    r.add_argument("--free-qty", type=int, help="free units for --offer-type bxgy")
    r.add_argument("--gift", action="append",
                   help="<variant_id>:<price>[:<qty>], repeatable; gift package plus a 100%% offer scoped to it")
    r.add_argument("--gift-mode", choices=["auto", "select"], default="auto",
                   help="funnel handoff only: auto = silent noSlot add, select = customer picks (default auto)")
    r.add_argument("--tiers", help="comma-separated percentages for Buy 1/2/3 (default 50,55,60; quantity only)")
    r.add_argument("--exit", help="exit-pop voucher percentage (default 10; 0 disables)")
    r.add_argument("--exit-code")
    r.add_argument("--short-name", action="append",
                   help="<product_id>:<NAME>, repeatable; the product's voucher code name (A-Z0-9, starts with a letter, at most 12)")
    r.add_argument("--bump", action="append", help="<variant_id>:<price>, repeatable")
    r.add_argument("--upsell", action="append", help="<variant_id>:<price>:<pct>, repeatable")
    r.add_argument("--post-purchase", action="append", metavar="VARIANT_ID:PRICE",
                   help="a package sold on an upsell page at its full price, no voucher; repeatable")
    r.add_argument("--free-shipping", action="store_true", help="free shipping on every checkout order")
    r.add_argument("--free-shipping-min-qty", type=int, metavar="N",
                   help="free shipping only from N hero units, e.g. 2 for Buy 2+ (instead of --free-shipping)")
    r.add_argument("--rounding", help="price_rounding for tier/voucher offers; one of "
                   + ", ".join(PRICE_ROUNDINGS[1:]))
    r.add_argument("--statement-descriptor")
    r.add_argument("--offers-available", choices=["true", "false"],
                   help="create every offer switched on (true, explicit) or switched off (false); omit to send "
                        "no field and take the API default (true)")
    r.add_argument("--out")

    p = sub.add_parser("plan", help="validate and print the requests + approval hash")
    p.add_argument("--plan", required=True)
    p.add_argument("--check-store", action="store_true", help="also check the store for a same-named campaign")

    rl = sub.add_parser("reland", help="rewrite landed_prices from the plan's own offers, e.g. after switching "
                                       "offers off by hand")
    rl.add_argument("--plan", required=True)

    a = sub.add_parser("apply", help="create the campaign (gated)")
    a.add_argument("--plan", required=True)
    a.add_argument("--yes", action="store_true")
    a.add_argument("--plan-sha256")
    a.add_argument("--resume", help="run-manifest.json of an interrupted run")
    a.add_argument("--out")

    c = sub.add_parser("clone", help="copy a campaign, preserving funnel reference IDs (gated)")
    c.add_argument("--store", required=True)
    c.add_argument("--source", required=True, type=int)
    c.add_argument("--name")
    c.add_argument("--out")
    c.add_argument("--yes", action="store_true")
    c.add_argument("--clone-sha256")
    c.add_argument("--resume")

    v = sub.add_parser("verify", help="read back + carts/calculate")
    v.add_argument("--manifest", required=True)
    v.add_argument("--plan")
    v.add_argument("--out")

    t = sub.add_parser("teardown", help="delete what this run created")
    t.add_argument("--manifest", required=True)
    t.add_argument("--plan")
    t.add_argument("--yes", action="store_true")

    ad = sub.add_parser("adopt", help="take ownership of a campaign that already exists")
    ad.add_argument("--store", required=True, help="store subdomain, e.g. mystore or mystore.29next.store")
    ad.add_argument("--campaign", required=True, type=int,
                    help="campaign id (never a name: campaign names are not unique)")
    ad.add_argument("--out")
    ad.add_argument("--convert-scope", action="append", type=int, metavar="OFFER_ID",
                    help="approve converting that live all_packages offer to the campaign's current "
                         "packages, repeatable")

    df = sub.add_parser("diff", help="three-way diff of an edited plan against the base plan and the store")
    df.add_argument("--plan", required=True, help="the edited copy, e.g. campaign-plan.next.json")
    df.add_argument("--manifest", required=True)
    df.add_argument("--out")
    df.add_argument("--delete-changed", action="append", metavar="SECTION:KEY",
                    help="authorise deleting an object the store changed since the base plan, e.g. "
                         "offers:tier-2, repeatable")

    up = sub.add_parser("update", help="apply a reviewed change set to the campaign (gated)")
    up.add_argument("--plan", required=True,
                    help="the merged plan diff wrote, e.g. campaign-plan.<sha8>.json")
    up.add_argument("--manifest", required=True)
    up.add_argument("--change-set", required=True, help=f"the {CHANGE_SET_NAME} diff wrote")
    up.add_argument("--yes", action="store_true")
    up.add_argument("--change-set-sha256")
    up.add_argument("--allow-delete", action="store_true",
                    help="approve the DELETE step(s) this change set carries")
    ug = up.add_mutually_exclusive_group()
    ug.add_argument("--resume", action="store_true",
                    help="finish an update that was interrupted mid-run")
    ug.add_argument("--settle", action="store_true",
                    help="close an update that cannot finish: sends nothing, promotes what landed")

    e = sub.add_parser("edit", help="change what this run created, in place (gated)")
    e.add_argument("--manifest", required=True)
    e.add_argument("--plan")
    e.add_argument("--changes", help="edit file (campaign-edit.json) listing the operations")
    e.add_argument("--undo", help="receipt of the edit to undo (edit-<n>-receipt.json)")
    e.add_argument("--yes", action="store_true")
    e.add_argument("--edit-sha256")
    e.add_argument("--live-traffic", choices=["yes", "no"],
                   help="whether a funnel is sending shoppers to this campaign now; recorded in the receipt")

    m = sub.add_parser("metadata", help="audit (default) or create the campaign metadata definitions")
    m.add_argument("--store", required=True, help="store subdomain, e.g. mystore or mystore.29next.store")
    m.add_argument("--apply", action="store_true", help="create the missing definitions (needs metadata:write)")

    args = ap.parse_args(argv)
    try:
        return _dispatch(args)
    except ChangeSetNotApplied as e:
        # A gate, like the apply hash gate: nothing was sent, so it gets exit 2.
        print(f"ERROR: {e}\nNOT APPLIED: nothing was sent to the store.", file=sys.stderr)
        return 2
    except CampaignAdminError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1


def _dispatch(args) -> int:
    if args.cmd == "clone":
        return run_clone(args)
    if args.cmd in ("verify", "teardown"):
        # Route on the manifest kind, read once here without the lock. clone_lifecycle
        # reloads it under the run lock before acting, which is the copy it trusts.
        kind = Manifest.load(guard_manifest_path(args.manifest)).data.get("kind")
        if kind == "clone":
            if args.plan:
                raise CampaignAdminError("clone manifests use their saved approval; omit --plan")
            return clone_lifecycle(args)
        if not args.plan:
            raise CampaignAdminError("creation manifests require --plan")
    if args.cmd in ("diff", "update") and Manifest.load(guard_manifest_path(args.manifest)).data.get("kind") == "clone":
        raise CampaignAdminError("clone manifests have no plan to diff or update; adopt the copy by its id "
                                 "(adopt --store <slug> --campaign <id>) and work from that run directory")
    if args.cmd == "discover":
        slug = normalize_store(args.store)
        client = _client_for(slug)
        out = resolve_out_dir(args.out, Path.cwd() / RUNS_DIR_NAME / slug)
        disc = discover(client, slug)
        path = out / "discovery.json"
        atomic_write_json(path, disc)
        print_discovery(disc)
        print(f"wrote {path}")
        return 0

    if args.cmd == "recommend":
        disc = load_json(args.discovery)
        plan = recommend(disc, args)
        errs = validate_plan(plan)
        if errs:
            raise CampaignAdminError("generated plan failed validation (bug or bad input):\n  - " + "\n  - ".join(errs))
        out = resolve_out_dir(args.out, run_dir_for(args.discovery))
        if (out / MANIFEST_NAME).exists():
            raise CampaignAdminError(
                f"{out} already holds a run ({MANIFEST_NAME}); its plan is the only file that can resume or "
                "tear that campaign down. Pass --out <new directory> for another campaign.")
        path = out / PLAN_NAME
        atomic_write_json(path, plan)
        print_plan(plan, path)
        print(f"wrote {path}")
        return 0

    if args.cmd == "plan":
        path = Path(args.plan)
        plan = load_json(path)
        errs = validate_plan(plan)
        if errs:
            print("PLAN INVALID:\n  - " + "\n  - ".join(errs))
            return 1
        if args.check_store:
            client = _client_for(plan["store_slug"])
            q = urllib.parse.urlencode({"name": plan["campaign"]["name"], "page_size": 100})
            if any(c.get("name") == plan["campaign"]["name"] for c in client.paginate(f"/api/admin/campaigns/?{q}")):
                print(f"BLOCKER: a campaign named {plan['campaign']['name']!r} already exists on the store")
                return 1
        print_plan(plan, path)
        return 0

    if args.cmd == "reland":
        return _reland_cmd(args)

    if args.cmd == "apply":
        path = Path(args.plan)
        plan, sha = load_json_and_hash(path)
        if not args.yes or args.plan_sha256 != sha:
            print_plan(plan, path)
            print("\nNOT APPLIED: pass --yes --plan-sha256 <hash above> to approve this exact plan.", file=sys.stderr)
            return 2
        client = _client_for(plan["store_slug"])
        out = resolve_out_dir(args.out, run_dir_for(args.plan))
        with run_lock(out):
            if args.resume:
                # Recovery and the in-progress refusal before anything else reads the
                # run: a half-finished promotion must not hand apply a stale plan. A
                # journalled edit is left to apply's own refusal, which names resume.
                open_run(None, args.resume, guard=False, need_plan=False, allow_pending_edit=True)
            man = apply(client, plan, sha, out / MANIFEST_NAME,
                        Path(args.resume) if args.resume else None)
            camp = man.data["campaign"]
            print(f"\nDONE: campaign {camp['id']} {camp['name']!r} on {plan['store_origin']}")
            print(f"  api_key stored in {man.path} (mode 600); not echoed here")
            for e in man.data["packages"]:
                print(f"  package {e['key']}: id {e.get('id')}  (data-next-package-id=\"{e.get('id')}\")")
            for e in man.data["offers"]:
                print(f"  offer {e['key']}: id {e.get('id')}")
            for h in plan.get("handoff", []):
                print(f"  next: {h}")
        return 0

    if args.cmd == "verify":
        # The manifest is guarded and opened first: recovering an interrupted
        # promotion rewrites the plan, so reading the plan before that could verify a
        # campaign against bytes the run has already moved past.
        manifest_path = guard_manifest_path(args.manifest)
        with run_lock(run_dir_for(manifest_path)):
            # A journalled edit is verify's own refusal to make, in its own words.
            man, plan, plan_sha, _p = open_run(args.plan, manifest_path, guard=False,
                                               allow_pending_edit=True)
            client = _client_for(plan["store_slug"])
            out = resolve_out_dir(args.out, run_dir_for(args.plan))
            cart = Client(CART_API_ORIGIN, man.data["campaign"].get("api_key"), auth_scheme="raw", send_version_header=False)
            report = verify(client, cart, man, plan, plan_sha)
            atomic_write_json(out / "verify-report.json", report)
            print_verify(report)
            return 0 if report["result"] == "PASS" else 1

    if args.cmd == "teardown":
        # Teardown saves status changes back to the manifest (a campaign GET answering
        # 404 writes before any confirmation), so it gets the run-directory guard
        # first, and the plan is read only after a half-finished promotion is settled.
        manifest_path = guard_manifest_path(args.manifest)
        with run_lock(run_dir_for(manifest_path)):
            # teardown deletes an offer an unfinished edit created, so it reads a run
            # with one journalled and takes that offer's identity from the receipt.
            man, plan, plan_sha, _p = open_run(args.plan, manifest_path, guard=False,
                                               allow_pending_edit=True)
            client = _client_for(plan["store_slug"])

            def confirm():
                if args.yes:
                    return True
                if sys.stdin.isatty():
                    return input("Type DELETE to confirm: ").strip() == "DELETE"
                return False
            teardown(client, man, plan, plan_sha, confirm)
        return 0

    if args.cmd == "adopt":
        slug = normalize_store(args.store)
        client = _client_for(slug)
        out = resolve_out_dir(args.out, Path.cwd() / RUNS_DIR_NAME / f"{slug}-{args.campaign}")
        with run_lock(out):
            _plan_path, man_path = adopt(client, slug, args.campaign, out,
                                         convert_scope=args.convert_scope or [])
        return 0 if man_path is not None else 1

    if args.cmd == "diff":
        manifest_path = guard_manifest_path(args.manifest)
        with run_lock(run_dir_for(manifest_path)):
            return _diff_cmd(args, manifest_path)

    if args.cmd == "update":
        # The hash gate first: without --yes and a matching hash nothing is built, no
        # client exists and nothing can be sent.
        cs, cs_sha = load_json_and_hash(args.change_set)
        if not args.yes or args.change_set_sha256 != cs_sha:
            print_change_set(cs)
            print(f"\nNOT APPLIED: pass --yes --change-set-sha256 {cs_sha} to approve this exact "
                  "change set.", file=sys.stderr)
            return 2
        manifest_path = guard_manifest_path(args.manifest)
        with run_lock(run_dir_for(manifest_path)):
            man, plan, plan_sha, plan_path = open_run(args.plan, manifest_path, guard=False,
                                                      allow_active_update=True)
            client = _client_for(man.data["store_slug"])
            man = update(client, man, plan, plan_sha, cs, cs_sha, plan_path=plan_path,
                         allow_delete=args.allow_delete, resume=args.resume, settle=args.settle)
            if not args.settle:
                camp = man.data["campaign"]
                print(f"\nDONE: campaign {camp['id']} {camp.get('name')!r} on "
                      f"{man.data['store_origin']}")
                print(f"  {PLAN_NAME} is the merged plan now ({plan_sha[:8]})")
                for e in man.data["packages"]:
                    print(f"  package {e['key']}: id {e.get('id')}  "
                          f"(data-next-package-id=\"{e.get('id')}\")")
                for e in man.data["offers"]:
                    print(f"  offer {e['key']}: id {e.get('id')}")
                for rec in man.data.get("removed") or []:
                    print(f"  removed {rec.get('section')} {rec.get('key')} (id {rec.get('id')})")
                print(f"  the campaign api_key does not change; it stays in {man.path}")
        return 0

    if args.cmd == "edit":
        return run_edit(args)

    if args.cmd == "metadata":
        slug = normalize_store(args.store)
        return metadata_provision(_client_for(slug), slug, args.apply)
    return 1  # pragma: no cover


def _reland_refusal(run_dir: Path):
    """The refusal for relanding a plan bound to a run, else None. The run's
    manifest records this plan's hash, which resume, verify, edit and teardown
    all require, so an in-place rewrite would strand the campaign."""
    if not (run_dir / MANIFEST_NAME).exists():
        return None
    return (f"{run_dir} already holds a run ({MANIFEST_NAME}); its plan is the only file that can resume or "
            "tear that campaign down, so reland will not rewrite it. A plan bound to a run changes only "
            "through edit (set_offer_available).")


def _reland_cmd(args) -> int:
    """`reland --plan`: rewrite a not-yet-applied plan's landed_prices from its
    own packages and offers (after `available` was edited by hand), then print
    the plan and its new approval hash."""
    path = Path(args.plan)
    run_dir = run_dir_for(path)
    refusal = _reland_refusal(run_dir)
    if refusal:
        raise CampaignAdminError(refusal)
    plan = load_json(path)
    if isinstance(plan, dict) and plan.get("origin") == "adopted":
        raise CampaignAdminError(
            f"{path} was adopted from an existing campaign; it has no landed rows of this skill's to "
            f"recompute. Change an adopted campaign with {PROG} diff and update.")
    errs = validate_plan(plan)
    if errs:
        raise CampaignAdminError("plan is invalid:\n  - " + "\n  - ".join(errs))
    with run_lock(run_dir):
        # Re-read under the lock: an apply that started meanwhile owns the file now.
        refusal = _reland_refusal(run_dir)
        if refusal:
            raise CampaignAdminError(refusal)
        plan = load_json(path)
        errs = validate_plan(plan)
        if errs:
            raise CampaignAdminError("plan is invalid:\n  - " + "\n  - ".join(errs))
        before = plan.get("landed_prices", [])
        plan["landed_prices"] = reland(plan)
        changed = sum(1 for a, b in zip(before, plan["landed_prices"]) if not _rows_agree([a], [b]))
        # The refusal above only sees a manifest beside the plan. A run applied
        # with --out elsewhere keeps its manifest there and still records this
        # file's hash, so the approved bytes are kept before the rewrite: copying
        # them back restores the plan that run was created from.
        # Named by the bytes' own hash, so a second reland never overwrites the
        # copy an earlier one kept.
        original = path.read_bytes()
        backup = path.with_name(f"{path.stem}.before-reland-{hashlib.sha256(original).hexdigest()[:12]}{path.suffix}")
        if not backup.exists():
            atomic_write_bytes(backup, original)
        atomic_write_json(path, plan)
    print_plan(plan, path)
    print(f"relanded {path}: {changed} of {len(plan['landed_prices'])} landed row(s) changed")
    print(f"the previous plan (SHA-256 {hashlib.sha256(original).hexdigest()}) is saved as {backup}; if a run "
          "was already applied from it with --out elsewhere, copy it back over the plan")
    return 0


def _diff_cmd(args, manifest_path: Path) -> int:
    """`diff` with the run directory already locked."""
    man, base, base_sha, base_path = open_run(None, manifest_path, guard=False)
    run_dir = run_dir_for(manifest_path)
    if base_sha != man.data.get("plan_sha256"):
        raise CampaignAdminError(
            f"{base_path} does not hash to the manifest's plan_sha256; the canonical plan has been "
            "edited in place. Restore it (the archives in this directory are byte copies), or adopt "
            "the campaign into a fresh run directory. Edits belong in a copy, not in this file.")
    cand_path = Path(args.plan)
    if _same_file(cand_path, base_path):
        raise CampaignAdminError(
            f"--plan is the canonical plan itself ({base_path}); diff compares an edited COPY with "
            "it. Copy it to campaign-plan.next.json, edit that, and pass the copy.")
    cand = load_json(cand_path)
    client = _client_for(base["store_slug"])
    snap = snapshot_live(client, man.data["campaign"]["id"])
    cs = diff_change_set(base, cand, man, snap, delete_changed=args.delete_changed or [])
    # Whether there is anything to do is the merged plan against the base plan, not a
    # count of ops and preserved rows. A plan-only field such as `role`, a value the
    # candidate and the dashboard converged on and an advisory row dropped with its
    # object all move the plan without sending a request, and discarding the merged
    # plan over them left the canonical baseline stale.
    if not cs["ops"] and cs["merged_plan"] == base:
        print("no changes: the candidate plan matches both the base plan and the store")
        # A warning is about the candidate, not about the change, so it is still said.
        if cs["warnings"]:
            print("Warnings:")
            for x in cs["warnings"]:
                print(f"  - {x}")
        return 0
    out = resolve_out_dir(args.out, run_dir)
    plan_path, cs_path = write_change_set(out, cs)
    print_change_set(cs)
    print(f"wrote {plan_path}")
    print(f"wrote {cs_path}")
    print("Approve with: "
          + update_command(cs, plan_path, manifest_path, cs_path, sha256_file(cs_path)))
    return 0



if __name__ == "__main__":
    sys.exit(main())
