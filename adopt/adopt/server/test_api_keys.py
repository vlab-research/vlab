"""Tests for API keys v2 (`planning/credentials-and-api-keys.md` §4 Phase 1).

The properties worth asserting, and why each one is here:

- mint -> use -> revoke -> rejected: the whole point.
- the secret crosses the wire exactly once, at mint; no other response ever
  contains it, in any field, on any route.
- rotate keeps everything but the secret; the old secret dies immediately on
  the rotating replica and the new one works on the same row.
- PATCH may only narrow or rename: widening is a 400 and leaves the row
  untouched, which is the property that keeps a management key from making any
  key more powerful than it already was.
- positive validity: a perfectly-shaped token with no live row is dead.
- a JWT-shaped bearer is rejected outright — the HS256 acceptance path is
  gone, by decision, and this pins the clean break.
- the v1 routes are gone (404, not a silent behaviour change).
- scopes are required at mint, and the lifetime is fixed: expires_in_days in
  the body changes nothing.
- credential_events records every mutation, naming who did it.
"""

import hashlib
import hmac
import json as jsonlib
import os
import uuid
from datetime import datetime, timedelta, timezone
from test.dbfix import _reset_db
from test.dbfix import cnf as db_conf
from typing import Annotated
from unittest.mock import patch

import jwt
import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from ..db import execute

os.environ["PG_URL"] = db_conf
os.environ["AUTH0_DOMAIN"] = "_"
os.environ["AUTH0_AUDIENCE"] = "_"

from . import api_keys as ak  # noqa: E402
from . import auth  # noqa: E402
from .auth import DifferentAuthError  # noqa: E402
from .deps import (  # noqa: E402
    CodedHTTPException,
    User,
    coded_http_exception_handler,
    get_current_user,
)

user_id = "test|api-keys"
other_user_id = "test|api-keys-other"

# A token that is not one of ours at all. `verify_token` is mocked per test to
# decide whether it authenticates (dashboard session) or raises
# DifferentAuthError (a JWT-shaped bearer: dead since the v2 cutover). A real
# v2 key never consults it, so the mock does not need flipping mid-test.
AUTH0_TOKEN = "verysecret"


# --------------------------------------------------------------------------
# A test app: the router under test plus stubs standing in for the real
# server.py routes, so the path -> scope map is exercised against the paths it
# will actually see. server.py itself is owned by another change and is not
# imported here.
# --------------------------------------------------------------------------


def _make_app() -> FastAPI:
    app = FastAPI()
    app.add_exception_handler(CodedHTTPException, coded_http_exception_handler)
    # Added first so it is the INNERMOST middleware, which is where it belongs
    # in server.py too (inside CORS, so a 403 still gets CORS headers).
    ak.add_scope_enforcement(app)
    app.include_router(ak.router)

    async def _ok(user: Annotated[User, Depends(get_current_user)]):
        return {"user": user.user_id}

    for path in (
        "/{org_id}/studies/{slug}/confs/general",
        "/{org_id}/studies/{slug}/copy-from",
        "/{org_id}/optimize/{slug}/instruction",
    ):
        app.post(path)(_ok)

    for path in (
        "/{org_id}/studies/{slug}/confs/{conf_type}",
        "/{org_id}/studies/{slug}/ad-attributions",
        "/{org_id}/studies/{slug}/recruitment-stats",
        "/{org_id}/studies/{slug}/strata-progress",
        "/{org_id}/optimize/{slug}",
        # The discovery pair. `/orgs` is the only path on this service that is
        # neither `/users/...` nor `/{org_id}/...`, so it is the one that
        # needed a branch of its own in `required_scope`.
        "/orgs",
        "/{org_id}/studies",
    ):
        app.get(path)(_ok)

    app.get("/health")(lambda: "OK")

    # A route the scope map does not know about, to assert fail-closed.
    app.get("/{org_id}/studies/{slug}/unclassified")(_ok)

    return app


client = TestClient(_make_app())

ORG = str(uuid.uuid4())


# --------------------------------------------------------------------------
# Fixtures and helpers
# --------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def clean_db():
    _reset_db()
    ak.clear_api_key_cache()
    execute(db_conf, "insert into users (id) values (%s)", (user_id,))
    execute(db_conf, "insert into users (id) values (%s)", (other_user_id,))
    yield
    ak.clear_api_key_cache()


def _headers(token: str):
    return {"Authorization": f"Bearer {token}"}


def _as_dashboard(verify_mock, sub: str = user_id):
    """Make the Auth0 path authenticate as `sub`. Used for requests the
    dashboard makes: mints, lists, rotates, revokes."""
    verify_mock.side_effect = None
    verify_mock.return_value = {"sub": sub}


def _mint(verify_mock, name: str, scopes=None, extra_body=None, sub: str = user_id):
    """Mint a key as the dashboard would, over Auth0 auth."""
    _as_dashboard(verify_mock, sub)
    body = {"name": name, "scopes": scopes if scopes is not None else ["*"]}
    if extra_body:
        body.update(extra_body)
    return client.post("/users/api-keys", headers=_headers(AUTH0_TOKEN), json=body)


def _row(public_id: str, column: str):
    from ..db import query

    rows = list(
        query(
            db_conf,
            f"SELECT {column} FROM api_keys WHERE public_id = %s",  # noqa: S608
            (public_id,),
            as_dict=True,
        )
    )
    return rows[0][column] if rows else None


def _events(public_id: str):
    from ..db import query

    return list(
        query(
            db_conf,
            "SELECT action, actor, object_key FROM credential_events "
            "WHERE object_key = %s ORDER BY at ASC",
            (public_id,),
            as_dict=True,
        )
    )


