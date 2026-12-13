from collections.abc import AsyncIterator
from datetime import UTC, date, datetime
from typing import Annotated, Any
from unittest.mock import AsyncMock

import pytest
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.clerk import bearer_scheme, verified_clerk_user_id
from app.core.db import get_session, get_settings
from app.llm import LLMError
from app.main import app
from app.models import FinancialState, PlaidItem, Plan, PlanValidation, User
from app.planning import router as planning_router
from app.planning.context import build_context, context_hash, previous_month
from app.planning.schemas import ClarificationResult, PlanningContext, PlanProposal
from tests.test_financial_state import add_account, add_item, add_transaction, add_user

pytestmark = pytest.mark.anyio


def last_months(count: int = 3) -> list[date]:
    """The `count` complete months before the current one, oldest first."""
    months = [datetime.now(UTC).date().replace(day=1)]
    for _ in range(count):
        months.insert(0, previous_month(months[0]))
    return months[:-1]


async def seed(session: AsyncSession, user: User, *, reverse: bool = False) -> None:
    """$2,000.00 cash; rent $600.00 and food $200.00 a month; one $1,500.00 aid payment."""
    item = await add_item(session, user)
    account = await add_account(session, item, available="2000.00")
    rows = [("-1500.00", last_months()[0], "INCOME")]
    for month in last_months():
        rows += [("600.00", month, "RENT_AND_UTILITIES"), ("200.00", month, "FOOD_AND_DRINK")]
    for amount, month, category in reversed(rows) if reverse else rows:
        await add_transaction(session, account, amount, month.replace(day=5), category)


def recorded_reply(context: PlanningContext) -> PlanProposal:
    """A reply as the LLM would give it for the seeded data."""
    return PlanProposal.model_validate(
        {
            "funding": {"from_income": "0.00", "from_cash": "800.00"},
            "allocations": [
                {"category": "RENT_AND_UTILITIES", "kind": "essential", "amount": "600.00",
                 "reason": "Rent, as last month.", "goal": None},
                {"category": "FOOD_AND_DRINK", "kind": "flexible", "amount": "200.00",
                 "reason": "Food, as last month.", "goal": None},
            ],
            "summary": f"No income is expected, so $800.00 of your ${context.available_cash} "
            "in cash covers rent and food. This plan uses estimates.",
            "reply": "",
            "cited_figures": [{"field": "available_cash", "value": context.available_cash}],
        }
    )  # fmt: skip


def session_subject_for_test(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
) -> str:
    """Resolve a test bearer value while exercising the real user lookup."""
    if credentials is None:
        raise HTTPException(status_code=401)
    return credentials.credentials


