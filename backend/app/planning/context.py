"""Builds the PlanningContext for a user and month from the financial-state engine."""

import hashlib
import json
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.financial_state.engine import (
    get_available_cash,
    get_category_breakdown,
    get_credit_balance_owed,
    get_monthly_income,
    get_monthly_net_cash_flow,
    get_monthly_spending,
)
from app.models import Goal, UserContext
from app.planning.schemas import (
    ESSENTIAL_CATEGORIES,
    SAVINGS,
    CategoryAmount,
    ClarificationContext,
    ConfirmedAnswers,
    GoalContext,
    HistoricalActivity,
    LinkedCash,
    MonthHistory,
    PlanningContext,
    PostedActivity,
)

# Bump when build_context changes what a given database state produces.
CONTEXT_VERSION = "3"
REMAINING_BILLS_CATEGORY = "REMAINING_ESSENTIAL_BILLS"
CURRENCY = "USD"
HISTORY_MONTHS = 3
CENT = Decimal("0.01")


def money(amount: Decimal) -> str:
    return str(amount.quantize(CENT, rounding=ROUND_HALF_UP))


def previous_month(month: date) -> date:
    return (month.replace(day=1) - timedelta(days=1)).replace(day=1)


async def _linked_cash(
    session: AsyncSession,
    user_id: UUID,
) -> LinkedCash:
    """Summarize known USD cash without treating missing balances as zero."""
    summary = await get_available_cash(session, user_id)

    usd = None

    # Search for USD groups
    for row in summary.by_currency:
        if row.currency_code == CURRENCY:
            usd = row
            break

    if usd is None:
        return LinkedCash(
            amount=None,
            included_accounts=0,
            missing_balance_accounts=0,
            unknown_currency_accounts=summary.unknown_currency_accounts,
        )

    return LinkedCash(
        amount=money(usd.amount) if usd.amount is not None else None,
        included_accounts=usd.included_accounts,
        missing_balance_accounts=usd.missing_balance_accounts,
        unknown_currency_accounts=summary.unknown_currency_accounts,
    )


async def _posted_activity(
    session: AsyncSession,
    user_id: UUID,
    month: date,
    *,
    through_date: date | None = None,
) -> PostedActivity:
    """
    The first three calls retrieve the calculated summaries
    using the same month and cutoff(through_date). The loops select USD results and convert
    amounts to money strings.
    """
    income_summary = await get_monthly_income(
        session,
        user_id,
        month,
        through_date=through_date,
    )
    spending_summary = await get_monthly_spending(
        session,
        user_id,
        month,
        through_date=through_date,
    )
    category_summary = await get_category_breakdown(
        session,
        user_id,
        month,
        through_date=through_date,
    )

    posted_income = "0.00"
    posted_income_count = 0
    posted_spending = "0.00"
    spending_by_category: dict[str, str] = {}

    for row in income_summary.by_currency:
        if row.currency_code == CURRENCY:
            posted_income = money(row.amount)
            posted_income_count = row.included_transactions
            break

    for row in spending_summary.by_currency:
        if row.currency_code == CURRENCY:
            posted_spending = money(row.amount)
            break

    for row in category_summary.by_currency:
        if row.currency_code == CURRENCY:
            for category in row.categories:
                spending_by_category[category.category] = money(category.amount)
            break

    return PostedActivity(
        posted_income=posted_income,
        posted_income_count=posted_income_count,
        posted_spending=posted_spending,
        spending_by_category=spending_by_category,
        unknown_currency_transactions=(
            income_summary.unknown_currency_transactions
            + spending_summary.unknown_currency_transactions
        ),
    )


async def build_clarification_context(
    session: AsyncSession,
    user_id: UUID,
    today: date,
    confirmed: ConfirmedAnswers,
    user_note: str | None = None,
) -> ClarificationContext:
    """
    Retrieve linked cash and posted activity through today's date for the current month.
    The loop retrieves each of the last three complete months and attaches its month
    to the activity summary. Reverse the history so the oldest month comes first.
    Combine these summaries with the supplied confirmed answers and user note into
    the context sent to the missing-context detector.
    """
    month = today.replace(day=1)

    linked_cash = await _linked_cash(session, user_id)

    month_to_date = await _posted_activity(
        session,
        user_id,
        month,
        through_date=today,
    )

    history: list[HistoricalActivity] = []
    history_month = previous_month(month)

    for _ in range(HISTORY_MONTHS):
        activity = await _posted_activity(
            session,
            user_id,
            history_month,
        )

        history.append(
            HistoricalActivity(
                month=history_month,
                posted_income=activity.posted_income,
                posted_income_count=activity.posted_income_count,
                posted_spending=activity.posted_spending,
                spending_by_category=activity.spending_by_category,
                unknown_currency_transactions=activity.unknown_currency_transactions,
            )
        )

        history_month = previous_month(history_month)

    history.reverse()

    return ClarificationContext(
        as_of_date=today,
        currency=CURRENCY,
        linked_cash=linked_cash,
        history=history,
        month_to_date=month_to_date,
        confirmed=confirmed,
        user_note=user_note,
    )


def clarification_context_hash(context: ClarificationContext) -> str:
    """
    Fingerprint the information used to ask clarification questions.
    Exclude confirmed answers so answering a question does not itself
    change the fingerprint.
    """
    data = context.model_dump(
        mode="json",
        exclude={"confirmed"},
    )
    serialized = json.dumps(data, sort_keys=True)

    return hashlib.sha256(serialized.encode()).hexdigest()


