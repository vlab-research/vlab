"""API-key minting, verification, scopes and management routes.

Implements api_keys v2 (`planning/credentials-and-api-keys.md` §1.4, §4 Phase 1).
The point of all of it is that handing an API key to an agent should not be
handing over the account permanently.

THE MODEL
---------

A vlab API key is an opaque `vlab_<public id>_<secret>` token plus a row in the
`api_keys` table. The secret is stored only as SHA-256, so the token exists
exactly once, at mint; the public id is the handle the UI displays and that
rotate/revoke address, and it is not itself secret. Validity is **positive**:
a key is live iff its row is live (not revoked, not expired).

No PII crosses the wire inside the token and nothing is signed — the token is a
random capability, not an assertion. A v2 key's claims live entirely in its
row, which is why narrowing a key takes effect without reissuing it.

Tokens are looked up by public id, which uniquely identifies one row ever;
rotating keeps row and public id and replaces only the secret.

ONE KIND OF KEY REACHES THIS CODE
---------------------------------

Anything minted before the v2 cutover (HS256 JWTs on a shared secret, jti
rows in `credentials`, name tombstones) is gone: the migration deleted the
rows and the verifier deleted the acceptance path in the same release. There
is deliberately no legacy fallback, so an old key is a 401, not a hazard.
`vlab_` prefix or nothing.

Auth0 RS256 tokens — the dashboard — are verified by `auth.py` before any of
this and carry no scopes, which is what a human session already is.

REVOCATION LATENCY
------------------

Row lookups are cached in-process for `CACHE_TTL_SECONDS` (30s), **including
negative results**. Negative caching is the point: replaying random public
ids must not turn into one database read per request. The cost is that
revocation (and rotation) is "dead within 30 seconds", not instant — the
revoking replica evicts its own entry immediately, every other replica waits
out the TTL. Short enough that a leaked key is dead in well under a minute;
long enough that a busy agent is not a database round trip per request.

SCOPES
------

`<resource>:<action>`, `write` implies `read`. A v2 key always carries an
explicit scope list — absent never means full, full is an explicit `*` — so
`None` (absent) scopes now occurs only for Auth0 dashboard sessions.
"""

import hashlib
import hmac
import logging
import os
import re
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Annotated, Any, Dict, List, Optional, Sequence

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel

from ..db import execute, query
from .auth import AuthError
from .db import db_cnf
from .deps import User, get_current_user, security

logger = logging.getLogger(__name__)

router = APIRouter()


# --------------------------------------------------------------------------
# Token format
# --------------------------------------------------------------------------

TOKEN_PREFIX = "vlab_"

# The public id is 8 base62 chars and is NOT secret: it is the handle the UI
# shows and the routes address. The secret carries the actual entropy: 32
# random bytes rendered as 44 base62 chars (62^44 > 2^256, so the mapping is
# lossless), which is why comparing a plain SHA-256 is proportionate — a slow
# hash is for low-entropy secrets, not for 256-bit ones.
PUBLIC_ID_LENGTH = 8
SECRET_LENGTH = 44
_BASE62 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"

_TOKEN_RE = re.compile(
    rf"^{TOKEN_PREFIX}([{_BASE62}]{{{PUBLIC_ID_LENGTH}}})"
    rf"_([{_BASE62}]{{{SECRET_LENGTH}}})$"
)


def parse_api_key_token(token: str) -> tuple[str, str]:
    """Split a bearer into (public_id, secret), or raise ValueError.

    Strict on purpose: one shape, one grammar. Anything that does not match
    is not one of ours and must never be looked up.
    """
    match = _TOKEN_RE.match(token)
    if not match:
        raise ValueError("not a vlab API key token")
    return match.group(1), match.group(2)


def _random_base62(length: int) -> str:
    return "".join(secrets.choice(_BASE62) for _ in range(length))


def _random_secret() -> str:
    # 32 bytes of os.urandom as one big integer, emitted digit by digit in
    # base62. The leading digits are slightly less uniform than the trailing
    # ones and nobody will ever care: 44 digits hold more than the 256 bits
    # coming in, so the whole domain maps without rejection sampling.
    value = int.from_bytes(os.urandom(32), "big")
    digits = []
    for _ in range(SECRET_LENGTH):
        value, remainder = divmod(value, 62)
        digits.append(_BASE62[remainder])
    return "".join(reversed(digits))


def hash_secret(secret: str) -> bytes:
    return hashlib.sha256(secret.encode("utf-8")).digest()


# 365 days, the only lifetime. There is deliberately no per-key TTL knob: a
# key that should not live a year gets rotated or revoked, not given a
# shorter leash. The `expires_in_days` field the v1 mint accepted is gone.
API_KEY_TTL_DAYS = 365

# last_used_at is written at most this often per key, fire-and-forget, so a
# hot key is not a database write per request.
LAST_USED_WRITE_INTERVAL = timedelta(hours=1)


# --------------------------------------------------------------------------
# Scopes — pure, no IO, no clock
# --------------------------------------------------------------------------

ANY = "*"
READ = "read"
WRITE = "write"
READ_METHODS = ("GET", "HEAD", "OPTIONS")

