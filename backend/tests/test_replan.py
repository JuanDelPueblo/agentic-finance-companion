"""Indicator 3.2: which events flag the plan, and what the Plan screen gets."""

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import FinancialState, Plan
from app.planning.replan import context_before_event, flag_if_material, material_changes
from app.planning.schemas import CategoryAmount, GoalContext, PlanningContext, PlanProposal
from tests.test_financial_state import add_account, add_item, add_transaction, add_user
from tests.test_planning import client, signed_in  # noqa: F401

MONTH = date(2026, 12, 1)


def plan(savings: str | None = None) -> PlanProposal:
    """Rent $600.00 and food $200.00, and optionally savings, all from cash."""
    rows = [("RENT_AND_UTILITIES", "essential", "600.00"), ("FOOD_AND_DRINK", "flexible", "200.00")]
    if savings:
        rows.append(("SAVINGS", "savings", savings))
    allocations = [
        {"category": c, "kind": k, "amount": a, "reason": "", "goal": None} for c, k, a in rows
    ]
    total = sum(Decimal(a) for _, _, a in rows)
    return PlanProposal.model_validate(
        {
            "funding": {"from_income": "0.00", "from_cash": str(total)},
            "allocations": allocations,
            "summary": "",
            "reply": "",
            "cited_figures": [],
        }
    )


def bank(cash: str, income: str = "500.00", month: date = MONTH, **spent: str) -> PlanningContext:
    return PlanningContext(
        month=month,
        spent_this_month=[CategoryAmount(category=c, amount=a) for c, a in spent.items()],
        available_cash=cash,
        credit_balance_owed="0.00",
        history=[],
        expected_income=income,
        essential_minimums=[],
        essential_total="0.00",
        shortfall="0.00",
        runway_months=None,
        allowed_categories=[],
        goals=[],
    )


TRIP = GoalContext(
    name="Trip", target_amount="300.00", target_date=None, months_left=None, monthly_needed=None
)


@pytest.mark.parametrize(
    ("plan", "before", "after", "reason"),
    [
        # Planned activity moves cash and the plan's remaining spending together.
        (plan(), bank("2000.00"), bank("1400.00", RENT_AND_UTILITIES="600.00"), None),
        (plan(), bank("2000.00"), bank("2500.00", income="0.00"), None),  # Expected paycheck.
        (plan(), bank("2000.00"), bank("1960.00", FOOD_AND_DRINK="40.00"), None),
        # Unplanned changes count from USD 80.00: the larger of USD 50.00 and 10% of $800.00.
        (plan(), bank("2000.00"), bank("1940.00", SHOPPING="60.00"), None),
        (plan(), bank("2000.00"), bank("1680.00", SHOPPING="320.00"), "fell by USD 320.00"),
        (plan(), bank("2000.00"), bank("2400.00"), "rose by USD 400.00"),
        # Savings don't raise the threshold, and a plan that spends every dollar isn't
        # redone after a bus fare.
        (plan("1200.00"), bank("2000.00"), bank("1860.00", SHOPPING="140.00"), "fell"),
        (plan(), bank("800.00", "0.00"), bank("797.25", "0.00", TRANSPORTATION="2.75"), None),
        (plan(), bank("2000.00"), bank("2000.00").model_copy(update={"goals": [TRIP]}), "goals"),
        (plan(), bank("2000.00"), bank("2000.00", month=date(2027, 1, 1)), "new month"),
    ],
)
def test_only_material_events_flag_the_plan(
    plan: PlanProposal, before: PlanningContext, after: PlanningContext, reason: str | None
) -> None:
    found = material_changes(MONTH, plan, before, after)

    assert found is None if reason is None else reason in (found or "")


@pytest.mark.parametrize(
    ("charge", "balance", "flagged"),
    [
        ("320.00", "80.00", True),  # Unplanned, from $400.00.
        # The planner counts an overdrawn balance as zero. The check must not, or paying
        # the planned rent from an overdrawn account would look like money gained.
        ("600.00", "-200.00", False),
    ],
)
@pytest.mark.anyio
async def test_a_sync_that_matters_shows_on_the_latest_plan(
    client: AsyncClient,  # noqa: F811
    session: AsyncSession,
    charge: str,
    balance: str,
    flagged: bool,
) -> None:
    user = await add_user(session)
    account = await add_account(session, await add_item(session, user), available="400.00")
    state = FinancialState(
        user_id=user.user_id, input_hash="", engine_version="", state_snapshot={}
    )
    session.add(state)
    await session.flush()
    today = datetime.now(UTC).date()
    body = {"month": today.replace(day=1).isoformat(), **plan().model_dump()}
    session.add(
        Plan(
            user_id=user.user_id,
            state_id=state.state_id,
            trigger_reason="requested",
            plan_body=body,
            model_name="test",
            status="presented",
        )
    )
    await session.flush()
    before = await context_before_event(session, user.user_id, today)
    assert before is not None

    category = "GENERAL_MERCHANDISE" if flagged else "RENT_AND_UTILITIES"
    await add_transaction(session, account, charge, today, category)
    account.available_balance = Decimal(balance)
    await flag_if_material(session, user.user_id, before, today)
    await session.commit()

    latest = (await client.get("/api/plans/latest", headers=signed_in(user))).json()
    assert (latest["pending_update"] is not None) == flagged
