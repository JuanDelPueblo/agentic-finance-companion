from typing import Annotated

from clerk_backend_api.security import (
    TokenVerificationError,
    VerifyTokenOptions,
    verify_token,
)
from clerk_backend_api.security.machine import get_token_type
from clerk_backend_api.security.types import TokenType
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core.db import get_settings

bearer_scheme = HTTPBearer(auto_error=False)


def verified_clerk_user_id(
    credentials: Annotated[
        HTTPAuthorizationCredentials | None,
        Depends(bearer_scheme),
    ],
) -> str:
    settings = get_settings()

    if not settings.clerk_jwt_key or not settings.clerk_issuer:
        raise RuntimeError("Clerk verification is not configured")

    allowed_origins = settings.clerk_authorized_parties
    if not allowed_origins:
        raise RuntimeError("No Clerk frontend origins are configured")

    verify_token_options = VerifyTokenOptions(
        jwt_key=settings.clerk_jwt_key.replace("\\n", "\n"),
        authorized_parties=allowed_origins,
    )

    if credentials is None:
        raise HTTPException(
            status_code=401,
            detail="A Bearer session token is required",
            headers={"WWW-Authenticate": "Bearer"},
        )

    token = credentials.credentials

    # If token is not session token type reject
    if get_token_type(token) != TokenType.SESSION_TOKEN:
        raise HTTPException(
            status_code=401,
            detail="A session token is required",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        claims = verify_token(token, verify_token_options)
    except TokenVerificationError as exc:
        raise HTTPException(
            status_code=401,
            detail="Invalid or expired session",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    # Get the Clerk User ID
    auth_subject = claims.get("sub")

    if (
        claims.get("iss") != settings.clerk_issuer
        or not isinstance(auth_subject, str)
        or not auth_subject
        or type(claims.get("exp")) not in (int, float)
    ):
        raise HTTPException(
            status_code=401,
            detail="Invalid session",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return auth_subject
