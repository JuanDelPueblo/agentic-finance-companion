from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.dependencies import get_current_user_id
from app.models import Goal
from app.planning.replan import context_before_event, flag_if_material

router = APIRouter(prefix="/api/goals", tags=["goals"])

CurrentUserId = Annotated[UUID, Depends(get_current_user_id)]
Session = Annotated[AsyncSession, Depends(get_session)]


class GoalCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    target_amount: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    target_date: date | None = None


class GoalOut(BaseModel):
    goal_id: UUID
    name: str
    target_amount: Decimal
    target_date: date | None
    status: str


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_goal(body: GoalCreate, user_id: CurrentUserId, session: Session) -> GoalOut:
    today = datetime.now(UTC).date()
    before = await context_before_event(session, user_id, today)
    goal = Goal(user_id=user_id, status="active", **body.model_dump())
    session.add(goal)
    await session.flush()
    if before is not None:
        await flag_if_material(session, user_id, before, today)
    await session.commit()
    return _goal_out(goal)


@router.get("")
async def list_goals(user_id: CurrentUserId, session: Session) -> list[GoalOut]:
    goals = await session.scalars(
        select(Goal).where(Goal.user_id == user_id).order_by(Goal.name, Goal.goal_id)
    )
    return [_goal_out(goal) for goal in goals]


@router.delete("/{goal_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_goal(goal_id: UUID, user_id: CurrentUserId, session: Session) -> None:
    goal = await session.get(Goal, goal_id)
    if goal is None or goal.user_id != user_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Goal not found")
    today = datetime.now(UTC).date()
    before = await context_before_event(session, user_id, today)
    await session.delete(goal)
    await session.flush()
    if before is not None:
        await flag_if_material(session, user_id, before, today)
    await session.commit()


def _goal_out(goal: Goal) -> GoalOut:
    return GoalOut(
        goal_id=goal.goal_id,
        name=goal.name,
        target_amount=goal.target_amount,
        target_date=goal.target_date,
        status=goal.status,
    )
