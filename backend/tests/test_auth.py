import time
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from jose import jwt

from app.auth import clerk

# Simulate the private key from CLERK
private_key = rsa.generate_private_key(
    public_exponent=65537,
    key_size=2048,
)

# Simulate a stored public key that match the private
public_key = (
    private_key.public_key()
    .public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    .decode()
)


def make_session_token(**override_claim):
    claim = {
        "sub": "user_clerkid_123",
        "iss": "https://clerk.mock-issuer.test",
        "azp": "http://localhost:port",
        "exp": int(time.time() + 60),
    }

    claim.update(override_claim)
    return jwt.encode(claim, private_key, algorithm="RS256")


@pytest.fixture
def clerk_settings(monkeypatch):
    settings = SimpleNamespace(
        clerk_jwt_key=public_key,
        clerk_issuer="https://clerk.mock-issuer.test",
        clerk_authorized_parties=["http://localhost:port"],
    )
    monkeypatch.setattr(clerk, "get_settings", lambda: settings)


"""================= THE TESTS ================"""


# The good case
def test_clerk_auth_accepts_valid_session(clerk_settings):
    credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials=make_session_token())

    assert clerk.verified_clerk_user_id(credentials) == "user_clerkid_123"


# The bad cases
@pytest.mark.parametrize(
    argnames="overrides",
    argvalues=[
        pytest.param({"exp": int(time.time()) - 60}, id="expired"),
        pytest.param({"iss": "https://wrong-issuer.test"}, id="wrong-issuer"),
        pytest.param({"azp": "https://unapproved.test"}, id="unapproved-origin"),
        pytest.param({"sub": ""}, id="empty-user-id"),
        pytest.param({"exp": "invalid"}, id="invalid-expiration"),
    ],
)
def test_clerk_auth_rejects_invalid_session(clerk_settings, overrides):
    credentials = HTTPAuthorizationCredentials(
        scheme="Bearer", credentials=make_session_token(**overrides)
    )

    with pytest.raises(HTTPException) as exc:
        clerk.verified_clerk_user_id(credentials)

    assert exc.value.status_code == 401