CONFS = f"/{ORG}/studies/s/confs/general"
OPTIMIZE = f"/{ORG}/optimize/s/instruction"


# --------------------------------------------------------------------------
# Pure scope logic — no database, no app
# --------------------------------------------------------------------------


def test_scope_grants_write_implies_read():
    assert ak.scope_grants("studies:write", "studies:read")
    assert not ak.scope_grants("studies:read", "studies:write")
    assert ak.scope_grants("studies:read", "studies:read")
    assert not ak.scope_grants("studies:read", "responses:read")
    assert ak.scope_grants("*", "anything:write")
    assert ak.scope_grants("studies:*", "studies:write")
    assert not ak.scope_grants("studies:read", "studies:*")


def test_absent_scopes_is_the_dashboard_session_not_a_key():
    # None now means only an Auth0 session: unrestricted for a human, never a
    # state a v2 key can be in.
    assert ak.normalize_scopes(None) is None
    assert ak.scopes_allow(None, "studies:write")
    assert ak.is_authorized(None, "POST", f"/{ORG}/studies/s/confs/general")

    # An empty list is NOT unrestricted — it denies everything.
    assert ak.normalize_scopes([]) == []
    assert not ak.scopes_allow([], "studies:read")

    # Nor is a malformed claim: it must not be more powerful than a good one.
    assert ak.normalize_scopes(17) == []


def test_required_scope_maps_vlab_paths():
    # The org id is segment 1, so the resource has to be read from segment 2 --
    # a fly-style first-segment lookup would classify everything by a UUID.
    assert (
        ak.required_scope("POST", f"/{ORG}/studies/s/confs/general") == "studies:write"
    )
    assert ak.required_scope("GET", f"/{ORG}/studies/s/confs/general") == "studies:read"
    assert ak.required_scope("POST", f"/{ORG}/studies/s/copy-from") == "studies:write"
    assert (
        ak.required_scope("GET", f"/{ORG}/studies/s/ad-attributions")
        == "responses:read"
    )
    assert (
        ak.required_scope("GET", f"/{ORG}/studies/s/ad-attributions.csv")
        == "responses:read"
    )
    assert (
        ak.required_scope("GET", f"/{ORG}/studies/s/recruitment-stats") == "stats:read"
    )
    assert ak.required_scope("GET", f"/{ORG}/studies/s/cost-over-time") == "stats:read"
    assert ak.required_scope("GET", f"/{ORG}/studies/s/strata-progress") == "stats:read"
    assert ak.required_scope("GET", f"/{ORG}/optimize/s") == "optimize:read"
    assert (
        ak.required_scope("POST", f"/{ORG}/optimize/s/instruction") == "optimize:write"
    )
    assert ak.required_scope("POST", "/users/api-keys") == "auth:write"
    assert ak.required_scope("GET", "/users/api-keys") == "auth:read"

    # Discovery. `/{org}/studies` needed no new branch: the `studies` area's
    # empty tail already covered it, which is why the create route (a POST to
    # the same path) has always been `studies:write`.
    assert ak.required_scope("GET", f"/{ORG}/studies") == "studies:read"
    assert ak.required_scope("POST", f"/{ORG}/studies") == "studies:write"
    # `/orgs` is `studies:read` rather than an `orgs` resource of its own: an
    # org is the namespace a study lives in, and inventing a resource would
    # have widened, retroactively, what an already-issued key needs to
    # complete the runbook.
    assert ak.required_scope("GET", "/orgs") == "studies:read"
    # Matched exactly. A deeper path under /orgs is unclassified and therefore
    # denied for a scoped key, rather than inheriting `studies:read`.
    assert ak.required_scope("GET", "/orgs/abc/members") is None

    # The Meta Graph proxy. Every route under /{org}/meta, including the
    # nested creative one, classifies on the area segment alone.
    assert ak.required_scope("GET", f"/{ORG}/meta/adaccounts") == "meta:read"
    assert ak.required_scope("GET", f"/{ORG}/meta/campaigns") == "meta:read"
    assert ak.required_scope("GET", f"/{ORG}/meta/ads") == "meta:read"
    assert ak.required_scope("GET", f"/{ORG}/meta/ads/123/creative") == "meta:read"
    assert ak.required_scope("GET", f"/{ORG}/meta/credentials") == "meta:read"

    # `meta` is deliberately NOT implied by `studies` — the proxy reads the
    # researcher's whole Meta estate, not this org's study configuration.
    assert not ak.is_authorized(["studies:write"], "GET", f"/{ORG}/meta/adaccounts")
    assert ak.is_authorized(["meta:read"], "GET", f"/{ORG}/meta/adaccounts")
    assert not ak.is_authorized(["meta:read"], "GET", f"/{ORG}/studies/s/confs")

    # Unknown -> None -> denied for a scoped key (fail closed).
    assert ak.required_scope("GET", f"/{ORG}/studies/s/unclassified") is None
    assert not ak.is_authorized(
        ["studies:read"], "GET", f"/{ORG}/studies/s/unclassified"
    )
    # ...but `*` still passes, because `*` means what absent means for a
    # dashboard session — and is now always explicitly asked for.
    assert ak.is_authorized(["*"], "GET", f"/{ORG}/studies/s/unclassified")


def test_can_grant_scopes_is_attenuating():
    assert ak.can_grant_scopes(None, ["studies:read"])
    assert ak.can_grant_scopes(None, ["*"])
    assert ak.can_grant_scopes(["studies:write"], ["studies:read"])
    assert not ak.can_grant_scopes(["studies:read"], ["studies:write"])
    # Full access must be explicitly minter-granted; nobody mints `*` by
    # omitting scopes anymore.
    assert not ak.can_grant_scopes(["studies:write", "auth:write"], ["*"])


