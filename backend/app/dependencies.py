from typing import Annotated
from uuid import UUID

from fastapi import Depends
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.clerk import verified_clerk_user_id
from app.core.db import get_session
from app.models import User


async def get_current_user(
    auth_subject: Annotated[str, Depends(verified_clerk_user_id)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> User:
    user = await session.scalar(
        select(User).where(User.auth_subject == auth_subject)
    )

    if user is not None:
        return user

    # If user does not exist we created from here
    statement = (
        insert(User)
        .values(auth_subject=auth_subject)
        .on_conflict_do_nothing(constraint="uq_users_auth_subject")
    )

    await session.execute(statement)
    await session.commit()

    user = await session.scalar(
        select(User).where(User.auth_subject == auth_subject)
    )

    if user is None:
        raise RuntimeError("Could not provision the authenticated user")

    return user


async def get_current_user_id(
    user: Annotated[User, Depends(get_current_user)],
) -> UUID:
    return user.user_id