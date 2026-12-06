import logging
from typing import Any, Dict

import requests
from environs import Env
from jose import jwt
from jose.exceptions import ExpiredSignatureError, JWTClaimsError, JWTError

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


class AuthError(Exception):
    def __init__(self, error, status_code):
        self.error = error
        self.status_code = status_code


class DifferentAuthError(BaseException):
    """Raised by `verify_token` for a JWT-shaped bearer that is not an Auth0
    token (no `kid`). The HS256 fallback these used to reach is gone; it is
    caught only to be turned into a 401."""


def verify_token(token: str) -> Dict[str, Any]:
    res = requests.get(AUTH0_DOMAIN + ".well-known/jwks.json")
    jwks = res.json()
    try:
        unverified_header = jwt.get_unverified_header(token)
    except JWTError:
        raise AuthError(
            {
                "code": "invalid_header",
                "description": "Unable to parse authentication" " token.",
            },
            401,
        )

    rsa_key = {}
    for key in jwks["keys"]:
        if "kid" not in unverified_header:
            raise DifferentAuthError("Not client token")

        if key["kid"] == unverified_header["kid"]:
            rsa_key = {
                "kty": key["kty"],
                "kid": key["kid"],
                "use": key["use"],
                "n": key["n"],
                "e": key["e"],
            }
        if rsa_key:
            try:
                payload = jwt.decode(
                    token,
                    rsa_key,
                    algorithms=ALGORITHMS,
                    audience=AUTH0_AUDIENCE,
                    issuer=AUTH0_DOMAIN,
                )
            except ExpiredSignatureError:
                raise AuthError(
                    {"code": "token_expired", "description": "token is expired"}, 401
                )
            except JWTClaimsError:
                raise AuthError(
                    {
                        "code": "invalid_claims",
                        "description": "incorrect claims,"
                        "please check the audience and issuer",
                    },
                    401,
                )
            except Exception:
                raise AuthError(
                    {
                        "code": "invalid_header",
                        "description": "Unable to parse authentication" " token.",
                    },
                    401,
                )

            return payload
        raise AuthError(
            {"code": "invalid_header", "description": "Unable to find appropriate key"},
            401,
        )


def verify_tokens(token: str) -> Dict[str, Any]:
    if token.startswith(VLAB_TOKEN_PREFIX):
        # Lazy import: api_keys imports this module for AuthError, so a
        # module-level import here is a cycle. A real import rather than a
        # registration hook on purpose: if api_keys fails to import, this
        # raises loudly instead of silently disabling key verification.
        from .api_keys import verify_api_key

        return verify_api_key(token)

    try:
        return verify_token(token)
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