def test_validate_scopes_rejects_typos_and_absence():
    from fastapi import HTTPException

    # Absence is the compatibility rule that died with v2: scopes are required.
    with pytest.raises(HTTPException) as e:
        ak.validate_scopes(None)
    assert e.value.status_code == 400

    assert ak.validate_scopes(["studies:read", "studies:read"]) == ["studies:read"]

    with pytest.raises(HTTPException) as e:
        ak.validate_scopes(["studies:reed"])
    assert e.value.status_code == 400

    with pytest.raises(HTTPException):
        ak.validate_scopes([])


# --------------------------------------------------------------------------
# Token format
# --------------------------------------------------------------------------


def test_parse_token_is_strict():
    public_id, secret = ak.parse_api_key_token(
        "vlab_0123abcd_" + "0" * ak.SECRET_LENGTH
    )
    assert public_id == "0123abcd"
    assert secret == "0" * ak.SECRET_LENGTH

    # Wrong prefix, wrong lengths, wrong alphabet, JWTs: all ValueError, and
    # therefore never looked up in the database.
    for bad in (
        "vlab_short_" + "x" * ak.SECRET_LENGTH,
        "vlab_" + "x" * 9 + "_" + "x" * ak.SECRET_LENGTH,
        "fly_aaaaaaaaa_" + "x" * ak.SECRET_LENGTH,
        "vlab_0123abcd_-bad-",
        "vlab_0123abcd",
        "header." + "x" * 20 + "." + "y" * 20,
        "vlab_" + "x" * 8 + "_",
    ):
        with pytest.raises(ValueError):
            ak.parse_api_key_token(bad)


def test_minted_tokens_have_the_v2_shape():
    token, public_id = ak.issue_api_key(user_id, "shape", ["*"])
    assert token.startswith("vlab_")
    match = ak._TOKEN_RE.match(token)
    assert match is not None
    # The handle the routes address is inside the token, and is not the secret.
    assert match.group(1) == public_id
    assert len(public_id) == ak.PUBLIC_ID_LENGTH
    assert len(match.group(2)) == ak.SECRET_LENGTH


def test_hash_secret_is_sha256_of_the_secret():
    assert ak.hash_secret("abc") == hashlib.sha256(b"abc").digest()


# --------------------------------------------------------------------------
# The cache
# --------------------------------------------------------------------------


def test_ttl_cache_caches_negatives_and_expires():
    cache = ak.TtlCache(ttl_seconds=30)

    assert cache.get("k", now=0) is ak.TtlCache._MISS

    # A cached None is a real answer ("known not to exist"), distinguishable
    # from a miss. That distinction is what stops replayed random public ids
    # becoming one database read each.
    cache.set("k", None, now=0)
    assert cache.get("k", now=10) is None
    assert cache.get("k", now=29.9) is None
    assert cache.get("k", now=30) is ak.TtlCache._MISS


def test_ttl_cache_is_bounded():
    cache = ak.TtlCache(ttl_seconds=30, max_entries=3)
    for i in range(5):
        cache.set(f"k{i}", i, now=0)
    assert len(cache) == 3
    assert cache.get("k0", now=0) is ak.TtlCache._MISS
    assert cache.get("k4", now=0) == 4


def test_unknown_public_ids_are_negatively_cached():
    """Replaying random handles must not become one database read per request."""
    bad = "vlab_zzzzzzzz_" + "x" * ak.SECRET_LENGTH
    assert client.get(CONFS, headers=_headers(bad)).status_code == 401

    ak.clear_api_key_cache()
    with patch.object(ak, "_select_key_row") as select:
        select.return_value = None
        for _ in range(4):
            assert client.get(CONFS, headers=_headers(bad)).status_code == 401
    # The first use in the window read the database once; every use after
    # that answers from the negative cache entry.
    assert select.call_count == 1


# --------------------------------------------------------------------------
# Mint / use / rotate / revoke
# --------------------------------------------------------------------------


@patch("adopt.server.auth.verify_token")
def test_mint_response_shape(verify_mock):
    """The fields mint used to return, still returned; the token is new."""
    res = _mint(verify_mock, "dashboard-key", scopes=["studies:read"])
    assert res.status_code == 201, res.text

    data = res.json()["data"]
    assert data["name"] == "dashboard-key"
    assert data["token"].startswith("vlab_")
    assert data["id"]
    assert data["scopes"] == ["studies:read"]
    assert data["expires_at"]
    # The handle in the body is the handle in the token.
    assert data["token"].startswith(f"vlab_{data['id']}_")


@patch("adopt.server.auth.verify_token")
def test_the_secret_appears_only_in_the_mint_response(verify_mock):
    """The invariant this whole plan exists for, asserted the blunt way."""
    res = _mint(verify_mock, "secret-once", scopes=["*"])
    token = res.json()["data"]["token"]

    second = _mint(verify_mock, "other-name", scopes=["*"])
    list_res = client.get(
        "/users/api-keys",
        headers=_headers(second.json()["data"]["token"]),
    )
    assert list_res.status_code == 200

    without_secret = list_res.json()
    # Schema assertions, the point being that no route can learn to leak: the
    # old secret-bearing field names must not exist as fields, and the token
    # string must not appear anywhere.
    assert token not in jsonlib.dumps(without_secret)

    def _keys(node):
        if isinstance(node, dict):
            for k, v in node.items():
                yield k
                yield from _keys(v)
        elif isinstance(node, list):
            for item in node:
                yield from _keys(item)

    body_keys = set(_keys(without_secret))
    for forbidden in ("secret", "secret_hash", "token", "credentials", "details"):
        assert forbidden not in body_keys


