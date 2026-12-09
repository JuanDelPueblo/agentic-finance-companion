"""Builds the PlanningContext for a user and month from the financial-state engine."""

import hashlib
from datetime import date, timedelta
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.financial_state.engine import (
    get_available_cash,
    get_category_breakdown,
    get_credit_balance_owed,
    get_monthly_net_cash_flow,
)
from app.models import Goal
from app.planning.schemas import (
    ESSENTIAL_CATEGORIES,
    SAVINGS,
    CategoryAmount,
    GoalContext,
    MonthHistory,
    PlanningContext,
)

# Bump when build_context changes what a given database state produces.
CONTEXT_VERSION = "1"
CURRENCY = "USD"
HISTORY_MONTHS = 3
CENT = Decimal("0.01")


def money(amount: Decimal) -> str:
    return str(amount.quantize(CENT, rounding=ROUND_HALF_UP))


def previous_month(month: date) -> date:
    return (month.replace(day=1) - timedelta(days=1)).replace(day=1)


def months_between(start: date, end: date) -> int:
    """Calendar months from `start`'s month to `end`'s month, counting both."""
    return (end.year - start.year) * 12 + end.month - start.month + 1


async def _month_history(session: AsyncSession, user_id: UUID, month: date) -> MonthHistory:
    cash_flow = await get_monthly_net_cash_flow(session, user_id, month)
    breakdown = await get_category_breakdown(session, user_id, month)
    flow = next((c for c in cash_flow.by_currency if c.currency_code == CURRENCY), None)
    categories = next((c for c in breakdown.by_currency if c.currency_code == CURRENCY), None)
    return MonthHistory(
        month=month,
        income=money(flow.income if flow else Decimal(0)),
        spending=money(flow.spending if flow else Decimal(0)),
        categories=[
            CategoryAmount(category=c.category, amount=money(c.amount))
            for c in (categories.categories if categories else [])
        ],
    )


async def build_context(
    session: AsyncSession, user_id: UUID, today: date, user_note: str | None = None
) -> PlanningContext:
    month = today.replace(day=1)
    history_months = [month]
    for _ in range(HISTORY_MONTHS):
        history_months.insert(0, previous_month(history_months[0]))
    history = [await _month_history(session, user_id, m) for m in history_months[:-1]]

    cash = await get_available_cash(session, user_id)
    owed = await get_credit_balance_owed(session, user_id)
    # An overdrawn balance counts as no cash: a plan can't draw on it.
    available_cash = max(
        next((c.amount for c in cash.by_currency if c.currency_code == CURRENCY), None)
        or Decimal(0),
        Decimal(0),
    )
    credit_owed = next(
        (c.amount for c in owed.by_currency if c.currency_code == CURRENCY), None
    ) or Decimal(0)

    last = history[-1]
    essential_minimums = [c for c in last.categories if c.category in ESSENTIAL_CATEGORIES]
    essential_total = sum((Decimal(c.amount) for c in essential_minimums), Decimal(0))
    expected_income = min((Decimal(h.income) for h in history), default=Decimal(0))
    shortfall = max(essential_total - expected_income - available_cash, Decimal(0))
    runway = (
        str((available_cash / essential_total).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))
        if essential_total > 0
        else None
    )

    allowed = {c.category for h in history for c in h.categories}
    allowed.update(ESSENTIAL_CATEGORIES, [SAVINGS])

    goals = await session.scalars(
        select(Goal)
        .where(Goal.user_id == user_id, Goal.status == "active")
        .order_by(Goal.name, Goal.goal_id)
    )

    return PlanningContext(
        month=month,
        available_cash=money(available_cash),
        credit_balance_owed=money(credit_owed),
        history=history,
        expected_income=money(expected_income),
        essential_minimums=essential_minimums,
        essential_total=money(essential_total),
        shortfall=money(shortfall),
        runway_months=runway,
        allowed_categories=sorted(allowed),
        goals=[_goal_context(goal, month) for goal in goals],
        user_note=user_note,
    )


def _goal_context(goal: Goal, month: date) -> GoalContext:
    months_left = None
    monthly_needed = None
    if goal.target_date is not None:
        months_left = max(months_between(month, goal.target_date), 1)
        monthly_needed = str(
            (goal.target_amount / months_left).quantize(CENT, rounding=ROUND_CEILING)
        )
    return GoalContext(
        name=goal.name,
        target_amount=money(goal.target_amount),
        target_date=goal.target_date,
        months_left=months_left,
        monthly_needed=monthly_needed,
    )


def context_hash(context: PlanningContext) -> str:
    """SHA-256 of the context's JSON, which is deterministic: equal contexts, equal hashes."""
    return hashlib.sha256(context.model_dump_json().encode()).hexdigest()
