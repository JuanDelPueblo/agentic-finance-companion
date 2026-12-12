import logging
from datetime import UTC, date, datetime
from typing import Annotated
from uuid import UUID, uuid4

import anthropic
import openai
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import Settings, get_session
from app.dependencies import get_current_user_id
from app.llm import DEFAULT_MODELS, LLMError, generate
from app.models import FinancialState, PlaidItem, Plan, PlanValidation
from app.plaid.sync import HISTORY_COMPLETE
from app.planning.context import CONTEXT_VERSION, build_context, context_hash
from app.planning.prompt import PLANNER_PROMPT
from app.planning.schemas import PlanOut, PlanProposal, PlanRequest, PlanResponse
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
async def create_plan(
    user_id: CurrentUserId, session: Session, body: PlanRequest | None = None
) -> PlanResponse:
    """Make a plan for the current month. If no valid plan can be made, return the last one,
    marked as not updated, with the reason."""
    # A plan built on partial history would see months with no income or spending.
    loading = await session.scalar(
        select(PlaidItem.item_id)
        .where(PlaidItem.user_id == user_id)
        .where(PlaidItem.history_status.is_distinct_from(HISTORY_COMPLETE))
        .limit(1)
    )
    if loading is not None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Your bank history is still loading. Try again in a minute.",
        )
    note = body.note if body else None
    context = await build_context(session, user_id, datetime.now(UTC).date(), note)
    state = FinancialState(
        user_id=user_id,
        input_hash=context_hash(context),
        engine_version=CONTEXT_VERSION,
        state_snapshot=context.model_dump(mode="json"),
    )
    session.add(state)
    await session.commit()

    # Every reply that parsed, with its violations. Rejected ones are saved below, so the
    # report can count retries. (Replies that didn't match the schema never get here.)
    attempts: list[tuple[PlanProposal, list[str]]] = []

    def validate(proposal: PlanProposal) -> list[str]:
        problems = validate_plan(proposal, context)
        attempts.append((proposal, problems))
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
    model_name = _model_name()
    for rejected, problems in attempts:
        if problems:
            _save_plan(session, user_id, state, context.month, rejected, model_name, problems)
    await session.commit()

    if reason is not None:
        previous = await _latest_plan(session, user_id)
        if previous is None:
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, PROBLEMS[reason])
        return PlanResponse(updated=False, problem=PROBLEMS[reason], plan=previous)

    plan = _save_plan(session, user_id, state, context.month, proposal, model_name, [])
    await session.commit()
    await session.refresh(plan)
    return PlanResponse(updated=True, problem=None, plan=_plan_out(plan))


def _model_name() -> str:
    settings = Settings()
    return settings.llm_model or DEFAULT_MODELS[settings.llm_provider]


def _save_plan(
    session: AsyncSession,
    user_id: UUID,
    state: FinancialState,
    month: date,
    proposal: PlanProposal,
    model_name: str,
    problems: list[str],
) -> Plan:
    """Add a plan and its validation: "presented" if it passed, "rejected" if not."""
    plan = Plan(
        plan_id=uuid4(),
        user_id=user_id,
        state_id=state.state_id,
        trigger_reason="requested",
        plan_body={"month": month.isoformat(), **proposal.model_dump(mode="json")},
        model_name=model_name,
        status="rejected" if problems else "presented",
    )
    session.add(plan)
    session.add(
        PlanValidation(
            plan_id=plan.plan_id,
            passed=not problems,
            violations=problems,
            validator_version=VALIDATOR_VERSION,
        )
    )
    return plan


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
    body.setdefault("reply", "")  # Plans saved before replies existed.
    proposal = PlanProposal.model_validate(body)
    return PlanOut(
        plan_id=plan.plan_id,
        month=month,
        created_at=plan.created_at,
        **proposal.model_dump(),
    )