@patch("adopt.server.auth.verify_token")
def test_mint_use_revoke_rejected(verify_mock):
    res = _mint(verify_mock, "agent", scopes=["*"])
    token = res.json()["data"]["token"]
    key_id = res.json()["data"]["id"]

    ok = client.get(CONFS, headers=_headers(token))
    assert ok.status_code == 200
    assert ok.json()["user"] == user_id

    revoked = client.delete(f"/users/api-keys/{key_id}", headers=_headers(token))
    assert revoked.status_code == 204

    dead = client.get(CONFS, headers=_headers(token))
    assert dead.status_code == 401


@patch("adopt.server.auth.verify_token")
def test_rotating_one_key_leaves_the_other_working(verify_mock):
    a = _mint(verify_mock, "key-a", scopes=["*"]).json()["data"]
    b = _mint(verify_mock, "key-b", scopes=["*"]).json()["data"]

    _as_dashboard(verify_mock)
    rotated = client.post(
        f"/users/api-keys/{a['id']}/rotate", headers=_headers(AUTH0_TOKEN)
    )
    assert rotated.status_code == 201, rotated.text
    new_a = rotated.json()["data"]

    assert (
        client.get(CONFS, headers=_headers(a["token"])).status_code == 401
    )
    assert client.get(CONFS, headers=_headers(new_a["token"])).status_code == 200
    assert client.get(CONFS, headers=_headers(b["token"])).status_code == 200


@patch("adopt.server.auth.verify_token")
def test_rotate_preserves_everything_but_the_secret(verify_mock):
    minted = _mint(
        verify_mock, "stable", scopes=["studies:read", "stats:read"]
    ).json()["data"]
    old_expires = _row(minted["id"], "expires_at")

    _as_dashboard(verify_mock)
    rotated = client.post(
        f"/users/api-keys/{minted['id']}/rotate", headers=_headers(AUTH0_TOKEN)
    )
    new = rotated.json()["data"]

    assert new["id"] == minted["id"]
    assert new["name"] == minted["name"]
    assert new["scopes"] == minted["scopes"]
    assert new["expires_at"] == minted["expires_at"]
    assert _row(minted["id"], "expires_at") == old_expires
    assert new["token"] != minted["token"]


@patch("adopt.server.auth.verify_token")
def test_revoking_a_revoked_key_is_still_204(verify_mock):
    minted = _mint(verify_mock, "idempotent", scopes=["*"]).json()["data"]

    _as_dashboard(verify_mock)
    assert (
        client.delete(
            f"/users/api-keys/{minted['id']}", headers=_headers(AUTH0_TOKEN)
        ).status_code
        == 204
    )
    assert (
        client.delete(
            f"/users/api-keys/{minted['id']}", headers=_headers(AUTH0_TOKEN)
        ).status_code
        == 204
    )


@patch("adopt.server.auth.verify_token")
def test_reusing_a_name_does_not_resurrect_the_revoked_key(verify_mock):
    """Revocation frees the name (soft revoke releases it), so "agent" can be
    minted again — and the old token must stay dead, because validity is
    keyed on the row, and the new row is a different row."""
    first = _mint(verify_mock, "agent", scopes=["*"]).json()["data"]

    _as_dashboard(verify_mock)
    assert (
        client.delete(
            f"/users/api-keys/{first['id']}", headers=_headers(AUTH0_TOKEN)
        ).status_code
        == 204
    )

    second = _mint(verify_mock, "agent", scopes=["*"]).json()["data"]
    assert second["id"] != first["id"]

    assert (
        client.get(CONFS, headers=_headers(first["token"])).status_code == 401
    )
    assert (
        client.get(CONFS, headers=_headers(second["token"])).status_code == 200
    )


@patch("adopt.server.auth.verify_token")
def test_duplicate_live_name_is_a_conflict(verify_mock):
    assert _mint(verify_mock, "agent", scopes=["*"]).status_code == 201
    assert _mint(verify_mock, "agent", scopes=["*"]).status_code == 409


@patch("adopt.server.auth.verify_token")
def test_revoking_someone_elses_key_is_a_404(verify_mock):
    """404 and not 403, so this never confirms another user's key exists."""
    mine = _mint(verify_mock, "mine", scopes=["*"]).json()["data"]

    verify_mock.side_effect = None
    verify_mock.return_value = {"sub": other_user_id}
    res = client.delete(f"/users/api-keys/{mine['id']}", headers=_headers(AUTH0_TOKEN))
    assert res.status_code == 404

    # ...and the key still works.
    assert client.get(CONFS, headers=_headers(mine["token"])).status_code == 200


@patch("adopt.server.auth.verify_token")
def test_list_api_keys(verify_mock):
    _mint(verify_mock, "one", scopes=["studies:read"])
    _mint(verify_mock, "two", scopes=["*"])

    _as_dashboard(verify_mock)
    res = client.get("/users/api-keys", headers=_headers(AUTH0_TOKEN))
    assert res.status_code == 200

    keys = res.json()["data"]["keys"]
    assert {k["name"] for k in keys} == {"one", "two"}
    by_name = {k["name"]: k for k in keys}
    assert by_name["one"]["scopes"] == ["studies:read"]
    assert by_name["two"]["scopes"] == ["*"]
    assert all(k["expired"] is False for k in keys)
    assert all(k["revoked"] is False for k in keys)
    assert all(k["id"] for k in keys)
    assert "legacy_revocations" not in res.json()["data"]

    # Another user sees none of them.
    verify_mock.return_value = {"sub": other_user_id}
    other = client.get("/users/api-keys", headers=_headers(AUTH0_TOKEN))
    assert other.json()["data"]["keys"] == []


