"""Clarification schema, detector, financial arithmetic, and evaluation checks."""

from datetime import date
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from app.planning import missing_context
from app.planning.context import apply_clarification, clarification_context_hash
from app.planning.schemas import (
    CategoryAmount,
    ClarificationContext,
    ClarificationResult,
    ConfirmedAnswers,
    LinkedCash,
    PostedActivity,
)
from evals.missing_context import run
from tests.test_plan_validator import CONTEXT


def detector_context() -> ClarificationContext:
    return ClarificationContext(
        as_of_date=date(2026, 12, 13),
        currency="USD",
        linked_cash=LinkedCash(amount="1000.00", included_accounts=2, missing_balance_accounts=0),
        history=[],
        month_to_date=PostedActivity(
            posted_income="1000.00",
            posted_income_count=1,
            posted_spending="600.00",
            spending_by_category={"RENT_AND_UTILITIES": "600.00"},
        ),
        confirmed=ConfirmedAnswers(
            remaining_income=None,
            remaining_essential_bills=None,
            available_cash=None,
        ),
        user_note="My aid has not arrived.",
    )


@pytest.mark.parametrize("value", ["-1.00", "1", "1.234", "NaN", "", "1.00\n", "1000000000000.00"])
def test_invalid_answer_amounts_are_rejected(value: str) -> None:
    with pytest.raises(ValidationError):
        ConfirmedAnswers(
            remaining_income=value, remaining_essential_bills=None, available_cash=None
        )


def test_unknown_question_keys_are_rejected() -> None:
    with pytest.raises(ValidationError):
        ClarificationResult.model_validate(
            {"questions": [{"field": "account_token", "question": "?"}]}
        )


@pytest.mark.anyio
async def test_detector_validates_duplicates_confirmed_zero_and_blank_questions(
    monkeypatch,
) -> None:
    context = detector_context()
    context.confirmed.remaining_income = "0.00"

    async def fake_generate(*, system, context, output, validate):
        result = output.model_validate(
            {
                "questions": [
                    {"field": "remaining_income", "question": "Income?"},
                    {"field": "remaining_income", "question": "   "},
                ]
            }
        )
        problems = validate(result)
        assert any("already confirmed" in problem for problem in problems)
        assert any("Duplicated" in problem for problem in problems)
        assert any("blank" in problem for problem in problems)
        assert validate(output(questions=[])) == []
        return output(questions=[])

    monkeypatch.setattr(missing_context, "generate", fake_generate)
    assert (await missing_context.detect_missing_context(context)).questions == []


def test_confirmed_totals_replace_estimates_and_recompute_shortfall() -> None:
    context = detector_context()
    context.confirmed = ConfirmedAnswers(
        remaining_income="600.00", remaining_essential_bills="900.00", available_cash="100.00"
    )
    result = apply_clarification(CONTEXT, context)
    assert result.expected_income == "600.00"
    assert result.available_cash == "100.00"  # Not added to the previous cash balance.
    assert result.essential_total == "900.00"
    assert result.shortfall == "200.00"
    assert result.runway_months == "0.2"
    assert result.essential_minimums == [
        CategoryAmount(category="REMAINING_ESSENTIAL_BILLS", amount="900.00")
    ]
    assert "REMAINING_ESSENTIAL_BILLS" in result.allowed_categories
    assert CONTEXT.available_cash == "3000.00"  # Original context was not mutated.
    assert result == apply_clarification(CONTEXT, context)


def test_zero_bills_and_income_are_respected() -> None:
    context = detector_context()
    context.confirmed = ConfirmedAnswers(
        remaining_income="0.00", remaining_essential_bills="0.00", available_cash="0.00"
    )
    result = apply_clarification(CONTEXT, context)
    assert result.expected_income == result.available_cash == result.essential_total == "0.00"
    assert result.essential_minimums == []
    assert result.runway_months == "0.0"
    assert result.shortfall == "0.00"


def test_posted_income_and_bills_are_not_counted_again() -> None:
    context = detector_context()
    original = CONTEXT.model_copy(update={"expected_income": "1600.00"})
    result = apply_clarification(original, context)
    assert result.expected_income == "600.00"
    assert result.essential_total == "0.00"
    context.month_to_date.posted_income = "2000.00"
    assert apply_clarification(original, context).expected_income == "0.00"


