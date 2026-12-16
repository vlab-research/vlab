import logging
from functools import cache
from typing import Any, Dict, Optional

import jwt
from environs import Env

env = Env()

AUTH0_DOMAIN = env("AUTH0_DOMAIN")
AUTH0_AUDIENCE = env("AUTH0_AUDIENCE")
ALGORITHMS = ["RS256"]

# A vlab researcher key is an opaque `vlab_<public id>_<secret>` token verified
# against the `api_keys` table (see api_keys.py). The prefix is the dispatch
# key: only a token carrying it is treated as a researcher key, and it is never
# parsed as a JWT. There is deliberately no acceptance path left for an
# HS256-signed token -- the shared-secret scheme this module used to implement
# was removed wholesale with the api_keys v2 cutover, so every bearer that is
# neither a `vlab_` key nor an Auth0 RS256 token is a 401.
VLAB_TOKEN_PREFIX = "vlab_"

# Dashboard sessions require a verified email. Auth0 access tokens carry no
# email claims of their own; a post-login Action adds this one.
EMAIL_VERIFIED_CLAIM = "https://vlab.digital/email_verified"
REQUIRE_EMAIL_VERIFIED = env.bool("AUTH0_REQUIRE_EMAIL_VERIFIED", False)
EMAIL_UNVERIFIED = "email_unverified"
EMAIL_UNVERIFIED_MESSAGE = (
    "Verify your email address to use Virtual Lab: open the link in the "
    "verification email we sent you, then sign in again."
)


class AuthError(Exception):
    def __init__(self, error, status_code):
        self.error = error
        self.status_code = status_code


class DifferentAuthError(BaseException):
    """Raised by `verify_token` for a JWT-shaped bearer that is not an Auth0
    token (no `kid`). The HS256 fallback these used to reach is gone; it is
    caught only to be turned into a 401."""


def _auth_error(code: str, description: str) -> AuthError:
    return AuthError({"code": code, "description": description}, 401)


@cache
def _jwks_client() -> jwt.PyJWKClient:
    # Built on first use rather than at import: PyJWKClient rejects a non-http(s)
    # URL in its constructor, and tests import this module with placeholder
    # AUTH0_DOMAIN values. `lifespan` is how long the key set is cached; an
    # unknown `kid` forces an early refetch, rate-limited by the default cooldown.
    return jwt.PyJWKClient(
        AUTH0_DOMAIN + ".well-known/jwks.json", lifespan=600, timeout=5
    )


def verify_token(
    token: str, jwks_client: Optional[jwt.PyJWKClient] = None
) -> Dict[str, Any]:
    """Verify an Auth0 RS256 access token and return its claims.

    Blocking: it may fetch the JWKS. Call it from a thread in async code.
    """
    try:
        kid = jwt.get_unverified_header(token).get("kid")
    except jwt.InvalidTokenError:
        raise _auth_error("invalid_header", "Unable to parse authentication token.")
    if kid is None:
        raise DifferentAuthError("Not client token")

    try:
        key = (jwks_client or _jwks_client()).get_signing_key(kid)
    except jwt.PyJWKClientConnectionError as e:
        logging.error("Fetching the Auth0 JWKS failed: %s", e)
        raise _auth_error("invalid_header", "Unable to fetch the signing keys.")
    except (jwt.PyJWKClientError, jwt.PyJWKSetError):
        raise _auth_error("invalid_header", "Unable to find appropriate key")

    try:
        return jwt.decode(
            token,
            key,
            algorithms=ALGORITHMS,
            audience=AUTH0_AUDIENCE,
            issuer=AUTH0_DOMAIN,
            options={"require": ["exp", "iss", "aud"]},
        )
    except jwt.ExpiredSignatureError:
        raise _auth_error("token_expired", "token is expired")
    except jwt.InvalidAudienceError:
        raise _auth_error("invalid_claims", "incorrect audience")
    except jwt.InvalidIssuerError:
        raise _auth_error("invalid_claims", "incorrect issuer")
    except jwt.MissingRequiredClaimError as e:
        raise _auth_error("invalid_claims", f"missing required claim: {e.claim}")
    except jwt.PyJWTError:
        raise _auth_error("invalid_header", "Unable to parse authentication token.")


def email_verification(claims: Dict[str, Any], required: bool) -> str:
    """Return "ok", "refuse", or "observe" (would refuse; enforcement is off)."""
    if claims.get(EMAIL_VERIFIED_CLAIM) is True:
        return "ok"
    if required:
        return "refuse"
    return "observe" if EMAIL_VERIFIED_CLAIM in claims else "ok"


def check_email_verified(
    claims: Dict[str, Any], required: Optional[bool] = None
) -> Dict[str, Any]:
    """Return the claims of an Auth0 token, or raise a 403 `AuthError`.

    A 403 rather than a 401: clients answer 401 by signing in again, and a new
    token carries the same claim until the email is verified.
    """
    decision = email_verification(
        claims, REQUIRE_EMAIL_VERIFIED if required is None else required
    )
    if decision == "refuse":
        raise AuthError(
            {"code": EMAIL_UNVERIFIED, "description": EMAIL_UNVERIFIED_MESSAGE}, 403
        )
    if decision == "observe":
        logging.warning("Auth0 token for %s has an unverified email", claims.get("sub"))
    return claims


def verify_tokens(token: str) -> Dict[str, Any]:
    if token.startswith(VLAB_TOKEN_PREFIX):
        # Lazy import: api_keys imports this module for AuthError, so a
        # module-level import here is a cycle. A real import rather than a
        # registration hook on purpose: if api_keys fails to import, this
        # raises loudly instead of silently disabling key verification.
        from .api_keys import verify_api_key

        return verify_api_key(token)

    try:
        return check_email_verified(verify_token(token))
    except DifferentAuthError as error:
        # A JWT that is not an Auth0 token. Nothing verifies it: a researcher
        # key is `vlab_`-prefixed and opaque, and JWTs signed with the old
        # shared secret stopped verifying when that secret was deleted.
        logging.error(error)
        raise AuthError(
            {
                "code": "invalid_token",
                "description": "There is an issue with the token you provided "
                "for authentication",
            },
            401,
        )
    except AuthError as error:
        raise error