# The resources a key can be scoped to.
#
# `studies` and `responses` are deliberately NOT one resource. Study
# configuration is the researcher's own work; ad-attributions are a
# respondent-level record of who arrived from which ad. A key that can read a
# study's structure without reading anything about the people in it is the
# distinction worth being able to express, and it is the one an agent authoring
# a study actually needs.
#
# `stats` is aggregate-only (recruitment counts, cost curves, segment progress):
# derived from respondent data but not itself respondent data.
#
# `optimize` is separate from `studies` because an optimize instruction spends
# money on Meta. Being able to hand out "can read and write the config, cannot
# launch ads" is worth a resource of its own.
#
# `meta` is the read-only Meta Graph proxy (`/{org}/meta/...`, see `meta.py`).
# It is its own resource rather than part of `studies` because it reads a
# DIFFERENT system with a DIFFERENT credential: the researcher's Facebook token,
# which can see every ad account, campaign and creative that researcher has on
# Meta — including ones belonging to no vlab study at all. A key scoped to
# `studies:write` is a key that can edit this org's study configuration; it
# should not, by that fact alone, become a window onto the researcher's whole
# Meta estate. Only `meta:read` exists in practice — the proxy is read-only by
# construction — but `meta:write` is expressible so that a future write proxy
# does not have to re-cut the vocabulary (Linear VIR-146 is that
# investigation: a Meta write proxy so keys can create template campaigns
# and other Meta objects through vlab).
#
# `auth` is key management and is NEVER implicitly granted: a scoped key that
# could mint an unscoped one is not scoped at all.
RESOURCES = ("studies", "responses", "stats", "optimize", "meta", "auth")
ACTIONS = (READ, WRITE, ANY)

# Paths that carry no authentication at all, so there is nothing to authorize.
# Enumerated rather than inferred, because "route has no auth dependency" is not
# something this layer can see.
PUBLIC_PATHS = frozenset({"/health", "/docs", "/redoc", "/openapi.json"})

# Paths that authenticate here and authorize somewhere else. fly's
# delegated-route model (plan §5, A.4), and vlab has exactly one:
#
# `/mcp` is the MCP transport (`server/mcp_server.py`). Every tool call arrives
# as a POST to this one path, so classifying it the way `required_scope`
# classifies everything else -- by looking at the path -- would either demand
# one scope for all sixteen tools or, since the path maps to no resource, deny
# the whole endpoint to every scoped key. Neither says anything true. So any
# authenticated key REACHES it, and `mcp_tools.TOOL_SCOPES` is the real check,
# evaluated per call against the same `scopes_allow` used here.
#
# This is a narrower hole than it looks: it is not "unauthenticated", and it is
# not "unauthorized". A key still cannot call a tool its scopes do not cover,
# and a tool with no entry in TOOL_SCOPES is denied outright. What it does give
# up is the fail-closed property for a route added under this prefix -- which is
# why it is an exact path, matched exactly, and why `mcp_server.mount` uses a
# `Route` rather than a `Mount` that would also claim `/mcp/anything`.
DELEGATED_PATHS = frozenset({"/mcp"})


def parse_scope(scope: str) -> tuple[str, Optional[str]]:
    resource, _, action = str(scope).partition(":")
    return resource, action or None


def is_known_scope(scope: str) -> bool:
    if scope == ANY:
        return True
    resource, action = parse_scope(scope)
    return resource in RESOURCES and action in ACTIONS


def scope_grants(granted: str, required: str) -> bool:
    """Does holding `granted` satisfy a need for `required`?

    `write` implies `read` on the same resource: every write route here reads
    its own object back, and a key that can edit a study but not see it is not a
    permission anyone means to hand out.
    """
    if granted == ANY:
        return True
    if required == ANY:
        return False

    g_res, g_act = parse_scope(granted)
    r_res, r_act = parse_scope(required)

    if g_res != r_res:
        return False
    if g_act == ANY:
        return True
    if r_act == ANY:
        return False
    return g_act == r_act or (g_act == WRITE and r_act == READ)


def scopes_allow(scopes: Optional[Sequence[str]], required: str) -> bool:
    """`None` means an Auth0 dashboard session: unrestricted. An empty list
    denies everything. A v2 key always carries a real list."""
    if scopes is None:
        return True
    return any(scope_grants(g, required) for g in scopes)


def action_for_method(method: str) -> str:
    return READ if str(method).upper() in READ_METHODS else WRITE


