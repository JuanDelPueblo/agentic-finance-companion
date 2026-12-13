"""What the planner sends to the LLM (PlanningContext) and what it must reply (PlanProposal).

Money is a string with exactly two decimals ("1234.50"), in USD. Strings keep amounts exact
in JSON, and the validator checks the format, so the schema sent to the LLM needs no
`pattern` (not every provider supports one).
"""

import re
from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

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
    as_of_date: date | None = None
    # Already-posted spending helps the planner avoid budgeting the full month again.
    spent_this_month: list[CategoryAmount] = Field(default_factory=list)
    currency: Literal["USD"] = "USD"
    available_cash: str
    credit_balance_owed: str
    # The last 3 complete months, oldest first.
    history: list[MonthHistory]
    # Remaining income: confirmed total, or lowest historical income less already received.
    expected_income: str
    # Unpaid essential minimums after posted payments or a user-confirmed total.
    essential_minimums: list[CategoryAmount]
    essential_total: str
    # A confirmed gap is known only after the user confirms all three input totals.
    # None means that the confirmed gap is still unknown. Zero is a known result.
    shortfall: str | None
    # Keep the provisional calculation separate when historical estimates are needed.
    estimated_shortfall: str | None = None
    # Cash / historical monthly essential spending, one decimal; None without that history.
    runway_months: str | None
    # Categories an allocation may use: those in the history, the essentials, and SAVINGS.
    allowed_categories: list[str]
    goals: list[GoalContext]
    # What the user asked for, in their words, if anything. Untrusted: only the validated
    # numbers in the reply can come from the context.
    user_note: str | None = None


# What the LLM must reply.


class Funding(BaseModel):
    from_income: str = Field(description="Money from this month's expected income.")
    from_cash: str = Field(description="Money drawn from available cash, e.g. saved aid.")


class Allocation(BaseModel):
    category: str = Field(description="One of allowed_categories.")
    kind: AllocationKind
    amount: str = Field(description='Two decimals, no symbol, e.g. "250.00".')
    reason: str = Field(description="A short plain-language phrase.")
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
    reply: str = Field(description='The answer to user_note; "" when there is no note.')
    cited_figures: list[CitedFigure]


# The API's view of a saved plan.


class PlanRequest(BaseModel):
    note: str | None = Field(
        default=None,
        max_length=500,
        description='Optional, in the user\'s words, e.g. "I want to save for a trip".',
    )


class PlanOut(BaseModel):
    plan_id: UUID
    month: date
    created_at: datetime
    funding: Funding
    allocations: list[Allocation]
    summary: str
    reply: str
    cited_figures: list[CitedFigure]
    # Set by GET /api/plans/latest when a bank sync or goal change since this plan matters.
    pending_update: str | None = None


class PlanResponse(BaseModel):
    # False while clarification is required or when generation fails.
    # plan is the last valid plan when available; otherwise None during clarification.
    updated: bool
    # Why no new plan was made, for the user; None when `updated` is True.
    problem: str | None
    plan: PlanOut | None
    clarification: "ClarificationRequired | None" = None


# Missing Context

MissingContextField = Literal[
    # Missing context questions topics currently supported for DEMO
    "remaining_income", "remaining_essential_bills", "available_cash"
]


class LinkedCash(BaseModel):
    """Plaid balance summary showing visible cash and missing linked account balances."""

    amount: str | None
    included_accounts: int
    missing_balance_accounts: int
    unknown_currency_accounts: int = 0


class PostedActivity(BaseModel):
    """Posted Plaid transaction totals showing income received and spending so far."""

    posted_income: str
    posted_income_count: int
    posted_spending: str
    spending_by_category: dict[str, str]
    unknown_currency_transactions: int = 0


class HistoricalActivity(PostedActivity):
    """Prior-month Plaid transaction totals that help identify recurring income and bills."""

    month: date


class ConfirmedAnswers(BaseModel):
    """
    Store user-confirmed amounts for clarification.
    None means unanswered and "0.00" means the user confirmed zero.
    Validate amounts before they enter the planning flow.
    """

    remaining_income: str | None
    remaining_essential_bills: str | None
    available_cash: str | None

    @field_validator(
        "remaining_income",
        "remaining_essential_bills",
        "available_cash",
    )
    @classmethod
    def validate_amount(cls, value: str | None) -> str | None:
        if value is None:
            return None

        if re.fullmatch(r"[0-9]{1,12}\.[0-9]{2}", value) is None:
            raise ValueError('Enter a nonnegative amount with two decimals, such as "600.00".')

        return value


class ClarificationAnswersRequest(BaseModel):
    """
    Receive answers for a particular planning date.
    The nested ConfirmedAnswers schema validates each supplied amount.
    """

    as_of_date: date
    context_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    note: str | None = Field(default=None, max_length=500)
    answers: ConfirmedAnswers


class ClarificationContext(BaseModel):
    """Dated detector input from backend summaries, confirmed answers, and the user's note."""

    as_of_date: date
    currency: Literal["USD"]
    linked_cash: LinkedCash
    history: list[HistoricalActivity]
    month_to_date: PostedActivity
    confirmed: ConfirmedAnswers
    user_note: str | None


class ClarificationQuestion(BaseModel):
    """Pairs one missing field with a user-facing question from the model's reply."""

    field: MissingContextField
    question: str


class ClarificationResult(BaseModel):
    """Holds the validated questions from the model. An empty list lets planning proceed."""

    questions: list[ClarificationQuestion]


class ClarificationRequired(BaseModel):
    """Questions plus the dated snapshot that the answers must refer to."""

    as_of_date: date
    context_hash: str
    questions: list[ClarificationQuestion]


PlanResponse.model_rebuild()
