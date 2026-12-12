from collections.abc import AsyncIterator
from datetime import UTC, date, datetime
from typing import Annotated, Any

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
from app.planning.schemas import PlanningContext, PlanProposal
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
            "in cash covers rent and food.",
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