def required_scope(method: str, path: str) -> Optional[str]:
    """The scope a request needs, or None when the path maps to no resource.

    vlab's routes are NOT prefix-shaped the way fly's `/api/v1/<resource>` ones
    are — the first segment is an `org_id`, so a plain first-segment lookup
    would classify every request by a UUID. The resource lives at segment 2 and,
    under `studies`, at the segment after the slug.

    Returning None means "unknown", and an unknown path is DENIED for a scoped
    key (see `is_authorized`). Fail closed: a route added without being
    classified here should become unreachable for scoped keys, not silently
    reachable by all of them.
    """
    segments = [s for s in str(path or "").split("?")[0].split("/") if s]
    action = action_for_method(method)

    if not segments:
        return None

    # /users/api-keys and everything under them
    if segments[0] == "users":
        return f"auth:{action}"

    # /orgs — the caller's organisations (`server/studies.py`). The only route
    # on this service that is neither `/users/...` nor `/{org_id}/...`, for the
    # obvious reason: it is what tells you what the org ids are.
    #
    # `studies:read` rather than an `orgs` resource of its own. An org is the
    # namespace a study lives in, so a key that may list an org's studies may
    # know the org exists; and minting a new resource would have widened, after
    # the fact, the scope set every already-issued key needs to complete the
    # runbook.
    #
    # Matched EXACTLY, unlike the `users` branch which claims its whole subtree.
    # `/orgs/{id}/members` is a route someone might plausibly add, it would not
    # be a `studies` thing, and returning None for it (=>
    # denied for scoped keys) is the direction that mistake should point.
    if segments == ["orgs"]:
        return f"studies:{action}"

    # Everything else is org-scoped: /{org_id}/<area>/...
    if len(segments) < 2:
        return None

    area = segments[1]

    if area == "optimize":
        # /{org_id}/optimize/{slug}/runs[/...]: starting a run is a POST that
        # only plans -- the same work as `GET /{org}/optimize/{slug}` -- so it
        # is pinned to read, as `validate` is. Applying an instruction is what
        # spends money, and stays `optimize:write`.
        if len(segments) > 3 and segments[3] == "runs":
            return f"optimize:{READ}"
        return f"optimize:{action}"

    # /{org_id}/meta/... — every route under here is the Graph proxy, including
    # /{org_id}/meta/ads/{ad_id}/creative, so the area alone classifies it. The
    # proxy registers only GET routes; a POST would map to `meta:write`, which
    # nothing grants and no route serves, so it fails closed twice over.
    if area == "meta":
        return f"meta:{action}"

    if area == "studies":
        # /{org_id}/studies/{slug}/<tail>
        tail = segments[3] if len(segments) > 3 else ""
        # `validate` is a POST that writes nothing — it assembles the stored
        # confs in memory and returns a report (see `server/validate.py`).
        # Classifying it by method would demand `studies:write` for a pure
        # read, so a read-only key could not check its own study. Pinned to
        # read, deliberately and regardless of method.
        if tail == "validate":
            return f"studies:{READ}"
        # The empty tail covers three shapes, not one: `/{org}/studies` (the
        # list, GET, and the create, POST), `/{org}/studies/{slug}`, and
        # `/{org}/studies/{slug}/confs` is the "confs" case beside it. The list
        # route was therefore classified correctly before it was written.
        if tail in ("", "confs", "copy-from"):
            return f"studies:{action}"
        # ad-attributions and ad-attributions.csv
        if tail.startswith("ad-attributions"):
            return f"responses:{action}"
        # `strata-progress` is the conf service's own name for the optimizer's
        # per-stratum allocation (`server/strata_progress.py`). It is NOT the
        # Go route's `segments-progress`, which on this service is the
        # participants-over-time series beside it -- same resource, so the same
        # scope, different payloads on purpose.
        if tail in (
            "recruitment-stats",
            "segments-progress",
            "cost-over-time",
            "strata-progress",
        ):
            return f"stats:{action}"
        return None

    return None


def is_authorized(scopes: Optional[Sequence[str]], method: str, path: str) -> bool:
    if path in DELEGATED_PATHS:
        # Authorized per tool, not per path. See DELEGATED_PATHS.
        return True
    if scopes is None:
        return True
    if ANY in scopes:
        # `*` means exactly what an absent claim means, including on routes
        # `required_scope` does not know about yet.
        return True
    required = required_scope(method, path)
    if required is None:
        return False
    return scopes_allow(scopes, required)


def normalize_scopes(value: Any) -> Optional[List[str]]:
    """None -> unrestricted (an Auth0 session, never a v2 key). Anything
    unrecognisable -> [] (deny everything).

    Falling back to unrestricted on a malformed value would make a corrupted
    row more powerful than a well-formed one.
    """
    if value is None:
        return None
    if isinstance(value, str):
        return [s for s in value.split() if s]
    if isinstance(value, (list, tuple)):
        return [str(s) for s in value]
    return []


def can_grant_scopes(
    caller_scopes: Optional[Sequence[str]], requested: Sequence[str]
) -> bool:
    """Attenuation: a key may only mint a key no more powerful than itself.

    A `caller_scopes` of None is an Auth0 session, which may grant anything;
    requested scopes are always an explicit list now, `*` included.
    """
    if caller_scopes is None:
        return True
    return all(scopes_allow(caller_scopes, r) for r in requested)


def validate_scopes(requested: Optional[Sequence[str]]) -> List[str]:
    """Returns the de-duplicated scope list, or raises HTTPException(400).

    Unknown scopes are rejected rather than ignored: a `studies:reed` that
    silently denied every request would be indistinguishable from a broken key.
    """
    if requested is None:
        raise HTTPException(status_code=400, detail="scopes are required")

    scopes = normalize_scopes(requested)
    if not scopes:
        raise HTTPException(
            status_code=400,
            detail="scopes must be a non-empty list of strings",
        )

    unknown = [s for s in scopes if not is_known_scope(s)]
    if unknown:
        raise HTTPException(
            status_code=400,
            detail=(
                f"unknown scope(s): {', '.join(unknown)}. "
                f"Valid resources: {', '.join(RESOURCES)}; "
                f"valid actions: {', '.join(ACTIONS)}"
            ),
        )

    # dict.fromkeys rather than set() so the stored order is the requested one,
    # which makes a listed key readable.
    return list(dict.fromkeys(scopes))


