"""Shared FastAPI dependencies and route decorators.

`User`, `security` and `get_current_user` live here rather than in `server.py`
so that route modules (studies, api keys, schemas) can depend on authentication
without importing `server`, which imports them — a cycle. `server.py` re-exports
these names, so existing `from .server import User` imports keep working.

`async_timeout` is here for exactly the same reason: it was defined in
`server.py` and used only by the two optimize routes, and `meta.py` needs it
too. Moving it rather than copying it keeps one definition of what a timed-out
handler returns.
"""

import asyncio
import uuid
from functools import wraps
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel

from .auth import AuthError, verify_tokens


class User(BaseModel):
    user_id: str


security = HTTPBearer()


class CodedHTTPException(HTTPException):
    """An HTTP error whose body carries a machine-readable `code` next to
    `detail`, the shape the MCP endpoint uses for its refusals."""

    def __init__(self, status_code: int, detail: str, code: str):
        super().__init__(status_code=status_code, detail=detail)
        self.code = code


async def coded_http_exception_handler(
    request: Request, exc: CodedHTTPException
) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail, "code": exc.code},
        headers=exc.headers,
    )


async def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials, Depends(security)],
) -> User:
    token = credentials.credentials

    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        # In a thread: verification can fetch the JWKS or query the database.
        payload = await asyncio.to_thread(verify_tokens, token)
        user: str = payload.get("sub")

        if user is None:
            raise credentials_exception

        return User(user_id=user)

    except AuthError as e:
        if e.status_code == status.HTTP_403_FORBIDDEN:
            raise CodedHTTPException(
                e.status_code, e.error["description"], e.error["code"]
            )
        raise credentials_exception


# The path parameter names that identify an organisation. A route whose path
# has one of these is org-scoped, and `require_org_membership` guards it.
ORG_PATH_PARAMS = ("org_id", "org")


def check_org_member(user_id: str, org_id: str) -> None:
    """Raise 404 unless `user_id` is a member of `org_id`.

    A malformed id, an org that does not exist and an org the caller is not in
    all get the same answer, so the org segment cannot be used to probe which
    orgs exist. Blocking (psycopg): call it from a thread in async code.
    """
    not_found = HTTPException(
        status_code=404, detail=f"Organization not found: {org_id}"
    )
    try:
        # `orgs_lookup.org_id` is a UUID column; a malformed id would be a 500
        # from the driver rather than a non-member.
        uuid.UUID(str(org_id))
    except ValueError:
        raise not_found

    # Imported here because `db` reads PG_URL at import time, and this module
    # is imported by code that never touches the database.
    from .db import user_in_org

    if not user_in_org(user_id, str(org_id)):
        raise not_found


async def require_org_membership(request: Request) -> None:
    """App-wide dependency: on any route with an org path parameter, 401
    without valid credentials and 404 unless the caller is a member of that org.

    Installed on the app rather than on each route so that a new org-scoped
    route cannot be added without it. Routes without an org parameter pass
    straight through, so it reads the bearer token itself instead of declaring
    one, which would mark every route as authenticated.
    """
    org_id = next(
        (request.path_params[p] for p in ORG_PATH_PARAMS if p in request.path_params),
        None,
    )
    if org_id is None:
        return

    credentials = await security(request)
    user = await get_current_user(credentials)
    await asyncio.to_thread(check_org_member, user.user_id, org_id)


def async_timeout(seconds: int = 300):
    """Fail a handler with 504 if it has not finished within `seconds`.

    Moved here from `server.py`, unchanged, so that `meta.py` can use it
    without importing `server` (which imports `meta`).

    Worth knowing what this does and does not do. `asyncio.wait_for` cancels
    the *awaiting coroutine*, which frees the event loop and answers the
    client. It does not kill work already running in a worker thread — that
    thread runs to completion on its own schedule. So this is a bound on how
    long a client waits and on how long a request occupies the event loop, not
    a bound on the work itself. Whatever runs in the thread needs its own
    timeout; for the Meta proxy that is the per-call socket timeout plus the
    page cap (see `meta.GRAPH_TIMEOUT_SECONDS` and `meta.MAX_PAGES`).
    """

    def decorator(func):
        @wraps(func)
        async def wrapper(*args, **kwargs):
            try:
                return await asyncio.wait_for(func(*args, **kwargs), timeout=seconds)
            except asyncio.TimeoutError:
                raise HTTPException(
                    status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                    detail=f"Operation timed out after {seconds} seconds",
                )

        return wrapper

    return decorator