@pytest.fixture
async def client(
    session: AsyncSession, database_url: str, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[AsyncClient]:
    monkeypatch.setenv("DATABASE_URL", database_url)
    get_settings.cache_clear()
    monkeypatch.setitem(app.dependency_overrides, get_session, lambda: session)
    monkeypatch.setitem(app.dependency_overrides, verified_clerk_user_id, session_subject_for_test)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
            yield http
    finally:
        get_settings.cache_clear()


def signed_in(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {user.auth_subject}"}


def llm_replies(monkeypatch: pytest.MonkeyPatch, *, fail: bool) -> None:
    monkeypatch.setattr(
        planning_router,
        "detect_missing_context",
        AsyncMock(return_value=ClarificationResult(questions=[])),
    )

    async def fake_generate(
        system: str, context: PlanningContext, output: type, validate: Any
    ) -> PlanProposal:
        # A first reply that overspends, which the validator rejects and the planner saves.
        overspent = recorded_reply(context).model_copy(deep=True)
        overspent.allocations[1].amount = "900.00"
        assert validate(overspent) != []
        if fail:
            raise LLMError("invalid_output", "No usable reply")
        proposal = recorded_reply(context)
        assert validate(proposal) == []  # The recorded reply passes the real validator.
        return proposal

    monkeypatch.setattr(planning_router, "generate", fake_generate)


async def test_a_plan_is_saved_with_its_snapshot_and_validation(
    client: AsyncClient, session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = await add_user(session)
    await seed(session, user)
    llm_replies(monkeypatch, fail=False)

    response = await client.post(
        "/api/plans", headers=signed_in(user), json={"note": "I want to eat out less."}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["updated"] is True
    assert [a["amount"] for a in body["plan"]["allocations"]] == ["600.00", "200.00"]
    plan = await session.get(Plan, body["plan"]["plan_id"])
    assert plan is not None and plan.status == "presented"
    state = await session.get(FinancialState, plan.state_id)
    note = "I want to eat out less."
    expected = await build_context(session, user.user_id, datetime.now(UTC).date(), note)
    assert state is not None and state.input_hash == context_hash(expected)
    assert state.state_snapshot["expected_income"] == "0.00"  # Aid came only once.
    assert state.state_snapshot["user_note"] == note
    validations = (
        await session.execute(
            select(Plan.status, PlanValidation.passed)
            .join(PlanValidation, PlanValidation.plan_id == Plan.plan_id)
            .where(Plan.state_id == state.state_id)
        )
    ).all()
    # The overspending first reply is kept as evidence of the retry.
    assert sorted(validations) == [("presented", True), ("rejected", False)]
    latest = await client.get("/api/plans/latest", headers=signed_in(user))
    assert latest.json()["plan_id"] == body["plan"]["plan_id"]


async def test_a_failed_plan_keeps_the_last_valid_one(
    client: AsyncClient, session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = await add_user(session)
    await seed(session, user)

    llm_replies(monkeypatch, fail=True)
    assert (await client.post("/api/plans", headers=signed_in(user))).status_code == 503

    llm_replies(monkeypatch, fail=False)
    first = (await client.post("/api/plans", headers=signed_in(user))).json()

    llm_replies(monkeypatch, fail=True)
    response = await client.post("/api/plans", headers=signed_in(user))

    assert response.status_code == 200
    body = response.json()
    assert body["updated"] is False
    assert body["problem"]
    assert body["plan"]["plan_id"] == first["plan"]["plan_id"]
    presented = select(func.count()).where(Plan.user_id == user.user_id, Plan.status == "presented")
    assert await session.scalar(presented) == 1


async def test_no_plan_is_made_while_the_bank_history_is_loading(
    client: AsyncClient, session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = await add_user(session)
    await seed(session, user)
    item = await session.scalar(select(PlaidItem).where(PlaidItem.user_id == user.user_id))
    item.history_status = "INITIAL_UPDATE_COMPLETE"  # Only the last 30 days so far.
    await session.flush()
    llm_replies(monkeypatch, fail=False)

    response = await client.post("/api/plans", headers=signed_in(user))

    assert response.status_code == 409
    assert await session.scalar(select(func.count()).where(Plan.user_id == user.user_id)) == 0


async def test_no_plan_is_made_without_a_bank(
    client: AsyncClient, session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = await add_user(session)
    llm_replies(monkeypatch, fail=False)

    response = await client.post("/api/plans", headers=signed_in(user))

    assert response.status_code == 409
    assert response.json()["detail"] == "Connect a bank account to make a plan."
    assert await session.scalar(select(func.count()).where(Plan.user_id == user.user_id)) == 0


async def test_the_context_does_not_depend_on_insert_order(session: AsyncSession) -> None:
    first, second = await add_user(session), await add_user(session)
    await seed(session, first)
    await seed(session, second, reverse=True)
    today = datetime.now(UTC).date()

    one = await build_context(session, first.user_id, today)
    again = await build_context(session, first.user_id, today)
    reversed_order = await build_context(session, second.user_id, today)

    assert context_hash(one) == context_hash(again) == context_hash(reversed_order)


async def test_a_user_cannot_see_or_delete_another_users_goal(
    client: AsyncClient, session: AsyncSession
) -> None:
    owner, other = await add_user(session), await add_user(session)
    created = await client.post(
        "/api/goals",
        headers=signed_in(owner),
        json={"name": "Spring books", "target_amount": "300.00"},
    )
    goal_id = created.json()["goal_id"]

    assert (await client.get("/api/goals", headers=signed_in(other))).json() == []
    deleted = await client.delete(f"/api/goals/{goal_id}", headers=signed_in(other))
    assert deleted.status_code == 404
    assert len((await client.get("/api/goals", headers=signed_in(owner))).json()) == 1


async def test_clarification_ask_answer_retry_and_partial_answer_merge(
    client: AsyncClient, session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.planning.schemas import ClarificationResult

    user = await add_user(session)
    await seed(session, user)
    note = "My next aid payment has not arrived."
    planner_contexts = []

    async def detector(context):
        questions = []
        if context.confirmed.remaining_income is None:
            questions.append({"field": "remaining_income", "question": "How much income remains?"})
        return ClarificationResult.model_validate({"questions": questions})

    async def planner(system, context, output, validate):
        planner_contexts.append(context)
        proposal = output.model_validate(
            {
                "funding": {"from_income": "600.00", "from_cash": "100.00"},
                "allocations": [
                    {
                        "category": "SAVINGS",
                        "kind": "savings",
                        "amount": "700.00",
                        "reason": "Keep a buffer.",
                        "goal": None,
                    }
                ],
                "summary": "Keep $700.00 for the remainder of the month.",
                "reply": "Your aid is included.",
                "cited_figures": [],
            }
        )
        assert validate(proposal) == []
        return proposal

    monkeypatch.setattr(planning_router, "detect_missing_context", detector)
    monkeypatch.setattr(planning_router, "generate", planner)
    first = await client.post("/api/plans", headers=signed_in(user), json={"note": note})
    assert first.status_code == 200
    body = first.json()
    assert body["plan"] is None and body["updated"] is False
    assert len(body["clarification"]["questions"]) == 1
    assert planner_contexts == []
    assert await session.scalar(select(func.count()).select_from(FinancialState)) == 0
    request = {
        "as_of_date": body["clarification"]["as_of_date"],
        "context_hash": body["clarification"]["context_hash"],
        "note": note,
    }
    response = await client.post(
        "/api/plans/clarifications",
        headers=signed_in(user),
        json={
            **request,
            "answers": {
                "remaining_income": "600.00",
                "remaining_essential_bills": None,
                "available_cash": None,
            },
        },
    )
    assert response.status_code == 200
    response = await client.post(
        "/api/plans/clarifications",
        headers=signed_in(user),
        json={
            **request,
            "answers": {
                "remaining_income": None,
                "remaining_essential_bills": "0.00",
                "available_cash": "100.00",
            },
        },
    )
    assert response.json() == {
        "remaining_income": "600.00",
        "remaining_essential_bills": "0.00",
        "available_cash": "100.00",
    }
    final = await client.post("/api/plans", headers=signed_in(user), json={"note": note})
    assert final.status_code == 200 and final.json()["updated"] is True
    assert final.json()["clarification"] is None
    context = planner_contexts[0]
    assert context.expected_income == "600.00" and context.available_cash == "100.00"
    assert context.essential_total == "0.00"
    state = await session.scalar(
        select(FinancialState).where(FinancialState.user_id == user.user_id)
    )
    expected = await build_context(session, user.user_id, datetime.now(UTC).date(), note)
    assert state.input_hash == context_hash(expected)


async def test_stale_answers_are_rejected_after_balances_change(
    client: AsyncClient, session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from decimal import Decimal

    from app.models import Account, UserContext
    from app.planning.schemas import ClarificationResult

    user = await add_user(session)
    await seed(session, user)

    async def detector(context):
        return ClarificationResult.model_validate(
            {"questions": [{"field": "available_cash", "question": "Usable cash?"}]}
        )

    monkeypatch.setattr(planning_router, "detect_missing_context", detector)
    first = (await client.post("/api/plans", headers=signed_in(user))).json()["clarification"]
    account = await session.scalar(
        select(Account).join(PlaidItem).where(PlaidItem.user_id == user.user_id)
    )
    account.available_balance += Decimal("600.00")
    await session.flush()
    response = await client.post(
        "/api/plans/clarifications",
        headers=signed_in(user),
        json={
            "as_of_date": first["as_of_date"],
            "context_hash": first["context_hash"],
            "answers": {
                "remaining_income": None,
                "remaining_essential_bills": None,
                "available_cash": "100.00",
            },
        },
    )
    assert response.status_code == 409
    assert await session.scalar(select(func.count()).select_from(UserContext)) == 0


async def test_answers_are_user_scoped_and_expire_with_the_context(session: AsyncSession) -> None:
    from app.planning.context import (
        build_clarification_context,
        load_confirmed_answers,
        save_confirmed_answers,
    )
    from app.planning.schemas import ConfirmedAnswers

    first, other = await add_user(session), await add_user(session)
    await seed(session, first)
    await seed(session, other)
    blank = ConfirmedAnswers(
        remaining_income=None, remaining_essential_bills=None, available_cash=None
    )
    today = datetime.now(UTC).date()
    context = await build_clarification_context(session, first.user_id, today, blank)
    answers = ConfirmedAnswers(
        remaining_income="0.00", remaining_essential_bills="100.00", available_cash=None
    )
    await save_confirmed_answers(session, first.user_id, context, answers)
    assert await load_confirmed_answers(session, first.user_id, context) == answers
    assert await load_confirmed_answers(session, other.user_id, context) == blank
    changed = context.model_copy(update={"user_note": "Actually my job ended."})
    assert await load_confirmed_answers(session, first.user_id, changed) == blank


async def test_clarification_failure_never_calls_the_planner(
    client: AsyncClient, session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from unittest.mock import AsyncMock

    user = await add_user(session)
    await seed(session, user)
    monkeypatch.setattr(
        planning_router,
        "detect_missing_context",
        AsyncMock(side_effect=LLMError("invalid_output", "bad output")),
    )
    planner = AsyncMock()
    monkeypatch.setattr(planning_router, "generate", planner)
    response = await client.post("/api/plans", headers=signed_in(user))
    assert response.status_code == 503
    planner.assert_not_awaited()
    assert await session.scalar(select(func.count()).select_from(FinancialState)) == 0


async def test_answer_endpoint_rejects_invalid_empty_expired_and_wrong_context_answers(
    client: AsyncClient, session: AsyncSession
) -> None:
    from datetime import timedelta

    user = await add_user(session)
    await seed(session, user)
    today = datetime.now(UTC).date()
    request = {
        "as_of_date": today.isoformat(),
        "context_hash": "0" * 64,
        "answers": {
            "remaining_income": "600.00",
            "remaining_essential_bills": None,
            "available_cash": None,
        },
    }
    assert (
        await client.post("/api/plans/clarifications", headers=signed_in(user), json=request)
    ).status_code == 409
    request["as_of_date"] = (today - timedelta(days=1)).isoformat()
    assert (
        await client.post("/api/plans/clarifications", headers=signed_in(user), json=request)
    ).status_code == 409
    request["as_of_date"] = today.isoformat()
    request["answers"]["remaining_income"] = None
    assert (
        await client.post("/api/plans/clarifications", headers=signed_in(user), json=request)
    ).status_code == 422
    request["answers"]["remaining_income"] = "-1.00"
    assert (
        await client.post("/api/plans/clarifications", headers=signed_in(user), json=request)
    ).status_code == 422
    assert (await client.post("/api/plans/clarifications", json=request)).status_code == 401


async def test_month_to_date_excludes_pending_future_and_other_user_transactions(
    session: AsyncSession,
) -> None:
    from app.planning.context import build_clarification_context
    from app.planning.schemas import ConfirmedAnswers

    user, other = await add_user(session), await add_user(session)
    item, other_item = await add_item(session, user), await add_item(session, other)
    account = await add_account(session, item, available="100.00")
    other_account = await add_account(session, other_item, available="9000.00")
    today = date(2026, 12, 13)
    await add_transaction(session, account, "-500.00", date(2026, 12, 1))
    await add_transaction(session, account, "-900.00", date(2026, 12, 14))
    await add_transaction(session, account, "-900.00", date(2026, 12, 12), sync_state="pending")
    await add_transaction(session, other_account, "-900.00", date(2026, 12, 12))
    await add_transaction(session, account, "20.00", today, "FOOD_AND_DRINK")
    blank = ConfirmedAnswers(
        remaining_income=None, remaining_essential_bills=None, available_cash=None
    )
    context = await build_clarification_context(session, user.user_id, today, blank)
    assert context.month_to_date.posted_income == "500.00"
    assert context.month_to_date.posted_income_count == 1
    assert context.month_to_date.posted_spending == "20.00"
    assert context.linked_cash.amount == "100.00"


async def test_clarification_keeps_previous_plan_without_saving_a_new_one(
    client: AsyncClient, session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = await add_user(session)
    await seed(session, user)
    llm_replies(monkeypatch, fail=False)
    first = (await client.post("/api/plans", headers=signed_in(user))).json()
    monkeypatch.setattr(
        planning_router,
        "detect_missing_context",
        AsyncMock(
            return_value=ClarificationResult.model_validate(
                {
                    "questions": [
                        {"field": "remaining_income", "question": "How much income remains?"}
                    ]
                }
            )
        ),
    )
    before = await session.scalar(select(func.count()).select_from(FinancialState))
    response = await client.post(
        "/api/plans", headers=signed_in(user), json={"note": "My job ended."}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["updated"] is False and body["clarification"] is not None
    assert body["plan"]["plan_id"] == first["plan"]["plan_id"]
    assert await session.scalar(select(func.count()).select_from(FinancialState)) == before


@pytest.mark.parametrize(
    ("connection_status", "expected_message"),
    [
        ("login_required", "Reconnect your bank"),
        ("disconnected", "Link your bank again"),
        ("unknown", "Reconnect your bank"),
    ],
)
@pytest.mark.parametrize("endpoint", ["/api/plans", "/api/plans/clarifications"])
async def test_unhealthy_bank_connections_block_planning_and_answers(
    client: AsyncClient,
    session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    connection_status: str,
    expected_message: str,
    endpoint: str,
) -> None:
    from app.models import UserContext

    user = await add_user(session)
    await seed(session, user)
    item = await session.scalar(select(PlaidItem).where(PlaidItem.user_id == user.user_id))
    item.connection_status = connection_status
    # Connection repair takes precedence over a history-loading message.
    item.history_status = "INITIAL_UPDATE_COMPLETE"
    await session.flush()
    detector = AsyncMock()
    planner = AsyncMock()
    monkeypatch.setattr(planning_router, "detect_missing_context", detector)
    monkeypatch.setattr(planning_router, "generate", planner)
    body = {}
    if endpoint == "/api/plans/clarifications":
        body = {
            "as_of_date": datetime.now(UTC).date().isoformat(),
            "context_hash": "0" * 64,
            "answers": {
                "remaining_income": "0.00",
                "remaining_essential_bills": None,
                "available_cash": None,
            },
        }

    response = await client.post(endpoint, headers=signed_in(user), json=body)

    assert response.status_code == 409
    assert expected_message in response.json()["detail"]
    detector.assert_not_awaited()
    planner.assert_not_awaited()
    assert await session.scalar(select(func.count()).select_from(FinancialState)) == 0
    assert await session.scalar(select(func.count()).select_from(UserContext)) == 0


async def test_another_users_broken_connection_does_not_block_planning(
    client: AsyncClient, session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = await add_user(session)
    other = await add_user(session)
    await seed(session, user)
    other_item = await add_item(session, other)
    other_item.connection_status = "disconnected"
    await session.flush()
    llm_replies(monkeypatch, fail=False)

    response = await client.post("/api/plans", headers=signed_in(user))

    assert response.status_code == 200
    assert response.json()["updated"] is True


async def test_saved_snapshot_distinguishes_unknown_shortfall_from_zero_estimate(
    client: AsyncClient, session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = await add_user(session)
    await seed(session, user)
    llm_replies(monkeypatch, fail=False)

    response = await client.post("/api/plans", headers=signed_in(user))

    assert response.status_code == 200
    assert "estimates" in response.json()["plan"]["summary"]
    state = await session.scalar(
        select(FinancialState).where(FinancialState.user_id == user.user_id)
    )
    assert state.state_snapshot["shortfall"] is None
    assert state.state_snapshot["estimated_shortfall"] == "0.00"
    assert state.engine_version == "3"


async def test_answer_submission_waits_for_complete_bank_history(
    client: AsyncClient, session: AsyncSession
) -> None:
    user = await add_user(session)
    await seed(session, user)
    item = await session.scalar(select(PlaidItem).where(PlaidItem.user_id == user.user_id))
    item.history_status = "INITIAL_UPDATE_COMPLETE"
    await session.flush()
    response = await client.post(
        "/api/plans/clarifications",
        headers=signed_in(user),
        json={
            "as_of_date": datetime.now(UTC).date().isoformat(),
            "context_hash": "0" * 64,
            "answers": {
                "remaining_income": "0.00",
                "remaining_essential_bills": None,
                "available_cash": None,
            },
        },
    )
    assert response.status_code == 409
    assert "history is still loading" in response.json()["detail"]
