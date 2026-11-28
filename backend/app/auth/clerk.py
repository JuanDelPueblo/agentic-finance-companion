from fastapi import HTTPException, Request

from clerk_backend_api.security import (
    AuthenticateRequestOptions,
    authenticate_request,
)

from app.core.db import get_settings


def verified_clerk_user_id(request: Request) -> str:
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

    result = authenticate_request(
        request,
        AuthenticateRequestOptions(
            jwt_key=settings.clerk_jwt_key.replace("\\n", "\n"),
            authorized_parties=allowed_origins,
            accepts_token=["session_token"],
        ),
    )

    if not result.is_signed_in:
        raise HTTPException(status_code=401, detail="Not signed in")

    claims = result.payload or {}
    user_id = claims.get("sub")
    if claims.get("iss") != settings.clerk_issuer or not isinstance(user_id, str) or not user_id:
        raise HTTPException(status_code=401, detail="Invalid session")

    return user_id