def test_fingerprint_ignores_answers_and_dictionary_order_but_tracks_context_changes() -> None:
    context = detector_context()
    fingerprint = clarification_context_hash(context)
    context.confirmed.remaining_income = "0.00"
    assert clarification_context_hash(context) == fingerprint
    context.linked_cash.amount = "1600.00"
    assert clarification_context_hash(context) != fingerprint


def test_evaluation_has_30_distinct_labeled_profiles_and_valid_withheld_answers() -> None:
    profiles = run.load_profiles()
    assert len(profiles) >= 30
    assert any(not profile.expected_missing_fields for profile in profiles)
    assert any(len(profile.expected_missing_fields) == 3 for profile in profiles)
    assert any(profile.input.confirmed.remaining_income == "0.00" for profile in profiles)


def test_evaluation_scores_precision_recall_and_errors() -> None:
    rows = [
        {
            "expected": ["remaining_income", "available_cash"],
            "predicted": ["available_cash"],
            "error": None,
        },
        {"expected": [], "predicted": ["remaining_income"], "error": None},
    ]
    metrics = run.score(rows)
    assert metrics["precision"] == metrics["recall"] == 0.5
    assert metrics["false_positive"] == metrics["false_negative"] == 1
    complete = [
        {"expected": ["available_cash"], "predicted": ["available_cash"], "error": None}
    ] * 30
    assert run.score(complete)["passed"] is True
    complete[0] = {"expected": ["available_cash"], "predicted": [], "error": "LLMError"}
    assert run.score(complete)["passed"] is False


@pytest.mark.anyio
async def test_evaluation_sends_only_context_to_production_detector(monkeypatch) -> None:
    detector = AsyncMock(return_value=ClarificationResult(questions=[]))
    monkeypatch.setattr(run, "detect_missing_context", detector)
    await run.evaluate(run.load_profiles()[:1], "llm")
    sent = detector.await_args.args[0]
    assert isinstance(sent, ClarificationContext)
    assert "expected_missing_fields" not in sent.model_dump()
    assert "withheld_answers" not in sent.model_dump()


@pytest.mark.anyio
async def test_evaluation_stops_after_provider_account_failure(monkeypatch) -> None:
    class RateLimitError(Exception):
        code = "credit_balance_exhausted"

    detector = AsyncMock(side_effect=RateLimitError())
    monkeypatch.setattr(run, "detect_missing_context", detector)
    result = await run.evaluate(run.load_profiles(), "llm")
    assert detector.await_count == 1
    assert result["metrics"]["passed"] is False
    assert result["metrics"]["metrics_valid"] is False
    assert result["profiles"][1]["error"].startswith("not_run:")


@pytest.mark.parametrize(
    "missing_field",
    ["remaining_income", "remaining_essential_bills", "available_cash"],
)
def test_shortfall_is_unknown_when_one_total_is_unconfirmed(missing_field: str) -> None:
    context = detector_context()
    answers = {
        "remaining_income": "400.00",
        "remaining_essential_bills": "800.00",
        "available_cash": "250.00",
    }
    answers[missing_field] = None
    context.confirmed = ConfirmedAnswers.model_validate(answers)

    result = apply_clarification(CONTEXT, context)

    assert result.shortfall is None
    assert result.estimated_shortfall is not None
    assert result.model_dump(mode="json")["shortfall"] is None


def test_confirmed_remaining_month_totals_produce_the_exact_gap() -> None:
    context = detector_context()
    context.confirmed = ConfirmedAnswers(
        remaining_income="400.00",
        remaining_essential_bills="800.00",
        available_cash="250.00",
    )

    result = apply_clarification(CONTEXT, context)

    assert result.shortfall == "150.00"
    assert result.estimated_shortfall == "150.00"


def test_zero_estimate_does_not_turn_an_unknown_gap_into_confirmed_zero() -> None:
    context = detector_context()

    result = apply_clarification(CONTEXT, context)

    assert result.shortfall is None
    assert result.estimated_shortfall == "0.00"
