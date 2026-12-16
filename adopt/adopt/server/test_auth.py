"""Tests for Auth0 token verification (`auth.verify_token`), unmocked.

A two-key RSA JWKS is generated locally and served over HTTP on localhost, so
these run the real key lookup, signature check and claim validation.
"""

import asyncio
import json
import os
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Annotated, Any, Dict
from unittest.mock import patch

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import Depends, FastAPI
from fastapi.security import HTTPAuthorizationCredentials
from fastapi.testclient import TestClient

os.environ.setdefault("AUTH0_DOMAIN", "https://tenant.example/")
os.environ.setdefault("AUTH0_AUDIENCE", "https://api.example/")

from . import auth  # noqa: E402
from .auth import AuthError, DifferentAuthError, verify_token  # noqa: E402
from .deps import (  # noqa: E402
    CodedHTTPException,
    User,
    coded_http_exception_handler,
    get_current_user,
)

KEYS = {
    kid: rsa.generate_private_key(public_exponent=65537, key_size=2048)
    for kid in ["kid-1", "kid-2", "kid-unpublished"]
}
HMAC_SECRET = "a-shared-secret-long-enough-for-hs256-checks"


def _jwk(kid: str) -> Dict[str, Any]:
    jwk = jwt.algorithms.RSAAlgorithm.to_jwk(KEYS[kid].public_key(), as_dict=True)
    return {**jwk, "kid": kid, "use": "sig", "alg": "RS256"}


JWKS = json.dumps({"keys": [_jwk("kid-1"), _jwk("kid-2")]}).encode()


class _JwksHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(JWKS)

    def log_message(self, *args):
        pass


@pytest.fixture(scope="module")
def jwks_url():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _JwksHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}/.well-known/jwks.json"
    server.shutdown()
    server.server_close()


@pytest.fixture
def client(jwks_url):
    return jwt.PyJWKClient(jwks_url, timeout=5)


def _token(kid: str = "kid-2", signer: str = "", **overrides: Any) -> str:
    now = int(time.time())
    claims = {
        "sub": "auth0|someone",
        "iss": auth.AUTH0_DOMAIN,
        "aud": auth.AUTH0_AUDIENCE,
        "iat": now,
        "exp": now + 3600,
        **overrides,
    }
    claims = {k: v for k, v in claims.items() if v is not None}
    return jwt.encode(
        claims, KEYS[signer or kid], algorithm="RS256", headers={"kid": kid}
    )


def _rejected(token: str, client: jwt.PyJWKClient) -> Dict[str, str]:
    with pytest.raises(AuthError) as e:
        verify_token(token, client)
    assert e.value.status_code == 401
    return e.value.error


def test_a_token_signed_by_the_second_key_passes(client):
    assert verify_token(_token("kid-2"), client)["sub"] == "auth0|someone"


def test_a_token_signed_by_the_first_key_passes(client):
    assert verify_token(_token("kid-1"), client)["sub"] == "auth0|someone"


def test_an_unknown_kid_is_rejected(client):
    error = _rejected(_token("kid-unpublished"), client)
    assert error == {
        "code": "invalid_header",
        "description": "Unable to find appropriate key",
    }


def test_an_expired_token_is_rejected(client):
    past = int(time.time()) - 60
    error = _rejected(_token(iat=past - 3600, exp=past), client)
    assert error["code"] == "token_expired"


def test_a_wrong_audience_is_rejected(client):
    error = _rejected(_token(aud="https://someone-else.example/"), client)
    assert error == {"code": "invalid_claims", "description": "incorrect audience"}


def test_a_wrong_issuer_is_rejected(client):
    error = _rejected(_token(iss="https://other.example/"), client)
    assert error == {"code": "invalid_claims", "description": "incorrect issuer"}


def test_a_token_without_exp_is_rejected(client):
    error = _rejected(_token(exp=None), client)
    assert error["code"] == "invalid_claims"


def test_a_signature_from_another_key_is_rejected(client):
    """The header names kid-2, the signature is kid-1's."""
    error = _rejected(_token("kid-2", signer="kid-1"), client)
    assert error["code"] == "invalid_header"


def test_an_hs256_token_naming_a_published_kid_is_rejected(client):
    token = jwt.encode(
        {"sub": "x", "iss": auth.AUTH0_DOMAIN, "aud": auth.AUTH0_AUDIENCE},
        HMAC_SECRET,
        algorithm="HS256",
        headers={"kid": "kid-1"},
    )
    assert _rejected(token, client)["code"] == "invalid_header"