@patch("adopt.server.auth.verify_token")
def test_revoked_keys_are_hidden_behind_the_flag(verify_mock):
    minted = _mint(verify_mock, "hidden", scopes=["*"]).json()["data"]

    _as_dashboard(verify_mock)
    client.delete(f"/users/api-keys/{minted['id']}", headers=_headers(AUTH0_TOKEN))

    default = client.get("/users/api-keys", headers=_headers(AUTH0_TOKEN)).json()
    assert default["data"]["keys"] == []

    shown = client.get(
        "/users/api-keys", params={"include_revoked": "true"},
        headers=_headers(AUTH0_TOKEN),
    ).json()
    keys = shown["data"]["keys"]
    assert [k["name"] for k in keys] == ["hidden"]
    assert keys[0]["revoked"] is True
    assert keys[0]["revoked_at"] is not None


# --------------------------------------------------------------------------
# PATCH: rename / narrow only
# --------------------------------------------------------------------------


@patch("adopt.server.auth.verify_token")
def test_patch_narrows_in_place(verify_mock):
    minted = _mint(verify_mock, "wide", scopes=["studies:write"]).json()["data"]

    _as_dashboard(verify_mock)
    res = client.patch(
        f"/users/api-keys/{minted['id']}",
        headers=_headers(AUTH0_TOKEN),
        json={"scopes": ["studies:read"]},
    )
    assert res.status_code == 200, res.text
    assert res.json()["scopes"] == ["studies:read"]

    # Narrowing takes effect immediately, on the serving replica, without
    # reissuing the token: same token, less power.
    assert client.get(CONFS, headers=_headers(minted["token"])).status_code == 200
    assert client.post(CONFS, headers=_headers(minted["token"])).status_code == 403


@patch("adopt.server.auth.verify_token")
def test_patch_widening_is_a_400_and_leaves_the_row_untouched(verify_mock):
    minted = _mint(verify_mock, "narrow", scopes=["studies:write"]).json()["data"]

    _as_dashboard(verify_mock)
    res = client.patch(
        f"/users/api-keys/{minted['id']}",
        headers=_headers(AUTH0_TOKEN),
        json={"scopes": ["responses:read"]},
    )
    assert res.status_code == 400
    assert "narrowed" in res.json()["detail"]

    # power is explicit: a full-access request is a widening, and so is
    # dropping from studies:* to responses:*.
    assert (
        client.patch(
            f"/users/api-keys/{minted['id']}",
            headers=_headers(AUTH0_TOKEN),
            json={"scopes": ["*"]},
        ).status_code
        == 400
    )

    assert _row(minted["id"], "scopes") == ["studies:write"]
    assert client.post(CONFS, headers=_headers(minted["token"])).status_code == 200


@patch("adopt.server.auth.verify_token")
def test_patch_dropping_star_to_a_subset_is_allowed(verify_mock):
    minted = _mint(verify_mock, "full", scopes=["*"]).json()["data"]

    _as_dashboard(verify_mock)
    res = client.patch(
        f"/users/api-keys/{minted['id']}",
        headers=_headers(AUTH0_TOKEN),
        json={"scopes": ["studies:read"]},
    )
    assert res.status_code == 200
    assert client.post(CONFS, headers=_headers(minted["token"])).status_code == 403


@patch("adopt.server.auth.verify_token")
def test_patch_renames(verify_mock):
    minted = _mint(verify_mock, "old-name", scopes=["*"]).json()["data"]

    _as_dashboard(verify_mock)
    res = client.patch(
        f"/users/api-keys/{minted['id']}",
        headers=_headers(AUTH0_TOKEN),
        json={"name": "new-name"},
    )
    assert res.status_code == 200
    assert res.json()["name"] == "new-name"
    assert res.json()["id"] == minted["id"]


@patch("adopt.server.auth.verify_token")
def test_patch_rename_conflicts_with_a_live_key(verify_mock):
    _mint(verify_mock, "taken", scopes=["*"])
    other = _mint(verify_mock, "renamer", scopes=["*"]).json()["data"]

    _as_dashboard(verify_mock)
    res = client.patch(
        f"/users/api-keys/{other['id']}",
        headers=_headers(AUTH0_TOKEN),
        json={"name": "taken"},
    )
    assert res.status_code == 409


@patch("adopt.server.auth.verify_token")
def test_patch_with_nothing_to_do_is_a_400(verify_mock):
    minted = _mint(verify_mock, "empty", scopes=["*"]).json()["data"]

    _as_dashboard(verify_mock)
    res = client.patch(
        f"/users/api-keys/{minted['id']}", headers=_headers(AUTH0_TOKEN), json={}
    )
    assert res.status_code == 400


@patch("adopt.server.auth.verify_token")
def test_patch_on_a_revoked_or_unknown_key_is_a_404(verify_mock):
    minted = _mint(verify_mock, "gone", scopes=["*"]).json()["data"]

    _as_dashboard(verify_mock)
    client.delete(f"/users/api-keys/{minted['id']}", headers=_headers(AUTH0_TOKEN))

    res = client.patch(
        f"/users/api-keys/{minted['id']}",
        headers=_headers(AUTH0_TOKEN),
        json={"name": "zombie"},
    )
    assert res.status_code == 404

    unknown = client.patch(
        "/users/api-keys/zzzzzzzz",
        headers=_headers(AUTH0_TOKEN),
        json={"name": "ghost"},
    )
    assert unknown.status_code == 404


# --------------------------------------------------------------------------
# Positive validity and expiry
# --------------------------------------------------------------------------


