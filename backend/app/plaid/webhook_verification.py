"""Checks that a webhook really comes from Plaid, as described in
https://plaid.com/docs/api/webhooks/webhook-verification/.

Plaid signs every webhook with a JWT (ES256) in the Plaid-Verification header. The JWT
holds the SHA-256 of the request body and the time it was signed.
"""

import hashlib
import hmac
import time
from typing import Any

from fastapi import HTTPException, Request, status
from jose import JWTError, jwk, jwt
from plaid.model.webhook_verification_key_get_request import WebhookVerificationKeyGetRequest

from app.plaid.client import PlaidError, call, get_plaid

# Plaid recommends rejecting webhooks signed more than 5 minutes ago, so a captured
# webhook can't be replayed later.
MAX_AGE_SECONDS = 5 * 60

# Plaid's public keys by key ID. Plaid rotates keys rarely, so each is fetched once.
_keys: dict[str, dict[str, Any]] = {}


async def get_verification_key(key_id: str) -> dict[str, Any] | None:
    """Return Plaid's public key (a JWK) with this ID, or None if it doesn't exist or expired."""
    if key_id not in _keys:
        try:
            response = await call(
                get_plaid().webhook_verification_key_get,
                WebhookVerificationKeyGetRequest(key_id=key_id),
            )
        except PlaidError:
            return None
        _keys[key_id] = response.key.to_dict()
    key = _keys[key_id]
    if key.get("expired_at") is not None:
        return None
    return key


async def verify_plaid_webhook(request: Request) -> None:
    """Reject the request with 401 unless Plaid signed it, recently, for exactly this body."""
    token = request.headers.get("Plaid-Verification")
    if not token:
        raise _rejected()
    try:
        header = jwt.get_unverified_header(token)
    except JWTError:
        raise _rejected() from None
    # Pinning the algorithm stops a token signed some other way (e.g. HS256 with the public
    # key as the secret) from passing.
    if header.get("alg") != "ES256" or not isinstance(header.get("kid"), str):
        raise _rejected()

    key = await get_verification_key(header["kid"])
    if key is None:
        raise _rejected()
    public_key = {name: key[name] for name in ("kty", "crv", "x", "y")}
    try:
        claims = jwt.decode(token, jwk.construct(public_key, "ES256"), algorithms=["ES256"])
    except JWTError:
        raise _rejected() from None

    issued_at = claims.get("iat")
    if not isinstance(issued_at, int) or time.time() - issued_at > MAX_AGE_SECONDS:
        raise _rejected()
    body_hash = hashlib.sha256(await request.body()).hexdigest().encode()
    # Compared as bytes: compare_digest raises on a str that isn't ASCII.
    if not hmac.compare_digest(body_hash, str(claims.get("request_body_sha256", "")).encode()):
        raise _rejected()


def _rejected() -> HTTPException:
    return HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid Plaid webhook signature")
