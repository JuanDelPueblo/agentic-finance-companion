from typing import Annotated

from fastapi import APIRouter, Depends

from app.core.schemas import UserPublic
from app.dependencies import get_current_user
from app.models import User

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.get("/me", response_model=UserPublic)
async def read_me(
    user: Annotated[User, Depends(get_current_user)],
) -> User:
    return user