# --------------------------------------------------------------------------
# Bounded TTL cache
# --------------------------------------------------------------------------

CACHE_TTL_SECONDS = 30.0
CACHE_MAX_ENTRIES = 5000


class TtlCache:
    """Bounded, TTL'd, negative-caching, thread-safe.

    `get` returns the `miss` sentinel on a miss, so a cached `None` ("this public
    id is known not to exist") is distinguishable from "not looked up yet". That
    distinction is the whole reason this class exists rather than a dict: an
    attacker replaying random public ids must not become one database read per
    request.

    The clock is injectable so expiry is asserted by passing `now` rather than
    by sleeping in a test.
    """

    _MISS = object()

    def __init__(self, ttl_seconds: float, max_entries: int = CACHE_MAX_ENTRIES):
        self.ttl = ttl_seconds
        self.max_entries = max_entries
        self._entries: Dict[str, tuple[float, Any]] = {}
        self._lock = threading.Lock()

    def get(self, key: str, now: Optional[float] = None) -> Any:
        now = time.monotonic() if now is None else now
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return self._MISS
            expires_at, value = entry
            if now >= expires_at:
                self._entries.pop(key, None)
                return self._MISS
            return value

    def set(self, key: str, value: Any, now: Optional[float] = None) -> None:
        now = time.monotonic() if now is None else now
        with self._lock:
            if key not in self._entries and len(self._entries) >= self.max_entries:
                # dicts iterate in insertion order, so the first key is the
                # oldest write. FIFO, not LRU — cheap, and with a 30s TTL the
                # difference is not worth a linked list.
                self._entries.pop(next(iter(self._entries)), None)
            self._entries[key] = (now + self.ttl, value)

    def delete(self, key: str) -> None:
        with self._lock:
            self._entries.pop(key, None)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)


_cache = TtlCache(CACHE_TTL_SECONDS)


def clear_api_key_cache() -> None:
    """Drop every cached lookup. For tests, and for nothing else in production."""
    _cache.clear()


def _cache_key(public_id: str) -> str:
    # The public id is globally unique, so no user component is needed -- unlike
    # the old legacy-name revocation cache, two users cannot collide here.
    return f"key:{public_id}"


# --------------------------------------------------------------------------
# Persistence
# --------------------------------------------------------------------------


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _select_key_row(public_id: str) -> Optional[Dict[str, Any]]:
    q = """
    SELECT user_id, public_id, secret_hash, name, scopes,
           created_at, expires_at, last_used_at, revoked_at
    FROM api_keys
    WHERE public_id = %s
    """
    rows = list(query(db_cnf, q, (public_id,), as_dict=True))
    return rows[0] if rows else None


def _select_live_key(user_id: str, public_id: str) -> Optional[Dict[str, Any]]:
    # Scoped to the caller in SQL rather than checked afterwards, so a miss and
    # somebody else's public id are the same answer and this never confirms the
    # existence of another user's key.
    q = """
    SELECT public_id, name, scopes, created_at, expires_at, last_used_at, revoked_at
    FROM api_keys
    WHERE user_id = %s AND public_id = %s AND revoked_at IS NULL
    """
    rows = list(query(db_cnf, q, (user_id, public_id), as_dict=True))
    return rows[0] if rows else None


def _select_any_key(user_id: str, public_id: str) -> Optional[Dict[str, Any]]:
    q = """
    SELECT public_id, name, revoked_at
    FROM api_keys
    WHERE user_id = %s AND public_id = %s
    """
    rows = list(query(db_cnf, q, (user_id, public_id), as_dict=True))
    return rows[0] if rows else None


def _active_name_exists(user_id: str, name: str) -> bool:
    q = """
    SELECT 1 FROM api_keys
    WHERE user_id = %s AND name = %s AND revoked_at IS NULL
    LIMIT 1
    """
    return bool(list(query(db_cnf, q, (user_id, name))))


def _select_key_rows(user_id: str, include_revoked: bool) -> List[Dict[str, Any]]:
    q = """
    SELECT public_id, name, scopes, created_at, expires_at, last_used_at, revoked_at
    FROM api_keys
    WHERE user_id = %s {condition}
    ORDER BY created_at DESC
    """
    condition = "" if include_revoked else "AND revoked_at IS NULL"
    return list(
        query(db_cnf, q.format(condition=condition), (user_id,), as_dict=True)
    )


def _insert_key_row(
    user_id: str,
    public_id: str,
    secret_hash: bytes,
    name: str,
    scopes: List[str],
    expires_at: datetime,
    created_via: str,
) -> None:
    q = """
    INSERT INTO api_keys
      (user_id, public_id, secret_hash, name, scopes, expires_at, created_via)
    VALUES (%s, %s, %s, %s, %s, %s, %s)
    """
    execute(
        db_cnf,
        q,
        (user_id, public_id, secret_hash, name, scopes, expires_at, created_via),
    )


