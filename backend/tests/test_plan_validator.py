"""The plan validator's rules (indicator 4.2: every presented plan passes them)."""

from datetime import date
from typing import Any

import pytest

from app.planning.schemas import (
    CategoryAmount,
    GoalContext,
    MonthHistory,
    PlanningContext,
    PlanProposal,
)
from app.planning.validator import validate_plan

# A student with no income this month and $3,000.00 of saved aid.
CONTEXT = PlanningContext(
    month=date(2026, 12, 1),
    available_cash="3000.00",
    credit_balance_owed="0.00",
    history=[
        MonthHistory(
            month=date(2026, m, 1),
            income=income,
            spending="900.00",
            categories=[
                CategoryAmount(category="RENT_AND_UTILITIES", amount="600.00"),
                CategoryAmount(category="FOOD_AND_DRINK", amount="300.00"),
            ],
        )
        for m, income in ((9, "2500.00"), (10, "0.00"), (11, "0.00"))
    ],
    expected_income="0.00",
    essential_minimums=[CategoryAmount(category="RENT_AND_UTILITIES", amount="600.00")],
    runway_months="5.0",
    allowed_categories=["FOOD_AND_DRINK", "LOAN_PAYMENTS", "RENT_AND_UTILITIES", "SAVINGS"],
    goals=[
        GoalContext(
            name="Spring books",
            target_amount="300.00",
            target_date=date(2027, 2, 1),
            months_left=3,
            monthly_needed="100.00",
        )
    ],
)


def valid_plan() -> dict[str, Any]:
    return {
        "funding": {"from_income": "0.00", "from_cash": "1000.00"},
        "allocations": [
            {"category": "RENT_AND_UTILITIES", "kind": "essential", "amount": "600.00",
             "reason": "Rent and utilities, as last month.", "goal": None},
            {"category": "FOOD_AND_DRINK", "kind": "flexible", "amount": "300.00",
             "reason": "Groceries and eating out, as last month.", "goal": None},
            {"category": "SAVINGS", "kind": "savings", "amount": "100.00",
             "reason": "On track for spring books.", "goal": "Spring books"},
        ],
        "summary": "No income is expected this month, so the plan uses $1,000.00 of your "
        "$3000.00 in savings. Rent stays at $600.00 and $100.00 goes to spring books.",
        "cited_figures": [{"field": "available_cash", "value": "3000.00"}],
    }  # fmt: skip


def check(plan: dict[str, Any]) -> list[str]:
    return validate_plan(PlanProposal.model_validate(plan), CONTEXT)


def test_a_valid_plan_passes() -> None:
    assert check(valid_plan()) == []


def broken(path: str, value: Any) -> dict[str, Any]:
    """valid_plan() with one field replaced, e.g. broken("allocations.0.amount", "5")."""
    plan = valid_plan()
    *parents, last = path.split(".")
    node: Any = plan
    for key in parents:
        node = node[int(key)] if key.isdigit() else node[key]
    node[int(last) if last.isdigit() else last] = value
    return plan


@pytest.mark.parametrize(
    ("plan", "expected"),
    [
        pytest.param(broken("allocations.1.amount", "300"), "two decimals", id="amount format"),
        pytest.param(
            broken("funding", {"from_income": "100.00", "from_cash": "900.00"}),
            "exceeds expected_income",
            id="income that isn't expected",
        ),
        pytest.param(
            broken("funding.from_cash", "3500.00"), "exceeds available_cash", id="too much cash"
        ),
        pytest.param(broken("allocations.1.amount", "250.00"), "must be equal", id="sums differ"),
        pytest.param(
            broken("allocations.1.category", "TRAVEL"), "allowed_categories", id="unknown category"
        ),
        pytest.param(
            broken("allocations.2.kind", "flexible"), 'kind "savings"', id="savings kind mismatch"
        ),
        pytest.param(
            broken("allocations.2.goal", "Car"), "not one of the goals", id="unknown goal"
        ),
        pytest.param(
            broken("allocations.1.goal", "Spring books"),
            "only a SAVINGS",
            id="goal on a non-savings allocation",
        ),
        pytest.param(
            broken("allocations.0.amount", "500.00")
            | {"funding": {"from_income": "0.00", "from_cash": "900.00"}},
            "RENT_AND_UTILITIES gets 500.00",
            id="essential cut below last month",
        ),
        pytest.param(
            broken("cited_figures.0.value", "3100.00"), "in the context", id="misquoted figure"
        ),
        pytest.param(
            broken("cited_figures.0.field", "savings_balance"),
            "in the context",
            id="figure that doesn't exist",
        ),
        pytest.param(
            broken("summary", "You spent $812.40 last month."),
            "$812.40",
            id="uncited dollar amount",
        ),
    ],
)
def test_a_plan_that_breaks_a_rule_is_rejected(plan: dict[str, Any], expected: str) -> None:
    problems = check(plan)
    assert any(expected in problem for problem in problems), problems