def test_an_expired_key_is_rejected_by_the_row():
    """`expires_at` in the past: the row says the key is dead even though its
    shape and secret are perfectly live."""
    token, _ = ak.issue_api_key(user_id, "stale", ["*"], ttl_days=-1)

    res = client.get(CONFS, headers=_headers(token))
    assert res.status_code == 401


def test_expiry_is_enforced_by_the_row():
    token, public_id = ak.issue_api_key(user_id, "short", ["*"])
    assert client.get(CONFS, headers=_headers(token)).status_code == 200

    past = datetime.now(timezone.utc) - timedelta(minutes=1)
    execute(
        db_conf,
        "UPDATE api_keys SET expires_at = %s WHERE public_id = %s",
        (past, public_id),
    )
    ak.clear_api_key_cache()

    res = client.get(CONFS, headers=_headers(token))
    assert res.status_code == 401


def test_a_token_with_no_row_is_rejected():
    """Positive validity: a well-shaped token is not enough.

    This is the property that makes revocation real, asserted directly rather
    than through the revoke endpoint: erase the row by any means and the token
    stops working."""
    token, public_id = ak.issue_api_key(user_id, "orphan", ["*"])
    assert client.get(CONFS, headers=_headers(token)).status_code == 200

    execute(db_conf, "DELETE FROM api_keys WHERE public_id = %s", (public_id,))
    ak.clear_api_key_cache()

    res = client.get(CONFS, headers=_headers(token))
    assert res.status_code == 401


def test_a_wrong_secret_for_a_live_row_is_rejected():
    token, public_id = ak.issue_api_key(user_id, "right", ["*"])
    assert client.get(CONFS, headers=_headers(token)).status_code == 200

    forged = f"vlab_{public_id}_{'0' * ak.SECRET_LENGTH}"
    assert client.get(CONFS, headers=_headers(forged)).status_code == 401


def test_the_hash_compare_is_constant_time():
    """Pinned by spy rather than by timing: the verifier must go through
    `hmac.compare_digest`, never `==` on the digest."""
    token, _ = ak.issue_api_key(user_id, "timed", ["*"])
    with patch.object(
        ak.hmac, "compare_digest", wraps=hmac.compare_digest
    ) as spy:
        assert client.get(CONFS, headers=_headers(token)).status_code == 200
    assert spy.call_count >= 1


# --------------------------------------------------------------------------
# The clean break
# --------------------------------------------------------------------------


@patch("adopt.server.auth.verify_token")
def test_a_jwt_shaped_bearer_is_dead(verify_mock):
    """The HS256 acceptance path is gone: a token minted the old way, with the
    old secret, does not verify — nothing verifies it."""
    verify_mock.side_effect = DifferentAuthError("not an auth0 token")
    old_style = jwt.encode(
        {
            "iss": "test-domain",
            "aud": "test-audience",
            "jti": str(uuid.uuid4()),
            "sub": user_id,
            "type": "api_key",
        },
        "api-key-secret-at-least-32-bytes-long",
        algorithm="HS256",
    )

    res = client.get(CONFS, headers=_headers(old_style))
    assert res.status_code == 401

    # And a JWT signed with any other secret is equally dead.
    stranger = jwt.encode(
        {"sub": user_id}, "some-other-secret-at-least-32-bytes", algorithm="HS256"
    )
    assert client.get(CONFS, headers=_headers(stranger)).status_code == 401


@patch("adopt.server.auth.verify_token")
def test_the_v1_routes_are_gone(verify_mock):
    """Removed, not repurposed: the only key routes are the v2 five."""
    res = client.post(
        "/users/api-key", headers=_headers(AUTH0_TOKEN), json={"name": "x"}
    )
    assert res.status_code == 404

    res = client.post(
        "/users/api-keys/legacy-revocations",
        headers=_headers(AUTH0_TOKEN),
        json={"name": "leaked"},
    )
    # "legacy-revocations" parses as a {public_id}, but no POST exists on
    # that template, so the method is refused. Tombstoning had exactly one
    # purpose (killing leaked rows-less keys) and left with its keys.
    assert res.status_code == 405


# --------------------------------------------------------------------------
# Mint-time rules: scopes required, life fixed
# --------------------------------------------------------------------------


@patch("adopt.server.auth.verify_token")
def test_mint_requires_scopes(verify_mock):
    """Omitted scopes are a 422, not an unrestricted key."""
    _as_dashboard(verify_mock)
    res = client.post(
        "/users/api-keys", headers=_headers(AUTH0_TOKEN), json={"name": "whoops"}
    )
    assert res.status_code == 422


@patch("adopt.server.auth.verify_token")
def test_mint_ignores_expires_in_days(verify_mock):
    """The life is fixed at 365 days; the knob is gone even if a client sends
    the old field."""
    res = _mint(
        verify_mock, "seven", scopes=["*"], extra_body={"expires_in_days": 7}
    )
    assert res.status_code == 201, res.text
    public_id = res.json()["data"]["id"]

    expires_at = _row(public_id, "expires_at")
    created_at = _row(public_id, "created_at")
    assert expires_at is not None and created_at is not None
    assert expires_at - created_at >= timedelta(days=364)


@patch("adopt.server.auth.verify_token")
def test_unknown_scope_is_rejected_at_mint(verify_mock):
    _as_dashboard(verify_mock)
    res = client.post(
        "/users/api-keys",
        headers=_headers(AUTH0_TOKEN),
        json={"name": "typo", "scopes": ["studies:reed"]},
    )
    assert res.status_code == 400
    assert "unknown scope" in res.json()["detail"]


# --------------------------------------------------------------------------
# last_used_at
# --------------------------------------------------------------------------