def _rotate_key_row(
    user_id: str, public_id: str, secret_hash: bytes
) -> Optional[str]:
    """Replace a live key's secret. Returns its name, or None when nothing
    matched (unknown id, or somebody else's, or already revoked)."""
    q = """
    UPDATE api_keys SET secret_hash = %s
    WHERE user_id = %s AND public_id = %s AND revoked_at IS NULL
    RETURNING name
    """
    rows = list(query(db_cnf, q, (secret_hash, user_id, public_id), as_dict=True))
    return rows[0]["name"] if rows else None


def _update_key_row(
    user_id: str,
    public_id: str,
    name: Optional[str],
    scopes: Optional[List[str]],
) -> bool:
    """Rename and/or narrow a live key. Raises on a name-conflict uniqueness
    violation so the route can answer 409."""
    sets: List[str] = []
    params: List[Any] = []
    if name is not None:
        sets.append("name = %s")
        params.append(name)
    if scopes is not None:
        sets.append("scopes = %s")
        params.append(scopes)
    if not sets:
        return False
    q = f"""
    UPDATE api_keys SET {', '.join(sets)}
    WHERE user_id = %s AND public_id = %s AND revoked_at IS NULL
    """
    execute(db_cnf, q, (*params, user_id, public_id))  # noqa: E501 -- set list
    return True


def _revoke_key_row(user_id: str, public_id: str) -> Optional[str]:
    """Soft-revoke a live key. Returns its name, or None when nothing matched."""
    q = """
    UPDATE api_keys SET revoked_at = now()
    WHERE user_id = %s AND public_id = %s AND revoked_at IS NULL
    RETURNING name
    """
    rows = list(query(db_cnf, q, (user_id, public_id), as_dict=True))
    return rows[0]["name"] if rows else None


def record_credential_event(
    user_id: str, action: str, object_key: str, actor: str
) -> None:
    """Append to the audit trail every mutation route keeps.

    Best-effort with a logged warning rather than a hard failure: the
    mutation has already happened by the time this runs, and failing the
    response would e.g. strand a minted key the caller was never shown.
    """
    q = """
    INSERT INTO credential_events (user_id, entity, object_key, action, actor)
    VALUES (%s, 'api_key', %s, %s, %s)
    """
    try:
        execute(db_cnf, q, (user_id, object_key, action, actor))
    except Exception:  # noqa: BLE001 -- audit must never take the request down
        logger.warning(
            "credential_events write failed (user %s, action %s, object %s)",
            user_id,
            action,
            object_key,
            exc_info=True,
        )


# --------------------------------------------------------------------------
# Cached lookups and the verifier
# --------------------------------------------------------------------------


def lookup_api_key(public_id: str) -> Optional[Dict[str, Any]]:
    key = _cache_key(public_id)
    cached = _cache.get(key)
    if cached is not TtlCache._MISS:
        return cached

    row = _select_key_row(public_id)
    # Cached whether or not it was found — see the module docstring on why the
    # negative half is the important half.
    _cache.set(key, row)
    return row


def _touch_last_used(public_id: str, row: Dict[str, Any]) -> None:
    """Record usage, at most once per interval per key, and never loudly.

    The cached row is refreshed with the value written, so the throttle holds
    for the whole cache TTL too — otherwise every use inside one TTL window
    would still see the pre-write `last_used_at` and write again."""
    now = _now()
    last_used_at = row.get("last_used_at")
    if last_used_at is not None and now - last_used_at < LAST_USED_WRITE_INTERVAL:
        return
    try:
        execute(
            db_cnf,
            "UPDATE api_keys SET last_used_at = %s WHERE public_id = %s",
            (now, public_id),
        )
    except Exception:
        # noqa: BLE001 -- usage telemetry must never take the request down
        logger.warning("last_used_at write failed (key %s)", public_id, exc_info=True)
        return

    _cache.set(_cache_key(public_id), {**row, "last_used_at": now})


def verify_api_key(token: str) -> Dict[str, Any]:
    """Verify an opaque `vlab_` bearer and return the claims its row grants.

    Raises AuthError on anything else. One shape of AuthError for every way a
    key can be dead — unknown, wrong secret, expired, revoked — so the wire
    never distinguishes between them.
    """
    dead = AuthError(
        {
            "code": "token_revoked",
            "description": "This API key has been revoked or has expired.",
        },
        401,
    )

    try:
        public_id, secret = parse_api_key_token(token)
    except ValueError:
        raise dead

    row = lookup_api_key(public_id)
    if row is None:
        raise dead

    # Compare before consulting revoked_at/expiry, so a caller probing with a
    # wrong secret for a revoked key learns nothing about the row.
    try:
        expected = bytes(row["secret_hash"])
    except Exception:  # noqa: BLE001 -- a malformed row must not become a 500
        raise dead
    if not hmac.compare_digest(hash_secret(secret), expected):
        raise dead

    expires_at = row.get("expires_at")
    if expires_at is not None and expires_at <= _now():
        raise dead
    if row.get("revoked_at") is not None:
        raise dead

    _touch_last_used(public_id, row)

    return {
        "sub": row["user_id"],
        "scopes": normalize_scopes(row.get("scopes")) or [],
        "type": "api_key",
    }


