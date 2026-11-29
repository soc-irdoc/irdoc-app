"""ID token verification for Entra SSO (app.api.v1.oidc._verify_id_token).

Signs real RS256 tokens against a generated key and a JWKS dict shaped like
Azure's discovery/v2.0/keys response, so the signature path is exercised for real.
"""
import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

from app.api.v1.oidc import _verify_id_token

CLIENT_ID = "11111111-2222-3333-4444-555555555555"
ISSUER = "https://login.microsoftonline.com/tenant-id/v2.0"


def _key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _jwk(private_key, kid: str) -> dict:
    jwk = RSAAlgorithm.to_jwk(private_key.public_key(), as_dict=True)
    return {**jwk, "kid": kid, "use": "sig"}


SIGNING_KEY = _key()
OTHER_KEY = _key()
JWKS = {"keys": [_jwk(OTHER_KEY, "other"), _jwk(SIGNING_KEY, "current")]}


def _token(private_key=SIGNING_KEY, kid="current", **overrides) -> str:
    now = int(time.time())
    claims = {
        "aud": CLIENT_ID,
        "iss": ISSUER,
        "iat": now,
        "nbf": now,
        "exp": now + 3600,
        "email": "analyst@example.com",
        "nonce": "n0nce",
        **overrides,
    }
    headers = {"kid": kid} if kid is not None else {}
    return jwt.encode(claims, private_key, algorithm="RS256", headers=headers)


def _verify(token: str) -> dict:
    return _verify_id_token(token, JWKS, audience=CLIENT_ID, issuer=ISSUER)


def test_valid_token_returns_claims():
    claims = _verify(_token())
    assert claims["email"] == "analyst@example.com"
    assert claims["nonce"] == "n0nce"


def test_unknown_kid_is_rejected():
    with pytest.raises(jwt.PyJWTError):
        _verify(_token(kid="rotated-away"))


def test_token_signed_by_another_key_is_rejected():
    # Claims the current kid but is signed with a different private key.
    with pytest.raises(jwt.InvalidSignatureError):
        _verify(_token(private_key=OTHER_KEY, kid="current"))


def test_wrong_audience_is_rejected():
    with pytest.raises(jwt.InvalidAudienceError):
        _verify(_token(aud="someone-elses-app"))


def test_wrong_issuer_is_rejected():
    with pytest.raises(jwt.InvalidIssuerError):
        _verify(_token(iss="https://login.microsoftonline.com/other-tenant/v2.0"))


def test_expired_token_is_rejected():
    with pytest.raises(jwt.ExpiredSignatureError):
        _verify(_token(exp=int(time.time()) - 60))


def test_hs256_token_is_rejected():
    # Algorithm confusion: an HMAC token must never pass RS256 verification.
    forged = jwt.encode(
        {"aud": CLIENT_ID, "iss": ISSUER, "exp": int(time.time()) + 3600},
        "not-the-key-but-long-enough-for-hmac-sha256",
        algorithm="HS256",
        headers={"kid": "current"},
    )
    with pytest.raises(jwt.PyJWTError):
        _verify(forged)


def test_missing_kid_uses_the_only_key():
    single = {"keys": [_jwk(SIGNING_KEY, "current")]}
    claims = _verify_id_token(_token(kid=None), single, audience=CLIENT_ID, issuer=ISSUER)
    assert claims["email"] == "analyst@example.com"