@patch("adopt.server.auth.verify_token")
def test_last_used_at_is_written_at_most_hourly(verify_mock):
    minted = _mint(verify_mock, "busy", scopes=["studies:read"]).json()["data"]
    token, public_id = minted["token"], minted["id"]

    def _used_at():
        return _row(public_id, "last_used_at")

    # First use writes it.
    assert client.get(f"/{ORG}/studies", headers=_headers(token)).status_code == 200
    first = _used_at()
    assert first is not None

    # Uses within the hour do not: the value stays at the injected one, not
    # at "now". (No rewrite also means no drift back toward the present.)
    execute(
        db_conf,
        "UPDATE api_keys SET last_used_at = %s WHERE public_id = %s",
        (datetime.now(timezone.utc) - timedelta(minutes=10), public_id),
    )
    ak.clear_api_key_cache()
    assert client.get(f"/{ORG}/studies", headers=_headers(token)).status_code == 200
    assert _used_at() is not None and _used_at() < first

    # An hour since the last write does.
    execute(
        db_conf,
        "UPDATE api_keys SET last_used_at = %s WHERE public_id = %s",
        (datetime.now(timezone.utc) - timedelta(hours=2), public_id),
    )
    ak.clear_api_key_cache()
    assert client.get(f"/{ORG}/studies", headers=_headers(token)).status_code == 200
    assert _used_at() >= first


# --------------------------------------------------------------------------
# Audit events
# --------------------------------------------------------------------------


@patch("adopt.server.auth.verify_token")
def test_every_mutation_records_a_credential_event(verify_mock):
    minted = _mint(verify_mock, "audited", scopes=["*"]).json()["data"]
    public_id = minted["id"]

    _as_dashboard(verify_mock)
    client.patch(
        f"/users/api-keys/{public_id}",
        headers=_headers(AUTH0_TOKEN),
        json={"name": "audited-2"},
    )
    client.post(f"/users/api-keys/{public_id}/rotate", headers=_headers(AUTH0_TOKEN))
    client.delete(f"/users/api-keys/{public_id}", headers=_headers(AUTH0_TOKEN))

    assert [(e["action"], e["actor"]) for e in _events(public_id)] == [
        ("created", "dashboard"),
        ("updated", "dashboard"),
        ("rotated", "dashboard"),
        ("revoked", "dashboard"),
    ]
    assert all(e["object_key"] == public_id for e in _events(public_id))


@patch("adopt.server.auth.verify_token")
def test_a_key_minting_a_key_is_named_as_the_actor(verify_mock):
    parent_token, parent_id = ak.issue_api_key(user_id, "parent", ["*"])

    res = client.post(
        "/users/api-keys",
        headers=_headers(parent_token),
        json={"name": "child", "scopes": ["studies:read"]},
    )
    assert res.status_code == 201, res.text
    child_id = res.json()["data"]["id"]

    events = {e["action"]: e["actor"] for e in _events(child_id)}
    assert events["created"] == f"api:{parent_id}"


# --------------------------------------------------------------------------
# Scope enforcement, end to end
# --------------------------------------------------------------------------


@patch("adopt.server.auth.verify_token")
def test_read_scope_allows_reads_and_denies_writes(verify_mock):
    token = _mint(verify_mock, "reader", scopes=["studies:read"]).json()["data"][
        "token"
    ]

    assert client.get(CONFS, headers=_headers(token)).status_code == 200
    assert client.post(CONFS, headers=_headers(token)).status_code == 403


@patch("adopt.server.auth.verify_token")
def test_write_scope_implies_read(verify_mock):
    token = _mint(verify_mock, "writer", scopes=["studies:write"]).json()["data"][
        "token"
    ]

    assert client.get(CONFS, headers=_headers(token)).status_code == 200
    assert client.post(CONFS, headers=_headers(token)).status_code == 200


@patch("adopt.server.auth.verify_token")
def test_a_read_only_key_can_discover_its_orgs_and_studies(verify_mock):
    """The point of the discovery pair: a key minted `studies:read` is enough
    to find out what to read. If these needed a wider scope, an agent would
    have to be handed a more powerful key just to learn an org id."""
    token = _mint(verify_mock, "reader", scopes=["studies:read"]).json()["data"][
        "token"
    ]

    assert client.get("/orgs", headers=_headers(token)).status_code == 200
    assert client.get(f"/{ORG}/studies", headers=_headers(token)).status_code == 200


@patch("adopt.server.auth.verify_token")
def test_a_key_scoped_elsewhere_is_denied_discovery_and_told_which_scope(verify_mock):
    """`meta:read` reads the researcher's Meta estate and nothing of vlab's
    own study structure, so it must not list orgs or studies -- and the 403
    has to name `studies:read`, because a caller who gets one needs to be able
    to say what to ask a human for."""
    token = _mint(verify_mock, "meta-only", scopes=["meta:read"]).json()["data"][
        "token"
    ]

    for path in ("/orgs", f"/{ORG}/studies"):
        res = client.get(path, headers=_headers(token))
        assert res.status_code == 403, (path, res.text)
        assert "studies:read" in res.json()["detail"], (path, res.text)


@patch("adopt.server.auth.verify_token")
def test_studies_scope_does_not_grant_responses(verify_mock):
    """The distinction the plan asks for: study structure without respondents."""
    token = _mint(verify_mock, "author", scopes=["studies:write"]).json()["data"][
        "token"
    ]

    assert client.get(CONFS, headers=_headers(token)).status_code == 200
    assert (
        client.get(
            f"/{ORG}/studies/s/ad-attributions", headers=_headers(token)
        ).status_code
        == 403
    )
    assert (
        client.get(
            f"/{ORG}/studies/s/recruitment-stats", headers=_headers(token)
        ).status_code
        == 403
    )
    # Nor does it let the key spend money.
    assert client.post(OPTIMIZE, headers=_headers(token)).status_code == 403