def scopes_for_token(token: str) -> Optional[List[str]]:
    """Scopes in force for a raw bearer token, or None for unrestricted.

    Only `vlab_` tokens have scopes from this module; anything else is an
    Auth0 dashboard session, which is unrestricted exactly as a human session
    in the dashboard is.

    An unverifiable token returns None rather than raising: `get_current_user`
    is what turns a bad token into a 401, and a response from here would mask
    it with a worse error.
    """
    if not token.startswith(TOKEN_PREFIX):
        return None

    try:
        claims = verify_api_key(token)
    except AuthError:
        return None

    return claims["scopes"]


# --------------------------------------------------------------------------
# Scope enforcement
# --------------------------------------------------------------------------


def require_scope(scope: str):
    """Dependency factory: `Depends(require_scope("studies:write"))`.

    Note this re-verifies the token that `get_current_user` already verified.
    For an API key that is a cached row lookup — microseconds — and the
    alternative is threading state through `deps.py`, which is shared with
    other route modules. For an Auth0 token it does nothing at all.
    """

    async def _require(
        credentials: Annotated[HTTPAuthorizationCredentials, Depends(security)],
    ) -> None:
        scopes = scopes_for_token(credentials.credentials)
        if not scopes_allow(scopes, scope):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"This API key is not scoped for {scope}",
            )

    return _require


async def scope_enforcement_middleware(request: Request, call_next):
    """Deny scoped keys on routes their scopes do not cover.

    Why a middleware and not a dependency on every route: a dependency has to be
    added to each route to have any effect, so a route added without one is
    silently reachable by every scoped key. This is fail-closed instead —
    an unclassified path (`required_scope` returns None) is DENIED for scoped
    keys. Unscoped keys and Auth0 sessions are unaffected either way, so a new
    route is never broken for existing callers, only for scoped ones, which is
    the direction a mistake should point.

    Mount it INSIDE the CORS middleware (i.e. add it to the app before
    `add_middleware(CORSMiddleware, ...)`), so that a 403 from here still gets
    CORS headers. Starlette runs the last-added middleware outermost.
    """
    if request.url.path in PUBLIC_PATHS:
        return await call_next(request)

    auth_header = request.headers.get("authorization") or ""
    scheme, _, token = auth_header.partition(" ")
    if scheme.lower() != "bearer" or not token:
        return await call_next(request)

    scopes = scopes_for_token(token)
    if not is_authorized(scopes, request.method, request.url.path):
        wanted = required_scope(request.method, request.url.path) or request.url.path
        return JSONResponse(
            status_code=status.HTTP_403_FORBIDDEN,
            content={"detail": f"This API key is not scoped for {wanted}"},
        )

    return await call_next(request)


def add_scope_enforcement(app) -> None:
    """One-line wiring for `server.py`. See `scope_enforcement_middleware`."""
    app.middleware("http")(scope_enforcement_middleware)


# --------------------------------------------------------------------------
# Mint
# --------------------------------------------------------------------------


def actor_for_request(bearer: str) -> str:
    """Who performed a management mutation: the dashboard session, or the key
    that was itself the caller. Used for the credential_events audit trail."""
    if not bearer.startswith(TOKEN_PREFIX):
        return "dashboard"
    try:
        public_id, _ = parse_api_key_token(bearer)
    except ValueError:
        return "dashboard"
    return f"api:{public_id}"


def issue_api_key(
    user_id: str,
    name: str,
    scopes: List[str],
    ttl_days: int = API_KEY_TTL_DAYS,
    issued_at: Optional[datetime] = None,
    created_via: str = "dashboard",
) -> tuple[str, str]:
    """Mint a v2 key and persist its row. Returns (token, public_id).

    Row first, token second is the only order that can be right: validity is
    positive (a key is live iff its row is live), so a token handed out before
    its row existed would be dead on arrival and a token whose row write failed
    would never have been handed out at all.

    Raises psycopg.errors.UniqueViolation only when the (user, name) conflict
    won a race with the caller's pre-check. A public_id collision retries with a
    fresh id instead: that index exists for lookup, not for ceremony.
    """
    now = issued_at or _now()
    expires_at = now + timedelta(days=ttl_days)

    for _ in range(4):
        public_id = _random_base62(PUBLIC_ID_LENGTH)
        secret = _random_secret()
        try:
            _insert_key_row(
                user_id=user_id,
                public_id=public_id,
                secret_hash=hash_secret(secret),
                name=name,
                scopes=scopes,
                expires_at=expires_at,
                created_via=created_via,
            )
        except psycopg.errors.UniqueViolation:
            if _active_name_exists(user_id=user_id, name=name):
                raise
            continue

        return f"{TOKEN_PREFIX}{public_id}_{secret}", public_id

    # 62^8 public ids; four collisions in a row is not a real code path.
    raise RuntimeError("could not generate a unique public id")  # pragma: no cover


# --------------------------------------------------------------------------
# Routes
# --------------------------------------------------------------------------


class CreateApiKeyRequest(BaseModel):
    name: str
    # Required: a v2 key is never minted unrestricted by omission. "Full
    # access" is an explicit ["*"], which the UI badges as such.
    scopes: List[str]
    # NOTE: no expires_in_days. The life of a key is fixed at 365 days; a key
    # that needs to die sooner is rotated or revoked. An expires_in_days in the
    # body is ignored (pydantic drops unknown fields).


