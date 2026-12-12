import hashlib
import json
import time
from collections.abc import AsyncIterator
from typing import Any

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from httpx import ASGITransport, AsyncClient
from jose import jwk, jwt
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.main import app
from app.plaid import webhook_verification

pytestmark = pytest.mark.anyio

KEY_ID = "test-key"
BODY = json.dumps(
    {"webhook_type": "TRANSACTIONS", "webhook_code": "SYNC_UPDATES_AVAILABLE", "item_id": "none"}
).encode()

# A key pair that stands in for Plaid's. The backend gets the public half as a JWK, as
# /webhook_verification_key/get returns it.
_private_key = ec.generate_private_key(ec.SECP256R1())
PRIVATE_PEM = _private_key.private_bytes(
    serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
).decode()
PUBLIC_PEM = (
    _private_key.public_key()
    .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    .decode()
)
PUBLIC_JWK = {**jwk.construct(PUBLIC_PEM, "ES256").to_dict(), "kid": KEY_ID, "expired_at": None}


def plaid_signature(body: bytes = BODY, age_seconds: int = 0, **overrides: Any) -> str:
    claims = {
        "iat": int(time.time()) - age_seconds,
        "request_body_sha256": hashlib.sha256(body).hexdigest(),
    }
    key = overrides.pop("key", PRIVATE_PEM)
    algorithm = overrides.pop("algorithm", "ES256")
    return jwt.encode(claims, key, algorithm=algorithm, headers={"kid": KEY_ID})


@pytest.fixture
async def client(
    session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[AsyncClient]:
    async def get_key(key_id: str) -> dict[str, Any] | None:
        return PUBLIC_JWK if key_id == KEY_ID else None

    monkeypatch.setattr(webhook_verification, "get_verification_key", get_key)
    app.dependency_overrides[get_session] = lambda: session
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
            yield http
    finally:
        app.dependency_overrides.pop(get_session, None)


async def post_webhook(client: AsyncClient, body: bytes, signature: str | None) -> int:
    headers = {"Content-Type": "application/json"}
    if signature is not None:
        headers["Plaid-Verification"] = signature
    response = await client.post("/api/plaid/webhook", content=body, headers=headers)
    return response.status_code


async def test_a_webhook_signed_by_plaid_is_accepted(client: AsyncClient) -> None:
    assert await post_webhook(client, BODY, plaid_signature()) == 204


@pytest.mark.parametrize(
    ("body", "signature"),
    [
        pytest.param(BODY, None, id="no signature"),
        pytest.param(BODY.replace(b"none", b"other"), plaid_signature(), id="body changed"),
        pytest.param(BODY, plaid_signature(age_seconds=10 * 60), id="signed 10 minutes ago"),
        # Algorithm confusion: an attacker signs HS256 with the public key as the secret.
        # python-jose refuses to sign with a PEM key, but any HS256 token must be rejected.
        pytest.param(
            BODY, plaid_signature(key="a" * 32, algorithm="HS256"), id="HS256 instead of ES256"
        ),
    ],
)
async def test_a_webhook_not_signed_by_plaid_is_rejected(
    client: AsyncClient, body: bytes, signature: str | None
) -> None:
    assert await post_webhook(client, body, signature) == 401
