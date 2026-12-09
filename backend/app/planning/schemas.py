"""What the planner sends to the LLM (PlanningContext) and what it must reply (PlanProposal).

Money is a string with exactly two decimals ("1234.50"), in USD. Strings keep amounts exact
in JSON, and the validator checks the format, so the schema sent to the LLM needs no
`pattern` (not every provider supports one).
"""

from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

# Categories whose spending a plan may not cut below last month's actual amount.
ESSENTIAL_CATEGORIES = ("LOAN_PAYMENTS", "RENT_AND_UTILITIES")
SAVINGS = "SAVINGS"

AllocationKind = Literal["essential", "flexible", "savings", "debt"]


# What the LLM sees. Built only from engine output, so it never holds account IDs or tokens.


class CategoryAmount(BaseModel):
    category: str
    amount: str


class MonthHistory(BaseModel):
    month: date
    income: str
    spending: str
    categories: list[CategoryAmount]


class GoalContext(BaseModel):
    name: str
    target_amount: str
    target_date: date | None
    # Months from the planned month to the target date, counting both; None without a date.
    months_left: int | None
    # target_amount / months_left, rounded up to the cent; None without a date.
    monthly_needed: str | None


class PlanningContext(BaseModel):
    month: date  # The month the plan is for (first day).
    currency: Literal["USD"] = "USD"
    available_cash: str
    credit_balance_owed: str
    # The last 3 complete months, oldest first.
    history: list[MonthHistory]
    # The lowest income of those months: irregular income isn't assumed to recur.
    expected_income: str
    # Last complete month's spending in each essential category: each plan's minimum.
    essential_minimums: list[CategoryAmount]
    # available_cash / the essential minimums' total, one decimal; None without essentials.
    runway_months: str | None
    # Categories an allocation may use: those in the history, the essentials, and SAVINGS.
    allowed_categories: list[str]
    goals: list[GoalContext]


# What the LLM must reply.


class Funding(BaseModel):
    from_income: str = Field(description="Money from this month's expected income.")
    from_cash: str = Field(description="Money drawn from available cash, e.g. saved aid.")


class Allocation(BaseModel):
    category: str = Field(description="One of allowed_categories.")
    kind: AllocationKind
    amount: str = Field(description='Two decimals, no symbol, e.g. "250.00".')
    reason: str = Field(description="One plain-language sentence.")
    # Required but nullable: OpenAI's strict structured output needs every field required.
    goal: str | None = Field(
        description="For a SAVINGS allocation, the goal's exact name; otherwise null."
    )


class CitedFigure(BaseModel):
    field: str = Field(description='Path into the context, e.g. "history[2].spending".')
    value: str = Field(description="The value exactly as it appears at that path.")


class PlanProposal(BaseModel):
    funding: Funding
    allocations: list[Allocation]
    summary: str = Field(description="The explanation shown to the user.")
    cited_figures: list[CitedFigure]


# The API's view of a saved plan.


class PlanOut(BaseModel):
    plan_id: UUID
    month: date
    created_at: datetime
    funding: Funding
    allocations: list[Allocation]
    summary: str
    cited_figures: list[CitedFigure]


class PlanResponse(BaseModel):
    # False when a new plan couldn't be made and `plan` is the last valid one.
    updated: bool
    # Why no new plan was made, for the user; None when `updated` is True.
    problem: str | None
    plan: PlanOut