class CreateApiKeyResponseData(BaseModel):
    # name/id/token are the shape `dashboard/src/helpers/api.ts` consumes and
    # MUST NOT change. scopes/expires_at are additive.
    name: str
    id: str
    token: str
    scopes: List[str]
    expires_at: str


class CreateApiKeyResponse(BaseModel):
    data: CreateApiKeyResponseData


class ApiKeyInfo(BaseModel):
    id: str
    name: str
    scopes: List[str]
    created: Optional[datetime] = None
    expires_at: Optional[str] = None
    expired: bool = False
    revoked: bool = False
    last_used_at: Optional[datetime] = None
    revoked_at: Optional[datetime] = None


class ListApiKeysResponseData(BaseModel):
    keys: List[ApiKeyInfo]


class ListApiKeysResponse(BaseModel):
    data: ListApiKeysResponseData


class UpdateApiKeyRequest(BaseModel):
    name: Optional[str] = None
    scopes: Optional[List[str]] = None


def _validate_name(name: str) -> str:
    name = name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="name must not be blank")
    if len(name) > 200:
        raise HTTPException(
            status_code=400, detail="name must be 200 characters or fewer"
        )
    return name


def _key_info(row: Dict[str, Any], now: Optional[datetime] = None) -> ApiKeyInfo:
    now = now or _now()
    expires_at = row.get("expires_at")
    revoked_at = row.get("revoked_at")
    return ApiKeyInfo(
        id=row["public_id"],
        name=row["name"],
        scopes=normalize_scopes(row.get("scopes")) or [],
        created=row.get("created_at"),
        expires_at=expires_at.isoformat() if expires_at else None,
        expired=expires_at is not None and expires_at <= now,
        revoked=revoked_at is not None,
        last_used_at=row.get("last_used_at"),
        revoked_at=revoked_at,
    )


@router.post("/users/api-keys", status_code=201)
async def create_api_key(
    key_request: CreateApiKeyRequest,
    user: Annotated[User, Depends(get_current_user)],
    credentials: Annotated[HTTPAuthorizationCredentials, Depends(security)],
    _: Annotated[None, Depends(require_scope("auth:write"))] = None,
) -> CreateApiKeyResponse:
    """Mint a key. The 201 body is the only place the secret ever appears."""
    name = _validate_name(key_request.name)
    scopes = validate_scopes(key_request.scopes)

    # Attenuation, checked here rather than in the middleware because the
    # middleware only sees the path. A `studies:write` key reaching this route
    # at all already means somebody granted `auth:write` deliberately; this is
    # what stops that key from minting itself a wider one.
    caller_scopes = scopes_for_token(credentials.credentials)
    if not scopes_allow(caller_scopes, "auth:write"):
        raise HTTPException(
            status_code=403, detail="This API key is not scoped for auth:write"
        )
    if not can_grant_scopes(caller_scopes, scopes):
        raise HTTPException(
            status_code=403,
            detail="Cannot mint a key with more scopes than the key minting it",
        )

    if _active_name_exists(user.user_id, name):
        # active_name_per_user. Surfaced rather than swallowed: silently
        # returning a second live key with the same name would make the list
        # endpoint ambiguous.
        raise HTTPException(
            status_code=409, detail=f"An API key named '{name}' already exists"
        )

    try:
        token, public_id = issue_api_key(
            user_id=user.user_id, name=name, scopes=scopes
        )
    except psycopg.errors.UniqueViolation:
        raise HTTPException(
            status_code=409, detail=f"An API key named '{name}' already exists"
        )

    row = _select_key_row(public_id)
    expires_at = row["expires_at"] if row else _now() + timedelta(
        days=API_KEY_TTL_DAYS
    )

    record_credential_event(
        user_id=user.user_id,
        action="created",
        object_key=public_id,
        actor=actor_for_request(credentials.credentials),
    )

    return CreateApiKeyResponse(
        data=CreateApiKeyResponseData(
            name=name,
            id=public_id,
            token=token,
            scopes=scopes,
            expires_at=expires_at.isoformat(),
        )
    )


@router.get("/users/api-keys")
async def list_api_keys(
    user: Annotated[User, Depends(get_current_user)],
    include_revoked: bool = False,
    _: Annotated[None, Depends(require_scope("auth:read"))] = None,
) -> ListApiKeysResponse:
    """List this user's live keys; revoked ones only behind include_revoked."""
    now = _now()
    keys = [
        _key_info(row, now)
        for row in _select_key_rows(user.user_id, include_revoked)
    ]
    return ListApiKeysResponse(data=ListApiKeysResponseData(keys=keys))


