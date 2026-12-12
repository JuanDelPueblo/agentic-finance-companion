from typing import Annotated

from clerk_backend_api.security import (
    AuthenticateRequestOptions,
    authenticate_request,
)
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core.db import get_settings

bearer_scheme = HTTPBearer(auto_error=False)


def verified_clerk_user_id(
    request: Request,
    credentials: Annotated[
        HTTPAuthorizationCredentials | None,
        Depends(bearer_scheme),
    ],
) -> str:
    settings = get_settings()

    if not settings.clerk_jwt_key or not settings.clerk_issuer:
        raise RuntimeError("Clerk verification is not configured")

    allowed_origins = [
        origin.strip()
        for origin in settings.clerk_authorized_parties.split(",")
        if origin.strip()
    ]

    if not allowed_origins:
        raise RuntimeError("No Clerk frontend origins are configured")

    if credentials is None:
        raise HTTPException(
            status_code=401,
            detail="A Bearer session token is required",
            headers={"WWW-Authenticate": "Bearer"},
        )

    result = authenticate_request(
        request,
        AuthenticateRequestOptions(
            jwt_key=settings.clerk_jwt_key.replace("\\n", "\n"),
            authorized_parties=allowed_origins,
            accepts_token=["session_token"],
        ),
    )

    if not result.is_signed_in:
        raise HTTPException(
            status_code=401,
            detail="Invalid or expired session",
            headers={"WWW-Authenticate": "Bearer"},
        )

    claims = result.payload or {}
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