"""Deterministic checks on a PlanProposal (indicator 4.2).

validate_plan returns one message per broken rule, phrased so the LLM can fix it; an empty
list means the plan may be shown. Every number is checked here, in code, so a plan never
reaches the user with arithmetic or figures the LLM got wrong.
"""

import re
from decimal import Decimal, InvalidOperation
from typing import Any

from app.planning.schemas import SAVINGS, PlanningContext, PlanProposal

# Bump when a rule changes, so stored validations say which rules they used.
VALIDATOR_VERSION = "1"

MONEY = re.compile(r"^\d+\.\d{2}$")
# A dollar amount in the summary: "$1,234.50", "$ 80", "$61,569".
DOLLAR_AMOUNT = re.compile(r"\$\s?(\d[\d,]*(?:\.\d+)?)")
# A path segment: "history" or "history[2]".
PATH_SEGMENT = re.compile(r"^([a-z_]+)(?:\[(\d+)\])?$")


def validate_plan(proposal: PlanProposal, context: PlanningContext) -> list[str]:
    problems: list[str] = []

    def amount(label: str, value: str) -> Decimal | None:
        if not MONEY.match(value):
            problems.append(
                f'{label} must have two decimals and no symbol, e.g. "250.00", not {value!r}.'
            )
            return None
        return Decimal(value)

    from_income = amount("funding.from_income", proposal.funding.from_income)
    from_cash = amount("funding.from_cash", proposal.funding.from_cash)
    allocated = [
        amount(f"allocations[{i}].amount", a.amount) for i, a in enumerate(proposal.allocations)
    ]

    # Funding: what the plan spends must come from somewhere real.
    if from_income is not None and from_income > Decimal(context.expected_income):
        problems.append(
            f"funding.from_income {from_income} exceeds expected_income {context.expected_income}."
        )
    if from_cash is not None and from_cash > Decimal(context.available_cash):
        problems.append(
            f"funding.from_cash {from_cash} exceeds available_cash {context.available_cash}."
        )
    if from_income is not None and from_cash is not None and None not in allocated:
        total = sum(allocated, Decimal(0))
        funded = from_income + from_cash
        if total != funded:
            problems.append(
                f"The allocations add up to {total}, but funding adds up to {funded}. "
                "They must be equal."
            )

    # Allocations: real categories, consistent kinds, real goals.
    goal_names = {goal.name for goal in context.goals}
    for i, allocation in enumerate(proposal.allocations):
        where = f"allocations[{i}]"
        if allocation.category not in context.allowed_categories:
            problems.append(
                f"{where}.category {allocation.category!r} is not in allowed_categories."
            )
        if (allocation.category == SAVINGS) != (allocation.kind == "savings"):
            problems.append(f'{where}: use kind "savings" exactly when the category is SAVINGS.')
        if allocation.goal is not None:
            if allocation.category != SAVINGS:
                problems.append(f"{where}: only a SAVINGS allocation can name a goal.")
            elif allocation.goal not in goal_names:
                problems.append(f"{where}.goal {allocation.goal!r} is not one of the goals.")

    # Essentials: never planned below what they cost last month.
    for minimum in context.essential_minimums:
        planned = sum(
            (
                value
                for allocation, value in zip(proposal.allocations, allocated, strict=True)
                if allocation.category == minimum.category and value is not None
            ),
            Decimal(0),
        )
        if planned < Decimal(minimum.amount):
            problems.append(
                f"{minimum.category} gets {planned}, but it cost {minimum.amount} last month; "
                "plan at least that much."
            )

    # Traceability (indicator 4.1): cited figures are real, and the summary cites them.
    snapshot = context.model_dump(mode="json")
    traceable = {v for v in (from_income, from_cash, *allocated) if v is not None}
    if from_income is not None and from_cash is not None:
        traceable.add(from_income + from_cash)
    for i, figure in enumerate(proposal.cited_figures):
        actual = _resolve(snapshot, figure.field)
        if actual is None or str(actual) != figure.value:
            problems.append(
                f"cited_figures[{i}]: {figure.field!r} is {actual!r} in the context, "
                f"not {figure.value!r}."
            )
            continue
        number = _decimal(figure.value)
        if number is not None:
            traceable.add(number)
    for text in DOLLAR_AMOUNT.findall(proposal.summary):
        number = _decimal(text.replace(",", ""))
        if number is None or number not in traceable:
            problems.append(
                f"The summary mentions ${text}, which is neither an amount in the plan nor "
                "a cited figure. Cite it in cited_figures or remove it."
            )

    return problems


def _resolve(snapshot: dict[str, Any], path: str) -> Any:
    """Look up a path like "history[2].spending"; None if it doesn't exist."""
    node: Any = snapshot
    for segment in path.split("."):
        match = PATH_SEGMENT.match(segment)
        if match is None or not isinstance(node, dict) or match[1] not in node:
            return None
        node = node[match[1]]
        if match[2] is not None:
            index = int(match[2])
            if not isinstance(node, list) or index >= len(node):
                return None
            node = node[index]
    return node if not isinstance(node, dict | list) else None


def _decimal(text: str) -> Decimal | None:
    try:
        return Decimal(text)
    except InvalidOperation:
        return None