@router.patch("/users/api-keys/{public_id}")
async def update_api_key(
    public_id: str,
    update: UpdateApiKeyRequest,
    user: Annotated[User, Depends(get_current_user)],
    credentials: Annotated[HTTPAuthorizationCredentials, Depends(security)],
    _: Annotated[None, Depends(require_scope("auth:write"))] = None,
) -> ApiKeyInfo:
    """Rename and/or narrow a key. Widening is a 400, and the row is left
    untouched — a management route may never hand out power the key did not
    already have."""
    row = _select_live_key(user.user_id, public_id)
    if row is None:
        # 404 rather than 403 on somebody else's public id, so this never
        # confirms that another user's key exists.
        raise HTTPException(status_code=404, detail="No such API key")

    if update.name is None and update.scopes is None:
        raise HTTPException(status_code=400, detail="nothing to update")

    new_name = None
    if update.name is not None:
        new_name = _validate_name(update.name)

    new_scopes = None
    if update.scopes is not None:
        new_scopes = validate_scopes(update.scopes)
        current = normalize_scopes(row.get("scopes")) or []
        # Narrow-only: every scope the request keeps must already be granted by
        # the row. Dropping `*` is fine (everything was granted by it); adding
        # anything else, or asking for unrestricted, is not expressible here
        # and is a 400.
        widening = [s for s in new_scopes if not scopes_allow(current, s)]
        if widening:
            raise HTTPException(
                status_code=400,
                detail=(
                    "scopes can only be narrowed: the key does not already "
                    f"grant {', '.join(widening)}"
                ),
            )

    if new_name is not None and new_name != row["name"]:
        if _active_name_exists(user.user_id, new_name):
            raise HTTPException(
                status_code=409,
                detail=f"An API key named '{new_name}' already exists",
            )

    try:
        _update_key_row(user.user_id, public_id, new_name, new_scopes)
    except psycopg.errors.UniqueViolation:
        raise HTTPException(
            status_code=409,
            detail=f"An API key named '{new_name}' already exists",
        )

    # The cached row still carries the old name/scopes; drop it so the
    # narrowing takes effect on this replica immediately rather than after
    # the TTL.
    _cache.delete(_cache_key(public_id))

    record_credential_event(
        user_id=user.user_id,
        action="updated",
        object_key=public_id,
        actor=actor_for_request(credentials.credentials),
    )

    row = _select_live_key(user.user_id, public_id)
    # Cannot be None: the row was live a moment ago and only these routes
    # mutate it. The fall-through answers nothing if a concurrent revoke won.
    if row is None:
        raise HTTPException(status_code=404, detail="No such API key")
    return _key_info(row)


@router.post("/users/api-keys/{public_id}/rotate", status_code=201)
async def rotate_api_key(
    public_id: str,
    user: Annotated[User, Depends(get_current_user)],
    credentials: Annotated[HTTPAuthorizationCredentials, Depends(security)],
    _: Annotated[None, Depends(require_scope("auth:write"))] = None,
) -> CreateApiKeyResponse:
    """Replace a live key's secret. Everything else about the row — name,
    scopes, public id, expiry — is unchanged. The 201 body is the only place
    the new secret ever appears; there is no grace period, and overlap is
    what minting a second key is for."""
    row = _select_live_key(user.user_id, public_id)
    if row is None:
        raise HTTPException(status_code=404, detail="No such API key")

    secret = _random_secret()
    name = _rotate_key_row(user.user_id, public_id, hash_secret(secret))
    if name is None:
        raise HTTPException(status_code=404, detail="No such API key")

    # The cached row still carries the old hash; drop it so the OLD secret
    # stops working on this replica immediately (and everywhere else within
    # the TTL — the same bound revocation has).
    _cache.delete(_cache_key(public_id))

    record_credential_event(
        user_id=user.user_id,
        action="rotated",
        object_key=public_id,
        actor=actor_for_request(credentials.credentials),
    )

    row = _select_live_key(user.user_id, public_id)
    return CreateApiKeyResponse(
        data=CreateApiKeyResponseData(
            name=name,
            id=public_id,
            token=f"{TOKEN_PREFIX}{public_id}_{secret}",
            scopes=normalize_scopes(row.get("scopes")) or [] if row else [],
            expires_at=row["expires_at"].isoformat() if row else None,
        )
    )


def revoke_key_for_user(user_id: str, public_id: str, actor: str) -> bool:
    """Soft-revoke one of the caller's keys. Shared by the DELETE route and
    the MCP revoke tool. Returns False when the id is not one of this user's
    keys (unknown or somebody else's: the same answer either way)."""
    if _revoke_key_row(user_id, public_id) is None:
        if _select_any_key(user_id, public_id) is None:
            return False
        return True

    # Local eviction only. Other replicas keep serving this key until their own
    # cache entry ages out — up to CACHE_TTL_SECONDS. That window is the price
    # of negative caching and is stated in the route so nobody has to infer it.
    _cache.delete(_cache_key(public_id))

    record_credential_event(
        user_id=user_id,
        action="revoked",
        object_key=public_id,
        actor=actor,
    )
    return True


@router.delete("/users/api-keys/{public_id}", status_code=204)
async def revoke_api_key(
    public_id: str,
    user: Annotated[User, Depends(get_current_user)],
    credentials: Annotated[HTTPAuthorizationCredentials, Depends(security)],
    _: Annotated[None, Depends(require_scope("auth:write"))] = None,
):
    """Revoke a key (soft: the row stays for audit and to hold the name's
    history). Idempotent: a second DELETE on a revoked key is still a 204."""
    if not revoke_key_for_user(
        user_id=user.user_id,
        public_id=public_id,
        actor=actor_for_request(credentials.credentials),
    ):
        # 404 rather than 403 on somebody else's public id, so this never
        # confirms that another user's key exists.
        raise HTTPException(status_code=404, detail="No such API key")

    # Explicit empty response: a 204 must not carry a body, and returning None
    # would have FastAPI serialise `null` into one.
    return Response(status_code=status.HTTP_204_NO_CONTENT)
