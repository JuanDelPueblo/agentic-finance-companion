"""Flag the latest plan when an event changes the finances materially (indicator 3.2).

The events are a bank sync and a goal change. Each one compares the bank data just before
it with the bank data just after it, against the latest plan. It is material when the plan
is for an earlier month, when the goals changed, or when the money left after the plan's
remaining spending moved by at least USD 50.00 or 10% of the plan's spending without
savings, whichever is larger. Planned activity leaves that money unchanged: paying the
budgeted rent lowers cash and the remaining rent by the same amount.

A material event doesn't make a plan. It saves the reason, the Plan screen shows it, and the
user makes a new plan, answering any questions first.
"""

from collections import defaultdict
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.financial_state.engine import get_available_cash
from app.models import Plan, UserContext
from app.planning.context import build_clarification_context, build_context, money
from app.planning.schemas import SAVINGS, ConfirmedAnswers, PlanningContext, PlanProposal

PENDING_UPDATE = "pending_plan_update"
THRESHOLD = Decimal("50.00")
RELATIVE_THRESHOLD = Decimal("0.10")


async def bank_context(session: AsyncSession, user_id: UUID, today: date) -> PlanningContext:
    """The planning context from bank data alone, with no confirmed answers."""
    unanswered = ConfirmedAnswers(
        remaining_income=None, remaining_essential_bills=None, available_cash=None
    )
    clarification = await build_clarification_context(session, user_id, today, unanswered)
    context = await build_context(session, user_id, today, clarification=clarification)
    # The planner counts an overdrawn balance as zero. Here it stays negative, or paying a
    # bill from an overdrawn account would look like money gained.
    cash = await get_available_cash(session, user_id)
    usd = next((row.amount for row in cash.by_currency if row.currency_code == "USD"), None)
    context.available_cash = money(usd or Decimal(0))
    return context


async def context_before_event(
    session: AsyncSession, user_id: UUID, today: date
) -> PlanningContext | None:
    """The bank data to compare with after the event, or None if there is no plan."""
    if await _latest_plan(session, user_id) is None:
        return None
    return await bank_context(session, user_id, today)


def material_changes(
    plan_month: date, plan: PlanProposal, before: PlanningContext, after: PlanningContext
) -> str | None:
    """Why the event matters to the plan, in words for the user, or None if it doesn't."""
    if after.month != plan_month:
        return "A new month started."
    if sorted(g.model_dump_json() for g in before.goals) != sorted(
        g.model_dump_json() for g in after.goals
    ):
        return "Your savings goals changed."
    spending = sum((Decimal(a.amount) for a in plan.allocations if a.category != SAVINGS), 0)
    change = _left_after_plan(plan, after) - _left_after_plan(plan, before)
    if abs(change) < max(THRESHOLD, RELATIVE_THRESHOLD * spending):
        return None
    direction = "rose" if change > 0 else "fell"
    return f"The money left after your plan's spending {direction} by USD {abs(change):,.2f}."


async def flag_if_material(
    session: AsyncSession, user_id: UUID, before: PlanningContext, today: date
) -> str | None:
    """Save the reason if the event matters to the latest plan. The caller commits."""
    plan = await _latest_plan(session, user_id)
    if plan is None:
        return None
    body = {k: v for k, v in plan.plan_body.items() if k in PlanProposal.model_fields}
    after = await bank_context(session, user_id, today)
    reason = material_changes(
        date.fromisoformat(plan.plan_body["month"]),
        PlanProposal.model_validate(body),
        before,
        after,
    )
    if reason is not None:
        session.add(
            UserContext(
                user_id=user_id,
                context_key=PENDING_UPDATE,
                source="system",
                # The clock, not the transaction's start, so it sorts after the plan.
                provided_at=datetime.now(UTC),
                context_value={"reason": reason},
            )
        )
    return reason


async def pending_update(session: AsyncSession, user_id: UUID, since: datetime) -> str | None:
    """The reason of the latest material event after `since`, if any."""
    value = await session.scalar(
        select(UserContext.context_value)
        .where(
            UserContext.user_id == user_id,
            UserContext.context_key == PENDING_UPDATE,
            UserContext.provided_at > since,
        )
        .order_by(UserContext.provided_at.desc())
        .limit(1)
    )
    return None if value is None else value["reason"]


async def _latest_plan(session: AsyncSession, user_id: UUID) -> Plan | None:
    return await session.scalar(
        select(Plan)
        .where(Plan.user_id == user_id, Plan.status == "presented")
        .order_by(Plan.created_at.desc(), Plan.plan_id.desc())
        .limit(1)
    )


def _left_after_plan(plan: PlanProposal, context: PlanningContext) -> Decimal:
    """Cash plus expected income, less what the plan still has to spend this month."""
    spent = {row.category: max(Decimal(row.amount), 0) for row in context.spent_this_month}
    planned: defaultdict[str, Decimal] = defaultdict(Decimal)
    for allocation in plan.allocations:
        planned[allocation.category] += Decimal(allocation.amount)
    still_to_spend = sum((max(amount - spent.get(c, 0), 0) for c, amount in planned.items()), 0)
    return Decimal(context.available_cash) + Decimal(context.expected_income) - still_to_spend
