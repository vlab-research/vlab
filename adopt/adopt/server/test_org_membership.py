"""Every org-scoped route and MCP tool answers 404 to a caller who is not a
member of the org, whatever the method, and lets a member through."""

import asyncio
import inspect
import os
import re
import uuid
from test.dbfix import _reset_db
from test.dbfix import cnf as db_conf
from unittest.mock import patch

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from ..db import execute

os.environ["PG_URL"] = db_conf
os.environ["AUTH0_DOMAIN"] = "_"
os.environ["AUTH0_AUDIENCE"] = "_"
os.environ["API_KEY_DOMAIN"] = "test-domain"
os.environ["API_KEY_AUDIENCE"] = "test-audience"
os.environ["API_KEY_SECRET"] = "api-key-secret"

from ..sdk.client import NotFoundError  # noqa: E402
from .deps import ORG_PATH_PARAMS, User  # noqa: E402
from .mcp_server import InProcessBackend  # noqa: E402
from .server import app  # noqa: E402

client = TestClient(app)

MEMBER = "test|org-member"
OUTSIDER = "test|org-outsider"
HEADERS = {"Authorization": "Bearer t"}


def _setup():
    """A member with an org and a study, and an outsider with an org of their
    own, as anyone who signs up has."""
    _reset_db()
    orgs = {}
    for user in (MEMBER, OUTSIDER):
        org_id = uuid.uuid4()
        execute(db_conf, "insert into users (id) values (%s)", (user,))
        execute(db_conf, "insert into orgs (id, name) values (%s, %s)", (org_id, user))
        execute(
            db_conf,
            "insert into orgs_lookup (org_id, user_id) values (%s, %s)",
            (org_id, user),
        )
        orgs[user] = org_id
    execute(
        db_conf,
        "insert into studies (user_id, org_id, name, slug) values (%s, %s, %s, %s)",
        (MEMBER, orgs[MEMBER], "foo-study", "foo-study"),
    )
    return orgs


def _org_routes():
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        params = re.findall(r"{(\w+)}", route.path)
        if not any(p in ORG_PATH_PARAMS for p in params):
            continue
        for method in route.methods:
            yield method, route.path


ORG_ROUTES = sorted(set(_org_routes()))


def _fill(path, org_id):
    def sub(m):
        name = m.group(1)
        if name in ORG_PATH_PARAMS:
            return str(org_id)
        return {"slug": "foo-study", "conf_type": "general"}.get(name, "1")

    return re.sub(r"{(\w+)}", sub, path)


def test_org_routes_are_discovered():
    # Guards the test itself: an empty list would pass every case below.
    assert len(ORG_ROUTES) > 20
    assert ("GET", "/{org_id}/studies/{slug}/confs") in ORG_ROUTES


@pytest.mark.parametrize("method,path", ORG_ROUTES)
@patch("adopt.server.auth.verify_token")
def test_outsider_gets_404_on_every_org_route(verify_mock, method, path):
    orgs = _setup()
    verify_mock.return_value = {"sub": OUTSIDER}

    res = client.request(method, _fill(path, orgs[MEMBER]), headers=HEADERS, json={})

    assert res.status_code == 404, res.text
    assert res.json() == {"detail": f"Organization not found: {orgs[MEMBER]}"}


@pytest.mark.parametrize("org", ["11111111-1111-1111-1111-111111111111", "not-a-uuid"])
@pytest.mark.parametrize("method,path", ORG_ROUTES)
@patch("adopt.server.auth.verify_token")
def test_unknown_or_malformed_org_gets_404(verify_mock, method, path, org):
    _setup()
    verify_mock.return_value = {"sub": MEMBER}

    res = client.request(method, _fill(path, org), headers=HEADERS, json={})

    assert res.status_code == 404, res.text


def test_org_route_without_credentials_is_401():
    orgs = _setup()
    res = client.get(f"/{orgs[MEMBER]}/studies/foo-study/confs")
    assert res.status_code in (401, 403)


@patch("adopt.server.auth.verify_token")
def test_member_is_let_through(verify_mock):
    orgs = _setup()
    verify_mock.return_value = {"sub": MEMBER}

    res = client.get(f"/{orgs[MEMBER]}/studies", headers=HEADERS)
    assert res.status_code == 200, res.text
    assert [s["slug"] for s in res.json()["data"]] == ["foo-study"]

    res = client.get(f"/{orgs[MEMBER]}/studies/foo-study/confs", headers=HEADERS)
    assert res.status_code == 200, res.text


@patch("adopt.server.auth.verify_token")
def test_routes_without_an_org_are_unaffected(verify_mock):
    _setup()
    verify_mock.return_value = {"sub": OUTSIDER}
    assert client.get("/health").status_code == 200
    assert client.get("/orgs", headers=HEADERS).status_code == 200


def _backend_methods_with_org():
    # `_wire_errors` hides the original signature, so read the source module's
    # definitions through the closure.
    out = []
    for name, fn in inspect.getmembers(InProcessBackend, inspect.isfunction):
        inner = next(
            (
                c.cell_contents
                for c in (fn.__closure__ or ())
                if inspect.isfunction(c.cell_contents)
            ),
            fn,
        )
        if "org_id" in inspect.signature(inner).parameters:
            out.append((name, inner))
    return out


MCP_ORG_METHODS = _backend_methods_with_org()


def test_mcp_org_methods_are_discovered():
    names = {n for n, _ in MCP_ORG_METHODS}
    assert {"get_confs", "list_studies", "post_conf", "meta_credentials"} <= names


@pytest.mark.parametrize(
    "name,inner", MCP_ORG_METHODS, ids=lambda x: x if isinstance(x, str) else ""
)
def test_outsider_gets_404_on_every_mcp_tool(name, inner):
    orgs = _setup()
    backend = InProcessBackend(User(user_id=OUTSIDER))

    params = list(inspect.signature(inner).parameters)[1:]
    args = {p: ("x" if p != "org_id" else str(orgs[MEMBER])) for p in params}
    args = {
        p: v
        for p, v in args.items()
        if inspect.signature(inner).parameters[p].default is inspect.Parameter.empty
    }

    with pytest.raises(NotFoundError) as e:
        asyncio.run(getattr(backend, name)(**args))
    assert "Organization not found" in str(e.value.detail)