def test_a_jwt_without_kid_is_a_different_auth(client):
    with pytest.raises(DifferentAuthError):
        verify_token(jwt.encode({"sub": "x"}, HMAC_SECRET, "HS256"), client)


def test_a_non_jwt_is_rejected(client):
    assert _rejected("verysecret", client)["code"] == "invalid_header"


def test_an_unreachable_jwks_is_a_401_not_a_500():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    unreachable = jwt.PyJWKClient(f"http://127.0.0.1:{port}/jwks.json", timeout=5)
    error = _rejected(_token(), unreachable)
    assert error == {
        "code": "invalid_header",
        "description": "Unable to fetch the signing keys.",
    }


def test_get_current_user_verifies_off_the_event_loop_thread():
    seen = {}

    def fake_verify(token):
        seen["thread"] = threading.get_ident()
        return {"sub": "auth0|someone"}

    async def call():
        seen["loop_thread"] = threading.get_ident()
        creds = HTTPAuthorizationCredentials(scheme="Bearer", credentials="t")
        return await get_current_user(creds)

    with patch("adopt.server.deps.verify_tokens", fake_verify):
        user = asyncio.run(call())
    assert user.user_id == "auth0|someone"
    assert seen["thread"] != seen["loop_thread"]


# --------------------------------------------------------------------------
# Dashboard sessions require a verified email
# --------------------------------------------------------------------------

VERIFIED = auth.EMAIL_VERIFIED_CLAIM


@pytest.mark.parametrize(
    "claims, required, decision",
    [
        ({VERIFIED: True}, True, "ok"),
        ({VERIFIED: True}, False, "ok"),
        ({VERIFIED: False}, True, "refuse"),
        ({}, True, "refuse"),
        ({VERIFIED: "true"}, True, "refuse"),
        ({VERIFIED: False}, False, "observe"),
        ({}, False, "ok"),
    ],
)
def test_email_verification_decision(claims, required, decision):
    assert (
        auth.email_verification({"sub": "auth0|someone", **claims}, required)
        == decision
    )


def test_an_unverified_email_is_a_403_with_its_code():
    for claims in ({VERIFIED: False}, {}):
        with pytest.raises(AuthError) as e:
            auth.check_email_verified({"sub": "auth0|someone", **claims}, required=True)
        assert e.value.status_code == 403
        assert e.value.error["code"] == "email_unverified"


def test_observe_mode_lets_the_request_through_and_logs(caplog):
    claims = {"sub": "auth0|someone", VERIFIED: False}
    assert auth.check_email_verified(claims, required=False) == claims
    assert "auth0|someone" in caplog.text


@pytest.fixture
def enforcing(client, monkeypatch):
    monkeypatch.setattr(auth, "REQUIRE_EMAIL_VERIFIED", True)
    monkeypatch.setattr(auth, "_jwks_client", lambda: client)


def test_verify_tokens_passes_a_verified_auth0_token(enforcing):
    assert auth.verify_tokens(_token(**{VERIFIED: True}))["sub"] == "auth0|someone"


def test_verify_tokens_refuses_an_unverified_auth0_token(enforcing):
    for overrides in ({VERIFIED: False}, {}):
        with pytest.raises(AuthError) as e:
            auth.verify_tokens(_token(**overrides))
        assert e.value.status_code == 403


def _app() -> FastAPI:
    app = FastAPI()
    app.add_exception_handler(CodedHTTPException, coded_http_exception_handler)

    @app.get("/me")
    def me(user: Annotated[User, Depends(get_current_user)]):
        return {"user_id": user.user_id}

    return app


def test_the_api_answers_an_unverified_email_with_403_and_a_code(enforcing):
    response = TestClient(_app()).get(
        "/me", headers={"Authorization": f"Bearer {_token(**{VERIFIED: False})}"}
    )
    assert response.status_code == 403
    assert response.json() == {
        "detail": auth.EMAIL_UNVERIFIED_MESSAGE,
        "code": "email_unverified",
    }


def test_the_api_lets_a_verified_email_through(enforcing):
    response = TestClient(_app()).get(
        "/me", headers={"Authorization": f"Bearer {_token(**{VERIFIED: True})}"}
    )
    assert response.status_code == 200
    assert response.json() == {"user_id": "auth0|someone"}


def test_the_api_still_answers_a_bad_token_with_401(enforcing):
    response = TestClient(_app()).get(
        "/me", headers={"Authorization": f"Bearer {_token(aud='https://x.example/')}"}
    )
    assert response.status_code == 401