@patch("adopt.server.auth.verify_token")
def test_stats_scope_reaches_strata_progress_and_studies_scope_does_not(verify_mock):
    """The pair for the route added in Phase B, matching `recruitment-stats`.

    `strata-progress` carries per-stratum SPEND and price per participant, so
    it belongs with the other three `stats` reads and not with the
    configuration a `studies` key edits. The 403 names the scope, which is what
    lets an agent say what to ask a human for."""
    stats = _mint(verify_mock, "stats", scopes=["stats:read"]).json()["data"]["token"]
    author = _mint(verify_mock, "author2", scopes=["studies:read"]).json()["data"][
        "token"
    ]

    path = f"/{ORG}/studies/s/strata-progress"

    assert client.get(path, headers=_headers(stats)).status_code == 200

    denied = client.get(path, headers=_headers(author))
    assert denied.status_code == 403
    assert "stats:read" in denied.json()["detail"]


@patch("adopt.server.auth.verify_token")
def test_a_full_access_key_is_authorized_everywhere_because_it_asked(verify_mock):
    """`*` means what an absent claim used to mean — but now only because it
    was explicitly requested, badged in the UI, and visible in the list."""
    token = _mint(verify_mock, "full", scopes=["*"]).json()["data"]["token"]

    for method, path in (
        ("get", CONFS),
        ("post", CONFS),
        ("get", f"/{ORG}/studies/s/ad-attributions"),
        ("post", OPTIMIZE),
        ("get", f"/{ORG}/studies/s/unclassified"),
    ):
        res = getattr(client, method)(path, headers=_headers(token))
        assert res.status_code == 200, (method, path, res.status_code)


@patch("adopt.server.auth.verify_token")
def test_scoped_key_is_denied_on_an_unclassified_route(verify_mock):
    """Fail closed: a route nobody classified is unreachable for scoped keys."""
    token = _mint(verify_mock, "reader", scopes=["studies:read"]).json()["data"][
        "token"
    ]
    assert (
        client.get(
            f"/{ORG}/studies/s/unclassified", headers=_headers(token)
        ).status_code
        == 403
    )


@patch("adopt.server.auth.verify_token")
def test_scoped_key_cannot_mint_or_list_keys(verify_mock):
    """`auth` is never implicitly granted."""
    token = _mint(verify_mock, "agent", scopes=["studies:write"]).json()["data"][
        "token"
    ]

    assert (
        client.post(
            "/users/api-keys",
            headers=_headers(token),
            json={"name": "escalation", "scopes": ["studies:read"]},
        ).status_code
        == 403
    )
    assert client.get("/users/api-keys", headers=_headers(token)).status_code == 403


@patch("adopt.server.auth.verify_token")
def test_minting_is_attenuating(verify_mock):
    """A key may only mint a key no more powerful than itself."""
    parent = _mint(
        verify_mock, "parent", scopes=["studies:write", "auth:write"]
    ).json()["data"]["token"]

    # Narrower: fine.
    ok = client.post(
        "/users/api-keys",
        headers=_headers(parent),
        json={"name": "child", "scopes": ["studies:read"]},
    )
    assert ok.status_code == 201

    # Wider: refused.
    wider = client.post(
        "/users/api-keys",
        headers=_headers(parent),
        json={"name": "greedy", "scopes": ["responses:read"]},
    )
    assert wider.status_code == 403

    # Full access must be explicitly grantable by the minter; a scoped key
    # cannot get there by asking for `*`.
    star = client.post(
        "/users/api-keys",
        headers=_headers(parent),
        json={"name": "star", "scopes": ["*"]},
    )
    assert star.status_code == 403


@patch("adopt.server.auth.verify_token")
def test_auth0_sessions_are_never_scope_restricted(verify_mock):
    """An RS256 dashboard session has no scopes claim, so nothing changes for it."""
    _as_dashboard(verify_mock)
    assert client.post(CONFS, headers=_headers(AUTH0_TOKEN)).status_code == 200
    assert (
        client.get(f"/{ORG}/studies/s/unclassified", headers=_headers(AUTH0_TOKEN))
        .status_code
        == 200
    )


def test_health_is_reachable_without_a_token():
    assert client.get("/health").status_code == 200


@patch("adopt.server.auth.verify_token")
def test_an_unverified_dashboard_session_cannot_mint_a_key(verify_mock, monkeypatch):
    monkeypatch.setattr(auth, "REQUIRE_EMAIL_VERIFIED", True)
    verify_mock.return_value = {"sub": user_id, auth.EMAIL_VERIFIED_CLAIM: False}
    response = client.post(
        "/users/api-keys",
        headers=_headers(AUTH0_TOKEN),
        json={"name": "unverified", "scopes": ["*"]},
    )
    assert response.status_code == 403
    assert response.json()["code"] == "email_unverified"


@patch("adopt.server.auth.verify_token")
def test_api_keys_need_no_email_claim(verify_mock, monkeypatch):
    """A key carries no Auth0 claims; the session that minted it was checked."""
    monkeypatch.setattr(auth, "REQUIRE_EMAIL_VERIFIED", True)
    verify_mock.return_value = {"sub": user_id, auth.EMAIL_VERIFIED_CLAIM: True}
    verify_mock.side_effect = None
    body = {"name": "verified", "scopes": ["*"]}
    minted = client.post("/users/api-keys", headers=_headers(AUTH0_TOKEN), json=body)
    assert minted.status_code == 201, minted.text
    token = minted.json()["data"]["token"]

    assert client.get("/orgs", headers=_headers(token)).status_code == 200