async def load_confirmed_answers(
    session: AsyncSession,
    user_id: UUID,
    context: ClarificationContext,
) -> ConfirmedAnswers:
    """
    Retrieve this user's latest saved planning answers.
    Reuse them only when their saved context fingerprint matches
    the current context. Otherwise, return unanswered fields.
    """
    unanswered = ConfirmedAnswers(
        remaining_income=None,
        remaining_essential_bills=None,
        available_cash=None,
    )

    saved = await session.scalar(
        select(UserContext)
        .where(
            UserContext.user_id == user_id,
            UserContext.context_key == "planning_clarification",
            UserContext.source == "user",
        )
        .order_by(
            UserContext.provided_at.desc(),
            UserContext.context_id.desc(),
        )
        .limit(1)
    )

    if saved is None:
        return unanswered

    current_hash = clarification_context_hash(context)

    if saved.context_value.get("context_hash") != current_hash:
        return unanswered

    return ConfirmedAnswers.model_validate(saved.context_value["answers"])


async def save_confirmed_answers(
    session: AsyncSession,
    user_id: UUID,
    context: ClarificationContext,
    answers: ConfirmedAnswers,
) -> ConfirmedAnswers:
    """
    Merge supplied amounts with answers for this same context and save a new record.
    Null fields preserve existing answers. Zero is a supplied answer, not an omission.
    The caller commits the transaction after saving.
    """
    existing = await load_confirmed_answers(session, user_id, context)
    merged = existing.model_dump()
    for field, value in answers.model_dump().items():
        if value is not None:
            merged[field] = value
    confirmed = ConfirmedAnswers.model_validate(merged)
    session.add(
        UserContext(
            user_id=user_id,
            context_key="planning_clarification",
            source="user",
            provided_at=datetime.now(UTC),
            context_value={
                "as_of_date": context.as_of_date.isoformat(),
                "context_hash": clarification_context_hash(context),
                "answers": confirmed.model_dump(mode="json"),
            },
        )
    )
    await session.flush()
    return confirmed


def apply_clarification(
    context: PlanningContext,
    clarification: ClarificationContext,
) -> PlanningContext:
    """
    Calculate remaining-month funding and bills using confirmed totals when available.
    Confirmed cash replaces linked cash and is never added to it. Posted income is not
    future income. A confirmed unpaid-bill total replaces historical category estimates.
    Keep the confirmed gap unknown until all three input totals are confirmed.
    Recalculate the provisional gap and runway with Decimal in the backend.
    """
    result = context.model_copy(deep=True)
    answers = clarification.confirmed
    result.as_of_date = clarification.as_of_date
    result.spent_this_month = [
        CategoryAmount(category=category, amount=amount)
        for category, amount in sorted(clarification.month_to_date.spending_by_category.items())
    ]
    if answers.available_cash is not None:
        result.available_cash = answers.available_cash
    if answers.remaining_income is not None:
        result.expected_income = answers.remaining_income
    else:
        result.expected_income = money(
            max(
                Decimal(context.expected_income)
                - Decimal(clarification.month_to_date.posted_income),
                Decimal(0),
            )
        )

    if answers.remaining_essential_bills is not None:
        bills = Decimal(answers.remaining_essential_bills)
        result.essential_minimums = (
            [CategoryAmount(category=REMAINING_BILLS_CATEGORY, amount=money(bills))]
            if bills > 0
            else []
        )
    else:
        result.essential_minimums = []
        for minimum in context.essential_minimums:
            already_paid = max(
                Decimal(
                    clarification.month_to_date.spending_by_category.get(minimum.category, "0.00")
                ),
                Decimal(0),
            )
            unpaid = max(Decimal(minimum.amount) - already_paid, Decimal(0))
            if unpaid > 0:
                result.essential_minimums.append(
                    CategoryAmount(category=minimum.category, amount=money(unpaid))
                )

    essential_total = sum((Decimal(row.amount) for row in result.essential_minimums), Decimal(0))
    result.essential_total = money(essential_total)
    # The provisional gap can use the existing historical fallback amounts.
    remaining_funding = Decimal(result.expected_income) + Decimal(result.available_cash)
    estimated_gap = max(essential_total - remaining_funding, Decimal(0))
    result.estimated_shortfall = money(estimated_gap)

    # Missing confirmation must not become a confirmed zero or a confirmed shortage.
    all_inputs_confirmed = (
        answers.remaining_income is not None
        and answers.remaining_essential_bills is not None
        and answers.available_cash is not None
    )
    result.shortfall = None
    if all_inputs_confirmed:
        result.shortfall = money(estimated_gap)
    # Runway is measured in full months, so use historical monthly essentials,
    # not the shrinking unpaid portion of this month.
    monthly_essentials = Decimal(context.essential_total)
    result.runway_months = (
        str(
            (Decimal(result.available_cash) / monthly_essentials).quantize(
                Decimal("0.1"), rounding=ROUND_HALF_UP
            )
        )
        if monthly_essentials > 0
        else None
    )
    allowed = set(result.allowed_categories)
    allowed.update(clarification.month_to_date.spending_by_category)
    allowed.update(row.category for row in result.essential_minimums)
    result.allowed_categories = sorted(allowed)
    return result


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
    session: AsyncSession,
    user_id: UUID,
    today: date,
    user_note: str | None = None,
    *,
    clarification: ClarificationContext | None = None,
) -> PlanningContext:
    if clarification is None:
        unanswered = ConfirmedAnswers(
            remaining_income=None, remaining_essential_bills=None, available_cash=None
        )
        clarification = await build_clarification_context(
            session, user_id, today, unanswered, user_note
        )
        clarification.confirmed = await load_confirmed_answers(session, user_id, clarification)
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

    context = PlanningContext(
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

    return apply_clarification(context, clarification)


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
