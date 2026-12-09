import logging
from datetime import UTC, date, datetime
from typing import Annotated
from uuid import UUID

import anthropic
import openai
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import Settings, get_session
from app.dependencies import get_current_user_id
from app.llm import DEFAULT_MODELS, LLMError, generate
from app.models import FinancialState, Plan, PlanValidation
from app.planning.context import CONTEXT_VERSION, build_context, context_hash
from app.planning.prompt import PLANNER_PROMPT
from app.planning.schemas import PlanOut, PlanProposal, PlanResponse
from app.planning.validator import VALIDATOR_VERSION, validate_plan

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/plans", tags=["plans"])

CurrentUserId = Annotated[UUID, Depends(get_current_user_id)]
Session = Annotated[AsyncSession, Depends(get_session)]

PROBLEMS = {
    "refusal": "The assistant declined to make a plan this time.",
    "invalid_output": "The assistant couldn't produce a plan that passed every check.",
    "unavailable": "The assistant is unavailable right now.",
}


@router.post("")
async def create_plan(user_id: CurrentUserId, session: Session) -> PlanResponse:
    """Make a plan for the current month. If no valid plan can be made, return the last one,
    marked as not updated, with the reason."""
    context = await build_context(session, user_id, datetime.now(UTC).date())
    state = FinancialState(
        user_id=user_id,
        input_hash=context_hash(context),
        engine_version=CONTEXT_VERSION,
        state_snapshot=context.model_dump(mode="json"),
    )
    session.add(state)
    await session.commit()

    attempts: list[list[str]] = []

    def validate(proposal: PlanProposal) -> list[str]:
        problems = validate_plan(proposal, context)
        attempts.append(problems)
        return problems

    try:
        proposal = await generate(PLANNER_PROMPT, context, PlanProposal, validate)
    except LLMError as error:
        reason = error.reason
    except (RuntimeError, anthropic.APIError, openai.APIError) as error:
        logger.warning("Planner LLM call failed: %r", error)
        reason = "unavailable"
    else:
        reason = None
    logger.info(
        "Plan attempts=%d violations_per_attempt=%s result=%s",
        len(attempts),
        [len(problems) for problems in attempts],
        reason or "presented",
    )

    if reason is not None:
        previous = await _latest_plan(session, user_id)
        if previous is None:
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, PROBLEMS[reason])
        return PlanResponse(updated=False, problem=PROBLEMS[reason], plan=previous)

    settings = Settings()
    plan = Plan(
        user_id=user_id,
        state_id=state.state_id,
        trigger_reason="requested",
        plan_body={"month": context.month.isoformat(), **proposal.model_dump(mode="json")},
        model_name=settings.llm_model or DEFAULT_MODELS[settings.llm_provider],
        status="presented",
    )
    session.add(plan)
    await session.flush()
    session.add(
        PlanValidation(
            plan_id=plan.plan_id,
            passed=True,
            violations=[],
            validator_version=VALIDATOR_VERSION,
        )
    )
    await session.commit()
    await session.refresh(plan)
    return PlanResponse(updated=True, problem=None, plan=_plan_out(plan))


@router.get("/latest")
async def latest_plan(user_id: CurrentUserId, session: Session) -> PlanOut:
    plan = await _latest_plan(session, user_id)
    if plan is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No plan yet")
    return plan


async def _latest_plan(session: AsyncSession, user_id: UUID) -> PlanOut | None:
    plan = await session.scalar(
        select(Plan)
        .where(Plan.user_id == user_id, Plan.status == "presented")
        .order_by(Plan.created_at.desc(), Plan.plan_id.desc())
        .limit(1)
    )
    return None if plan is None else _plan_out(plan)


def _plan_out(plan: Plan) -> PlanOut:
    body = dict(plan.plan_body)
    month = date.fromisoformat(body.pop("month"))
    proposal = PlanProposal.model_validate(body)
    return PlanOut(
        plan_id=plan.plan_id,
        month=month,
        created_at=plan.created_at,
        **proposal.model_dump(),
    )
